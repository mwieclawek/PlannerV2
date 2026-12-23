from typing import List, Optional
from uuid import UUID
from datetime import date, datetime, timedelta
from io import BytesIO
from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from sqlmodel import Session, select
from ..database import get_session
from ..models import User, JobRole, ShiftDefinition, StaffingRequirement, RoleSystem, RestaurantConfig, Attendance, AttendanceStatus, Schedule
from ..auth_utils import get_current_user, verify_user_token
from ..schemas import (
    JobRoleCreate, JobRoleResponse, 
    ShiftDefCreate, ShiftDefResponse,
    RequirementCreate, RequirementResponse,
    ConfigUpdate, ConfigResponse,
    UserRolesUpdate, PasswordReset, UserResponse,
    UserUpdate, AttendanceCreate, AttendanceResponse, UserCreate,
    UserStats, DashboardHomeResponse, GiveawayReassignRequest
)
from ..services.manager_service import ManagerService
from ..services.log_service import log_event
from ..utils.pdf_fonts import register_polish_pdf_fonts
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/manager", tags=["manager"])

# --- Dependencies ---
def get_manager_user(current_user: User = Depends(get_current_user)):
    if current_user.role_system not in (RoleSystem.MANAGER, RoleSystem.ADMIN):
        raise HTTPException(status_code=403, detail="Not a manager")
    return current_user

from ..tenant_context import require_tenant

def get_manager_service(
    session: Session = Depends(get_session),
    tenant_id: int = Depends(require_tenant),
) -> ManagerService:
    return ManagerService(session, tenant_id)

# --- Routes ---

@router.post("/roles", response_model=JobRoleResponse)
def create_role(
    role_in: JobRoleCreate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.create_role(role_in)

@router.get("/roles", response_model=List[JobRoleResponse])
def get_roles(
    service: ManagerService = Depends(get_manager_service),
    current_user: User = Depends(get_current_user),
):
    roles = service.get_roles()
    if current_user.role_system in (RoleSystem.MANAGER, RoleSystem.ADMIN):
        return roles
    return [
        JobRoleResponse(id=r.id, name=r.name, color_hex=r.color_hex, hourly_rate=None)
        for r in roles
    ]

@router.put("/roles/{role_id}", response_model=JobRoleResponse)
def update_role(
    role_id: int, 
    role_in: JobRoleCreate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.update_role(role_id, role_in)

@router.delete("/roles/{role_id}")
def delete_role(
    role_id: int, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    service.delete_role(role_id)
    return {"status": "deleted"}

@router.post("/shifts", response_model=ShiftDefResponse)
def create_shift_def(
    shift_in: ShiftDefCreate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.create_shift(shift_in)

@router.get("/shifts", response_model=List[ShiftDefResponse])
def get_shifts(
    all_shifts: bool = False,
    session: Session = Depends(get_session), 
    current_user: User = Depends(get_current_user),
    tenant_id: int = Depends(require_tenant),
):
    from ..models import ShiftDefinition, RoleSystem
    shifts = session.exec(select(ShiftDefinition).where(ShiftDefinition.tenant_id == tenant_id)).all()
    
    if all_shifts or current_user.role_system in (RoleSystem.MANAGER, RoleSystem.ADMIN):
        return shifts
        
    user_role_ids = {r.id for r in current_user.job_roles}
    visible_shifts = []
    for s in shifts:
        shift_role_ids = {r.id for r in getattr(s, 'allowed_roles', [])}
        if not shift_role_ids or (shift_role_ids & user_role_ids):
            visible_shifts.append(s)
            
    return visible_shifts

@router.put("/shifts/{shift_id}", response_model=ShiftDefResponse)
def update_shift(
    shift_id: int, 
    shift_in: ShiftDefCreate, 
    background_tasks: BackgroundTasks,
    service: ManagerService = Depends(get_manager_service), 
    current_user: User = Depends(get_manager_user)
):
    return service.update_shift(shift_id, shift_in, background_tasks=background_tasks, changed_by_user_id=current_user.id)

@router.delete("/shifts/{shift_id}")
def delete_shift(
    shift_id: int, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    service.delete_shift(shift_id)
    return {"status": "deleted"}

@router.post("/requirements", response_model=List[RequirementResponse])
def set_requirements(
    reqs: List[RequirementCreate], 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.set_requirements(reqs)

@router.get("/requirements", response_model=List[RequirementResponse])
def get_requirements(
    start_date: date, 
    end_date: date, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.get_requirements(start_date, end_date)

@router.put("/users/{user_id}/roles")
def update_user_roles(
    user_id: UUID, 
    update: UserRolesUpdate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    service.update_user_roles(user_id, update.role_ids)
    return {"status": "updated", "role_ids": update.role_ids}

@router.put("/users/{user_id}/password")
def reset_user_password(
    user_id: UUID, 
    reset: PasswordReset,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    # This involves auth_utils, maybe leave in router or move to UserService? 
    # For now stay here but use schemas.
    from ..auth_utils import get_password_hash
    
    user = session.exec(
        select(User).where(User.id == user_id, User.tenant_id == current_user.tenant_id)
    ).first()
    if not user or user.is_superadmin:
        raise HTTPException(status_code=404, detail="User not found")
        
    user.password_hash = get_password_hash(reset.new_password)
    user.token_version = int(user.token_version or 0) + 1
    session.add(user)
    session.commit()
    logger.info(f"[AUTH] Reset hasła użytkownika '{user.username}' (id={user.id}) przez managera '{current_user.username}' [tenant:{current_user.tenant_id}].")
    log_event(
        "AUTH",
        "Zresetowano hasło pracownika przez managera",
        {"pracownik": f"{user.full_name} ({user.username})"},
        actor=current_user,
        tenant_id=current_user.tenant_id,
    )
    
    return {"status": "password_reset_success"}

@router.put("/users/{user_id}", response_model=UserResponse)
def update_user(
    user_id: UUID, 
    update: UserUpdate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.update_user(user_id, update)

@router.get("/users", response_model=List[UserResponse])
def get_users(
    include_inactive: bool = Query(False, description="Include inactive users"),
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.get_users_with_shifts(include_inactive=include_inactive)

@router.get("/users/{user_id}/stats", response_model=UserStats)
def get_user_stats(
    user_id: UUID,
    month: Optional[int] = Query(None, ge=1, le=12),
    year: Optional[int] = Query(None, ge=2000, le=2100),
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user),
):
    return service.get_user_stats(user_id, month=month, year=year)

@router.get("/dashboard/home", response_model=DashboardHomeResponse)
def get_dashboard_home(
    date: Optional[date] = Query(None, description="Target date for dashboard (default: today)"),
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.get_dashboard_home(target_date=date)

@router.post("/users", response_model=UserResponse)
def create_user(
    user_in: UserCreate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.create_user(user_in)

@router.get("/config", response_model=ConfigResponse)
def get_config(service: ManagerService = Depends(get_manager_service), _: User = Depends(get_current_user)):
    return service.get_config()

@router.post("/config", response_model=ConfigResponse)
def update_config(
    update: ConfigUpdate, 
    service: ManagerService = Depends(get_manager_service), 
    _: User = Depends(get_manager_user)
):
    return service.update_config(update)

@router.get("/availability")
def get_team_availability(
    week_start: date,
    week_end: date,
    session: Session = Depends(get_session),
    _: User = Depends(get_manager_user),
    tenant_id: int = Depends(require_tenant),
):
    """Zwraca dostępność wszystkich pracowników w danym tygodniu"""
    from ..models import Availability
    availabilities = session.exec(
        select(Availability)
        .where(Availability.date >= week_start)
        .where(Availability.date <= week_end)
        .join(User, Availability.user_id == User.id)
        .where(User.tenant_id == tenant_id)
    ).all()
    
    # Group by user
    result = {}
    for av in availabilities:
        user_id = str(av.user_id)
        if user_id not in result:
            result[user_id] = {
                "user_id": user_id,
                "user_name": av.user.full_name,
                "entries": []
            }
        result[user_id]["entries"].append({
            "date": av.date.isoformat(),
            "shift_def_id": av.shift_def_id,
            "status": av.status.value
        })

    # Include employees with auto-submitted recurring template (when they have no explicit entries in this week)
    from ..services.preferences_service import (
        expand_auto_submitted_availability,
        get_auto_submitted_user_ids_with_template,
    )
    employees = session.exec(
        select(User).where(
            User.tenant_id == tenant_id,
            User.role_system == RoleSystem.EMPLOYEE,
            User.is_active == True,
        )
    ).all()
    missing_emps = [e for e in employees if str(e.id) not in result]
    auto_ids = get_auto_submitted_user_ids_with_template(
        session, [e.id for e in missing_emps], tenant_id
    )
    for emp in missing_emps:
        if emp.id not in auto_ids:
            continue
        expanded = expand_auto_submitted_availability(
            session, emp.id, tenant_id, week_start, week_end
        )
        if not expanded:
            continue
        result[str(emp.id)] = {
            "user_id": str(emp.id),
            "user_name": emp.full_name,
            "entries": [
                {
                    "date": av.date.isoformat(),
                    "shift_def_id": av.shift_def_id,
                    "status": av.status.value if hasattr(av.status, "value") else str(av.status),
                }
                for av in expanded
            ],
        }

    return list(result.values())

@router.get("/schedules/available-employees")
def get_available_employees(
    date: date,
    shift_def_id: int,
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user)
):
    """Get list of employees and their availability status for a specific shift instance"""
    return service.get_available_employees_for_shift(date, shift_def_id)

# Attendance Management Endpoints
from ..models import Attendance, AttendanceStatus


def _get_tenant_attendance(session: Session, attendance_id: UUID, current_user: User):
    """Fetch an attendance record only if its employee belongs to the caller's restaurant."""
    return session.exec(
        select(Attendance)
        .join(User, Attendance.user_id == User.id)
        .where(Attendance.id == attendance_id, User.tenant_id == current_user.tenant_id)
    ).first()

@router.get("/attendance/pending")
def get_pending_attendance(
    session: Session = Depends(get_session),
    _: User = Depends(get_manager_user),
    tenant_id: int = Depends(require_tenant),
):
    """Get all attendance records pending manager approval"""
    attendances = session.exec(
        select(Attendance)
        .where(Attendance.status == AttendanceStatus.PENDING)
        .join(User, Attendance.user_id == User.id)
        .where(User.tenant_id == tenant_id)
    ).all()
    
    return [{
        "id": str(a.id),
        "user_id": str(a.user_id),
        "user_name": a.user.full_name,
        "date": a.date.isoformat(),
        "check_in": a.check_in.strftime("%H:%M"),
        "check_out": a.check_out.strftime("%H:%M"),
        "was_scheduled": a.was_scheduled,
        "status": a.status.value,
        "checklist_skip_reason": a.checklist_skip_reason,
        "is_absent": bool(a.is_absent),
        "absence_reason": a.absence_reason,
    } for a in attendances]

@router.put("/attendance/{attendance_id}/confirm")
def confirm_attendance(
    attendance_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    """Manager confirms unscheduled attendance"""
    attendance = _get_tenant_attendance(session, attendance_id, current_user)
    if not attendance:
        raise HTTPException(status_code=404, detail="Attendance not found")
    
    old_status = attendance.status.value
    attendance.status = AttendanceStatus.CONFIRMED
    session.add(attendance)
    from ..models import ShiftAuditLog
    session.add(ShiftAuditLog(
        restaurant_id=current_user.tenant_id,
        shift_id=str(attendance.schedule_id or attendance.id),
        schedule_id=attendance.schedule_id,
        date=attendance.date,
        changed_by_user_id=current_user.id,
        action="CONFIRM_ATTENDANCE",
        old_value=old_status,
        new_value=AttendanceStatus.CONFIRMED.value
    ))
    session.commit()
    logger.info(
        f"[ATTENDANCE] Manager '{current_user.username}' zatwierdził nieplanowaną obecność {attendance.id} "
        f"(użytkownik {attendance.user_id}, data {attendance.date}) [tenant:{current_user.tenant_id}]."
    )
    emp_obj = session.get(User, attendance.user_id)
    log_event(
        "ATTENDANCE",
        "Zatwierdzono obecność pracownika",
        {
            "pracownik": emp_obj.full_name if emp_obj else str(attendance.user_id),
            "data": str(attendance.date),
            "godziny": f"{attendance.check_in.strftime('%H:%M')} - {attendance.check_out.strftime('%H:%M')}",
        },
        actor=current_user,
        tenant_id=current_user.tenant_id,
    )
    return {"status": "confirmed"}

@router.put("/attendance/{attendance_id}/reject")
def reject_attendance(
    attendance_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    """Manager rejects unscheduled attendance"""
    attendance = _get_tenant_attendance(session, attendance_id, current_user)
    if not attendance:
        raise HTTPException(status_code=404, detail="Attendance not found")
    
    old_status = attendance.status.value
    attendance.status = AttendanceStatus.REJECTED
    session.add(attendance)
    from ..models import ShiftAuditLog
    session.add(ShiftAuditLog(
        restaurant_id=current_user.tenant_id,
        shift_id=str(attendance.schedule_id or attendance.id),
        schedule_id=attendance.schedule_id,
        date=attendance.date,
        changed_by_user_id=current_user.id,
        action="REJECT_ATTENDANCE",
        old_value=old_status,
        new_value=AttendanceStatus.REJECTED.value
    ))
    session.commit()
    logger.info(
        f"[ATTENDANCE] Manager '{current_user.username}' odrzucił nieplanowaną obecność {attendance.id} "
        f"(użytkownik {attendance.user_id}, data {attendance.date}) [tenant:{current_user.tenant_id}]."
    )
    emp_obj = session.get(User, attendance.user_id)
    log_event(
        "ATTENDANCE",
        "Odrzucono nieplanowaną obecność pracownika",
        {
            "pracownik": emp_obj.full_name if emp_obj else str(attendance.user_id),
            "data": str(attendance.date),
            "godziny": f"{attendance.check_in.strftime('%H:%M')} - {attendance.check_out.strftime('%H:%M')}",
        },
        level="WARNING",
        actor=current_user,
        tenant_id=current_user.tenant_id,
    )
    return {"status": "rejected"}

_PL_SORT_MAP = str.maketrans({
    "ą": "a\x01",
    "ć": "c\x01",
    "ę": "e\x01",
    "ł": "l\x01",
    "ń": "n\x01",
    "ó": "o\x01",
    "ś": "s\x01",
    "ź": "z\x01",
    "ż": "z\x02",
})

_ATTENDANCE_STATUS_PL = {
    AttendanceStatus.PENDING: "Oczekujące",
    AttendanceStatus.CONFIRMED: "Potwierdzone",
    AttendanceStatus.REJECTED: "Odrzucone",
}

_ATTENDANCE_SORT_LABELS_PL = {
    ("date", "desc"): "Data (najnowsze)",
    ("date", "asc"): "Data (najstarsze)",
    ("employee", "asc"): "Pracownik (A–Z)",
    ("employee", "desc"): "Pracownik (Z–A)",
    ("status", "asc"): "Status (A–Z)",
    ("status", "desc"): "Status (Z–A)",
}


def _pl_sort_key(text: Optional[str]) -> str:
    return (text or "").casefold().translate(_PL_SORT_MAP)


def _query_attendance_records(
    session: Session,
    tenant_id: int,
    start_date: date,
    end_date: date,
    status: Optional[str] = None,
    user_id: Optional[UUID] = None,
    sort_by: str = "date",
    sort_dir: str = "desc",
):
    sort_by_norm = (sort_by or "date").strip().lower()
    sort_dir_norm = (sort_dir or "desc").strip().lower()

    if sort_by_norm not in {"date", "employee", "status"}:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid sort_by: {sort_by}. Must be date, employee, or status.",
        )
    if sort_dir_norm not in {"asc", "desc"}:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid sort_dir: {sort_dir}. Must be asc or desc.",
        )

    status_enum: Optional[AttendanceStatus] = None
    if status:
        try:
            status_enum = AttendanceStatus(status.upper())
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status: {status}. Must be PENDING, CONFIRMED, or REJECTED.",
            )

    query = (
        select(Attendance)
        .where(
            Attendance.date >= start_date,
            Attendance.date <= end_date,
        )
        .join(User, Attendance.user_id == User.id)
        .where(User.tenant_id == tenant_id)
    )

    if status_enum is not None:
        query = query.where(Attendance.status == status_enum)

    filter_user: Optional[User] = None
    if user_id is not None:
        query = query.where(Attendance.user_id == user_id)
        candidate = session.get(User, user_id)
        if candidate is not None and candidate.tenant_id == tenant_id:
            filter_user = candidate

    attendances = list(session.exec(query).all())
    reverse = sort_dir_norm == "desc"

    if sort_by_norm == "date":
        attendances.sort(
            key=lambda a: (
                _pl_sort_key(a.user.full_name if a.user else ""),
                a.check_in,
            )
        )
        attendances.sort(key=lambda a: a.date, reverse=reverse)
    elif sort_by_norm == "employee":
        attendances.sort(key=lambda a: (a.date, a.check_in))
        attendances.sort(
            key=lambda a: _pl_sort_key(a.user.full_name if a.user else ""),
            reverse=reverse,
        )
    else:  # status
        attendances.sort(
            key=lambda a: (
                -a.date.toordinal(),
                _pl_sort_key(a.user.full_name if a.user else ""),
            )
        )
        attendances.sort(key=lambda a: a.status.value, reverse=reverse)

    return attendances, status_enum, filter_user, sort_by_norm, sort_dir_norm


@router.get("/attendance/export")
async def export_attendance_pdf(
    request: Request,
    start_date: date,
    end_date: date,
    status: Optional[str] = Query(None, description="Filter by status: PENDING, CONFIRMED, REJECTED"),
    user_id: Optional[UUID] = Query(None, description="Filtruj po pracowniku"),
    sort_by: str = Query("date", description="Pole sortowania: date, employee, status"),
    sort_dir: str = Query("desc", description="Kierunek sortowania: asc, desc"),
    ticket: Optional[str] = Query(None),
    session: Session = Depends(get_session)
):
    """Export attendance list to PDF (Polish UTF-8 fonts, filtering, sorting)."""
    user = await _resolve_export_manager(request, ticket, session)

    attendances, status_enum, filter_user, sort_by_norm, sort_dir_norm = _query_attendance_records(
        session=session,
        tenant_id=user.tenant_id,
        start_date=start_date,
        end_date=end_date,
        status=status,
        user_id=user_id,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    # Calculate confirmed hours summary
    hours_map = {}
    for att in attendances:
        if att.status == AttendanceStatus.CONFIRMED and not getattr(att, "is_absent", False):
            start_dt = datetime.combine(att.date, att.check_in)
            end_dt = datetime.combine(att.date, att.check_out)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)
            duration = (end_dt - start_dt).total_seconds() / 3600.0
            user_name = att.user.full_name if att.user else "-"
            hours_map[user_name] = hours_map.get(user_name, 0.0) + duration

    font_regular, font_bold = register_polish_pdf_fonts()

    # Generate PDF
    buffer = BytesIO()
    p = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    y = height - 48

    def _draw_detail_header(curr_y: float) -> float:
        p.setFont(font_bold, 10)
        p.drawString(45, curr_y, "Pracownik")
        p.drawString(195, curr_y, "Data")
        p.drawString(275, curr_y, "Godziny")
        p.drawString(370, curr_y, "Czas")
        p.drawString(435, curr_y, "Status")
        p.line(45, curr_y - 5, 550, curr_y - 5)
        p.setFont(font_regular, 9)
        return curr_y - 19

    def _draw_summary_header(curr_y: float) -> float:
        p.setFont(font_bold, 10)
        p.drawString(45, curr_y, "Pracownik")
        p.drawString(260, curr_y, "Łącznie godzin")
        p.line(45, curr_y - 5, 550, curr_y - 5)
        p.setFont(font_regular, 9)
        return curr_y - 19

    # Title
    p.setFont(font_bold, 15)
    p.drawString(
        45,
        y,
        f"Raport obecności: {start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')}",
    )
    y -= 24

    # Active filters & sort bar
    filter_parts = []
    if filter_user is not None:
        filter_parts.append(f"Pracownik: {filter_user.full_name}")
    elif user_id is not None:
        filter_parts.append(f"Pracownik: {user_id}")
    if status_enum is not None:
        filter_parts.append(f"Status: {_ATTENDANCE_STATUS_PL.get(status_enum, status_enum.value)}")
    sort_label = _ATTENDANCE_SORT_LABELS_PL.get((sort_by_norm, sort_dir_norm), f"{sort_by_norm} ({sort_dir_norm})")
    filter_parts.append(f"Sortowanie: {sort_label}")

    p.setFont(font_regular, 9)
    p.setFillColor(colors.HexColor("#334155"))
    p.drawString(45, y, " | ".join(filter_parts))
    p.setFillColor(colors.black)
    y -= 24

    # Detail table header
    y = _draw_detail_header(y)

    # Data rows
    for att in attendances:
        if y < 55:
            p.showPage()
            y = height - 48
            y = _draw_detail_header(y)

        emp_name = (att.user.full_name if att.user else "-")[:28]
        p.drawString(45, y, emp_name)
        p.drawString(195, y, att.date.strftime("%d.%m.%Y"))
        if getattr(att, "is_absent", False):
            p.drawString(275, y, "Nieobecny")
            p.drawString(370, y, "-")
        else:
            start_dt = datetime.combine(att.date, att.check_in)
            end_dt = datetime.combine(att.date, att.check_out)
            if end_dt <= start_dt:
                end_dt += timedelta(days=1)
            duration = (end_dt - start_dt).total_seconds() / 3600.0
            p.drawString(275, y, f"{att.check_in.strftime('%H:%M')} – {att.check_out.strftime('%H:%M')}")
            p.drawString(370, y, f"{duration:.1f} h")
        status_pl = _ATTENDANCE_STATUS_PL.get(att.status, att.status.value)
        p.drawString(435, y, status_pl)
        y -= 15

    # Summary Table
    if y < 110:
        p.showPage()
        y = height - 48

    y -= 20
    p.line(45, y + 12, 550, y + 12)
    p.setFont(font_bold, 12)
    p.drawString(45, y - 4, "Podsumowanie godzin (potwierdzone)")
    y -= 26
    y = _draw_summary_header(y)

    total_hours = 0.0
    for name, hours in sorted(hours_map.items(), key=lambda kv: _pl_sort_key(kv[0])):
        if y < 55:
            p.showPage()
            y = height - 48
            y = _draw_summary_header(y)
        p.drawString(45, y, name[:38])
        p.drawString(260, y, f"{hours:.1f} h")
        total_hours += hours
        y -= 15

    y -= 6
    p.line(45, y + 10, 550, y + 10)
    p.setFont(font_bold, 10)
    p.drawString(45, y - 4, "RAZEM")
    p.drawString(260, y - 4, f"{total_hours:.1f} h")

    p.save()
    buffer.seek(0)

    filename = f"raport_obecnosci_{start_date.isoformat()}_{end_date.isoformat()}.pdf"
    return StreamingResponse(
        buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/attendance")
def get_all_attendance(
    start_date: date,
    end_date: date,
    status: Optional[str] = Query(None, description="Filter by status: PENDING, CONFIRMED, REJECTED"),
    user_id: Optional[UUID] = Query(None, description="Filtruj po pracowniku"),
    sort_by: str = Query("date", description="Pole sortowania: date, employee, status"),
    sort_dir: str = Query("desc", description="Kierunek sortowania: asc, desc"),
    session: Session = Depends(get_session),
    _: User = Depends(get_manager_user),
    tenant_id: int = Depends(require_tenant),
):
    """Get all attendance records within date range, optionally filtered and sorted."""
    attendances, _, _, _, _ = _query_attendance_records(
        session=session,
        tenant_id=tenant_id,
        start_date=start_date,
        end_date=end_date,
        status=status,
        user_id=user_id,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    return [{
        "id": str(a.id),
        "user_id": str(a.user_id),
        "user_name": a.user.full_name,
        "date": a.date.isoformat(),
        "check_in": a.check_in.strftime("%H:%M"),
        "check_out": a.check_out.strftime("%H:%M"),
        "was_scheduled": a.was_scheduled,
        "status": a.status.value,
        "checklist_skip_reason": a.checklist_skip_reason,
        "is_absent": bool(a.is_absent),
        "absence_reason": a.absence_reason,
    } for a in attendances]

@router.post("/attendance", response_model=AttendanceResponse)
def create_attendance(
    attendance_in: AttendanceCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    """Manually register attendance for an employee"""
    employee = session.exec(
        select(User).where(User.id == attendance_in.user_id, User.tenant_id == current_user.tenant_id)
    ).first()
    if not employee:
        raise HTTPException(status_code=404, detail="User not found")
    if attendance_in.schedule_id:
        sched = session.exec(
            select(Schedule).join(User, Schedule.user_id == User.id)
            .where(Schedule.id == attendance_in.schedule_id, User.tenant_id == current_user.tenant_id)
        ).first()
        if not sched:
            raise HTTPException(status_code=404, detail="Schedule not found")
    attendance = Attendance(**attendance_in.model_dump())
    session.add(attendance)
    session.commit()
    session.refresh(attendance)
    
    logger.info(
        f"[ATTENDANCE] Manager '{current_user.username}' ręcznie zarejestrował obecność (id={attendance.id}): "
        f"pracownik '{employee.username}' (id={employee.id}), data={attendance.date}, "
        f"godziny={attendance.check_in}-{attendance.check_out}, status={attendance.status.value} [tenant:{current_user.tenant_id}]."
    )

    # Ensure user relation is loaded
    response_data = AttendanceResponse.model_validate(attendance)
    if attendance.user:
        response_data.user_name = attendance.user.full_name
    return response_data

@router.get("/employee-hours")
def get_employee_hours(
    month: int = Query(..., ge=1, le=12),
    year: int = Query(..., ge=2000, le=2100),
    session: Session = Depends(get_session),
    _: User = Depends(get_manager_user),
    tenant_id: int = Depends(require_tenant),
):
    """Get monthly hours summary for all employees with availability info"""
    from ..models import Schedule, Availability
    from calendar import monthrange
    
    # Calculate month date range
    first_day = date(year, month, 1)
    last_day = date(year, month, monthrange(year, month)[1])
    
    # Get all schedules for the month
    schedules = session.exec(
        select(Schedule).where(
            Schedule.date >= first_day,
            Schedule.date <= last_day
        ).join(User, Schedule.user_id == User.id).where(User.tenant_id == tenant_id)
    ).all()
    
    # Get shift definitions for time calculations
    all_shifts = session.exec(select(ShiftDefinition).where(ShiftDefinition.tenant_id == tenant_id)).all()
    shift_map = {s.id: s for s in all_shifts}
    
    # Get all employees
    employees = session.exec(
        select(User).where(User.role_system == RoleSystem.EMPLOYEE, User.tenant_id == tenant_id)
    ).all()
    
    # Get availability for the month (to know who submitted)
    availabilities = session.exec(
        select(Availability).where(
            Availability.date >= first_day,
            Availability.date <= last_day
        ).join(User, Availability.user_id == User.id).where(User.tenant_id == tenant_id)
    ).all()
    users_with_availability = {str(a.user_id) for a in availabilities}
    
    # Get confirmed worked attendance for the month
    attendances = session.exec(
        select(Attendance).where(
            Attendance.date >= first_day,
            Attendance.date <= last_day,
            Attendance.status == AttendanceStatus.CONFIRMED,
            Attendance.is_absent == False,
        ).join(User, Attendance.user_id == User.id).where(User.tenant_id == tenant_id)
    ).all()
    worked_by_user: dict[str, dict] = {}
    for att in attendances:
        uid = str(att.user_id)
        s_dt = datetime.combine(att.date, att.check_in)
        e_dt = datetime.combine(att.date, att.check_out)
        if e_dt <= s_dt:
            e_dt += timedelta(days=1)
        dur = (e_dt - s_dt).total_seconds() / 3600
        if uid not in worked_by_user:
            worked_by_user[uid] = {"worked_hours": 0.0, "worked_shift_count": 0}
        worked_by_user[uid]["worked_hours"] += dur
        worked_by_user[uid]["worked_shift_count"] += 1
    
    # Calculate planned hours per employee
    hours_by_user = {}
    for schedule in schedules:
        uid = str(schedule.user_id)
        shift = shift_map.get(schedule.shift_def_id)
        if not shift:
            continue
        
        start_dt = datetime.combine(date.today(), shift.start_time)
        end_dt = datetime.combine(date.today(), shift.end_time)
        if end_dt <= start_dt:
            end_dt += timedelta(days=1)
        duration_hours = (end_dt - start_dt).total_seconds() / 3600
        
        if uid not in hours_by_user:
            hours_by_user[uid] = {"total_hours": 0.0, "shift_count": 0}
        hours_by_user[uid]["total_hours"] += duration_hours
        hours_by_user[uid]["shift_count"] += 1
    
    # Build result for all employees
    result = []
    for emp in employees:
        uid = str(emp.id)
        data = hours_by_user.get(uid, {"total_hours": 0.0, "shift_count": 0})
        worked_data = worked_by_user.get(uid, {"worked_hours": 0.0, "worked_shift_count": 0})
        planned = round(data["total_hours"], 1)
        worked = round(worked_data["worked_hours"], 1)
        result.append({
            "user_id": uid,
            "user_name": emp.full_name,
            "total_hours": planned,
            "planned_hours": planned,
            "worked_hours": worked,
            "shift_count": data["shift_count"],
            "worked_shift_count": worked_data["worked_shift_count"],
            "target_hours_per_month": emp.target_hours_per_month,
            "has_availability": uid in users_with_availability
        })
    
    # Sort by worked_hours then total_hours descending
    result.sort(key=lambda x: (x["worked_hours"], x["total_hours"]), reverse=True)
    
    return result


# --- Shift Giveaway endpoints ---

@router.get("/giveaways")
def get_giveaways(
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user)
):
    """Get all open shift giveaways with replacement suggestions"""
    return service.get_open_giveaways()

@router.post("/giveaways/{giveaway_id}/reassign")
def reassign_giveaway(
    giveaway_id: UUID,
    request: GiveawayReassignRequest,
    background_tasks: BackgroundTasks,
    service: ManagerService = Depends(get_manager_service),
    current_user: User = Depends(get_manager_user)
):
    """Reassign a giveaway shift to a new user or execute direct swap"""
    return service.reassign_giveaway(
        giveaway_id,
        request.new_user_id,
        target_shift_id=request.target_shift_id,
        background_tasks=background_tasks,
        changed_by_user_id=current_user.id
    )

@router.post("/giveaways/{giveaway_id}/swap")
def swap_giveaway(
    giveaway_id: UUID,
    request: GiveawayReassignRequest,
    background_tasks: BackgroundTasks,
    service: ManagerService = Depends(get_manager_service),
    current_user: User = Depends(get_manager_user)
):
    """Execute direct shift swap (A <-> B)"""
    return service.reassign_giveaway(
        giveaway_id,
        request.new_user_id,
        target_shift_id=request.target_shift_id,
        background_tasks=background_tasks,
        changed_by_user_id=current_user.id
    )

@router.delete("/giveaways/{giveaway_id}")
def cancel_giveaway(
    giveaway_id: UUID,
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user)
):
    """Cancel a giveaway (manager action)"""
    service.cancel_giveaway(giveaway_id)
    return {"status": "cancelled"}

# --- Leave Requests endpoints ---

from ..schemas import LeaveRequestResponse

@router.get("/leave-requests", response_model=List[LeaveRequestResponse])
def get_all_leave_requests(
    status: Optional[str] = None,
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user)
):
    """List all leave requests"""
    requests = service.get_all_leave_requests(status)
    return [
        LeaveRequestResponse(
            id=item["req"].id,
            user_id=item["req"].user_id,
            user_name=item["user"].full_name,
            start_date=item["req"].start_date,
            end_date=item["req"].end_date,
            reason=item["req"].reason,
            status=str(item["req"].status.value),
            created_at=item["req"].created_at,
            reviewed_at=item["req"].reviewed_at,
        ) for item in requests
    ]

@router.post("/leave-requests/{request_id}/approve")
def approve_leave_request(
    request_id: UUID,
    background_tasks: BackgroundTasks,
    service: ManagerService = Depends(get_manager_service),
    current_user: User = Depends(get_manager_user)
):
    """Approve a PENDING request"""
    service.process_leave_request(request_id, approved=True, manager_id=current_user.id, background_tasks=background_tasks)
    return {"status": "approved"}

@router.post("/leave-requests/{request_id}/reject")
def reject_leave_request(
    request_id: UUID,
    background_tasks: BackgroundTasks,
    service: ManagerService = Depends(get_manager_service),
    current_user: User = Depends(get_manager_user)
):
    """Reject a PENDING request"""
    service.process_leave_request(request_id, approved=False, manager_id=current_user.id, background_tasks=background_tasks)
    return {"status": "rejected"}

@router.get("/leave-requests/calendar")
def get_leave_calendar(
    year: int,
    month: int,
    service: ManagerService = Depends(get_manager_service),
    _: User = Depends(get_manager_user)
):
    """Returns calendar entries for leave requests"""
    return service.get_leave_calendar(year, month)

# --- Schedule Publishing & Audit Log ---
from ..schemas import PublishScheduleRequest, ShiftAuditLogResponse
from ..models import ShiftAuditLog

@router.post("/schedules/publish")
def publish_schedules(
    background_tasks: BackgroundTasks,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    payload: Optional[PublishScheduleRequest] = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    """Publish schedules in date range (marks is_published=True, sends push, syncs Google Calendar)"""
    s_date = (payload.start_date if payload and payload.start_date else None) or start_date
    e_date = (payload.end_date if payload and payload.end_date else None) or end_date
    if not s_date or not e_date:
        raise HTTPException(status_code=400, detail="start_date and end_date are required")

    from ..services.scheduler_service import SchedulerService
    sched_service = SchedulerService(session, current_user.tenant_id)
    count = sched_service.publish_schedule(s_date, e_date, background_tasks, changed_by_user_id=current_user.id)
    return {"status": "published", "count": count}

def _format_audit_log_summary(l: ShiftAuditLog, author_name: Optional[str]) -> str:
    if l.summary:
        return l.summary
    action = l.action
    target = l.target_user_name or "Pracownik"
    shift = l.shift_name_snapshot or (f"Zmiana #{l.shift_def_id}" if l.shift_def_id else "Zmiana")
    role = l.role_name_snapshot or ""
    role_str = f" ({role})" if role else ""
    if action in ("ASSIGNED", "CREATED", "ASSIGNMENT_CHANGE"):
        return f"Dodano: {target}{role_str} na zmianę {shift}"
    elif action in ("UNASSIGNED", "UNASSIGN", "DELETED"):
        return f"Usunięto: {target}{role_str} ze zmiany {shift}"
    elif action in ("SWAPPED", "SWAP_ASSIGNMENT"):
        return f"Wymiana zmian: {target} ({shift})"
    elif action in ("REASSIGNED", "REASSIGN"):
        return f"Oddanie zmiany: {target} ({shift})"
    elif action == "WEEK_PUBLISHED":
        return l.new_value or f"Opublikowano grafik na tydzień {l.date}"
    elif action == "CONFIRM_ATTENDANCE":
        return f"Zatwierdzono obecność: {target}"
    elif action == "REJECT_ATTENDANCE":
        return f"Odrzucono obecność: {target}"
    elif action == "UPDATE_SHIFT_HOURS":
        return f"Zaktualizowano godziny zmiany {shift}"
    elif action == "SOLVER_CP_SAT_RUN":
        return "Automatyczne wygenerowanie szkicu grafiku (AI Solver)"
    return l.new_value or l.old_value or action


@router.get("/shifts/{shift_id}/audit-log", response_model=List[ShiftAuditLogResponse])
@router.get("/schedules/audit-log", response_model=List[ShiftAuditLogResponse])
def get_shift_audit_log(
    shift_id: Optional[str] = "week",
    target_date: Optional[date] = Query(None, alias="date"),
    shift_def_id: Optional[int] = Query(None),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user)
):
    """Get audit log for a shift, schedule, slot (date + shift_def_id), or date range (tenant-filtered)"""
    slot_date = target_date
    slot_shift_def_id = shift_def_id
    effective_shift_id = shift_id or "week"

    if effective_shift_id.startswith("slot:"):
        parts = effective_shift_id.split(":")
        if len(parts) >= 3:
            try:
                slot_date = date.fromisoformat(parts[1])
                slot_shift_def_id = int(parts[2])
            except (ValueError, TypeError):
                pass
    elif effective_shift_id not in ("week", "all") and (slot_date is None or slot_shift_def_id is None):
        try:
            sched_uuid = UUID(str(effective_shift_id))
            sched_obj = session.get(Schedule, sched_uuid)
            if sched_obj is not None:
                if slot_date is None:
                    slot_date = sched_obj.date
                if slot_shift_def_id is None:
                    slot_shift_def_id = sched_obj.shift_def_id
            else:
                prior = session.exec(
                    select(ShiftAuditLog).where(
                        ShiftAuditLog.restaurant_id == current_user.tenant_id,
                        (ShiftAuditLog.shift_id == str(effective_shift_id)) | (ShiftAuditLog.schedule_id == sched_uuid)
                    )
                ).first()
                if prior is not None:
                    if slot_date is None:
                        slot_date = prior.date
                    if slot_shift_def_id is None:
                        slot_shift_def_id = prior.shift_def_id
        except (ValueError, TypeError):
            pass

    query = select(ShiftAuditLog).where(ShiftAuditLog.restaurant_id == current_user.tenant_id)

    # 1. Całkowite wykluczenie wpisów dotyczących wyłącznie is_published
    query = query.where(
        ShiftAuditLog.action != "PUBLISH",
        (ShiftAuditLog.old_value == None) | (~ShiftAuditLog.old_value.like("%is_published%")),
        (ShiftAuditLog.new_value == None) | (~ShiftAuditLog.new_value.like("%is_published%")),
    )

    if start_date is not None and end_date is not None:
        query = query.where(
            ShiftAuditLog.date >= start_date,
            ShiftAuditLog.date <= end_date,
        )
    elif slot_date is not None and slot_shift_def_id is not None:
        query = query.where(
            (ShiftAuditLog.shift_id == str(effective_shift_id))
            | ((ShiftAuditLog.date == slot_date) & (ShiftAuditLog.shift_def_id == slot_shift_def_id))
        )
    else:
        query = query.where(ShiftAuditLog.shift_id == str(effective_shift_id))

    logs = session.exec(query.order_by(ShiftAuditLog.created_at.desc())).all()

    shift_names_cache: Dict[int, str] = {}
    res = []
    for l in logs:
        u_name = None
        if l.changed_by_user_id:
            u = session.get(User, l.changed_by_user_id)
            if u:
                u_name = u.full_name

        s_name_snap = l.shift_name_snapshot
        if not s_name_snap and l.shift_def_id:
            if l.shift_def_id not in shift_names_cache:
                s_def = session.get(ShiftDefinition, l.shift_def_id)
                shift_names_cache[l.shift_def_id] = s_def.name if s_def else f"Zmiana #{l.shift_def_id}"
            s_name_snap = shift_names_cache.get(l.shift_def_id)

        actor_disp = l.actor_name or u_name or "Manager"
        summary_disp = _format_audit_log_summary(l, actor_disp)

        res.append(
            ShiftAuditLogResponse(
                id=l.id,
                restaurant_id=l.restaurant_id,
                shift_id=l.shift_id,
                schedule_id=l.schedule_id,
                shift_def_id=l.shift_def_id,
                date=l.date,
                changed_by_user_id=l.changed_by_user_id,
                changed_by_user_name=u_name,
                action=l.action,
                old_value=l.old_value,
                new_value=l.new_value,
                created_at=l.created_at,
                shift_name_snapshot=s_name_snap,
                role_name_snapshot=l.role_name_snapshot,
                target_user_name=l.target_user_name,
                actor_name=actor_disp,
                summary=summary_disp,
            )
        )
    return res


# ==============================================================================
# MODULE A, B, C: Payroll / Closeout, Checklists & HACCP, Announcements
# ==============================================================================

from fastapi import Request
from ..services.operations_service import OperationsService
from ..tenant_context import set_current_tenant_id
from ..schemas import (
    DailyCloseoutCreate,
    DailyCloseoutSummaryResponse,
    MonthlyPayrollResponse,
    ChecklistTemplateCreate,
    ChecklistTemplateResponse,
    EmployeeChecklistView,
    HaccpDeviceCreate,
    HaccpDeviceResponse,
    HaccpLogCreate,
    HaccpLogResponse,
    AnnouncementCreate,
    AnnouncementManagerResponse,
)

def get_operations_service(
    session: Session = Depends(get_session),
    tenant_id: int = Depends(require_tenant),
) -> OperationsService:
    return OperationsService(session, tenant_id)

@router.post("/export-ticket")
def issue_export_ticket(
    current_user: User = Depends(get_manager_user),
):
    """Issue a short-lived (60s) JWT ticket scoped strictly to export downloads."""
    from ..auth_utils import create_export_ticket

    ticket = create_export_ticket(
        data={
            "sub": current_user.username,
            "tenant_id": str(current_user.tenant_id) if current_user.tenant_id else None,
            "tv": int(current_user.token_version or 0),
        },
        expires_seconds=60,
    )
    return {"ticket": ticket, "expires_in": 60}


async def _resolve_export_manager(
    request: Request,
    ticket: Optional[str],
    session: Session,
) -> User:
    """Resolve manager user from either ?ticket=<export_ticket> or Authorization: Bearer <access_token>."""
    if ticket:
        user = await verify_user_token(ticket, session, expected_type="export")
    else:
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Not authenticated")
        access_token = auth_header.split(" ", 1)[1].strip()
        if not access_token:
            raise HTTPException(status_code=401, detail="Not authenticated")
        user = await verify_user_token(access_token, session, expected_type="access")

    if user.role_system not in (RoleSystem.MANAGER, RoleSystem.ADMIN):
        raise HTTPException(status_code=403, detail="Not authorized")
    if user.tenant_id is not None:
        set_current_tenant_id(user.tenant_id)
    return user


@router.get("/schedules/export/pdf")
async def export_schedule_pdf(
    request: Request,
    start_date: date,
    end_date: date,
    include_drafts: bool = Query(True),
    ticket: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    """Export schedule for date range to print-friendly A4 Landscape PDF."""
    user = await _resolve_export_manager(request, ticket, session)
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be <= end_date")
    if (end_date - start_date).days > 31:
        raise HTTPException(status_code=400, detail="Zakres dat nie może przekraczać 31 dni")

    from ..services.schedule_pdf_service import generate_schedule_pdf

    pdf_buf = generate_schedule_pdf(
        session=session,
        tenant_id=user.tenant_id,
        start_date=start_date,
        end_date=end_date,
        include_drafts=include_drafts,
    )
    return StreamingResponse(
        pdf_buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=grafik_{start_date}_{end_date}.pdf"},
    )


class AvailabilityRemindRequest(BaseModel):
    week_start: date
    week_end: date
    user_ids: Optional[List[UUID]] = None


@router.get("/availability/submission-status")
def get_availability_submission_status(
    week_start: date,
    week_end: date,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user),
):
    from ..services.availability_reminder_service import AvailabilityReminderService

    if week_start > week_end:
        raise HTTPException(status_code=400, detail="week_start must be <= week_end")
    svc = AvailabilityReminderService(session)
    return svc.get_submission_status(current_user.tenant_id, week_start, week_end)


@router.post("/availability/remind")
def send_availability_reminders(
    payload: AvailabilityRemindRequest,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_manager_user),
):
    from ..services.availability_reminder_service import AvailabilityReminderService

    if payload.week_start > payload.week_end:
        raise HTTPException(status_code=400, detail="week_start must be <= week_end")
    svc = AvailabilityReminderService(session)
    return svc.send_reminders(
        tenant_id=current_user.tenant_id,
        week_start=payload.week_start,
        week_end=payload.week_end,
        reminder_type="MANUAL",
        user_ids=payload.user_ids,
        actor=current_user,
        background_tasks=background_tasks,
    )


# --- Module A: Daily Closeout & Payroll ---

@router.post("/closeouts", response_model=DailyCloseoutSummaryResponse)
def upsert_daily_closeout(
    data: DailyCloseoutCreate,
    ops: OperationsService = Depends(get_operations_service),
    current_user: User = Depends(get_manager_user),
):
    return ops.upsert_daily_closeout(data, current_user.id)

@router.get("/closeouts", response_model=List[DailyCloseoutSummaryResponse])
def get_closeouts_range(
    start_date: date,
    end_date: date,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_closeouts_range(start_date, end_date)

@router.get("/closeouts/{target_date}", response_model=DailyCloseoutSummaryResponse)
def get_daily_closeout_summary(
    target_date: date,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_daily_closeout_summary(target_date)

@router.get("/payroll", response_model=MonthlyPayrollResponse)
def get_monthly_payroll(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_monthly_payroll(year, month)

@router.get("/payroll/export/csv")
async def export_monthly_payroll_csv(
    request: Request,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    ticket: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    user = await _resolve_export_manager(request, ticket, session)
    ops = OperationsService(session, user.tenant_id)
    csv_buf = ops.export_monthly_payroll_csv(year, month)
    return StreamingResponse(
        csv_buf,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=payroll_{year}_{month:02d}.csv"},
    )

@router.get("/payroll/export/pdf")
async def export_monthly_payroll_pdf(
    request: Request,
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    ticket: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    user = await _resolve_export_manager(request, ticket, session)
    ops = OperationsService(session, user.tenant_id)
    pdf_buf = ops.export_monthly_payroll_pdf(year, month)
    return StreamingResponse(
        pdf_buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=payroll_{year}_{month:02d}.pdf"},
    )


# --- Module B: Operational Checklists & Digital HACCP ---

@router.get("/checklists", response_model=List[ChecklistTemplateResponse])
def get_checklist_templates(
    include_inactive: bool = Query(False),
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_checklist_templates(include_inactive=include_inactive)

@router.post("/checklists", response_model=ChecklistTemplateResponse, status_code=201)
def create_checklist_template(
    data: ChecklistTemplateCreate,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.create_checklist_template(data)

@router.put("/checklists/{template_id}", response_model=ChecklistTemplateResponse)
def update_checklist_template(
    template_id: UUID,
    data: ChecklistTemplateCreate,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.update_checklist_template(template_id, data)

@router.delete("/checklists/{template_id}")
def delete_checklist_template(
    template_id: UUID,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    ops.delete_checklist_template(template_id)
    return {"status": "deleted"}

@router.get("/checklists/daily/{target_date}", response_model=List[EmployeeChecklistView])
def get_manager_daily_checklists(
    target_date: date,
    ops: OperationsService = Depends(get_operations_service),
    current_user: User = Depends(get_manager_user),
):
    return ops.get_employee_checklists(current_user, target_date)

@router.get("/haccp/devices", response_model=List[HaccpDeviceResponse])
def get_haccp_devices(
    include_inactive: bool = Query(False),
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_haccp_devices(active_only=not include_inactive)

@router.post("/haccp/devices", response_model=HaccpDeviceResponse, status_code=201)
def create_haccp_device(
    data: HaccpDeviceCreate,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.create_haccp_device(data)

@router.delete("/haccp/devices/{device_id}")
def delete_haccp_device(
    device_id: UUID,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    ops.delete_haccp_device(device_id)
    return {"status": "deleted"}

@router.get("/haccp/logs", response_model=List[HaccpLogResponse])
def get_haccp_logs(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    violations_only: bool = Query(False),
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_haccp_logs(start_date=start_date, end_date=end_date, violations_only=violations_only)

@router.post("/haccp/logs", response_model=HaccpLogResponse, status_code=201)
def create_manager_haccp_log(
    data: HaccpLogCreate,
    ops: OperationsService = Depends(get_operations_service),
    current_user: User = Depends(get_manager_user),
):
    return ops.create_haccp_log(current_user, data)

@router.get("/haccp/export/pdf")
async def export_haccp_pdf(
    request: Request,
    start_date: date,
    end_date: date,
    ticket: Optional[str] = Query(None),
    session: Session = Depends(get_session),
):
    user = await _resolve_export_manager(request, ticket, session)
    ops = OperationsService(session, user.tenant_id)
    pdf_buf = ops.export_haccp_pdf(start_date, end_date)
    return StreamingResponse(
        pdf_buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=haccp_sanepid_{start_date}_{end_date}.pdf"},
    )


# --- Module C: Announcements & Read Receipts ---

@router.get("/announcements", response_model=List[AnnouncementManagerResponse])
def get_manager_announcements(
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_manager_announcements()

@router.post("/announcements", response_model=AnnouncementManagerResponse, status_code=201)
def create_announcement(
    data: AnnouncementCreate,
    background_tasks: BackgroundTasks,
    ops: OperationsService = Depends(get_operations_service),
    current_user: User = Depends(get_manager_user),
):
    return ops.create_announcement(current_user, data, background_tasks=background_tasks)

@router.get("/announcements/{announcement_id}/receipts", response_model=AnnouncementManagerResponse)
def get_announcement_receipts(
    announcement_id: UUID,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    return ops.get_announcement_receipts(announcement_id)

@router.delete("/announcements/{announcement_id}")
def delete_announcement(
    announcement_id: UUID,
    ops: OperationsService = Depends(get_operations_service),
    _: User = Depends(get_manager_user),
):
    ops.delete_announcement(announcement_id)
    return {"status": "deleted"}


