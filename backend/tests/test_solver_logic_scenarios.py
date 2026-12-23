"""
Scenario tests for Issue #24 solver logic:
- Soft progressive monthly overtime & under-target prioritization
- Cross-month boundary counter reset & lookahead separation
- Regeneration idempotency (no double-counting MTD hours)
- Multi-role bottleneck resolution
- Strict enforcement of hard constraints C1-C3
- OVER_TARGET_WARNING decisions, domain_logs, and warnings
"""
from datetime import date, time, timedelta
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.auth_utils import get_password_hash
from app.contracts.wfm import (
    SolverAvailabilityItem,
    SolverEmployeeItem,
    SolverInputDTO,
    SolverLeaveDayItem,
    SolverRequirementItem,
    SolverRoleItem,
    SolverShiftItem,
    SolverWeightsDTO,
)
from app.models import (
    Availability,
    AvailabilityStatus,
    JobRole,
    RoleSystem,
    Schedule,
    ShiftDefinition,
    StaffingRequirement,
    User,
    UserJobRoleLink,
)
from app.services.scheduler_service import SchedulerService
from app.services.solver import SolverService, solve_from_payload


def test_slight_overtime_preferred_over_empty_shift():
    """
    A sole available employee at 158h/160h must be assigned a 7.5h shift (+5.5h overtime)
    rather than leaving the shift unstaffed, and an OVER_TARGET_WARNING must be emitted.
    """
    target_day = "2026-11-18"
    input_dto = SolverInputDTO(
        start_date=target_day,
        end_date=target_day,
        shifts=[SolverShiftItem(id=1, name="Ranna", start_time="08:00", end_time="15:30")],
        roles=[SolverRoleItem(id=10, name="Kelner")],
        employees=[
            SolverEmployeeItem(
                id="emp-over",
                full_name="Anna Kowalska",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=158.0,
                monthly_hours_by_month={"2026-11": 158.0},
            )
        ],
        requirements=[
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=10, min_count=1)
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-over", date=target_day, shift_def_id=1, status="AVAILABLE")
        ],
    )

    result = SolverService.solve(input_dto)

    assert result.status == "success"
    assert result.count == 1
    assert result.schedules[0].user_id == "emp-over"

    expected_msg = (
        "Obsadzono: Anna Kowalska (UWAGA: przekroczono cel miesięczny o +5.5h; "
        "łącznie 165.5h / 160.0h w miesiącu 2026-11)."
    )
    over_decisions = [d for d in result.decisions if d.category == "OVER_TARGET_WARNING"]
    assert len(over_decisions) == 1
    assert over_decisions[0].message == expected_msg
    assert over_decisions[0].details == {
        "over_hours": 5.5,
        "total_month_hours": 165.5,
        "target_hours": 160.0,
        "month": "2026-11",
    }
    assert any(
        d.category == "OVER_TARGET_WARNING" and d.message == expected_msg
        for d in result.solver_explanation.decisions
    )
    assert expected_msg in result.solver_explanation.domain_logs
    assert any(
        (w == expected_msg) or (isinstance(w, dict) and w.get("message") == expected_msg)
        for w in result.warnings
    )


def test_least_overtime_candidate_selected():
    """
    When all available candidates will exceed their monthly target, the solver must
    select the candidate with the lowest progressive overtime cost (158h/160h over 231h/120h).
    """
    target_day = "2026-11-18"
    input_dto = SolverInputDTO(
        start_date=target_day,
        end_date=target_day,
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="15:30")],
        roles=[SolverRoleItem(id=10, name="Barista")],
        employees=[
            SolverEmployeeItem(
                id="emp-heavy-over",
                full_name="Marek Nadgodzinowy",
                role_ids=[10],
                target_hours_per_month=120.0,
                worked_or_scheduled_hours=231.0,
                monthly_hours_by_month={"2026-11": 231.0},
            ),
            SolverEmployeeItem(
                id="emp-light-over",
                full_name="Kasia Lekka",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=158.0,
                monthly_hours_by_month={"2026-11": 158.0},
            ),
        ],
        requirements=[
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=10, min_count=1)
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-heavy-over", date=target_day, shift_def_id=1, status="PREFERRED"),
            SolverAvailabilityItem(user_id="emp-light-over", date=target_day, shift_def_id=1, status="AVAILABLE"),
        ],
    )

    result = SolverService.solve(input_dto)

    assert result.status == "success"
    assert result.count == 1
    assert result.schedules[0].user_id == "emp-light-over"


def test_under_target_employee_prioritized_over_at_target():
    """
    An under-target employee (100h/160h) must win over both a near-target employee (156h/160h)
    and an at-target employee (160h/160h), even when weekly targets are omitted or equal.
    """
    target_day = "2026-11-18"
    # Case 1: 100h/160h vs 156h/160h (without precomputed effective_weekly_target_minutes)
    dto_near = SolverInputDTO(
        start_date=target_day,
        end_date=target_day,
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="15:30")],
        roles=[SolverRoleItem(id=10, name="Kelner")],
        employees=[
            SolverEmployeeItem(
                id="emp-near",
                full_name="Blisko Celu",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=156.0,
            ),
            SolverEmployeeItem(
                id="emp-under",
                full_name="Pod Celem",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=100.0,
            ),
        ],
        requirements=[
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=10, min_count=1)
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-near", date=target_day, shift_def_id=1, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="emp-under", date=target_day, shift_def_id=1, status="AVAILABLE"),
        ],
    )
    res_near = SolverService.solve(dto_near)
    assert res_near.status == "success"
    assert res_near.count == 1
    assert res_near.schedules[0].user_id == "emp-under"

    # Case 2: 100h/160h vs 160h/160h even with equal explicit effective_weekly_target_minutes
    dto_at = SolverInputDTO(
        start_date=target_day,
        end_date=target_day,
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="15:30")],
        roles=[SolverRoleItem(id=10, name="Kelner")],
        employees=[
            SolverEmployeeItem(
                id="emp-at",
                full_name="Na Celu",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=160.0,
                effective_weekly_target_hours=40.0,
                effective_weekly_target_minutes=2400,
            ),
            SolverEmployeeItem(
                id="emp-under",
                full_name="Pod Celem",
                role_ids=[10],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=100.0,
                effective_weekly_target_hours=40.0,
                effective_weekly_target_minutes=2400,
            ),
        ],
        requirements=[
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=10, min_count=1)
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-at", date=target_day, shift_def_id=1, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="emp-under", date=target_day, shift_def_id=1, status="AVAILABLE"),
        ],
    )
    res_at = SolverService.solve(dto_at)
    assert res_at.status == "success"
    assert res_at.count == 1
    assert res_at.schedules[0].user_id == "emp-under"


@pytest.mark.parametrize(
    "week_start,week_end,prev_month_days,old_ym,new_ym",
    [
        (
            date(2026, 11, 30),
            date(2026, 12, 6),
            [date(2026, 11, d) for d in range(1, 21)],  # 20 * 8h = 160h in Nov 2026
            "2026-11",
            "2026-12",
        ),
        (
            date(2026, 12, 28),
            date(2027, 1, 3),
            [date(2026, 12, d) for d in range(1, 21)],  # 20 * 8h = 160h in Dec 2026
            "2026-12",
            "2027-01",
        ),
    ],
)
def test_cross_month_week_resets_monthly_counter(
    session: Session,
    test_tenant,
    week_start: date,
    week_end: date,
    prev_month_days: list[date],
    old_ym: str,
    new_ym: str,
):
    """
    Cross-month weeks (2026-11-30..2026-12-06 and 2026-12-28..2027-01-03) must track MTD
    hours strictly per calendar month, so 160h worked in the old month does NOT leak into
    the new month's counter or cause false OVER_TARGET_WARNING on new-month shifts.
    """
    role = JobRole(tenant_id=test_tenant.id, name=f"KelnerCross_{uuid4().hex[:4]}", color_hex="#112233")
    shift = ShiftDefinition(
        tenant_id=test_tenant.id,
        name="Zmiana 8h",
        start_time=time(8, 0),
        end_time=time(16, 0),
    )
    emp_a = User(
        tenant_id=test_tenant.id,
        username=f"cross_a_{uuid4().hex[:6]}",
        password_hash=get_password_hash("Pass1234"),
        full_name="Pracownik A (pełny stary miesiąc)",
        role_system=RoleSystem.EMPLOYEE,
        target_hours_per_month=160,
        is_active=True,
    )
    emp_b = User(
        tenant_id=test_tenant.id,
        username=f"cross_b_{uuid4().hex[:6]}",
        password_hash=get_password_hash("Pass1234"),
        full_name="Pracownik B (pełny nowy miesiąc)",
        role_system=RoleSystem.EMPLOYEE,
        target_hours_per_month=160,
        is_active=True,
    )
    session.add_all([role, shift, emp_a, emp_b])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(emp_a)
    session.refresh(emp_b)

    session.add(UserJobRoleLink(user_id=emp_a.id, role_id=role.id))
    session.add(UserJobRoleLink(user_id=emp_b.id, role_id=role.id))

    # Employee A already has 160h (20 * 8h) in old_ym (outside [week_start, week_end])
    for d in prev_month_days:
        session.add(Schedule(date=d, shift_def_id=shift.id, user_id=emp_a.id, role_id=role.id, is_published=True))

    # Employee B already has 160h in new_ym AFTER week_end (e.g. Jan 4..23 / Dec 7..26)
    new_m_start = week_end + timedelta(days=1)
    for offset in range(20):
        session.add(
            Schedule(
                date=new_m_start + timedelta(days=offset),
                shift_def_id=shift.id,
                user_id=emp_b.id,
                role_id=role.id,
                is_published=True,
            )
        )

    # Requirements & availabilities across the cross-month week (1 slot per day)
    cur = week_start
    while cur <= week_end:
        session.add(StaffingRequirement(date=cur, shift_def_id=shift.id, role_id=role.id, min_count=1))
        session.add(Availability(user_id=emp_a.id, date=cur, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE))
        session.add(Availability(user_id=emp_b.id, date=cur, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE))
        cur += timedelta(days=1)
    session.commit()

    svc = SchedulerService(session, tenant_id=test_tenant.id)
    wt = svc.compute_weekly_targets(week_start, week_end)

    assert wt[emp_a.id]["monthly_hours_by_month"] == {old_ym: 160.0, new_ym: 0.0}
    assert wt[emp_b.id]["monthly_hours_by_month"] == {old_ym: 0.0, new_ym: 160.0}

    payload = svc.build_solver_job_payload(week_start, week_end, weekly_targets=wt)
    result = SolverService.solve(payload)

    assert result.status == "success"
    assert result.count == 7  # all 7 days filled

    # On old_ym days, emp_b (0h in old_ym) must be picked over emp_a (160h in old_ym).
    # On new_ym days, emp_a (0h in new_ym) must be picked over emp_b (160h in new_ym).
    for sched in result.schedules:
        if sched.date.startswith(old_ym):
            assert sched.user_id == str(emp_b.id)
        else:
            assert sched.date.startswith(new_ym)
            assert sched.user_id == str(emp_a.id)

    # Neither month exceeds 160h, so zero OVER_TARGET_WARNING decisions!
    over_warnings = [d for d in result.decisions if d.category == "OVER_TARGET_WARNING"]
    assert over_warnings == []


def test_regeneration_idempotency_no_double_mtd_counting(session: Session, test_tenant):
    """
    Regenerating the same week [start_date, end_date] multiple times with save=True must
    strictly exclude schedules inside [start_date, end_date] from MTD hours so MTD is never
    double-counted.
    """
    role = JobRole(tenant_id=test_tenant.id, name=f"KucharzIdem_{uuid4().hex[:4]}", color_hex="#334455")
    shift = ShiftDefinition(
        tenant_id=test_tenant.id,
        name="Zmiana 8h",
        start_time=time(9, 0),
        end_time=time(17, 0),
    )
    emp = User(
        tenant_id=test_tenant.id,
        username=f"idem_{uuid4().hex[:6]}",
        password_hash=get_password_hash("Pass1234"),
        full_name="Jan Idempotentny",
        role_system=RoleSystem.EMPLOYEE,
        target_hours_per_month=160,
        is_active=True,
    )
    session.add_all([role, shift, emp])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(emp)

    session.add(UserJobRoleLink(user_id=emp.id, role_id=role.id))

    # 80h (10 shifts * 8h) already scheduled in Nov 1..10 (outside target week Nov 16..22)
    for d in range(1, 11):
        session.add(
            Schedule(
                date=date(2026, 11, d),
                shift_def_id=shift.id,
                user_id=emp.id,
                role_id=role.id,
                is_published=True,
            )
        )

    week_start = date(2026, 11, 16)
    week_end = date(2026, 11, 22)
    for offset in range(5):  # Mon-Fri
        d = week_start + timedelta(days=offset)
        session.add(StaffingRequirement(date=d, shift_def_id=shift.id, role_id=role.id, min_count=1))
        session.add(Availability(user_id=emp.id, date=d, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE))
    session.commit()

    svc = SchedulerService(session, tenant_id=test_tenant.id)

    res1 = svc.solve_schedule(week_start, week_end, save=True)
    wt_after_1 = svc.compute_weekly_targets(week_start, week_end)

    res2 = svc.solve_schedule(week_start, week_end, save=True)
    wt_after_2 = svc.compute_weekly_targets(week_start, week_end)

    res3 = svc.solve_schedule(week_start, week_end, save=True)
    wt_after_3 = svc.compute_weekly_targets(week_start, week_end)

    assert res1["count"] == res2["count"] == res3["count"] == 5
    for wt in (wt_after_1, wt_after_2, wt_after_3):
        assert wt[emp.id]["worked_or_scheduled_hours"] == 80.0
        assert wt[emp.id]["monthly_hours_by_month"] == {"2026-11": 80.0}
        assert wt[emp.id]["remaining_monthly_target"] == 80.0


def test_multi_role_bottleneck_resolution():
    """
    Employee A (158h/160h, roles=[Barman, Kelner]) and Employee B (100h/160h, roles=[Kelner]).
    When 1 Barman and 1 Kelner are needed on the same shift, A must fill Barman (even with slight
    overtime) and B must fill Kelner for 100% coverage.
    """
    target_day = "2026-11-18"
    input_dto = SolverInputDTO(
        start_date=target_day,
        end_date=target_day,
        shifts=[SolverShiftItem(id=1, name="Wieczorna", start_time="14:00", end_time="22:00")],
        roles=[
            SolverRoleItem(id=1, name="Barman"),
            SolverRoleItem(id=2, name="Kelner"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-multi",
                full_name="Alex Dwurolowy",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=158.0,
                monthly_hours_by_month={"2026-11": 158.0},
            ),
            SolverEmployeeItem(
                id="emp-kelner",
                full_name="Beata Kelnerka",
                role_ids=[2],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=100.0,
                monthly_hours_by_month={"2026-11": 100.0},
            ),
        ],
        requirements=[
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=1, min_count=1),
            SolverRequirementItem(date=target_day, shift_def_id=1, role_id=2, min_count=1),
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-multi", date=target_day, shift_def_id=1, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="emp-kelner", date=target_day, shift_def_id=1, status="AVAILABLE"),
        ],
    )

    result = SolverService.solve(input_dto)

    assert result.status == "success"
    assert result.count == 2
    by_role = {s.role_id: s.user_id for s in result.schedules}
    assert by_role[1] == "emp-multi"
    assert by_role[2] == "emp-kelner"


def test_hard_constraints_never_violated_despite_soft_overtime():
    """
    Even though slot filling dominates soft overtime penalties, hard constraints C1 (no overlapping
    shifts), C2 (UNAVAILABLE, UNKNOWN, approved leave_days), and C3 (role match & min_count)
    must NEVER be violated.
    """
    d1 = "2026-11-18"
    d2 = "2026-11-19"
    d3 = "2026-11-20"
    input_dto = SolverInputDTO(
        start_date=d1,
        end_date=d3,
        shifts=[
            SolverShiftItem(id=1, name="Ranna", start_time="08:00", end_time="16:00"),
            SolverShiftItem(id=2, name="Nakładająca", start_time="12:00", end_time="20:00"),
        ],
        roles=[
            SolverRoleItem(id=10, name="Kucharz"),
            SolverRoleItem(id=20, name="Barman"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-1",
                full_name="Piotr Twardy",
                role_ids=[10],  # lacks role 20 (Barman)
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=100.0,
            )
        ],
        requirements=[
            # d1: both overlapping shifts for role 10 -> at most 1 can be assigned (C1)
            SolverRequirementItem(date=d1, shift_def_id=1, role_id=10, min_count=1),
            SolverRequirementItem(date=d1, shift_def_id=2, role_id=10, min_count=1),
            # d1: Barman required, emp-1 lacks role 20 -> 0 assigned (C3)
            SolverRequirementItem(date=d1, shift_def_id=1, role_id=20, min_count=1),
            # d2: emp-1 is UNAVAILABLE -> 0 assigned (C2)
            SolverRequirementItem(date=d2, shift_def_id=1, role_id=10, min_count=1),
            # d3: emp-1 has APPROVED leave -> 0 assigned despite PREFERRED (C2)
            SolverRequirementItem(date=d3, shift_def_id=1, role_id=10, min_count=1),
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-1", date=d1, shift_def_id=1, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="emp-1", date=d1, shift_def_id=2, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="emp-1", date=d2, shift_def_id=1, status="UNAVAILABLE"),
            SolverAvailabilityItem(user_id="emp-1", date=d3, shift_def_id=1, status="PREFERRED"),
        ],
        leave_days=[
            SolverLeaveDayItem(user_id="emp-1", date=d3),
        ],
    )

    result = SolverService.solve(input_dto)

    assert result.status == "success"
    assert result.count == 1
    assert result.schedules[0].date == d1
    assert result.schedules[0].role_id == 10
    assert result.schedules[0].user_id == "emp-1"


def test_role_rotation_balanced_distribution_and_low_streaks():
    """
    2 employees both with roles [Kasjer, Barista] over 10 consecutive days with 1 Kasjer + 1 Barista
    per day -> each gets exactly 5x Kasjer and 5x Barista, with minimal consecutive same-role repeats.
    """
    start = date(2026, 11, 2)
    days = [start + timedelta(days=i) for i in range(10)]
    reqs = []
    avails = []
    for d in days:
        d_iso = d.isoformat()
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=1))
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=2, min_count=1))
        for uid in ("emp-a", "emp-b"):
            avails.append(
                SolverAvailabilityItem(user_id=uid, date=d_iso, shift_def_id=1, status="AVAILABLE")
            )

    input_dto = SolverInputDTO(
        start_date=days[0].isoformat(),
        end_date=days[-1].isoformat(),
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="16:00")],
        roles=[
            SolverRoleItem(id=1, name="Kasjer"),
            SolverRoleItem(id=2, name="Barista"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-a",
                full_name="Anna A",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=80.0,
                effective_weekly_target_minutes=4800,
            ),
            SolverEmployeeItem(
                id="emp-b",
                full_name="Bartek B",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=80.0,
                effective_weekly_target_minutes=4800,
            ),
        ],
        requirements=reqs,
        availabilities=avails,
    )

    result = SolverService.solve(input_dto)
    assert result.status == "success"
    assert result.count == 20

    for uid in ("emp-a", "emp-b"):
        emp_scheds = sorted([s for s in result.schedules if s.user_id == uid], key=lambda s: s.date)
        kasjer_cnt = sum(1 for s in emp_scheds if s.role_id == 1)
        barista_cnt = sum(1 for s in emp_scheds if s.role_id == 2)
        assert kasjer_cnt == 5
        assert barista_cnt == 5
        consecutive_repeats = sum(
            1 for i in range(len(emp_scheds) - 1) if emp_scheds[i].role_id == emp_scheds[i + 1].role_id
        )
        assert consecutive_repeats <= 1

    summaries_by_id = {es["user_id"]: es for es in result.solver_explanation.employee_summaries}
    assert summaries_by_id["emp-a"]["assigned_roles_count"] == {"Kasjer": 5, "Barista": 5}
    assert summaries_by_id["emp-b"]["assigned_roles_count"] == {"Kasjer": 5, "Barista": 5}


def test_role_rotation_mtd_memory_kateryna_scenario():
    """
    Employee A already has 8x Kasjer, 0x Barista, 0x Sala MTD.
    Employee B already has 0x Kasjer, 4x Barista, 4x Sala MTD.
    In the next week A should mostly get Barista/Sala and B should mostly get Kasjer.
    """
    start = date(2026, 11, 16)
    days = [start + timedelta(days=i) for i in range(6)]
    reqs = []
    avails = []
    for d in days:
        d_iso = d.isoformat()
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=1))
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=2, min_count=1))
        for uid in ("emp-a", "emp-b"):
            avails.append(
                SolverAvailabilityItem(user_id=uid, date=d_iso, shift_def_id=1, status="AVAILABLE")
            )

    input_dto = SolverInputDTO(
        start_date=days[0].isoformat(),
        end_date=days[-1].isoformat(),
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="16:00")],
        roles=[
            SolverRoleItem(id=1, name="Kasjer"),
            SolverRoleItem(id=2, name="Barista"),
            SolverRoleItem(id=3, name="Sala"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-a",
                full_name="Kateryna A",
                role_ids=[1, 2, 3],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=64.0,
                effective_weekly_target_hours=48.0,
                effective_weekly_target_minutes=2880,
                monthly_hours_by_month={"2026-11": 64.0},
                monthly_role_counts_by_month={"2026-11": {1: 8, 2: 0, 3: 0}},
            ),
            SolverEmployeeItem(
                id="emp-b",
                full_name="Beata B",
                role_ids=[1, 2, 3],
                target_hours_per_month=160.0,
                worked_or_scheduled_hours=64.0,
                effective_weekly_target_hours=48.0,
                effective_weekly_target_minutes=2880,
                monthly_hours_by_month={"2026-11": 64.0},
                monthly_role_counts_by_month={"2026-11": {1: 0, 2: 4, 3: 4}},
            ),
        ],
        requirements=reqs,
        availabilities=avails,
    )

    # Also add Sala demand on half the days so A can rotate across Barista and Sala
    for idx in range(0, len(days), 2):
        reqs[idx * 2 + 1] = SolverRequirementItem(
            date=days[idx].isoformat(), shift_def_id=1, role_id=3, min_count=1
        )

    result = SolverService.solve(input_dto)
    assert result.status == "success"
    assert result.count == 12

    a_scheds = [s for s in result.schedules if s.user_id == "emp-a"]
    b_scheds = [s for s in result.schedules if s.user_id == "emp-b"]
    a_kasjer = sum(1 for s in a_scheds if s.role_id == 1)
    a_other = sum(1 for s in a_scheds if s.role_id in (2, 3))
    b_kasjer = sum(1 for s in b_scheds if s.role_id == 1)

    assert a_other >= 4
    assert a_kasjer <= 2
    assert b_kasjer >= 4


def test_role_rotation_chi_square_fairness_ft_vs_pt_unequal_demand():
    """
    Anti-regression test for normalized Chi-square vs raw sum(c^2):
    3:1 demand ratio (Kasjer:Barista), FT (160h target) vs PT (40h target), both [Kasjer, Barista].
    PT must NOT be dumped 100% on Kasjer — PT should receive Barista shifts proportionally.
    """
    start = date(2026, 11, 2)
    days = [start + timedelta(days=i) for i in range(12)]
    reqs = []
    avails = []
    for d in days:
        d_iso = d.isoformat()
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=3))
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=2, min_count=1))
        for uid in ("ft-1", "ft-2", "ft-3", "pt-1", "pt-2"):
            avails.append(
                SolverAvailabilityItem(user_id=uid, date=d_iso, shift_def_id=1, status="AVAILABLE")
            )

    input_dto = SolverInputDTO(
        start_date=days[0].isoformat(),
        end_date=days[-1].isoformat(),
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="16:00")],
        roles=[
            SolverRoleItem(id=1, name="Kasjer"),
            SolverRoleItem(id=2, name="Barista"),
        ],
        employees=[
            SolverEmployeeItem(
                id="ft-1",
                full_name="FT 1",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=80.0,
                effective_weekly_target_minutes=4800,
            ),
            SolverEmployeeItem(
                id="ft-2",
                full_name="FT 2",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=80.0,
                effective_weekly_target_minutes=4800,
            ),
            SolverEmployeeItem(
                id="ft-3",
                full_name="FT 3",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=80.0,
                effective_weekly_target_minutes=4800,
            ),
            SolverEmployeeItem(
                id="pt-1",
                full_name="PT 1",
                role_ids=[1, 2],
                target_hours_per_month=40.0,
                effective_weekly_target_hours=40.0,
                effective_weekly_target_minutes=2400,
            ),
            SolverEmployeeItem(
                id="pt-2",
                full_name="PT 2",
                role_ids=[1, 2],
                target_hours_per_month=40.0,
                effective_weekly_target_hours=40.0,
                effective_weekly_target_minutes=2400,
            ),
        ],
        requirements=reqs,
        availabilities=avails,
    )

    result = SolverService.solve(input_dto)
    assert result.status == "success"
    assert result.count == 48
    for pt_id in ("pt-1", "pt-2"):
        pt_scheds = [s for s in result.schedules if s.user_id == pt_id]
        assert len(pt_scheds) >= 2
        pt_barista = sum(1 for s in pt_scheds if s.role_id == 2)
        pt_kasjer = sum(1 for s in pt_scheds if s.role_id == 1)
        assert pt_barista >= 1
        assert pt_kasjer >= 1


def test_role_rotation_cross_shift_separate_roles():
    """
    Morning shift requires ONLY Kasjer; afternoon shift requires ONLY Barista.
    Phase 1 global Chi-square rotates both employees across morning/Kasjer and afternoon/Barista
    (which role-only post-processing alone could never do).
    """
    start = date(2026, 11, 2)
    days = [start + timedelta(days=i) for i in range(6)]
    reqs = []
    avails = []
    for d in days:
        d_iso = d.isoformat()
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=1))
        reqs.append(SolverRequirementItem(date=d_iso, shift_def_id=2, role_id=2, min_count=1))
        for uid in ("emp-a", "emp-b"):
            avails.append(
                SolverAvailabilityItem(user_id=uid, date=d_iso, shift_def_id=1, status="AVAILABLE")
            )
            avails.append(
                SolverAvailabilityItem(user_id=uid, date=d_iso, shift_def_id=2, status="AVAILABLE")
            )

    input_dto = SolverInputDTO(
        start_date=days[0].isoformat(),
        end_date=days[-1].isoformat(),
        shifts=[
            SolverShiftItem(id=1, name="Ranna", start_time="08:00", end_time="15:00"),
            SolverShiftItem(id=2, name="Popołudniowa", start_time="15:00", end_time="22:00"),
        ],
        roles=[
            SolverRoleItem(id=1, name="Kasjer"),
            SolverRoleItem(id=2, name="Barista"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-a",
                full_name="Anna",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=42.0,
                effective_weekly_target_minutes=2520,
                prefer_longer_shifts=True,
            ),
            SolverEmployeeItem(
                id="emp-b",
                full_name="Bartek",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                effective_weekly_target_hours=42.0,
                effective_weekly_target_minutes=2520,
                prefer_longer_shifts=True,
            ),
        ],
        requirements=reqs,
        availabilities=avails,
    )

    result = SolverService.solve(input_dto)
    assert result.status == "success"
    assert result.count == 12
    for uid in ("emp-a", "emp-b"):
        emp_scheds = [s for s in result.schedules if s.user_id == uid]
        assert sum(1 for s in emp_scheds if s.role_id == 1) >= 2
        assert sum(1 for s in emp_scheds if s.role_id == 2) >= 2


def test_role_rotation_week_boundary_prev_and_next_day_roles():
    """
    On a 1-day tie, previous_day_role_ids=[1] pushes employee A away from role 1 (gets role 2),
    and symmetrically next_day_role_ids=[2] pushes employee A away from role 2 (gets role 1).
    """
    d_iso = "2026-11-16"
    for prev_roles, next_roles, expected_a_role in [
        ([1], [], 2),
        ([], [2], 1),
    ]:
        input_dto = SolverInputDTO(
            start_date=d_iso,
            end_date=d_iso,
            shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="16:00")],
            roles=[
                SolverRoleItem(id=1, name="Kasjer"),
                SolverRoleItem(id=2, name="Barista"),
            ],
            employees=[
                SolverEmployeeItem(
                    id="emp-a",
                    full_name="Anna",
                    role_ids=[1, 2],
                    target_hours_per_month=160.0,
                    previous_day_role_ids=prev_roles,
                    next_day_role_ids=next_roles,
                ),
                SolverEmployeeItem(
                    id="emp-b",
                    full_name="Bartek",
                    role_ids=[1, 2],
                    target_hours_per_month=160.0,
                ),
            ],
            requirements=[
                SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=2, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="emp-a", date=d_iso, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="emp-b", date=d_iso, shift_def_id=1, status="AVAILABLE"),
            ],
        )

        result = SolverService.solve(input_dto)
        assert result.status == "success"
        assert result.count == 2
        a_assign = next(s for s in result.schedules if s.user_id == "emp-a")
        assert a_assign.role_id == expected_a_role


def test_role_rotation_priority_hierarchy_and_disable_flags():
    """
    1. Role rotation must never leave slots empty or override PREFERRED over AVAILABLE.
    2. Setting role_balance_weight=0 and consecutive_same_role_penalty=0 skips extra phases cleanly.
    """
    d_iso = "2026-11-16"
    # Preferred shift must win even if employee already has many shifts in that role MTD
    input_pref = SolverInputDTO(
        start_date=d_iso,
        end_date=d_iso,
        shifts=[SolverShiftItem(id=1, name="Dzienna", start_time="08:00", end_time="16:00")],
        roles=[
            SolverRoleItem(id=1, name="Kasjer"),
            SolverRoleItem(id=2, name="Barista"),
        ],
        employees=[
            SolverEmployeeItem(
                id="emp-pref",
                full_name="Preferowany",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                monthly_hours_by_month={"2026-11": 80.0},
                monthly_role_counts_by_month={"2026-11": {1: 10, 2: 0}},
            ),
            SolverEmployeeItem(
                id="emp-avail",
                full_name="Dostępny",
                role_ids=[1, 2],
                target_hours_per_month=160.0,
                monthly_hours_by_month={"2026-11": 80.0},
                monthly_role_counts_by_month={"2026-11": {1: 0, 2: 10}},
            ),
        ],
        requirements=[
            SolverRequirementItem(date=d_iso, shift_def_id=1, role_id=1, min_count=1),
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="emp-pref", date=d_iso, shift_def_id=1, status="PREFERRED"),
            SolverAvailabilityItem(user_id="emp-avail", date=d_iso, shift_def_id=1, status="AVAILABLE"),
        ],
    )
    res_pref = SolverService.solve(input_pref)
    assert res_pref.status == "success"
    assert res_pref.count == 1
    assert res_pref.schedules[0].user_id == "emp-pref"

    # Disabled rotation flags run cleanly via single-pass fallback
    input_disabled = input_pref.model_copy(
        update={"weights": SolverWeightsDTO(role_balance_weight=0, consecutive_same_role_penalty=0)}
    )
    res_disabled = SolverService.solve(input_disabled)
    assert res_disabled.status == "success"
    assert res_disabled.count == 1


def test_role_rotation_db_payload_json_roundtrip_and_idempotency(session: Session, test_tenant):
    """
    End-to-end DB -> build_solver_job_payload -> model_dump_json -> solve_from_payload:
    - Populates monthly_role_counts_by_month, previous_day_role_ids, next_day_role_ids.
    - Excludes [start_date, end_date] from MTD role counts across regenerations (idempotent).
    - Exposes assigned_roles_count in employee_summaries.
    """
    r_kasjer = JobRole(name="Kasjer", color_hex="#111111", tenant_id=test_tenant.id)
    r_barista = JobRole(name="Barista", color_hex="#222222", tenant_id=test_tenant.id)
    shift = ShiftDefinition(
        name="Dzienna",
        start_time=time(8, 0),
        end_time=time(16, 0),
        tenant_id=test_tenant.id,
    )
    emp = User(
        username=f"rot_{uuid4().hex[:6]}",
        password_hash=get_password_hash("Test1234!"),
        full_name="Rotacja Test",
        role_system=RoleSystem.EMPLOYEE,
        target_hours_per_month=160,
        tenant_id=test_tenant.id,
    )
    session.add_all([r_kasjer, r_barista, shift, emp])
    session.flush()
    session.add_all([
        UserJobRoleLink(user_id=emp.id, role_id=r_kasjer.id),
        UserJobRoleLink(user_id=emp.id, role_id=r_barista.id),
    ])
    session.flush()

    week_start = date(2026, 11, 16)
    week_end = date(2026, 11, 22)

    # Prior MTD schedules in November + boundary days (prev=Nov 15, next=Nov 23)
    session.add_all([
        Schedule(date=date(2026, 11, 2), shift_def_id=shift.id, user_id=emp.id, role_id=r_kasjer.id, is_published=True),
        Schedule(date=date(2026, 11, 3), shift_def_id=shift.id, user_id=emp.id, role_id=r_kasjer.id, is_published=True),
        Schedule(date=date(2026, 11, 15), shift_def_id=shift.id, user_id=emp.id, role_id=r_kasjer.id, is_published=True),
        Schedule(date=date(2026, 11, 23), shift_def_id=shift.id, user_id=emp.id, role_id=r_barista.id, is_published=True),
    ])
    # Existing schedule INSIDE [week_start, week_end] must be excluded from MTD role counts
    session.add(
        Schedule(date=date(2026, 11, 17), shift_def_id=shift.id, user_id=emp.id, role_id=r_kasjer.id, is_published=False)
    )
    session.add(StaffingRequirement(date=week_start, shift_def_id=shift.id, role_id=r_kasjer.id, min_count=1))
    session.add(StaffingRequirement(date=week_start, shift_def_id=shift.id, role_id=r_barista.id, min_count=1))
    session.add(Availability(user_id=emp.id, date=week_start, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE))
    session.commit()

    svc = SchedulerService(session, tenant_id=test_tenant.id)
    payload_dto = svc.build_solver_job_payload(week_start, week_end, save=False)
    emp_dto = next(e for e in payload_dto.employees if e.id == str(emp.id))

    assert emp_dto.monthly_role_counts_by_month["2026-11"] == {r_kasjer.id: 3, r_barista.id: 1}
    assert emp_dto.previous_day_role_ids == [r_kasjer.id]
    assert emp_dto.next_day_role_ids == [r_barista.id]

    # Full JSON round-trip (as sent through RabbitMQ)
    raw_json = payload_dto.model_dump_json()
    raw_result = solve_from_payload(raw_json)
    assert raw_result["status"] == "success"
    assert raw_result["count"] == 1
    assert raw_result["schedules"][0]["role_id"] == r_barista.id

    emp_summary = next(
        es for es in raw_result["solver_explanation"]["employee_summaries"] if es["user_id"] == str(emp.id)
    )
    assert emp_summary["assigned_roles_count"] == {"Barista": 1}

    # Re-building payload after save=True keeps MTD role counts strictly idempotent
    svc.solve_schedule(week_start, week_end, save=True)
    payload_after = svc.build_solver_job_payload(week_start, week_end, save=False)
    emp_dto_after = next(e for e in payload_after.employees if e.id == str(emp.id))
    assert emp_dto_after.monthly_role_counts_by_month["2026-11"] == {r_kasjer.id: 3, r_barista.id: 1}


def test_allow_longer_shifts_is_permission_not_preference():
    from app.contracts.wfm import (
        SolverAvailabilityItem,
        SolverEmployeeItem,
        SolverInputDTO,
        SolverRequirementItem,
        SolverRoleItem,
        SolverShiftItem,
    )
    from app.services.solver import solve_to_dto

    day_iso = "2026-12-07"
    shifts = [
        SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="14:00"),
        SolverShiftItem(id=2, name="Wieczor", start_time="14:00", end_time="20:00"),
    ]
    roles = [SolverRoleItem(id=1, name="Kelner")]
    requirements = [
        SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
    ]

    # Case 1a: 1 employee WITHOUT permission -> capped at longest single shift (6h -> 1 shift)
    emp_no_perm = SolverEmployeeItem(id="emp_1", full_name="No Perm", role_ids=[1], prefer_longer_shifts=False)
    avails_1 = [
        SolverAvailabilityItem(user_id="emp_1", date=day_iso, shift_def_id=s.id, status="AVAILABLE")
        for s in shifts
    ]
    res_capped = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[emp_no_perm],
            requirements=requirements,
            availabilities=avails_1,
        )
    )
    assert res_capped.status == "success"
    assert len([a for a in res_capped.schedules if a.user_id == "emp_1"]) == 1

    # Case 1b: 1 employee WITH permission -> allowed to work 2 shifts (12h > 6h)
    emp_with_perm = SolverEmployeeItem(id="emp_1", full_name="With Perm", role_ids=[1], prefer_longer_shifts=True)
    res_allowed = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[emp_with_perm],
            requirements=requirements,
            availabilities=avails_1,
        )
    )
    assert res_allowed.status == "success"
    assert len([a for a in res_allowed.schedules if a.user_id == "emp_1"]) == 2

    # Case 2: 2 identical employees BOTH with permission -> solver splits 1+1 (permission, NOT preference)
    employees_2 = [
        SolverEmployeeItem(id="emp_a", full_name="Emp A", role_ids=[1], prefer_longer_shifts=True),
        SolverEmployeeItem(id="emp_b", full_name="Emp B", role_ids=[1], prefer_longer_shifts=True),
    ]
    avails_2 = [
        SolverAvailabilityItem(user_id=e.id, date=day_iso, shift_def_id=s.id, status="AVAILABLE")
        for e in employees_2
        for s in shifts
    ]
    res_split = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=employees_2,
            requirements=requirements,
            availabilities=avails_2,
        )
    )
    assert res_split.status == "success"
    counts = {}
    for a in res_split.schedules:
        counts[a.user_id] = counts.get(a.user_id, 0) + 1
    assert counts.get("emp_a") == 1
    assert counts.get("emp_b") == 1


def test_prefer_role_order_overrides_50_50_when_enabled():
    from app.contracts.wfm import (
        SolverAvailabilityItem,
        SolverEmployeeItem,
        SolverInputDTO,
        SolverRequirementItem,
        SolverRoleItem,
        SolverShiftItem,
    )
    from app.services.solver import solve_to_dto

    days = [f"2026-12-{7 + i:02d}" for i in range(6)]
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [SolverRoleItem(id=1, name="Kelner"), SolverRoleItem(id=2, name="Kucharz")]
    reqs = [
        SolverRequirementItem(date=d, shift_def_id=1, role_id=r.id, min_count=1)
        for d in days
        for r in roles
    ]

    # Case 1: prefer_role_order=True -> emp_a prefers Kucharz (2) > Kelner (1)
    emps_pref = [
        SolverEmployeeItem(
            id="emp_a",
            full_name="Anna",
            role_ids=[1, 2],
            prefer_role_order=True,
            preferred_role_ids=[2, 1],
        ),
        SolverEmployeeItem(
            id="emp_b",
            full_name="Bartek",
            role_ids=[1, 2],
            prefer_role_order=False,
        ),
    ]
    avails = [
        SolverAvailabilityItem(user_id=e.id, date=d, shift_def_id=1, status="AVAILABLE")
        for e in emps_pref
        for d in days
    ]
    res_pref = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles,
            employees=emps_pref,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_pref.status == "success"
    emp_a_roles = [a.role_id for a in res_pref.schedules if a.user_id == "emp_a"]
    assert emp_a_roles.count(2) >= 4  # Kucharz clearly prioritized for emp_a over 50/50
    assert emp_a_roles.count(2) > emp_a_roles.count(1)

    # Case 2: prefer_role_order=False -> both get balanced 50/50 rotation
    emps_bal = [
        SolverEmployeeItem(id="emp_a", full_name="Anna", role_ids=[1, 2], prefer_role_order=False),
        SolverEmployeeItem(id="emp_b", full_name="Bartek", role_ids=[1, 2], prefer_role_order=False),
    ]
    res_bal = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles,
            employees=emps_bal,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_bal.status == "success"
    emp_a_bal_roles = [a.role_id for a in res_bal.schedules if a.user_id == "emp_a"]
    assert emp_a_bal_roles.count(1) == 3
    assert emp_a_bal_roles.count(2) == 3
