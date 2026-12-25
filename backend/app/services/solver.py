import calendar
from datetime import date, datetime, time, timedelta
import json
import logging
import sys
import threading
import time as perf_time
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)
_CP_MODEL_IMPORT_LOCK = threading.Lock()


def _import_cp_model_deps() -> Any:
    import dateutil.parser  # noqa: F401
    import dateutil.relativedelta  # noqa: F401
    import pandas  # noqa: F401

    if not hasattr(pandas, "_pandas_datetime_CAPI"):
        raise ImportError("partially initialized module 'pandas' has no attribute '_pandas_datetime_CAPI'")

    from ortools.sat.python import cp_model

    if hasattr(cp_model, "pd"):
        cp_model.pd = pandas
    return cp_model


def _load_cp_model() -> Any:
    """Thread-safe import of cp_model/pandas/dateutil with recovery if sys.modules holds a partial import."""
    with _CP_MODEL_IMPORT_LOCK:
        try:
            return _import_cp_model_deps()
        except (AttributeError, ImportError, KeyError) as first_err:
            if isinstance(first_err, ModuleNotFoundError) and first_err.name == "ortools" and "ortools" not in sys.modules:
                raise
            logger.warning(
                "[SOLVER] Wykryto częściowo zainicjalizowany import pandas/ortools (%s) - czyszczenie sys.modules i ponowienie.",
                first_err,
            )
            # Clear only pandas/dateutil modules (never ortools *_pb2 to avoid Protobuf duplicate descriptor errors)
            prefixes = ["pandas"]
            if isinstance(first_err, KeyError) or "dateutil" in str(first_err).lower():
                prefixes.append("dateutil")
            for mod_name in list(sys.modules.keys()):
                if any(mod_name == p or mod_name.startswith(f"{p}.") for p in prefixes):
                    sys.modules.pop(mod_name, None)
            cp_mod = sys.modules.get("ortools.sat.python.cp_model")
            if cp_mod is not None and not hasattr(cp_mod, "CpModel"):
                sys.modules.pop("ortools.sat.python.cp_model", None)
            return _import_cp_model_deps()


# Do NOT pre-load ortools/pandas at module import time:
# the FastAPI API process (`USE_ASYNC_WORKER=true`) delegates solving to `solver-worker`
# and must not keep ~100+ MiB of solver dependencies in RAM.
# `_load_cp_model()` is called lazily inside `solve_to_dto()` and pre-initialized
# on worker startup in `solver_worker.run_solver_worker_consumer()`.

# Wagi odcinkowo-liniowej (piecewise-linear) funkcji kary za odchylenie od efektywnego celu tygodniowego (za każdą minutę)
W_DEV_1 = 6                 # do 4h (0 - 240 min)
W_DEV_2 = 3 * W_DEV_1       # > 4h do 10h (240 - 600 min)
W_DEV_3 = 8 * W_DEV_1       # > 10h (> 600 min)
URGENCY_SCALE = 1200        # waga premii za rzadkość dyspozycyjności (scarcity_ratio * URGENCY_SCALE)


from ..contracts.wfm import (
    DecisionExplanationDTO,
    SolverAssignmentDTO,
    SolverAvailabilityItem,
    SolverEmployeeItem,
    SolverExplanationDTO,
    SolverInputDTO,
    SolverJobPayload,
    SolverLeaveDayItem,
    SolverRequirementItem,
    SolverResultDTO,
    SolverRoleItem,
    SolverShiftItem,
    SolverWeightsDTO,
)


def _parse_time_str(val: Union[str, time]) -> time:
    if isinstance(val, time):
        return val
    parts = [int(p) for p in str(val).strip().split(":")]
    if len(parts) == 2:
        return time(parts[0], parts[1])
    if len(parts) >= 3:
        return time(parts[0], parts[1], parts[2])
    return time(int(parts[0]), 0)


def _classify_bottleneck_reason(root_causes: List[str], has_candidates: bool) -> str:
    if not has_candidates:
        return "NO_EMPLOYEES_WITH_ROLE"
    joined = " ".join(root_causes).lower()
    if "niedostępny" in joined or "urlop" in joined or "brak dostępnych" in joined:
        return "NO_AVAILABLE_EMPLOYEES"
    if "odpoczynku 11h" in joined or "clopening" in joined:
        return "REST_11H_CONFLICT"
    if "limit godzin" in joined or "limit zmian" in joined or "cel tygodniowy" in joined:
        return "HOURS_LIMIT_REACHED"
    if "zajęty na innej zmianie" in joined:
        return "ALREADY_ASSIGNED_SAME_DAY"
    return "SOLVER_OPTIMIZATION_TRADEOFF"


def _build_bottleneck_entry(
    d_iso: str,
    s_id: int,
    s_name: str,
    r_id: int,
    r_name: str,
    required: int,
    assigned: int,
    root_causes: List[str],
    has_candidates: bool,
) -> Dict[str, Any]:
    missing = max(0, required - assigned)
    reason_code = _classify_bottleneck_reason(root_causes, has_candidates)
    cause_summary = "; ".join(root_causes) if root_causes else "Brak szczegółowej diagnozy"
    return {
        "date": d_iso,
        "shift_def_id": s_id,
        "shift_name": s_name,
        "role_id": r_id,
        "role_name": r_name,
        "required": required,
        "assigned": assigned,
        "missing": missing,
        "reason_code": reason_code,
        "reasons": root_causes,
        "summary": f"Brak {missing} prac. na zmianę '{s_name}' ({r_name}) w dniu {d_iso}: {cause_summary}",
    }


def _resolve_employee_month_context(
    emp: SolverEmployeeItem,
    ym: str,
    primary_ym: str,
    wt: Dict[str, Any],
) -> Tuple[float, float]:
    """Return (mtd_hours_ym, target_hours_ym) for an employee in calendar month `ym`."""
    wt_hours_by_month = wt.get("monthly_hours_by_month") or {}
    wt_targets_by_month = wt.get("monthly_target_by_month") or {}

    if ym in emp.monthly_hours_by_month:
        mtd_h = float(emp.monthly_hours_by_month[ym])
    elif ym in wt_hours_by_month:
        mtd_h = float(wt_hours_by_month[ym])
    elif ym == primary_ym:
        mtd_h = float(wt.get("worked_or_scheduled_hours", emp.worked_or_scheduled_hours))
    else:
        mtd_h = 0.0

    if ym in emp.monthly_target_by_month:
        target_h = float(emp.monthly_target_by_month[ym])
    elif ym in wt_targets_by_month:
        target_h = float(wt_targets_by_month[ym])
    else:
        target_h = float(emp.target_hours_per_month or 0.0)

    return mtd_h, target_h


def _uses_role_priority(emp: SolverEmployeeItem) -> bool:
    """True when employee opted into explicit role priority order (disables 50/50 rotation for them)."""
    if not emp.prefer_role_order:
        return False
    unique_roles = set(emp.role_ids)
    return len(unique_roles) > 1 and any(rid in unique_roles for rid in emp.preferred_role_ids)


def _role_priority_bonus_map(emp: SolverEmployeeItem, step_bonus: int) -> Dict[int, int]:
    """Maps each assigned role_id to a decreasing priority bonus matching preferred_role_ids."""
    unique_roles = set(emp.role_ids)
    ordered: List[int] = []
    for rid in emp.preferred_role_ids:
        if rid in unique_roles and rid not in ordered:
            ordered.append(rid)
    for rid in sorted(unique_roles):
        if rid not in ordered:
            ordered.append(rid)
    n = len(ordered)
    return {rid: (n - 1 - idx) * step_bonus for idx, rid in enumerate(ordered)}


def _add_convex_1d_epigraph(
    model: Any,
    c_var: Any,
    lo: int,
    hi: int,
    cost_fn: Any,
    name_prefix: str,
) -> Any:
    """
    Encode a discrete convex 1D function cost_fn(k) for integer c_var in [lo, hi]
    as an exact linear epigraph using lower convex hull (monotone chain) cuts.
    Zero binary variables, exact at integer points, tight LP relaxation.
    """
    if lo >= hi:
        return None
    vals = [int(cost_fn(k)) for k in range(lo, hi + 1)]
    min_v = min(vals)
    max_v = max(vals)
    if min_v == max_v:
        return None

    points = [(lo + i, vals[i]) for i in range(len(vals))]
    hull: List[Tuple[int, int]] = []
    for pt in points:
        while len(hull) >= 2:
            x1, y1 = hull[-2]
            x2, y2 = hull[-1]
            x3, y3 = pt
            if (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2) <= 0:
                hull.pop()
            else:
                break
        hull.append(pt)

    y_var = model.NewIntVar(min_v, max_v, f"{name_prefix}_y")
    for idx in range(len(hull) - 1):
        x1, y1 = hull[idx]
        x2, y2 = hull[idx + 1]
        dx = x2 - x1
        dy = y2 - y1
        if dx == 1:
            model.Add(y_var >= y1 + dy * (c_var - x1))
        else:
            model.Add(dx * y_var >= dx * y1 + dy * (c_var - x1))
    return y_var


def _resolve_employee_month_role_counts(
    emp: SolverEmployeeItem,
    ym: str,
    wt: Dict[str, Any],
) -> Dict[int, int]:
    """Return {role_id: shift_count} MTD outside [start_date, end_date] for month `ym`."""
    raw_map = emp.monthly_role_counts_by_month.get(ym)
    if raw_map is None:
        wt_roles_by_month = wt.get("monthly_role_counts_by_month") or {}
        raw_map = wt_roles_by_month.get(ym)
    if not raw_map:
        return {}
    return {int(r_k): int(cnt) for r_k, cnt in raw_map.items()}


def _estimate_employee_month_total_shifts(
    emp: SolverEmployeeItem,
    ym: str,
    days_by_month: Dict[str, List[date]],
    total_days_count: int,
    avg_shift_hours: float,
    mtd_total_shifts: int,
    available_days_in_ym: int,
    eff_weekly_target_hours: float,
) -> float:
    """Estimate total monthly shifts T_{e,ym}^est (MTD + expected new shifts in month slice)."""
    slice_days = days_by_month[ym]
    if eff_weekly_target_hours > 0:
        est_new = (
            eff_weekly_target_hours * (len(slice_days) / float(max(1, total_days_count)))
        ) / avg_shift_hours
    elif emp.target_shifts_per_month is not None and emp.target_shifts_per_month > 0:
        yr, mo = int(ym[:4]), int(ym[5:7])
        m_end = date(yr, mo, calendar.monthrange(yr, mo)[1])
        remaining_days_in_month = max(1, (m_end - slice_days[0]).days + 1)
        est_new = max(
            0.0,
            (float(emp.target_shifts_per_month) - float(mtd_total_shifts))
            * (len(slice_days) / float(remaining_days_in_month)),
        )
    else:
        est_new = 0.6 * float(available_days_in_ym)

    est_new = max(0.0, min(float(available_days_in_ym), est_new))
    return max(1.0, float(mtd_total_shifts) + est_new)


def solve_to_dto(payload_input: Union[SolverInputDTO, Dict[str, Any], str]) -> SolverResultDTO:
    """
    100% bezstanowa funkcja Pure-Compute:
    przyjmuje `SolverInputDTO` (obiekt Pydantic, dict lub JSON string),
    uruchamia solver OR-Tools CP-SAT i zwraca ścisły kontrakt `SolverResultDTO`
    z wygenerowanymi przypisaniami oraz listą `DecisionExplanationDTO` - bez sesji DB.
    """
    if isinstance(payload_input, str):
        payload = SolverInputDTO.model_validate_json(payload_input)
    elif isinstance(payload_input, dict):
        payload = SolverInputDTO.model_validate(payload_input)
    else:
        payload = payload_input

    tid = payload.tenant_id
    start_date = date.fromisoformat(payload.start_date)
    end_date = date.fromisoformat(payload.end_date)
    delta = end_date - start_date
    days: List[date] = [start_date + timedelta(days=i) for i in range(delta.days + 1)]

    shifts = payload.shifts
    roles = payload.roles
    employees = payload.employees

    logger.info(
        f"[SOLVER WORKER] Rozpoczęcie generowania grafiku (Pure-Compute): {start_date} do {end_date} "
        f"(dni: {len(days)}, pracownicy: {len(employees)}, zdefiniowane zmiany: {len(shifts)}, role: {len(roles)}) [tenant:{tid}]."
    )

    # Map availability: (user_id_str, date_iso, shift_id) -> status string
    avail_map: Dict[Tuple[str, str, int], str] = {}
    for a in payload.availabilities:
        avail_map[(str(a.user_id), a.date, int(a.shift_def_id))] = str(a.status)

    # Approved leave days set: (user_id_str, date_iso)
    leave_days_set: Set[Tuple[str, str]] = {
        (str(ld.user_id), str(ld.date)) for ld in payload.leave_days
    }

    # Staffing requirements map: (date_iso, shift_id, role_id) -> min_count
    req_map: Dict[Tuple[str, int, int], int] = {}
    for req in payload.requirements:
        req_map[(req.date, int(req.shift_def_id), int(req.role_id))] = int(req.min_count)

    # Parse shift times, durations & overlaps
    shift_times: Dict[int, Tuple[time, time]] = {
        s.id: (_parse_time_str(s.start_time), _parse_time_str(s.end_time))
        for s in shifts
    }
    shift_durations: Dict[int, float] = {}
    shift_overlaps: List[Tuple[int, int]] = []

    for s1 in shifts:
        t1_start, t1_end = shift_times[s1.id]
        start1 = datetime.combine(date.today(), t1_start)
        end1 = datetime.combine(date.today(), t1_end)
        if end1 <= start1:
            end1 += timedelta(days=1)
        shift_durations[s1.id] = (end1 - start1).total_seconds() / 3600.0

        for s2 in shifts:
            if s1.id >= s2.id:
                continue
            t2_start, t2_end = shift_times[s2.id]
            start2 = datetime.combine(date.today(), t2_start)
            end2 = datetime.combine(date.today(), t2_end)
            if end2 <= start2:
                end2 += timedelta(days=1)

            latest_start = max(start1, start2)
            earliest_end = min(end1, end2)
            if latest_start < earliest_end:
                overlap_duration = (earliest_end - latest_start).total_seconds() / 60.0
                is_enveloped = (start1 >= start2 and end1 <= end2) or (start2 >= start1 and end2 <= end1)
                if overlap_duration > 30 or is_enveloped:
                    shift_overlaps.append((s1.id, s2.id))

    # Pairs of consecutive shifts with < 11h rest ("Clopening")
    clopening_pairs: List[Tuple[int, int]] = []
    dummy_d0 = date(2026, 1, 1)
    dummy_d1 = date(2026, 1, 2)
    for s1 in shifts:
        t1_start, t1_end = shift_times[s1.id]
        start1 = datetime.combine(dummy_d0, t1_start)
        end1 = datetime.combine(dummy_d0, t1_end)
        if end1 <= start1:
            end1 += timedelta(days=1)
        for s2 in shifts:
            t2_start, _ = shift_times[s2.id]
            start2 = datetime.combine(dummy_d1, t2_start)
            rest_hours = (start2 - end1).total_seconds() / 3600.0
            if rest_hours < 11.0:
                clopening_pairs.append((s1.id, s2.id))

    # Build CP-SAT Model
    cp_model = _load_cp_model()
    model = cp_model.CpModel()
    work: Dict[Tuple[str, str, int, int], Any] = {}

    for e in employees:
        e_roles = set(e.role_ids)
        for d in days:
            d_iso = d.isoformat()
            weekday = d.weekday()
            for s in shifts:
                applicable_days = s.applicable_days if s.applicable_days else list(range(7))
                if weekday not in applicable_days:
                    continue
                for r in roles:
                    if r.id in e_roles:
                        var_name = f"work_{e.id}_{d_iso}_{s.id}_{r.id}"
                        work[(e.id, d_iso, s.id, r.id)] = model.NewBoolVar(var_name)

    # C1. No overlapping shifts per employee per day & Max 1 role per shift
    for e in employees:
        for d in days:
            d_iso = d.isoformat()
            for s in shifts:
                vars_for_shift = [
                    work[(e.id, d_iso, s.id, r.id)]
                    for r in roles
                    if (e.id, d_iso, s.id, r.id) in work
                ]
                if vars_for_shift:
                    model.Add(sum(vars_for_shift) <= 1)

            for s1_id, s2_id in shift_overlaps:
                vars_s1 = [
                    work[(e.id, d_iso, s1_id, r.id)]
                    for r in roles
                    if (e.id, d_iso, s1_id, r.id) in work
                ]
                vars_s2 = [
                    work[(e.id, d_iso, s2_id, r.id)]
                    for r in roles
                    if (e.id, d_iso, s2_id, r.id) in work
                ]
                if vars_s1 and vars_s2:
                    model.Add(sum(vars_s1) + sum(vars_s2) <= 1)

    # C2. Availability & Approved Leave Constraints
    for (e_id, d_iso, s_id, r_id), w_var in work.items():
        if (e_id, d_iso) in leave_days_set:
            model.Add(w_var == 0)
            continue
        status = avail_map.get((e_id, d_iso, s_id), "UNKNOWN")
        if status not in ("AVAILABLE", "PREFERRED"):
            model.Add(w_var == 0)

    # C3. Staffing Requirements
    for d in days:
        d_iso = d.isoformat()
        for s in shifts:
            for r in roles:
                min_req = req_map.get((d_iso, s.id, r.id), 0)
                relevant_workers = [
                    work[(e.id, d_iso, s.id, r.id)]
                    for e in employees
                    if (e.id, d_iso, s.id, r.id) in work
                ]
                if relevant_workers:
                    model.Add(sum(relevant_workers) <= min_req)

    # Objective: Maximize preferences & Penalize Overworking / Weekly Target Deviation
    objective_terms = []
    shift_minutes = {s_id: int(round(dur * 60)) for s_id, dur in shift_durations.items()}
    weights = payload.weights

    days_by_month: Dict[str, List[date]] = {}
    months_in_range: List[str] = []
    for d in days:
        ym = d.strftime("%Y-%m")
        if ym not in days_by_month:
            months_in_range.append(ym)
            days_by_month[ym] = []
        days_by_month[ym].append(d)
    primary_ym = days[0].strftime("%Y-%m") if days else ""

    # C4. Monthly (per calendar month) & Effective Weekly Targets (Hours / Shifts)
    for e in employees:
        employee_vars = []
        employee_minutes_coeffs = []
        vars_by_month: Dict[str, List[Any]] = {ym: [] for ym in months_in_range}
        coeffs_by_month: Dict[str, List[int]] = {ym: [] for ym in months_in_range}

        for d in days:
            d_iso = d.isoformat()
            ym = d.strftime("%Y-%m")
            for s in shifts:
                for r in roles:
                    if (e.id, d_iso, s.id, r.id) in work:
                        var = work[(e.id, d_iso, s.id, r.id)]
                        s_min = shift_minutes[s.id]
                        employee_vars.append(var)
                        employee_minutes_coeffs.append(s_min)
                        vars_by_month[ym].append(var)
                        coeffs_by_month[ym].append(s_min)

        if e.target_shifts_per_month is not None and employee_vars:
            excess_shifts_var = model.NewIntVar(0, len(employee_vars), f"excess_shifts_{e.id}")
            model.Add(sum(employee_vars) - int(e.target_shifts_per_month) <= excess_shifts_var)
            objective_terms.append(excess_shifts_var * -weights.excess_shifts_penalty)

        if not employee_vars:
            continue

        wt = payload.weekly_targets.get(str(e.id), {})
        has_any_monthly_target = False
        total_remaining_monthly_min = 0

        for ym in months_in_range:
            ym_vars = vars_by_month[ym]
            ym_coeffs = coeffs_by_month[ym]
            if not ym_vars:
                continue

            mtd_hours_ym, target_hours_ym = _resolve_employee_month_context(e, ym, primary_ym, wt)
            if target_hours_ym <= 0:
                continue

            has_any_monthly_target = True
            mtd_min_ym = int(round(mtd_hours_ym * 60))
            target_min_ym = int(round(target_hours_ym * 60))
            total_remaining_monthly_min += max(0, target_min_ym - mtd_min_ym)

            assigned_min_in_ym = cp_model.LinearExpr.WeightedSum(ym_vars, ym_coeffs)
            max_assigned_ym = sum(ym_coeffs)
            total_min_ym = mtd_min_ym + assigned_min_in_ym

            # Progresywna miękka kara za nadgodziny miesięczne (tier 1: 0-10h, tier 2: 10-40h, tier 3: >40h)
            if mtd_min_ym + max_assigned_ym > target_min_ym:
                max_over_ym = max(1, mtd_min_ym + max_assigned_ym - target_min_ym)
                over_t1 = model.NewIntVar(0, 600, f"over_m_t1_{e.id}_{ym}")
                over_t2 = model.NewIntVar(0, 1800, f"over_m_t2_{e.id}_{ym}")
                over_t3 = model.NewIntVar(0, max_over_ym, f"over_m_t3_{e.id}_{ym}")
                model.Add(over_t1 + over_t2 + over_t3 >= total_min_ym - target_min_ym)
                objective_terms.append(over_t1 * -weights.overtime_tier1_penalty)
                objective_terms.append(over_t2 * -weights.overtime_tier2_penalty)
                objective_terms.append(over_t3 * -weights.overtime_tier3_penalty)

                # Ochrona przed skrajnym przekroczeniem etatu (> 150% celu miesięcznego)
                extreme_cap_min = int(round(1.5 * target_min_ym))
                if mtd_min_ym + max_assigned_ym > extreme_cap_min:
                    max_extreme = max(1, mtd_min_ym + max_assigned_ym - extreme_cap_min)
                    over_extreme = model.NewIntVar(0, max_extreme, f"over_m_ext_{e.id}_{ym}")
                    model.Add(over_extreme >= total_min_ym - extreme_cap_min)
                    objective_terms.append(over_extreme * -weights.extreme_overtime_penalty)

            # Progresywna kara za pozostający niedobór do celu miesięcznego (premiuje pracowników pod celem)
            if mtd_min_ym < target_min_ym:
                max_under_ym = target_min_ym - mtd_min_ym
                under_t1 = model.NewIntVar(0, min(600, max_under_ym), f"under_m_t1_{e.id}_{ym}")
                under_t2 = model.NewIntVar(0, min(1200, max_under_ym), f"under_m_t2_{e.id}_{ym}")
                under_t3 = model.NewIntVar(0, max_under_ym, f"under_m_t3_{e.id}_{ym}")
                model.Add(under_t1 + under_t2 + under_t3 >= target_min_ym - total_min_ym)
                objective_terms.append(under_t1 * -weights.under_target_tier1_penalty)
                objective_terms.append(under_t2 * -weights.under_target_tier2_penalty)
                objective_terms.append(under_t3 * -weights.under_target_tier3_penalty)

        if has_any_monthly_target:
            if "effective_weekly_target_minutes" in wt:
                eff_target_min = int(wt["effective_weekly_target_minutes"])
            elif e.effective_weekly_target_minutes > 0:
                eff_target_min = int(e.effective_weekly_target_minutes)
            else:
                eff_target_min = total_remaining_monthly_min

            max_week_min = sum(employee_minutes_coeffs) + 600
            worked_minutes_expr = cp_model.LinearExpr.WeightedSum(employee_vars, employee_minutes_coeffs)

            # Trójprogowa odcinkowo-liniowa (piecewise-linear) funkcja kary względem effective_weekly_target_minutes:
            under_tier1 = model.NewIntVar(0, 240, f"under_t1_{e.id}")
            under_tier2 = model.NewIntVar(0, 360, f"under_t2_{e.id}")
            under_tier3 = model.NewIntVar(0, max(1, eff_target_min), f"under_t3_{e.id}")
            over_tier1 = model.NewIntVar(0, 240, f"over_t1_{e.id}")
            over_tier2 = model.NewIntVar(0, 360, f"over_t2_{e.id}")
            over_tier3 = model.NewIntVar(0, max(1, max_week_min), f"over_t3_{e.id}")

            model.Add(
                worked_minutes_expr
                + under_tier1 + under_tier2 + under_tier3
                - over_tier1 - over_tier2 - over_tier3
                == eff_target_min
            )

            objective_terms.append((under_tier1 + over_tier1) * -weights.w_dev_1)
            objective_terms.append((under_tier2 + over_tier2) * -weights.w_dev_2)
            objective_terms.append((under_tier3 + over_tier3) * -weights.w_dev_3)

    weights = payload.weights
    emp_by_id: Dict[str, SolverEmployeeItem] = {e.id: e for e in employees}

    # 1. Preferences, Slot Filling Reward & Scarcity / Urgency Priority Weight
    for (e_id, d_iso, s_id, r_id), w_var in work.items():
        status = avail_map.get((e_id, d_iso, s_id), "UNKNOWN")
        objective_terms.append(w_var * weights.slot_fill_reward)

        if status == "PREFERRED":
            objective_terms.append(w_var * weights.preferred_bonus)
        elif status == "AVAILABLE":
            objective_terms.append(w_var * weights.available_bonus)

        wt = payload.weekly_targets.get(str(e_id), {})
        emp_obj = emp_by_id.get(e_id)
        scarcity_ratio = float(
            wt.get("scarcity_ratio", emp_obj.scarcity_ratio if emp_obj else 0.0)
        )
        urgency_bonus = int(round(scarcity_ratio * weights.urgency_scale))
        if urgency_bonus > 0:
            objective_terms.append(w_var * urgency_bonus)

    # 2. Split shifts & daily duration cap:
    #    - Default (prefer_longer_shifts=False): hard cap <= longest single shift defined for the restaurant.
    #    - Permitted (prefer_longer_shifts=True): allows > longest single shift when needed by staffing,
    #      while STILL keeping the standard split-shift penalty (permission, NOT a preference bonus).
    max_single_shift_minutes = max(shift_minutes.values(), default=480)
    for e in employees:
        for d in days:
            d_iso = d.isoformat()
            daily_vars = [
                work[(e.id, d_iso, s.id, r.id)]
                for s in shifts
                for r in roles
                if (e.id, d_iso, s.id, r.id) in work
            ]
            if daily_vars:
                if not e.prefer_longer_shifts:
                    daily_minutes_expr = sum(
                        work[(e.id, d_iso, s.id, r.id)] * shift_minutes[s.id]
                        for s in shifts
                        for r in roles
                        if (e.id, d_iso, s.id, r.id) in work
                    )
                    model.Add(daily_minutes_expr <= max_single_shift_minutes)

                shifts_worked = sum(daily_vars)
                is_working = model.NewBoolVar(f"working_{e.id}_{d_iso}")
                model.Add(shifts_worked >= 1).OnlyEnforceIf(is_working)
                model.Add(shifts_worked == 0).OnlyEnforceIf(is_working.Not())

                penalty_weight = weights.split_shift_penalty
                objective_terms.append(shifts_worked * (-penalty_weight))
                objective_terms.append(is_working * penalty_weight)

    # 2b. Opt-in role priority order bonus (overrides 50/50 rotation only for employees who enabled it)
    priority_emp_ids = {e.id for e in employees if _uses_role_priority(e)}
    role_priority_maps: Dict[str, Dict[int, int]] = {}
    if weights.role_priority_step_bonus > 0:
        for e in employees:
            if e.id in priority_emp_ids:
                pmap = _role_priority_bonus_map(e, weights.role_priority_step_bonus)
                role_priority_maps[e.id] = pmap
                for d in days:
                    d_iso = d.isoformat()
                    for s in shifts:
                        for r_id, r_bonus in pmap.items():
                            if r_bonus > 0 and (e.id, d_iso, s.id, r_id) in work:
                                objective_terms.append(work[(e.id, d_iso, s.id, r_id)] * r_bonus)

    # 3. Labor Law Compliance – 11-hour Daily Rest ("Clopening") Soft Penalty
    for e in employees:
        for i in range(len(days) - 1):
            d_curr = days[i]
            d_next = days[i + 1]
            if (d_next - d_curr).days != 1:
                continue
            d_curr_iso = d_curr.isoformat()
            d_next_iso = d_next.isoformat()

            for s1_id, s2_id in clopening_pairs:
                vars_s1 = [
                    work[(e.id, d_curr_iso, s1_id, r.id)]
                    for r in roles
                    if (e.id, d_curr_iso, s1_id, r.id) in work
                ]
                vars_s2 = [
                    work[(e.id, d_next_iso, s2_id, r.id)]
                    for r in roles
                    if (e.id, d_next_iso, s2_id, r.id) in work
                ]
                if vars_s1 and vars_s2:
                    violation_var = model.NewBoolVar(f"clopening_{e.id}_{d_curr_iso}_{s1_id}_{s2_id}")
                    model.Add(violation_var >= sum(vars_s1) + sum(vars_s2) - 1)
                    objective_terms.append(violation_var * -weights.clopening_penalty)

    # Solve CP-SAT (3-phase balanced role rotation when multi-role employees without explicit role priority exist and weights > 0)
    has_rotation_emp = any(
        len(set(e.role_ids)) > 1 and e.id not in priority_emp_ids for e in employees
    )
    use_role_balance = weights.role_balance_weight > 0 and has_rotation_emp
    use_role_polish = (
        weights.role_balance_weight > 0 or weights.consecutive_same_role_penalty > 0
    ) and has_rotation_emp

    solver_start_ts = perf_time.perf_counter()
    chosen_solution: Dict[Tuple[str, str, int, int], int] = {}
    final_solver = cp_model.CpSolver()
    status = cp_model.UNKNOWN

    if not use_role_balance and not use_role_polish:
        model.Maximize(sum(objective_terms))
        final_solver.parameters.max_time_in_seconds = float(weights.max_solve_time_sec)
        logger.info(
            f"[SOLVER WORKER] Rozpoczynanie obliczeń CP-SAT: utworzono {len(work)} zmiennych, "
            f"{len(objective_terms)} składników celu (limit: {weights.max_solve_time_sec}s) [tenant:{tid}]."
        )
        status = final_solver.Solve(model)
        if status == cp_model.OPTIMAL or status == cp_model.FEASIBLE:
            chosen_solution = {k: int(final_solver.Value(v)) for k, v in work.items()}
    else:
        total_budget = max(0.5, float(weights.max_solve_time_sec))
        avg_shift_hours = (
            max(1.0, sum(shift_durations.values()) / float(len(shift_durations)))
            if shift_durations
            else 8.0
        )
        phase2_reserve = min(1.5, total_budget * 0.20) if use_role_polish else 0.0
        logger.info(
            f"[SOLVER WORKER] Rozpoczynanie 3-fazowych obliczeń CP-SAT (rotacja ról: "
            f"W={weights.role_balance_weight}, seq={weights.consecutive_same_role_penalty}): "
            f"utworzono {len(work)} zmiennych, {len(objective_terms)} bazowych składników celu "
            f"(budżet: {total_budget:.2f}s) [tenant:{tid}]."
        )

        if use_role_balance:
            # Phase 0: Fast warm-start anchor without role rotation terms
            model.Maximize(sum(objective_terms))
            solver0 = cp_model.CpSolver()
            solver0.parameters.max_time_in_seconds = min(2.0, total_budget * 0.25)
            status0 = solver0.Solve(model)
            if status0 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                status = status0
                final_solver = solver0
            else:
                anchor_solution = {k: int(solver0.Value(v)) for k, v in work.items()}
                anchor_slots_filled = sum(anchor_solution.values())

                # Phase 1: Add normalized Chi-square epigraph cuts (1D convex lower hull)
                role_balance_terms = []
                for e in employees:
                    e_roles_unique = sorted(set(e.role_ids))
                    if len(e_roles_unique) <= 1 or e.id in priority_emp_ids:
                        continue
                    wt = payload.weekly_targets.get(str(e.id), {})
                    eff_w_h = float(wt.get("effective_weekly_target_hours", e.effective_weekly_target_hours))
                    k_roles = float(len(e_roles_unique))

                    for ym in months_in_range:
                        slice_days = days_by_month[ym]
                        available_days_in_ym = sum(
                            1
                            for d in slice_days
                            if (e.id, d.isoformat()) not in leave_days_set
                            and any(
                                (e.id, d.isoformat(), s.id, r_id) in work
                                and avail_map.get((e.id, d.isoformat(), s.id), "UNKNOWN")
                                in ("AVAILABLE", "PREFERRED")
                                for s in shifts
                                for r_id in e_roles_unique
                            )
                        )
                        mtd_counts = _resolve_employee_month_role_counts(e, ym, wt)
                        mtd_total_shifts = sum(mtd_counts.values())
                        t_est = _estimate_employee_month_total_shifts(
                            emp=e,
                            ym=ym,
                            days_by_month=days_by_month,
                            total_days_count=len(days),
                            avg_shift_hours=avg_shift_hours,
                            mtd_total_shifts=mtd_total_shifts,
                            available_days_in_ym=available_days_in_ym,
                            eff_weekly_target_hours=eff_w_h,
                        )
                        ideal_r = t_est / k_roles

                        for r_id in e_roles_unique:
                            role_vars = [
                                work[(e.id, d.isoformat(), s.id, r_id)]
                                for d in slice_days
                                if (e.id, d.isoformat()) not in leave_days_set
                                for s in shifts
                                if (e.id, d.isoformat(), s.id, r_id) in work
                                and avail_map.get((e.id, d.isoformat(), s.id), "UNKNOWN")
                                in ("AVAILABLE", "PREFERRED")
                            ]
                            if not role_vars:
                                continue
                            lo = mtd_counts.get(r_id, 0)
                            hi = lo + len(role_vars)
                            c_var = model.NewIntVar(lo, hi, f"role_cnt_{e.id}_{ym}_{r_id}")
                            model.Add(c_var == lo + sum(role_vars))
                            y_var = _add_convex_1d_epigraph(
                                model=model,
                                c_var=c_var,
                                lo=lo,
                                hi=hi,
                                cost_fn=lambda k, ir=ideal_r, te=t_est, w=weights.role_balance_weight: int(
                                    round(w * ((k - ir) ** 2) / te)
                                ),
                                name_prefix=f"role_chi_{e.id}_{ym}_{r_id}",
                            )
                            if y_var is not None:
                                role_balance_terms.append(y_var * -1)

                model.ClearHints()
                for wk, wv in work.items():
                    model.AddHint(wv, anchor_solution[wk])
                model.Add(sum(work.values()) >= anchor_slots_filled)
                model.Maximize(sum(objective_terms) + sum(role_balance_terms))

                elapsed = perf_time.perf_counter() - solver_start_ts
                phase1_limit = max(0.5, total_budget - elapsed - phase2_reserve)
                solver1 = cp_model.CpSolver()
                solver1.parameters.max_time_in_seconds = phase1_limit
                status1 = solver1.Solve(model)
                if status1 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                    chosen_solution = {k: int(solver1.Value(v)) for k, v in work.items()}
                    final_solver = solver1
                    status = status1
                else:
                    chosen_solution = anchor_solution
                    final_solver = solver0
                    status = status0
        else:
            # role_balance_weight == 0, only consecutive_same_role_penalty > 0 -> solve base then Phase 2 polish
            model.Maximize(sum(objective_terms))
            phase1_limit = max(0.5, total_budget - phase2_reserve)
            final_solver.parameters.max_time_in_seconds = phase1_limit
            status = final_solver.Solve(model)
            if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                chosen_solution = {k: int(final_solver.Value(v)) for k, v in work.items()}

        # Phase 2: Fast Role-Only Polish (exact Chi-square with T_exact + consecutive same-role penalty)
        if use_role_polish and status in (cp_model.OPTIMAL, cp_model.FEASIBLE) and any(chosen_solution.values()):
            working_slots: Dict[Tuple[str, str, int], int] = {}
            stage1_count: Dict[Tuple[str, str, int], int] = {}
            slot_demand_roles: Dict[Tuple[str, int], Set[int]] = {}
            for (e_id, d_iso, s_id, r_id), val in chosen_solution.items():
                if val == 1:
                    working_slots[(e_id, d_iso, s_id)] = r_id
                    stage1_count[(d_iso, s_id, r_id)] = stage1_count.get((d_iso, s_id, r_id), 0) + 1
                    slot_demand_roles.setdefault((d_iso, s_id), set()).add(r_id)

            polish_model = cp_model.CpModel()
            emp_roles_map: Dict[str, List[int]] = {e.id: sorted(set(e.role_ids)) for e in employees}
            p_work: Dict[Tuple[str, str, int, int], Any] = {}

            for (e_id, d_iso, s_id) in working_slots:
                demand_roles = slot_demand_roles.get((d_iso, s_id), set())
                for r_id in emp_roles_map.get(e_id, []):
                    if r_id in demand_roles:
                        p_work[(e_id, d_iso, s_id, r_id)] = polish_model.NewBoolVar(
                            f"pw_{e_id}_{d_iso}_{s_id}_{r_id}"
                        )

            # Hard constraint 1: each working (employee, day, shift) keeps exactly 1 role
            for (e_id, d_iso, s_id) in working_slots:
                vars_slot = [
                    p_work[(e_id, d_iso, s_id, r_id)]
                    for r_id in emp_roles_map.get(e_id, [])
                    if (e_id, d_iso, s_id, r_id) in p_work
                ]
                if vars_slot:
                    polish_model.Add(sum(vars_slot) == 1)

            # Hard constraint 2: exact same role coverage on every (day, shift, role)
            for (d_iso, s_id, r_id), cnt in stage1_count.items():
                vars_req = [
                    p_work[(e_id, d_iso, s_id, r_id)]
                    for (e_id, ws_d, ws_s) in working_slots
                    if ws_d == d_iso and ws_s == s_id and (e_id, d_iso, s_id, r_id) in p_work
                ]
                if vars_req:
                    polish_model.Add(sum(vars_req) == cnt)

            for pk, pv in p_work.items():
                polish_model.AddHint(pv, 1 if chosen_solution.get(pk, 0) == 1 else 0)

            polish_obj = []

            # 2a) Exact Chi-square with known T_exact (skip employees using explicit role priority)
            if weights.role_balance_weight > 0:
                for e in employees:
                    e_roles_unique = emp_roles_map.get(e.id, [])
                    if len(e_roles_unique) <= 1 or e.id in priority_emp_ids:
                        continue
                    wt = payload.weekly_targets.get(str(e.id), {})
                    k_roles = float(len(e_roles_unique))
                    for ym in months_in_range:
                        slice_days = days_by_month[ym]
                        actual_new_shifts_in_ym = sum(
                            1 for (eu, di, _si) in working_slots if eu == e.id and di[:7] == ym
                        )
                        if actual_new_shifts_in_ym == 0:
                            continue
                        mtd_counts = _resolve_employee_month_role_counts(e, ym, wt)
                        mtd_total_shifts = sum(mtd_counts.values())
                        t_exact = max(1.0, float(mtd_total_shifts + actual_new_shifts_in_ym))
                        ideal_r = t_exact / k_roles
                        for r_id in e_roles_unique:
                            p_role_vars = [
                                p_work[(e.id, d.isoformat(), s.id, r_id)]
                                for d in slice_days
                                for s in shifts
                                if (e.id, d.isoformat(), s.id, r_id) in p_work
                            ]
                            if not p_role_vars:
                                continue
                            lo = mtd_counts.get(r_id, 0)
                            hi = lo + len(p_role_vars)
                            c_var = polish_model.NewIntVar(lo, hi, f"prc_{e.id}_{ym}_{r_id}")
                            polish_model.Add(c_var == lo + sum(p_role_vars))
                            y_var = _add_convex_1d_epigraph(
                                model=polish_model,
                                c_var=c_var,
                                lo=lo,
                                hi=hi,
                                cost_fn=lambda k, ir=ideal_r, te=t_exact, w=weights.role_balance_weight: int(
                                    round(w * ((k - ir) ** 2) / te)
                                ),
                                name_prefix=f"pchi_{e.id}_{ym}_{r_id}",
                            )
                            if y_var is not None:
                                polish_obj.append(y_var * -1)

            # 2a-bis) Preserve explicit role priority order inside Phase 2 polish
            for e in employees:
                if e.id in role_priority_maps:
                    pmap = role_priority_maps[e.id]
                    for (ws_e, ws_d, ws_s) in working_slots:
                        if ws_e != e.id:
                            continue
                        for r_id, r_bonus in pmap.items():
                            if r_bonus > 0 and (ws_e, ws_d, ws_s, r_id) in p_work:
                                polish_obj.append(p_work[(ws_e, ws_d, ws_s, r_id)] * r_bonus)

            # 2b) Consecutive same-role penalty (including split shifts & week boundaries)
            if weights.consecutive_same_role_penalty > 0 and days:
                seq_pen = weights.consecutive_same_role_penalty
                for e in employees:
                    e_roles_unique = emp_roles_map.get(e.id, [])
                    if len(e_roles_unique) <= 1 or e.id in priority_emp_ids:
                        continue
                    prev_roles_set = set(e.previous_day_role_ids)
                    next_roles_set = set(e.next_day_role_ids)
                    for r_id in e_roles_unique:
                        worked_day_role: Dict[date, Any] = {}
                        for d in days:
                            d_iso = d.isoformat()
                            vs = [
                                p_work[(e.id, d_iso, s.id, r_id)]
                                for s in shifts
                                if (e.id, d_iso, s.id, r_id) in p_work
                            ]
                            if len(vs) == 1:
                                worked_day_role[d] = vs[0]
                            elif len(vs) > 1:
                                b = polish_model.NewBoolVar(f"pwdr_{e.id}_{d_iso}_{r_id}")
                                polish_model.AddMaxEquality(b, vs)
                                worked_day_role[d] = b

                        for idx in range(len(days) - 1):
                            d_curr = days[idx]
                            d_next = days[idx + 1]
                            if (d_next - d_curr).days != 1:
                                continue
                            if d_curr in worked_day_role and d_next in worked_day_role:
                                same = polish_model.NewBoolVar(
                                    f"psame_{e.id}_{d_curr.isoformat()}_{r_id}"
                                )
                                polish_model.Add(
                                    same >= worked_day_role[d_curr] + worked_day_role[d_next] - 1
                                )
                                polish_obj.append(same * -seq_pen)

                        if r_id in prev_roles_set and days[0] in worked_day_role:
                            polish_obj.append(worked_day_role[days[0]] * -seq_pen)
                        if r_id in next_roles_set and days[-1] in worked_day_role:
                            polish_obj.append(worked_day_role[days[-1]] * -seq_pen)

            if polish_obj:
                polish_model.Maximize(sum(polish_obj))
                polish_solver = cp_model.CpSolver()
                polish_solver.parameters.max_time_in_seconds = min(
                    1.5, max(0.3, total_budget - (perf_time.perf_counter() - solver_start_ts))
                )
                p_status = polish_solver.Solve(polish_model)
                if p_status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                    new_chosen: Dict[Tuple[str, str, int, int], int] = {k: 0 for k in work}
                    for pk, pv in p_work.items():
                        if polish_solver.Value(pv) == 1:
                            new_chosen[pk] = 1
                    chosen_solution = new_chosen

    solve_duration = perf_time.perf_counter() - solver_start_ts
    wall_time_sec = round(float(final_solver.WallTime()), 4)
    user_time_sec = round(float(final_solver.UserTime()), 4)
    status_name = final_solver.StatusName(status)

    shift_map = {s.id: s for s in shifts}
    role_map = {r.id: r for r in roles}
    total_required_slots = sum(r_cnt for r_cnt in req_map.values() if r_cnt > 0)

    if status == cp_model.OPTIMAL or status == cp_model.FEASIBLE:
        generated_items: List[Dict[str, Any]] = []
        for (e_id, d_iso, s_id, r_id), val in chosen_solution.items():
            if val == 1:
                sh = shift_map.get(s_id)
                rl = role_map.get(r_id)
                emp = emp_by_id.get(e_id)
                generated_items.append({
                    "id": str(uuid4()),
                    "date": d_iso,
                    "shift_def_id": s_id,
                    "user_id": e_id,
                    "role_id": r_id,
                    "is_published": False,
                    "user_name": emp.full_name if emp else "Unknown",
                    "role_name": rl.name if rl else "Unknown",
                    "shift_name": sh.name if sh else "Unknown",
                    "start_time": sh.start_time if sh else None,
                    "end_time": sh.end_time if sh else None,
                })

        logger.info(
            f"[SOLVER WORKER] Obliczenia zakończone sukcesem w {solve_duration:.2f}s (status={status_name}). "
            f"Wygenerowano {len(generated_items)} przypisań [tenant:{tid}]."
        )

        assigned_count: Dict[Tuple[str, int, int], int] = {}
        for item in generated_items:
            k = (item["date"], item["shift_def_id"], item["role_id"])
            assigned_count[k] = assigned_count.get(k, 0) + 1

        warnings: List[Union[Dict[str, Any], str]] = []
        deficit_details: Dict[str, str] = {}
        deficit_explanations: List[Dict[str, Any]] = []
        domain_logs: List[str] = [
            f"Obliczenia CP-SAT zakończone sukcesem w {solve_duration:.3f}s (status={status_name}). "
            f"Wygenerowano {len(generated_items)} przypisań."
        ]

        for (d_iso, s_id, r_id), required in req_map.items():
            if required > 0:
                assigned = assigned_count.get((d_iso, s_id, r_id), 0)
                if assigned < required:
                    missing = required - assigned
                    sh_obj = shift_map.get(s_id)
                    rl_obj = role_map.get(r_id)
                    s_name = sh_obj.name if sh_obj else f"ID:{s_id}"
                    r_name = rl_obj.name if rl_obj else f"ID:{r_id}"
                    warnings.append({
                        "date": d_iso,
                        "shift_def_id": s_id,
                        "role_id": r_id,
                        "role_name": r_name,
                        "shift_name": s_name,
                        "required": required,
                        "assigned": assigned,
                        "missing": missing,
                    })
                    deficit_msg = (
                        f"Braki kadrowe: data {d_iso}, zmiana '{s_name}', rola '{r_name}' "
                        f"- wymagano {required}, obsadzono {assigned} (deficyt: {missing})."
                    )
                    domain_logs.append(deficit_msg)
                    logger.warning(f"[SOLVER WORKER DEFICIT] {deficit_msg} [tenant:{tid}].")

                    candidates = [u for u in employees if r_id in u.role_ids]
                    root_causes: List[str] = []
                    if not candidates:
                        cause_str = f"Żaden aktywny pracownik nie posiada roli '{r_name}'!"
                        root_causes.append(cause_str)
                        logger.warning(
                            f"[SOLVER WORKER DEFICIT CAUSE] Przyczyna braku obsady ({d_iso}, {s_name}, {r_name}): "
                            f"W lokalu [tenant:{tid}] {cause_str}"
                        )
                    else:
                        candidate_diagnostics = []
                        d_obj = date.fromisoformat(d_iso)
                        d_prev_iso = (d_obj - timedelta(days=1)).isoformat()
                        d_next_iso = (d_obj + timedelta(days=1)).isoformat()
                        shift_dur_h = shift_durations.get(s_id, 0.0)

                        for cand in candidates:
                            day_assignments = [
                                it for it in generated_items
                                if it["user_id"] == cand.id and it["date"] == d_iso
                            ]
                            if day_assignments:
                                assigned_s_names = [it.get("shift_name", "?") for it in day_assignments]
                                diag = f"{cand.full_name}: zajęty na innej zmianie w tym dniu ({', '.join(assigned_s_names)})"
                            elif (cand.id, d_iso) in leave_days_set:
                                diag = f"{cand.full_name}: zatwierdzony urlop"
                            else:
                                st = avail_map.get((cand.id, d_iso, s_id), "UNKNOWN")
                                if st == "UNAVAILABLE":
                                    diag = f"{cand.full_name}: zgłoszona niedostępność (status: NIEDOSTĘPNY)"
                                elif st == "UNKNOWN":
                                    diag = (
                                        f"{cand.full_name}: brak zgłoszonej dyspozycyjności na tę zmianę "
                                        f"(status: BRAK_WPISU / UNKNOWN - solver automatyczny wymaga deklaracji Dostępny/Preferuję)"
                                    )
                                elif st not in ("AVAILABLE", "PREFERRED"):
                                    diag = f"{cand.full_name}: brak dostępności ({st})"
                                else:
                                    # Sprawdzenie clopening (odpoczynek dobowy 11h)
                                    prev_assignments = [
                                        it for it in generated_items
                                        if it["user_id"] == cand.id and it["date"] == d_prev_iso
                                    ]
                                    clopening_prev = [
                                        it for it in prev_assignments
                                        if (it["shift_def_id"], s_id) in clopening_pairs
                                    ]
                                    next_assignments = [
                                        it for it in generated_items
                                        if it["user_id"] == cand.id and it["date"] == d_next_iso
                                    ]
                                    clopening_next = [
                                        it for it in next_assignments
                                        if (s_id, it["shift_def_id"]) in clopening_pairs
                                    ]

                                    cand_scheds = [it for it in generated_items if it["user_id"] == cand.id]
                                    cand_gen_hours = sum(shift_durations.get(it["shift_def_id"], 0.0) for it in cand_scheds)
                                    ym_cand = d_iso[:7]
                                    wt = payload.weekly_targets.get(str(cand.id), {})
                                    prev_h, target_h = _resolve_employee_month_context(cand, ym_cand, primary_ym, wt)
                                    cand_gen_hours_ym = sum(
                                        shift_durations.get(it["shift_def_id"], 0.0)
                                        for it in cand_scheds
                                        if it["date"][:7] == ym_cand
                                    )
                                    tot_h = prev_h + cand_gen_hours_ym
                                    eff_w_h = float(wt.get("effective_weekly_target_hours", cand.effective_weekly_target_hours))

                                    if clopening_prev:
                                        p_names = [it.get("shift_name", "?") for it in clopening_prev]
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale przypisanie naruszyłoby 11h odpoczynku dobowego "
                                            f"(clopening ze zmianą '{', '.join(p_names)}' w dniu {d_prev_iso})"
                                        )
                                    elif clopening_next:
                                        n_names = [it.get("shift_name", "?") for it in clopening_next]
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale przypisanie naruszyłoby 11h odpoczynku dobowego "
                                            f"(clopening ze zmianą '{', '.join(n_names)}' w dniu {d_next_iso})"
                                        )
                                    elif target_h > 0 and tot_h >= target_h:
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale osiągnął miesięczny limit godzin "
                                            f"({tot_h:.1f}h / {target_h:.1f}h, MTD: {prev_h:.1f}h + grafik: {cand_gen_hours_ym:.1f}h). "
                                            f"Przypisanie zmiany {shift_dur_h:.1f}h przekroczyłoby limit o {tot_h + shift_dur_h - target_h:.1f}h."
                                        )
                                    elif target_h > 0 and (tot_h + shift_dur_h) > target_h:
                                        rem_h = max(0.0, target_h - tot_h)
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale zmiana ({shift_dur_h:.1f}h) przekracza "
                                            f"pozostały limit miesięczny ({rem_h:.1f}h wolnych z {target_h:.1f}h; łącznie byłoby {tot_h + shift_dur_h:.1f}h)."
                                        )
                                    elif cand.target_shifts_per_month is not None and len(cand_scheds) >= int(cand.target_shifts_per_month):
                                        target_s = int(cand.target_shifts_per_month)
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale osiągnął miesięczny limit zmian "
                                            f"({len(cand_scheds)} / {target_s} zmian)."
                                        )
                                    elif cand_gen_hours >= eff_w_h and eff_w_h > 0:
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale zrealizował efektywny cel tygodniowy "
                                            f"({cand_gen_hours:.1f}h / {eff_w_h:.1f}h). Solver zoptymalizował koszt funkcji celu."
                                        )
                                    else:
                                        diag = (
                                            f"{cand.full_name}: dostępny ({st}), ale solver zoptymalizował globalną funkcję celu "
                                            f"(zrównoważenie godzin i minimalizacja kar odchyleń)."
                                        )
                            candidate_diagnostics.append(diag)
                            root_causes.append(diag)
                        cause_str = "; ".join(candidate_diagnostics)
                        domain_logs.append(f"Przyczyna braku obsady ({d_iso}, {s_name}, {r_name}): {cause_str}")
                        logger.warning(
                            f"[SOLVER WORKER DEFICIT CAUSE] Analiza kandydatów ({d_iso}, {s_name}, {r_name}): "
                            f"{cause_str} [tenant:{tid}]."
                        )
                    deficit_details[f"{d_iso} | {s_name} ({r_name})"] = (
                        f"wymagano {required}, obsadzono {assigned} (brak: {missing}) - {cause_str}"
                    )
                    deficit_explanations.append({
                        "date": d_iso,
                        "shift_def_id": s_id,
                        "shift_name": s_name,
                        "role_id": r_id,
                        "role_name": r_name,
                        "required": required,
                        "assigned": assigned,
                        "missing": missing,
                        "root_causes": root_causes,
                    })

        # Podsumowanie przydziału godzin i zmian per pracownik
        sched_by_user: Dict[str, List[Dict[str, Any]]] = {}
        for it in generated_items:
            sched_by_user.setdefault(it["user_id"], []).append(it)

        employee_summary: Dict[str, Dict[str, Any]] = {}
        employee_summaries: List[Dict[str, Any]] = []
        for e in employees:
            e_scheds = sched_by_user.get(e.id, [])
            gen_hours = sum(shift_durations.get(it["shift_def_id"], 0.0) for it in e_scheds)
            assigned_roles_count: Dict[str, int] = {}
            for it in e_scheds:
                rn = it.get("role_name") or str(it["role_id"])
                assigned_roles_count[rn] = assigned_roles_count.get(rn, 0) + 1
            wt = payload.weekly_targets.get(str(e.id), {})
            prev_h = float(wt.get("worked_or_scheduled_hours", e.worked_or_scheduled_hours))
            tot_h = prev_h + gen_hours
            eff_w_h = float(wt.get("effective_weekly_target_hours", e.effective_weekly_target_hours))
            scarcity_val = float(wt.get("scarcity_ratio", e.scarcity_ratio))
            target_h_str = f"{e.target_hours_per_month:.1f}h" if e.target_hours_per_month is not None else "brak"
            target_s_str = f"{e.target_shifts_per_month}" if e.target_shifts_per_month is not None else "brak"
            logger.info(
                f"[SOLVER WORKER STATS] Pracownik '{e.full_name}' (id={e.id}): przydzielono {len(e_scheds)} zmian ({gen_hours:.1f}h). "
                f"Cel efektywny tygodnia: {eff_w_h:.1f}h (scarcity={scarcity_val:.2f}). "
                f"Miesiąc łącznie: {tot_h:.1f}h (MTD: {prev_h:.1f}h + nowe: {gen_hours:.1f}h, limit: {target_h_str}, limit zmian: {target_s_str}). "
                f"Rozkład ról: {assigned_roles_count} [tenant:{tid}]."
            )
            employee_summary[e.full_name] = {
                "cel_miesieczny": e.target_hours_per_month,
                "juz_wyrobione": round(prev_h, 1),
                "cel_efektywny_tygodnia": round(eff_w_h, 1),
                "przypisane_godziny_w_tygodniu": round(gen_hours, 1),
                "scarcity_ratio": round(scarcity_val, 2),
                "assigned_roles_count": assigned_roles_count,
            }
            employee_summaries.append({
                "user_id": str(e.id),
                "user_name": e.full_name,
                "assigned_shifts": len(e_scheds),
                "assigned_hours": round(gen_hours, 2),
                "mtd_hours": round(prev_h, 2),
                "total_month_hours": round(tot_h, 2),
                "target_hours": e.target_hours_per_month,
                "target_shifts": e.target_shifts_per_month,
                "effective_weekly_target_hours": round(eff_w_h, 2),
                "scarcity_ratio": round(scarcity_val, 2),
                "assigned_roles_count": assigned_roles_count,
            })

        # Check 11h rest violations (clopening) in final schedule
        sched_by_user_day: Dict[Tuple[str, str], List[int]] = {}
        for it in generated_items:
            sched_by_user_day.setdefault((it["user_id"], it["date"]), []).append(it["shift_def_id"])

        rest_violations: List[Dict[str, Any]] = []
        for (u_id, d_c_iso), s1_list in sched_by_user_day.items():
            d_n_iso = (date.fromisoformat(d_c_iso) + timedelta(days=1)).isoformat()
            s2_list = sched_by_user_day.get((u_id, d_n_iso), [])
            for s1_i in s1_list:
                for s2_i in s2_list:
                    if (s1_i, s2_i) in clopening_pairs:
                        u_obj = emp_by_id.get(u_id)
                        u_name = u_obj.full_name if u_obj else str(u_id)
                        s1_name = shift_map[s1_i].name if s1_i in shift_map else "?"
                        s2_name = shift_map[s2_i].name if s2_i in shift_map else "?"
                        rv_msg = (
                            f"Naruszenie odpoczynku 11h (clopening) dla pracownika '{u_name}' "
                            f"między {d_c_iso} ({s1_name}) a {d_n_iso} ({s2_name})."
                        )
                        domain_logs.append(rv_msg)
                        rest_violations.append({
                            "user_id": str(u_id),
                            "user_name": u_name,
                            "date_from": d_c_iso,
                            "date_to": d_n_iso,
                            "shift_from": s1_name,
                            "shift_to": s2_name,
                        })
                        logger.warning(f"[SOLVER WORKER REST VIOLATION] {rv_msg} [tenant:{tid}].")

        coverage_pct = (
            round((len(generated_items) / total_required_slots) * 100.0, 1)
            if total_required_slots > 0
            else 100.0
        )
        bottlenecks: List[Dict[str, Any]] = [
            _build_bottleneck_entry(
                d_iso=d_exp["date"],
                s_id=d_exp["shift_def_id"],
                s_name=d_exp["shift_name"],
                r_id=d_exp["role_id"],
                r_name=d_exp["role_name"],
                required=d_exp["required"],
                assigned=d_exp["assigned"],
                root_causes=d_exp.get("root_causes", []),
                has_candidates=any(d_exp["role_id"] in u.role_ids for u in employees),
            )
            for d_exp in deficit_explanations
        ]
        objective_val = round(float(final_solver.ObjectiveValue()), 2)
        best_bound_val = round(float(final_solver.BestObjectiveBound()), 2)

        decisions: List[DecisionExplanationDTO] = []
        assigned_hours_by_user_month: Dict[Tuple[str, str], float] = {}
        for item in generated_items:
            ym_item = item["date"][:7]
            key_um = (item["user_id"], ym_item)
            assigned_hours_by_user_month[key_um] = (
                assigned_hours_by_user_month.get(key_um, 0.0)
                + shift_durations.get(item["shift_def_id"], 0.0)
            )

        seen_over_target: set[tuple[str, str]] = set()
        for item in generated_items:
            av_st = avail_map.get((item["user_id"], item["date"], item["shift_def_id"]), "UNKNOWN")
            decisions.append(
                DecisionExplanationDTO(
                    category="ASSIGNED",
                    date=item["date"],
                    shift_def_id=item["shift_def_id"],
                    shift_name=item.get("shift_name"),
                    role_id=item["role_id"],
                    role_name=item.get("role_name"),
                    user_id=item["user_id"],
                    user_name=item.get("user_name"),
                    message=(
                        f"Przypisano {item.get('user_name')} ({item.get('role_name')}) "
                        f"na zmianę {item.get('shift_name')} ({item['date']}), dyspozycyjność={av_st}."
                    ),
                    details={"availability_status": av_st},
                )
            )
            emp_obj = emp_by_id.get(item["user_id"])
            if emp_obj is not None:
                ym_item = item["date"][:7]
                wt_item = payload.weekly_targets.get(str(emp_obj.id), {})
                mtd_h_ym, target_h = _resolve_employee_month_context(emp_obj, ym_item, primary_ym, wt_item)
                total_month_hours_ym = mtd_h_ym + assigned_hours_by_user_month.get((emp_obj.id, ym_item), 0.0)
                if target_h > 0 and total_month_hours_ym > target_h + 1e-6:
                    ot_key = (str(emp_obj.id), ym_item)
                    if ot_key in seen_over_target:
                        continue
                    seen_over_target.add(ot_key)
                    over_h = round(total_month_hours_ym - target_h, 1)
                    warn_msg = (
                        f"Obsadzono: {emp_obj.full_name} (UWAGA: przekroczono cel miesięczny o +{over_h:.1f}h; "
                        f"łącznie {total_month_hours_ym:.1f}h / {target_h:.1f}h w miesiącu {ym_item})."
                    )
                    decisions.append(
                        DecisionExplanationDTO(
                            category="OVER_TARGET_WARNING",
                            date=item["date"],
                            shift_def_id=item["shift_def_id"],
                            shift_name=item.get("shift_name"),
                            role_id=item["role_id"],
                            role_name=item.get("role_name"),
                            user_id=emp_obj.id,
                            user_name=emp_obj.full_name,
                            message=warn_msg,
                            details={
                                "over_hours": over_h,
                                "total_month_hours": round(total_month_hours_ym, 1),
                                "target_hours": round(target_h, 1),
                                "month": ym_item,
                            },
                        )
                    )
                    domain_logs.append(warn_msg)
                    warnings.append({
                        "category": "OVER_TARGET_WARNING",
                        "date": item["date"],
                        "shift_def_id": item["shift_def_id"],
                        "shift_name": item.get("shift_name") or "",
                        "role_id": item["role_id"],
                        "role_name": item.get("role_name") or "",
                        "required": 1,
                        "assigned": 1,
                        "missing": 0,
                        "user_id": emp_obj.id,
                        "user_name": emp_obj.full_name,
                        "month": ym_item,
                        "over_hours": over_h,
                        "total_month_hours": round(total_month_hours_ym, 1),
                        "target_hours": round(target_h, 1),
                        "message": warn_msg,
                    })
                    logger.warning(f"[SOLVER WORKER OVER_TARGET] {warn_msg} [tenant:{tid}].")
        for de in deficit_explanations:
            decisions.append(
                DecisionExplanationDTO(
                    category="DEFICIT",
                    date=de["date"],
                    shift_def_id=de["shift_def_id"],
                    shift_name=de["shift_name"],
                    role_id=de["role_id"],
                    role_name=de["role_name"],
                    message=(
                        f"Niedobór {de['missing']} os. ({de['assigned']}/{de['required']}) "
                        f"na zmianie {de['shift_name']} ({de['role_name']}) w dniu {de['date']}."
                    ),
                    details={
                        "required": de["required"],
                        "assigned": de["assigned"],
                        "missing": de["missing"],
                        "root_causes": de["root_causes"],
                    },
                )
            )
        for rv in rest_violations:
            decisions.append(
                DecisionExplanationDTO(
                    category="REST_VIOLATION",
                    date=rv["date_to"],
                    user_id=rv["user_id"],
                    user_name=rv["user_name"],
                    message=(
                        f"Naruszenie 11h odpoczynku: {rv['user_name']} "
                        f"({rv['date_from']} {rv['shift_from']} -> {rv['date_to']} {rv['shift_to']})."
                    ),
                    details=rv,
                )
            )
        for es in employee_summaries:
            decisions.append(
                DecisionExplanationDTO(
                    category="EMPLOYEE_SUMMARY",
                    user_id=es["user_id"],
                    user_name=es["user_name"],
                    message=(
                        f"{es['user_name']}: {es['assigned_shifts']} zmian ({es['assigned_hours']}h), "
                        f"cel tygodniowy={es['effective_weekly_target_hours']}h, "
                        f"miesiąc={es['total_month_hours']}h."
                    ),
                    details=es,
                )
            )

        solver_explanation = SolverExplanationDTO(
            solver_status=status_name,
            solve_duration_sec=round(solve_duration, 4),
            variables_count=len(work),
            objective_terms_count=len(objective_terms),
            wall_time_sec=wall_time_sec,
            user_time_sec=user_time_sec,
            objective_value=objective_val,
            best_objective_bound=best_bound_val,
            total_required_slots=total_required_slots,
            total_assigned_slots=len(generated_items),
            coverage_pct=coverage_pct,
            deficit_explanations=deficit_explanations,
            bottlenecks=bottlenecks,
            telemetry={
                "solver_status": status_name,
                "wall_time_sec": wall_time_sec,
                "user_time_sec": user_time_sec,
                "solve_duration_sec": round(solve_duration, 4),
                "objective_value": objective_val,
                "best_objective_bound": best_bound_val,
                "variables_count": len(work),
                "objective_terms_count": len(objective_terms),
                "bottlenecks_count": len(bottlenecks),
            },
            deficit_details=deficit_details,
            employee_summary_log=employee_summary,
            employee_summaries=employee_summaries,
            rest_violations=rest_violations,
            domain_logs=domain_logs,
            decisions=decisions,
        )

        return SolverResultDTO(
            job_id=payload.job_id,
            status="success",
            count=len(generated_items),
            schedules=[SolverAssignmentDTO.model_validate(it) for it in generated_items],
            warnings=warnings,
            weekly_targets=payload.weekly_targets,
            decisions=decisions,
            solver_explanation=solver_explanation,
        )
    else:
        err_msg = (
            f"Solver nie znalazł dopuszczalnego grafiku (status={status_name}) "
            f"w {solve_duration:.2f}s dla okresu {start_date} - {end_date}."
        )
        logger.error(f"[SOLVER WORKER ANOMALY] {err_msg} [tenant:{tid}].")
        infeasible_bottlenecks: List[Dict[str, Any]] = []
        for (d_iso, s_id, r_id), required in req_map.items():
            if required <= 0:
                continue
            sh_obj = shift_map.get(s_id)
            rl_obj = role_map.get(r_id)
            s_name = sh_obj.name if sh_obj else f"ID:{s_id}"
            r_name = rl_obj.name if rl_obj else f"ID:{r_id}"
            candidates = [u for u in employees if r_id in u.role_ids]
            if not candidates:
                infeasible_bottlenecks.append(
                    _build_bottleneck_entry(
                        d_iso, s_id, s_name, r_id, r_name, required, 0,
                        [f"Żaden aktywny pracownik nie posiada roli '{r_name}'!"],
                        has_candidates=False,
                    )
                )
            else:
                avail_cands = [
                    u for u in candidates
                    if (u.id, d_iso) not in leave_days_set
                    and avail_map.get((u.id, d_iso, s_id), "UNKNOWN") != "UNAVAILABLE"
                ]
                if len(avail_cands) < required:
                    infeasible_bottlenecks.append(
                        _build_bottleneck_entry(
                            d_iso, s_id, s_name, r_id, r_name, required, 0,
                            [
                                f"Dostępnych {len(avail_cands)} z {len(candidates)} pracowników z rolą '{r_name}' "
                                f"(wymagano {required})."
                            ],
                            has_candidates=True,
                        )
                    )
        infeasible_decision = DecisionExplanationDTO(
            category="INFEASIBLE",
            message=err_msg,
            details={"solver_status": status_name, "solve_duration_sec": round(solve_duration, 4)},
        )
        return SolverResultDTO(
            job_id=payload.job_id,
            status="infeasible",
            count=0,
            schedules=[],
            warnings=[],
            weekly_targets=payload.weekly_targets,
            decisions=[infeasible_decision],
            solver_explanation=SolverExplanationDTO(
                solver_status=status_name,
                solve_duration_sec=round(solve_duration, 4),
                variables_count=len(work),
                objective_terms_count=len(objective_terms),
                wall_time_sec=wall_time_sec,
                user_time_sec=user_time_sec,
                objective_value=0.0,
                best_objective_bound=0.0,
                total_required_slots=total_required_slots,
                total_assigned_slots=0,
                coverage_pct=0.0,
                deficit_explanations=[],
                bottlenecks=infeasible_bottlenecks,
                telemetry={
                    "solver_status": status_name,
                    "wall_time_sec": wall_time_sec,
                    "user_time_sec": user_time_sec,
                    "solve_duration_sec": round(solve_duration, 4),
                    "objective_value": 0.0,
                    "best_objective_bound": 0.0,
                    "variables_count": len(work),
                    "objective_terms_count": len(objective_terms),
                    "bottlenecks_count": len(infeasible_bottlenecks),
                },
                deficit_details={},
                employee_summary_log={},
                employee_summaries=[],
                rest_violations=[],
                domain_logs=[err_msg],
                decisions=[infeasible_decision],
            ),
        )


def solve_from_payload(payload_input: Union[SolverInputDTO, Dict[str, Any], str]) -> Dict[str, Any]:
    """
    Wrapper JSON kompatybilności wstecznej dla kolejki RabbitMQ i workerów:
    przyjmuje `SolverInputDTO` / dict / JSON string i zwraca serializowalny słownik `SolverResultDTO`.
    """
    return solve_to_dto(payload_input).model_dump(mode="json")


class SolverService:
    """
    100% bezstanowa fasada silnika domenowego OR-Tools CP-SAT (Pure Domain Engine).
    Nie wykonuje żadnych operacji na bazie danych (`Session`).
    """

    @staticmethod
    def solve(input_dto: Union[SolverInputDTO, Dict[str, Any], str]) -> SolverResultDTO:
        """Pure-compute entrypoint przyjmujący `SolverInputDTO` i zwracający `SolverResultDTO`."""
        return solve_to_dto(input_dto)

    @staticmethod
    def solve_payload(payload: Union[SolverInputDTO, Dict[str, Any], str]) -> Dict[str, Any]:
        """Pure-compute entrypoint (`JSON-In -> OR-Tools CP-SAT -> JSON-Out`)."""
        return solve_from_payload(payload)
