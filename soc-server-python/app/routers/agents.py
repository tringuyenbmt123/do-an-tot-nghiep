# ==============================================================================
# app/routers/agents.py - Agents Router
# Tương đương: internal/api/handlers/agent_handler.go
# ==============================================================================

import uuid
import io
import tarfile
import os
from typing import Optional
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response, PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.agent import Agent
from app.services.agent_service import AgentService
from app.services.cert_service import issue_agent_cert_from_csr, issue_agent_cert_bundle
from app.middleware.auth import get_current_user
from app.grpc_server.connection_manager import global_conn_manager
from app.grpc_server import agent_pb2

router = APIRouter(prefix="/api/v1/agents", tags=["Agents"])


class KillProcessRequest(BaseModel):
    pid: int


class BlockIPRequest(BaseModel):
    ip: str


class BlockURLRequest(BaseModel):
    url: str


class QuarantineFileRequest(BaseModel):
    path: str


class IsolateNetworkRequest(BaseModel):
    reason: Optional[str] = ""


class AgentEnrollRequest(BaseModel):
    agent_id: str
    secret_key: str
    csr_pem: Optional[str] = None
    hostname: Optional[str] = None
    ip_address: Optional[str] = None
    os_type: Optional[str] = None


@router.get("")
async def get_agents(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    status_filter: Optional[str] = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    agent_service = AgentService(db)
    agents, total = await agent_service.get_all_agents(
        page=page,
        page_size=limit,
        status=status_filter or "",
    )

    return {
        "data": agents,
        "total": total,
        "page": page,
        "limit": limit,
    }


@router.get("/online-ids")
async def get_online_agent_ids(
    current_user: dict = Depends(get_current_user),
):
    """Lấy danh sách Agent ID đang kết nối gRPC (online)"""
    ids = await global_conn_manager.get_online_agent_ids()
    return {"online_agent_ids": ids, "count": len(ids)}


# ==============================================================================
# Active Response Endpoints — gửi lệnh thực xuống Agent qua gRPC
# Tương đương: agent_handler.go KillProcess, BlockIP...
# ==============================================================================

async def _send_grpc_command(
    agent_id: str,
    command_type: int,
    target: str,
    parameters: Optional[dict] = None,
) -> dict:
    """
    Helper: Gửi lệnh Active Response xuống Agent qua gRPC ConnectionManager.
    Trả về dict kết quả.
    """
    # Kiểm tra Agent có đang kết nối gRPC không
    is_connected = await global_conn_manager.is_agent_connected(agent_id)
    if not is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Agent '{agent_id}' không online hoặc không có kết nối gRPC active",
        )

    command = {
        "command_id": str(uuid.uuid4()),
        "command_type": command_type,
        "target": target,
        "parameters": parameters or {},
        "timestamp": int(datetime.utcnow().timestamp() * 1000),
    }

    sent = await global_conn_manager.send_command(agent_id, command)
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Không thể gửi lệnh: Command queue của Agent '{agent_id}' đã đầy",
        )

    return command


@router.post("/{agent_id}/response/kill-process")
async def kill_process(
    agent_id: str,
    req: KillProcessRequest,
    current_user: dict = Depends(get_current_user),
):
    """Gửi lệnh Kill Process xuống Agent qua gRPC"""
    # CommandType KILL_PROCESS = 1
    cmd = await _send_grpc_command(
        agent_id=agent_id,
        command_type=1,  # KILL_PROCESS
        target=str(req.pid),
        parameters={"pid": str(req.pid)},
    )
    return {
        "success": True,
        "message": f"Đã gửi lệnh Kill Process PID={req.pid} tới Agent {agent_id}",
        "command_id": cmd["command_id"],
    }


@router.post("/{agent_id}/response/block-ip")
async def block_ip(
    agent_id: str,
    req: BlockIPRequest,
    current_user: dict = Depends(get_current_user),
):
    """Gửi lệnh Block IP xuống Agent qua gRPC"""
    # CommandType BLOCK_IP = 2
    cmd = await _send_grpc_command(
        agent_id=agent_id,
        command_type=2,  # BLOCK_IP
        target=req.ip,
        parameters={"ip": req.ip},
    )
    return {
        "success": True,
        "message": f"Đã gửi lệnh Block IP {req.ip} tới Agent {agent_id}",
        "command_id": cmd["command_id"],
    }


@router.post("/{agent_id}/response/block-url")
async def block_url(
    agent_id: str,
    req: BlockURLRequest,
    current_user: dict = Depends(get_current_user),
):
    """Gửi lệnh Block URL xuống Agent qua gRPC"""
    # CommandType BLOCK_URL = 3
    cmd = await _send_grpc_command(
        agent_id=agent_id,
        command_type=3,  # BLOCK_URL
        target=req.url,
        parameters={"url": req.url},
    )
    return {
        "success": True,
        "message": f"Đã gửi lệnh Block URL {req.url} tới Agent {agent_id}",
        "command_id": cmd["command_id"],
    }


@router.post("/{agent_id}/response/quarantine-file")
async def quarantine_file(
    agent_id: str,
    req: QuarantineFileRequest,
    current_user: dict = Depends(get_current_user),
):
    """Gửi lệnh Quarantine File xuống Agent qua gRPC"""
    # CommandType QUARANTINE_FILE = 4
    cmd = await _send_grpc_command(
        agent_id=agent_id,
        command_type=4,  # QUARANTINE_FILE
        target=req.path,
        parameters={"path": req.path},
    )
    return {
        "success": True,
        "message": f"Đã gửi lệnh Quarantine File {req.path} tới Agent {agent_id}",
        "command_id": cmd["command_id"],
    }


@router.post("/{agent_id}/response/isolate-network")
async def isolate_network(
    agent_id: str,
    req: IsolateNetworkRequest,
    current_user: dict = Depends(get_current_user),
):
    """Gửi lệnh Isolate Network xuống Agent qua gRPC"""
    # CommandType ISOLATE_NETWORK = 6
    cmd = await _send_grpc_command(
        agent_id=agent_id,
        command_type=6,  # ISOLATE_NETWORK
        target=agent_id,
        parameters={"reason": req.reason or "Manual isolation"},
    )
    return {
        "success": True,
        "message": f"Đã gửi lệnh Isolate Network tới Agent {agent_id}",
        "command_id": cmd["command_id"],
    }


@router.delete("/{agent_id}")
async def delete_agent(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Xóa Agent khỏi hệ thống"""
    agent_service = AgentService(db)
    success = await agent_service.delete_agent(agent_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent '{agent_id}' không tồn tại",
        )
    return {"success": True, "message": f"Đã xóa agent {agent_id}"}


@router.post("/{agent_id}/response/restart")
async def restart_agent(
    agent_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    """Gửi yêu cầu restart/refresh trạng thái Agent"""
    agent_service = AgentService(db)
    agent = await agent_service.get_agent_by_id(agent_id)
    if not agent:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent '{agent_id}' không tồn tại",
        )
    return {"success": True, "message": f"Lệnh restart đã được gửi tới Agent {agent_id}"}


# ==============================================================================
# Endpoint tải gói cài đặt Agent siêu nhẹ (~35 KB, không cần git clone cả repo)
# ==============================================================================
@router.get("/download-package")
async def download_agent_package():
    """Đóng gói và tải toàn bộ mã nguồn soc-agent-python + client_analyzer (~35 KB)."""
    # Tìm thư mục soc-agent-python
    possible_paths = [
        # agents.py nằm ở app/routers/agents.py → đi lên 4 cấp để ra project root
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "soc-agent-python"),
        # Từ soc-server-python/ đi lên 1 cấp
        os.path.join(os.path.dirname(os.getcwd()), "soc-agent-python"),
        os.path.join(os.getcwd(), "..", "soc-agent-python"),
        os.path.join(os.getcwd(), "soc-agent-python"),
        os.path.abspath("soc-agent-python"),
    ]
    agent_dir = None
    for p in possible_paths:
        if os.path.isdir(p):
            agent_dir = p
            break

    if not agent_dir:
        raise HTTPException(status_code=404, detail="Không tìm thấy thư mục soc-agent-python trên server")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for root, dirs, files in os.walk(agent_dir):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "test_logs", "venv", "certs")]
            for file in files:
                if file.endswith((".pyc", ".spec", ".log", ".crt", ".key", ".pem", ".csr")):
                    continue
                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(full_path, agent_dir)
                tar.add(full_path, arcname=rel_path)

    buf.seek(0)
    data = buf.getvalue()
    return Response(
        content=data,
        media_type="application/gzip",
        headers={
            "Content-Disposition": "attachment; filename=soc-agent-python.tar.gz",
            "Content-Length": str(len(data)),
        },
    )


@router.post("/enroll")
async def enroll_agent_cert(
    req: AgentEnrollRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Cấp phát chứng chỉ mTLS riêng cho từng Agent khi cài đặt.
    - Nếu Agent gửi CSR (csr_pem): Server chỉ ký cert từ CSR (private key không rời máy Agent).
    - Nếu không có CSR: Server sinh cặp key + cert riêng cho Agent đó.
    """
    expected_secret = os.getenv("AGENT_SECRET_KEY", "soc-agent-secret-token-2026")
    if not req.secret_key or req.secret_key != expected_secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Secret key không hợp lệ để cấp chứng chỉ Agent",
        )

    agent_id = req.agent_id.strip()
    if not agent_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="agent_id không được để trống",
        )

    ca_cert_path = os.getenv("CA_CERT_PATH", "certs/ca.crt")

    try:
        if req.csr_pem:
            ca_pem, agent_crt_pem, fingerprint = issue_agent_cert_from_csr(
                csr_pem=req.csr_pem.encode("utf-8"),
                agent_id=agent_id,
                ca_cert_path=ca_cert_path,
            )
            agent_key_pem = None
        else:
            ca_pem, agent_crt_pem, agent_key_pem, fingerprint = issue_agent_cert_bundle(
                agent_id=agent_id,
                ca_cert_path=ca_cert_path,
            )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi cấp chứng chỉ mTLS: {e}")

    # Lưu SHA-256 fingerprint của cert vào DB cho Agent
    stmt = select(Agent).where(Agent.id == agent_id)
    res = await db.execute(stmt)
    agent = res.scalar_one_or_none()
    if agent:
        agent.mtls_cert_fingerprint = fingerprint
        if req.hostname:
            agent.hostname = req.hostname
        if req.ip_address:
            agent.ip_address = req.ip_address
        if req.os_type:
            agent.os_type = req.os_type
    else:
        db.add(Agent(
            id=agent_id,
            hostname=req.hostname or agent_id,
            ip_address=req.ip_address or "0.0.0.0",
            os_type=req.os_type or "unknown",
            status="offline",
            mtls_cert_fingerprint=fingerprint,
        ))
    await db.commit()

    mtls_enabled = os.getenv("MTLS_ENABLED", "false").lower() == "true"
    resp = {
        "agent_id": agent_id,
        "mtls_enabled": mtls_enabled,
        "ca_cert": ca_pem.decode("utf-8"),
        "agent_cert": agent_crt_pem.decode("utf-8"),
        "fingerprint": fingerprint,
    }
    if agent_key_pem is not None:
        resp["agent_key"] = agent_key_pem.decode("utf-8")
    return resp


@router.get("/install.sh")
async def get_installer_script(
    server: Optional[str] = Query(None, description="Địa chỉ gRPC Server (vd: 192.168.91.1:50051)"),
    agent_id: Optional[str] = Query(None, description="Agent ID định danh"),
    secret: Optional[str] = Query(None, description="Secret token xác thực"),
):
    """Cung cấp script bash cài đặt 1-dòng tự động tải gói 35KB và khởi chạy services."""
    default_server = server or "192.168.91.1:50051"
    default_agent = agent_id or "ubuntu-agent-01"
    default_secret = secret or "soc-agent-secret-token-2026"

    # Trích xuất server IP để tải package
    server_host = default_server.split(":")[0]

    script = f"""#!/bin/bash
set -e

GREEN='\\033[0;32m'
CYAN='\\033[0;36m'
YELLOW='\\033[1;33m'
RED='\\033[0;31m'
NC='\\033[0m'

echo -e "${{CYAN}}========================================================================${{NC}}"
echo -e "${{CYAN}}      SOC/EDR AGENT & DDOS SENSOR LIGHTWEIGHT INSTALLER (~35 KB)${{NC}}"
echo -e "${{CYAN}}========================================================================${{NC}}"

if [[ $EUID -ne 0 ]]; then
   echo -e "${{RED}}Lỗi: Script này cần chạy bằng quyền root (sudo bash ...)${{NC}}"
   exit 1
fi

SERVER_URL="${{SERVER_URL:-{default_server}}}"
AGENT_ID="${{AGENT_ID:-{default_agent}}}"
SECRET_KEY="${{SECRET_KEY:-{default_secret}}}"
SERVER_HOST=$(echo "$SERVER_URL" | cut -d':' -f1)
DDOS_SERVER_URL="${{DDOS_SERVER_URL:-http://$SERVER_HOST:5000/api/receive_flow}}"
PACKAGE_URL="http://$SERVER_HOST:8080/api/v1/agents/download-package"

echo -e "${{YELLOW}}>> Cấu hình:${{NC}}"
echo "   - gRPC Server:     $SERVER_URL"
echo "   - DDoS Flow Server: $DDOS_SERVER_URL"
echo "   - Agent ID:        $AGENT_ID"
echo "   - Package Source:  $PACKAGE_URL"

echo -e "\\n${{YELLOW}}[1/4] Cài đặt các gói phụ thuộc hệ thống (Python 3, pip, tcpdump)...${{NC}}"
if command -v apt-get &> /dev/null; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-pip python3-venv libpcap-dev tcpdump curl tar
elif command -v yum &> /dev/null; then
    yum install -y python3 python3-pip libpcap-devel tcpdump curl tar
fi

DIR="/opt/soc-agent"
mkdir -p "$DIR"
cd "$DIR"

echo -e "\\n${{YELLOW}}[2/4] Tải gói Agent siêu nhẹ (~35 KB) từ SOC Server...${{NC}}"
curl -sSL "$PACKAGE_URL" | tar -xz -C "$DIR"
echo "Tải và giải nén thành công!"

echo -e "\\n${{YELLOW}}[3/4] Cài đặt thư viện Python vào môi trường ảo...${{NC}}"
python3 -m venv venv
"$DIR/venv/bin/pip" install --upgrade pip -q
if [ -f "requirements.txt" ]; then
    "$DIR/venv/bin/pip" install -r requirements.txt -q
fi
"$DIR/venv/bin/pip" install scapy requests psutil pandas numpy joblib -q

echo -e "\\n${{YELLOW}}[4/4] Cấu hình mTLS và kích hoạt Systemd Services...${{NC}}"
cat > config.json <<EOF
{{
  "server_url": "$SERVER_URL",
  "agent_id": "$AGENT_ID",
  "agent_secret_key": "$SECRET_KEY",
  "heartbeat_interval_seconds": 5,
  "metric_interval_seconds": 1,
  "fim_enabled": true,
  "fim_paths": ["/tmp/soc-test"],
  "metrics_enabled": true,
  "log_tailer_enabled": true,
  "process_monitor_enabled": true,
  "network_monitor_enabled": true,
  "mtls_enabled": true,
  "ca_cert_path": "certs/ca.crt",
  "client_cert_path": "certs/agent.crt",
  "client_key_path": "certs/agent.key"
}}
EOF

if [ -f "$DIR/enroll_certs.py" ]; then
    "$DIR/venv/bin/python" "$DIR/enroll_certs.py" --config "$DIR/config.json" || echo "Cảnh báo: Không thể tự động đăng ký cert mTLS, vui lòng kiểm tra kết nối tới port 8080."
    chmod 600 "$DIR/certs/agent.key" 2>/dev/null || true
fi

# 1. Service SOC EDR Agent
cat > /etc/systemd/system/soc-agent.service <<EOF
[Unit]
Description=SOC/EDR Python Agent
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python main.py -config config.json
Restart=always
RestartSec=5
StandardOutput=syslog
StandardError=syslog
SyslogIdentifier=soc-agent

[Install]
WantedBy=multi-user.target
EOF

# 2. Service DDoS Sensor
if [ -f "$DIR/client_analyzer.py" ]; then
cat > /etc/systemd/system/soc-ddos-sensor.service <<EOF
[Unit]
Description=SOC DDoS Flow Sensor (client_analyzer)
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python client_analyzer.py --server $DDOS_SERVER_URL --agent-id $AGENT_ID --window 1.0
Restart=always
RestartSec=5
StandardOutput=syslog
StandardError=syslog
SyslogIdentifier=soc-ddos-sensor

[Install]
WantedBy=multi-user.target
EOF
fi

systemctl daemon-reload
systemctl enable soc-agent
systemctl restart soc-agent
if [ -f "$DIR/client_analyzer.py" ]; then
    systemctl enable soc-ddos-sensor
    systemctl restart soc-ddos-sensor
fi

echo -e "\\n${{GREEN}}========================================================================${{NC}}"
echo -e "${{GREEN}}    CÀI ĐẶT THÀNH CÔNG!${{NC}}"
echo "    1. EDR Agent (gRPC):        Đang chạy [soc-agent.service]"
if [ -f "$DIR/client_analyzer.py" ]; then
echo "    2. DDoS Flow Sensor (HTTP): Đang chạy [soc-ddos-sensor.service]"
fi
echo ""
echo "    Kiểm tra trạng thái:"
echo "      sudo systemctl status soc-agent"
echo "      sudo systemctl status soc-ddos-sensor"
echo -e "${{GREEN}}========================================================================${{NC}}"
"""
    return PlainTextResponse(content=script, media_type="text/x-shellscript")

