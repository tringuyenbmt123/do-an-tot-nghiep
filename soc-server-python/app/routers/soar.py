# ==============================================================================
# app/routers/soar.py - SOAR Callback Router
# Tương đương: internal/api/handlers/soar_handler.go
# ==============================================================================

import logging
from datetime import datetime, timezone
from typing import Optional, Any
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.services.soar_service import SOARService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/soar", tags=["SOAR"])


class SOARCallbackPayload(BaseModel):
    alert_id: str
    action: str
    target: Optional[str] = ""
    ai_reason: Optional[str] = ""
    confidence: Optional[float] = 0.0
    human_approved_by: Optional[str] = ""
    ttl_seconds: Optional[int] = None


import uuid
import time
from app.grpc_server.connection_manager import global_conn_manager
from app.services.alert_service import AlertService
from app.services.firewall_service import (
    is_protected_ip,
    is_valid_ip,
    record_block_entry,
)


@router.post("/callback")
async def handle_n8n_callback(
    payload: SOARCallbackPayload,
    x_soc_callback_secret: Optional[str] = Header(None, alias="X-SOC-Callback-Secret"),
    db: AsyncSession = Depends(get_db),
):
    # Xác thực shared secret nếu cấu hình
    if settings.soar_callback_secret:
        if x_soc_callback_secret != settings.soar_callback_secret:
            logger.warning("[SOAR HANDLER] 🚫 Callback bị từ chối: Secret không hợp lệ")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    soar_service = SOARService(db)
    audit_action, target = await soar_service.handle_callback(payload.dict())

    # Ghi nhận thời hạn chặn (TTL) vào bảng ip_blocklist để Server tự động gỡ khi hết hạn
    if audit_action == "block_ip" and target:
        table_name = "SOAR_Phishing_BlockList" if "phishing" in (payload.ai_reason or "").lower() else "SOAR_BlockList"
        for ip_item in [p.strip() for p in target.split(",") if p.strip()]:
            if is_valid_ip(ip_item) and not is_protected_ip(ip_item):
                await record_block_entry(
                    db,
                    target=ip_item,
                    target_type="ip",
                    table_name=table_name,
                    reason=payload.ai_reason or "Chặn tự động qua SOAR",
                    ttl_seconds=payload.ttl_seconds,
                    alert_id=payload.alert_id,
                    approved_by=payload.human_approved_by or "AI Auto",
                )
    elif audit_action == "block_url" and target:
        await record_block_entry(
            db,
            target=target,
            target_type="domain",
            table_name="DNSBL_Unbound",
            reason=payload.ai_reason or "Phát hiện Phishing Domain qua SOAR",
            ttl_seconds=payload.ttl_seconds,
            alert_id=payload.alert_id,
            approved_by=payload.human_approved_by or "AI Auto",
        )

    # Nếu action là can thiệp (Active Response), đẩy lệnh xuống Agent qua gRPC
    if audit_action in ["kill_process", "block_ip", "block_url"]:
        alert_service = AlertService(db)
        alert = await alert_service.get_alert_by_id(payload.alert_id)
        if alert and alert.agent_id:
            cmd_type = 0
            if audit_action == "kill_process":
                cmd_type = 1  # KILL_PROCESS
            elif audit_action == "block_ip":
                cmd_type = 2  # BLOCK_IP
            elif audit_action == "block_url":
                cmd_type = 3  # BLOCK_URL

            cmd = {
                "command_id": str(uuid.uuid4()),
                "command_type": cmd_type,
                "target": target or "",
                "timestamp": int(time.time() * 1000),
                "parameters": {
                    "reason": payload.ai_reason or "SOAR Automated Action",
                    "alert_id": payload.alert_id,
                    "issued_by": payload.human_approved_by or "n8n_soar_automation",
                },
            }
            success = await global_conn_manager.send_command(alert.agent_id, cmd)
            if success:
                logger.info(f"[SOAR HANDLER] Đã ra lệnh {audit_action} xuống Agent '{alert.agent_id}' thành công")
            else:
                logger.warning(f"[SOAR HANDLER] Không thể gửi lệnh xuống Agent '{alert.agent_id}' (Agent offline)")

    # Cập nhật trạng thái PlaybookRun nếu có
    try:
        from app.models.playbook import PlaybookRun
        pb_stmt = select(PlaybookRun).where(PlaybookRun.status == "running").order_by(PlaybookRun.started_at.desc()).limit(1)
        pb_res = await db.execute(pb_stmt)
        latest_run = pb_res.scalar_one_or_none()
        if latest_run:
            latest_run.status = "success"
            latest_run.completed_at = datetime.now(timezone.utc)
            latest_run.logs = {
                **(latest_run.logs or {}),
                "callback_action": audit_action,
                "callback_target": target,
                "ai_reason": payload.ai_reason,
                "human_approved_by": payload.human_approved_by,
            }
            await db.commit()
    except Exception as pb_err:
        logger.warning(f"[SOAR HANDLER] Lỗi cập nhật PlaybookRun: {pb_err}")

    # Ghi nhận thành công
    return {
        "message": "Callback processed successfully",
        "action_taken": audit_action,
        "target": target,
    }
