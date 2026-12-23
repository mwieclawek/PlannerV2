from datetime import date, time, timedelta
from uuid import uuid4

from sqlmodel import Session

from app.auth_utils import get_password_hash
from app.contracts.wfm import (
    SolverAvailabilityItem,
    SolverEmployeeItem,
    SolverInputDTO,
    SolverRequirementItem,
    SolverRoleItem,
    SolverShiftItem,
    SolverWeightsDTO,
)
from app.models import (
    Availability,
    AvailabilityStatus,
    JobRole,
    LeaveRequest,
    LeaveStatus,
    RecurringAvailability,
    RestaurantConfig,
    RoleSystem,
    ShiftDefinition,
    StaffingRequirement,
    User,
    UserJobRoleLink,
    UserPreferences,
)
from app.services.scheduler_service import SchedulerService
from app.services.solver import SolverService, solve_from_payload, solve_to_dto


# ---------------------------------------------------------------------------
# Group A: allow_longer_shifts (prefer_longer_shifts) Permission & Daily Cap
# ---------------------------------------------------------------------------


def test_two_short_shifts_within_longest_single_shift_allowed_without_permission():
    day_iso = "2026-12-07"
    shifts = [
        SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="12:00"),
        SolverShiftItem(id=2, name="Popoludnie", start_time="12:00", end_time="16:00"),
        SolverShiftItem(id=3, name="Calodniowa", start_time="08:00", end_time="16:00"),
    ]
    roles = [SolverRoleItem(id=1, name="Kelner")]
    emp = SolverEmployeeItem(id="e1", full_name="Solo", role_ids=[1], prefer_longer_shifts=False)
    reqs = [
        SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
    ]
    avails = [
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[emp],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    # 4h + 4h = 8h == max_single_shift_minutes (480 min) -> allowed even with prefer_longer_shifts=False
    assert sorted(s.shift_def_id for s in res.schedules) == [1, 2]
    assert res.solver_explanation.coverage_pct == 100.0


def test_daily_cap_exceeded_by_one_minute_hard_blocked_without_permission():
    day_iso = "2026-12-07"
    shifts = [
        SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="12:00"),      # 240 min
        SolverShiftItem(id=2, name="Popoludnie", start_time="12:00", end_time="16:01"),  # 241 min -> sum 481 > 480
        SolverShiftItem(id=3, name="Calodniowa", start_time="08:00", end_time="16:00"),  # 480 min (max single shift)
    ]
    roles = [SolverRoleItem(id=1, name="Kelner")]
    reqs = [
        SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
    ]
    avails = [
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
    ]

    res_blocked = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[SolverEmployeeItem(id="e1", full_name="NoPerm", role_ids=[1], prefer_longer_shifts=False)],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_blocked.status == "success"
    assert res_blocked.count == 1
    assert res_blocked.solver_explanation.coverage_pct == 50.0
    assert any(isinstance(w, dict) and w.get("missing") == 1 for w in res_blocked.warnings)

    res_allowed = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[SolverEmployeeItem(id="e1", full_name="WithPerm", role_ids=[1], prefer_longer_shifts=True)],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_allowed.status == "success"
    assert sorted(s.shift_def_id for s in res_allowed.schedules) == [1, 2]
    assert res_allowed.solver_explanation.coverage_pct == 100.0


def test_midnight_crossing_shift_duration_respects_daily_cap():
    day_iso = "2026-12-07"
    shifts = [
        SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="12:00"),  # 4h
        SolverShiftItem(id=2, name="Noc", start_time="20:00", end_time="04:00"),   # 8h (max single shift)
    ]
    roles = [SolverRoleItem(id=1, name="Barman")]
    reqs = [
        SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
    ]
    avails = [
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
        SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
    ]

    res_no = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[SolverEmployeeItem(id="e1", full_name="A", role_ids=[1], prefer_longer_shifts=False)],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_no.status == "success"
    assert res_no.count == 1

    res_yes = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=[SolverEmployeeItem(id="e1", full_name="A", role_ids=[1], prefer_longer_shifts=True)],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res_yes.status == "success"
    assert res_yes.count == 2


def test_mixed_team_permission_assigns_double_only_to_permitted_employee():
    day_iso = "2026-12-07"
    shifts = [
        SolverShiftItem(id=1, name="S1", start_time="06:00", end_time="10:00"),
        SolverShiftItem(id=2, name="S2", start_time="10:00", end_time="14:00"),
        SolverShiftItem(id=3, name="S3", start_time="14:00", end_time="18:00"),
    ]
    roles = [SolverRoleItem(id=1, name="Barista")]
    emps = [
        SolverEmployeeItem(id="no_perm", full_name="NoPerm", role_ids=[1], prefer_longer_shifts=False),
        SolverEmployeeItem(id="with_perm", full_name="WithPerm", role_ids=[1], prefer_longer_shifts=True),
    ]
    reqs = [SolverRequirementItem(date=day_iso, shift_def_id=s.id, role_id=1, min_count=1) for s in shifts]
    avails = [
        SolverAvailabilityItem(user_id=e.id, date=day_iso, shift_def_id=s.id, status="AVAILABLE")
        for e in emps
        for s in shifts
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=shifts,
            roles=roles,
            employees=emps,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    assert res.count == 3
    no_perm_count = sum(1 for a in res.schedules if a.user_id == "no_perm")
    with_perm_count = sum(1 for a in res.schedules if a.user_id == "with_perm")
    assert no_perm_count == 1
    assert with_perm_count == 2


def test_permission_still_enforces_overlap_hard_block_and_clopening_rest():
    day_iso = "2026-12-07"
    roles = [SolverRoleItem(id=1, name="Kelner")]
    emp = SolverEmployeeItem(id="e1", full_name="Permitted", role_ids=[1], prefer_longer_shifts=True)

    # Part 1: 60 min overlap (> 30 min) -> hard-blocked
    res_ov = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=[
                SolverShiftItem(id=1, name="S1", start_time="08:00", end_time="16:00"),
                SolverShiftItem(id=2, name="S2", start_time="15:00", end_time="23:00"),
            ],
            roles=roles,
            employees=[emp],
            requirements=[
                SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
            ],
        )
    )
    assert res_ov.status == "success"
    assert res_ov.count == 1

    # Part 2: Enveloped short shift (20 min <= 30 min, but completely inside S1) -> hard-blocked
    res_env = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=[
                SolverShiftItem(id=1, name="S1", start_time="08:00", end_time="16:00"),
                SolverShiftItem(id=2, name="Short", start_time="10:00", end_time="10:20"),
            ],
            roles=roles,
            employees=[emp],
            requirements=[
                SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
            ],
        )
    )
    assert res_env.status == "success"
    assert res_env.count == 1

    # Part 3: Exact 30 min overlap (not enveloped) -> ALLOWED with prefer_longer_shifts=True
    res_30 = solve_to_dto(
        SolverInputDTO(
            start_date=day_iso,
            end_date=day_iso,
            shifts=[
                SolverShiftItem(id=1, name="S1", start_time="08:00", end_time="14:00"),
                SolverShiftItem(id=2, name="S2", start_time="13:30", end_time="19:30"),
            ],
            roles=roles,
            employees=[emp],
            requirements=[
                SolverRequirementItem(date=day_iso, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=day_iso, shift_def_id=2, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e1", date=day_iso, shift_def_id=2, status="AVAILABLE"),
            ],
        )
    )
    assert res_30.status == "success"
    assert res_30.count == 2

    # Part 4: 11h clopening rest still avoided when another employee is fresh
    d1, d2 = "2026-12-07", "2026-12-08"
    res_clop = solve_to_dto(
        SolverInputDTO(
            start_date=d1,
            end_date=d2,
            shifts=[
                SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00"),
                SolverShiftItem(id=2, name="Wieczor", start_time="16:00", end_time="23:59"),
            ],
            roles=roles,
            employees=[
                SolverEmployeeItem(id="e1", full_name="E1", role_ids=[1], prefer_longer_shifts=True),
                SolverEmployeeItem(id="e2", full_name="E2", role_ids=[1], prefer_longer_shifts=True),
            ],
            requirements=[
                SolverRequirementItem(date=d1, shift_def_id=2, role_id=1, min_count=1),
                SolverRequirementItem(date=d2, shift_def_id=1, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=d1, shift_def_id=2, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e1", date=d2, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e2", date=d2, shift_def_id=1, status="AVAILABLE"),
            ],
        )
    )
    assert res_clop.status == "success"
    assert res_clop.count == 2
    assert res_clop.solver_explanation.rest_violations == []
    d2_emp = next(a.user_id for a in res_clop.schedules if a.date == d2)
    assert d2_emp == "e2"


# ---------------------------------------------------------------------------
# Group B: Opt-in prefer_role_order & preferred_role_ids vs 3-Phase Rotation
# ---------------------------------------------------------------------------


def test_three_role_priority_cascade_and_fallback():
    d1, d2, d3 = "2026-12-07", "2026-12-08", "2026-12-09"
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [
        SolverRoleItem(id=1, name="Kelner"),
        SolverRoleItem(id=2, name="Barista"),
        SolverRoleItem(id=3, name="Kucharz"),
    ]
    emp = SolverEmployeeItem(
        id="e1",
        full_name="Anna",
        role_ids=[1, 2, 3],
        prefer_role_order=True,
        preferred_role_ids=[3, 1, 2],  # Kucharz > Kelner > Barista
    )
    reqs = [
        SolverRequirementItem(date=d1, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=d1, shift_def_id=1, role_id=2, min_count=1),
        SolverRequirementItem(date=d1, shift_def_id=1, role_id=3, min_count=1),
        SolverRequirementItem(date=d2, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=d2, shift_def_id=1, role_id=2, min_count=1),
        SolverRequirementItem(date=d3, shift_def_id=1, role_id=2, min_count=1),
    ]
    avails = [
        SolverAvailabilityItem(user_id="e1", date=d, shift_def_id=1, status="AVAILABLE")
        for d in (d1, d2, d3)
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=d1,
            end_date=d3,
            shifts=shifts,
            roles=roles,
            employees=[emp],
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    by_day = {a.date: a.role_id for a in res.schedules}
    assert by_day[d1] == 3  # #1 Kucharz
    assert by_day[d2] == 1  # #2 Kelner (since Kucharz not needed)
    assert by_day[d3] == 2  # #3 Barista (still covered, never left empty)


def test_partial_preferred_role_ids_and_stale_role_ids_fallback():
    days = [f"2026-12-{7 + i:02d}" for i in range(6)]
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]

    # Part 1: Partial preferred_role_ids=[2] out of [1, 2, 3]
    res_partial = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[0],
            shifts=shifts,
            roles=[
                SolverRoleItem(id=1, name="Kelner"),
                SolverRoleItem(id=2, name="Barista"),
                SolverRoleItem(id=3, name="Kucharz"),
            ],
            employees=[
                SolverEmployeeItem(
                    id="e1",
                    full_name="Partial",
                    role_ids=[1, 2, 3],
                    prefer_role_order=True,
                    preferred_role_ids=[2],
                )
            ],
            requirements=[
                SolverRequirementItem(date=days[0], shift_def_id=1, role_id=r, min_count=1)
                for r in (1, 2, 3)
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=days[0], shift_def_id=1, status="AVAILABLE")
            ],
        )
    )
    assert res_partial.status == "success"
    assert res_partial.schedules[0].role_id == 2

    # Part 2: Stale-only preferred_role_ids=[999] must NOT disable 50/50 rotation
    roles_2 = [SolverRoleItem(id=1, name="Kelner"), SolverRoleItem(id=2, name="Barista")]
    reqs_6 = [
        SolverRequirementItem(date=d, shift_def_id=1, role_id=r.id, min_count=1)
        for d in days
        for r in roles_2
    ]
    avails_6 = [
        SolverAvailabilityItem(user_id=uid, date=d, shift_def_id=1, status="AVAILABLE")
        for uid in ("e1", "e2")
        for d in days
    ]
    res_stale = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles_2,
            employees=[
                SolverEmployeeItem(
                    id="e1",
                    full_name="Stale",
                    role_ids=[1, 2],
                    prefer_role_order=True,
                    preferred_role_ids=[999],
                ),
                SolverEmployeeItem(
                    id="e2",
                    full_name="Balanced",
                    role_ids=[1, 2],
                    prefer_role_order=False,
                ),
            ],
            requirements=reqs_6,
            availabilities=avails_6,
        )
    )
    assert res_stale.status == "success"
    e1_roles = [a.role_id for a in res_stale.schedules if a.user_id == "e1"]
    assert e1_roles.count(1) == 3
    assert e1_roles.count(2) == 3

    # Part 3: Empty preferred_role_ids=[] with prefer_role_order=True falls back to 50/50 rotation
    res_empty = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles_2,
            employees=[
                SolverEmployeeItem(
                    id="e1",
                    full_name="Empty",
                    role_ids=[1, 2],
                    prefer_role_order=True,
                    preferred_role_ids=[],
                ),
                SolverEmployeeItem(
                    id="e2",
                    full_name="Balanced",
                    role_ids=[1, 2],
                    prefer_role_order=False,
                ),
            ],
            requirements=reqs_6,
            availabilities=avails_6,
        )
    )
    assert res_empty.status == "success"
    e1_empty_roles = [a.role_id for a in res_empty.schedules if a.user_id == "e1"]
    assert e1_empty_roles.count(1) == 3
    assert e1_empty_roles.count(2) == 3

    # Part 4: Single-role employee with prefer_role_order=True does not crash
    res_single = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[0],
            shifts=shifts,
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[
                SolverEmployeeItem(
                    id="e1",
                    full_name="Single",
                    role_ids=[1],
                    prefer_role_order=True,
                    preferred_role_ids=[1],
                )
            ],
            requirements=[SolverRequirementItem(date=days[0], shift_def_id=1, role_id=1, min_count=1)],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=days[0], shift_def_id=1, status="AVAILABLE")
            ],
        )
    )
    assert res_single.status == "success"
    assert res_single.count == 1


def test_prefer_role_order_false_ignores_populated_preferred_role_ids():
    days = [f"2026-12-{7 + i:02d}" for i in range(6)]
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [SolverRoleItem(id=1, name="Kelner"), SolverRoleItem(id=2, name="Kucharz")]
    emps = [
        SolverEmployeeItem(
            id="e1",
            full_name="Anna",
            role_ids=[1, 2],
            prefer_role_order=False,
            preferred_role_ids=[2, 1],  # populated, MUST be ignored
        ),
        SolverEmployeeItem(
            id="e2",
            full_name="Bartek",
            role_ids=[1, 2],
            prefer_role_order=False,
        ),
    ]
    reqs = [
        SolverRequirementItem(date=d, shift_def_id=1, role_id=r.id, min_count=1)
        for d in days
        for r in roles
    ]
    avails = [
        SolverAvailabilityItem(user_id=e.id, date=d, shift_def_id=1, status="AVAILABLE")
        for e in emps
        for d in days
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles,
            employees=emps,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    for uid in ("e1", "e2"):
        r_list = [a.role_id for a in res.schedules if a.user_id == uid]
        assert r_list.count(1) == 3
        assert r_list.count(2) == 3


def test_role_priority_never_violates_bottleneck_coverage():
    d = "2026-12-07"
    res = solve_to_dto(
        SolverInputDTO(
            start_date=d,
            end_date=d,
            shifts=[SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")],
            roles=[SolverRoleItem(id=1, name="Kelner"), SolverRoleItem(id=2, name="Kucharz")],
            employees=[
                SolverEmployeeItem(
                    id="flex",
                    full_name="Flex",
                    role_ids=[1, 2],
                    prefer_role_order=True,
                    preferred_role_ids=[1, 2],  # prefers Kelner (1)
                ),
                SolverEmployeeItem(
                    id="spec",
                    full_name="Specialist",
                    role_ids=[1],  # ONLY Kelner (1)
                ),
            ],
            requirements=[
                SolverRequirementItem(date=d, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=d, shift_def_id=1, role_id=2, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="flex", date=d, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="spec", date=d, shift_def_id=1, status="AVAILABLE"),
            ],
        )
    )
    assert res.status == "success"
    assert res.count == 2
    by_user = {a.user_id: a.role_id for a in res.schedules}
    assert by_user["spec"] == 1
    assert by_user["flex"] == 2


def test_mixed_three_employee_team_priority_rotation_and_specialist():
    days = [f"2026-12-{7 + i:02d}" for i in range(6)]
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [
        SolverRoleItem(id=1, name="Kelner"),
        SolverRoleItem(id=2, name="Barista"),
        SolverRoleItem(id=3, name="Kucharz"),
    ]
    emps = [
        SolverEmployeeItem(
            id="prio",
            full_name="Prio",
            role_ids=[1, 2, 3],
            prefer_role_order=True,
            preferred_role_ids=[3, 2, 1],
        ),
        SolverEmployeeItem(id="rot_a", full_name="RotA", role_ids=[1, 2], prefer_role_order=False),
        SolverEmployeeItem(id="rot_b", full_name="RotB", role_ids=[1, 2], prefer_role_order=False),
    ]
    reqs = [
        SolverRequirementItem(date=d, shift_def_id=1, role_id=r.id, min_count=1)
        for d in days
        for r in roles
    ]
    avails = [
        SolverAvailabilityItem(user_id=e.id, date=d, shift_def_id=1, status="AVAILABLE")
        for e in emps
        for d in days
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=days[0],
            end_date=days[-1],
            shifts=shifts,
            roles=roles,
            employees=emps,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    assert res.count == 18
    assert res.warnings == []

    prio_roles = [a.role_id for a in res.schedules if a.user_id == "prio"]
    assert prio_roles.count(3) == 6  # only one qualified for Kucharz and it's their #1
    for uid in ("rot_a", "rot_b"):
        r_list = [a.role_id for a in res.schedules if a.user_id == uid]
        assert r_list.count(1) == 3
        assert r_list.count(2) == 3


def test_role_rotation_cross_month_independent_counters():
    # Mon 2026-11-30 (Nov) .. Sun 2026-12-06 (Dec, 6 days)
    start = date(2026, 11, 30)
    days = [start + timedelta(days=i) for i in range(7)]
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [SolverRoleItem(id=1, name="Kasjer"), SolverRoleItem(id=2, name="Barista")]
    emps = [
        SolverEmployeeItem(
            id="emp_a",
            full_name="Anna",
            role_ids=[1, 2],
            monthly_role_counts_by_month={"2026-11": {1: 10, 2: 0}, "2026-12": {}},
        ),
        SolverEmployeeItem(
            id="emp_b",
            full_name="Bartek",
            role_ids=[1, 2],
            monthly_role_counts_by_month={"2026-11": {1: 0, 2: 10}, "2026-12": {}},
        ),
    ]
    reqs = [
        SolverRequirementItem(date=d.isoformat(), shift_def_id=1, role_id=r.id, min_count=1)
        for d in days
        for r in roles
    ]
    avails = [
        SolverAvailabilityItem(user_id=e.id, date=d.isoformat(), shift_def_id=1, status="AVAILABLE")
        for e in emps
        for d in days
    ]
    res = solve_to_dto(
        SolverInputDTO(
            start_date=days[0].isoformat(),
            end_date=days[-1].isoformat(),
            shifts=shifts,
            roles=roles,
            employees=emps,
            requirements=reqs,
            availabilities=avails,
        )
    )
    assert res.status == "success"
    assert res.count == 14
    # On Nov 30, Anna must compensate November skew (get role 2: Barista)
    nov_a = next(a for a in res.schedules if a.user_id == "emp_a" and a.date == "2026-11-30")
    assert nov_a.role_id == 2
    # In December (Dec 1..6 = 6 days), Anna gets independent balanced 3/3 rotation
    dec_a_roles = [a.role_id for a in res.schedules if a.user_id == "emp_a" and a.date.startswith("2026-12")]
    assert dec_a_roles.count(1) == 3
    assert dec_a_roles.count(2) == 3


# ---------------------------------------------------------------------------
# Group C: Recurring Availability Solver Fallback End-to-End (DB -> Solver)
# ---------------------------------------------------------------------------


def _make_tenant_fixture(session: Session, slug_prefix: str):
    cfg = RestaurantConfig(name=f"Resto {slug_prefix}", slug=f"{slug_prefix}-{uuid4().hex[:6]}")
    session.add(cfg)
    session.commit()
    session.refresh(cfg)

    role = JobRole(name="Kelner", color_hex="#123456", tenant_id=cfg.id)
    shift = ShiftDefinition(name="Rano", start_time=time(8, 0), end_time=time(16, 0), tenant_id=cfg.id)
    emp = User(
        username=f"emp_{slug_prefix}_{uuid4().hex[:6]}",
        email=f"{slug_prefix}_{uuid4().hex[:6]}@test.pl",
        password_hash=get_password_hash("Test1234!"),
        full_name=f"Emp {slug_prefix}",
        role_system=RoleSystem.EMPLOYEE,
        target_hours_per_month=160,
        tenant_id=cfg.id,
    )
    session.add_all([role, shift, emp])
    session.commit()
    session.refresh(role)
    session.refresh(shift)
    session.refresh(emp)
    session.add(UserJobRoleLink(user_id=emp.id, role_id=role.id))
    session.commit()
    session.refresh(emp)
    return cfg, role, shift, emp


def test_solver_fallback_disabled_ignores_saved_template(session: Session):
    cfg, role, shift, emp = _make_tenant_fixture(session, "fbdis")
    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=False,
        )
    )
    mon = date(2027, 2, 1)
    sun = date(2027, 2, 7)
    for dow in range(5):
        session.add(
            RecurringAvailability(
                user_id=emp.id,
                day_of_week=dow,
                shift_def_id=shift.id,
                status=AvailabilityStatus.AVAILABLE,
            )
        )
        session.add(
            StaffingRequirement(date=mon + timedelta(days=dow), shift_def_id=shift.id, role_id=role.id, min_count=1)
        )
    session.commit()

    svc = SchedulerService(session, cfg.id)
    payload = svc.build_solver_job_payload(mon, sun)
    assert [a for a in payload.availabilities if a.user_id == str(emp.id)] == []
    res = solve_to_dto(payload)
    assert res.status == "success"
    assert res.count == 0


def test_solver_fallback_updates_weekly_targets_and_schedules_fairly(session: Session):
    cfg, role, shift, emp = _make_tenant_fixture(session, "fbtgt")
    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=True,
        )
    )
    mon = date(2027, 2, 1)
    sun = date(2027, 2, 7)
    for dow in range(5):
        session.add(
            RecurringAvailability(
                user_id=emp.id,
                day_of_week=dow,
                shift_def_id=shift.id,
                status=AvailabilityStatus.AVAILABLE,
            )
        )
        session.add(
            StaffingRequirement(date=mon + timedelta(days=dow), shift_def_id=shift.id, role_id=role.id, min_count=1)
        )
    session.commit()

    svc = SchedulerService(session, cfg.id)
    wt = svc.compute_weekly_targets(mon, sun)
    assert wt[emp.id]["current_week_avail_hours"] == 40.0
    assert wt[emp.id]["effective_weekly_target_hours"] > 0.0

    payload = svc.build_solver_job_payload(mon, sun, weekly_targets=wt)
    res = solve_to_dto(payload)
    assert res.status == "success"
    assert res.count == 5


def test_solver_fallback_approved_leave_blocks_only_leave_day(session: Session):
    cfg, role, shift, emp = _make_tenant_fixture(session, "fblv")
    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=True,
        )
    )
    mon = date(2027, 2, 1)
    tue = date(2027, 2, 2)
    sun = date(2027, 2, 7)
    for dow in (0, 1):
        session.add(
            RecurringAvailability(
                user_id=emp.id,
                day_of_week=dow,
                shift_def_id=shift.id,
                status=AvailabilityStatus.AVAILABLE,
            )
        )
    session.add(
        LeaveRequest(
            user_id=emp.id,
            start_date=mon,
            end_date=mon,
            reason="Urlop",
            status=LeaveStatus.APPROVED,
        )
    )
    session.add(StaffingRequirement(date=mon, shift_def_id=shift.id, role_id=role.id, min_count=1))
    session.add(StaffingRequirement(date=tue, shift_def_id=shift.id, role_id=role.id, min_count=1))
    session.commit()

    svc = SchedulerService(session, cfg.id)
    payload = svc.build_solver_job_payload(mon, sun)
    res = solve_to_dto(payload)
    assert res.status == "success"
    assert [a.date for a in res.schedules] == [tue.isoformat()]


def test_solver_fallback_single_explicit_entry_suppresses_entire_week_template(session: Session):
    cfg, role, shift, emp = _make_tenant_fixture(session, "fbexp")
    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=True,
        )
    )
    mon = date(2027, 2, 1)
    wed = date(2027, 2, 3)
    sun = date(2027, 2, 7)
    for dow in range(5):
        session.add(
            RecurringAvailability(
                user_id=emp.id,
                day_of_week=dow,
                shift_def_id=shift.id,
                status=AvailabilityStatus.AVAILABLE,
            )
        )
        session.add(
            StaffingRequirement(date=mon + timedelta(days=dow), shift_def_id=shift.id, role_id=role.id, min_count=1)
        )
    # Single explicit UNAVAILABLE row on Wednesday suppresses the whole week's template fallback
    session.add(
        Availability(
            user_id=emp.id,
            date=wed,
            shift_def_id=shift.id,
            status=AvailabilityStatus.UNAVAILABLE,
        )
    )
    session.commit()

    svc = SchedulerService(session, cfg.id)
    payload = svc.build_solver_job_payload(mon, sun)
    emp_avails = [a for a in payload.availabilities if a.user_id == str(emp.id)]
    assert len(emp_avails) == 1
    assert emp_avails[0].date == wed.isoformat()
    assert emp_avails[0].status == "UNAVAILABLE"

    res = solve_to_dto(payload)
    assert res.status == "success"
    assert res.count == 0


def test_solver_fallback_cross_month_and_foreign_shift_ignored(session: Session):
    cfg, role, shift, emp = _make_tenant_fixture(session, "fbxm")
    other_cfg = RestaurantConfig(name="Foreign", slug=f"foreign-{uuid4().hex[:6]}")
    session.add(other_cfg)
    session.commit()
    session.refresh(other_cfg)
    foreign_shift = ShiftDefinition(
        name="Foreign Shift",
        start_time=time(9, 0),
        end_time=time(17, 0),
        tenant_id=other_cfg.id,
    )
    session.add(foreign_shift)
    session.commit()
    session.refresh(foreign_shift)

    session.add(
        UserPreferences(
            user_id=emp.id,
            tenant_id=cfg.id,
            use_template_as_solver_fallback=True,
        )
    )
    session.add_all([
        RecurringAvailability(user_id=emp.id, day_of_week=0, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE),
        RecurringAvailability(user_id=emp.id, day_of_week=6, shift_def_id=shift.id, status=AvailabilityStatus.AVAILABLE),
        RecurringAvailability(user_id=emp.id, day_of_week=1, shift_def_id=foreign_shift.id, status=AvailabilityStatus.AVAILABLE),
    ])
    session.commit()

    mon = date(2026, 11, 30)  # Monday, November
    sun = date(2026, 12, 6)   # Sunday, December
    svc = SchedulerService(session, cfg.id)
    payload = svc.build_solver_job_payload(mon, sun)
    emp_avails = [a for a in payload.availabilities if a.user_id == str(emp.id)]
    assert sorted((a.date, a.shift_def_id) for a in emp_avails) == [
        ("2026-11-30", shift.id),
        ("2026-12-06", shift.id),
    ]


# ---------------------------------------------------------------------------
# Group D: General Solver Edge Cases, Constraints & Serialization
# ---------------------------------------------------------------------------


def test_solver_empty_inputs_and_zero_requirements():
    d = "2026-12-07"
    # (a) 0 employees
    res_no_emp = solve_to_dto(
        SolverInputDTO(
            start_date=d,
            end_date=d,
            shifts=[SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")],
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[],
            requirements=[SolverRequirementItem(date=d, shift_def_id=1, role_id=1, min_count=1)],
        )
    )
    assert res_no_emp.status == "success"
    assert res_no_emp.count == 0

    # (b) 0 shifts
    res_no_shift = solve_to_dto(
        SolverInputDTO(
            start_date=d,
            end_date=d,
            shifts=[],
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[SolverEmployeeItem(id="e1", full_name="A", role_ids=[1])],
        )
    )
    assert res_no_shift.status == "success"
    assert res_no_shift.count == 0
    assert res_no_shift.solver_explanation.coverage_pct == 100.0

    # (c) 0 requirements (all min_count=0)
    res_zero_req = solve_to_dto(
        SolverInputDTO(
            start_date=d,
            end_date=d,
            shifts=[SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")],
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[SolverEmployeeItem(id="e1", full_name="A", role_ids=[1])],
            requirements=[SolverRequirementItem(date=d, shift_def_id=1, role_id=1, min_count=0)],
            availabilities=[SolverAvailabilityItem(user_id="e1", date=d, shift_def_id=1, status="AVAILABLE")],
        )
    )
    assert res_zero_req.status == "success"
    assert res_zero_req.count == 0
    assert res_zero_req.solver_explanation.coverage_pct == 100.0


def test_solver_shift_applicable_days_respected():
    fri = "2026-12-11"  # weekday() == 4
    sat = "2026-12-12"  # weekday() == 5
    res = solve_to_dto(
        SolverInputDTO(
            start_date=fri,
            end_date=sat,
            shifts=[
                SolverShiftItem(
                    id=1,
                    name="Weekendowa",
                    start_time="10:00",
                    end_time="18:00",
                    applicable_days=[5, 6],
                )
            ],
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[SolverEmployeeItem(id="e1", full_name="A", role_ids=[1])],
            requirements=[
                SolverRequirementItem(date=fri, shift_def_id=1, role_id=1, min_count=1),
                SolverRequirementItem(date=sat, shift_def_id=1, role_id=1, min_count=1),
            ],
            availabilities=[
                SolverAvailabilityItem(user_id="e1", date=fri, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="e1", date=sat, shift_def_id=1, status="AVAILABLE"),
            ],
        )
    )
    assert res.status == "success"
    assert [a.date for a in res.schedules] == [sat]


def test_solver_target_shifts_per_month_soft_limit_vs_coverage():
    d1, d2 = "2026-12-07", "2026-12-08"
    shifts = [SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")]
    roles = [SolverRoleItem(id=1, name="Kelner")]
    reqs = [
        SolverRequirementItem(date=d1, shift_def_id=1, role_id=1, min_count=1),
        SolverRequirementItem(date=d2, shift_def_id=1, role_id=1, min_count=1),
    ]

    # Two employees over 3 days: A capped at 1 shift, B capped at 2 shifts -> exact split 1 + 2 (0 excess!)
    d3 = "2026-12-09"
    res_two = solve_to_dto(
        SolverInputDTO(
            start_date=d1,
            end_date=d3,
            shifts=shifts,
            roles=roles,
            employees=[
                SolverEmployeeItem(id="a", full_name="A", role_ids=[1], target_shifts_per_month=1),
                SolverEmployeeItem(id="b", full_name="B", role_ids=[1], target_shifts_per_month=2),
            ],
            requirements=reqs + [SolverRequirementItem(date=d3, shift_def_id=1, role_id=1, min_count=1)],
            availabilities=[
                SolverAvailabilityItem(user_id=uid, date=d, shift_def_id=1, status="AVAILABLE")
                for uid in ("a", "b")
                for d in (d1, d2, d3)
            ],
        )
    )
    assert res_two.status == "success"
    assert sum(1 for s in res_two.schedules if s.user_id == "a") == 1
    assert sum(1 for s in res_two.schedules if s.user_id == "b") == 2

    # Solo employee with target_shifts_per_month=1 still covers both days (coverage > soft cap)
    res_solo = solve_to_dto(
        SolverInputDTO(
            start_date=d1,
            end_date=d2,
            shifts=shifts,
            roles=roles,
            employees=[SolverEmployeeItem(id="a", full_name="A", role_ids=[1], target_shifts_per_month=1)],
            requirements=reqs,
            availabilities=[
                SolverAvailabilityItem(user_id="a", date=d1, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="a", date=d2, shift_def_id=1, status="AVAILABLE"),
            ],
        )
    )
    assert res_solo.status == "success"
    assert res_solo.count == 2


def test_solver_extreme_overtime_150_pct_cap_avoids_overworked_employee():
    d = "2026-12-07"
    res = solve_to_dto(
        SolverInputDTO(
            start_date=d,
            end_date=d,
            shifts=[SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="16:00")],  # 8h
            roles=[SolverRoleItem(id=1, name="Kelner")],
            employees=[
                SolverEmployeeItem(
                    id="over_150",
                    full_name="Over150",
                    role_ids=[1],
                    target_hours_per_month=100.0,
                    monthly_hours_by_month={"2026-12": 148.0},  # +8h = 156h > 150% (150h)
                ),
                SolverEmployeeItem(
                    id="below_150",
                    full_name="Below150",
                    role_ids=[1],
                    target_hours_per_month=160.0,
                    monthly_hours_by_month={"2026-12": 165.0},  # +8h = 173h < 150% (240h)
                ),
            ],
            requirements=[SolverRequirementItem(date=d, shift_def_id=1, role_id=1, min_count=1)],
            availabilities=[
                SolverAvailabilityItem(user_id="over_150", date=d, shift_def_id=1, status="AVAILABLE"),
                SolverAvailabilityItem(user_id="below_150", date=d, shift_def_id=1, status="AVAILABLE"),
            ],
        )
    )
    assert res.status == "success"
    assert res.count == 1
    assert res.schedules[0].user_id == "below_150"


def test_solver_json_roundtrip_and_legacy_payload_backward_compatibility():
    d = "2026-12-07"
    # Full modern DTO JSON round-trip preserves prefer_longer_shifts & prefer_role_order
    modern_dto = SolverInputDTO(
        start_date=d,
        end_date=d,
        shifts=[
            SolverShiftItem(id=1, name="Rano", start_time="08:00", end_time="14:00"),
            SolverShiftItem(id=2, name="Wieczor", start_time="14:00", end_time="20:00"),
        ],
        roles=[SolverRoleItem(id=1, name="Kelner"), SolverRoleItem(id=2, name="Kucharz")],
        employees=[
            SolverEmployeeItem(
                id="e1",
                full_name="Modern",
                role_ids=[1, 2],
                prefer_longer_shifts=True,
                prefer_role_order=True,
                preferred_role_ids=[2, 1],
            )
        ],
        requirements=[
            SolverRequirementItem(date=d, shift_def_id=1, role_id=1, min_count=1),
            SolverRequirementItem(date=d, shift_def_id=1, role_id=2, min_count=1),
            SolverRequirementItem(date=d, shift_def_id=2, role_id=2, min_count=1),
        ],
        availabilities=[
            SolverAvailabilityItem(user_id="e1", date=d, shift_def_id=1, status="AVAILABLE"),
            SolverAvailabilityItem(user_id="e1", date=d, shift_def_id=2, status="AVAILABLE"),
        ],
    )
    res_modern = solve_from_payload(modern_dto.model_dump_json())
    assert res_modern["status"] == "success"
    assert res_modern["count"] == 2
    assert all(s["role_id"] == 2 for s in res_modern["schedules"])

    # Legacy JSON dict missing all new optional fields
    legacy_payload = {
        "start_date": d,
        "end_date": d,
        "shifts": [
            {"id": 1, "name": "Rano", "start_time": "08:00", "end_time": "14:00"},
            {"id": 2, "name": "Wieczor", "start_time": "14:00", "end_time": "20:00"},
        ],
        "roles": [{"id": 1, "name": "Kelner"}],
        "employees": [{"id": "leg1", "full_name": "Legacy", "role_ids": [1]}],
        "requirements": [
            {"date": d, "shift_def_id": 1, "role_id": 1, "min_count": 1},
            {"date": d, "shift_def_id": 2, "role_id": 1, "min_count": 1},
        ],
        "availabilities": [
            {"user_id": "leg1", "date": d, "shift_def_id": 1, "status": "AVAILABLE"},
            {"user_id": "leg1", "date": d, "shift_def_id": 2, "status": "AVAILABLE"},
        ],
        "weights": SolverWeightsDTO().model_dump(
            exclude={"role_balance_weight", "consecutive_same_role_penalty"}
        ),
    }
    res_legacy = solve_from_payload(legacy_payload)
    assert res_legacy["status"] == "success"
    # Default prefer_longer_shifts=False caps legacy employee to 1 shift
    assert res_legacy["count"] == 1
    assert SolverService.solve(legacy_payload).count == 1
