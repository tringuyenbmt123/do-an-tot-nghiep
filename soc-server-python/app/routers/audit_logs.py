# ==============================================================================
# app/routers/audit_logs.py - Audit Logs Router
# Tương đương: internal/api/handlers/audit_handler.go
# ==============================================================================

import json
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.audit_service import AuditService
from app.middleware.auth import get_current_user

router = APIRouter(prefix="/api/v1/audit-logs", tags=["Audit Logs"])


def _serialize_audit_log(log) -> dict:
    """Chuẩn hóa AuditLog thành JSON đầy đủ các trường cho Frontend."""
    raw_summary = log.payload_summary
    if isinstance(raw_summary, dict):
        parts = []
        if raw_summary.get("rule_id"):
            parts.append(f"Rule: {raw_summary['rule_id']}")
        if raw_summary.get("event_type"):
            parts.append(f"Event: {raw_summary['event_type']}")
        if raw_summary.get("severity"):
            parts.append(f"Severity: {raw_summary['severity']}")
        details = " | ".join(parts) if parts else json.dumps(raw_summary, ensure_ascii=False)
    elif raw_summary is not None:
        details = str(raw_summary)
    else:
        details = ""

    target = log.related_agent_id or log.related_case_id or log.related_alert_id or ""
    created_iso = None
    if log.created_at:
        created_iso = log.created_at.isoformat() + ("Z" if log.created_at.tzinfo is None else "")

    status_val = "failed" if "fail" in details.lower() or "error" in details.lower() else "success"

    return {
        "id": log.id,
        "event_type": log.event_type,
        "source": log.source,
        "actor": log.actor,
        "action": log.action_taken,
        "action_taken": log.action_taken,
        "target": target,
        "status": status_val,
        "details": details,
        "confidence": float(log.confidence) if log.confidence is not None else 0.0,
        "related_alert_id": log.related_alert_id,
        "related_case_id": log.related_case_id,
        "related_agent_id": log.related_agent_id,
        "created_at": created_iso,
    }


@router.get("")
async def get_audit_logs(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=100),
    source: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    audit_service = AuditService(db)
    logs, total = await audit_service.get_audit_logs(
        page=page,
        page_size=limit,
        source=source or "",
        action=action or "",
    )

    return {
        "data": [_serialize_audit_log(l) for l in logs],
        "total": total,
        "page": page,
        "limit": limit,
    }
