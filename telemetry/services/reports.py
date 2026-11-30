"""
Report generation: builds a JSON summary for a flight and renders it as a PDF
using ReportLab. The PDF is stored on the AnalysisReport row so it can be
downloaded again later.
"""

from __future__ import annotations

import io

from django.core.files.base import ContentFile
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..models import AnalysisReport, Flight
from .analysis import flight_overview, sensor_statistics


def build_summary(flight: Flight) -> dict:
    overview = flight_overview(flight)
    stats = sensor_statistics(flight)
    alerts = list(flight.alerts.values("alert_type", "severity", "message", "occurred_at"))
    return {
        "generated_at": timezone.now().isoformat(),
        "platform": {
            "name": flight.platform.name,
            "type": flight.platform.get_platform_type_display(),
            "manufacturer": flight.platform.manufacturer,
            "model": flight.platform.model_name,
        },
        "flight": {
            "title": flight.title,
            # Flight and alert times are stored in the app's local time zone so reports match the UI.
            "start_time": timezone.localtime(flight.start_time).isoformat(),
            "end_time": timezone.localtime(flight.end_time).isoformat() if flight.end_time else None,
            "duration": flight.duration_display,
            "location": flight.location,
            "status": flight.get_status_display(),
            "notes": flight.notes,
        },
        "records": overview["records"],
        "sensor_count": overview["sensors"],
        "statistics": [
            {k: (round(v, 4) if isinstance(v, float) else v)
             for k, v in s.items() if k not in ("first_time", "last_time", "sensor_id")}
            for s in stats
        ],
        "alerts": [
            {**a, "occurred_at": timezone.localtime(a["occurred_at"]).isoformat() if a["occurred_at"] else None}
            for a in alerts
        ],
        "alert_counts": overview["alerts"],
    }


def _fmt(v, nd=3):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}".rstrip("0").rstrip(".") if abs(v) < 1e6 else f"{v:.3e}"
    return str(v)


def render_pdf(summary: dict) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.8 * cm, bottomMargin=1.8 * cm,
        title=f"Flight report – {summary['flight']['title']}",
    )
    styles = getSampleStyleSheet()
    h1 = styles["Title"]
    h2 = styles["Heading2"]
    body = styles["BodyText"]
    small = ParagraphStyle("small", parent=body, fontSize=8, leading=10)
    navy = colors.HexColor("#1f3a5f")

    story = [Paragraph("Flight Summary Report", h1)]
    story.append(Paragraph(f"<b>{summary['flight']['title']}</b> — {summary['platform']['name']}", body))
    story.append(Paragraph(
        f"Generated {summary['generated_at'][:19].replace('T', ' ')} UTC. "
        "Flight and alert times are shown in the application's local time zone.", small))
    story.append(Spacer(1, 0.4 * cm))

    # Platform & flight info -------------------------------------------------
    story.append(Paragraph("1. Platform and flight details", h2))
    f, p = summary["flight"], summary["platform"]
    info = [
        ["Platform", p["name"], "Type", p["type"]],
        ["Manufacturer", p["manufacturer"] or "—", "Model", p["model"] or "—"],
        ["Start time", f["start_time"][:19].replace("T", " "), "End time", (f["end_time"] or "—")[:19].replace("T", " ")],
        ["Duration", f["duration"], "Status", f["status"]],
        ["Location", f["location"] or "—", "Records", f"{summary['records']} ({summary['sensor_count']} sensors)"],
    ]
    t = Table(info, colWidths=[3 * cm, 5.6 * cm, 3 * cm, 5.6 * cm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"), ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9), ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
        ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke), ("BACKGROUND", (2, 0), (2, -1), colors.whitesmoke),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(t)
    if f["notes"]:
        story.append(Spacer(1, 0.2 * cm))
        story.append(Paragraph(f"<b>Notes:</b> {f['notes']}", body))
    story.append(Spacer(1, 0.4 * cm))

    # Statistics ---------------------------------------------------------------
    story.append(Paragraph("2. Telemetry statistics", h2))
    if summary["statistics"]:
        rows = [["Sensor", "Unit", "Samples", "Min", "Max", "Mean", "Std", "First", "Last"]]
        for s in summary["statistics"]:
            rows.append([s["label"], s["unit"] or "—", str(s["count"]), _fmt(s["min"]), _fmt(s["max"]),
                         _fmt(s["mean"]), _fmt(s["std"]), _fmt(s["first"]), _fmt(s["last"])])
        t = Table(rows, repeatRows=1, colWidths=[4.2 * cm, 1.4 * cm, 1.6 * cm] + [1.8 * cm] * 6)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ALIGN", (2, 1), (-1, -1), "RIGHT"), ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6fa")]),
        ]))
        story.append(t)
    else:
        story.append(Paragraph("No telemetry records have been imported for this flight.", body))
    story.append(Spacer(1, 0.4 * cm))

    # Alerts ----------------------------------------------------------------------
    story.append(Paragraph("3. Detected notices and alerts", h2))
    counts = summary["alert_counts"]
    story.append(Paragraph(
        f"Total {counts['total']} — critical {counts['critical']}, warning {counts['warning']}, info {counts['info']}.", body
    ))
    if summary["alerts"]:
        rows = [["Severity", "Type", "Time", "Message"]]
        for a in summary["alerts"]:
            rows.append([a["severity"].title(), a["alert_type"].replace("_", " ").title(),
                         (a["occurred_at"] or "")[11:19] or "—", Paragraph(a["message"], small)])
        t = Table(rows, repeatRows=1, colWidths=[1.8 * cm, 2.6 * cm, 1.8 * cm, 11 * cm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), navy), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story.append(t)
    story.append(Spacer(1, 0.6 * cm))
    story.append(Paragraph(
        "These notices support post-flight review and do not replace professional flight-safety procedures.", small
    ))
    doc.build(story)
    return buf.getvalue()


def generate_report(flight: Flight, user) -> AnalysisReport:
    summary = build_summary(flight)
    report = AnalysisReport(flight=flight, user=user, title=f"Flight report – {flight.title}", summary=summary)
    pdf = render_pdf(summary)
    report.pdf_file.save(f"flight_{flight.pk}_{timezone.now():%Y%m%d_%H%M%S}.pdf", ContentFile(pdf), save=False)
    report.save()
    return report
