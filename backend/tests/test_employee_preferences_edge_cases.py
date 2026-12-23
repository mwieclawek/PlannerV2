from datetime import date, time, timedelta
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks
from httpx import AsyncClient
from sqlmodel import Session, select

from app.auth_utils import get_password_hash
from app.models import (
    Availability,
    AvailabilityStatus,
    JobRole,
    LeaveRequest,
    LeaveStatus,
    Notification,
    RecurringAvailability,
    RestaurantConfig,
    RoleSystem,
    Schedule,
    ShiftDefinition,
    ShiftGiveaway,
    User,
    UserDevice,
    UserJobRoleLink,
    UserPreferences,
)
from app.schemas.operations import AnnouncementCreate
from app.services.employee_service import EmployeeService
from app.services.google_calendar_service import GoogleCalendarService
from app.services.manager_service import ManagerService
from app.services.operations_service import OperationsService
from app.services.preferences_service import (
    DEFAULT_GCAL_TITLE_TEMPLATE,
    compute_max_shift_duration_hours,
    is_notification_enabled,
    parse_preferred_role_ids,
    render_gcal_event,
)
from app.services.push_service import PushService


@pytest.mark.asyncio
async def test_preferences_validation_all_boundaries(
    client: AsyncClient,
    employee_headers: dict,
):
    # gcal_title_template length 120 OK, 121 rejected
    ok_120 = "A" * 120
    res_120 = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"gcal_title_template": ok_120},
    )
    assert res_120.status_code == 200
    assert res_120.json()["gcal_title_template"] == ok_120

    res_121 = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"gcal_title_template": "A" * 121},
    )
    assert res_121.status_code == 422

    # Whitespace-only and empty string reset to default Polish template
    for blank in ("   ", ""):
        res_blank = await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"gcal_title_template": blank},
        )
        assert res_blank.status_code == 200
        assert res_blank.json()["gcal_title_template"] == DEFAULT_GCAL_TITLE_TEMPLATE

    # gcal_reminder_minutes boundaries: -1 / 10081 rejected; 0 / 10080 accepted; explicit null resets
    for bad_rem in (-1, 10081):
        r = await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"gcal_reminder_minutes": bad_rem},
        )
        assert r.status_code == 422

    for ok_rem in (0, 10080, 60):
        r = await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"gcal_reminder_minutes": ok_rem},
        )
        assert r.status_code == 200
        assert r.json()["gcal_reminder_minutes"] == ok_rem

    res_null = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"gcal_reminder_minutes": None},
    )
    assert res_null.status_code == 200
    assert res_null.json()["gcal_reminder_minutes"] is None

    # default_team_view_mode validation
    assert (
        await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"default_team_view_mode": "invalid"},
        )
    ).status_code == 422
    for mode in ("grid", "list"):
        r = await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"default_team_view_mode": mode},
        )
        assert r.status_code == 200
        assert r.json()["default_team_view_mode"] == mode

    # default_start_tab boundaries: -1 / 5 rejected; 0 / 4 accepted
    for bad_tab in (-1, 5):
        assert (
            await client.put(
                "/employee/preferences",
                headers=employee_headers,
                json={"default_start_tab": bad_tab},
            )
        ).status_code == 422
    for ok_tab in (0, 4):
        r = await client.put(
            "/employee/preferences",
            headers=employee_headers,
            json={"default_start_tab": ok_tab},
        )
        assert r.status_code == 200
        assert r.json()["default_start_tab"] == ok_tab

    # Partial PUT preserves previously set fields
    await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={
            "default_schedule_scope": "team",
            "default_team_view_mode": "list",
            "prefer_longer_shifts": True,
        },
    )
    partial = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"notify_leaves": False},
    )
    assert partial.status_code == 200
    pdata = partial.json()
    assert pdata["notify_leaves"] is False
    assert pdata["default_schedule_scope"] == "team"
    assert pdata["default_team_view_mode"] == "list"
    assert pdata["prefer_longer_shifts"] is True


@pytest.mark.asyncio
async def test_preferences_role_ordering_resilience_after_role_changes(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
):
    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None

    r1 = JobRole(name="R1", color_hex="#111111", tenant_id=emp.tenant_id)
    r2 = JobRole(name="R2", color_hex="#222222", tenant_id=emp.tenant_id)
    r3 = JobRole(name="R3", color_hex="#333333", tenant_id=emp.tenant_id)
    r4 = JobRole(name="R4", color_hex="#444444", tenant_id=emp.tenant_id)
    session.add_all([r1, r2, r3, r4])
    session.commit()
    for r in (r1, r2, r3, r4):
        session.refresh(r)
        if r.id != r4.id:
            session.add(UserJobRoleLink(user_id=emp.id, role_id=r.id))
    session.commit()

    # Partial preferred_role_ids -> missing assigned role appended deterministically
    res_part = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"preferred_role_ids": [r3.id, r1.id]},
    )
    assert res_part.status_code == 200
    assert res_part.json()["preferred_role_ids"] == [r3.id, r1.id, r2.id]

    # Duplicate & foreign IDs filtered/deduplicated
    res_dup = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"preferred_role_ids": [r2.id, r2.id, 999999, r1.id, r3.id]},
    )
    assert res_dup.status_code == 200
    assert res_dup.json()["preferred_role_ids"] == [r2.id, r1.id, r3.id]

    # Manager removes R3 and adds R4 -> GET drops R3, keeps [R2, R1], appends R4
    link_r3 = session.exec(
        select(UserJobRoleLink).where(
            UserJobRoleLink.user_id == emp.id, UserJobRoleLink.role_id == r3.id
        )
    ).first()
    if link_r3:
        session.delete(link_r3)
    session.add(UserJobRoleLink(user_id=emp.id, role_id=r4.id))
    session.commit()

    res_after = await client.get("/employee/preferences", headers=employee_headers)
    assert res_after.status_code == 200
    assert res_after.json()["preferred_role_ids"] == [r2.id, r1.id, r4.id]

    # Corrupt preferred_role_ids_json never crashes parse_preferred_role_ids
    for raw_bad in ("not-json", "{}", '["bad", 5, 5, null, 2]'):
        prefs_obj = UserPreferences(user_id=emp.id, tenant_id=emp.tenant_id, preferred_role_ids_json=raw_bad)
        parsed = parse_preferred_role_ids(prefs_obj)
        if raw_bad == '["bad", 5, 5, null, 2]':
            assert parsed == [5, 2]
        else:
            assert parsed == []


def test_max_shift_duration_hours_edge_cases(session: Session):
    t_empty = RestaurantConfig(name="Empty Shifts", slug=f"empty-{uuid4().hex[:6]}")
    t_a = RestaurantConfig(name="Tenant A", slug=f"ta-{uuid4().hex[:6]}")
    t_b = RestaurantConfig(name="Tenant B", slug=f"tb-{uuid4().hex[:6]}")
    session.add_all([t_empty, t_a, t_b])
    session.commit()
    for t in (t_empty, t_a, t_b):
        session.refresh(t)

    # No shifts defined -> fallback 8.0
    assert compute_max_shift_duration_hours(session, t_empty.id) == 8.0

    # Midnight crossing shifts
    session.add_all([
        ShiftDefinition(name="S6", start_time=time(8, 0), end_time=time(14, 0), tenant_id=t_a.id),
        ShiftDefinition(name="S85", start_time=time(20, 0), end_time=time(4, 30), tenant_id=t_a.id),
        ShiftDefinition(name="S8", start_time=time(22, 0), end_time=time(6, 0), tenant_id=t_a.id),
        # Foreign tenant B has a 14h shift - must NOT leak into tenant A
        ShiftDefinition(name="B14", start_time=time(6, 0), end_time=time(20, 0), tenant_id=t_b.id),
    ])
    session.commit()

    assert compute_max_shift_duration_hours(session, t_a.id) == 8.5
    assert compute_max_shift_duration_hours(session, t_b.id) == 14.0

    # Full 24h shift (08:00 -> 08:00)
    session.add(ShiftDefinition(name="S24", start_time=time(8, 0), end_time=time(8, 0), tenant_id=t_empty.id))
    session.commit()
    assert compute_max_shift_duration_hours(session, t_empty.id) == 24.0


def test_gcal_render_and_build_event_edge_cases(session: Session):
    cfg = RestaurantConfig(name="Kawiarnia Test", slug=f"gcal-{uuid4().hex[:6]}", address="   ")
    other_cfg = RestaurantConfig(name="Obcy Lokal", slug=f"gcal-oth-{uuid4().hex[:6]}", address="ul. Obca 1")
    session.add_all([cfg, other_cfg])
    session.commit()
    session.refresh(cfg)
    session.refresh(other_cfg)

    role = JobRole(name="Barista", color_hex="#112233", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Poranna", start_time=time(8, 0), end_time=time(16, 0), tenant_id=cfg.id)
    other_shift = ShiftDefinition(name="Wieczor", start_time=time(16, 0), end_time=time(23, 0), tenant_id=cfg.id)
    session.add_all([role, shift, other_shift])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(other_shift)

    def _mk_user(name: str, full_name: str, tenant_id: int) -> User:
        u = User(
            username=f"{name}_{uuid4().hex[:5]}",
            email=f"{name}_{uuid4().hex[:5]}@test.pl",
            password_hash="h",
            full_name=full_name,
            role_system=RoleSystem.EMPLOYEE,
            tenant_id=tenant_id,
        )
        session.add(u)
        session.commit()
        session.refresh(u)
        return u

    u_me = _mk_user("me", "Ja Pracownik", cfg.id)
    u_pub_b = _mk_user("pb", "Zofia Published", cfg.id)
    u_pub_a = _mk_user("pa", "Adam Published", cfg.id)
    u_draft = _mk_user("dr", "Draft Nieopublikowany", cfg.id)
    u_diff_shift = _mk_user("ds", "Inna Zmiana", cfg.id)
    u_foreign = _mk_user("fg", "Obcy Tenant", other_cfg.id)

    # 1. Mixed Polish + legacy English placeholders, stray braces, blank fallback
    p_mix = UserPreferences(
        user_id=u_me.id,
        tenant_id=cfg.id,
        gcal_title_template="{rola} | {shift} | {restauracja} | {hours}",
    )
    rendered_mix = render_gcal_event(p_mix, "Barista", "Poranna", "Kawiarnia", "08:00 - 16:00")
    assert rendered_mix["summary"] == "Barista | Poranna | Kawiarnia | 08:00 - 16:00"

    p_weird = UserPreferences(
        user_id=u_me.id,
        tenant_id=cfg.id,
        gcal_title_template="{rola} {nieznany} {{x}}",
    )
    rendered_weird = render_gcal_event(p_weird, "Barista", "Poranna", "Kawiarnia", "08:00 - 16:00")
    assert rendered_weird["summary"] == "Barista {nieznany} {{x}}"

    p_empty = UserPreferences(user_id=u_me.id, tenant_id=cfg.id, gcal_title_template="   ")
    rendered_empty = render_gcal_event(p_empty, "Barista", "Poranna", "Kawiarnia", "08:00 - 16:00")
    assert rendered_empty["summary"] == "Barista - Kawiarnia"

    # 2. All include flags False -> empty description, no location; reminder 0 -> overrides: []
    p_min = UserPreferences(
        user_id=u_me.id,
        tenant_id=cfg.id,
        gcal_include_role=False,
        gcal_include_shift_name=False,
        gcal_include_restaurant_name=False,
        gcal_include_hours=False,
        gcal_include_coworkers=False,
        gcal_include_address=True,
        gcal_reminder_minutes=0,
    )
    rendered_min = render_gcal_event(p_min, "Barista", "Poranna", "Kawiarnia", "08:00 - 16:00", address="   ")
    assert rendered_min["description"] == ""
    assert "location" not in rendered_min
    assert rendered_min["reminders"] == {"useDefault": False, "overrides": []}

    # 3. _build_event coworker filtering (alone vs mixed published/draft/foreign) & missing-role fallback
    d = date(2027, 1, 15)
    s_me = Schedule(date=d, shift_def_id=shift.id, user_id=u_me.id, role_id=role.id, is_published=True)
    session.add(s_me)
    session.add(
        UserPreferences(
            user_id=u_me.id,
            tenant_id=cfg.id,
            gcal_include_coworkers=True,
            gcal_include_address=True,
            gcal_reminder_minutes=15,
        )
    )
    session.commit()

    gcal = GoogleCalendarService(session)
    s_me_no_role = Schedule(date=d, shift_def_id=shift.id, user_id=u_me.id, role_id=None, is_published=True)
    ev_no_role = gcal._build_event(u_me, s_me_no_role, shift)
    assert ev_no_role["summary"] == "Pracownik - Kawiarnia Test"

    ev_alone = gcal._build_event(u_me, s_me, shift)
    assert ev_alone["summary"] == "Barista - Kawiarnia Test"
    assert "Na zmianie:" not in ev_alone["description"]
    assert "location" not in ev_alone  # whitespace address omitted
    assert ev_alone["reminders"] == {
        "useDefault": False,
        "overrides": [{"method": "popup", "minutes": 15}],
    }

    session.add_all([
        Schedule(date=d, shift_def_id=shift.id, user_id=u_pub_b.id, role_id=role.id, is_published=True),
        Schedule(date=d, shift_def_id=shift.id, user_id=u_pub_a.id, role_id=role.id, is_published=True),
        Schedule(date=d, shift_def_id=shift.id, user_id=u_draft.id, role_id=role.id, is_published=False),
        Schedule(date=d, shift_def_id=other_shift.id, user_id=u_diff_shift.id, role_id=role.id, is_published=True),
        Schedule(date=d, shift_def_id=shift.id, user_id=u_foreign.id, role_id=role.id, is_published=True),
    ])
    session.commit()

    ev_with_cw = gcal._build_event(u_me, s_me, shift)
    assert "Na zmianie: Adam Published, Zofia Published" in ev_with_cw["description"]
    assert "Draft Nieopublikowany" not in ev_with_cw["description"]
    assert "Inna Zmiana" not in ev_with_cw["description"]
    assert "Obcy Tenant" not in ev_with_cw["description"]
    assert "Ja Pracownik" not in ev_with_cw["description"]


@pytest.mark.asyncio
async def test_recurring_template_update_overwrite_dedup_clear_and_validation(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
):
    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=emp.tenant_id)
    session.add(shift)
    session.commit()
    session.refresh(shift)

    # Apply on empty template -> 0
    empty_apply = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-04", "end_date": "2027-01-10"},
    )
    assert empty_apply.status_code == 200
    assert empty_apply.json() == {"applied": 0, "skipped_leave_days": 0}

    # Invalid day_of_week rejected
    for bad_dow in (-1, 7):
        res_bad = await client.put(
            "/employee/availability/template",
            headers=employee_headers,
            json={"items": [{"day_of_week": bad_dow, "shift_def_id": shift.id, "status": "AVAILABLE"}]},
        )
        assert res_bad.status_code == 422

    # Initial save
    s1 = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={"items": [{"day_of_week": 0, "shift_def_id": shift.id, "status": "AVAILABLE"}]},
    )
    assert s1.status_code == 200
    assert len(s1.json()) == 1

    # UPDATE overlapping (day_of_week=0, shift_def_id) MUST succeed (flush before insert!)
    # Plus duplicate (0, shift.id) keeps last entry (UNAVAILABLE)
    s2 = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={
            "items": [
                {"day_of_week": 0, "shift_def_id": shift.id, "status": "AVAILABLE"},
                {"day_of_week": 0, "shift_def_id": shift.id, "status": "UNAVAILABLE"},
                {"day_of_week": 1, "shift_def_id": shift.id, "status": "AVAILABLE"},
            ]
        },
    )
    assert s2.status_code == 200
    items = {(i["day_of_week"], i["shift_def_id"]): i["status"] for i in s2.json()}
    assert items == {(0, shift.id): "UNAVAILABLE", (1, shift.id): "AVAILABLE"}

    # Date range validation: end < start and > 366 days
    bad_order = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-10", "end_date": "2027-01-04"},
    )
    assert bad_order.status_code == 400

    too_long = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-01", "end_date": "2028-02-01"},
    )
    assert too_long.status_code == 400

    # Clear template with items=[]
    cleared = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={"items": []},
    )
    assert cleared.status_code == 200
    assert cleared.json() == []
    assert (await client.get("/employee/availability/template", headers=employee_headers)).json() == []


@pytest.mark.asyncio
async def test_recurring_template_apply_leave_statuses_and_multiweek_cross_month(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
):
    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=emp.tenant_id)
    other_emp = User(
        username=f"other_emp_{uuid4().hex[:5]}",
        email=f"other_{uuid4().hex[:5]}@test.pl",
        password_hash="h",
        full_name="Other Emp",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=emp.tenant_id,
    )
    session.add_all([shift, other_emp])
    session.commit()
    session.refresh(shift)
    session.refresh(other_emp)

    # Save Monday (0) and Sunday (6)
    save = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={
            "items": [
                {"day_of_week": 0, "shift_def_id": shift.id, "status": "AVAILABLE"},
                {"day_of_week": 6, "shift_def_id": shift.id, "status": "UNAVAILABLE"},
            ]
        },
    )
    assert save.status_code == 200

    # Leaves on 4 matching days in 2026-12-28 (Mon) .. 2027-01-10 (Sun):
    # - 2026-12-28 (Mon): APPROVED -> SKIP
    # - 2027-01-03 (Sun): PENDING -> SKIP
    # - 2027-01-04 (Mon): REJECTED -> APPLY
    # - 2027-01-10 (Sun): CANCELLED -> APPLY
    session.add_all([
        LeaveRequest(user_id=emp.id, start_date=date(2026, 12, 28), end_date=date(2026, 12, 28), reason="a", status=LeaveStatus.APPROVED),
        LeaveRequest(user_id=emp.id, start_date=date(2027, 1, 3), end_date=date(2027, 1, 3), reason="p", status=LeaveStatus.PENDING),
        LeaveRequest(user_id=emp.id, start_date=date(2027, 1, 4), end_date=date(2027, 1, 4), reason="r", status=LeaveStatus.REJECTED),
        LeaveRequest(user_id=emp.id, start_date=date(2027, 1, 10), end_date=date(2027, 1, 10), reason="c", status=LeaveStatus.CANCELLED),
    ])
    session.commit()

    apply_res = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2026-12-28", "end_date": "2027-01-10"},
    )
    assert apply_res.status_code == 200
    assert apply_res.json() == {"applied": 2, "skipped_leave_days": 2}

    emp_avails = {
        a.date: a.status
        for a in session.exec(select(Availability).where(Availability.user_id == emp.id)).all()
    }
    assert emp_avails == {
        date(2027, 1, 4): AvailabilityStatus.AVAILABLE,
        date(2027, 1, 10): AvailabilityStatus.UNAVAILABLE,
    }
    # Other employee untouched
    assert session.exec(select(Availability).where(Availability.user_id == other_emp.id)).all() == []


@pytest.mark.asyncio
async def test_all_seven_notification_categories_and_aliases(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
    monkeypatch,
):
    import app.services.push_service as push_mod

    emp_muted = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp_muted is not None
    cfg = session.get(RestaurantConfig, emp_muted.tenant_id)
    assert cfg is not None
    cfg.require_attendance_registration = True
    cfg.attendance_required_from = date.today() - timedelta(days=5)
    session.add(cfg)

    role = JobRole(name="Kelner", color_hex="#123456", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Rano", start_time=time(0, 1), end_time=time(0, 30), tenant_id=cfg.id)
    mgr = User(
        username=f"mgr_notif_{uuid4().hex[:5]}",
        email=f"mgr_notif_{uuid4().hex[:5]}@test.pl",
        password_hash=get_password_hash("secret"),
        full_name="Notif Manager",
        role_system=RoleSystem.MANAGER,
        tenant_id=cfg.id,
    )
    emp_active = User(
        username=f"emp_act_{uuid4().hex[:5]}",
        email=f"emp_act_{uuid4().hex[:5]}@test.pl",
        password_hash=get_password_hash("secret"),
        full_name="Active Employee",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    session.add_all([role, shift, mgr, emp_active])
    session.commit()
    for obj in (role, shift, mgr, emp_active):
        session.refresh(obj)
    session.add(UserJobRoleLink(user_id=emp_muted.id, role_id=role.id))
    session.add(UserJobRoleLink(user_id=emp_active.id, role_id=role.id))
    session.add(UserDevice(user_id=emp_muted.id, fcm_token="tok_muted"))
    session.add(UserDevice(user_id=emp_active.id, fcm_token="tok_active"))

    # Default when no prefs row exists -> True for all 7 categories + aliases + unknown/None
    all_cats = [
        "schedule_published",
        "shift_changes",
        "giveaways",
        "leaves",
        "availability_reminders",
        "announcements",
        "attendance",
    ]
    for cat in all_cats + ["unknown_cat", None]:
        assert is_notification_enabled(session, emp_muted.id, cat) is True

    # Mute all 7 categories for emp_muted
    session.add(
        UserPreferences(
            user_id=emp_muted.id,
            tenant_id=cfg.id,
            notify_schedule_published=False,
            notify_shift_changes=False,
            notify_giveaways=False,
            notify_leaves=False,
            notify_availability_reminders=False,
            notify_announcements=False,
            notify_attendance=False,
        )
    )
    session.commit()

    for cat in all_cats:
        assert is_notification_enabled(session, emp_muted.id, cat) is False
    for alias in ("ANNOUNCEMENT", "  announcements  ", "GIVEAWAY", "leave", "shift_change", "availability_reminder"):
        assert is_notification_enabled(session, emp_muted.id, alias) is False
    assert is_notification_enabled(session, emp_muted.id, "totally_unknown") is True
    assert is_notification_enabled(session, emp_muted.id, None) is True

    # PushService checks category, data["category"], data["type"] alias, and unknown
    sent = []
    monkeypatch.setattr(push_mod, "send_push_to_tokens", lambda tokens, title, body, *a, **kw: sent.append(tokens))
    ps = PushService(session)
    ps.send_push_notification(emp_muted.id, "T", "B", data={"type": "ANNOUNCEMENT"})
    ps.send_push_notification(emp_muted.id, "T", "B", data={"category": "shift_changes"})
    ps.send_push_notification(emp_muted.id, "T", "B", category="giveaways")
    assert sent == []
    ps.send_push_notification(emp_muted.id, "T", "B", category="unknown_category")
    assert sent == [["tok_muted"]]

    # 1. Manager leave review respects notify_leaves
    lr_muted = LeaveRequest(user_id=emp_muted.id, start_date=date(2027, 3, 1), end_date=date(2027, 3, 2), reason="m", status=LeaveStatus.PENDING)
    lr_active = LeaveRequest(user_id=emp_active.id, start_date=date(2027, 3, 1), end_date=date(2027, 3, 2), reason="a", status=LeaveStatus.PENDING)
    session.add_all([lr_muted, lr_active])
    session.commit()
    session.refresh(lr_muted)
    session.refresh(lr_active)

    bg_leave = BackgroundTasks()
    mgr_svc = ManagerService(session, tenant_id=cfg.id)
    mgr_svc.process_leave_request(lr_muted.id, approved=True, manager_id=mgr.id, background_tasks=bg_leave)
    mgr_svc.process_leave_request(lr_active.id, approved=True, manager_id=mgr.id, background_tasks=bg_leave)
    assert session.exec(select(Notification).where(Notification.user_id == emp_muted.id)).all() == []
    assert len(session.exec(select(Notification).where(Notification.user_id == emp_active.id)).all()) == 1

    # 2. OperationsService.create_announcement respects notify_announcements
    bg_ann = BackgroundTasks()
    ops_svc = OperationsService(session, tenant_id=cfg.id)
    ops_svc.create_announcement(mgr, AnnouncementCreate(title="Uwaga", content="Test"), background_tasks=bg_ann)
    assert session.exec(select(Notification).where(Notification.user_id == emp_muted.id)).all() == []
    assert len(session.exec(select(Notification).where(Notification.user_id == emp_active.id)).all()) == 2
    ann_push = [t for t in bg_ann.tasks if getattr(t.func, "__name__", None) == "send_push_to_tokens"]
    assert len(ann_push) == 1 and ann_push[0].args[0] == ["tok_active"]

    # 3. Missing attendance reminder respects notify_attendance
    past_day = date.today() - timedelta(days=2)
    session.add_all([
        Schedule(date=past_day, shift_def_id=shift.id, user_id=emp_muted.id, role_id=role.id, is_published=True),
        Schedule(date=past_day, shift_def_id=shift.id, user_id=emp_active.id, role_id=role.id, is_published=True),
    ])
    session.commit()
    emp_svc = EmployeeService(session, tenant_id=cfg.id)
    bg_att = BackgroundTasks()
    emp_svc.get_missing_attendance(emp_muted, background_tasks=bg_att)
    emp_svc.get_missing_attendance(emp_active, background_tasks=bg_att)
    assert session.exec(select(Notification).where(Notification.user_id == emp_muted.id)).all() == []
    assert len(session.exec(select(Notification).where(Notification.user_id == emp_active.id)).all()) == 3

    # 4. Open giveaway creation respects notify_giveaways for eligible employees
    from app.auth_utils import create_access_token
    creator = User(
        username=f"creator_{uuid4().hex[:5]}",
        email=f"creator_{uuid4().hex[:5]}@test.pl",
        password_hash=get_password_hash("secret"),
        full_name="Creator",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    session.add(creator)
    session.commit()
    session.refresh(creator)
    session.add(UserJobRoleLink(user_id=creator.id, role_id=role.id))
    future_day = date.today() + timedelta(days=5)
    sched_give = Schedule(date=future_day, shift_def_id=shift.id, user_id=creator.id, role_id=role.id, is_published=True)
    session.add(sched_give)
    session.commit()
    session.refresh(sched_give)

    creator_headers = {"Authorization": f"Bearer {create_access_token(data={'sub': creator.username, 'tenant_id': str(cfg.id)})}"}
    gw_res = await client.post(
        f"/employee/giveaway/{sched_give.id}",
        headers=creator_headers,
    )
    assert gw_res.status_code in (200, 201)
    assert session.exec(select(Notification).where(Notification.user_id == emp_muted.id)).all() == []
    assert len(session.exec(select(Notification).where(Notification.user_id == emp_active.id)).all()) == 4

    # 5. Direct swap proposal also respects notify_giveaways for target employee
    swap_day_a = date.today() + timedelta(days=7)
    swap_day_b = date.today() + timedelta(days=8)
    s_creator = Schedule(date=swap_day_a, shift_def_id=shift.id, user_id=creator.id, role_id=role.id, is_published=True)
    s_muted = Schedule(date=swap_day_b, shift_def_id=shift.id, user_id=emp_muted.id, role_id=role.id, is_published=True)
    s_active = Schedule(date=swap_day_b, shift_def_id=shift.id, user_id=emp_active.id, role_id=role.id, is_published=True)
    session.add_all([s_creator, s_muted, s_active])
    session.commit()
    session.refresh(s_creator)
    session.refresh(s_muted)
    session.refresh(s_active)

    sw_muted = await client.post(
        f"/employee/giveaway/{s_creator.id}",
        headers=creator_headers,
        json={"target_shift_id": str(s_muted.id)},
    )
    assert sw_muted.status_code in (200, 201)
    assert session.exec(select(Notification).where(Notification.user_id == emp_muted.id)).all() == []

    s_creator2 = Schedule(date=date.today() + timedelta(days=9), shift_def_id=shift.id, user_id=creator.id, role_id=role.id, is_published=True)
    session.add(s_creator2)
    session.commit()
    session.refresh(s_creator2)
    sw_active = await client.post(
        f"/employee/giveaway/{s_creator2.id}",
        headers=creator_headers,
        json={"target_shift_id": str(s_active.id)},
    )
    assert sw_active.status_code in (200, 201)
    assert len(session.exec(select(Notification).where(Notification.user_id == emp_active.id)).all()) == 5


@pytest.mark.asyncio
async def test_auto_submit_template_consistency_across_employee_manager_reminders_and_solver(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
    auth_headers: dict,
):
    from app.services.availability_reminder_service import AvailabilityReminderService
    from app.services.scheduler_service import SchedulerService

    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=emp.tenant_id)
    role = JobRole(name="Kelner", color_hex="#123456", tenant_id=emp.tenant_id)
    session.add_all([shift, role])
    session.commit()
    session.refresh(shift)
    session.refresh(role)
    session.add(UserJobRoleLink(user_id=emp.id, role_id=role.id))
    session.commit()

    # Save Mon-Fri AVAILABLE template
    put_tmpl = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={
            "items": [
                {"day_of_week": dow, "shift_def_id": shift.id, "status": "AVAILABLE"}
                for dow in range(5)
            ]
        },
    )
    assert put_tmpl.status_code == 200

    mon = date(2027, 2, 1)
    tue = date(2027, 2, 2)
    sun = date(2027, 2, 7)

    # Approved leave on Monday 2027-02-01
    session.add(
        LeaveRequest(
            user_id=emp.id,
            start_date=mon,
            end_date=mon,
            reason="Urlop",
            status=LeaveStatus.APPROVED,
        )
    )
    session.commit()

    rem_svc = AvailabilityReminderService(session)
    mgr_svc = ManagerService(session, tenant_id=emp.tenant_id)
    sched_svc = SchedulerService(session, tenant_id=emp.tenant_id)

    # 1. With auto_submit OFF (manual or autofill-only): empty everywhere (zero discrepancy!)
    await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"auto_fill_availability_from_template": True, "use_template_as_solver_fallback": False},
    )
    assert (
        await client.get(
            f"/employee/availability?start_date={mon}&end_date={sun}",
            headers=employee_headers,
        )
    ).json() == []
    assert (
        await client.get(
            f"/employee/availability/status?start_date={mon}&end_date={sun}",
            headers=employee_headers,
        )
    ).json() == {"submitted": False}
    assert (
        await client.get(
            f"/manager/availability?week_start={mon}&week_end={sun}",
            headers=auth_headers,
        )
    ).json() == []
    status_off = rem_svc.get_submission_status(emp.tenant_id, mon, sun)
    assert any(u["user_id"] == str(emp.id) for u in status_off["missing"])
    emp_picker_off = next(
        e for e in mgr_svc.get_available_employees_for_shift(tue, shift.id) if e["user_id"] == str(emp.id)
    )
    assert emp_picker_off["availability_status"] == "UNKNOWN"
    payload_off = sched_svc.build_solver_job_payload(mon, sun)
    assert [a for a in payload_off.availabilities if a.user_id == str(emp.id)] == []

    # 2. With auto_submit ON: Tue-Fri AVAILABLE everywhere (Mon skipped due to approved leave!)
    await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"auto_fill_availability_from_template": False, "use_template_as_solver_fallback": True},
    )
    emp_avails = (
        await client.get(
            f"/employee/availability?start_date={mon}&end_date={sun}",
            headers=employee_headers,
        )
    ).json()
    expected_dates = [f"2027-02-0{d}" for d in (2, 3, 4, 5)]
    assert sorted(a["date"] for a in emp_avails) == expected_dates
    assert (
        await client.get(
            f"/employee/availability/status?start_date={mon}&end_date={sun}",
            headers=employee_headers,
        )
    ).json() == {"submitted": True}

    mgr_avails = (
        await client.get(
            f"/manager/availability?week_start={mon}&week_end={sun}",
            headers=auth_headers,
        )
    ).json()
    mgr_emp = next(item for item in mgr_avails if item["user_id"] == str(emp.id))
    assert sorted(e["date"] for e in mgr_emp["entries"]) == expected_dates

    status_on = rem_svc.get_submission_status(emp.tenant_id, mon, sun)
    assert any(u["user_id"] == str(emp.id) for u in status_on["submitted"])
    assert not any(u["user_id"] == str(emp.id) for u in status_on["missing"])
    rem_res = rem_svc.send_reminders(emp.tenant_id, mon, sun, reminder_type="manual")
    assert rem_res["sent_count"] == 0

    emp_picker_on = next(
        e for e in mgr_svc.get_available_employees_for_shift(tue, shift.id) if e["user_id"] == str(emp.id)
    )
    assert emp_picker_on["availability_status"] == "AVAILABLE"

    payload_on = sched_svc.build_solver_job_payload(mon, sun)
    assert sorted(a.date for a in payload_on.availabilities if a.user_id == str(emp.id)) == expected_dates

    # 3. Manual save overrides template completely across all views & solver
    manual_res = await client.post(
        "/employee/availability",
        headers=employee_headers,
        json=[{"date": tue.isoformat(), "shift_def_id": shift.id, "status": "UNAVAILABLE"}],
    )
    assert manual_res.status_code == 200

    emp_after = (
        await client.get(
            f"/employee/availability?start_date={mon}&end_date={sun}",
            headers=employee_headers,
        )
    ).json()
    assert [(a["date"], a["status"]) for a in emp_after] == [(tue.isoformat(), "UNAVAILABLE")]

    mgr_after = (
        await client.get(
            f"/manager/availability?week_start={mon}&week_end={sun}",
            headers=auth_headers,
        )
    ).json()
    mgr_emp_after = next(item for item in mgr_after if item["user_id"] == str(emp.id))
    assert [(e["date"], e["status"]) for e in mgr_emp_after["entries"]] == [(tue.isoformat(), "UNAVAILABLE")]

    emp_picker_after = next(
        e for e in mgr_svc.get_available_employees_for_shift(tue, shift.id) if e["user_id"] == str(emp.id)
    )
    assert emp_picker_after["availability_status"] == "UNAVAILABLE"

    payload_after = sched_svc.build_solver_job_payload(mon, sun)
    assert [(a.date, a.status) for a in payload_after.availabilities if a.user_id == str(emp.id)] == [
        (tue.isoformat(), "UNAVAILABLE")
    ]
