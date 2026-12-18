from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from pydantic import BaseModel
from typing import Optional
from app.database import get_db
from app.models.firewall import IpBlocklist
from app.models.user import User
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.firewall_service import (
    DNSBL_FILE,
    VALID_PFCTL_TABLES,
    cleanup_expired_blocks,
    remove_block_record,
    run_pfsense_ssh_async,
    sanitize_domain,
    ssh_unblock_domain,
    ssh_unblock_ip,
)
from app.config import settings
from app.middleware.auth import get_current_user

router = APIRouter(prefix="/api/v1/firewall", tags=["Firewall"])


def _format_ttl_meta(meta: Optional[IpBlocklist]) -> dict:
    """Chuẩn hóa thông tin TTL và lý do từ bảng ip_blocklist."""
    if not meta:
        return {"expires_at": None, "ttl_remaining_seconds": None, "reason_db": None}
    expires_iso = None
    remaining = None
    if meta.expires_at:
        expires_iso = meta.expires_at.isoformat() + ("Z" if meta.expires_at.tzinfo is None else "")
        remaining = max(0, int((meta.expires_at - datetime.utcnow()).total_seconds()))
    return {
        "expires_at": expires_iso,
        "ttl_remaining_seconds": remaining,
        "reason_db": meta.reason,
    }


async def _verify_unblock_password(db: AsyncSession, user: dict, password: str) -> None:
    """Xác thực mật khẩu người dùng hoặc admin trước khi cho phép gỡ chặn."""
    auth_service = AuthService(db)
    stmt = select(User).where((User.id == user.get("id")) | (User.username == user.get("username")))
    user_record = (await db.execute(stmt)).scalar_one_or_none()

    password_valid = False
    if user_record and auth_service.verify_password(password, user_record.password_hash):
        password_valid = True
    elif password == settings.admin_password:
        password_valid = True

    if not password_valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Mật khẩu xác thực không đúng! Vui lòng nhập đúng mật khẩu.",
        )


@router.get("/blocklist")
async def get_blocklist(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """
    Đọc trực tiếp danh sách IP bị chặn trên pfSense và ghép thông tin TTL từ DB:
    - SOAR_Phishing_BlockList: IP phân giải từ Phishing Domain
    - SOAR_BlockList: IP tấn công mạng / DDoS
    """
    cmd = (
        "echo '===PHISHING==='; pfctl -t SOAR_Phishing_BlockList -T show 2>/dev/null; "
        "echo '===ATTACK==='; pfctl -t SOAR_BlockList -T show 2>/dev/null"
    )
    result = await run_pfsense_ssh_async(cmd)
    out = result.get("output", "")

    db_rows = (
        await db.execute(select(IpBlocklist).where(IpBlocklist.target_type == "ip"))
    ).scalars().all()
    meta_map = {row.cidr: row for row in db_rows}

    items = []
    current_table = "SOAR_Phishing_BlockList"
    current_type = "Phishing Resolved IP"

    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        if line == "===PHISHING===":
            current_table = "SOAR_Phishing_BlockList"
            current_type = "Phishing IP"
            continue
        if line == "===ATTACK===":
            current_table = "SOAR_BlockList"
            current_type = "DDoS / Threat IP"
            continue

        ttl_info = _format_ttl_meta(meta_map.get(line))
        items.append({
            "cidr": line,
            "table": current_table,
            "type": current_type,
            "reason": ttl_info["reason_db"] or f"Chặn tự động qua SOAR ({current_table})",
            "expires_at": ttl_info["expires_at"],
            "ttl_remaining_seconds": ttl_info["ttl_remaining_seconds"],
            "source": "pfSense pfctl",
        })

    return {"data": items, "total": len(items)}


class UnblockIpRequest(BaseModel):
    ip: str
    table: Optional[str] = "SOAR_Phishing_BlockList"
    password: str
    reason: Optional[str] = "Gỡ chặn thủ công bởi chuyên viên SOC"


@router.post("/blocklist/unblock")
async def unblock_ip(
    req: UnblockIpRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Gỡ chặn IP khỏi bảng pfSense pfctl (yêu cầu mật khẩu xác thực) và ghi Audit Log."""
    await _verify_unblock_password(db, user, req.password)

    safe_ip = req.ip.strip()
    safe_table = req.table.strip() if req.table else "SOAR_Phishing_BlockList"
    if safe_table not in VALID_PFCTL_TABLES:
        raise HTTPException(status_code=400, detail="Bảng pfctl không hợp lệ")

    result = await ssh_unblock_ip(safe_ip, table=safe_table)
    if result["exit_code"] != 0 and result["error"]:
        raise HTTPException(status_code=500, detail=f"Lỗi khi xóa IP trên pfSense: {result['error']}")

    await remove_block_record(db, safe_ip)
    await AuditService(db).log_action(
        event_type="firewall_manual_unblock",
        source="analyst",
        action="unblock_ip",
        actor=user.get("username", "soc_analyst"),
        payload_summary=f"Unblocked IP {safe_ip} from {safe_table}. Reason: {req.reason}",
    )

    return {
        "success": True,
        "message": f"Đã gỡ chặn IP {safe_ip} khỏi bảng {safe_table} thành công.",
        "ip": safe_ip,
        "table": safe_table,
    }


@router.get("/domains")
async def get_blocked_domains(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Đọc danh sách domain đã bị DNS Sinkhole từ pfSense qua SSH và ghép TTL từ DB."""
    result = await run_pfsense_ssh_async(f"cat {DNSBL_FILE} 2>/dev/null || echo ''")
    if result["exit_code"] != 0 and not result["output"]:
        return {"data": [], "total": 0, "error": result["error"]}

    db_rows = (
        await db.execute(select(IpBlocklist).where(IpBlocklist.target_type == "domain"))
    ).scalars().all()
    meta_map = {row.cidr: row for row in db_rows}

    domains = []
    for line in result["output"].splitlines():
        line = line.strip()
        # Dòng mẫu: local-data: "an0r3w.qzz.io 60 IN A 192.168.10.1"
        if line.startswith("local-data:"):
            try:
                inner = line.split('"')[1]   # an0r3w.qzz.io 60 IN A 192.168.10.1
                parts = inner.split()
                domain = parts[0]
                sinkhole_ip = parts[-1] if len(parts) >= 5 else "N/A"
                ttl_info = _format_ttl_meta(meta_map.get(sanitize_domain(domain)))
                domains.append({
                    "domain": domain,
                    "sinkhole_ip": sinkhole_ip,
                    "reason": ttl_info["reason_db"] or "Phát hiện Phishing Domain qua SOAR",
                    "expires_at": ttl_info["expires_at"],
                    "ttl_remaining_seconds": ttl_info["ttl_remaining_seconds"],
                    "source": "pfBlockerNG/Unbound"
                })
            except Exception:
                continue

    return {"data": domains, "total": len(domains)}


class UnblockDomainRequest(BaseModel):
    domain: str
    password: str
    reason: Optional[str] = "Gỡ chặn thủ công bởi chuyên viên SOC"


@router.post("/domains/unblock")
async def unblock_domain(
    req: UnblockDomainRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Gỡ chặn domain khỏi pfSense DNS Sinkhole (yêu cầu xác thực mật khẩu) và ghi Audit Log."""
    await _verify_unblock_password(db, user, req.password)

    safe_domain = sanitize_domain(req.domain)
    if not safe_domain:
        raise HTTPException(status_code=400, detail="Domain không hợp lệ")

    result = await ssh_unblock_domain(safe_domain, reload_unbound=True)
    if result["exit_code"] != 0 and result["error"]:
        raise HTTPException(status_code=500, detail=f"Lỗi khi thực thi trên pfSense: {result['error']}")

    await remove_block_record(db, safe_domain)
    await AuditService(db).log_action(
        event_type="firewall_manual_unblock",
        source="analyst",
        action="unblock_domain",
        actor=user.get("username", "soc_analyst"),
        payload_summary=f"Unblocked domain {safe_domain} from DNSBL Unbound. Reason: {req.reason}",
    )

    return {
        "success": True,
        "message": f"Đã gỡ chặn domain {safe_domain} thành công và reload lại Unbound DNS.",
        "domain": safe_domain,
    }


@router.post("/cleanup-expired")
async def trigger_expired_unblock(user: dict = Depends(get_current_user)):
    """Kích hoạt kiểm tra và gỡ các mục chặn đã hết hạn TTL ngay lập tức."""
    count = await cleanup_expired_blocks()
    return {"success": True, "unblocked_count": count}


ALLOWED_PREFIXES = [
    "pfctl -t", "pfctl -s", "cat ", "grep ", "ls ", "echo ",
    "/usr/local/sbin/pfSsh.php", "unbound-control",
    "ps aux", "netstat", "ifconfig", "df ", "uptime", "uname",
]

DANGEROUS_PATTERNS = [
    "rm ", "mkfs", "dd ", "; rm", "&& rm", "| rm",
    "reboot", "shutdown", "halt", "init 0",
    "> /etc", "> /bin", "> /usr",
]


class SSHCommandRequest(BaseModel):
    command: str
    confirm: Optional[bool] = False


@router.post("/ssh")
async def run_pfsense_ssh(req: SSHCommandRequest, user: dict = Depends(get_current_user)):
    """Chạy lệnh pfSense qua SSH trực tiếp từ giao diện SOC Console."""
    cmd = req.command.strip()

    for bad in DANGEROUS_PATTERNS:
        if bad.lower() in cmd.lower():
            raise HTTPException(status_code=400, detail=f"Lệnh bị từ chối: chứa cú pháp nguy hiểm '{bad}'")

    allowed = any(cmd.startswith(p) for p in ALLOWED_PREFIXES)
    if not allowed and not req.confirm:
        raise HTTPException(
            status_code=400,
            detail="Lệnh không nằm trong danh sách cho phép. Đặt confirm=true để chạy lệnh tùy ý."
        )

    result = await run_pfsense_ssh_async(cmd)
    return result
