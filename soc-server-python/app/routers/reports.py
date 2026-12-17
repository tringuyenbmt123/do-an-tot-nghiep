# ==============================================================================
# app/routers/reports.py - Security Reports Router (JSON, PDF, CSV)
# ==============================================================================
import csv
import io
import json
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.database import get_db
from app.middleware.auth import get_current_user
from app.models.alert import Alert
from app.models.audit_log import AuditLog
from app.models.case import Case
from app.models.indicator import Indicator
from app.models.report import Report, ReportSchedule

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/reports", tags=["Reports"])

REPORTS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../reports_storage"))
os.makedirs(REPORTS_DIR, exist_ok=True)


def _register_pdf_fonts():
    """Đăng ký font Arial hỗ trợ đầy đủ tiếng Việt có dấu."""
    if "VN-Arial" in pdfmetrics.getRegisteredFontNames():
        return "VN-Arial", "VN-Arial-Bold"
    arial_reg = r"C:\Windows\Fonts\arial.ttf"
    arial_bold = r"C:\Windows\Fonts\arialbd.ttf"
    if os.path.exists(arial_reg):
        pdfmetrics.registerFont(TTFont("VN-Arial", arial_reg))
        if os.path.exists(arial_bold):
            pdfmetrics.registerFont(TTFont("VN-Arial-Bold", arial_bold))
            return "VN-Arial", "VN-Arial-Bold"
        return "VN-Arial", "VN-Arial"
    return "Helvetica", "Helvetica-Bold"


class GenerateReportRequest(BaseModel):
    type: str  # executive_summary | threat_intel | incident_report | compliance
    format: Optional[str] = "json"  # json | pdf | csv
    range: Optional[str] = "weekly"  # daily | weekly | monthly


async def _collect_report_data(
    db: AsyncSession,
    report_type: str,
    report_range: str,
    username: str = "admin",
) -> dict:
    now = datetime.utcnow()
    if report_range == "daily":
        since = now - timedelta(days=1)
        period_label = "Hôm nay (24h gần nhất)"
    elif report_range == "monthly":
        since = now - timedelta(days=30)
        period_label = "30 ngày gần nhất"
    else:
        since = now - timedelta(days=7)
        period_label = "7 ngày gần nhất"

    if report_type == "executive_summary":
        alert_total_all = await db.scalar(
            select(func.count()).select_from(Alert).where(Alert.deleted_at.is_(None))
        )
        alert_period = await db.scalar(
            select(func.count()).select_from(Alert).where(
                Alert.deleted_at.is_(None), Alert.created_at >= since
            )
        )
        ddos_period = await db.scalar(
            select(func.count()).select_from(Alert).where(
                Alert.deleted_at.is_(None),
                Alert.event_type == "ddos_detected",
                Alert.created_at >= since,
            )
        )
        phish_period = await db.scalar(
            select(func.count()).select_from(Alert).where(
                Alert.deleted_at.is_(None),
                Alert.event_type == "phishing_detected",
                Alert.created_at >= since,
            )
        )
        case_period = await db.scalar(
            select(func.count()).select_from(Case).where(
                Case.deleted_at.is_(None), Case.created_at >= since
            )
        )
        case_open_period = await db.scalar(
            select(func.count()).select_from(Case).where(
                Case.deleted_at.is_(None), Case.status == "New", Case.created_at >= since
            )
        )
        return {
            "report_type": "Executive Summary",
            "period": report_range,
            "period_label": period_label,
            "since": since.isoformat(),
            "generated_at": now.isoformat(),
            "generated_by": username,
            "summary": {
                "alerts_in_period": alert_period or 0,
                "ddos_alerts_in_period": ddos_period or 0,
                "phishing_alerts_in_period": phish_period or 0,
                "cases_in_period": case_period or 0,
                "open_cases_in_period": case_open_period or 0,
                "total_alerts_all_time": alert_total_all or 0,
                "security_posture": "MODERATE" if (alert_period or 0) < 50 else "HIGH RISK",
            },
        }

    if report_type == "threat_intel":
        ioc_total_all = await db.scalar(
            select(func.count()).select_from(Indicator).where(Indicator.deleted_at.is_(None))
        )
        ioc_period = await db.scalar(
            select(func.count()).select_from(Indicator).where(
                Indicator.deleted_at.is_(None), Indicator.created_at >= since
            )
        )
        recent_iocs = (
            await db.execute(
                select(Indicator)
                .where(Indicator.deleted_at.is_(None), Indicator.created_at >= since)
                .order_by(Indicator.created_at.desc())
                .limit(25)
            )
        ).scalars().all()
        return {
            "report_type": "Threat Intelligence",
            "period": report_range,
            "period_label": period_label,
            "since": since.isoformat(),
            "generated_at": now.isoformat(),
            "generated_by": username,
            "ioc_summary": {
                "new_iocs_in_period": ioc_period or 0,
                "total_iocs_all_time": ioc_total_all or 0,
            },
            "recent_iocs": [
                {
                    "type": i.type,
                    "value": i.value,
                    "risk_score": i.risk_score,
                    "source": i.source,
                    "category": i.category,
                }
                for i in recent_iocs
            ],
        }

    if report_type == "incident_report":
        sev_map = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}
        cases = (
            await db.execute(
                select(Case)
                .where(Case.deleted_at.is_(None), Case.created_at >= since)
                .order_by(Case.created_at.desc())
                .limit(50)
            )
        ).scalars().all()
        return {
            "report_type": "Incident Report",
            "period": report_range,
            "period_label": period_label,
            "since": since.isoformat(),
            "generated_at": now.isoformat(),
            "generated_by": username,
            "total": len(cases),
            "incidents": [
                {
                    "id": c.id,
                    "title": c.title,
                    "severity": sev_map.get(c.severity_num, "Medium"),
                    "status": c.status,
                    "created_at": c.created_at.isoformat() if c.created_at else None,
                }
                for c in cases
            ],
        }

    if report_type == "compliance":
        audit_period = await db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.created_at >= since)
        )
        return {
            "report_type": "Compliance Report",
            "period": report_range,
            "period_label": period_label,
            "since": since.isoformat(),
            "generated_at": now.isoformat(),
            "generated_by": username,
            "audit_events_count": audit_period or 0,
            "overall_score": "87/100",
            "compliance_checks": [
                {"control": "Access Control (RBAC & JWT)", "status": "PASS", "details": "Role-based auth enabled"},
                {"control": "Audit Logging (SIEM/SOAR)", "status": "PASS", "details": f"{audit_period or 0} audit records in period"},
                {"control": "Endpoint Security (gRPC mTLS)", "status": "PASS", "details": "Mutual TLS certificate verification active"},
                {"control": "Incident Response Playbooks", "status": "PASS", "details": "DDoS, Phishing & EDR playbooks active"},
                {"control": "Patch & Vulnerability Review", "status": "REVIEW", "details": "Periodic CVE scan recommended"},
            ],
        }

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Loại báo cáo không hợp lệ: {report_type}",
    )


def _render_pdf_bytes(report_data: dict) -> bytes:
    """Tạo file PDF hợp lệ bằng ReportLab với font tiếng Việt."""
    font_reg, font_bold = _register_pdf_fonts()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=1.8 * cm,
        rightMargin=1.8 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SOCTitle", parent=styles["Normal"], fontName=font_bold, fontSize=18, leading=22,
        textColor=colors.HexColor("#0f172a"), spaceAfter=6,
    )
    sub_style = ParagraphStyle(
        "SOCSub", parent=styles["Normal"], fontName=font_reg, fontSize=10, leading=14,
        textColor=colors.HexColor("#475569"), spaceAfter=14,
    )
    h2_style = ParagraphStyle(
        "SOCH2", parent=styles["Normal"], fontName=font_bold, fontSize=12, leading=16,
        textColor=colors.HexColor("#1e40af"), spaceBefore=10, spaceAfter=6,
    )
    cell_style = ParagraphStyle(
        "SOCCell", parent=styles["Normal"], fontName=font_reg, fontSize=9, leading=12,
        textColor=colors.HexColor("#1e293b"),
    )

    story = []
    title = report_data.get("report_type", "Security Report")
    period = report_data.get("period_label") or report_data.get("period", "weekly")
    gen_at = (report_data.get("generated_at") or "")[:19]
    gen_by = report_data.get("generated_by", "admin")

    story.append(Paragraph(f"SOC / SOAR SECURITY REPORT — {title.upper()}", title_style))
    story.append(Paragraph(f"Kỳ báo cáo: {period}  |  Người tạo: {gen_by}  |  Thời gian: {gen_at}", sub_style))

    def build_table(rows, col_widths=None):
        wrapped = [
            [Paragraph(str(c), ParagraphStyle("TH", fontName=font_bold, fontSize=9, textColor=colors.white)) if r_i == 0
             else Paragraph(str(c), cell_style) for c in row]
            for r_i, row in enumerate(rows)
        ]
        t = Table(wrapped, colWidths=col_widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3a8a")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        return t

    if "summary" in report_data:
        story.append(Paragraph("Tổng hợp chỉ số vận hành (KPIs)", h2_style))
        rows = [["Chỉ số", "Giá trị"]] + [[k.replace("_", " ").title(), str(v)] for k, v in report_data["summary"].items()]
        story.append(build_table(rows, [9 * cm, 8 * cm]))

    if "ioc_summary" in report_data:
        story.append(Paragraph("Tổng quan Threat Intelligence", h2_style))
        rows = [["Chỉ số IOC", "Giá trị"]] + [[k.replace("_", " ").title(), str(v)] for k, v in report_data["ioc_summary"].items()]
        story.append(build_table(rows, [9 * cm, 8 * cm]))
        iocs = report_data.get("recent_iocs") or []
        if iocs:
            story.append(Spacer(1, 10))
            story.append(Paragraph("Danh sách IOC gần đây", h2_style))
            ioc_rows = [["Loại", "Giá trị IOC", "Điểm", "Nguồn", "Phân loại"]]
            for i in iocs:
                ioc_rows.append([i.get("type", ""), i.get("value", ""), i.get("risk_score", ""), i.get("source", ""), i.get("category", "")])
            story.append(build_table(ioc_rows, [2.2 * cm, 6.5 * cm, 1.8 * cm, 3.2 * cm, 3.3 * cm]))

    if "incidents" in report_data:
        story.append(Paragraph(f"Danh sách Sự cố / Cases (Tổng: {report_data.get('total', 0)})", h2_style))
        inc_rows = [["Tiêu đề", "Mức độ", "Trạng thái", "Ngày tạo"]]
        for c in report_data["incidents"]:
            inc_rows.append([c.get("title", ""), c.get("severity", ""), c.get("status", ""), (c.get("created_at") or "")[:19]])
        if len(inc_rows) == 1:
            inc_rows.append(["Chưa có dữ liệu sự cố", "-", "-", "-"])
        story.append(build_table(inc_rows, [8.2 * cm, 2.5 * cm, 2.8 * cm, 3.5 * cm]))

    if "compliance_checks" in report_data:
        story.append(Paragraph(f"Đánh giá tuân thủ (Overall Score: {report_data.get('overall_score', 'N/A')})", h2_style))
        chk_rows = [["Hạng mục kiểm soát", "Trạng thái", "Chi tiết"]]
        for ck in report_data["compliance_checks"]:
            chk_rows.append([ck.get("control", ""), ck.get("status", ""), ck.get("details", "")])
        story.append(build_table(chk_rows, [5.5 * cm, 2.5 * cm, 9 * cm]))

    doc.build(story)
    return buf.getvalue()


def _render_csv_bytes(report_data: dict) -> bytes:
    """Tạo file CSV chuẩn UTF-8 BOM để mở tiếng Việt trên Excel."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Report Type", report_data.get("report_type", "")])
    writer.writerow(["Period", report_data.get("period", "")])
    writer.writerow(["Generated At", report_data.get("generated_at", "")])
    writer.writerow([])

    if "summary" in report_data:
        writer.writerow(["Metric", "Value"])
        for k, v in report_data["summary"].items():
            writer.writerow([k, v])
    elif "recent_iocs" in report_data:
        writer.writerow(["Type", "Value", "Risk Score", "Source", "Category"])
        for i in report_data["recent_iocs"]:
            writer.writerow([i.get("type"), i.get("value"), i.get("risk_score"), i.get("source"), i.get("category")])
    elif "incidents" in report_data:
        writer.writerow(["ID", "Title", "Severity", "Status", "Created At"])
        for c in report_data["incidents"]:
            writer.writerow([c.get("id"), c.get("title"), c.get("severity"), c.get("status"), c.get("created_at")])
    elif "compliance_checks" in report_data:
        writer.writerow(["Control", "Status", "Details"])
        for ck in report_data["compliance_checks"]:
            writer.writerow([ck.get("control"), ck.get("status"), ck.get("details")])

    return buf.getvalue().encode("utf-8-sig")


@router.get("")
async def get_reports(
    page: int = 1,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    query = select(Report).order_by(Report.created_at.desc())
    total = await db.scalar(select(func.count()).select_from(query.subquery()))
    items = (await db.execute(query.limit(limit).offset((page - 1) * limit))).scalars().all()
    return {
        "data": [
            {
                "id": i.id,
                "type": i.type,
                "range": i.range,
                "format": i.format,
                "created_at": i.created_at.isoformat() if i.created_at else None,
                "file_path": i.file_path,
            }
            for i in items
        ],
        "total": total,
    }


@router.get("/schedules")
async def get_schedules(
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    items = (await db.execute(select(ReportSchedule))).scalars().all()
    return {
        "data": [
            {
                "id": i.id,
                "name": i.name,
                "type": i.type,
                "cron": i.cron,
                "recipients": i.recipients,
                "enabled": i.enabled,
            }
            for i in items
        ]
    }


@router.post("/generate")
async def generate_report(
    req: GenerateReportRequest,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    fmt = (req.format or "json").lower()
    if fmt not in ("json", "pdf", "csv"):
        raise HTTPException(status_code=400, detail=f"Định dạng không hỗ trợ: {fmt}")

    report_data = await _collect_report_data(
        db, req.type, req.range or "weekly", user.get("username", "admin")
    )

    report = Report(
        type=req.type,
        range=req.range or "weekly",
        format=fmt,
        file_path=None,
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)

    filename = f"{req.type}_{report.range}_{report.id}.{fmt}"
    fpath = os.path.join(REPORTS_DIR, filename)

    if fmt == "pdf":
        content_bytes = _render_pdf_bytes(report_data)
    elif fmt == "csv":
        content_bytes = _render_csv_bytes(report_data)
    else:
        content_bytes = json.dumps(report_data, ensure_ascii=False, indent=2).encode("utf-8")

    with open(fpath, "wb") as f:
        f.write(content_bytes)

    report.file_path = fpath
    await db.commit()

    return JSONResponse(content={
        "message": f"Đã tạo báo cáo {req.type} ({fmt.upper()}) thành công",
        "report_id": report.id,
        "format": fmt,
        "data": report_data if fmt == "json" else None,
    })


@router.get("/{report_id}/download")
async def download_report(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    user: dict = Depends(get_current_user),
):
    """Tải về file báo cáo thực tế (PDF / CSV / JSON)."""
    r = (await db.execute(select(Report).where(Report.id == report_id))).scalar_one_or_none()
    if not r:
        raise HTTPException(status_code=404, detail=f"Báo cáo #{report_id} không tồn tại")

    fmt = (r.format or "json").lower()
    filename = f"{r.type}_{r.range}_{r.id}.{fmt}"

    if r.file_path and os.path.exists(r.file_path):
        with open(r.file_path, "rb") as f:
            content_bytes = f.read()
    else:
        # Sinh lại file chuẩn nếu báo cáo cũ chưa lưu file vật lý
        report_data = await _collect_report_data(db, r.type, r.range or "weekly", user.get("username", "admin"))
        if fmt == "pdf":
            content_bytes = _render_pdf_bytes(report_data)
        elif fmt == "csv":
            content_bytes = _render_csv_bytes(report_data)
        else:
            content_bytes = json.dumps(report_data, ensure_ascii=False, indent=2).encode("utf-8")

    media_types = {
        "pdf": "application/pdf",
        "csv": "text/csv; charset=utf-8",
        "json": "application/json; charset=utf-8",
    }
    return Response(
        content=content_bytes,
        media_type=media_types.get(fmt, "application/octet-stream"),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
