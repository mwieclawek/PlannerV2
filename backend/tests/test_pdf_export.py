import pytest
from datetime import date, time
from uuid import uuid4
from app.models import User, RoleSystem, Attendance, AttendanceStatus
from app.auth_utils import get_password_hash, create_access_token

@pytest.fixture(name="manager_with_token")
def manager_with_token_fixture(session):
    """Create a manager and return (user, auth_headers)"""
    user = User(
        username=f"mgr_{uuid4().hex[:8]}",
        password_hash=get_password_hash("secret"),
        full_name="Test Manager",
        role_system=RoleSystem.MANAGER
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    token = create_access_token(data={"sub": user.username})
    return user, {"Authorization": f"Bearer {token}"}

@pytest.fixture(name="employee")
def employee_fixture(session):
    """Create an employee"""
    user = User(
        username=f"emp_{uuid4().hex[:8]}",
        password_hash=get_password_hash("secret"),
        full_name="Test Employee",
        role_system=RoleSystem.EMPLOYEE
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user

class TestExportAttendancePdf:
    """Tests for GET /manager/attendance/export"""

    @pytest.mark.anyio
    async def test_export_pdf_returns_200(self, client, session, manager_with_token, employee):
        _, headers = manager_with_token
        ticket_resp = await client.post("/manager/export-ticket", headers=headers)
        assert ticket_resp.status_code == 200
        ticket = ticket_resp.json()["ticket"]

        # Create attendance data
        session.add(Attendance(
            user_id=employee.id,
            date=date(2026, 2, 10),
            check_in=time(8, 0),
            check_out=time(16, 0),
            was_scheduled=True,
            status=AttendanceStatus.CONFIRMED,
        ))
        session.commit()

        resp = await client.get(
            "/manager/attendance/export",
            params={
                "start_date": "2026-02-01",
                "end_date": "2026-02-28",
                "ticket": ticket
            }
        )
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}. Content: {resp.text}"
        assert resp.headers["content-type"] == "application/pdf"
        assert "raport_obecnosci_2026-02-01_2026-02-28.pdf" in resp.headers.get("content-disposition", "")
        assert len(resp.content) > 100

    @pytest.mark.anyio
    async def test_export_pdf_polish_diacritics_filter_and_sort(self, client, session, manager_with_token):
        _, headers = manager_with_token
        ticket = (await client.post("/manager/export-ticket", headers=headers)).json()["ticket"]

        pl_emp1 = User(
            username=f"pl1_{uuid4().hex[:6]}",
            password_hash=get_password_hash("secret"),
            full_name="Łukasz Żółć-Świątek",
            role_system=RoleSystem.EMPLOYEE,
        )
        pl_emp2 = User(
            username=f"pl2_{uuid4().hex[:6]}",
            password_hash=get_password_hash("secret"),
            full_name="Ania Ćwiklińska",
            role_system=RoleSystem.EMPLOYEE,
        )
        session.add_all([pl_emp1, pl_emp2])
        session.commit()
        session.refresh(pl_emp1)
        session.refresh(pl_emp2)

        session.add_all([
            Attendance(
                user_id=pl_emp1.id,
                date=date(2026, 2, 10),
                check_in=time(8, 0),
                check_out=time(16, 0),
                was_scheduled=True,
                status=AttendanceStatus.CONFIRMED,
            ),
            Attendance(
                user_id=pl_emp1.id,
                date=date(2026, 2, 11),
                check_in=time(8, 0),
                check_out=time(16, 0),
                was_scheduled=True,
                status=AttendanceStatus.PENDING,
                is_absent=True,
            ),
            Attendance(
                user_id=pl_emp2.id,
                date=date(2026, 2, 12),
                check_in=time(9, 0),
                check_out=time(17, 0),
                was_scheduled=True,
                status=AttendanceStatus.REJECTED,
            ),
        ])
        session.commit()

        # Filtered by user_id and sorted by employee ASC
        resp = await client.get(
            "/manager/attendance/export",
            params={
                "start_date": "2026-02-01",
                "end_date": "2026-02-28",
                "user_id": str(pl_emp1.id),
                "sort_by": "employee",
                "sort_dir": "asc",
                "ticket": ticket,
            },
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        assert resp.content.startswith(b"%PDF")
        assert "raport_obecnosci_2026-02-01_2026-02-28.pdf" in resp.headers.get("content-disposition", "")

        # Multi-employee sorted by status
        resp_all = await client.get(
            "/manager/attendance/export",
            params={
                "start_date": "2026-02-01",
                "end_date": "2026-02-28",
                "sort_by": "status",
                "sort_dir": "asc",
                "ticket": ticket,
            },
        )
        assert resp_all.status_code == 200
        assert resp_all.content.startswith(b"%PDF")

    @pytest.mark.anyio
    async def test_export_pdf_invalid_sort_returns_400(self, client, manager_with_token):
        _, headers = manager_with_token
        ticket = (await client.post("/manager/export-ticket", headers=headers)).json()["ticket"]

        bad_by = await client.get(
            "/manager/attendance/export",
            params={
                "start_date": "2026-02-01",
                "end_date": "2026-02-28",
                "sort_by": "unknown_col",
                "ticket": ticket,
            },
        )
        assert bad_by.status_code == 400

        bad_dir = await client.get(
            "/manager/attendance/export",
            params={
                "start_date": "2026-02-01",
                "end_date": "2026-02-28",
                "sort_dir": "sideways",
                "ticket": ticket,
            },
        )
        assert bad_dir.status_code == 400
