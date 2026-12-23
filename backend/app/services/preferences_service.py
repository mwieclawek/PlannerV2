import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import HTTPException
from sqlmodel import Session, select

from ..models import (
    Availability,
    AvailabilityStatus,
    JobRole,
    LeaveRequest,
    LeaveStatus,
    RecurringAvailability,
    RestaurantConfig,
    ShiftDefinition,
    User,
    UserPreferences,
)
from ..schemas.preferences import (
    RecurringAvailabilityItem,
    UserPreferencesResponse,
    UserPreferencesUpdate,
)

logger = logging.getLogger(__name__)

DEFAULT_GCAL_TITLE_TEMPLATE = "{rola} - {restauracja}"

GCAL_PLACEHOLDERS: List[Dict[str, str]] = [
    {"token": "{rola}", "label": "Rola"},
    {"token": "{zmiana}", "label": "Zmiana"},
    {"token": "{restauracja}", "label": "Restauracja"},
    {"token": "{godziny}", "label": "Godziny"},
]

NOTIFICATION_CATEGORY_FIELD_MAP: Dict[str, str] = {
    "schedule_published": "notify_schedule_published",
    "shift_changes": "notify_shift_changes",
    "giveaways": "notify_giveaways",
    "leaves": "notify_leaves",
    "availability_reminders": "notify_availability_reminders",
    "announcements": "notify_announcements",
    "attendance": "notify_attendance",
}


def get_user_preferences(session: Session, user: User) -> UserPreferences:
    """Returns persisted UserPreferences or a transient default object without writing."""
    prefs = session.get(UserPreferences, user.id)
    if prefs is not None:
        return prefs
    return UserPreferences(user_id=user.id, tenant_id=user.tenant_id)


def parse_preferred_role_ids(prefs: UserPreferences) -> List[int]:
    """Safely decodes preferred_role_ids_json into a deduplicated list of ints."""
    raw = getattr(prefs, "preferred_role_ids_json", None) or "[]"
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    result: List[int] = []
    seen = set()
    for item in parsed:
        try:
            rid = int(item)
        except (TypeError, ValueError):
            continue
        if rid not in seen:
            seen.add(rid)
            result.append(rid)
    return result


def compute_max_shift_duration_hours(session: Session, tenant_id: Optional[int]) -> float:
    """Computes the longest shift duration (in hours) defined for the restaurant."""
    query = select(ShiftDefinition)
    if tenant_id is not None:
        query = query.where(ShiftDefinition.tenant_id == tenant_id)
    shifts = session.exec(query).all()
    if not shifts:
        return 8.0
    max_minutes = 0
    for s in shifts:
        start_m = s.start_time.hour * 60 + s.start_time.minute
        end_m = s.end_time.hour * 60 + s.end_time.minute
        if end_m <= start_m:
            end_m += 24 * 60
        dur = end_m - start_m
        if dur > max_minutes:
            max_minutes = dur
    if max_minutes <= 0:
        return 8.0
    return round(max_minutes / 60.0, 1)


def _safe_replace_template(template: str, mapping: Dict[str, str]) -> str:
    result = template
    for token, value in mapping.items():
        result = result.replace(token, value)
    return " ".join(result.split()).strip()


def render_gcal_event(
    prefs: UserPreferences,
    role_name: str,
    shift_name: str,
    restaurant_name: str,
    hours_str: str,
    address: Optional[str] = None,
    coworkers: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Renders Google Calendar event summary, description, location, and reminders."""
    cw_text = ", ".join(coworkers) if coworkers else ""
    mapping = {
        "{rola}": role_name,
        "{zmiana}": shift_name,
        "{restauracja}": restaurant_name,
        "{godziny}": hours_str,
        # Backward compatibility for previously saved English placeholders
        "{role}": role_name,
        "{shift}": shift_name,
        "{restaurant}": restaurant_name,
        "{hours}": hours_str,
    }

    raw_template = (prefs.gcal_title_template or "").strip() or DEFAULT_GCAL_TITLE_TEMPLATE
    summary = _safe_replace_template(raw_template, mapping)
    if not summary:
        summary = f"{role_name} - {restaurant_name}"

    desc_lines: List[str] = []
    if prefs.gcal_include_restaurant_name:
        desc_lines.append(f"Grafik pracy: {restaurant_name}")
    if prefs.gcal_include_role:
        desc_lines.append(f"Stanowisko: {role_name}")
    if prefs.gcal_include_shift_name:
        desc_lines.append(f"Zmiana: {shift_name}")
    if prefs.gcal_include_hours:
        desc_lines.append(f"Godziny: {hours_str}")
    if prefs.gcal_include_coworkers and cw_text:
        desc_lines.append(f"Na zmianie: {cw_text}")

    event_payload: Dict[str, Any] = {
        "summary": summary,
        "description": "\n".join(desc_lines),
    }

    clean_address = (address or "").strip()
    if prefs.gcal_include_address and clean_address:
        event_payload["location"] = clean_address

    if prefs.gcal_reminder_minutes is None:
        event_payload["reminders"] = {"useDefault": True}
    elif prefs.gcal_reminder_minutes == 0:
        event_payload["reminders"] = {"useDefault": False, "overrides": []}
    else:
        event_payload["reminders"] = {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": int(prefs.gcal_reminder_minutes)}],
        }

    return event_payload


def _get_restaurant_config(session: Session, tenant_id: Optional[int]) -> Optional[RestaurantConfig]:
    if tenant_id is not None:
        cfg = session.get(RestaurantConfig, tenant_id)
        if cfg is not None:
            return cfg
    return session.exec(select(RestaurantConfig)).first()


def _ordered_assigned_roles(user: User, preferred_ids: List[int]) -> List[Dict[str, Any]]:
    roles = list(getattr(user, "job_roles", []) or [])
    by_id = {int(r.id): r for r in roles if r.id is not None}
    ordered_ids: List[int] = []
    for rid in preferred_ids:
        if rid in by_id and rid not in ordered_ids:
            ordered_ids.append(rid)
    for rid in sorted(by_id.keys()):
        if rid not in ordered_ids:
            ordered_ids.append(rid)
    return [
        {
            "id": int(by_id[rid].id),
            "name": by_id[rid].name,
            "color_hex": by_id[rid].color_hex,
        }
        for rid in ordered_ids
    ]


def build_preferences_response(session: Session, user: User) -> UserPreferencesResponse:
    prefs = get_user_preferences(session, user)
    pref_role_ids = parse_preferred_role_ids(prefs)
    assigned_roles = _ordered_assigned_roles(user, pref_role_ids)
    valid_role_ids = [r["id"] for r in assigned_roles]

    config = _get_restaurant_config(session, user.tenant_id)
    rest_name = (
        config.name.strip()
        if (config and getattr(config, "name", None) and config.name.strip())
        else "RestoPlan"
    )
    rest_addr = getattr(config, "address", None) if config else None

    sample_role = assigned_roles[0]["name"] if assigned_roles else "Barista"
    preview = render_gcal_event(
        prefs=prefs,
        role_name=sample_role,
        shift_name="Poranna",
        restaurant_name=rest_name,
        hours_str="08:00 - 16:00",
        address=rest_addr,
        coworkers=["Anna Kowalska", "Jan Nowak"],
    )

    return UserPreferencesResponse(
        gcal_title_template=prefs.gcal_title_template,
        gcal_include_role=prefs.gcal_include_role,
        gcal_include_shift_name=prefs.gcal_include_shift_name,
        gcal_include_restaurant_name=prefs.gcal_include_restaurant_name,
        gcal_include_hours=prefs.gcal_include_hours,
        gcal_include_coworkers=prefs.gcal_include_coworkers,
        gcal_include_address=prefs.gcal_include_address,
        gcal_reminder_minutes=prefs.gcal_reminder_minutes,
        default_schedule_scope=prefs.default_schedule_scope,
        default_team_view_mode=prefs.default_team_view_mode,
        default_start_tab=prefs.default_start_tab,
        auto_fill_availability_from_template=prefs.auto_fill_availability_from_template,
        use_template_as_solver_fallback=prefs.use_template_as_solver_fallback,
        notify_schedule_published=prefs.notify_schedule_published,
        notify_shift_changes=prefs.notify_shift_changes,
        notify_giveaways=prefs.notify_giveaways,
        notify_leaves=prefs.notify_leaves,
        notify_availability_reminders=prefs.notify_availability_reminders,
        notify_announcements=prefs.notify_announcements,
        notify_attendance=prefs.notify_attendance,
        prefer_longer_shifts=prefs.prefer_longer_shifts,
        prefer_role_order=prefs.prefer_role_order,
        preferred_role_ids=valid_role_ids if pref_role_ids else valid_role_ids,
        max_shift_duration_hours=compute_max_shift_duration_hours(session, user.tenant_id),
        assigned_roles=assigned_roles,
        available_gcal_placeholders=GCAL_PLACEHOLDERS,
        gcal_preview_title=preview["summary"],
        gcal_preview_description=preview["description"],
        updated_at=prefs.updated_at,
    )


def update_user_preferences(
    session: Session,
    user: User,
    payload: UserPreferencesUpdate,
) -> UserPreferencesResponse:
    prefs = session.get(UserPreferences, user.id)
    if prefs is None:
        prefs = UserPreferences(user_id=user.id, tenant_id=user.tenant_id)

    update_data = payload.model_dump(exclude_unset=True)
    preferred_role_ids = update_data.pop("preferred_role_ids", None)

    for key, value in update_data.items():
        if key == "gcal_title_template" and (value is None or not str(value).strip()):
            setattr(prefs, key, DEFAULT_GCAL_TITLE_TEMPLATE)
        else:
            setattr(prefs, key, value)

    if preferred_role_ids is not None:
        user_role_ids = {int(r.id) for r in (getattr(user, "job_roles", []) or []) if r.id is not None}
        cleaned: List[int] = []
        seen = set()
        for rid in preferred_role_ids:
            rid_int = int(rid)
            if rid_int in user_role_ids and rid_int not in seen:
                seen.add(rid_int)
                cleaned.append(rid_int)
        prefs.preferred_role_ids_json = json.dumps(cleaned)

    prefs.tenant_id = user.tenant_id
    prefs.updated_at = datetime.now(timezone.utc)
    session.add(prefs)
    session.commit()
    session.refresh(prefs)
    return build_preferences_response(session, user)


_NOTIFICATION_CATEGORY_ALIASES: Dict[str, str] = {
    "announcement": "announcements",
    "giveaway": "giveaways",
    "leave": "leaves",
    "shift_change": "shift_changes",
    "availability_reminder": "availability_reminders",
}


def is_notification_enabled(
    session: Session,
    user_id: UUID,
    category: Optional[str],
) -> bool:
    """Returns False only if the user explicitly muted the given notification category."""
    if not category:
        return True
    key = str(category).strip().lower()
    canonical = _NOTIFICATION_CATEGORY_ALIASES.get(key, key)
    field_name = NOTIFICATION_CATEGORY_FIELD_MAP.get(canonical)
    if not field_name:
        return True
    prefs = session.get(UserPreferences, user_id)
    if prefs is None:
        return True
    return bool(getattr(prefs, field_name, True))


def get_recurring_template(session: Session, user_id: UUID) -> List[RecurringAvailabilityItem]:
    rows = session.exec(
        select(RecurringAvailability)
        .where(RecurringAvailability.user_id == user_id)
        .order_by(RecurringAvailability.day_of_week, RecurringAvailability.shift_def_id)
    ).all()
    return [
        RecurringAvailabilityItem(
            day_of_week=r.day_of_week,
            shift_def_id=r.shift_def_id,
            status=r.status,
        )
        for r in rows
    ]


def save_recurring_template(
    session: Session,
    user: User,
    items: List[RecurringAvailabilityItem],
) -> List[RecurringAvailabilityItem]:
    shift_ids = {int(item.shift_def_id) for item in items}
    if shift_ids:
        query = select(ShiftDefinition.id).where(ShiftDefinition.id.in_(shift_ids))
        if user.tenant_id is not None:
            query = query.where(ShiftDefinition.tenant_id == user.tenant_id)
        found_ids = set(session.exec(query).all())
        if len(found_ids) != len(shift_ids):
            raise HTTPException(status_code=404, detail="Shift definition not found")

    existing = session.exec(
        select(RecurringAvailability).where(RecurringAvailability.user_id == user.id)
    ).all()
    for row in existing:
        session.delete(row)
    session.flush()

    # Deduplicate by (day_of_week, shift_def_id) keeping last entry
    dedup: Dict[tuple, RecurringAvailabilityItem] = {}
    for item in items:
        dedup[(int(item.day_of_week), int(item.shift_def_id))] = item

    for (dow, s_id), item in sorted(dedup.items()):
        session.add(
            RecurringAvailability(
                user_id=user.id,
                day_of_week=dow,
                shift_def_id=s_id,
                status=item.status,
            )
        )

    session.commit()
    return get_recurring_template(session, user.id)


def apply_recurring_template(
    session: Session,
    user: User,
    start_date: date,
    end_date: date,
    overwrite_existing: bool = False,
) -> Dict[str, int]:
    if end_date < start_date:
        raise HTTPException(status_code=400, detail="end_date must be >= start_date")
    if (end_date - start_date).days > 366:
        raise HTTPException(status_code=400, detail="Zakres dat nie może przekraczać 366 dni")

    template_rows = session.exec(
        select(RecurringAvailability).where(RecurringAvailability.user_id == user.id)
    ).all()
    if user.tenant_id is not None and template_rows:
        valid_shift_ids = set(
            session.exec(
                select(ShiftDefinition.id).where(ShiftDefinition.tenant_id == user.tenant_id)
            ).all()
        )
        template_rows = [r for r in template_rows if r.shift_def_id in valid_shift_ids]
    if not template_rows:
        return {"applied": 0, "skipped_leave_days": 0}

    template_by_dow: Dict[int, List[RecurringAvailability]] = {}
    for row in template_rows:
        template_by_dow.setdefault(int(row.day_of_week), []).append(row)

    # Collect dates blocked by APPROVED or PENDING leave requests
    leaves = session.exec(
        select(LeaveRequest).where(
            LeaveRequest.user_id == user.id,
            LeaveRequest.status.in_([LeaveStatus.APPROVED, LeaveStatus.PENDING]),
            LeaveRequest.start_date <= end_date,
            LeaveRequest.end_date >= start_date,
        )
    ).all()
    blocked_dates = set()
    for lr in leaves:
        cur = max(start_date, lr.start_date)
        end_lr = min(end_date, lr.end_date)
        while cur <= end_lr:
            blocked_dates.add(cur)
            cur += timedelta(days=1)

    existing_rows = session.exec(
        select(Availability).where(
            Availability.user_id == user.id,
            Availability.date >= start_date,
            Availability.date <= end_date,
        )
    ).all()
    existing_map = {(a.date, a.shift_def_id): a for a in existing_rows}

    applied = 0
    skipped_leave_days = 0
    cur_date = start_date
    while cur_date <= end_date:
        if cur_date in blocked_dates:
            skipped_leave_days += 1
            cur_date += timedelta(days=1)
            continue
        for tmpl in template_by_dow.get(cur_date.weekday(), []):
            key = (cur_date, tmpl.shift_def_id)
            if key in existing_map:
                if overwrite_existing:
                    existing_map[key].status = tmpl.status
                    session.add(existing_map[key])
                    applied += 1
            else:
                session.add(
                    Availability(
                        user_id=user.id,
                        date=cur_date,
                        shift_def_id=tmpl.shift_def_id,
                        status=tmpl.status,
                    )
                )
                applied += 1
        cur_date += timedelta(days=1)

    session.commit()
    return {"applied": applied, "skipped_leave_days": skipped_leave_days}


def get_auto_submitted_user_ids_with_template(
    session: Session,
    user_ids: Sequence[UUID],
    tenant_id: Optional[int],
) -> set[UUID]:
    """Return subset of user_ids with use_template_as_solver_fallback=True and >=1 valid template row."""
    if not user_ids:
        return set()
    pref_uids = set(
        session.exec(
            select(UserPreferences.user_id).where(
                UserPreferences.user_id.in_(list(user_ids)),
                UserPreferences.use_template_as_solver_fallback == True,
            )
        ).all()
    )
    if not pref_uids:
        return set()
    tmpl_q = select(RecurringAvailability.user_id, RecurringAvailability.shift_def_id).where(
        RecurringAvailability.user_id.in_(list(pref_uids))
    )
    tmpl_rows = session.exec(tmpl_q).all()
    if not tmpl_rows:
        return set()
    valid_shift_ids: Optional[set[int]] = None
    if tenant_id is not None:
        valid_shift_ids = set(
            session.exec(
                select(ShiftDefinition.id).where(ShiftDefinition.tenant_id == tenant_id)
            ).all()
        )
    result: set[UUID] = set()
    for uid, sid in tmpl_rows:
        if valid_shift_ids is None or sid in valid_shift_ids:
            result.add(uid)
    return result


def expand_auto_submitted_availability(
    session: Session,
    user_id: UUID,
    tenant_id: Optional[int],
    start_date: date,
    end_date: date,
) -> List[Availability]:
    """
    Expand a user's recurring availability template into transient Availability objects
    when use_template_as_solver_fallback=True. Respects APPROVED/PENDING leave days.
    Does NOT persist rows to the session.
    """
    prefs = session.get(UserPreferences, user_id)
    if prefs is None or not prefs.use_template_as_solver_fallback:
        return []

    template_rows = session.exec(
        select(RecurringAvailability).where(RecurringAvailability.user_id == user_id)
    ).all()
    if not template_rows:
        return []

    if tenant_id is not None:
        valid_shift_ids = set(
            session.exec(
                select(ShiftDefinition.id).where(ShiftDefinition.tenant_id == tenant_id)
            ).all()
        )
        template_rows = [r for r in template_rows if r.shift_def_id in valid_shift_ids]
    if not template_rows:
        return []

    leaves = session.exec(
        select(LeaveRequest).where(
            LeaveRequest.user_id == user_id,
            LeaveRequest.status.in_([LeaveStatus.APPROVED, LeaveStatus.PENDING]),
            LeaveRequest.start_date <= end_date,
            LeaveRequest.end_date >= start_date,
        )
    ).all()
    blocked_dates = set()
    for lr in leaves:
        cur = max(start_date, lr.start_date)
        end_lr = min(end_date, lr.end_date)
        while cur <= end_lr:
            blocked_dates.add(cur)
            cur += timedelta(days=1)

    template_by_dow: Dict[int, List[RecurringAvailability]] = {}
    for row in template_rows:
        template_by_dow.setdefault(int(row.day_of_week), []).append(row)

    expanded: List[Availability] = []
    cur_date = start_date
    while cur_date <= end_date:
        if cur_date not in blocked_dates:
            for tmpl in template_by_dow.get(cur_date.weekday(), []):
                expanded.append(
                    Availability(
                        id=uuid5(
                            NAMESPACE_URL,
                            f"tmpl:{user_id}:{cur_date.isoformat()}:{tmpl.shift_def_id}",
                        ),
                        user_id=user_id,
                        date=cur_date,
                        shift_def_id=tmpl.shift_def_id,
                        status=tmpl.status,
                    )
                )
        cur_date += timedelta(days=1)
    return expanded
