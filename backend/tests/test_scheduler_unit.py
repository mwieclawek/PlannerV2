"""
Tests for Scheduler endpoints and SchedulerService
Tests schedule management, publishing, and manual assignments.
"""
import pytest
from httpx import AsyncClient
from datetime import date, timedelta
from uuid import uuid4

from app.models import Schedule, ShiftDefinition, JobRole


class TestScheduleList:
    """Tests for /scheduler/list endpoint"""
    
    @pytest.mark.asyncio
    async def test_list_schedules_empty(self, client: AsyncClient, auth_headers: dict):
        """Test listing schedules when none exist"""
        today = date.today()
        next_week = today + timedelta(days=7)
        
        response = await client.get(
            f"/scheduler/list?start_date={today}&end_date={next_week}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert isinstance(response.json(), list)
    
    @pytest.mark.asyncio
    async def test_list_schedules_with_data(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test listing schedules with existing data"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        
        schedule = Schedule(
            date=date.today(),
            shift_def_id=shift_definition.id,
            user_id=user.id,
            role_id=job_role.id,
            is_published=False
        )
        session.add(schedule)
        session.commit()
        
        today = date.today()
        response = await client.get(
            f"/scheduler/list?start_date={today}&end_date={today}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        data = response.json()
        assert len(data) >= 1
    
    @pytest.mark.asyncio
    async def test_list_schedules_date_range(self, client: AsyncClient, auth_headers: dict):
        """Test that date range filtering works correctly"""
        past = date.today() - timedelta(days=30)
        yesterday = date.today() - timedelta(days=1)
        
        response = await client.get(
            f"/scheduler/list?start_date={past}&end_date={yesterday}",
            headers=auth_headers
        )
        
        assert response.status_code == 200


class TestScheduleGeneration:
    """Tests for /scheduler/generate endpoint"""
    
    @pytest.mark.asyncio
    async def test_generate_schedule_success(self, client: AsyncClient, auth_headers: dict):
        """Test generating schedule (draft mode)"""
        today = date.today()
        next_week = today + timedelta(days=7)
        
        response = await client.post(
            "/scheduler/generate",
            headers=auth_headers,
            json={
                "start_date": str(today),
                "end_date": str(next_week)
            }
        )
        
        assert response.status_code == 200
        data = response.json()
        assert "status" in data
        assert data["status"] in ["success", "infeasible"]
    
    @pytest.mark.asyncio
    async def test_generate_schedule_single_day(self, client: AsyncClient, auth_headers: dict):
        """Test generating schedule for single day"""
        today = date.today()
        
        response = await client.post(
            "/scheduler/generate",
            headers=auth_headers,
            json={
                "start_date": str(today),
                "end_date": str(today)
            }
        )
        
        assert response.status_code == 200
    
    @pytest.mark.asyncio
    async def test_generate_requires_manager(self, client: AsyncClient, employee_headers: dict):
        """Test that only managers can generate schedules"""
        today = date.today()
        
        response = await client.post(
            "/scheduler/generate",
            headers=employee_headers,
            json={
                "start_date": str(today),
                "end_date": str(today)
            }
        )
        
        assert response.status_code == 403


class TestSchedulePublish:
    """Tests for /scheduler/publish endpoint"""
    
    @pytest.mark.asyncio
    async def test_publish_schedule_empty(self, client: AsyncClient, auth_headers: dict):
        """Test publishing when no schedules exist"""
        today = date.today()
        
        response = await client.post(
            f"/scheduler/publish?start_date={today}&end_date={today}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert response.json()["count"] == 0
    
    @pytest.mark.asyncio
    async def test_publish_schedule_with_data(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test publishing existing schedules"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        
        # Create unpublished schedule
        schedule = Schedule(
            date=date.today(),
            shift_def_id=shift_definition.id,
            user_id=user.id,
            role_id=job_role.id,
            is_published=False
        )
        session.add(schedule)
        session.commit()
        
        today = date.today()
        response = await client.post(
            f"/scheduler/publish?start_date={today}&end_date={today}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert response.json()["status"] == "published"
    
    @pytest.mark.asyncio
    async def test_publish_requires_manager(self, client: AsyncClient, employee_headers: dict):
        """Test that only managers can publish schedules"""
        today = date.today()
        
        response = await client.post(
            f"/scheduler/publish?start_date={today}&end_date={today}",
            headers=employee_headers
        )
        
        assert response.status_code == 403


class TestManualAssignment:
    """Tests for /scheduler/assignment endpoints"""
    
    @pytest.mark.asyncio
    async def test_manual_assignment_create(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test creating manual assignment"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        
        response = await client.post(
            "/scheduler/assignment",
            headers=auth_headers,
            json={
                "date": str(date.today()),
                "shift_def_id": shift_definition.id,
                "user_id": str(user.id),
                "role_id": job_role.id
            }
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] in ["created", "updated"]
        assert "id" in data
    
    @pytest.mark.asyncio
    async def test_manual_assignment_update(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test updating existing assignment for same user/date"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        today = date.today()
        
        # Create first assignment
        await client.post(
            "/scheduler/assignment",
            headers=auth_headers,
            json={
                "date": str(today),
                "shift_def_id": shift_definition.id,
                "user_id": str(user.id),
                "role_id": job_role.id
            }
        )
        
        # Update with same user/date (different shift would apply if we had one)
        response = await client.post(
            "/scheduler/assignment",
            headers=auth_headers,
            json={
                "date": str(today),
                "shift_def_id": shift_definition.id,
                "user_id": str(user.id),
                "role_id": job_role.id
            }
        )
        
        assert response.status_code == 200
        assert response.json()["status"] == "updated"
    
    @pytest.mark.asyncio
    async def test_remove_assignment_success(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test removing an assignment"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        
        # Create assignment first
        create_resp = await client.post(
            "/scheduler/assignment",
            headers=auth_headers,
            json={
                "date": str(date.today()),
                "shift_def_id": shift_definition.id,
                "user_id": str(user.id),
                "role_id": job_role.id
            }
        )
        
        schedule_id = create_resp.json()["id"]
        
        # Delete it
        response = await client.delete(
            f"/scheduler/assignment/{schedule_id}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert response.json()["status"] == "deleted"
    
    @pytest.mark.asyncio
    async def test_remove_assignment_not_found(self, client: AsyncClient, auth_headers: dict):
        """Test removing non-existent assignment"""
        fake_uuid = str(uuid4())
        
        response = await client.delete(
            f"/scheduler/assignment/{fake_uuid}",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert response.json()["status"] == "not_found"
    
    @pytest.mark.asyncio
    async def test_remove_assignment_invalid_uuid(self, client: AsyncClient, auth_headers: dict):
        """Test removing with invalid UUID format"""
        response = await client.delete(
            "/scheduler/assignment/not-a-valid-uuid",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        assert response.json()["status"] == "not_found"


class TestBatchSave:
    """Tests for /scheduler/save_batch endpoint"""
    
    @pytest.mark.asyncio
    async def test_save_batch_empty(self, client: AsyncClient, auth_headers: dict):
        """Test saving empty batch"""
        today = date.today()
        
        response = await client.post(
            "/scheduler/save_batch",
            headers=auth_headers,
            json={
                "start_date": str(today),
                "end_date": str(today),
                "items": []
            }
        )
        
        assert response.status_code == 200
        assert response.json()["count"] == 0
    
    @pytest.mark.asyncio
    async def test_save_batch_with_items(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Test saving batch with items"""
        from app.models import User
        from sqlmodel import select
        
        user = session.exec(select(User)).first()
        today = date.today()
        
        response = await client.post(
            "/scheduler/save_batch",
            headers=auth_headers,
            json={
                "start_date": str(today),
                "end_date": str(today),
                "items": [{
                    "date": str(today),
                    "shift_def_id": shift_definition.id,
                    "user_id": str(user.id),
                    "role_id": job_role.id
                }]
            }
        )
        
        assert response.status_code == 200
        assert response.json()["count"] == 1

    @pytest.mark.asyncio
    async def test_save_batch_diff_preserves_published_and_notifies_only_changed_user(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Editing an already-published week only unpublishes/adds changed rows and notifies only affected users."""
        from app.models import Notification, Schedule, User
        from sqlmodel import select
        from app.auth_utils import get_password_hash
        from app.models import RoleSystem

        emp1 = User(
            username="emp_diff_1",
            full_name="First Employee",
            password_hash=get_password_hash("TestPass123!"),
            role_system=RoleSystem.EMPLOYEE,
            tenant_id=job_role.tenant_id,
            is_active=True,
        )
        emp2 = User(
            username="emp_diff_2",
            full_name="Second Employee",
            password_hash=get_password_hash("TestPass123!"),
            role_system=RoleSystem.EMPLOYEE,
            tenant_id=job_role.tenant_id,
            is_active=True,
        )
        session.add(emp1)
        session.add(emp2)
        session.commit()
        session.refresh(emp1)
        session.refresh(emp2)

        day1 = date.today() + timedelta(days=3)
        day2 = day1 + timedelta(days=1)

        # Initial published shift for emp1
        initial = Schedule(
            date=day1,
            shift_def_id=shift_definition.id,
            user_id=emp1.id,
            role_id=job_role.id,
            is_published=True,
        )
        session.add(initial)
        session.commit()
        session.refresh(initial)
        initial_id = initial.id

        # Save batch keeping emp1 unchanged and adding emp2 (is_published defaults to False)
        save_res = await client.post(
            "/scheduler/save_batch",
            headers=auth_headers,
            json={
                "start_date": str(day1),
                "end_date": str(day2),
                "items": [
                    {
                        "date": str(day1),
                        "shift_def_id": shift_definition.id,
                        "user_id": str(emp1.id),
                        "role_id": job_role.id,
                    },
                    {
                        "date": str(day2),
                        "shift_def_id": shift_definition.id,
                        "user_id": str(emp2.id),
                        "role_id": job_role.id,
                    },
                ],
            },
        )
        assert save_res.status_code == 200
        assert save_res.json()["count"] == 2

        rows = session.exec(select(Schedule).where(Schedule.date >= day1, Schedule.date <= day2)).all()
        by_user = {r.user_id: r for r in rows}
        assert by_user[emp1.id].id == initial_id
        assert by_user[emp1.id].is_published is True
        assert by_user[emp2.id].is_published is False

        # Re-publish: only emp2 should be notified with "Zaktualizowano grafik"
        pub_res = await client.post(
            f"/manager/schedules/publish?start_date={day1}&end_date={day2}",
            headers=auth_headers,
        )
        assert pub_res.status_code == 200
        assert pub_res.json()["count"] == 1

        notifs_emp1 = session.exec(select(Notification).where(Notification.user_id == emp1.id)).all()
        notifs_emp2 = session.exec(select(Notification).where(Notification.user_id == emp2.id)).all()
        assert len(notifs_emp1) == 0
        assert len(notifs_emp2) == 1
        assert notifs_emp2[0].title == "Zaktualizowano grafik"

    @pytest.mark.asyncio
    async def test_save_batch_role_change_keeps_id_and_notifies_only_changed_employee(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role
    ):
        """Changing only role_id keeps row id, unpublishes only that row, and notifies only that employee."""
        from app.models import JobRole, Notification, Schedule, User, RoleSystem
        from sqlmodel import select
        from app.auth_utils import get_password_hash

        emp1 = User(
            username="emp_role_1",
            full_name="First Role Employee",
            password_hash=get_password_hash("TestPass123!"),
            role_system=RoleSystem.EMPLOYEE,
            tenant_id=job_role.tenant_id,
            is_active=True,
        )
        emp2 = User(
            username="emp_role_2",
            full_name="Role Test Employee",
            password_hash=get_password_hash("TestPass123!"),
            role_system=RoleSystem.EMPLOYEE,
            tenant_id=job_role.tenant_id,
            is_active=True,
        )
        role2 = JobRole(name="Kelner Test Diff", tenant_id=job_role.tenant_id, color_hex="#3366FF")
        session.add(emp1)
        session.add(emp2)
        session.add(role2)
        session.commit()
        session.refresh(emp1)
        session.refresh(emp2)
        session.refresh(role2)

        target_day = date.today() + timedelta(days=6)
        s1 = Schedule(date=target_day, shift_def_id=shift_definition.id, user_id=emp1.id, role_id=job_role.id, is_published=True)
        s2 = Schedule(date=target_day, shift_def_id=shift_definition.id, user_id=emp2.id, role_id=job_role.id, is_published=True)
        session.add(s1)
        session.add(s2)
        session.commit()
        session.refresh(s1)
        session.refresh(s2)
        s1_id, s2_id = s1.id, s2.id

        # Change only emp1's role
        save_res = await client.post(
            "/scheduler/save_batch",
            headers=auth_headers,
            json={
                "start_date": str(target_day),
                "end_date": str(target_day),
                "items": [
                    {
                        "date": str(target_day),
                        "shift_def_id": shift_definition.id,
                        "user_id": str(emp1.id),
                        "role_id": role2.id,
                    },
                    {
                        "date": str(target_day),
                        "shift_def_id": shift_definition.id,
                        "user_id": str(emp2.id),
                        "role_id": job_role.id,
                    },
                ],
            },
        )
        assert save_res.status_code == 200

        rows = {r.user_id: r for r in session.exec(select(Schedule).where(Schedule.date == target_day)).all()}
        assert rows[emp1.id].id == s1_id
        assert rows[emp1.id].role_id == role2.id
        assert rows[emp1.id].is_published is False
        assert rows[emp2.id].id == s2_id
        assert rows[emp2.id].is_published is True

        pub_res = await client.post(
            f"/manager/schedules/publish?start_date={target_day}&end_date={target_day}",
            headers=auth_headers,
        )
        assert pub_res.status_code == 200
        assert pub_res.json()["count"] == 1

        notifs_emp1 = session.exec(select(Notification).where(Notification.user_id == emp1.id)).all()
        notifs_emp2 = session.exec(select(Notification).where(Notification.user_id == emp2.id)).all()
        assert len(notifs_emp1) == 1
        assert notifs_emp1[0].title == "Zaktualizowano grafik"
        assert len(notifs_emp2) == 0

    @pytest.mark.asyncio
    async def test_save_batch_logs_actor(
        self, client: AsyncClient, auth_headers: dict,
        session, shift_definition, job_role, monkeypatch
    ):
        """save_batch must pass actor=actor_user to log_event instead of logging 'System'."""
        from app.models import User, RoleSystem
        from sqlmodel import select
        import app.services.scheduler_service as sched_mod

        captured = []

        def fake_log_event(*args, **kwargs):
            captured.append((args, kwargs))

        monkeypatch.setattr(sched_mod, "log_event", fake_log_event)

        manager = session.exec(select(User).where(User.role_system == RoleSystem.MANAGER)).first()
        today = date.today()

        response = await client.post(
            "/scheduler/save_batch",
            headers=auth_headers,
            json={
                "start_date": str(today),
                "end_date": str(today),
                "items": [{
                    "date": str(today),
                    "shift_def_id": shift_definition.id,
                    "user_id": str(manager.id),
                    "role_id": job_role.id,
                }],
            },
        )
        assert response.status_code == 200
        assert len(captured) == 1
        args, kwargs = captured[0]
        assert args[0] == "SCHEDULE"
        assert kwargs.get("actor") is not None
        assert kwargs["actor"].id == manager.id
        assert kwargs["actor"].full_name == manager.full_name
        assert args[2]["dodane"] == 1
        assert args[2]["usuniete"] == 0
        assert args[2]["zmienione_role"] == 0
        assert args[2]["bez_zmian"] == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
