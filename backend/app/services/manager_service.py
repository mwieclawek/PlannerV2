from typing import List, Optional, Union
from uuid import UUID
from datetime import datetime, date, timedelta, timezone
from sqlmodel import Session, select
from fastapi import HTTPException
import logging

logger = logging.getLogger(__name__)

from ..models import JobRole, ShiftDefinition, StaffingRequirement, RestaurantConfig, User, UserJobRoleLink, RoleSystem, AttendanceStatus, Schedule, Attendance
from ..schemas import JobRoleCreate, ShiftDefCreate, RequirementCreate, ConfigUpdate, UserUpdate, UserCreate
from .log_service import log_event

class ManagerService:
    def __init__(self, session: Session, tenant_id: Optional[int] = None):
        self.session = session
        if tenant_id is None:
            from ..tenant_context import get_current_tenant_id
            tid = get_current_tenant_id()
            if not tid:
                first_rest = session.exec(select(RestaurantConfig)).first()
                if first_rest:
                    tid = first_rest.id
            self.tenant_id = tid
        else:
            self.tenant_id = tenant_id

    # --- Tenant-scoped lookups (IDOR protection) ---
    def _get_user(self, user_id: UUID) -> User:
        user = self.session.exec(
            select(User).where(User.id == user_id, User.tenant_id == self.tenant_id)
        ).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        return user

    # --- User Management ---
    def create_user(self, user_in: "UserCreate") -> User:
        from sqlalchemy import func
        from ..utils.username_utils import generate_unique_username

        email = user_in.email.strip().lower()
        # Global case-insensitive email uniqueness (email-only login)
        existing_email = self.session.exec(
            select(User).where(func.lower(User.email) == email)
        ).first()
        if existing_email:
            raise HTTPException(
                status_code=400,
                detail="Ten adres e-mail jest już przypisany do innego konta",
            )

        if user_in.username:
            username = user_in.username.strip().lower()
            existing_user = self.session.exec(
                select(User).where(User.username == username, User.tenant_id == self.tenant_id)
            ).first()
            if existing_user:
                raise HTTPException(status_code=400, detail="Username already exists")
        else:
            username = generate_unique_username(self.session, self.tenant_id, email)

        from ..auth_utils import get_password_hash
        hashed_password = get_password_hash(user_in.password)
        hashed_pin = get_password_hash(user_in.manager_pin) if user_in.manager_pin else None
        
        user = User(
            tenant_id=self.tenant_id,
            username=username,
            email=email,
            password_hash=hashed_password,
            full_name=user_in.full_name,
            role_system=user_in.role_system,
            is_active=user_in.is_active,
            target_hours_per_month=user_in.target_hours_per_month,
            target_shifts_per_month=user_in.target_shifts_per_month,
            hourly_rate=user_in.hourly_rate,
            manager_pin=hashed_pin,
        )
        self.session.add(user)
        self.session.commit()
        self.session.refresh(user)
        logger.info(f"[USER] Utworzono nowego użytkownika '{user.username}' (id={user.id}, rola={user.role_system.value}) [tenant:{self.tenant_id}].")
        return user


    # --- Roles ---
    def create_role(self, role_in: JobRoleCreate) -> JobRole:
        role = JobRole(
            tenant_id=self.tenant_id,
            name=role_in.name,
            color_hex=role_in.color_hex,
            hourly_rate=role_in.hourly_rate,
        )
        self.session.add(role)
        self.session.commit()
        self.session.refresh(role)
        logger.info(f"Created new job role: {role.name} (ID: {role.id})")
        return role

    def get_roles(self) -> List[JobRole]:
        return self.session.exec(select(JobRole).where(JobRole.tenant_id == self.tenant_id)).all()

    def update_role(self, role_id: int, role_in: JobRoleCreate) -> JobRole:
        role = self.session.get(JobRole, role_id)
        if not role or role.tenant_id != self.tenant_id:
            raise HTTPException(status_code=404, detail="Role not found")
        role.name = role_in.name
        role.color_hex = role_in.color_hex
        if "hourly_rate" in role_in.model_fields_set or role_in.hourly_rate is not None:
            role.hourly_rate = role_in.hourly_rate
        self.session.add(role)
        self.session.commit()
        self.session.refresh(role)
        logger.info(f"Updated job role with ID: {role_id}")
        return role

    def delete_role(self, role_id: int):
        role = self.session.get(JobRole, role_id)
        if not role or role.tenant_id != self.tenant_id:
            raise HTTPException(status_code=404, detail="Role not found")
        try:
            self.session.delete(role)
            self.session.commit()
            logger.info(f"Deleted job role with ID: {role_id}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Cannot delete role: {str(e)}")

    # --- Shifts ---
    def create_shift(self, shift_in: ShiftDefCreate) -> ShiftDefinition:
        s_time = datetime.strptime(shift_in.start_time, "%H:%M").time()
        e_time = datetime.strptime(shift_in.end_time, "%H:%M").time()
        
        existing = self.session.exec(select(ShiftDefinition).where(
            ShiftDefinition.tenant_id == self.tenant_id,
            ShiftDefinition.start_time == s_time,
            ShiftDefinition.end_time == e_time
        )).first()
        if existing:
            raise HTTPException(status_code=400, detail="Shift with these hours already exists")

        from ..models import ShiftDefinitionDayLink, JobRole
        
        shift = ShiftDefinition(
            tenant_id=self.tenant_id,
            name=shift_in.name, 
            start_time=s_time, 
            end_time=e_time
        )
        if getattr(shift_in, "allowed_role_ids", None):
            roles = self.session.exec(select(JobRole).where(JobRole.id.in_(shift_in.allowed_role_ids), JobRole.tenant_id == self.tenant_id)).all()
            shift.allowed_roles = list(roles)

        self.session.add(shift)
        self.session.commit()
        self.session.refresh(shift)
        
        for d in shift_in.applicable_days:
            link = ShiftDefinitionDayLink(shift_def_id=shift.id, day_of_week=d)
            self.session.add(link)
            
        self.session.commit()
        self.session.refresh(shift)
        logger.info(f"Created new shift definition: {shift.name} (ID: {shift.id})")
        return shift

    def update_shift(self, shift_id: int, shift_in: ShiftDefCreate, background_tasks=None, changed_by_user_id: Optional[UUID] = None) -> ShiftDefinition:
        shift = self.session.get(ShiftDefinition, shift_id)
        if not shift or shift.tenant_id != self.tenant_id:
             raise HTTPException(status_code=404, detail="Shift not found")
        
        old_val = f"{shift.name} {shift.start_time.strftime('%H:%M')}-{shift.end_time.strftime('%H:%M')}"

        s_time = datetime.strptime(shift_in.start_time, "%H:%M").time()
        e_time = datetime.strptime(shift_in.end_time, "%H:%M").time()

        existing = self.session.exec(select(ShiftDefinition).where(
            ShiftDefinition.tenant_id == self.tenant_id,
            ShiftDefinition.start_time == s_time,
            ShiftDefinition.end_time == e_time,
            ShiftDefinition.id != shift_id
        )).first()
        if existing:
            raise HTTPException(status_code=400, detail="Shift with these hours already exists")

        from ..models import ShiftDefinitionDayLink, JobRole, ShiftAuditLog
        shift.name = shift_in.name
        shift.start_time = s_time
        shift.end_time = e_time
        
        if getattr(shift_in, "allowed_role_ids", None):
            roles = self.session.exec(select(JobRole).where(JobRole.id.in_(shift_in.allowed_role_ids), JobRole.tenant_id == self.tenant_id)).all()
            shift.allowed_roles = list(roles)
        else:
            shift.allowed_roles = []
            
        old_links = self.session.exec(select(ShiftDefinitionDayLink).where(ShiftDefinitionDayLink.shift_def_id == shift.id)).all()
        for link in old_links:
            self.session.delete(link)
            
        for d in shift_in.applicable_days:
            link = ShiftDefinitionDayLink(shift_def_id=shift.id, day_of_week=d)
            self.session.add(link)
            
        new_val = f"{shift_in.name} {shift_in.start_time}-{shift_in.end_time}"
        self.session.add(ShiftAuditLog(
            restaurant_id=self.tenant_id,
            shift_id=str(shift.id),
            shift_def_id=shift.id,
            changed_by_user_id=changed_by_user_id,
            action="UPDATE_SHIFT_HOURS",
            old_value=old_val,
            new_value=new_val
        ))

        self.session.commit()
        self.session.refresh(shift)
        logger.info(f"Updated shift definition: {shift.name} (ID: {shift.id})")

        # Changed hours/name must propagate to already-synced Google Calendar events
        from .google_calendar_service import enqueue, resync_shift_definition_task
        enqueue(background_tasks, resync_shift_definition_task, shift.id, self.tenant_id)
        return shift

    def delete_shift(self, shift_id: int):
        shift = self.session.get(ShiftDefinition, shift_id)
        if not shift or shift.tenant_id != self.tenant_id:
            raise HTTPException(status_code=404, detail="Shift not found")
        try:
            self.session.delete(shift)
            self.session.commit()
            logger.info(f"Deleted shift definition with ID: {shift_id}")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Cannot delete shift: {str(e)}")

    # --- Requirements ---
    def _tenant_shift_ids(self) -> set:
        return set(self.session.exec(
            select(ShiftDefinition.id).where(ShiftDefinition.tenant_id == self.tenant_id)
        ).all())

    def set_requirements(self, reqs: List[RequirementCreate]) -> List[StaffingRequirement]:
        results = []
        tenant_shift_ids = self._tenant_shift_ids()
        tenant_role_ids = set(self.session.exec(
            select(JobRole.id).where(JobRole.tenant_id == self.tenant_id)
        ).all())
        for r in reqs:
            if r.shift_def_id not in tenant_shift_ids or r.role_id not in tenant_role_ids:
                raise HTTPException(status_code=404, detail="Shift or role not found")
        
        # Determine the scope of days to clear based on the incoming request
        # If the request contains dates, clear those dates. If day_of_week, clear those days.
        dates_to_clear = set()
        days_to_clear = set()
        
        for r in reqs:
            if r.date:
                dates_to_clear.add(r.date)
            elif r.day_of_week is not None:
                days_to_clear.add(r.day_of_week)
                
        # Clear existing requirements for the affected days
        old_reqs_count = 0
        if dates_to_clear:
            old_reqs = self.session.exec(
                select(StaffingRequirement).where(
                    StaffingRequirement.date.in_(list(dates_to_clear)),
                    StaffingRequirement.shift_def_id.in_(tenant_shift_ids),
                )
            ).all()
            for old in old_reqs:
                self.session.delete(old)
                old_reqs_count += 1
                
        if days_to_clear:
            old_reqs = self.session.exec(
                select(StaffingRequirement).where(
                    StaffingRequirement.day_of_week.in_(list(days_to_clear)),
                    StaffingRequirement.shift_def_id.in_(tenant_shift_ids),
                )
            ).all()
            for old in old_reqs:
                self.session.delete(old)
                old_reqs_count += 1
        
        # If there are no requirements (e.g. everything was deleted in the UI), reqs is empty
        # but the above logic won't clear anything because dates_to_clear is empty.
        # However, the frontend sends ALL requirements for the given week/template.
        # Since the provided API doesn't know the exact "week" if reqs is empty, 
        # the clear logic above only works if there's at least one requirement left.
        # This requires the frontend to send a "clear_dates" parameter, or we accept a slightly
        # altered payload. Let's see if we can do this without changing the API signature.
        
        for r in reqs:
            new_req = StaffingRequirement(
                date=r.date,
                day_of_week=r.day_of_week,
                shift_def_id=r.shift_def_id,
                role_id=r.role_id,
                min_count=r.min_count
            )
            self.session.add(new_req)
            results.append(new_req)
                
        self.session.commit()
        for res in results:
            self.session.refresh(res)
        logger.info(f"Requirements successfully set/saved. Deleted {old_reqs_count} old reqs and created {len(results)} new ones.")
        log_event(
            "CONFIG",
            "Zaktualizowano zapotrzebowanie kadrowe",
            {"usunieto_starych": old_reqs_count, "zapisano_nowych": len(results)},
            tenant_id=self.tenant_id,
        )
        return results

    def get_requirements(self, start_date: date, end_date: date) -> List[StaffingRequirement]:
        tenant_shift_ids = self._tenant_shift_ids()
        specific = self.session.exec(select(StaffingRequirement).where(
            StaffingRequirement.date >= start_date,
            StaffingRequirement.date <= end_date,
            StaffingRequirement.shift_def_id.in_(tenant_shift_ids),
        )).all()
        
        global_reqs = self.session.exec(select(StaffingRequirement).where(
            StaffingRequirement.day_of_week != None,
            StaffingRequirement.shift_def_id.in_(tenant_shift_ids),
        )).all()
        
        return list(specific) + list(global_reqs)

    # --- Config ---
    def get_config(self) -> RestaurantConfig:
        config = self.session.get(RestaurantConfig, self.tenant_id)
        if not config:
            config = self.session.exec(select(RestaurantConfig)).first()
        if not config:
            slug = f"rest-{self.tenant_id}" if self.tenant_id else "default"
            config = RestaurantConfig(name="My Restaurant", slug=slug)
            if self.tenant_id:
                config.id = self.tenant_id
            self.session.add(config)
            self.session.commit()
            self.session.refresh(config)
        return config

    def update_config(self, update: ConfigUpdate) -> RestaurantConfig:
        config = self.session.get(RestaurantConfig, self.tenant_id)
        if not config:
            config = self.session.exec(select(RestaurantConfig)).first()
        data = update.model_dump(exclude_unset=True)
        opening_hours_json = data.pop("opening_hours", None)
        
        if not config:
            if "name" not in data:
                 data["name"] = "My Restaurant"
            slug = f"rest-{self.tenant_id}" if self.tenant_id else "default"
            config = RestaurantConfig(slug=slug, **data)
            if self.tenant_id:
                config.id = self.tenant_id
            self.session.add(config)
            self.session.commit()
            self.session.refresh(config)
        else:
            for key, value in data.items():
                if key != "opening_hours":
                    setattr(config, key, value)
            self.session.add(config)
            self.session.commit()
            
        if opening_hours_json is not None:
            import json
            from ..models import RestaurantOpeningHour
            from datetime import datetime
            
            try:
                hours_dict = json.loads(opening_hours_json)
                if isinstance(hours_dict, dict) and hours_dict:
                    old_hours = self.session.exec(select(RestaurantOpeningHour).where(RestaurantOpeningHour.config_id == config.id)).all()
                    for h in old_hours:
                        self.session.delete(h)
                        
                    for day_str, times in hours_dict.items():
                        day_int = int(day_str)
                        open_t = datetime.strptime(times["open"], "%H:%M").time()
                        close_t = datetime.strptime(times["close"], "%H:%M").time()
                        new_h = RestaurantOpeningHour(
                            config_id=config.id,
                            day_of_week=day_int,
                            open_time=open_t,
                            close_time=close_t
                        )
                        self.session.add(new_h)
                    self.session.commit()
            except (json.JSONDecodeError, KeyError, ValueError) as e:
                logger.warning(f"[CONFIG ANOMALY] Nieprawidłowy format opening_hours dla lokalu [tenant:{config.id}]: {e}")
            
        self.session.refresh(config)
        changed_fields = list(data.keys())
        if opening_hours_json is not None:
            changed_fields.append("opening_hours")
        logger.info(
            f"[CONFIG] Zaktualizowano konfigurację lokalu '{config.name}' [tenant:{config.id}]. "
            f"Zmienione parametry: {', '.join(changed_fields) if changed_fields else 'brak'}."
        )
        log_event(
            "CONFIG",
            "Zaktualizowano konfigurację restauracji",
            {"restauracja": config.name, "zmienione_pola": ", ".join(changed_fields) if changed_fields else "brak"},
            tenant_id=config.id,
        )
        return config

    # --- User Role Management ---
    def update_user(self, user_id: UUID, update: UserUpdate) -> User:
        user = self._get_user(user_id)
             
        # Use exclude_unset=False to allow explicitly passed None fields 
        # But wait, if we use exclude_unset=False we overwrite everything with None!
        # The frontend uses PATCH-like behavior but sends all fields it updates.
        # Actually pydantic v2 `model_dump(exclude_unset=True)` keeps explicitly set Nones if the field
        # is optional and unset wasn't true. BUT `update: UserUpdate` might receive nulls 
        # that are treated as set. Let's see:
        data = update.model_dump(exclude_unset=True)
        
        # In Pydantic, if a field is sent as null in JSON, it is "set" to None.
        # exclude_unset=True will INCLUDE it, but only if the frontend actually sent `"target_hours_per_month": null`.
        # The issue might be that the frontend is completely omitting the key when it's empty, or sending an empty string.
        # Let's add a check: if the frontend sends it as explicit null, `data` WILL have it.
        # If the frontend is completely omitting it, we can't tell if it meant "don't change" or "clear".
        # We need the frontend (api_service) to explicitly send null.
        
        # Handle first_name and last_name mapping to full_name if provided
        if "first_name" in data or "last_name" in data:
            current_first = ""
            current_last = ""
            # Try to split existing full_name
            if user.full_name:
                parts = user.full_name.split(" ", 1)
                current_first = parts[0]
                if len(parts) > 1:
                    current_last = parts[1]
            
            new_first = data.pop("first_name", current_first)
            new_last = data.pop("last_name", current_last)
            
            new_full_name = f"{new_first} {new_last}".strip()
            if new_full_name:
                data["full_name"] = new_full_name

        if "email" in data:
            import re
            from sqlalchemy import func
            from ..schemas.base import _EMAIL_RE

            raw_email = data["email"]
            new_email = raw_email.strip().lower() if isinstance(raw_email, str) and raw_email.strip() else None
            if not new_email:
                raise HTTPException(status_code=400, detail="Adres e-mail jest wymagany")
            if not re.match(_EMAIL_RE, new_email):
                raise HTTPException(status_code=400, detail="Nieprawidłowy format adresu e-mail")
            existing_email = self.session.exec(
                select(User).where(func.lower(User.email) == new_email, User.id != user.id)
            ).first()
            if existing_email:
                raise HTTPException(
                    status_code=400,
                    detail="Ten adres e-mail jest już przypisany do innego konta",
                )
            data["email"] = new_email

        # Mass-assignment guard: only these columns may ever be written through this endpoint.
        allowed = {"full_name", "email", "role_system", "target_hours_per_month",
                   "target_shifts_per_month", "hourly_rate", "is_active"}
        was_active = user.is_active
        for key, value in data.items():
            if key in allowed:
                setattr(user, key, value)
        self.session.add(user)

        # Deactivated users must stop receiving push notifications
        if was_active and user.is_active is False:
            logger.warning(f"[USER ANOMALY] Dezaktywacja konta użytkownika '{user.username}' (id={user.id}) [tenant:{self.tenant_id}].")
            self.purge_user_devices(user.id)
        elif not was_active and user.is_active is True:
            logger.info(f"[USER] Aktywacja konta użytkownika '{user.username}' (id={user.id}) [tenant:{self.tenant_id}].")
        else:
            logger.info(f"[USER] Zaktualizowano dane użytkownika '{user.username}' (id={user.id}, zmienione: {list(data.keys())}) [tenant:{self.tenant_id}].")

        self.session.commit()
        self.session.refresh(user)
        return user

    def purge_user_devices(self, user_id: UUID) -> int:
        """Delete all FCM device tokens of a user (does not commit)."""
        from ..models import UserDevice
        devices = self.session.exec(select(UserDevice).where(UserDevice.user_id == user_id)).all()
        for d in devices:
            self.session.delete(d)
        return len(devices)

    def update_user_roles(self, user_id: UUID, role_ids: List[int]):
        user = self._get_user(user_id)
        if role_ids:
            valid = set(self.session.exec(
                select(JobRole.id).where(JobRole.id.in_(role_ids), JobRole.tenant_id == self.tenant_id)
            ).all())
            if valid != set(role_ids):
                raise HTTPException(status_code=404, detail="Role not found")

        existing_links = self.session.exec(select(UserJobRoleLink).where(UserJobRoleLink.user_id == user_id)).all()
        for link in existing_links:
            self.session.delete(link)
        
        for role_id in role_ids:
            new_link = UserJobRoleLink(user_id=user_id, role_id=role_id)
            self.session.add(new_link)
            
        self.session.commit()
        logger.info(f"[USER] Zaktualizowano przypisane role użytkownika '{user.username}' (id={user.id}, role={role_ids}) [tenant:{self.tenant_id}].")

    # --- New Features Logic ---

    def get_users_with_shifts(self, include_inactive: bool = False) -> List[dict]:
        """Get all users with their next upcoming shift"""
        from ..models import Schedule
        from ..schemas import NextShiftInfo
        
        query = select(User).where(User.role_system == RoleSystem.EMPLOYEE, User.tenant_id == self.tenant_id)
        if not include_inactive:
            query = query.where(User.is_active == True)
        users = self.session.exec(query).all()
        result = []
        today = date.today()
        
        # Pre-fetch all future schedules to minimize queries (optimization)
        # or just query for each user for simplicity first. 
        # Given the scale, query per user is fine for now but let's try to be efficient.
        
        for user in users:
            # Find next shift >= today
            next_shift = self.session.exec(
                select(Schedule)
                .where(Schedule.user_id == user.id)
                .where(Schedule.date >= today)
                .order_by(Schedule.date)
            ).first()
            
            # Manual construction to ensure clean serialization and avoid circular dependency issues
            user_data = {
                "id": user.id,
                "username": user.username,
                "email": user.email,
                "full_name": user.full_name,
                "created_at": user.created_at,
                "role_system": user.role_system,
                "target_hours_per_month": user.target_hours_per_month,
                "target_shifts_per_month": user.target_shifts_per_month,
                "hourly_rate": user.hourly_rate,
                "is_active": user.is_active,
                "job_roles": [r.id for r in user.job_roles],
                "is_google_calendar_connected": bool(
                    user.encrypted_google_access_token or user.encrypted_google_refresh_token
                ),
            }
            
            if next_shift:
                shift_def = self.session.get(ShiftDefinition, next_shift.shift_def_id)
                role = self.session.get(JobRole, next_shift.role_id)
                
                if shift_def and role:
                   user_data["next_shift"] = NextShiftInfo(
                       date=next_shift.date,
                       start_time=shift_def.start_time.strftime("%H:%M"),
                       end_time=shift_def.end_time.strftime("%H:%M"),
                       shift_name=shift_def.name,
                       role_name=role.name
                   )
            
            result.append(user_data)
            
        return result

    def get_user_stats(
        self,
        user_id: UUID,
        month: Optional[int] = None,
        year: Optional[int] = None,
    ) -> dict:
        from calendar import monthrange
        from sqlalchemy import func
        user = self._get_user(user_id)

        
        # 1. Total shifts completed (from Attendance)
        total_shifts = self.session.exec(
            select(func.count(Attendance.id))
            .where(Attendance.user_id == user_id)
            .where(Attendance.status == AttendanceStatus.CONFIRMED)
            .where(Attendance.is_absent == False)
        ).one()
        
        # 2. Total hours (approximate from Attendance check in/out)
        # SQLModel doesn't easily support complex time diff sums in all DBs, 
        # so let's fetch and calc in python for now or use raw SQL.
        # For simplicity/safety across DBs (sqlite/postgres): fetch all confirmed.
        attendances = self.session.exec(
            select(Attendance)
            .where(Attendance.user_id == user_id)
            .where(Attendance.status == AttendanceStatus.CONFIRMED)
            .where(Attendance.is_absent == False)
        ).all()
        
        total_hours = 0.0
        for att in attendances:
            start_dt = datetime.combine(att.date, att.check_in)
            end_dt = datetime.combine(att.date, att.check_out)
            if end_dt <= start_dt:
                 end_dt += timedelta(days=1)
            total_hours += (end_dt - start_dt).total_seconds() / 3600
            
        # 3. Monthly breakdown (last 6 months)
        # We can use Schedule or Attendance. "Number of shifts in previous months" usually implies completed.
        # Let's use Attendance.
        
        today = date.today()
        monthly_stats = []
        for i in range(6):
            month_date = today.replace(day=1)
            y = month_date.year
            m = month_date.month - i
            while m <= 0:
                m += 12
                y -= 1

            start_of_month = date(y, m, 1)
            end_of_month = date(y, m, monthrange(y, m)[1])

            m_attendances = [
                a for a in attendances if start_of_month <= a.date <= end_of_month
            ]
            m_hours = 0.0
            for att in m_attendances:
                s_dt = datetime.combine(att.date, att.check_in)
                e_dt = datetime.combine(att.date, att.check_out)
                if e_dt <= s_dt:
                    e_dt += timedelta(days=1)
                m_hours += (e_dt - s_dt).total_seconds() / 3600

            monthly_stats.append({
                "month": start_of_month.strftime("%Y-%m"),
                "count": len(m_attendances),
                "hours": round(m_hours, 1),
            })

        target_year = year if year is not None else today.year
        target_month = month if month is not None else today.month
        sel_start = date(target_year, target_month, 1)
        sel_end = date(target_year, target_month, monthrange(target_year, target_month)[1])

        sel_attendances = [a for a in attendances if sel_start <= a.date <= sel_end]
        sel_worked_hours = 0.0
        for att in sel_attendances:
            s_dt = datetime.combine(att.date, att.check_in)
            e_dt = datetime.combine(att.date, att.check_out)
            if e_dt <= s_dt:
                e_dt += timedelta(days=1)
            sel_worked_hours += (e_dt - s_dt).total_seconds() / 3600

        sel_schedules = self.session.exec(
            select(Schedule)
            .where(Schedule.user_id == user_id)
            .where(Schedule.date >= sel_start)
            .where(Schedule.date <= sel_end)
        ).all()
        shift_ids = {s.shift_def_id for s in sel_schedules}
        shift_map = {}
        if shift_ids:
            shifts = self.session.exec(
                select(ShiftDefinition).where(ShiftDefinition.id.in_(shift_ids))
            ).all()
            shift_map = {s.id: s for s in shifts}
        sel_planned_hours = 0.0
        for sch in sel_schedules:
            sh = shift_map.get(sch.shift_def_id)
            if not sh:
                continue
            s_dt = datetime.combine(sch.date, sh.start_time)
            e_dt = datetime.combine(sch.date, sh.end_time)
            if e_dt <= s_dt:
                e_dt += timedelta(days=1)
            sel_planned_hours += (e_dt - s_dt).total_seconds() / 3600

        return {
            "total_shifts_completed": total_shifts,
            "total_hours_worked": round(total_hours, 1),
            "monthly_shifts": monthly_stats,
            "selected_month": sel_start.strftime("%Y-%m"),
            "selected_month_worked_hours": round(sel_worked_hours, 1),
            "selected_month_planned_hours": round(sel_planned_hours, 1),
            "selected_month_shifts": len(sel_attendances),
            "target_hours_per_month": user.target_hours_per_month,
        }

    def get_dashboard_home(self, target_date: Optional[date] = None) -> dict:
        today = target_date if target_date else date.today()
        yesterday = today - timedelta(days=1)

        try:
            from ..routers.employee import check_and_notify_overdue_attendances
            check_and_notify_overdue_attendances(self.session, self.tenant_id)
        except Exception:
            pass
        
        # 1. Working today
        # Get schedules for today
        schedules = self.session.exec(
            select(Schedule)
            .where(Schedule.date == today)
            .join(User, Schedule.user_id == User.id)
            .where(User.is_active == True, User.tenant_id == self.tenant_id)
        ).all()
        
        working_today = []
        for sch in schedules:
            user = sch.user
            role = self.session.get(JobRole, sch.role_id)
            shift = self.session.get(ShiftDefinition, sch.shift_def_id)
            
            if user and role and shift:
                working_today.append({
                    "id": sch.id,
                    "date": sch.date,
                    "shift_def_id": sch.shift_def_id,
                    "user_id": sch.user_id,
                    "role_id": sch.role_id,
                    "is_published": sch.is_published,
                    "user_name": user.full_name,
                    "role_name": role.name,
                    "shift_name": shift.name,
                    "start_time": shift.start_time,
                    "end_time": shift.end_time
                })
                
        # 2. Missing confirmations from past up to yesterday
        # Get actual PENDING records from yesterday and before
        pending_attendances = self.session.exec(
             select(Attendance)
             .where(Attendance.date <= yesterday)
             .where(Attendance.status == AttendanceStatus.PENDING)
             .join(User, Attendance.user_id == User.id)
             .where(User.tenant_id == self.tenant_id)
             .order_by(Attendance.date.desc())
        ).all()
        
        missing_responses = []
        for att in pending_attendances:
             missing_responses.append({
                 "id": att.id,
                 "user_id": att.user_id,
                 "user_name": att.user.full_name if att.user else "Nieznany",
                 "date": att.date,
                 "check_in": att.check_in,
                 "check_out": att.check_out,
                 "was_scheduled": att.was_scheduled,
                 "status": att.status,
                 "created_at": att.created_at
             })
             
        # 3. Open Giveaways
        # Reuse logic from get_open_giveaways but keep it efficient if needed
        # Calling self.get_open_giveaways() might be slightly inefficient due to re-querying session, 
        # but it keeps logic DRY. For now, let's call it.
        # Alternatively, duplicate the simple select if get_open_giveaways does heavy suggestion logic.
        # get_open_giveaways does suggestions. We probably don't need suggestions on the Dashboard Home widget, just the list.
        # So let's do a lightweight fetch here.
        
        from ..models import ShiftGiveaway, GiveawayStatus
        open_giveaways_db = self.session.exec(
            select(ShiftGiveaway)
            .where(ShiftGiveaway.status == GiveawayStatus.OPEN)
            .join(Schedule, ShiftGiveaway.schedule_id == Schedule.id)
            .join(User, Schedule.user_id == User.id)
            .where(User.tenant_id == self.tenant_id)
        ).all()
        
        open_giveaways = []
        for g in open_giveaways_db:
             s = g.schedule
             if not s: continue
             
             shift = self.session.get(ShiftDefinition, s.shift_def_id)
             role = self.session.get(JobRole, s.role_id)
             offerer = self.session.get(User, g.offered_by)

             target_user_name = None
             target_date = None
             target_shift_name = None
             if g.target_shift_id:
                 try:
                     t_sch = self.session.get(Schedule, UUID(str(g.target_shift_id)))
                     if t_sch:
                         t_u = self.session.get(User, t_sch.user_id)
                         target_user_name = t_u.full_name if t_u else None
                         target_date = t_sch.date
                         t_shift = self.session.get(ShiftDefinition, t_sch.shift_def_id)
                         target_shift_name = t_shift.name if t_shift else None
                 except (ValueError, TypeError):
                     pass
             
             open_giveaways.append({
                "id": g.id,
                "schedule_id": g.schedule_id,
                "offered_by": g.offered_by,
                "offered_by_name": offerer.full_name if offerer else "",
                "status": g.status.value,
                "created_at": g.created_at,
                "taken_by": g.taken_by,
                # Schedule details
                "date": s.date,
                "shift_name": shift.name if shift else None,
                "role_name": role.name if role else None,
                "start_time": shift.start_time.strftime("%H:%M") if shift else None,
                "end_time": shift.end_time.strftime("%H:%M") if shift else None,
                "target_shift_id": g.target_shift_id,
                "is_direct_swap": bool(g.target_shift_id),
                "target_user_name": target_user_name,
                "target_date": target_date.isoformat() if target_date else None,
                "target_shift_name": target_shift_name,
             })

        # 4. Pending Leave Requests
        from ..models import LeaveRequest, LeaveStatus
        pending_leave_reqs_db = self.session.exec(
            select(LeaveRequest)
            .where(LeaveRequest.status == LeaveStatus.PENDING)
            .join(User, LeaveRequest.user_id == User.id)
            .where(User.tenant_id == self.tenant_id)
            .order_by(LeaveRequest.start_date)
        ).all()
        
        pending_leave_reqs = []
        for req in pending_leave_reqs_db:
            user = self.session.get(User, req.user_id)
            pending_leave_reqs.append({
                "id": req.id,
                "user_id": req.user_id,
                "user_name": user.full_name if user else "Nieznany",
                "start_date": req.start_date,
                "end_date": req.end_date,
                "reason": req.reason,
                "status": req.status.value,
                "created_at": req.created_at,
                "reviewed_at": req.reviewed_at
            })

        from .operations_service import OperationsService
        ops = OperationsService(self.session, self.tenant_id)
        daily_closeout = ops.get_daily_closeout_summary(today)

        return {
            "working_today": working_today,
            "missing_confirmations": missing_responses,
            "open_giveaways": open_giveaways,
            "pending_leave_requests": pending_leave_reqs,
            "daily_closeout": daily_closeout,
        }

    # --- Shift Giveaway ---
    def get_open_giveaways(self) -> List[dict]:
        from ..models import ShiftGiveaway, GiveawayStatus, Availability, Schedule, User
        
        giveaways = self.session.exec(
            select(ShiftGiveaway)
            .where(ShiftGiveaway.status == GiveawayStatus.OPEN)
            .join(Schedule, ShiftGiveaway.schedule_id == Schedule.id)
            .join(User, Schedule.user_id == User.id)
            .where(User.tenant_id == self.tenant_id)
        ).all()
        
        result = []
        for g in giveaways:
            schedule = g.schedule
            if not schedule:
                continue
            
            shift = self.session.get(ShiftDefinition, schedule.shift_def_id)
            role = self.session.get(JobRole, schedule.role_id)
            offerer = self.session.get(User, g.offered_by)
            
            # Build suggestions: active employees with availability for this date + same role
            eligible_users = self.session.exec(
                select(User)
                .where(User.role_system == RoleSystem.EMPLOYEE, User.tenant_id == self.tenant_id)
                .where(User.is_active == True)
                .where(User.id != g.offered_by)
            ).all()
            
            suggestions = []
            for u in eligible_users:
                # Check if user has the required role
                if schedule.role_id not in [r.id for r in u.job_roles]:
                    continue
                
                # Check availability for the date AND shift ID
                avail = self.session.exec(
                    select(Availability).where(
                        Availability.user_id == u.id,
                        Availability.date == schedule.date,
                        Availability.shift_def_id == schedule.shift_def_id
                    )
                ).first()
                
                # Check other schedules on that date for conflicts
                other_schedules = self.session.exec(
                    select(Schedule).where(
                        Schedule.user_id == u.id,
                        Schedule.date == schedule.date
                    )
                ).all()
                
                avail_status = avail.status if avail else "UNKNOWN"
                
                if other_schedules:
                    has_conflict = False
                    start1 = datetime.combine(schedule.date, shift.start_time)
                    end1 = datetime.combine(schedule.date, shift.end_time)
                    if end1 <= start1: end1 += timedelta(days=1)
                    
                    for osch in other_schedules:
                        if osch.shift_def_id == schedule.shift_def_id:
                            has_conflict = True
                            break
                            
                        oshift = self.session.get(ShiftDefinition, osch.shift_def_id)
                        if not oshift:
                            continue
                            
                        start2 = datetime.combine(schedule.date, oshift.start_time)
                        end2 = datetime.combine(schedule.date, oshift.end_time)
                        if end2 <= start2: end2 += timedelta(days=1)
                        
                        overlap_start = max(start1, start2)
                        overlap_end = min(end1, end2)
                        
                        if overlap_start < overlap_end:
                            overlap_duration = (overlap_end - overlap_start).total_seconds() / 60.0
                            is_enveloped = False
                            if (start1 <= start2 and end1 >= end2) or (start2 <= start1 and end2 >= end1):
                                is_enveloped = True
                            
                            if overlap_duration > 30 or is_enveloped:
                                has_conflict = True
                                break
                    
                    if has_conflict:
                        avail_status = "ALREADY_SCHEDULED"
                
                suggestions.append({
                    "user_id": u.id,
                    "full_name": u.full_name,
                    "availability_status": avail_status
                })
            
            # Sort: AVAILABLE first, then UNKNOWN, then ALREADY_SCHEDULED
            priority = {"AVAILABLE": 0, "PREFERRED": 1, "UNKNOWN": 2, "UNAVAILABLE": 3, "ALREADY_SCHEDULED": 4}
            suggestions.sort(key=lambda s: priority.get(s["availability_status"], 5))
            
            target_user_name = None
            target_date = None
            target_shift_name = None
            if g.target_shift_id:
                try:
                    t_sch = self.session.get(Schedule, UUID(str(g.target_shift_id)))
                    if t_sch:
                        t_u = self.session.get(User, t_sch.user_id)
                        target_user_name = t_u.full_name if t_u else None
                        target_date = t_sch.date
                        t_shift = self.session.get(ShiftDefinition, t_sch.shift_def_id)
                        target_shift_name = t_shift.name if t_shift else None
                except (ValueError, TypeError):
                    pass

            result.append({
                "id": g.id,
                "schedule_id": g.schedule_id,
                "offered_by": g.offered_by,
                "offered_by_name": offerer.full_name if offerer else "",
                "status": g.status.value,
                "created_at": g.created_at,
                "taken_by": g.taken_by,
                "date": schedule.date,
                "shift_name": shift.name if shift else None,
                "role_name": role.name if role else None,
                "start_time": shift.start_time.strftime("%H:%M") if shift else None,
                "end_time": shift.end_time.strftime("%H:%M") if shift else None,
                "target_shift_id": g.target_shift_id,
                "is_direct_swap": bool(g.target_shift_id),
                "target_user_name": target_user_name,
                "target_date": target_date.isoformat() if target_date else None,
                "target_shift_name": target_shift_name,
                "suggestions": suggestions
            })
        
        return result

    def _get_giveaway(self, giveaway_id: UUID):
        from ..models import ShiftGiveaway
        giveaway = self.session.exec(
            select(ShiftGiveaway)
            .join(Schedule, ShiftGiveaway.schedule_id == Schedule.id)
            .join(User, Schedule.user_id == User.id)
            .where(ShiftGiveaway.id == giveaway_id, User.tenant_id == self.tenant_id)
        ).first()
        if not giveaway:
            raise HTTPException(status_code=404, detail="Giveaway not found")
        return giveaway

    def reassign_giveaway(
        self,
        giveaway_id: UUID,
        new_user_id: Optional[UUID] = None,
        target_shift_id: Optional[Union[UUID, str]] = None,
        background_tasks=None,
        changed_by_user_id: Optional[UUID] = None
    ) -> dict:
        from ..models import GiveawayStatus, Schedule, ShiftRoleLink, JobRole, ShiftAuditLog
        
        giveaway = self._get_giveaway(giveaway_id)
        if giveaway.status != GiveawayStatus.OPEN:
            raise HTTPException(status_code=400, detail="Giveaway is not open")
        
        schedule = giveaway.schedule
        if not schedule:
            raise HTTPException(status_code=404, detail="Schedule not found")

        target_id = target_shift_id or giveaway.target_shift_id
        if target_id:
            # Direct Shift Swap (A <-> B)
            try:
                target_uuid = UUID(str(target_id))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid target shift id")
            
            target_schedule = self.session.get(Schedule, target_uuid)
            if not target_schedule:
                raise HTTPException(status_code=404, detail="Target shift not found")
            
            user_a_id = giveaway.offered_by
            user_b_id = target_schedule.user_id
            if user_a_id == user_b_id:
                raise HTTPException(status_code=400, detail="Cannot swap with your own shift")
            
            user_a = self._get_user(user_a_id)
            user_b = self._get_user(user_b_id)
            if not user_a.is_active or not user_b.is_active:
                raise HTTPException(status_code=400, detail="One of the users is not active")
            if user_a.tenant_id != self.tenant_id or user_b.tenant_id != self.tenant_id:
                raise HTTPException(status_code=404, detail="User not found in tenant")

            # Validate matching roles
            user_a_role_ids = {r.id for r in user_a.job_roles}
            user_b_role_ids = {r.id for r in user_b.job_roles}

            if target_schedule.role_id not in user_a_role_ids:
                raise HTTPException(status_code=400, detail="Employees do not have matching roles for shift swap")
            if schedule.role_id not in user_b_role_ids:
                raise HTTPException(status_code=400, detail="Employees do not have matching roles for shift swap")

            allowed_a = set(self.session.exec(select(ShiftRoleLink.role_id).where(ShiftRoleLink.shift_def_id == schedule.shift_def_id)).all())
            if allowed_a and schedule.role_id not in allowed_a:
                raise HTTPException(status_code=400, detail="Employees do not have matching roles for shift swap")

            allowed_b = set(self.session.exec(select(ShiftRoleLink.role_id).where(ShiftRoleLink.shift_def_id == target_schedule.shift_def_id)).all())
            if allowed_b and target_schedule.role_id not in allowed_b:
                raise HTTPException(status_code=400, detail="Employees do not have matching roles for shift swap")

            # Atomic swap in a single DB transaction
            schedule.user_id = user_b_id
            target_schedule.user_id = user_a_id
            giveaway.status = GiveawayStatus.TAKEN
            giveaway.taken_by = user_b_id

            self.session.add(schedule)
            self.session.add(target_schedule)
            self.session.add(giveaway)

            user_a_name = user_a.full_name
            user_b_name = user_b.full_name
            actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
            actor_name = actor_user.full_name if actor_user else "Manager"
            shift_a = self.session.get(ShiftDefinition, schedule.shift_def_id)
            shift_b = self.session.get(ShiftDefinition, target_schedule.shift_def_id)
            s_name_a = shift_a.name if shift_a else str(schedule.shift_def_id)
            s_name_b = shift_b.name if shift_b else str(target_schedule.shift_def_id)

            self.session.add(ShiftAuditLog(
                restaurant_id=self.tenant_id,
                shift_id=str(schedule.id),
                schedule_id=schedule.id,
                shift_def_id=schedule.shift_def_id,
                date=schedule.date,
                changed_by_user_id=changed_by_user_id,
                action="SWAPPED",
                shift_name_snapshot=s_name_a,
                target_user_name=user_b_name,
                actor_name=actor_name,
                old_value=str(user_a_id),
                new_value=str(user_b_id),
                summary=f"Wymiana zmian: {user_a_name} -> {user_b_name} na zmianie {s_name_a}",
            ))
            self.session.add(ShiftAuditLog(
                restaurant_id=self.tenant_id,
                shift_id=str(target_schedule.id),
                schedule_id=target_schedule.id,
                shift_def_id=target_schedule.shift_def_id,
                date=target_schedule.date,
                changed_by_user_id=changed_by_user_id,
                action="SWAPPED",
                shift_name_snapshot=s_name_b,
                target_user_name=user_a_name,
                actor_name=actor_name,
                old_value=str(user_b_id),
                new_value=str(user_a_id),
                summary=f"Wymiana zmian: {user_b_name} -> {user_a_name} na zmianie {s_name_b}",
            ))
            self.session.commit()

            # Google Calendar updates for both schedules
            from .google_calendar_service import enqueue, reassign_event_task
            enqueue(background_tasks, reassign_event_task, schedule.id, user_a_id, user_b_id, self.tenant_id)
            enqueue(background_tasks, reassign_event_task, target_schedule.id, user_b_id, user_a_id, self.tenant_id)

            logger.info(
                f"[SWAP] Manager zatwierdził bezpośrednią wymianę zmian (giveaway_id={giveaway_id}): "
                f"pracownik '{user_a.username}' <-> '{user_b.username}' [tenant:{self.tenant_id}]."
            )

            return {
                "status": "swapped",
                "message": "Shifts swapped successfully",
                "user_a_id": str(user_a_id),
                "user_b_id": str(user_b_id)
            }

        # Standard Giveaway Reassign
        if not new_user_id:
            raise HTTPException(status_code=400, detail="new_user_id is required")

        new_user_check = self._get_user(new_user_id)
        if not new_user_check.is_active:
            raise HTTPException(status_code=400, detail="User is not active")

        old_user_id = giveaway.offered_by
        schedule.user_id = new_user_id
        giveaway.status = GiveawayStatus.TAKEN
        giveaway.taken_by = new_user_id

        self.session.add(schedule)
        self.session.add(giveaway)
        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        actor_name = actor_user.full_name if actor_user else "Manager"
        s_obj = self.session.get(ShiftDefinition, schedule.shift_def_id)
        s_name = s_obj.name if s_obj else str(schedule.shift_def_id)
        old_user_obj = self.session.get(User, old_user_id)
        old_user_name = old_user_obj.full_name if old_user_obj else str(old_user_id)
        self.session.add(ShiftAuditLog(
            restaurant_id=self.tenant_id,
            shift_id=str(schedule.id),
            schedule_id=schedule.id,
            shift_def_id=schedule.shift_def_id,
            date=schedule.date,
            changed_by_user_id=changed_by_user_id,
            action="REASSIGNED",
            shift_name_snapshot=s_name,
            target_user_name=new_user_check.full_name,
            actor_name=actor_name,
            old_value=str(old_user_id),
            new_value=str(new_user_id),
            summary=f"Oddanie zmiany: {old_user_name} -> {new_user_check.full_name} na zmianie {s_name}",
        ))
        self.session.commit()

        # Google Calendar: delete the giver's event, create the taker's (background, own session)
        from .google_calendar_service import enqueue, reassign_event_task
        enqueue(background_tasks, reassign_event_task, schedule.id, old_user_id, new_user_id, self.tenant_id)

        logger.info(
            f"[SWAP] Manager przypisał zmianę z giełdy (giveaway_id={giveaway_id}, schedule_id={schedule.id}) "
            f"do pracownika '{new_user_check.username}' (id={new_user_id}) [tenant:{self.tenant_id}]."
        )

        return {
            "status": "reassigned",
            "new_user_name": new_user_check.full_name
        }

    def get_available_employees_for_shift(self, date_in: date, shift_def_id: int) -> List[dict]:
        from ..models import Availability, Schedule, ShiftDefinition, JobRole
        from calendar import monthrange
        from datetime import datetime, timedelta
        
        # Calculate hours_this_month
        first_day = date(date_in.year, date_in.month, 1)
        last_day = date(date_in.year, date_in.month, monthrange(date_in.year, date_in.month)[1])
        
        schedules = self.session.exec(
            select(Schedule).where(
                Schedule.date >= first_day,
                Schedule.date <= last_day
            )
        ).all()
        
        all_shifts = self.session.exec(select(ShiftDefinition)).all()
        shift_map = {s.id: s for s in all_shifts}
        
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
            
            hours_by_user[uid] = hours_by_user.get(uid, 0.0) + duration_hours

        # Get employees
        employees = self.session.exec(
            select(User)
            .where(User.role_system == RoleSystem.EMPLOYEE, User.tenant_id == self.tenant_id)
            .where(User.is_active == True)
        ).all()
        
        week_start = date_in - timedelta(days=date_in.weekday())
        week_end = week_start + timedelta(days=6)
        from .preferences_service import expand_auto_submitted_availability

        result = []
        for u in employees:
            avail = self.session.exec(
                select(Availability).where(
                    Availability.user_id == u.id,
                    Availability.date == date_in,
                    Availability.shift_def_id == shift_def_id
                )
            ).first()
            if avail is None:
                has_explicit_week = self.session.exec(
                    select(Availability.id).where(
                        Availability.user_id == u.id,
                        Availability.date >= week_start,
                        Availability.date <= week_end,
                    )
                ).first()
                if not has_explicit_week:
                    expanded_day = expand_auto_submitted_availability(
                        self.session, u.id, self.tenant_id, date_in, date_in
                    )
                    avail = next(
                        (a for a in expanded_day if a.shift_def_id == shift_def_id),
                        None,
                    )
            
            already_scheduled_this = self.session.exec(
                select(Schedule).where(
                    Schedule.user_id == u.id,
                    Schedule.date == date_in,
                    Schedule.shift_def_id == shift_def_id
                )
            ).first()
            
            other_schedules = self.session.exec(
                select(Schedule).where(
                    Schedule.user_id == u.id,
                    Schedule.date == date_in,
                    Schedule.shift_def_id != shift_def_id
                )
            ).all()
            
            status = avail.status.value if avail else "UNKNOWN"
            
            if already_scheduled_this:
                status = "ALREADY_SCHEDULED_THIS"
            elif other_schedules:
                target_shift = shift_map.get(shift_def_id)
                has_conflict = False
                if target_shift:
                    start1 = datetime.combine(date_in, target_shift.start_time)
                    end1 = datetime.combine(date_in, target_shift.end_time)
                    if end1 <= start1: end1 += timedelta(days=1)
                    
                    for osch in other_schedules:
                        oshift = shift_map.get(osch.shift_def_id)
                        if not oshift: continue
                        
                        start2 = datetime.combine(date_in, oshift.start_time)
                        end2 = datetime.combine(date_in, oshift.end_time)
                        if end2 <= start2: end2 += timedelta(days=1)
                        
                        overlap_start = max(start1, start2)
                        overlap_end = min(end1, end2)
                        
                        if overlap_start < overlap_end:
                            overlap_duration = (overlap_end - overlap_start).total_seconds() / 60.0
                            is_enveloped = False
                            if (start1 <= start2 and end1 >= end2) or (start2 <= start1 and end2 >= end1):
                                is_enveloped = True
                            
                            if overlap_duration > 30 or is_enveloped:
                                has_conflict = True
                                break
                
                if has_conflict:
                    status = "ALREADY_SCHEDULED_OTHER"
                
            roles_list = []
            for r in u.job_roles:
                roles_list.append({
                    "id": r.id,
                    "name": r.name,
                    "color_hex": r.color_hex
                })
                
            result.append({
                "user_id": str(u.id),
                "full_name": u.full_name,
                "availability_status": status,
                "job_roles": roles_list,
                "target_hours": u.target_hours_per_month,
                "hours_this_month": round(hours_by_user.get(str(u.id), 0.0), 1)
            })
            
        priority = {
            "PREFERRED": 0, 
            "AVAILABLE": 1, 
            "UNKNOWN": 2, 
            "UNAVAILABLE": 3, 
            "ALREADY_SCHEDULED_OTHER": 4, 
            "ALREADY_SCHEDULED_THIS": 5
        }
        result.sort(key=lambda x: priority.get(x["availability_status"], 9))
        return result

    def cancel_giveaway(self, giveaway_id: UUID):
        from ..models import GiveawayStatus
        
        giveaway = self._get_giveaway(giveaway_id)
        
        giveaway.status = GiveawayStatus.CANCELLED
        self.session.add(giveaway)
        self.session.commit()
        logger.info(f"[SWAP] Manager anulował ofertę z giełdy (giveaway_id={giveaway_id}) [tenant:{self.tenant_id}].")

    def get_all_leave_requests(self, status: str = None):
        from sqlmodel import select
        from ..models import LeaveRequest, LeaveStatus, User
        
        query = select(LeaveRequest).join(User, LeaveRequest.user_id == User.id).where(User.tenant_id == self.tenant_id)
        if status:
            query = query.where(LeaveRequest.status == LeaveStatus(status))
        query = query.order_by(LeaveRequest.start_date.desc())
        
        requests = self.session.exec(query).all()
        result = []
        for r in requests:
            user = self.session.get(User, r.user_id)
            result.append({"req": r, "user": user})
        return result

    def process_leave_request(self, request_id: UUID, approved: bool, manager_id: UUID, background_tasks=None):
        from sqlmodel import select
        from ..models import LeaveRequest, LeaveStatus, Availability, AvailabilityStatus, ShiftDefinition
        from datetime import datetime, timedelta, timezone
        
        req = self.session.exec(
            select(LeaveRequest)
            .join(User, LeaveRequest.user_id == User.id)
            .where(LeaveRequest.id == request_id, User.tenant_id == self.tenant_id)
        ).first()
        if not req:
            raise HTTPException(status_code=404, detail="Leave request not found")
            
        if req.status != LeaveStatus.PENDING:
            raise HTTPException(status_code=400, detail="Only PENDING requests can be processed")
            
        req.status = LeaveStatus.APPROVED if approved else LeaveStatus.REJECTED
        req.reviewed_by = manager_id
        req.reviewed_at = datetime.now(timezone.utc)
        self.session.add(req)
        
        decision = "zaakceptowany" if approved else "odrzucony"
        logger.info(
            f"[LEAVE] Wniosek urlopowy {request_id} został {decision} przez managera {manager_id} "
            f"(pracownik id={req.user_id}, zakres: {req.start_date} do {req.end_date}) [tenant:{self.tenant_id}]."
        )
        emp_user = self.session.get(User, req.user_id)
        mgr_user = self.session.get(User, manager_id)
        log_event(
            "LEAVE",
            "Zaakceptowano wniosek urlopowy" if approved else "Odrzucono wniosek urlopowy",
            {
                "pracownik": emp_user.full_name if emp_user else str(req.user_id),
                "zakres": f"{req.start_date} - {req.end_date}",
                "decyzja": decision,
            },
            actor=mgr_user,
            tenant_id=self.tenant_id,
        )
        
        if approved:
            # Auto-Set Availability on Approval
            shifts = self.session.exec(
                select(ShiftDefinition).where(ShiftDefinition.tenant_id == self.tenant_id)
            ).all()
            
            curr_date = req.start_date
            while curr_date <= req.end_date:
                for shift in shifts:
                    avail = self.session.exec(
                        select(Availability).where(
                            Availability.user_id == req.user_id,
                            Availability.date == curr_date,
                            Availability.shift_def_id == shift.id
                        )
                    ).first()
                    
                    if avail:
                        avail.status = AvailabilityStatus.UNAVAILABLE
                        self.session.add(avail)
                    else:
                        new_avail = Availability(
                            user_id=req.user_id,
                            date=curr_date,
                            shift_def_id=shift.id,
                            status=AvailabilityStatus.UNAVAILABLE
                        )
                        self.session.add(new_avail)
                curr_date += timedelta(days=1)
                
        # Notify the employee (respecting notification preferences)
        from .preferences_service import is_notification_enabled
        if is_notification_enabled(self.session, req.user_id, "leaves"):
            from ..models import Notification
            status_text = "zaakceptowany" if approved else "odrzucony"
            title = "Wniosek urlopowy rozpatrzony"
            body = f"Twój wniosek urlopowy od {req.start_date} do {req.end_date} został {status_text}."
            
            notif = Notification(
                user_id=req.user_id,
                title=title,
                body=body,
            )
            self.session.add(notif)
            
            if background_tasks:
                from .push_service import PushService, send_push_to_tokens
                push_svc = PushService(self.session)
                tokens = push_svc._get_user_tokens(req.user_id)
                if tokens:
                    background_tasks.add_task(
                        send_push_to_tokens,
                        tokens,
                        title,
                        body,
                        {"category": "leaves"},
                    )
                
                
        self.session.commit()
        return req

    def get_leave_calendar(self, year: int, month: int):
        from sqlmodel import select
        from ..models import LeaveRequest, LeaveStatus, User
        import calendar
        from datetime import date
        
        last_day = calendar.monthrange(year, month)[1]
        start_date = date(year, month, 1)
        end_date = date(year, month, last_day)
        
        requests = self.session.exec(
            select(LeaveRequest)
            .join(User, LeaveRequest.user_id == User.id)
            .where(
                LeaveRequest.start_date <= end_date,
                LeaveRequest.end_date >= start_date,
                LeaveRequest.status == LeaveStatus.APPROVED,
                User.tenant_id == self.tenant_id
            )
        ).all()
        
        entries = []
        for req in requests:
            user = self.session.get(User, req.user_id)
            entries.append({
                "user_id": str(req.user_id),
                "user_name": user.full_name,
                "start_date": req.start_date.isoformat(),
                "end_date": req.end_date.isoformat(),
                "status": str(req.status.value)
            })
            
        return {"entries": entries}


