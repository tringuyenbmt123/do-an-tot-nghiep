# ==============================================================================
# app/routers/ddos.py - DDoS Monitoring & Telemetry Summary Router
# ==============================================================================

import json
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.alert import Alert

router = APIRouter(prefix="/api/v1/ddos", tags=["DDoS"])


def _safe_parse_json(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("original"), str):
            try:
                orig = json.loads(data["original"])
                if isinstance(orig, dict):
                    merged = {**orig, **data}
                    return merged
            except Exception:
                pass
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _fetch_live_detector(timeout: float = 1.2) -> dict:
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:5000/api/combined_data",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
            dash = payload.get("dashboard") or {}
            metrics = payload.get("metrics") or {}
            return {
                "online": True,
                "status": payload.get("status", "Normal"),
                "total_traffic": dash.get("totalTraffic", "0M"),
                "ddos_alerts": dash.get("ddosAlerts", 0),
                "active_attacks": dash.get("activeAttacks", 0),
                "flow_bytes_s": metrics.get("flow_bytes_s", 0),
                "flow_packets_s": metrics.get("flow_packets_s", 0),
                "unique_sources": metrics.get("unique_sources", 0),
                "dashboard_url": "http://localhost:5000/dashboard/",
            }
    except Exception:
        return {
            "online": False,
            "status": "Offline",
            "total_traffic": "0M",
            "ddos_alerts": 0,
            "active_attacks": 0,
            "flow_bytes_s": 0,
            "flow_packets_s": 0,
            "unique_sources": 0,
            "dashboard_url": "http://localhost:5000/dashboard/",
        }


@router.get("/summary")
async def get_ddos_summary(
    db: AsyncSession = Depends(get_db),
    current_user: dict = Depends(get_current_user),
):
    stmt = (
        select(Alert)
        .where(
            Alert.deleted_at.is_(None),
            or_(
                Alert.event_type == "ddos_detected",
                Alert.title.ilike("%ddos%"),
                Alert.rule_id.ilike("%ddos%"),
            ),
        )
        .order_by(desc(Alert.created_at))
        .limit(500)
    )
    alerts = (await db.execute(stmt)).scalars().all()

    now = datetime.utcnow()
    last_24h_cutoff = now - timedelta(hours=24)

    total_alerts = len(alerts)
    last_24h = 0
    high_or_crit = 0
    resolved_count = 0

    ip_counter: Counter[str] = Counter()
    ip_last_seen: dict[str, str] = {}
    ip_attack_type: dict[str, str] = {}
    type_counter: Counter[str] = Counter()
    hourly_buckets: dict[str, int] = defaultdict(int)

    # Pre-fill last 24h buckets
    for h in range(23, -1, -1):
        dt = now - timedelta(hours=h)
        hourly_buckets[dt.strftime("%H:00")] = 0

    recent_alerts = []
    for a in alerts:
        payload = _safe_parse_json(a.raw_payload)
        src_ip = payload.get("src_ip") or payload.get("sourceIp") or "N/A"
        attack_type = payload.get("attack_type") or (a.title or "ddos_detected")
        if " - " in str(attack_type):
            attack_type = str(attack_type).split(" - ")[-1].strip()
        elif "]" in str(attack_type):
            attack_type = str(attack_type).split("]")[-1].strip()

        flow = payload.get("flow_features") or {}
        rate_pps = flow.get("Rate_pps") or payload.get("rate_pps")
        confidence = payload.get("confidence")

        sev = (a.severity or "").lower()
        if sev in ("high", "critical"):
            high_or_crit += 1
        if (a.status or "").lower() in ("resolved", "closed"):
            resolved_count += 1

        if a.created_at and a.created_at >= last_24h_cutoff:
            last_24h += 1
            bucket = a.created_at.strftime("%H:00")
            if bucket in hourly_buckets:
                hourly_buckets[bucket] += 1

        if src_ip and src_ip != "N/A":
            ip_counter[src_ip] += 1
            if src_ip not in ip_last_seen and a.created_at:
                ip_last_seen[src_ip] = a.created_at.isoformat()
            if src_ip not in ip_attack_type:
                ip_attack_type[src_ip] = str(attack_type)

        type_counter[str(attack_type)] += 1

        if len(recent_alerts) < 200:
            recent_alerts.append({
                "id": a.id,
                "title": a.title,
                "severity": a.severity,
                "status": a.status,
                "src_ip": src_ip,
                "target": payload.get("target") or "N/A",
                "attack_type": str(attack_type),
                "confidence": round(float(confidence) * 100, 1) if confidence is not None else None,
                "rate_pps": round(float(rate_pps), 1) if rate_pps is not None else None,
                "protocol": payload.get("protocol") or "TCP/UDP",
                "mitre_technique_id": a.mitre_technique_id or "T1498.001",
                "created_at": a.created_at.isoformat() if a.created_at else None,
            })

    top_sources = [
        {
            "ip": ip,
            "count": cnt,
            "attack_type": ip_attack_type.get(ip, "ddos_detected"),
            "last_seen": ip_last_seen.get(ip),
        }
        for ip, cnt in ip_counter.most_common(200)
    ]

    attack_types = [
        {"name": name, "value": cnt}
        for name, cnt in type_counter.most_common(8)
    ]

    timeline = [
        {"hour": hr, "count": cnt}
        for hr, cnt in hourly_buckets.items()
    ]

    live_detector = _fetch_live_detector()

    return {
        "kpis": {
            "total_alerts": total_alerts,
            "last_24h": last_24h,
            "high_critical": high_or_crit,
            "resolved_count": resolved_count,
            "unique_sources": len(ip_counter),
        },
        "live_detector": live_detector,
        "top_sources": top_sources,
        "attack_types": attack_types,
        "timeline": timeline,
        "recent_alerts": recent_alerts,
    }

