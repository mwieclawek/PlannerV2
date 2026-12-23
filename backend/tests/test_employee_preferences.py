from datetime import date, time
import pytest
from httpx import AsyncClient
from sqlmodel import Session, select

from app.models import (
    Availability,
    AvailabilityStatus,
    JobRole,
    LeaveRequest,
    LeaveStatus,
    Notification,
    RestaurantConfig,
    RoleSystem,
    Schedule,
    ShiftDefinition,
    User,
    UserPreferences,
)
from app.services.google_calendar_service import GoogleCalendarService
from app.services.preferences_service import get_user_preferences, is_notification_enabled


@pytest.mark.asyncio
async def test_preferences_defaults_and_update(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
):
    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None

    # Add two shifts (one 9.5h crossing midnight) to verify max_shift_duration_hours
    s1 = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(14, 0), tenant_id=emp.tenant_id)
    s2 = ShiftDefinition(name="Wieczor", start_time=time(16, 0), end_time=time(1, 30), tenant_id=emp.tenant_id)
    r1 = JobRole(name="Barista", color_hex="#112233", tenant_id=emp.tenant_id)
    r2 = JobRole(name="Kucharz", color_hex="#445566", tenant_id=emp.tenant_id)
    session.add_all([s1, s2, r1, r2])
    session.commit()
    session.refresh(r1)
    session.refresh(r2)
    emp.job_roles = [r1, r2]
    session.add(emp)
    session.commit()

    # GET defaults
    res = await client.get("/employee/preferences", headers=employee_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["gcal_title_template"] == "{rola} — {restauracja}"
    tokens = [p["token"] for p in data["available_gcal_placeholders"]]
    assert tokens == ["{rola}", "{zmiana}", "{restauracja}", "{godziny}"]
    assert "{coworkers}" not in tokens
    assert data["max_shift_duration_hours"] == 9.5
    assert "Barista" in data["gcal_preview_title"]
    assert data["notify_schedule_published"] is True
    assert data["default_schedule_scope"] == "my"

    # PUT custom preferences (Polish placeholders)
    upd = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={
            "gcal_title_template": "{zmiana}: {rola} ({godziny})",
            "gcal_include_coworkers": True,
            "gcal_include_address": True,
            "gcal_reminder_minutes": 60,
            "default_schedule_scope": "team",
            "default_team_view_mode": "list",
            "default_start_tab": 1,
            "prefer_longer_shifts": True,
            "prefer_role_order": True,
            "preferred_role_ids": [r2.id, r1.id, 999999],
            "notify_announcements": False,
        },
    )
    assert upd.status_code == 200
    u_data = upd.json()
    assert u_data["gcal_title_template"] == "{zmiana}: {rola} ({godziny})"
    assert u_data["gcal_preview_title"] == "Poranna: Kucharz (08:00 - 16:00)"
    assert "Na zmianie:" in u_data["gcal_preview_description"]
    assert "Współpracownicy:" not in u_data["gcal_preview_description"]
    assert u_data["gcal_reminder_minutes"] == 60
    assert u_data["default_schedule_scope"] == "team"
    assert u_data["default_team_view_mode"] == "list"
    assert u_data["default_start_tab"] == 1
    assert u_data["prefer_longer_shifts"] is True
    assert u_data["prefer_role_order"] is True
    # Foreign/unknown role IDs are filtered out
    assert u_data["preferred_role_ids"] == [r2.id, r1.id]
    assert u_data["notify_announcements"] is False


@pytest.mark.asyncio
async def test_preferences_validation_rejects_invalid_values(
    client: AsyncClient,
    employee_headers: dict,
):
    bad = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"default_schedule_scope": "invalid_scope"},
    )
    assert bad.status_code == 422

    bad_tab = await client.put(
        "/employee/preferences",
        headers=employee_headers,
        json={"default_start_tab": 9},
    )
    assert bad_tab.status_code == 422


def test_gcal_build_event_respects_user_preferences(session: Session):
    cfg = RestaurantConfig(name="Bistro Alfa", slug="bistro-alfa", address="ul. Kwiatowa 5")
    session.add(cfg)
    session.commit()
    session.refresh(cfg)

    role = JobRole(name="Barista", color_hex="#000000", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Popołudniowa", start_time=time(14, 0), end_time=time(22, 0), tenant_id=cfg.id)
    u1 = User(
        username="gcal_u1",
        email="gcal_u1@test.pl",
        password_hash="h",
        full_name="Jan Kowalski",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    u2 = User(
        username="gcal_u2",
        email="gcal_u2@test.pl",
        password_hash="h",
        full_name="Zofia Nowak",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    session.add_all([role, shift, u1, u2])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(u1)
    session.refresh(u2)

    s1 = Schedule(date=date(2026, 12, 24), shift_def_id=shift.id, user_id=u1.id, role_id=role.id, is_published=True)
    s2 = Schedule(date=date(2026, 12, 24), shift_def_id=shift.id, user_id=u2.id, role_id=role.id, is_published=True)
    session.add_all([s1, s2])
    session.commit()

    gcal = GoogleCalendarService(session)

    # Default (Issue #27): title contains role and restaurant
    ev_default = gcal._build_event(u1, s1, shift)
    assert ev_default["summary"] == "Barista — Bistro Alfa"
    assert ev_default["location"] == "ul. Kwiatowa 5"
    assert ev_default["reminders"] == {"useDefault": True}
    assert "Współpracownicy:" not in ev_default["description"]

    # Custom preferences
    prefs = UserPreferences(
        user_id=u1.id,
        tenant_id=cfg.id,
        gcal_title_template="Praca: {role} [{shift}] {hours}",
        gcal_include_restaurant_name=False,
        gcal_include_role=True,
        gcal_include_shift_name=False,
        gcal_include_hours=True,
        gcal_include_coworkers=True,
        gcal_include_address=False,
        gcal_reminder_minutes=90,
    )
    session.add(prefs)
    session.commit()

    ev_custom = gcal._build_event(u1, s1, shift)
    assert ev_custom["summary"] == "Praca: Barista [Popołudniowa] 14:00 - 22:00"
    assert "location" not in ev_custom
    assert ev_custom["reminders"] == {
        "useDefault": False,
        "overrides": [{"method": "popup", "minutes": 90}],
    }
    assert "Grafik pracy:" not in ev_custom["description"]
    assert "Zmiana:" not in ev_custom["description"]
    assert "Stanowisko: Barista" in ev_custom["description"]
    assert "Na zmianie: Zofia Nowak" in ev_custom["description"]
    assert "Współpracownicy:" not in ev_custom["description"]


@pytest.mark.asyncio
async def test_recurring_availability_template_crud_tenant_check_and_apply(
    client: AsyncClient,
    session: Session,
    employee_headers: dict,
):
    emp = session.exec(select(User).where(User.username == "employee_test")).first()
    assert emp is not None

    s_ok = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=emp.tenant_id)
    other_tenant = RestaurantConfig(name="Obcy Lokal", slug="obcy-lokal-tmpl")
    session.add_all([s_ok, other_tenant])
    session.commit()
    session.refresh(s_ok)
    session.refresh(other_tenant)

    s_foreign = ShiftDefinition(name="Obca", start_time=time(8, 0), end_time=time(16, 0), tenant_id=other_tenant.id)
    session.add(s_foreign)
    session.commit()
    session.refresh(s_foreign)

    # Foreign shift rejected with 404
    bad_res = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={"items": [{"day_of_week": 0, "shift_def_id": s_foreign.id, "status": "AVAILABLE"}]},
    )
    assert bad_res.status_code == 404

    # Save valid template (Mon AVAILABLE, Tue UNAVAILABLE)
    save_res = await client.put(
        "/employee/availability/template",
        headers=employee_headers,
        json={
            "items": [
                {"day_of_week": 0, "shift_def_id": s_ok.id, "status": "AVAILABLE"},
                {"day_of_week": 1, "shift_def_id": s_ok.id, "status": "UNAVAILABLE"},
            ]
        },
    )
    assert save_res.status_code == 200
    assert len(save_res.json()) == 2

    # Add leave on Tuesday 2027-01-05
    leave = LeaveRequest(
        user_id=emp.id,
        start_date=date(2027, 1, 5),
        end_date=date(2027, 1, 5),
        reason="Urlop",
        status=LeaveStatus.APPROVED,
    )
    session.add(leave)
    session.commit()

    # Apply for week 2027-01-04 (Mon) .. 2027-01-10 (Sun)
    apply_res = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-04", "end_date": "2027-01-10", "overwrite_existing": False},
    )
    assert apply_res.status_code == 200
    assert apply_res.json() == {"applied": 1, "skipped_leave_days": 1}

    saved_avails = session.exec(
        select(Availability).where(
            Availability.user_id == emp.id,
            Availability.date >= date(2027, 1, 4),
            Availability.date <= date(2027, 1, 10),
        )
    ).all()
    assert len(saved_avails) == 1
    assert saved_avails[0].date == date(2027, 1, 4)
    assert saved_avails[0].status == AvailabilityStatus.AVAILABLE

    # Explicit availability is NOT overwritten when overwrite_existing=False
    saved_avails[0].status = AvailabilityStatus.UNAVAILABLE
    session.add(saved_avails[0])
    session.commit()

    reapply_no = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-04", "end_date": "2027-01-10", "overwrite_existing": False},
    )
    assert reapply_no.json()["applied"] == 0
    session.refresh(saved_avails[0])
    assert saved_avails[0].status == AvailabilityStatus.UNAVAILABLE

    # Overwritten when overwrite_existing=True
    reapply_yes = await client.post(
        "/employee/availability/template/apply",
        headers=employee_headers,
        json={"start_date": "2027-01-04", "end_date": "2027-01-10", "overwrite_existing": True},
    )
    assert reapply_yes.json()["applied"] == 1
    session.refresh(saved_avails[0])
    assert saved_avails[0].status == AvailabilityStatus.AVAILABLE


def test_notification_preferences_suppress_disabled_categories(session: Session, monkeypatch):
    from fastapi import BackgroundTasks
    from app.models import UserDevice
    from app.services.availability_reminder_service import AvailabilityReminderService
    from app.services.push_service import PushService
    from app.services.scheduler_service import SchedulerService

    cfg = RestaurantConfig(name="Notif Resto", slug="notif-resto")
    session.add(cfg)
    session.commit()
    session.refresh(cfg)

    role = JobRole(name="Kelner", color_hex="#111111", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=cfg.id)
    u_muted = User(
        username="u_muted",
        email="u_muted@test.pl",
        password_hash="h",
        full_name="Muted User",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    u_active = User(
        username="u_active",
        email="u_active@test.pl",
        password_hash="h",
        full_name="Active User",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    session.add_all([role, shift, u_muted, u_active])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(u_muted)
    session.refresh(u_active)

    session.add(UserDevice(user_id=u_muted.id, fcm_token="tok_muted"))
    session.add(UserDevice(user_id=u_active.id, fcm_token="tok_active"))
    session.add(
        UserPreferences(
            user_id=u_muted.id,
            tenant_id=cfg.id,
            notify_schedule_published=False,
            notify_availability_reminders=False,
            notify_giveaways=True,
        )
    )
    session.add(
        Schedule(
            date=date(2027, 1, 11),
            shift_def_id=shift.id,
            user_id=u_muted.id,
            role_id=role.id,
            is_published=False,
        )
    )
    session.add(
        Schedule(
            date=date(2027, 1, 11),
            shift_def_id=shift.id,
            user_id=u_active.id,
            role_id=role.id,
            is_published=False,
        )
    )
    session.commit()

    # 1. PushService.send_push_notification respects category
    sent_calls = []
    import app.services.push_service as push_mod
    monkeypatch.setattr(push_mod, "send_push_to_tokens", lambda tokens, title, body, *a, **kw: sent_calls.append(tokens))

    ps = PushService(session)
    ps.send_push_notification(u_muted.id, "T", "B", category="schedule_published")
    assert sent_calls == []
    ps.send_push_notification(u_muted.id, "T", "B", category="giveaways")
    assert sent_calls == [["tok_muted"]]

    # 2. publish_schedule skips muted user's in-app Notification and push
    bg = BackgroundTasks()
    sched_svc = SchedulerService(session, cfg.id)
    sched_svc.publish_schedule(date(2027, 1, 11), date(2027, 1, 17), background_tasks=bg)
    notifs_muted = session.exec(select(Notification).where(Notification.user_id == u_muted.id)).all()
    notifs_active = session.exec(select(Notification).where(Notification.user_id == u_active.id)).all()
    assert len(notifs_muted) == 0
    assert len(notifs_active) == 1
    push_tasks = [t for t in bg.tasks if t.func is push_mod.send_push_to_tokens]
    assert len(push_tasks) == 1
    assert push_tasks[0].args[0] == ["tok_active"]

    # 3. AvailabilityReminderService skips muted user
    rem_svc = AvailabilityReminderService(session)
    rem_res = rem_svc.send_reminders(cfg.id, date(2027, 1, 18), date(2027, 1, 24), reminder_type="manual")
    assert rem_res["sent_count"] == 1
    assert str(u_active.id) in rem_res["notified_user_ids"]
    assert str(u_muted.id) not in rem_res["notified_user_ids"]


def test_recurring_template_solver_fallback_only_when_week_empty(session: Session):
    from app.models import RecurringAvailability, StaffingRequirement
    from app.services.scheduler_service import SchedulerService

    cfg = RestaurantConfig(name="Fallback Resto", slug="fallback-resto")
    session.add(cfg)
    session.commit()
    session.refresh(cfg)

    role = JobRole(name="Kelner", color_hex="#123456", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=cfg.id)
    emp = User(
        username="emp_fb",
        email="emp_fb@test.pl",
        password_hash="h",
        full_name="Fallback Emp",
        role_system=RoleSystem.EMPLOYEE,
        tenant_id=cfg.id,
    )
    session.add_all([role, shift, emp])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(emp)
    emp.job_roles = [role]
    session.add(emp)
    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=True,
        )
    )
    # Template says Monday AVAILABLE
    session.add(
        RecurringAvailability(
            user_id=emp.id,
            day_of_week=0,
            shift_def_id=shift.id,
            status=AvailabilityStatus.AVAILABLE,
        )
    )
    mon = date(2027, 2, 1)
    sun = date(2027, 2, 7)
    session.add(StaffingRequirement(date=mon, shift_def_id=shift.id, role_id=role.id, min_count=1))
    session.commit()

    svc = SchedulerService(session, cfg.id)
    payload_empty = svc.build_solver_job_payload(mon, sun)
    fb_avails = [a for a in payload_empty.availabilities if a.user_id == str(emp.id)]
    assert len(fb_avails) == 1
    assert fb_avails[0].date == mon.isoformat()
    assert fb_avails[0].status == "AVAILABLE"

    # Now add explicit UNAVAILABLE for the week -> must override template completely
    session.add(
        Availability(
            user_id=emp.id,
            date=mon,
            shift_def_id=shift.id,
            status=AvailabilityStatus.UNAVAILABLE,
        )
    )
    session.commit()

    payload_explicit = svc.build_solver_job_payload(mon, sun)
    exp_avails = [a for a in payload_explicit.availabilities if a.user_id == str(emp.id)]
    assert len(exp_avails) == 1
    assert exp_avails[0].status == "UNAVAILABLE"

