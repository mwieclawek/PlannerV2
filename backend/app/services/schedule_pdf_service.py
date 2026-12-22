from datetime import date, datetime, time, timedelta
from io import BytesIO
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlmodel import Session, select

from ..models import JobRole, RestaurantConfig, Schedule, ShiftDefinition, User
from ..utils.pdf_fonts import register_polish_pdf_fonts

WARSAW_TZ = ZoneInfo("Europe/Warsaw")
_PL_WEEKDAYS = ("Pon", "Wt", "Śr", "Czw", "Pt", "Sob", "Nd")


def _shift_duration_hours(shift: ShiftDefinition) -> float:
    s_dt = datetime.combine(date.today(), shift.start_time)
    e_dt = datetime.combine(date.today(), shift.end_time)
    if e_dt <= s_dt:
        e_dt += timedelta(days=1)
    return (e_dt - s_dt).total_seconds() / 3600.0


def _fmt_time(t: Optional[time]) -> str:
    return t.strftime("%H:%M") if t else "--:--"


def generate_schedule_pdf(
    session: Session,
    tenant_id: int,
    start_date: date,
    end_date: date,
    include_drafts: bool = True,
) -> BytesIO:
    """Generate a print-friendly A4 Landscape weekly/range schedule PDF with Polish UTF-8 fonts."""
    font_regular, font_bold = register_polish_pdf_fonts()

    config = session.get(RestaurantConfig, tenant_id)
    venue_name = config.name if config else "Restauracja"

    shifts = session.exec(
        select(ShiftDefinition)
        .where(ShiftDefinition.tenant_id == tenant_id)
        .order_by(ShiftDefinition.start_time, ShiftDefinition.name)
    ).all()

    query = (
        select(Schedule)
        .join(User, Schedule.user_id == User.id)
        .where(
            User.tenant_id == tenant_id,
            Schedule.date >= start_date,
            Schedule.date <= end_date,
        )
    )
    if not include_drafts:
        query = query.where(Schedule.is_published == True)
    schedules = session.exec(query).all()

    users_map: Dict = {
        u.id: u
        for u in session.exec(select(User).where(User.tenant_id == tenant_id)).all()
    }
    roles_map: Dict[int, JobRole] = {
        r.id: r
        for r in session.exec(select(JobRole).where(JobRole.tenant_id == tenant_id)).all()
    }
    shifts_map: Dict[int, ShiftDefinition] = {s.id: s for s in shifts}

    # Include any shift referenced by schedule rows even if missing from tenant query
    for sc in schedules:
        if sc.shift_def_id not in shifts_map:
            sh = session.get(ShiftDefinition, sc.shift_def_id)
            if sh:
                shifts_map[sh.id] = sh
                shifts.append(sh)

    has_drafts = any(not sc.is_published for sc in schedules)
    status_label = "Zawiera nieopublikowane szkice" if has_drafts else "Opublikowany"

    days: List[date] = []
    cur = start_date
    while cur <= end_date:
        days.append(cur)
        cur += timedelta(days=1)

    cell_map: Dict[Tuple[int, date], List[Tuple[str, str, bool]]] = {}
    summary_map: Dict[str, Dict[str, float]] = {}

    for sc in schedules:
        user = users_map.get(sc.user_id)
        role = roles_map.get(sc.role_id) if sc.role_id else None
        shift = shifts_map.get(sc.shift_def_id)
        full_name = user.full_name if user else "Nieznany"
        role_name = role.name if role else "Pracownik"
        key = (sc.shift_def_id, sc.date)
        cell_map.setdefault(key, []).append((role_name, full_name, bool(sc.is_published)))

        stat = summary_map.setdefault(full_name, {"shifts": 0.0, "hours": 0.0})
        stat["shifts"] += 1.0
        if shift:
            stat["hours"] += _shift_duration_hours(shift)

    buffer = BytesIO()
    page_w, page_h = landscape(A4)
    margin_x = 12 * mm
    margin_y = 12 * mm
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=margin_y,
        bottomMargin=margin_y,
        title=f"Grafik pracy {start_date.strftime('%d.%m.%Y')} - {end_date.strftime('%d.%m.%Y')}",
    )

    usable_w = page_w - 2 * margin_x

    title_style = ParagraphStyle(
        "TitleStyle",
        fontName=font_bold,
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#111827"),
    )
    meta_style = ParagraphStyle(
        "MetaStyle",
        fontName=font_regular,
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#374151"),
    )
    header_style = ParagraphStyle(
        "HeaderStyle",
        fontName=font_bold,
        fontSize=8,
        leading=10,
        alignment=1,
        textColor=colors.white,
    )
    shift_style = ParagraphStyle(
        "ShiftStyle",
        fontName=font_bold,
        fontSize=7.5,
        leading=9.5,
        textColor=colors.HexColor("#111827"),
    )
    cell_font_size = 7 if len(days) <= 7 else (6 if len(days) <= 14 else 5.2)
    cell_style = ParagraphStyle(
        "CellStyle",
        fontName=font_regular,
        fontSize=cell_font_size,
        leading=cell_font_size + 2.2,
        textColor=colors.HexColor("#111827"),
    )
    summary_header_style = ParagraphStyle(
        "SumHeader",
        fontName=font_bold,
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#111827"),
    )

    now_warsaw = datetime.now(WARSAW_TZ).strftime("%d.%m.%Y %H:%M")
    story = [
        Paragraph(escape(venue_name), meta_style),
        Paragraph(
            f"Grafik pracy: {start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}",
            title_style,
        ),
        Paragraph(
            f"Status: {escape(status_label)}  |  Wygenerowano: {now_warsaw}",
            meta_style,
        ),
        Spacer(1, 5 * mm),
    ]

    # Build table rows
    header_row = [Paragraph("Zmiana", header_style)]
    for d in days:
        wd = _PL_WEEKDAYS[d.weekday()]
        header_row.append(Paragraph(f"{wd}<br/>{d.strftime('%d.%m')}", header_style))

    table_data: List[List[Paragraph]] = [header_row]
    for sh in shifts:
        shift_label = f"{escape(sh.name)}<br/><font size='6.5'>{_fmt_time(sh.start_time)}–{_fmt_time(sh.end_time)}</font>"
        row = [Paragraph(shift_label, shift_style)]
        for d in days:
            entries = sorted(
                cell_map.get((sh.id, d), []),
                key=lambda item: (item[0].lower(), item[1].lower()),
            )
            if entries:
                lines = []
                for role_name, full_name, is_pub in entries:
                    draft_tag = " [szkic]" if not is_pub else ""
                    lines.append(f"<b>{escape(full_name)}</b> ({escape(role_name)}){draft_tag}")
                row.append(Paragraph("<br/>".join(lines), cell_style))
            else:
                row.append(Paragraph("–", cell_style))
        table_data.append(row)

    shift_col_w = 34 * mm
    day_col_w = (usable_w - shift_col_w) / max(1, len(days))
    col_widths = [shift_col_w] + [day_col_w] * len(days)

    schedule_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9CA3AF")),
        ("LEFTPADDING", (0, 0), (-1, -1), 3.5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3.5),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
    ]
    for r_idx in range(1, len(table_data)):
        if r_idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, r_idx), (-1, r_idx), colors.HexColor("#F3F4F6")))
    schedule_table.setStyle(TableStyle(style_cmds))
    story.append(schedule_table)

    if summary_map:
        story.append(Spacer(1, 5 * mm))
        story.append(Paragraph("Podsumowanie zaplanowanych zmian i godzin", summary_header_style))
        story.append(Spacer(1, 1.5 * mm))

        sum_rows = [["Pracownik", "Liczba zmian", "Łącznie godzin"]]
        for name in sorted(summary_map.keys(), key=lambda x: x.lower()):
            st = summary_map[name]
            sum_rows.append([name, str(int(st["shifts"])), f"{st['hours']:.1f} h"])
        total_shifts = int(sum(v["shifts"] for v in summary_map.values()))
        total_hours = sum(v["hours"] for v in summary_map.values())
        sum_rows.append(["RAZEM", str(total_shifts), f"{total_hours:.1f} h"])

        sum_table = Table(sum_rows, colWidths=[75 * mm, 30 * mm, 32 * mm], repeatRows=1, hAlign="LEFT")
        sum_table.setStyle(
            TableStyle([
                ("FONTNAME", (0, 0), (-1, 0), font_bold),
                ("FONTNAME", (0, 1), (-1, -2), font_regular),
                ("FONTNAME", (0, -1), (-1, -1), font_bold),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E5E7EB")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#F3F4F6")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9CA3AF")),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ])
        )
        story.append(sum_table)

    doc.build(story)
    buffer.seek(0)
    return buffer
