# ==============================================================================
# app/main.py - SOC Server FastAPI Entrypoint
# Tương đương: cmd/server/main.go & internal/api/router.go
# ==============================================================================

import asyncio
import logging
import time
from datetime import datetime, timedelta
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, func

from app.config import settings
from app.database import init_db, AsyncSessionLocal
from app.models.user import User
from app.models.rule import Rule
from app.models.indicator import Indicator
from app.services.auth_service import AuthService
from app.services.rule_service import default_rules
from app.services.indicator_service import default_indicators
from app.rules.engine import global_rule_engine
from app.websocket.hub import ws_hub

# Import gRPC server components
from app.grpc_server.server import start_grpc_server
from app.grpc_server.connection_manager import global_conn_manager

# Import routers
from app.routers.auth import router as auth_router
from app.routers.dashboard import router as dashboard_router
from app.routers.alerts import router as alerts_router
from app.routers.cases import router as cases_router
from app.routers.agents import router as agents_router
from app.routers.indicators import router as indicators_router
from app.routers.rules import router as rules_router
from app.routers.audit_logs import router as audit_logs_router
from app.routers.settings import router as settings_router
from app.routers.soar import router as soar_router
from app.routers.vulns import router as vulns_router
from app.routers.firewall import router as firewall_router
from app.routers.siem import router as siem_router
from app.routers.mitre import router as mitre_router
from app.routers.playbooks import router as playbooks_router
from app.routers.reports import router as reports_router

# Setup Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


async def seed_initial_data():
    """Tự động seed admin, rules và indicators mặc định nếu database trống"""
    async with AsyncSessionLocal() as session:
        # 1. Admin user
        res = await session.execute(select(func.count(User.id)).where(User.username == "admin"))
        if (res.scalar() or 0) == 0:
            auth_service = AuthService(session)
            await auth_service.create_user(
                username="admin",
                password=settings.ADMIN_PASSWORD,
                email="admin@soc.local",
                role="admin",
            )
            logger.info(f"[SEED] Đã tạo tài khoản Admin mặc định (user: admin / pass: {settings.ADMIN_PASSWORD})")

        # 2. Default Rules (Upsert tất cả FIM / Production Detection Rules)
        for r_data in default_rules():
            stmt = select(Rule).where(Rule.id == r_data["id"])
            existing_rule = (await session.execute(stmt)).scalar_one_or_none()
            if existing_rule:
                existing_rule.name = r_data["name"]
                existing_rule.severity = r_data["severity"]
                existing_rule.event_type = r_data["event_type"]
                existing_rule.conditions = r_data["conditions"]
                existing_rule.mitre_tactic = r_data["mitre_tactic"]
                existing_rule.mitre_technique_id = r_data["mitre_technique_id"]
                existing_rule.description = r_data["description"]
                existing_rule.is_active = True
                existing_rule.updated_at = datetime.utcnow()
            else:
                session.add(Rule(**r_data))
        await session.commit()
        logger.info(f"[SEED] Đã đồng bộ {len(default_rules())} Production Detection Rules vào Database")

        # 3. Default Indicators
        res = await session.execute(select(func.count(Indicator.id)))
        if (res.scalar() or 0) == 0:
            for ind_data in default_indicators():
                ind = Indicator(**ind_data)
                session.add(ind)
            await session.commit()
            logger.info(f"[SEED] Đã nạp {len(default_indicators())} Indicators mặc định")

        # 4. Load rules into in-memory engine
        await global_rule_engine.load_all_rules(session)


async def alert_cleanup_loop():
    """Background task dọn dẹp alerts cũ mỗi 24h"""
    retention_days = settings.alert_retention_days
    while True:
        try:
            async with AsyncSessionLocal() as session:
                from app.services.alert_service import AlertService
                alert_service = AlertService(session)
                await alert_service.run_cleanup(retention_days)
        except Exception as e:
            logger.error(f"[CLEANUP JOB]  Lỗi dọn dẹp alert: {e}")
        await asyncio.sleep(24 * 3600)


async def agent_healthcheck_loop():
    """Background task định kỳ mỗi 30s kiểm tra và đồng bộ trạng thái offline cho Agent mất kết nối"""
    while True:
        try:
            cutoff = datetime.utcnow() - timedelta(seconds=60)
            async with AsyncSessionLocal() as session:
                from app.models.agent import Agent
                online_stream_ids = set(await global_conn_manager.get_online_agent_ids())
                stmt = select(Agent).where(Agent.status == "online")
                res = await session.execute(stmt)
                online_agents = res.scalars().all()

                has_update = False
                for ag in online_agents:
                    is_streaming = ag.id in online_stream_ids
                    is_hb_active = ag.last_heartbeat_at and ag.last_heartbeat_at >= cutoff
                    if not is_streaming and not is_hb_active:
                        ag.status = "offline"
                        ag.updated_at = datetime.utcnow()
                        has_update = True

                if has_update:
                    await session.commit()
                    logger.info("[AGENT HEALTHCHECK]  Đã cập nhật agent mất kết nối về offline")
        except Exception as e:
            logger.error(f"[AGENT HEALTHCHECK]  Lỗi kiểm tra trạng thái agent: {e}")
        await asyncio.sleep(30)


async def firewall_ttl_unblock_loop():
    """Background task định kỳ mỗi 60s kiểm tra và tự động gỡ chặn IP/Domain hết hạn TTL trên pfSense"""
    from app.services.firewall_service import cleanup_expired_blocks

    while True:
        try:
            await cleanup_expired_blocks()
        except Exception as e:
            logger.error(f"[FIREWALL TTL] Lỗi khi tự động gỡ chặn hết hạn: {e}")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("==================================================")
    logger.info("Khởi động SOC Server Python (FastAPI)")
    logger.info("==================================================")

    # 1. Khởi tạo DB & AutoMigrate
    await init_db()

    # 2. Seed dữ liệu ban đầu & nạp rules
    await seed_initial_data()

    # 3. Định nghĩa callback khi có Alert mới từ gRPC
    async def on_new_alert(alert_data: dict):
        """Broadcast Alert mới qua WebSocket và dispatch SOAR nếu cần"""
        try:
            # Broadcast tới tất cả Frontend WebSocket clients
            await ws_hub.broadcast_alert(alert_data)

            # Dispatch sang n8n SOAR nếu đủ điều kiện
            if settings.soar_enabled:
                from app.services.soar_service import SOARService
                from app.models.alert import Alert
                # Truyền đầy đủ metadata & raw_payload để n8n/Ollama có đủ ngữ cảnh (agent_id, pid, command_line...)
                tmp_alert = Alert()
                tmp_alert.id = alert_data.get("id", "")
                tmp_alert.agent_id = alert_data.get("agent_id", "")
                tmp_alert.rule_id = alert_data.get("rule_id")
                tmp_alert.event_type = alert_data.get("event_type", "")
                tmp_alert.severity = alert_data.get("severity", "")
                tmp_alert.title = alert_data.get("title", "")
                tmp_alert.description = alert_data.get("description", "")
                tmp_alert.raw_payload = alert_data.get("raw_payload", "{}")
                tmp_alert.mitre_tactic = alert_data.get("mitre_tactic")
                tmp_alert.mitre_technique_id = alert_data.get("mitre_technique_id")
                created_str = alert_data.get("created_at")
                if isinstance(created_str, str) and created_str:
                    try:
                        tmp_alert.created_at = datetime.fromisoformat(created_str.rstrip("Z"))
                    except ValueError:
                        tmp_alert.created_at = datetime.utcnow()
                async with AsyncSessionLocal() as db:
                    soar = SOARService(db)
                    if soar.should_dispatch_to_n8n(tmp_alert):
                        soar.dispatch_to_n8n(tmp_alert)
        except Exception as e:
            logger.error(f"[ALERT CALLBACK]  Lỗi xử lý alert mới: {e}")

    # 4. Khởi động gRPC Agent Server trên port 50051 (giữ nguyên port Go)
    grpc_server = await start_grpc_server(
        rule_engine=global_rule_engine,
        conn_manager=global_conn_manager,
        on_new_alert=on_new_alert,
        redis_client=None,  # Có thể truyền redis client nếu cần
    )

    # 5. Chạy background cleanup job, agent healthcheck & firewall TTL auto-unblock job
    cleanup_task = asyncio.create_task(alert_cleanup_loop())
    healthcheck_task = asyncio.create_task(agent_healthcheck_loop())
    firewall_ttl_task = asyncio.create_task(firewall_ttl_unblock_loop())

    yield

    # Graceful shutdown
    cleanup_task.cancel()
    healthcheck_task.cancel()
    firewall_ttl_task.cancel()
    logger.info("[gRPC SERVER]  Đang graceful shutdown gRPC Server...")
    await grpc_server.stop(grace=5)
    logger.info(" SOC Server Python đã dừng.")


# Tạo FastAPI Application
app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
)

# CORS Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Request Logging Middleware (tương tự Gin RequestLogger)
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    duration_ms = (time.time() - start_time) * 1000

    path = request.url.path
    method = request.method
    status_code = response.status_code

    # Bỏ qua log đối với các GET request polling thường xuyên nếu thành công
    is_polling_get = method == "GET" and status_code < 400 and (
        path.startswith("/api/v1/alerts") or
        path.startswith("/api/v1/dashboard") or
        path.startswith("/api/v1/agents") or
        path.startswith("/api/v1/cases") or
        path.startswith("/api/v1/indicators") or
        path.startswith("/api/v1/rules") or
        path.startswith("/api/v1/audit-logs") or
        path == "/api/v1/ping"
    )

    if path != "/ws/alerts" and not is_polling_get:
        logger.info(f"[REST API] {status_code} | {duration_ms:8.2f}ms | {request.client.host if request.client else 'unknown'} | {method:<7} {path}")

    return response


# Ping / Health check endpoint
@app.get("/health")
@app.get("/api/v1/health")
@app.get("/api/v1/ping")
async def ping():
    return {"status": "ok", "service": "soc-server-python", "message": "SOC Server is running"}


# WebSocket Endpoint cho Frontend: ws://localhost:8080/ws/alerts
@app.websocket("/ws/alerts")
async def websocket_alerts(websocket: WebSocket):
    await ws_hub.connect(websocket)
    try:
        while True:
            # Nhận message từ client nếu có (chủ yếu ping/pong hoặc filter)
            await websocket.receive_text()
    except WebSocketDisconnect:
        await ws_hub.disconnect(websocket)
    except Exception:
        await ws_hub.disconnect(websocket)


# Đăng ký các Routers
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(alerts_router)
app.include_router(cases_router)
app.include_router(agents_router)
app.include_router(indicators_router)
app.include_router(rules_router)
app.include_router(audit_logs_router)
app.include_router(settings_router)
app.include_router(soar_router)
app.include_router(vulns_router)
app.include_router(firewall_router)
app.include_router(siem_router)
app.include_router(mitre_router)
app.include_router(playbooks_router)
app.include_router(reports_router)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.server_host, port=settings.server_port, reload=False)
