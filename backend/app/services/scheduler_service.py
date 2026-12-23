import calendar
from datetime import date, datetime, timedelta
from typing import List, Dict, Any, Optional, Set, Tuple
from uuid import UUID
from fastapi import HTTPException
from sqlmodel import Session, select
from ..models import (
    Schedule, User, JobRole, ShiftDefinition,
    Availability, AvailabilityStatus, LeaveRequest, LeaveStatus,
)
from ..schemas import BatchSaveRequest, ScheduleResponse
from .log_service import log_event
import logging

logger = logging.getLogger(__name__)


def _shift_duration_hours(shift: ShiftDefinition) -> float:
    start_dt = datetime.combine(date.today(), shift.start_time)
    end_dt = datetime.combine(date.today(), shift.end_time)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return (end_dt - start_dt).total_seconds() / 3600.0


def _compute_shift_overlaps(shifts: List[ShiftDefinition]) -> Set[Tuple[int, int]]:
    overlaps: Set[Tuple[int, int]] = set()
    for s1 in shifts:
        start1 = datetime.combine(date.today(), s1.start_time)
        end1 = datetime.combine(date.today(), s1.end_time)
        if end1 <= start1:
            end1 += timedelta(days=1)
        for s2 in shifts:
            if s1.id >= s2.id:
                continue
            start2 = datetime.combine(date.today(), s2.start_time)
            end2 = datetime.combine(date.today(), s2.end_time)
            if end2 <= start2:
                end2 += timedelta(days=1)
            latest_start = max(start1, start2)
            earliest_end = min(end1, end2)
            if latest_start < earliest_end:
                overlap_min = (earliest_end - latest_start).total_seconds() / 60.0
                is_enveloped = (start1 >= start2 and end1 <= end2) or (start2 >= start1 and end2 <= end1)
                if overlap_min > 30 or is_enveloped:
                    overlaps.add((s1.id, s2.id))
                    overlaps.add((s2.id, s1.id))
    return overlaps


def _max_non_overlapping_hours(
    shift_ids: List[int],
    shift_durations: Dict[int, float],
    overlaps: Set[Tuple[int, int]],
) -> float:
    if not shift_ids:
        return 0.0
    if len(shift_ids) == 1:
        return shift_durations.get(shift_ids[0], 0.0)
    best = 0.0
    n = len(shift_ids)

    def _dfs(idx: int, chosen: List[int], acc: float) -> None:
        nonlocal best
        if acc > best:
            best = acc
        for i in range(idx, n):
            sid = shift_ids[i]
            if all((sid, c) not in overlaps for c in chosen):
                chosen.append(sid)
                _dfs(i + 1, chosen, acc + shift_durations.get(sid, 0.0))
                chosen.pop()

    _dfs(0, [], 0.0)
    return min(best, 16.0)

class SchedulerService:
    def __init__(self, session: Session, tenant_id: Optional[int] = None):
        self.session = session
        if tenant_id is None:
            from ..tenant_context import get_current_tenant_id
            tid = get_current_tenant_id()
            if not tid:
                from ..models import RestaurantConfig
                first_rest = session.exec(select(RestaurantConfig)).first()
                if first_rest:
                    tid = first_rest.id
            self.tenant_id = tid
        else:
            self.tenant_id = tenant_id

    def _validate_batch_refs(self, items) -> None:
        """Reject batch items that reference users/shifts/roles of another tenant (IDOR)."""
        user_ids = {i.user_id for i in items}
        shift_ids = {i.shift_def_id for i in items}
        role_ids = {i.role_id for i in items}
        if user_ids:
            found = set(self.session.exec(
                select(User.id).where(User.id.in_(user_ids), User.tenant_id == self.tenant_id)
            ).all())
            if found != user_ids:
                raise HTTPException(status_code=404, detail="User not found")
        if shift_ids:
            found = set(self.session.exec(
                select(ShiftDefinition.id).where(
                    ShiftDefinition.id.in_(shift_ids), ShiftDefinition.tenant_id == self.tenant_id)
            ).all())
            if found != shift_ids:
                raise HTTPException(status_code=404, detail="Shift not found")
        if role_ids:
            found = set(self.session.exec(
                select(JobRole.id).where(JobRole.id.in_(role_ids), JobRole.tenant_id == self.tenant_id)
            ).all())
            if found != role_ids:
                raise HTTPException(status_code=404, detail="Role not found")

    def save_batch(self, batch: BatchSaveRequest, background_tasks=None, changed_by_user_id: Optional[UUID] = None) -> int:
        self._validate_batch_refs(batch.items)
        from ..models import Attendance, ShiftAuditLog
        # 1. Load existing in range
        statements = select(Schedule).join(User, Schedule.user_id == User.id).where(
            Schedule.date >= batch.start_date,
            Schedule.date <= batch.end_date,
            User.tenant_id == self.tenant_id
        )
        existing = self.session.exec(statements).all()

        all_user_ids = {e.user_id for e in existing} | {i.user_id for i in batch.items}
        all_shift_ids = {e.shift_def_id for e in existing} | {i.shift_def_id for i in batch.items}
        all_role_ids = {e.role_id for e in existing if e.role_id} | {i.role_id for i in batch.items if i.role_id}
        users_by_id = (
            {u.id: u for u in self.session.exec(select(User).where(User.id.in_(all_user_ids))).all()}
            if all_user_ids else {}
        )
        shifts_by_id = (
            {s.id: s for s in self.session.exec(select(ShiftDefinition).where(ShiftDefinition.id.in_(all_shift_ids))).all()}
            if all_shift_ids else {}
        )
        roles_by_id = (
            {r.id: r for r in self.session.exec(select(JobRole).where(JobRole.id.in_(all_role_ids))).all()}
            if all_role_ids else {}
        )
        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        actor_label = actor_user.full_name if actor_user else "Manager"

        existing_by_key = {(e.date, e.shift_def_id, e.user_id): e for e in existing}
        new_by_key = {(i.date, i.shift_def_id, i.user_id): i for i in batch.items}

        # 2. Compute and remove only deleted entries
        removed_entries = [old_sched for key, old_sched in existing_by_key.items() if key not in new_by_key]
        removed_ids = [e.id for e in removed_entries]
        removed_map = {e.id: e for e in removed_entries}
        removed_str_map = {str(e.id): e for e in removed_entries}
        removed_events = [(e.id, e.user_id) for e in removed_entries if e.is_published]

        for old_sched in removed_entries:
            emp_obj = users_by_id.get(old_sched.user_id)
            shift_obj = shifts_by_id.get(old_sched.shift_def_id)
            role_obj = roles_by_id.get(old_sched.role_id) if old_sched.role_id else None
            emp_label = emp_obj.full_name if emp_obj else str(old_sched.user_id)
            shift_label = shift_obj.name if shift_obj else str(old_sched.shift_def_id)
            role_label = role_obj.name if role_obj else "Pracownik"
            self.session.add(ShiftAuditLog(
                restaurant_id=self.tenant_id,
                shift_id=str(old_sched.id),
                schedule_id=None,
                shift_def_id=old_sched.shift_def_id,
                date=old_sched.date,
                changed_by_user_id=changed_by_user_id,
                action="UNASSIGNED",
                shift_name_snapshot=shift_label,
                role_name_snapshot=role_label,
                target_user_name=emp_label,
                actor_name=actor_label,
                old_value=f"user_id={old_sched.user_id}, role_id={old_sched.role_id}, shift_def_id={old_sched.shift_def_id}",
                new_value=None,
                summary=f"Usunięto: {emp_label} ({role_label}) ze zmiany {shift_label}",
            ))

        if removed_ids:
            linked_attendances = self.session.exec(
                select(Attendance).where(Attendance.schedule_id.in_(removed_ids))
            ).all()
            for att in linked_attendances:
                att.schedule_id = None
                self.session.add(att)
            linked_logs = self.session.exec(
                select(ShiftAuditLog).where(
                    (ShiftAuditLog.schedule_id.in_(removed_ids))
                    | (ShiftAuditLog.shift_id.in_(list(removed_str_map.keys())))
                )
            ).all()
            for log_row in linked_logs:
                sched_obj = (
                    removed_map.get(log_row.schedule_id)
                    if log_row.schedule_id
                    else removed_str_map.get(log_row.shift_id)
                )
                if sched_obj is not None:
                    if log_row.shift_def_id is None:
                        log_row.shift_def_id = sched_obj.shift_def_id
                    if log_row.date is None:
                        log_row.date = sched_obj.date
                log_row.schedule_id = None
                self.session.add(log_row)
            self.session.commit()  # Commit unlinks before deleting removed Schedule rows

        for old_sched in removed_entries:
            self.session.delete(old_sched)

        # 3. Diff-apply unchanged, role-changed, and newly added items
        is_published = getattr(batch, 'is_published', False)
        added_count = 0
        role_changed_count = 0
        unchanged_count = 0
        sync_entries: List[Tuple[UUID, UUID, bool]] = []
        created_pairs = []

        for key, item in new_by_key.items():
            if key in existing_by_key:
                old_sched = existing_by_key[key]
                if old_sched.role_id == item.role_id:
                    # Unchanged: keep row and its existing is_published state
                    if is_published and not old_sched.is_published:
                        old_sched.is_published = True
                        self.session.add(old_sched)
                        sync_entries.append((old_sched.id, old_sched.user_id, True))
                    unchanged_count += 1
                else:
                    old_role_id = old_sched.role_id
                    old_sched.role_id = item.role_id
                    old_sched.is_published = is_published
                    self.session.add(old_sched)

                    emp_obj = users_by_id.get(old_sched.user_id)
                    shift_obj = shifts_by_id.get(old_sched.shift_def_id)
                    role_obj = roles_by_id.get(item.role_id) if item.role_id else None
                    old_role_obj = roles_by_id.get(old_role_id) if old_role_id else None
                    emp_label = emp_obj.full_name if emp_obj else str(old_sched.user_id)
                    shift_label = shift_obj.name if shift_obj else str(old_sched.shift_def_id)
                    role_label = role_obj.name if role_obj else "Pracownik"
                    old_role_label = old_role_obj.name if old_role_obj else str(old_role_id)

                    self.session.add(ShiftAuditLog(
                        restaurant_id=self.tenant_id,
                        shift_id=str(old_sched.id),
                        schedule_id=old_sched.id,
                        shift_def_id=old_sched.shift_def_id,
                        date=old_sched.date,
                        changed_by_user_id=changed_by_user_id,
                        action="ASSIGNED",
                        shift_name_snapshot=shift_label,
                        role_name_snapshot=role_label,
                        target_user_name=emp_label,
                        actor_name=actor_label,
                        old_value=f"user_id={old_sched.user_id}, role_id={old_role_id}, shift_def_id={old_sched.shift_def_id}",
                        new_value=f"user_id={old_sched.user_id}, role_id={item.role_id}, shift_def_id={old_sched.shift_def_id}",
                        summary=f"Zmieniono: {emp_label} ({role_label}) na zmianę {shift_label} (poprzednio rola: {old_role_label})",
                    ))
                    if is_published:
                        sync_entries.append((old_sched.id, old_sched.user_id, True))
                    role_changed_count += 1
            else:
                new_sched = Schedule(
                    date=item.date,
                    shift_def_id=item.shift_def_id,
                    user_id=item.user_id,
                    role_id=item.role_id,
                    is_published=is_published
                )
                self.session.add(new_sched)
                created_pairs.append((new_sched, item))
                added_count += 1

        self.session.flush()

        for new_sched, item in created_pairs:
            emp_obj = users_by_id.get(new_sched.user_id)
            shift_obj = shifts_by_id.get(new_sched.shift_def_id)
            role_obj = roles_by_id.get(new_sched.role_id) if new_sched.role_id else None
            emp_label = emp_obj.full_name if emp_obj else str(new_sched.user_id)
            shift_label = shift_obj.name if shift_obj else str(new_sched.shift_def_id)
            role_label = role_obj.name if role_obj else "Pracownik"

            self.session.add(ShiftAuditLog(
                restaurant_id=self.tenant_id,
                shift_id=str(new_sched.id),
                schedule_id=new_sched.id,
                shift_def_id=new_sched.shift_def_id,
                date=new_sched.date,
                changed_by_user_id=changed_by_user_id,
                action="ASSIGNED",
                shift_name_snapshot=shift_label,
                role_name_snapshot=role_label,
                target_user_name=emp_label,
                actor_name=actor_label,
                old_value=None,
                new_value=f"user_id={new_sched.user_id}, role_id={new_sched.role_id}, shift_def_id={new_sched.shift_def_id}",
                summary=f"Dodano: {emp_label} ({role_label}) na zmianę {shift_label}",
            ))
            if is_published:
                sync_entries.append((new_sched.id, new_sched.user_id, True))

        count = len(new_by_key)
        self.session.commit()

        # Google Calendar: drop stale events, sync added/changed/newly-published ones
        from .google_calendar_service import enqueue, delete_event_task, sync_schedule_task
        for sched_id, user_id in removed_events:
            enqueue(background_tasks, delete_event_task, sched_id, user_id, self.tenant_id)
        for sched_id, user_id, pub in sync_entries:
            if pub:
                enqueue(background_tasks, sync_schedule_task, sched_id, user_id, self.tenant_id)

        logger.info(
            f"[SCHEDULE] Zapisano partię grafiku od {batch.start_date} do {batch.end_date}. "
            f"Pozycje: {count} (dodane: {added_count}, usunięte: {len(removed_entries)}, "
            f"zmienione role: {role_changed_count}, bez zmian: {unchanged_count}, publikacja: {is_published}) "
            f"[tenant:{self.tenant_id}]."
        )
        log_event(
            "SCHEDULE",
            "Zapisano grafik pracy (batch)",
            {
                "zakres": f"{batch.start_date} - {batch.end_date}",
                "liczba_zmian": count,
                "dodane": added_count,
                "usuniete": len(removed_entries),
                "zmienione_role": role_changed_count,
                "bez_zmian": unchanged_count,
                "opublikowany": is_published,
            },
            actor=actor_user,
            tenant_id=self.tenant_id,
        )
        return count

    def compute_weekly_targets(
        self,
        start_date: date,
        end_date: date,
        employees: Optional[List[User]] = None,
        shifts: Optional[List[ShiftDefinition]] = None,
    ) -> Dict[UUID, Dict[str, Any]]:
        """
        Oblicza dla każdego aktywnego pracownika efektywny cel tygodniowy (effective_weekly_target)
        z uwzględnieniem kontekstu całego miesiąca kalendarzowego (lookahead dyspozycyjności i urlopów).
        """
        tid = self.tenant_id
        if employees is None:
            emp_q = select(User).where(User.is_active == True)
            if tid is not None:
                emp_q = emp_q.where(User.tenant_id == tid)
            employees = list(self.session.exec(emp_q).all())

        if shifts is None:
            shift_q = select(ShiftDefinition)
            if tid is not None:
                shift_q = shift_q.where(ShiftDefinition.tenant_id == tid)
            shifts = list(self.session.exec(shift_q).all())

        days = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
        unique_months: List[Tuple[int, int]] = []
        seen_ym: Set[Tuple[int, int]] = set()
        for d in days:
            ym_pair = (d.year, d.month)
            if ym_pair not in seen_ym:
                seen_ym.add(ym_pair)
                unique_months.append(ym_pair)

        last_y, last_m = unique_months[-1]
        window_end = date(last_y, last_m, calendar.monthrange(last_y, last_m)[1])

        shift_durations: Dict[int, float] = {s.id: _shift_duration_hours(s) for s in shifts}
        overlaps = _compute_shift_overlaps(shifts)
        shift_applicable_days: Dict[int, Set[int]] = {}
        for s in shifts:
            if hasattr(s, "days") and s.days:
                shift_applicable_days[s.id] = {link.day_of_week for link in s.days}
            else:
                shift_applicable_days[s.id] = set(range(7))

        emp_ids = {e.id for e in employees}
        if not emp_ids:
            return {}

        # a) worked_by_month_map: suma godzin zaplanowanych osobno per miesiąc kalendarzowy [m_start, m_end]
        # z bezwzględnym wykluczeniem zakresu [start_date, end_date] (idempotentna regeneracja).
        worked_by_month_map: Dict[UUID, Dict[str, float]] = {e.id: {} for e in employees}
        role_counts_by_month_map: Dict[UUID, Dict[str, Dict[int, int]]] = {e.id: {} for e in employees}
        for yr, mo in unique_months:
            ym_key = f"{yr:04d}-{mo:02d}"
            m_start = date(yr, mo, 1)
            m_end = date(yr, mo, calendar.monthrange(yr, mo)[1])
            month_schedules = self.session.exec(
                select(Schedule).where(
                    Schedule.date >= m_start,
                    Schedule.date <= m_end,
                    (Schedule.date < start_date) | (Schedule.date > end_date),
                    Schedule.user_id.in_(emp_ids),
                )
            ).all()

            per_user_hours: Dict[UUID, float] = {}
            per_user_roles: Dict[UUID, Dict[int, int]] = {}
            for sc in month_schedules:
                dur = shift_durations.get(sc.shift_def_id)
                if dur is None:
                    sh_obj = self.session.get(ShiftDefinition, sc.shift_def_id)
                    dur = _shift_duration_hours(sh_obj) if sh_obj else 0.0
                per_user_hours[sc.user_id] = per_user_hours.get(sc.user_id, 0.0) + dur
                if sc.role_id is not None:
                    u_roles = per_user_roles.setdefault(sc.user_id, {})
                    r_int = int(sc.role_id)
                    u_roles[r_int] = u_roles.get(r_int, 0) + 1

            for e in employees:
                worked_by_month_map[e.id][ym_key] = round(per_user_hours.get(e.id, 0.0), 2)
                role_counts_by_month_map[e.id][ym_key] = dict(per_user_roles.get(e.id, {}))

        # Pobierz dostępności od start_date do końca ostatniego miesiąca w zakresie
        month_avails = self.session.exec(
            select(Availability).where(
                Availability.date >= start_date,
                Availability.date <= window_end,
            )
        ).all()
        if tid is not None:
            month_avails = [a for a in month_avails if a.user_id in emp_ids]

        avail_map: Dict[Tuple[str, str, int], str] = {}
        explicit_in_range_users: Set[UUID] = set()
        for a in month_avails:
            val = str(a.status.value) if hasattr(a.status, "value") else str(a.status)
            avail_map[(str(a.user_id), a.date.isoformat(), a.shift_def_id)] = val
            if start_date <= a.date <= end_date:
                explicit_in_range_users.add(a.user_id)

        # Include recurring availability template fallback in target calculations for users with no explicit entries in [start_date, end_date]
        from ..models import UserPreferences, RecurringAvailability
        missing_explicit_ids = [uid for uid in emp_ids if uid not in explicit_in_range_users]
        if missing_explicit_ids:
            fallback_user_ids = [
                p.user_id
                for p in self.session.exec(
                    select(UserPreferences).where(
                        UserPreferences.user_id.in_(missing_explicit_ids),
                        UserPreferences.use_template_as_solver_fallback == True,
                    )
                ).all()
            ]
            if fallback_user_ids:
                valid_shift_ids = {s.id for s in shifts}
                rec_rows = self.session.exec(
                    select(RecurringAvailability).where(
                        RecurringAvailability.user_id.in_(fallback_user_ids)
                    )
                ).all()
                rec_by_user_dow: Dict[Tuple[UUID, int], List[RecurringAvailability]] = {}
                for rec in rec_rows:
                    if rec.shift_def_id in valid_shift_ids:
                        rec_by_user_dow.setdefault((rec.user_id, int(rec.day_of_week)), []).append(rec)
                for uid in fallback_user_ids:
                    uid_s = str(uid)
                    for d in days:
                        d_iso = d.isoformat()
                        for rec in rec_by_user_dow.get((uid, d.weekday()), []):
                            val = str(rec.status.value) if hasattr(rec.status, "value") else str(rec.status)
                            avail_map[(uid_s, d_iso, rec.shift_def_id)] = val

        # Pobierz zatwierdzone urlopy (LeaveRequest) w zakresie [start_date, window_end]
        approved_leaves = self.session.exec(
            select(LeaveRequest).where(
                LeaveRequest.status == LeaveStatus.APPROVED,
                LeaveRequest.start_date <= window_end,
                LeaveRequest.end_date >= start_date,
            )
        ).all()
        if tid is not None:
            approved_leaves = [lr for lr in approved_leaves if lr.user_id in emp_ids]

        leaves_by_user: Dict[UUID, List[LeaveRequest]] = {}
        for lr in approved_leaves:
            leaves_by_user.setdefault(lr.user_id, []).append(lr)

        def _is_on_leave(u_id: UUID, d: date) -> bool:
            for lr in leaves_by_user.get(u_id, []):
                if lr.start_date <= d <= lr.end_date:
                    return True
            return False

        def _daily_avail_hours(emp: User, d: date) -> float:
            if _is_on_leave(emp.id, d):
                return 0.0
            if not getattr(emp, "job_roles", None):
                return 0.0
            dow = d.weekday()
            d_iso = d.isoformat()
            uid_str = str(emp.id)
            avail_sids: List[int] = []
            for s in shifts:
                if dow not in shift_applicable_days.get(s.id, set()):
                    continue
                st = avail_map.get((uid_str, d_iso, s.id), "UNKNOWN")
                if st in ("AVAILABLE", "PREFERRED"):
                    avail_sids.append(s.id)
            return _max_non_overlapping_hours(avail_sids, shift_durations, overlaps)

        primary_ym = f"{start_date.year:04d}-{start_date.month:02d}"
        result: Dict[UUID, Dict[str, Any]] = {}
        for e in employees:
            monthly_target = float(e.target_hours_per_month) if e.target_hours_per_month is not None else None
            monthly_hours_by_month = dict(worked_by_month_map[e.id])
            monthly_target_by_month = (
                {ym_k: monthly_target for ym_k in monthly_hours_by_month}
                if monthly_target is not None
                else {}
            )

            worked_hours = monthly_hours_by_month.get(primary_ym, 0.0)
            remaining_monthly_target = (
                max(0.0, monthly_target - worked_hours) if monthly_target is not None else 0.0
            )
            max_shift_cap = (
                float(e.target_shifts_per_month) * max(shift_durations.values(), default=8.0)
                if e.target_shifts_per_month is not None
                else 168.0
            )

            current_week_avail_hours = 0.0
            future_month_avail_hours = 0.0
            raw_weekly_target = 0.0
            effective_weekly_target_hours = 0.0
            uid_str = str(e.id)

            for yr, mo in unique_months:
                ym_key = f"{yr:04d}-{mo:02d}"
                days_in_m = calendar.monthrange(yr, mo)[1]
                m_end = date(yr, mo, days_in_m)
                slice_days = [d for d in days if d.year == yr and d.month == mo]
                slice_avail = sum(_daily_avail_hours(e, d) for d in slice_days)
                current_week_avail_hours += slice_avail

                future_days_m = [
                    end_date + timedelta(days=i)
                    for i in range(1, max(0, (m_end - end_date).days) + 1)
                ]
                future_chunks_m = [future_days_m[i:i + 7] for i in range(0, len(future_days_m), 7)]
                future_avail_m = 0.0
                for chunk in future_chunks_m:
                    chunk_has_entries = any(
                        (uid_str, d.isoformat(), s.id) in avail_map
                        for d in chunk
                        for s in shifts
                    )
                    if chunk_has_entries:
                        future_avail_m += sum(_daily_avail_hours(e, d) for d in chunk)
                    else:
                        est_daily = (
                            (monthly_target / float(days_in_m))
                            if (monthly_target is not None and monthly_target > 0)
                            else (slice_avail / float(max(1, len(slice_days))))
                        )
                        for d in chunk:
                            if _is_on_leave(e.id, d):
                                continue
                            future_avail_m += est_daily

                future_month_avail_hours += future_avail_m

                if monthly_target is not None:
                    worked_m = monthly_hours_by_month.get(ym_key, 0.0)
                    rem_m = max(0.0, monthly_target - worked_m)
                    denom_m = max(1.0, slice_avail + future_avail_m)
                    raw_slice = rem_m * (slice_avail / denom_m)
                    raw_weekly_target += raw_slice
                    effective_weekly_target_hours += min(
                        raw_slice,
                        slice_avail,
                        rem_m,
                        max_shift_cap,
                    )

            if monthly_target is not None:
                effective_weekly_target_hours = min(effective_weekly_target_hours, max_shift_cap)
                effective_weekly_target_minutes = int(round(effective_weekly_target_hours * 60))
                if current_week_avail_hours > 0:
                    scarcity_ratio = min(1.5, raw_weekly_target / max(1.0, current_week_avail_hours))
                else:
                    scarcity_ratio = 0.0
            else:
                raw_weekly_target = 0.0
                effective_weekly_target_hours = 0.0
                effective_weekly_target_minutes = 0
                scarcity_ratio = 0.0

            result[e.id] = {
                "user_id": e.id,
                "full_name": e.full_name,
                "monthly_target": monthly_target,
                "worked_or_scheduled_hours": round(worked_hours, 2),
                "remaining_monthly_target": round(remaining_monthly_target, 2),
                "current_week_avail_hours": round(current_week_avail_hours, 2),
                "future_month_avail_hours": round(future_month_avail_hours, 2),
                "raw_weekly_target_hours": round(raw_weekly_target, 2),
                "effective_weekly_target_hours": round(effective_weekly_target_hours, 2),
                "effective_weekly_target_minutes": effective_weekly_target_minutes,
                "scarcity_ratio": round(scarcity_ratio, 4),
                "monthly_hours_by_month": monthly_hours_by_month,
                "monthly_target_by_month": monthly_target_by_month,
                "monthly_role_counts_by_month": role_counts_by_month_map[e.id],
            }

        return result

    def get_schedule_list(self, start_date: date, end_date: date) -> List[Dict[str, Any]]:
        query = select(Schedule).join(User, Schedule.user_id == User.id).where(
            Schedule.date >= start_date,
            Schedule.date <= end_date,
            User.tenant_id == self.tenant_id
        )
        schedules = self.session.exec(query).all()
        
        response = []
        # Optimization: fetch all roles/shifts/users once if needed, but for weekly scale this is fine
        
        # Fetch active giveaways to mark them
        from ..models import ShiftGiveaway, GiveawayStatus
        giveaways = self.session.exec(
            select(ShiftGiveaway.schedule_id).where(
                ShiftGiveaway.status == GiveawayStatus.OPEN
            )
        ).all()
        giveaway_ids = set(str(g) for g in giveaways)

        for s in schedules:
            shift = self.session.get(ShiftDefinition, s.shift_def_id)
            response.append({
                "id": s.id,
                "date": s.date,
                "shift_def_id": s.shift_def_id,
                "user_id": s.user_id,
                "role_id": s.role_id,
                "is_published": s.is_published,
                "user_name": s.user.full_name if s.user else "Unknown",
                "role_name": self.session.get(JobRole, s.role_id).name if s.role_id else "?",
                "shift_name": shift.name if shift else "?",
                "start_time": shift.start_time if shift else None,
                "end_time": shift.end_time if shift else None,
                "is_on_giveaway": str(s.id) in giveaway_ids
            })
        return response

    def publish_schedule(self, start_date: date, end_date: date, background_tasks=None, changed_by_user_id: Optional[UUID] = None) -> int:
        from ..models import Notification, ShiftAuditLog
        
        query = select(Schedule).join(User, Schedule.user_id == User.id).where(
            Schedule.date >= start_date,
            Schedule.date <= end_date,
            User.tenant_id == self.tenant_id
        )
        schedules = self.session.exec(query).all()
        had_already_published = any(s.is_published for s in schedules)
        
        # Track which users get published schedules to notify them
        published_user_ids = set()
        
        count = 0
        for s in schedules:
            if not s.is_published:
                s.is_published = True
                self.session.add(s)
                published_user_ids.add(s.user_id)
                count += 1

        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        actor_name = actor_user.full_name if actor_user else "Manager"
        self.session.add(ShiftAuditLog(
            restaurant_id=self.tenant_id,
            shift_id=f"week:{start_date.isoformat()}:{end_date.isoformat()}",
            schedule_id=None,
            shift_def_id=None,
            date=start_date,
            changed_by_user_id=changed_by_user_id,
            actor_name=actor_name,
            action="WEEK_PUBLISHED",
            old_value=None,
            new_value=f"count={count}",
            summary=f"Opublikowano grafik na tydzień {start_date.strftime('%d.%m.%Y')} – {end_date.strftime('%d.%m.%Y')} (opublikowane zmiany: {count})"
        ))
                
        # Create notifications for affected users (respecting notification preferences)
        from .preferences_service import is_notification_enabled

        if background_tasks:
            from .push_service import PushService, send_push_to_tokens
            push_svc = PushService(self.session)
            
        for u_id in published_user_ids:
            if not is_notification_enabled(self.session, u_id, "schedule_published"):
                continue
            if had_already_published:
                title = "Zaktualizowano grafik"
                body = f"Twój grafik na okres {start_date} - {end_date} został zaktualizowany."
            else:
                title = "Nowy grafik opublikowany"
                body = f"Twój grafik na okres {start_date} - {end_date} został opublikowany."
            notif = Notification(
                user_id=u_id,
                title=title,
                body=body,
            )
            self.session.add(notif)
            
            if background_tasks:
                tokens = push_svc._get_user_tokens(u_id)
                if tokens:
                    background_tasks.add_task(
                        send_push_to_tokens,
                        tokens,
                        title,
                        body,
                        {"category": "schedule_published"},
                    )

        self.session.commit()

        # Sync to Google Calendar AFTER commit, only for users with newly published changes
        from .google_calendar_service import enqueue, sync_user_range_task
        for u_id in published_user_ids:
            enqueue(background_tasks, sync_user_range_task, u_id, self.tenant_id, start_date, end_date)

        logger.info(
            f"[SCHEDULE] Opublikowano grafik na okres {start_date} - {end_date}. "
            f"Nowo opublikowanych zmian: {count}, powiadomiono pracowników: {len(published_user_ids)}, synchronizacja kalendarzy: {len(published_user_ids)} [tenant:{self.tenant_id}]."
        )
        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        log_event(
            "SCHEDULE",
            "Opublikowano grafik pracy",
            {
                "zakres": f"{start_date} - {end_date}",
                "opublikowane_zmiany": count,
                "powiadomieni_pracownicy": len(published_user_ids),
            },
            actor=actor_user,
            tenant_id=self.tenant_id,
        )
        return count

    # --- Single assignment (manager) ---
    def assign(self, assign, background_tasks=None, changed_by_user_id: Optional[UUID] = None) -> Dict[str, Any]:
        """Create or update one schedule entry; every referenced object must be in this tenant."""
        self._validate_batch_refs([assign])
        from .google_calendar_service import enqueue, sync_schedule_task
        from ..models import ShiftAuditLog

        emp_obj = self.session.get(User, assign.user_id)
        shift_obj = self.session.get(ShiftDefinition, assign.shift_def_id)
        role_obj = self.session.get(JobRole, assign.role_id)
        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        emp_label = emp_obj.full_name if emp_obj else str(assign.user_id)
        shift_label = shift_obj.name if shift_obj else str(assign.shift_def_id)
        role_label = role_obj.name if role_obj else str(assign.role_id)

        existing_daily = self.session.exec(select(Schedule).where(
            Schedule.date == assign.date,
            Schedule.user_id == assign.user_id
        )).first()

        if existing_daily:
            old_shift_obj = self.session.get(ShiftDefinition, existing_daily.shift_def_id)
            old_role_obj = self.session.get(JobRole, existing_daily.role_id)
            old_shift_label = old_shift_obj.name if old_shift_obj else str(existing_daily.shift_def_id)
            old_role_label = old_role_obj.name if old_role_obj else str(existing_daily.role_id)

            old_val = f"user_id={existing_daily.user_id}, role_id={existing_daily.role_id}, shift_def_id={existing_daily.shift_def_id}"
            existing_daily.shift_def_id = assign.shift_def_id
            existing_daily.role_id = assign.role_id
            self.session.add(existing_daily)
            new_val = f"user_id={assign.user_id}, role_id={assign.role_id}, shift_def_id={assign.shift_def_id}"
            self.session.add(ShiftAuditLog(
                restaurant_id=self.tenant_id,
                shift_id=str(existing_daily.id),
                schedule_id=existing_daily.id,
                shift_def_id=assign.shift_def_id,
                date=assign.date,
                changed_by_user_id=changed_by_user_id,
                action="ASSIGNED",
                shift_name_snapshot=shift_label,
                role_name_snapshot=role_label,
                target_user_name=emp_label,
                actor_name=emp_label if not actor_user else actor_user.full_name,
                old_value=old_val,
                new_value=new_val,
                summary=f"Zmieniono: {emp_label} ({role_label}) na zmianę {shift_label} (poprzednio: {old_shift_label})",
            ))
            self.session.commit()
            if existing_daily.is_published:
                enqueue(background_tasks, sync_schedule_task, existing_daily.id, existing_daily.user_id, self.tenant_id)
            logger.info(
                f"[SCHEDULE] Zmiana przypisania dla pracownika (user_id={assign.user_id}) na datę {assign.date}: "
                f"zmiana={assign.shift_def_id}, rola={assign.role_id} (id={existing_daily.id}) [tenant:{self.tenant_id}]."
            )
            log_event(
                "SCHEDULE",
                "Zmodyfikowano przypisanie zmiany w grafiku",
                {
                    "pracownik": emp_label,
                    "data": str(assign.date),
                    "zmiana": shift_label,
                    "rola": role_label,
                },
                actor=actor_user,
                tenant_id=self.tenant_id,
            )
            return {"status": "updated", "id": str(existing_daily.id)}

        new_entry = Schedule(
            date=assign.date,
            shift_def_id=assign.shift_def_id,
            user_id=assign.user_id,
            role_id=assign.role_id,
            is_published=False
        )
        self.session.add(new_entry)
        self.session.flush()
        actor_name = actor_user.full_name if actor_user else "Manager"
        self.session.add(ShiftAuditLog(
            restaurant_id=self.tenant_id,
            shift_id=str(new_entry.id),
            schedule_id=new_entry.id,
            shift_def_id=assign.shift_def_id,
            date=assign.date,
            changed_by_user_id=changed_by_user_id,
            action="ASSIGNED",
            shift_name_snapshot=shift_label,
            role_name_snapshot=role_label,
            target_user_name=emp_label,
            actor_name=actor_name,
            old_value=None,
            new_value=f"user_id={assign.user_id}, role_id={assign.role_id}, shift_def_id={assign.shift_def_id}",
            summary=f"Dodano: {emp_label} ({role_label}) na zmianę {shift_label}",
        ))
        self.session.commit()
        self.session.refresh(new_entry)
        logger.info(
            f"[SCHEDULE] Nowe przypisanie dla pracownika (user_id={assign.user_id}) na datę {assign.date}: "
            f"zmiana={assign.shift_def_id}, rola={assign.role_id} (id={new_entry.id}) [tenant:{self.tenant_id}]."
        )
        log_event(
            "SCHEDULE",
            "Przypisano pracownika do zmiany",
            {
                "pracownik": emp_label,
                "data": str(assign.date),
                "zmiana": shift_label,
                "rola": role_label,
            },
            actor=actor_user,
            tenant_id=self.tenant_id,
        )
        return {"status": "created", "id": str(new_entry.id)}

    def remove_assignment(self, schedule_id: UUID, background_tasks=None, changed_by_user_id: Optional[UUID] = None) -> Dict[str, Any]:
        """Delete one schedule entry (tenant-scoped) and its Google Calendar event."""
        actor_user = self.session.get(User, changed_by_user_id) if changed_by_user_id else None
        entry = self.session.exec(
            select(Schedule).join(User, Schedule.user_id == User.id).where(
                Schedule.id == schedule_id, User.tenant_id == self.tenant_id
            )
        ).first()
        if not entry:
            logger.warning(f"[SCHEDULE ANOMALY] Próba usunięcia nieistniejącego lub obcego przypisania {schedule_id} [tenant:{self.tenant_id}].")
            log_event(
                "ANOMALY",
                "Próba usunięcia nieistniejącego lub obcego przypisania",
                {"schedule_id": str(schedule_id)},
                level="WARNING",
                actor=actor_user,
                tenant_id=self.tenant_id,
            )
            return {"status": "not_found"}

        was_published, user_id, sched_id, s_date = entry.is_published, entry.user_id, entry.id, entry.date
        emp_obj = self.session.get(User, user_id)
        shift_obj = self.session.get(ShiftDefinition, entry.shift_def_id)
        role_obj = self.session.get(JobRole, entry.role_id) if entry.role_id else None
        emp_label = emp_obj.full_name if emp_obj else str(user_id)
        shift_label = shift_obj.name if shift_obj else str(entry.shift_def_id)
        role_label = role_obj.name if role_obj else "Pracownik"
        actor_label = actor_user.full_name if actor_user else "Manager"

        from ..models import Attendance, ShiftAuditLog
        prior_logs = self.session.exec(
            select(ShiftAuditLog).where(
                (ShiftAuditLog.schedule_id == sched_id) | (ShiftAuditLog.shift_id == str(sched_id))
            )
        ).all()
        for pl in prior_logs:
            if pl.shift_def_id is None:
                pl.shift_def_id = entry.shift_def_id
            if pl.date is None:
                pl.date = s_date
            if pl.shift_name_snapshot is None:
                pl.shift_name_snapshot = shift_label
            if pl.role_name_snapshot is None:
                pl.role_name_snapshot = role_label
            if pl.target_user_name is None:
                pl.target_user_name = emp_label
            pl.schedule_id = None
            self.session.add(pl)
        self.session.add(ShiftAuditLog(
            restaurant_id=self.tenant_id,
            shift_id=str(sched_id),
            schedule_id=None,
            shift_def_id=entry.shift_def_id,
            date=s_date,
            changed_by_user_id=changed_by_user_id,
            action="UNASSIGNED",
            shift_name_snapshot=shift_label,
            role_name_snapshot=role_label,
            target_user_name=emp_label,
            actor_name=actor_label,
            old_value=f"user_id={user_id}, role_id={entry.role_id}, shift_def_id={entry.shift_def_id}",
            new_value=None,
            summary=f"Usunięto: {emp_label} ({role_label}) ze zmiany {shift_label}",
        ))
        for att in self.session.exec(select(Attendance).where(Attendance.schedule_id == sched_id)).all():
            att.schedule_id = None
            self.session.add(att)
        self.session.flush()
        self.session.delete(entry)
        self.session.commit()

        if was_published:
            from .google_calendar_service import enqueue, delete_event_task
            enqueue(background_tasks, delete_event_task, sched_id, user_id, self.tenant_id)
        logger.info(f"[SCHEDULE] Usunięto przypisanie {sched_id} (user_id={user_id}, data={s_date}) [tenant:{self.tenant_id}].")
        log_event(
            "SCHEDULE",
            "Usunięto przypisanie z grafiku",
            {"pracownik": emp_label, "data": str(s_date), "zmiana": shift_label},
            actor=actor_user,
            tenant_id=self.tenant_id,
        )
        return {"status": "deleted"}

    def build_solver_job_payload(
        self,
        start_date: date,
        end_date: date,
        save: bool = False,
        weekly_targets: Optional[Dict[Any, Dict[str, Any]]] = None,
        job_id: Optional[str] = None,
    ) -> Any:
        """
        Pobiera z bazy PostgreSQL komplet danych potrzebnych do optymalizacji grafiku
        i buduje samowystarczalny obiekt `SolverJobPayload` dla bezstanowego `solver-worker`.
        """
        from uuid import uuid4
        from ..models import StaffingRequirement
        from ..contracts.wfm import (
            SolverAvailabilityItem,
            SolverEmployeeItem,
            SolverInputDTO as SolverJobPayload,
            SolverLeaveDayItem,
            SolverRequirementItem,
            SolverRoleItem,
            SolverShiftItem,
        )

        tid = self.tenant_id
        emp_q = select(User).where(User.is_active == True)
        shift_q = select(ShiftDefinition)
        role_q = select(JobRole)
        if tid is not None:
            emp_q = emp_q.where(User.tenant_id == tid)
            shift_q = shift_q.where(ShiftDefinition.tenant_id == tid)
            role_q = role_q.where(JobRole.tenant_id == tid)

        employees = list(self.session.exec(emp_q).all())
        shifts = list(self.session.exec(shift_q).all())
        roles = list(self.session.exec(role_q).all())
        tenant_shift_ids = {s.id for s in shifts}
        emp_ids = {e.id for e in employees}

        if weekly_targets is None:
            weekly_targets = self.compute_weekly_targets(
                start_date, end_date, employees=employees, shifts=shifts
            )

        # Normalize weekly_targets keys to string UUIDs for JSON serialization
        serialized_wt: Dict[str, Dict[str, Any]] = {}
        for k, v in weekly_targets.items():
            row_copy = dict(v)
            if "user_id" in row_copy:
                row_copy["user_id"] = str(row_copy["user_id"])
            serialized_wt[str(k)] = row_copy

        delta = end_date - start_date
        days = [start_date + timedelta(days=i) for i in range(delta.days + 1)]

        # Batch-load employee preferences for solver & recurring availability fallback
        from ..models import UserPreferences, RecurringAvailability
        from .preferences_service import parse_preferred_role_ids

        prefs_by_uid: Dict[UUID, UserPreferences] = {}
        if emp_ids:
            for p_row in self.session.exec(
                select(UserPreferences).where(UserPreferences.user_id.in_(emp_ids))
            ).all():
                prefs_by_uid[p_row.user_id] = p_row

        # Operational availabilities
        availabilities = self.session.exec(
            select(Availability).where(
                Availability.date >= start_date,
                Availability.date <= end_date,
            )
        ).all()
        if tid is not None:
            availabilities = [a for a in availabilities if a.user_id in emp_ids]

        users_with_explicit_avail = {a.user_id for a in availabilities}
        fallback_user_ids = [
            uid
            for uid, p_row in prefs_by_uid.items()
            if p_row.use_template_as_solver_fallback and uid not in users_with_explicit_avail
        ]

        avail_items: List[SolverAvailabilityItem] = []
        for a in availabilities:
            val = str(a.status.value) if hasattr(a.status, "value") else str(a.status)
            avail_items.append(
                SolverAvailabilityItem(
                    user_id=str(a.user_id),
                    date=a.date.isoformat(),
                    shift_def_id=a.shift_def_id,
                    status=val,
                )
            )

        if fallback_user_ids:
            rec_rows = self.session.exec(
                select(RecurringAvailability).where(
                    RecurringAvailability.user_id.in_(fallback_user_ids)
                )
            ).all()
            rec_by_user_dow: Dict[Tuple[UUID, int], List[RecurringAvailability]] = {}
            for rec in rec_rows:
                if tid is not None and rec.shift_def_id not in tenant_shift_ids:
                    continue
                rec_by_user_dow.setdefault((rec.user_id, int(rec.day_of_week)), []).append(rec)
            for uid in fallback_user_ids:
                for d in days:
                    for rec in rec_by_user_dow.get((uid, d.weekday()), []):
                        val = str(rec.status.value) if hasattr(rec.status, "value") else str(rec.status)
                        avail_items.append(
                            SolverAvailabilityItem(
                                user_id=str(uid),
                                date=d.isoformat(),
                                shift_def_id=rec.shift_def_id,
                                status=val,
                            )
                        )

        # Approved leaves in [start_date, end_date]
        approved_leaves = self.session.exec(
            select(LeaveRequest).where(
                LeaveRequest.status == LeaveStatus.APPROVED,
                LeaveRequest.start_date <= end_date,
                LeaveRequest.end_date >= start_date,
            )
        ).all()
        if tid is not None:
            approved_leaves = [lr for lr in approved_leaves if lr.user_id in emp_ids]

        leave_items: List[SolverLeaveDayItem] = []
        seen_leaves: Set[Tuple[str, str]] = set()
        for lr in approved_leaves:
            cur = max(start_date, lr.start_date)
            end_lr = min(end_date, lr.end_date)
            while cur <= end_lr:
                key_l = (str(lr.user_id), cur.isoformat())
                if key_l not in seen_leaves:
                    seen_leaves.add(key_l)
                    leave_items.append(SolverLeaveDayItem(user_id=key_l[0], date=key_l[1]))
                cur += timedelta(days=1)

        # Staffing requirements (global + specific overrides)
        specific_reqs = self.session.exec(
            select(StaffingRequirement).where(
                StaffingRequirement.date >= start_date,
                StaffingRequirement.date <= end_date,
            )
        ).all()
        if tid is not None:
            specific_reqs = [r for r in specific_reqs if r.shift_def_id in tenant_shift_ids]

        global_reqs = self.session.exec(
            select(StaffingRequirement).where(StaffingRequirement.day_of_week != None)
        ).all()
        if tid is not None:
            global_reqs = [r for r in global_reqs if r.shift_def_id in tenant_shift_ids]

        req_map: Dict[Tuple[str, int, int], int] = {}
        for d in days:
            dow = d.weekday()
            d_iso = d.isoformat()
            for r in global_reqs:
                if r.day_of_week == dow:
                    req_map[(d_iso, r.shift_def_id, r.role_id)] = r.min_count
        for r in specific_reqs:
            if r.date:
                req_map[(r.date.isoformat(), r.shift_def_id, r.role_id)] = r.min_count

        req_items: List[SolverRequirementItem] = [
            SolverRequirementItem(
                date=d_iso,
                shift_def_id=s_id,
                role_id=r_id,
                min_count=min_cnt,
            )
            for (d_iso, s_id, r_id), min_cnt in req_map.items()
        ]

        shift_items: List[SolverShiftItem] = []
        for s in shifts:
            if hasattr(s, "days") and s.days:
                app_days = [link.day_of_week for link in s.days]
            else:
                app_days = list(range(7))
            shift_items.append(
                SolverShiftItem(
                    id=s.id,
                    name=s.name,
                    start_time=s.start_time.strftime("%H:%M:%S"),
                    end_time=s.end_time.strftime("%H:%M:%S"),
                    applicable_days=app_days,
                )
            )

        role_items: List[SolverRoleItem] = [
            SolverRoleItem(id=r.id, name=r.name) for r in roles
        ]

        # Boundary day roles (start_date - 1 and end_date + 1) in a single SQL query
        prev_day = start_date - timedelta(days=1)
        next_day = end_date + timedelta(days=1)
        prev_day_roles_map: Dict[UUID, Set[int]] = {}
        next_day_roles_map: Dict[UUID, Set[int]] = {}
        if emp_ids:
            boundary_q = select(Schedule).where(
                Schedule.date.in_([prev_day, next_day]),
                Schedule.user_id.in_(emp_ids),
            )
            if tid is not None and tenant_shift_ids:
                boundary_q = boundary_q.where(Schedule.shift_def_id.in_(tenant_shift_ids))
            for sc in self.session.exec(boundary_q).all():
                if sc.role_id is None:
                    continue
                if sc.date == prev_day:
                    prev_day_roles_map.setdefault(sc.user_id, set()).add(int(sc.role_id))
                elif sc.date == next_day:
                    next_day_roles_map.setdefault(sc.user_id, set()).add(int(sc.role_id))

        emp_items: List[SolverEmployeeItem] = []
        for e in employees:
            wt = serialized_wt.get(str(e.id), {})
            worked_h = float(wt.get("worked_or_scheduled_hours", 0.0))
            rem_h = float(
                wt.get(
                    "remaining_monthly_target",
                    max(0.0, float(e.target_hours_per_month) - worked_h)
                    if e.target_hours_per_month is not None
                    else 0.0,
                )
            )
            eff_h = float(wt.get("effective_weekly_target_hours", rem_h))
            eff_min = int(wt.get("effective_weekly_target_minutes", int(round(eff_h * 60))))
            scarcity = float(wt.get("scarcity_ratio", 0.0))
            monthly_hours_map = {
                str(mk): float(mv)
                for mk, mv in (wt.get("monthly_hours_by_month") or {}).items()
            }
            monthly_target_map = {
                str(mk): float(mv)
                for mk, mv in (wt.get("monthly_target_by_month") or {}).items()
            }
            raw_mrc = wt.get("monthly_role_counts_by_month") or {}
            monthly_role_counts_map = {
                str(mk): {int(rk): int(rv) for rk, rv in (mv or {}).items()}
                for mk, mv in raw_mrc.items()
            }
            emp_role_ids = [ur.id for ur in getattr(e, "job_roles", []) if ur.id is not None]
            emp_prefs = prefs_by_uid.get(e.id)
            prefer_longer = bool(emp_prefs.prefer_longer_shifts) if emp_prefs else False
            prefer_order = bool(emp_prefs.prefer_role_order) if emp_prefs else False
            pref_role_ids_raw = parse_preferred_role_ids(emp_prefs) if emp_prefs else []
            emp_role_set = set(emp_role_ids)
            pref_role_ids_filtered = [rid for rid in pref_role_ids_raw if rid in emp_role_set]
            emp_items.append(
                SolverEmployeeItem(
                    id=str(e.id),
                    full_name=e.full_name,
                    role_ids=emp_role_ids,
                    target_hours_per_month=float(e.target_hours_per_month)
                    if e.target_hours_per_month is not None
                    else None,
                    target_shifts_per_month=e.target_shifts_per_month,
                    worked_or_scheduled_hours=worked_h,
                    remaining_monthly_target=rem_h,
                    effective_weekly_target_hours=eff_h,
                    effective_weekly_target_minutes=eff_min,
                    scarcity_ratio=scarcity,
                    monthly_hours_by_month=monthly_hours_map,
                    monthly_target_by_month=monthly_target_map,
                    monthly_role_counts_by_month=monthly_role_counts_map,
                    previous_day_role_ids=sorted(prev_day_roles_map.get(e.id, set())),
                    next_day_role_ids=sorted(next_day_roles_map.get(e.id, set())),
                    prefer_longer_shifts=prefer_longer,
                    prefer_role_order=prefer_order,
                    preferred_role_ids=pref_role_ids_filtered,
                )
            )

        return SolverJobPayload(
            job_id=job_id or str(uuid4()),
            tenant_id=tid,
            start_date=start_date.isoformat(),
            end_date=end_date.isoformat(),
            save=save,
            shifts=shift_items,
            roles=role_items,
            employees=emp_items,
            requirements=req_items,
            availabilities=avail_items,
            leave_days=leave_items,
            weekly_targets=serialized_wt,
        )

    def finalize_solver_result(
        self,
        raw_result: Dict[str, Any],
        start_date: date,
        end_date: date,
        save: bool = False,
        actor: Any = None,
    ) -> Dict[str, Any]:
        """
        Przetwarza wynik JSON zwrócony przez `solve_from_payload` (lub z kolejki RabbitMQ `wfm.solver.results`):
        - emituje zdarzenia biznesowe `log_event` (SOLVER / DEFICIT),
        - opcjonalnie zapisuje wygenerowane wpisy `Schedule` w bazie (gdy `save=True`),
        - hydratuje typy (`UUID`, `date`, `time`) w liście `schedules`.
        """
        from .solver import _parse_time_str

        tid = self.tenant_id
        status_str = raw_result.get("status", "infeasible")
        explanation = raw_result.get("solver_explanation", {})
        status_name = explanation.get("solver_status", status_str.upper())
        solve_duration = float(explanation.get("solve_duration_sec", 0.0))
        warnings = raw_result.get("warnings", [])

        if status_str == "success":
            deficit_details = explanation.get("deficit_details", {})
            employee_summary_log = explanation.get("employee_summary_log", {})

            deficit_warnings = [w for w in warnings if isinstance(w, dict) and "missing" in w]
            over_target_warnings = [
                w for w in warnings
                if (isinstance(w, dict) and w.get("category") == "OVER_TARGET_WARNING")
                or (isinstance(w, str) and "przekroczono cel miesięczny" in w)
            ]

            if deficit_warnings:
                log_event(
                    "DEFICIT",
                    f"Wykryto braki kadrowe przy generowaniu grafiku ({len(deficit_warnings)} pozycji)",
                    deficit_details,
                    level="WARNING",
                    actor=actor or "System / Solver",
                    tenant_id=tid,
                )

            if over_target_warnings:
                log_event(
                    "SOLVER",
                    f"Przekroczenie limitu miesięcznego w grafiku ({len(over_target_warnings)} przypisań)",
                    {
                        "over_target_warnings": [
                            w["message"] if isinstance(w, dict) else w
                            for w in over_target_warnings
                        ]
                    },
                    level="WARNING",
                    actor=actor or "System / Solver",
                    tenant_id=tid,
                )

            raw_schedules = raw_result.get("schedules", [])
            log_event(
                "SOLVER",
                f"Wygenerowano grafik pracy ({start_date} – {end_date})",
                {
                    "zakres": f"{start_date} - {end_date}",
                    "status": status_name,
                    "czas_wykonania_s": round(solve_duration, 2),
                    "przypisane_zmiany": len(raw_schedules),
                    "liczba_deficytow": len(deficit_warnings),
                    "pracownicy": employee_summary_log,
                },
                level="INFO" if not warnings else "WARNING",
                actor=actor or "System / Solver",
                tenant_id=tid,
            )

            enriched_schedules: List[Dict[str, Any]] = []
            if save:
                from ..models import ShiftAuditLog

                statements = select(Schedule).where(
                    Schedule.date >= start_date, Schedule.date <= end_date
                )
                results = self.session.exec(statements).all()
                res_ids = [r.id for r in results]
                if res_ids:
                    for al in self.session.exec(
                        select(ShiftAuditLog).where(ShiftAuditLog.schedule_id.in_(res_ids))
                    ).all():
                        al.schedule_id = None
                        self.session.add(al)
                for res in results:
                    self.session.delete(res)

                persisted_rows: List[ Tuple[Schedule, Dict[str, Any]] ] = []
                for item in raw_schedules:
                    d_val = (
                        date.fromisoformat(item["date"])
                        if isinstance(item["date"], str)
                        else item["date"]
                    )
                    u_val = (
                        UUID(str(item["user_id"]))
                        if not isinstance(item["user_id"], UUID)
                        else item["user_id"]
                    )
                    sc = Schedule(
                        date=d_val,
                        shift_def_id=int(item["shift_def_id"]),
                        user_id=u_val,
                        role_id=int(item["role_id"]),
                        is_published=bool(item.get("is_published", False)),
                    )
                    self.session.add(sc)
                    persisted_rows.append((sc, item))

                self.session.commit()
                logger.info(
                    f"[SOLVER WORKER] Zapisano do bazy {len(persisted_rows)} wpisów grafiku dla zakresu {start_date} - {end_date} [tenant:{tid}]."
                )

                for sc, item in persisted_rows:
                    enriched_schedules.append({
                        "id": sc.id,
                        "date": sc.date,
                        "shift_def_id": sc.shift_def_id,
                        "user_id": sc.user_id,
                        "role_id": sc.role_id,
                        "is_published": sc.is_published,
                        "user_name": item.get("user_name", "Unknown"),
                        "role_name": item.get("role_name", "Unknown"),
                        "shift_name": item.get("shift_name", "Unknown"),
                        "start_time": _parse_time_str(item["start_time"])
                        if item.get("start_time")
                        else None,
                        "end_time": _parse_time_str(item["end_time"])
                        if item.get("end_time")
                        else None,
                    })
            else:
                for item in raw_schedules:
                    d_val = (
                        date.fromisoformat(item["date"])
                        if isinstance(item["date"], str)
                        else item["date"]
                    )
                    u_val = (
                        UUID(str(item["user_id"]))
                        if not isinstance(item["user_id"], UUID)
                        else item["user_id"]
                    )
                    id_val = (
                        UUID(str(item["id"]))
                        if item.get("id") and not isinstance(item["id"], UUID)
                        else item.get("id")
                    )
                    enriched_schedules.append({
                        "id": id_val,
                        "date": d_val,
                        "shift_def_id": int(item["shift_def_id"]),
                        "user_id": u_val,
                        "role_id": int(item["role_id"]),
                        "is_published": bool(item.get("is_published", False)),
                        "user_name": item.get("user_name", "Unknown"),
                        "role_name": item.get("role_name", "Unknown"),
                        "shift_name": item.get("shift_name", "Unknown"),
                        "start_time": _parse_time_str(item["start_time"])
                        if item.get("start_time")
                        else None,
                        "end_time": _parse_time_str(item["end_time"])
                        if item.get("end_time")
                        else None,
                    })

            clean_explanation = {
                k: v
                for k, v in explanation.items()
                if k not in ("deficit_details", "employee_summary_log")
            }
            return {
                "status": "success",
                "count": len(enriched_schedules),
                "schedules": enriched_schedules,
                "warnings": warnings,
                "weekly_targets": raw_result.get("weekly_targets", {}),
                "solver_explanation": clean_explanation,
            }
        else:
            log_event(
                "SOLVER",
                f"Solver nie znalazł dopuszczalnego grafiku ({start_date} – {end_date})",
                {
                    "zakres": f"{start_date} - {end_date}",
                    "status": status_name,
                    "czas_wykonania_s": round(solve_duration, 2),
                    "przypisane_zmiany": 0,
                    "liczba_deficytow": 0,
                },
                level="ERROR",
                actor=actor or "System / Solver",
                tenant_id=tid,
            )
            clean_explanation = {
                k: v
                for k, v in explanation.items()
                if k not in ("deficit_details", "employee_summary_log")
            }
            return {
                "status": "infeasible",
                "count": 0,
                "warnings": [],
                "weekly_targets": raw_result.get("weekly_targets", {}),
                "solver_explanation": clean_explanation,
            }

    def solve_schedule(
        self,
        start_date: date,
        end_date: date,
        save: bool = True,
        weekly_targets: Optional[Dict[Any, Dict[str, Any]]] = None,
        actor: Any = None,
    ) -> Dict[str, Any]:
        """
        Orkiestracja uruchomienia bezstanowego silnika solvera:
        pobiera dane z DB -> buduje `SolverInputDTO` -> wywołuje `SolverService.solve(dto)` ->
        zapisuje wyniki i logi w DB przez `finalize_solver_result(...)`.
        """
        from .solver import SolverService

        input_dto = self.build_solver_job_payload(
            start_date=start_date,
            end_date=end_date,
            save=save,
            weekly_targets=weekly_targets,
        )
        result_dto = SolverService.solve(input_dto)
        return self.finalize_solver_result(
            result_dto.model_dump(mode="json"),
            start_date=start_date,
            end_date=end_date,
            save=save,
            actor=actor,
        )

