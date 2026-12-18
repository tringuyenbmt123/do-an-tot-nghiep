# ==============================================================================
# app/services/firewall_service.py - Quản lý chặn có thời hạn (TTL) & SSH pfSense
# ==============================================================================

import asyncio
import ipaddress
import logging
import os
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.firewall import IpBlocklist
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

# ====================== CẤU HÌNH PFSENSE SSH ======================
PFSENSE_HOST = os.getenv("PFSENSE_HOST", "192.168.221.221")
PFSENSE_PORT = int(os.getenv("PFSENSE_PORT", "22"))
PFSENSE_USER = os.getenv("PFSENSE_USER", "admin")
PFSENSE_PASS = os.getenv("PFSENSE_PASS", "pfsense")
DNSBL_FILE = "/var/unbound/pfb_dnsbl_SOAR.conf"
# ==================================================================

VALID_PFCTL_TABLES = ("SOAR_Phishing_BlockList", "SOAR_BlockList")

PROTECTED_IPS = {
    "127.0.0.1",
    "::1",
    PFSENSE_HOST,
    "8.8.8.8",
    "8.8.4.4",
    "1.1.1.1",
    "1.0.0.1",
    "9.9.9.9",
    "149.112.112.112",
    "208.67.222.222",
    "208.67.220.220",
}


def run_pfsense_ssh(command: str) -> dict:
    """Chạy lệnh SSH đồng bộ trên pfSense, trả về stdout+stderr."""
    try:
        import paramiko

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=PFSENSE_HOST,
            port=PFSENSE_PORT,
            username=PFSENSE_USER,
            password=PFSENSE_PASS,
            timeout=10,
            look_for_keys=False,
            allow_agent=False,
        )
        _, stdout, stderr = client.exec_command(command, timeout=15)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        exit_code = stdout.channel.recv_exit_status()
        client.close()
        return {"output": out, "error": err, "exit_code": exit_code, "command": command}
    except Exception as e:
        return {"output": "", "error": str(e), "exit_code": -1, "command": command}


async def run_pfsense_ssh_async(command: str) -> dict:
    """Wrapper chạy SSH không chặn event loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, run_pfsense_ssh, command)


def sanitize_domain(raw_target: str) -> str:
    """Chuẩn hóa URL hoặc domain thành domain thuần hợp lệ."""
    val = (raw_target or "").strip().lower()
    if not val:
        return ""
    if "://" in val:
        val = urlparse(val).netloc.lower()
    elif "/" in val:
        val = val.split("/")[0]
    val = val.split(":")[0].replace('"', "").replace("'", "").strip()
    if val.startswith("www."):
        val = val[4:]
    return val


def is_valid_ip(ip_str: str) -> bool:
    try:
        ipaddress.ip_address((ip_str or "").strip())
        return True
    except ValueError:
        return False


def is_protected_ip(ip_str: str) -> bool:
    return (ip_str or "").strip() in PROTECTED_IPS


async def ssh_unblock_ip(ip: str, table: str = "SOAR_Phishing_BlockList") -> dict:
    """Gỡ IP khỏi bảng pfctl trên pfSense qua SSH."""
    safe_ip = ip.strip()
    safe_table = table.strip() if table in VALID_PFCTL_TABLES else "SOAR_Phishing_BlockList"
    cmd = f"pfctl -t {safe_table} -T delete {safe_ip}"
    return await run_pfsense_ssh_async(cmd)


async def ssh_unblock_domain(domain: str, reload_unbound: bool = True) -> dict:
    """Xóa domain khỏi file DNS Sinkhole trên pfSense và reload Unbound nếu cần."""
    safe_domain = sanitize_domain(domain)
    if not safe_domain:
        return {"output": "", "error": "Domain không hợp lệ", "exit_code": -1, "command": ""}

    cmd = (
        f"grep -v '\"{safe_domain} ' {DNSBL_FILE} > {DNSBL_FILE}.tmp 2>/dev/null || true; "
        f"mv {DNSBL_FILE}.tmp {DNSBL_FILE}"
    )
    if reload_unbound:
        cmd += " && /usr/local/sbin/pfSsh.php playback svc restart unbound"
    return await run_pfsense_ssh_async(cmd)


async def record_block_entry(
    db: AsyncSession,
    target: str,
    target_type: str,
    table_name: str,
    reason: str = "",
    ttl_seconds: Optional[int] = None,
    alert_id: Optional[str] = None,
    approved_by: Optional[str] = None,
) -> Optional[IpBlocklist]:
    """Lưu hoặc cập nhật thời hạn chặn (TTL) vào bảng ip_blocklist."""
    clean_target = sanitize_domain(target) if target_type == "domain" else (target or "").strip()
    if not clean_target:
        return None

    effective_ttl = ttl_seconds if (ttl_seconds is not None and ttl_seconds > 0) else settings.FIREWALL_BLOCK_TTL_SECONDS
    now = datetime.utcnow()
    expires_at = now + timedelta(seconds=effective_ttl) if effective_ttl > 0 else None

    stmt = select(IpBlocklist).where(IpBlocklist.cidr == clean_target)
    entry = (await db.execute(stmt)).scalar_one_or_none()

    if entry:
        entry.target_type = target_type
        entry.table_name = table_name
        entry.reason = (reason or entry.reason or "")[:255]
        entry.ttl_seconds = effective_ttl
        entry.alert_id = alert_id or entry.alert_id
        entry.approved_by = approved_by or entry.approved_by
        entry.expires_at = expires_at
    else:
        entry = IpBlocklist(
            cidr=clean_target,
            target_type=target_type,
            table_name=table_name,
            reason=(reason or "Chặn tự động qua SOAR")[:255],
            ttl_seconds=effective_ttl,
            alert_id=alert_id or None,
            approved_by=approved_by or None,
            expires_at=expires_at,
            created_at=now,
        )
        db.add(entry)

    await db.commit()
    return entry


async def remove_block_record(db: AsyncSession, target: str) -> None:
    """Xóa bản ghi theo dõi TTL khi đã gỡ chặn thủ công."""
    clean = (target or "").strip()
    if not clean:
        return
    stmt = select(IpBlocklist).where(IpBlocklist.cidr == clean)
    entry = (await db.execute(stmt)).scalar_one_or_none()
    if entry:
        await db.delete(entry)
        await db.commit()


async def cleanup_expired_blocks() -> int:
    """
    Quét các IP/Domain đã quá hạn expires_at:
    - SSH vào pfSense để gỡ khỏi pfctl hoặc DNS Sinkhole (Unbound)
    - Xóa khỏi bảng ip_blocklist và ghi nhận AuditLog
    """
    now = datetime.utcnow()
    unblocked_count = 0

    async with AsyncSessionLocal() as db:
        stmt = select(IpBlocklist).where(
            IpBlocklist.expires_at.is_not(None),
            IpBlocklist.expires_at <= now,
        )
        expired_items = list((await db.execute(stmt)).scalars().all())
        if not expired_items:
            return 0

        domain_unblocked = False
        audit_service = AuditService(db)

        for item in expired_items:
            if item.target_type == "domain":
                res = await ssh_unblock_domain(item.cidr, reload_unbound=False)
                action_name = "auto_unblock_domain"
                if res["exit_code"] == 0:
                    domain_unblocked = True
            else:
                table = item.table_name if item.table_name in VALID_PFCTL_TABLES else "SOAR_BlockList"
                res = await ssh_unblock_ip(item.cidr, table=table)
                action_name = "auto_unblock_ip"

            if res["exit_code"] != 0 and res["exit_code"] != 1:
                # Lỗi kết nối SSH (-1) → giữ lại để thử gỡ ở chu kỳ kế tiếp
                logger.warning(
                    f"[FIREWALL TTL] Không thể SSH pfSense gỡ '{item.cidr}': {res.get('error') or res.get('output')}"
                )
                continue

            await audit_service.log_action(
                event_type="firewall_ttl_expired",
                source="system",
                action=action_name,
                actor="ttl_scheduler",
                payload_summary=(
                    f"Auto-unblocked {item.target_type} '{item.cidr}' ({item.table_name or 'N/A'}) "
                    f"after TTL {item.ttl_seconds or settings.FIREWALL_BLOCK_TTL_SECONDS}s expired."
                ),
                alert_id=item.alert_id or "",
            )
            await db.delete(item)
            await db.commit()
            unblocked_count += 1
            logger.info(f"[FIREWALL TTL] 🔓 Đã tự động gỡ chặn '{item.cidr}' (hết hạn TTL)")

        if domain_unblocked:
            reload_res = await run_pfsense_ssh_async("/usr/local/sbin/pfSsh.php playback svc restart unbound")
            if reload_res["exit_code"] != 0:
                logger.warning(f"[FIREWALL TTL] Lỗi reload Unbound sau auto-unblock: {reload_res.get('error')}")

    return unblocked_count
