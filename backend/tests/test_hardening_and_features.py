"""Tests covering security hardening, email-only auth, export tickets,
schedule PDF export, and availability deadlines/reminders."""
from datetime import date, datetime, time, timedelta
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlmodel import Session, select

from app.auth_utils import create_access_token, get_password_hash
from app.main import get_client_ip
from app.models import (
    Availability,
    AvailabilityReminderLog,
    AvailabilityStatus,
    HaccpDevice,
    HaccpLog,
    HaccpLogType,
    LeaveRequest,
    LeaveStatus,
    Notification,
    RestaurantConfig,
    RoleSystem,
    Schedule,
    ShiftDefinition,
    SystemSettings,
    User,
    UserDevice,
)
from app.services.availability_reminder_service import (
    AvailabilityReminderService,
    compute_deadline_for_week,
    run_auto_availability_reminders_once,
)
from app.services.operations_service import OperationsService

WARSAW_TZ = ZoneInfo("Europe/Warsaw")


@pytest.mark.asyncio
async def test_pos_and_kitchen_disabled_by_default(client: AsyncClient, auth_headers: dict):
    r_pos = await client.get("/pos/v2/zones", headers=auth_headers)
    r_kitchen = await client.get("/kitchen/tables", headers=auth_headers)
    assert r_pos.status_code == 404
    assert r_kitchen.status_code == 404


@pytest.mark.asyncio
async def test_email_only_login_and_auto_username_generation(
    client: AsyncClient, auth_headers: dict, session: Session, test_tenant: RestaurantConfig
):
    # Create user WITHOUT username (only required email)
    r1 = await client.post(
        "/manager/users",
        headers=auth_headers,
        json={
            "email": "Jan.Kowalski@Example.PL",
            "password": "Password123",
            "full_name": "Jan Kowalski",
            "role_system": "EMPLOYEE",
        },
    )
    assert r1.status_code == 200, r1.text
    u1 = r1.json()
    assert u1["email"] == "jan.kowalski@example.pl"
    assert u1["username"] and len(u1["username"]) >= 3

    # Username login must fail with 401
    r_uname = await client.post(
        "/auth/token",
        data={"username": u1["username"], "password": "Password123"},
    )
    assert r_uname.status_code == 401

    # Case-insensitive email login must succeed
    r_email = await client.post(
        "/auth/token",
        data={"username": "JAN.KOWALSKI@EXAMPLE.PL", "password": "Password123"},
    )
    assert r_email.status_code == 200
    emp_headers = {"Authorization": f"Bearer {r_email.json()['access_token']}"}

    # Duplicate email in ANOTHER tenant must be rejected (400)
    other_rest = RestaurantConfig(name="Inny Lokal", slug="inny-lokal")
    session.add(other_rest)
    session.commit()
    session.refresh(other_rest)
    other_mgr = User(
        tenant_id=other_rest.id,
        username="other_mgr",
        email="other@mgr.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Other Mgr",
        role_system=RoleSystem.MANAGER,
    )
    session.add(other_mgr)
    session.commit()
    other_mgr_h = {
        "Authorization": f"Bearer {create_access_token({'sub': other_mgr.username, 'tenant_id': str(other_rest.id), 'tv': 0})}"
    }
    r_dup = await client.post(
        "/manager/users",
        headers=other_mgr_h,
        json={
            "email": "jan.kowalski@example.pl",
            "password": "Password123",
            "full_name": "Dup User",
            "role_system": "EMPLOYEE",
        },
    )
    assert r_dup.status_code == 400

    # PUT /manager/users/{id} and PUT /auth/me must block clearing email
    r_clear_mgr = await client.put(
        f"/manager/users/{u1['id']}",
        headers=auth_headers,
        json={"email": ""},
    )
    assert r_clear_mgr.status_code in (400, 422)

    r_clear_me = await client.put("/auth/me", headers=emp_headers, json={"email": "   "})
    assert r_clear_me.status_code in (400, 422)


@pytest.mark.asyncio
async def test_no_mateusz_backdoor(client: AsyncClient, session: Session, test_tenant: RestaurantConfig):
    mateusz = User(
        tenant_id=test_tenant.id,
        username="mateusz",
        email="mateusz.emp@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Mateusz Emp",
        role_system=RoleSystem.EMPLOYEE,
        is_superadmin=False,
    )
    session.add(mateusz)
    session.add(SystemSettings(tenant_id=test_tenant.id, is_login_enabled=False, blocked_login_message="Serwis"))
    session.commit()
    session.refresh(mateusz)

    # Blocked during maintenance mode
    r_login = await client.post(
        "/auth/token",
        data={"username": "mateusz.emp@test.pl", "password": "Password123"},
    )
    assert r_login.status_code == 403

    # Forbidden on /admin/settings
    tok = create_access_token({"sub": mateusz.username, "tenant_id": str(test_tenant.id), "tv": 0})
    r_admin = await client.get("/admin/settings", headers={"Authorization": f"Bearer {tok}"})
    assert r_admin.status_code == 403


@pytest.mark.asyncio
async def test_token_version_invalidation_on_change_and_reset_password(
    client: AsyncClient, auth_headers: dict, session: Session, test_tenant: RestaurantConfig
):
    emp = User(
        tenant_id=test_tenant.id,
        username="tv_emp",
        email="tv_emp@test.pl",
        password_hash=get_password_hash("OldPass123"),
        full_name="TV Emp",
        role_system=RoleSystem.EMPLOYEE,
    )
    session.add(emp)
    session.commit()
    session.refresh(emp)

    # Login
    login1 = (
        await client.post("/auth/token", data={"username": "tv_emp@test.pl", "password": "OldPass123"})
    ).json()
    old_access = login1["access_token"]
    old_refresh = login1["refresh_token"]

    # Change own password -> old tokens become 401, response returns fresh tokens
    ch = await client.put(
        "/auth/change-password",
        headers={"Authorization": f"Bearer {old_access}"},
        json={"old_password": "OldPass123", "new_password": "NewPass456"},
    )
    assert ch.status_code == 200
    fresh_access = ch.json()["access_token"]
    assert fresh_access

    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {old_access}"})).status_code == 401
    assert (await client.post("/auth/refresh", headers={"Authorization": f"Bearer {old_refresh}"})).status_code == 401
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {fresh_access}"})).status_code == 200

    # Manager resets password -> fresh_access also becomes 401
    rst = await client.put(
        f"/manager/users/{emp.id}/password",
        headers=auth_headers,
        json={"new_password": "ResetPass789"},
    )
    assert rst.status_code == 200
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {fresh_access}"})).status_code == 401


@pytest.mark.asyncio
async def test_export_ticket_scope_and_rejects_access_token_in_query(
    client: AsyncClient, auth_headers: dict
):
    access_token = auth_headers["Authorization"].split(" ", 1)[1]

    # Issue export ticket
    tr = await client.post("/manager/export-ticket", headers=auth_headers)
    assert tr.status_code == 200
    ticket = tr.json()["ticket"]
    assert tr.json()["expires_in"] == 60

    # Ticket CANNOT be used on regular API endpoint
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {ticket}"})).status_code == 401

    # Full access_token in ?token= or ?ticket= MUST be rejected
    assert (
        await client.get(
            "/manager/payroll/export/csv",
            params={"year": 2026, "month": 12, "token": access_token},
        )
    ).status_code == 401
    assert (
        await client.get(
            "/manager/payroll/export/csv",
            params={"year": 2026, "month": 12, "ticket": access_token},
        )
    ).status_code == 401

    # Export ticket works on export endpoint
    ok = await client.get(
        "/manager/payroll/export/csv",
        params={"year": 2026, "month": 12, "ticket": ticket},
    )
    assert ok.status_code == 200


def test_get_client_ip_prefers_real_ip_and_forwarded_for():
    req1 = MagicMock()
    req1.headers = {"X-Real-IP": "203.0.113.10", "X-Forwarded-For": "198.51.100.1, 10.0.0.1"}
    req1.client = MagicMock(host="172.18.0.5")
    assert get_client_ip(req1) == "203.0.113.10"

    req2 = MagicMock()
    req2.headers = {"X-Forwarded-For": "198.51.100.7, 10.0.0.1"}
    req2.client = MagicMock(host="172.18.0.5")
    assert get_client_ip(req2) == "198.51.100.7"

    req3 = MagicMock()
    req3.headers = {}
    req3.client = MagicMock(host="127.0.0.1")
    assert get_client_ip(req3) == "127.0.0.1"


@pytest.mark.asyncio
async def test_update_availability_rejects_foreign_tenant_shift(
    client: AsyncClient, employee_headers: dict, session: Session
):
    other = RestaurantConfig(name="Obcy Lokal", slug="obcy-lokal")
    session.add(other)
    session.commit()
    session.refresh(other)

    foreign_shift = ShiftDefinition(
        tenant_id=other.id,
        name="Foreign Shift",
        start_time=time(8, 0),
        end_time=time(16, 0),
    )
    session.add(foreign_shift)
    session.commit()
    session.refresh(foreign_shift)

    r = await client.post(
        "/employee/availability",
        headers=employee_headers,
        json=[{
            "date": date.today().isoformat(),
            "shift_def_id": foreign_shift.id,
            "status": "AVAILABLE",
        }],
    )
    assert r.status_code == 404


def test_haccp_pdf_polish_and_payroll_csv_formula_neutralization(
    session: Session, test_tenant: RestaurantConfig
):
    mgr = User(
        tenant_id=test_tenant.id,
        username="ops_mgr",
        email="ops_mgr@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="=SUM(1,1) Łódź",
        role_system=RoleSystem.MANAGER,
        hourly_rate=30.0,
    )
    emp = User(
        tenant_id=test_tenant.id,
        username="formula_emp",
        email="formula@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="@cmd|' /C calc'!A0",
        role_system=RoleSystem.EMPLOYEE,
        hourly_rate=30.0,
    )
    dev = HaccpDevice(
        tenant_id=test_tenant.id,
        name="Chłodnia główna Żółć",
        min_temp=0.0,
        max_temp=4.0,
    )
    session.add_all([mgr, emp, dev])
    session.commit()
    session.refresh(dev)
    session.add(
        HaccpLog(
            tenant_id=test_tenant.id,
            user_id=mgr.id,
            device_id=dev.id,
            device_name=dev.name,
            log_type=HaccpLogType.TEMPERATURE,
            measured_temp=6.5,
            min_temp=0.0,
            max_temp=4.0,
            is_within_norm=False,
            corrective_action="Przełączono chłodzenie – awaria sprężarki",
        )
    )
    session.commit()

    ops = OperationsService(session, test_tenant.id)
    pdf_buf = ops.export_haccp_pdf(date.today() - timedelta(days=1), date.today() + timedelta(days=1))
    assert pdf_buf.getvalue().startswith(b"%PDF")

    csv_text = ops.export_monthly_payroll_csv(date.today().year, date.today().month).getvalue().decode("utf-8-sig")
    assert "'@cmd|' /C calc'!A0" in csv_text


@pytest.mark.asyncio
async def test_schedule_pdf_export_success_and_range_limit(
    client: AsyncClient,
    auth_headers: dict,
    session: Session,
    test_tenant: RestaurantConfig,
    shift_definition: ShiftDefinition,
    job_role,
):
    emp = User(
        tenant_id=test_tenant.id,
        username="pdf_emp",
        email="pdf_emp@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Łukasz Świątek",
        role_system=RoleSystem.EMPLOYEE,
    )
    session.add(emp)
    session.commit()
    session.refresh(emp)

    week_start = date(2026, 12, 21)
    week_end = date(2026, 12, 27)
    session.add(
        Schedule(
            date=week_start,
            shift_def_id=shift_definition.id,
            user_id=emp.id,
            role_id=job_role.id,
            is_published=False,
        )
    )
    session.commit()

    ticket = (await client.post("/manager/export-ticket", headers=auth_headers)).json()["ticket"]

    ok = await client.get(
        "/manager/schedules/export/pdf",
        params={
            "start_date": week_start.isoformat(),
            "end_date": week_end.isoformat(),
            "ticket": ticket,
        },
    )
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "application/pdf"
    assert f"grafik_{week_start}_{week_end}.pdf" in ok.headers.get("content-disposition", "")
    assert ok.content.startswith(b"%PDF")

    too_wide = await client.get(
        "/manager/schedules/export/pdf",
        params={
            "start_date": "2026-11-01",
            "end_date": "2026-12-15",
            "ticket": ticket,
        },
    )
    assert too_wide.status_code == 400


@pytest.mark.asyncio
async def test_availability_submission_status_manual_and_auto_reminders(
    client: AsyncClient,
    auth_headers: dict,
    session: Session,
    test_tenant: RestaurantConfig,
    shift_definition: ShiftDefinition,
):
    test_tenant.availability_deadline_enabled = True
    test_tenant.availability_deadline_day = 2  # Wednesday
    test_tenant.availability_deadline_time = "20:00"
    test_tenant.availability_auto_reminder_enabled = True
    test_tenant.availability_reminder_hours_before = 24
    session.add(test_tenant)

    emp_submitted = User(
        tenant_id=test_tenant.id,
        username="sub_emp",
        email="sub@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Anna Złożona",
        role_system=RoleSystem.EMPLOYEE,
    )
    emp_missing = User(
        tenant_id=test_tenant.id,
        username="miss_emp",
        email="miss@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Marek Spóźnialski",
        role_system=RoleSystem.EMPLOYEE,
    )
    emp_leave = User(
        tenant_id=test_tenant.id,
        username="leave_emp",
        email="leave@test.pl",
        password_hash=get_password_hash("Password123"),
        full_name="Kasia Urlop",
        role_system=RoleSystem.EMPLOYEE,
    )
    session.add_all([emp_submitted, emp_missing, emp_leave])
    session.commit()
    session.refresh(emp_submitted)
    session.refresh(emp_missing)
    session.refresh(emp_leave)

    week_start = date(2026, 12, 28)
    week_end = date(2027, 1, 3)

    session.add(
        Availability(
            user_id=emp_submitted.id,
            date=week_start,
            shift_def_id=shift_definition.id,
            status=AvailabilityStatus.AVAILABLE,
        )
    )
    session.add(
        LeaveRequest(
            user_id=emp_leave.id,
            start_date=week_start,
            end_date=week_end,
            reason="Urlop",
            status=LeaveStatus.APPROVED,
        )
    )
    session.add(UserDevice(user_id=emp_missing.id, fcm_token="tok-miss"))
    session.commit()

    # Check status endpoint
    sr = await client.get(
        "/manager/availability/submission-status",
        headers=auth_headers,
        params={"week_start": week_start.isoformat(), "week_end": week_end.isoformat()},
    )
    assert sr.status_code == 200
    body = sr.json()
    assert body["submitted_count"] == 1
    assert body["missing_count"] == 1
    assert [m["user_id"] for m in body["missing"]] == [str(emp_missing.id)]
    assert body["missing"][0]["has_push_device"] is True
    assert [l["user_id"] for l in body["on_full_leave"]] == [str(emp_leave.id)]

    # Manual reminder creates Notification only for missing employee
    rr = await client.post(
        "/manager/availability/remind",
        headers=auth_headers,
        json={"week_start": week_start.isoformat(), "week_end": week_end.isoformat()},
    )
    assert rr.status_code == 200
    assert rr.json()["sent_count"] == 1
    notifs = session.exec(select(Notification)).all()
    assert len(notifs) == 1
    assert notifs[0].user_id == emp_missing.id

    # Auto reminder inside window sends ONCE (idempotent across repeated runs)
    deadline_dt = compute_deadline_for_week(week_start, 2, "20:00")
    now_inside_window = deadline_dt - timedelta(hours=2)  # Wed 23.12 18:00 -> next_monday == 28.12
    sent1 = run_auto_availability_reminders_once(session, now_warsaw=now_inside_window)
    sent2 = run_auto_availability_reminders_once(session, now_warsaw=now_inside_window)
    assert sent1 == 1
    assert sent2 == 0
    auto_logs = session.exec(
        select(AvailabilityReminderLog).where(AvailabilityReminderLog.reminder_type == "AUTO")
    ).all()
    assert len(auto_logs) == 1
