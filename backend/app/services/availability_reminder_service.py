from datetime import date, datetime, time, timedelta, timezone
import logging
from typing import Dict, List, Optional
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks
from sqlmodel import Session, select

from ..models import (
    Availability,
    AvailabilityReminderLog,
    LeaveRequest,
    LeaveStatus,
    Notification,
    RestaurantConfig,
    RoleSystem,
    User,
    UserDevice,
)
from .log_service import log_event

logger = logging.getLogger(__name__)
WARSAW_TZ = ZoneInfo("Europe/Warsaw")


def compute_deadline_for_week(
    week_start: date,
    deadline_day: int,
    deadline_time: str,
) -> datetime:
    """Compute availability submission deadline in Europe/Warsaw for the week starting on week_start.

    deadline_day uses 0=Monday .. 6=Sunday of the week directly preceding week_start.
    """
    prev_monday = week_start - timedelta(days=7)
    deadline_date = prev_monday + timedelta(days=int(deadline_day))
    try:
        hour_str, min_str = deadline_time.split(":", 1)
        t_val = time(int(hour_str), int(min_str))
    except (ValueError, AttributeError):
        t_val = time(20, 0)
    return datetime.combine(deadline_date, t_val, tzinfo=WARSAW_TZ)


class AvailabilityReminderService:
    def __init__(self, session: Session):
        self.session = session

    def get_submission_status(
        self,
        tenant_id: int,
        week_start: date,
        week_end: date,
        now_warsaw: Optional[datetime] = None,
    ) -> dict:
        config = self.session.get(RestaurantConfig, tenant_id)
        now_local = now_warsaw or datetime.now(WARSAW_TZ)

        deadline_enabled = bool(getattr(config, "availability_deadline_enabled", False)) if config else False
        deadline_day = int(getattr(config, "availability_deadline_day", 2)) if config else 2
        deadline_time = str(getattr(config, "availability_deadline_time", "20:00")) if config else "20:00"

        deadline_dt: Optional[datetime] = None
        is_past_deadline = False
        if deadline_enabled:
            deadline_dt = compute_deadline_for_week(week_start, deadline_day, deadline_time)
            is_past_deadline = now_local > deadline_dt

        employees = self.session.exec(
            select(User)
            .where(
                User.tenant_id == tenant_id,
                User.role_system == RoleSystem.EMPLOYEE,
                User.is_active == True,
            )
            .order_by(User.full_name)
        ).all()
        emp_ids = [e.id for e in employees]

        submitted_ids = set()
        if emp_ids:
            submitted_ids = set(
                self.session.exec(
                    select(Availability.user_id).where(
                        Availability.user_id.in_(emp_ids),
                        Availability.date >= week_start,
                        Availability.date <= week_end,
                    )
                ).all()
            )

        # Union of approved leave dates per employee in [week_start, week_end]
        total_days = (week_end - week_start).days + 1
        all_days = {week_start + timedelta(days=i) for i in range(max(0, total_days))}
        leave_days_by_user: Dict[UUID, set] = {}
        if emp_ids:
            approved_leaves = self.session.exec(
                select(LeaveRequest).where(
                    LeaveRequest.user_id.in_(emp_ids),
                    LeaveRequest.status == LeaveStatus.APPROVED,
                    LeaveRequest.start_date <= week_end,
                    LeaveRequest.end_date >= week_start,
                )
            ).all()
            for lv in approved_leaves:
                cur = max(lv.start_date, week_start)
                last = min(lv.end_date, week_end)
                s = leave_days_by_user.setdefault(lv.user_id, set())
                while cur <= last:
                    s.add(cur)
                    cur += timedelta(days=1)

        remaining_ids = [uid for uid in emp_ids if uid not in submitted_ids]
        if remaining_ids:
            from .preferences_service import get_auto_submitted_user_ids_with_template
            auto_ids = get_auto_submitted_user_ids_with_template(
                self.session, remaining_ids, tenant_id
            )
            for uid in auto_ids:
                if not all_days.issubset(leave_days_by_user.get(uid, set())):
                    submitted_ids.add(uid)

        users_with_push = set()
        if emp_ids:
            users_with_push = set(
                self.session.exec(
                    select(UserDevice.user_id).where(UserDevice.user_id.in_(emp_ids))
                ).all()
            )

        submitted_list = []
        missing_list = []
        on_full_leave_list = []

        for emp in employees:
            entry = {
                "user_id": str(emp.id),
                "full_name": emp.full_name,
                "email": emp.email,
                "has_push_device": emp.id in users_with_push,
            }
            if emp.id in submitted_ids:
                submitted_list.append(entry)
            elif all_days and all_days.issubset(leave_days_by_user.get(emp.id, set())):
                entry["on_full_leave"] = True
                on_full_leave_list.append(entry)
            else:
                missing_list.append(entry)

        manual_log = self.session.exec(
            select(AvailabilityReminderLog).where(
                AvailabilityReminderLog.tenant_id == tenant_id,
                AvailabilityReminderLog.week_start == week_start,
                AvailabilityReminderLog.reminder_type == "MANUAL",
            )
        ).first()

        return {
            "week_start": week_start.isoformat(),
            "week_end": week_end.isoformat(),
            "deadline_enabled": deadline_enabled,
            "deadline_at": deadline_dt.isoformat() if deadline_dt else None,
            "is_past_deadline": is_past_deadline,
            "total_employees": len(employees),
            "submitted_count": len(submitted_list),
            "missing_count": len(missing_list),
            "submitted": submitted_list,
            "missing": missing_list,
            "on_full_leave": on_full_leave_list,
            "last_manual_reminder_at": manual_log.sent_at.isoformat() if manual_log else None,
        }

    def send_reminders(
        self,
        tenant_id: int,
        week_start: date,
        week_end: date,
        reminder_type: str = "MANUAL",
        user_ids: Optional[List[UUID]] = None,
        actor: Optional[User] = None,
        background_tasks: Optional[BackgroundTasks] = None,
        now_warsaw: Optional[datetime] = None,
    ) -> dict:
        from .push_service import PushService, send_push_to_tokens

        status = self.get_submission_status(
            tenant_id=tenant_id,
            week_start=week_start,
            week_end=week_end,
            now_warsaw=now_warsaw,
        )
        missing_targets = status["missing"]
        if user_ids is not None:
            allowed_ids = {str(uid) for uid in user_ids}
            missing_targets = [m for m in missing_targets if m["user_id"] in allowed_ids]

        title = "Przypomnienie o dyspozycyjności"
        week_label = f"{week_start.strftime('%d.%m')} – {week_end.strftime('%d.%m')}"
        body = f"Uzupełnij dyspozycyjność na tydzień {week_label}."
        if status["deadline_enabled"] and status["deadline_at"]:
            dl_dt = datetime.fromisoformat(status["deadline_at"]).astimezone(WARSAW_TZ)
            body += f" Termin: {dl_dt.strftime('%d.%m.%Y, godz. %H:%M')}."

        from .preferences_service import is_notification_enabled

        push_svc = PushService(self.session)
        notified_ids: List[str] = []

        for target in missing_targets:
            uid = UUID(target["user_id"])
            if not is_notification_enabled(self.session, uid, "availability_reminders"):
                continue
            self.session.add(
                Notification(
                    user_id=uid,
                    title=title,
                    body=body,
                )
            )
            tokens = push_svc._get_user_tokens(uid)
            if tokens:
                push_data = {"category": "availability_reminders"}
                if background_tasks is not None:
                    background_tasks.add_task(send_push_to_tokens, tokens, title, body, push_data)
                else:
                    try:
                        send_push_to_tokens(tokens, title, body, push_data)
                    except Exception:
                        logger.exception("Failed sending availability reminder push to %s", uid)
            notified_ids.append(target["user_id"])

        now_utc = datetime.now(timezone.utc)
        existing_log = self.session.exec(
            select(AvailabilityReminderLog).where(
                AvailabilityReminderLog.tenant_id == tenant_id,
                AvailabilityReminderLog.week_start == week_start,
                AvailabilityReminderLog.reminder_type == reminder_type,
            )
        ).first()
        if existing_log:
            existing_log.sent_count = len(notified_ids)
            existing_log.sent_at = now_utc
            self.session.add(existing_log)
        else:
            self.session.add(
                AvailabilityReminderLog(
                    tenant_id=tenant_id,
                    week_start=week_start,
                    reminder_type=reminder_type,
                    sent_count=len(notified_ids),
                    sent_at=now_utc,
                )
            )

        self.session.commit()
        log_event(
            "AVAILABILITY",
            f"Wysłano przypomnienia o dyspozycyjności ({reminder_type})",
            {
                "tydzien": f"{week_start} - {week_end}",
                "liczba_powiadomionych": len(notified_ids),
                "typ": reminder_type,
            },
            actor=actor or "System",
            tenant_id=tenant_id,
        )
        return {
            "status": "sent",
            "reminder_type": reminder_type,
            "sent_count": len(notified_ids),
            "notified_user_ids": notified_ids,
        }


def run_auto_availability_reminders_once(
    session: Session,
    now_warsaw: Optional[datetime] = None,
) -> int:
    """Send automatic reminders once per tenant/week when inside the configured pre-deadline window."""
    now_local = now_warsaw or datetime.now(WARSAW_TZ)
    today = now_local.date()
    next_monday = today + timedelta(days=(7 - today.weekday()))
    next_sunday = next_monday + timedelta(days=6)

    configs = session.exec(
        select(RestaurantConfig).where(
            RestaurantConfig.is_active == True,
            RestaurantConfig.availability_deadline_enabled == True,
            RestaurantConfig.availability_auto_reminder_enabled == True,
        )
    ).all()

    service = AvailabilityReminderService(session)
    total_sent = 0
    for config in configs:
        already_sent = session.exec(
            select(AvailabilityReminderLog.id).where(
                AvailabilityReminderLog.tenant_id == config.id,
                AvailabilityReminderLog.week_start == next_monday,
                AvailabilityReminderLog.reminder_type == "AUTO",
            )
        ).first()
        if already_sent:
            continue

        deadline_at = compute_deadline_for_week(
            next_monday,
            int(config.availability_deadline_day),
            str(config.availability_deadline_time),
        )
        hours_before = int(config.availability_reminder_hours_before or 24)
        window_start = deadline_at - timedelta(hours=hours_before)

        if window_start <= now_local <= deadline_at:
            result = service.send_reminders(
                tenant_id=config.id,
                week_start=next_monday,
                week_end=next_sunday,
                reminder_type="AUTO",
                now_warsaw=now_local,
            )
            total_sent += result["sent_count"]

    return total_sent
