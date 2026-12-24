#!/usr/bin/env python3
"""Driver for TOPOS-Xi In-World FEFO Selection (`programs/logistics_select/logistics_select.topology`).

Demonstrates that FEFO parcel selection moved completely inside `space Warehouse`
via `select_one(Parcel, ...)` + predicate `count_of(Parcel, ...)` + value-carrying
scalar `input` points produces the exact same 10-day operational result as the
external-driver version (`programs/logistics_numeric/logistics_numeric.topology`
driven by `programs/logistics/driver.py`):
  - Zero `Ref<Warehouse.Parcel>` crosses `boundary shape Clerk`.
  - Only scalar values (`decision`, `zone`, `ttl`, `route`) enter through typed
    `input` declarations on `Clerk`.
  - Every `Clerk.observe()` call is checked for state purity (21/21) and exact
    agreement with live `Warehouse.Parcel` ground truth (21/21).

Run:
  python3 programs/logistics_select/driver.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
SELECT_PROGRAM_PATH = Path(__file__).resolve().parent / "logistics_select.topology"
NUMERIC_PROGRAM_PATH = ROOT / "programs" / "logistics_numeric" / "logistics_numeric.topology"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from programs.logistics.driver import (  # noqa: E402
    CAPACITY,
    DAILY_ORDERS,
    DAILY_SHIP_PLAN,
    DEFAULT_DAYS,
    DayRecord,
    LogisticsRunResult,
    Observation,
    _extract_trace_events,
    _format_day_line,
    _live_inventory_ground_truth,
    call_with_trace,
    decide_order,
    format_report,
    load_world,
    parse_observation,
    run_logistics,
    snapshot_world,
)


def run_logistics_select(
    days: int = DEFAULT_DAYS,
    program_path: Path = SELECT_PROGRAM_PATH,
) -> LogisticsRunResult:
    interp, unresolved = load_world(program_path)

    obs_passed = obs_total = 0
    inv_passed = inv_total = 0

    def observe_pure() -> Tuple[Observation, bool, bool]:
        nonlocal obs_passed, obs_total, inv_passed, inv_total
        before = snapshot_world(interp)
        raw, _ = call_with_trace(interp, "Warehouse.Clerk.observe")
        after = snapshot_world(interp)
        pure_ok = before == after
        obs_total += 1
        if pure_ok:
            obs_passed += 1

        obs = parse_observation(str(raw))
        gt = _live_inventory_ground_truth(interp)
        inv_ok = (
            obs.stock == gt["stock"]
            and obs.free_slots == gt["free_slots"]
            and obs.shelf_pressure == gt["pressure"]
            and obs.received == gt["received"]
            and obs.stored == gt["stored"]
            and obs.shipped == gt["shipped"]
            and obs.north == gt["north"]
            and obs.south == gt["south"]
            and obs.east == gt["east"]
            and obs.expired == gt["expired"]
            and obs.expired_alert == gt["alert"]
            and (obs.received + obs.stored + obs.shipped == obs.stock)
            and (obs.north + obs.south + obs.east == obs.stock)
            and (obs.stock + obs.free_slots == CAPACITY)
        )
        inv_total += 1
        if inv_ok:
            inv_passed += 1
        return obs, pure_ok, inv_ok

    initial_obs, _, _ = observe_pure()

    all_spawns: List[str] = []
    all_despawns: List[str] = []
    parcel_transitions: Dict[str, List[Tuple[str, str]]] = {}
    records: List[DayRecord] = []

    def record_trace(
        trace: str,
        day_spawns: List[str],
        day_despawns: List[str],
        day_trans: List[Tuple[str, str, str]],
    ) -> None:
        sp, dsp, trs = _extract_trace_events(trace)
        day_spawns.extend(sp)
        day_despawns.extend(dsp)
        day_trans.extend(trs)
        all_spawns.extend(sp)
        all_despawns.extend(dsp)
        for qn, old_s, new_s in trs:
            parcel_transitions.setdefault(qn, []).append((old_s, new_s))

    for day_num in range(1, days + 1):
        day_spawns: List[str] = []
        day_despawns: List[str] = []
        day_trans: List[Tuple[str, str, str]] = []
        ship_actions: List[str] = []
        day_pure = True
        day_inv_ok = True

        # Phase A: Morning clock advance
        _, tr_day = call_with_trace(interp, "Warehouse.Clerk.advance_day")
        record_trace(tr_day, day_spawns, day_despawns, day_trans)
        morning_obs, m_pure, m_inv = observe_pure()
        day_pure = day_pure and m_pure
        day_inv_ok = day_inv_ok and m_inv

        # Phase B: Incoming orders (scalar inputs through Clerk.handle_order)
        orders = DAILY_ORDERS.get(day_num, [])
        for zone, ttl in orders:
            decision = decide_order(zone, ttl)
            _, tr_ord = call_with_trace(
                interp, "Warehouse.Clerk.handle_order", [decision, zone, int(ttl)]
            )
            record_trace(tr_ord, day_spawns, day_despawns, day_trans)

        # Phase C: In-world FEFO shipping (NO observe_live, NO inspect_parcel, NO Ref!)
        max_ships, preferred_route = DAILY_SHIP_PLAN.get(day_num, (0, None))
        route_arg = preferred_route if preferred_route is not None else "none"
        for _ in range(max_ships):
            _, tr_sh = call_with_trace(
                interp, "Warehouse.Clerk.ship_next", [route_arg]
            )
            record_trace(tr_sh, day_spawns, day_despawns, day_trans)
            ship_actions.append(f"in_world:{route_arg}")

        end_obs, e_pure, e_inv = observe_pure()
        day_pure = day_pure and e_pure
        day_inv_ok = day_inv_ok and e_inv

        records.append(
            DayRecord(
                day=end_obs.day,
                observation=end_obs,
                morning_obs=morning_obs,
                orders_arrived=len(orders),
                ship_actions=ship_actions,
                spawned=day_spawns,
                despawned=day_despawns,
                status_transitions=day_trans,
                observe_preserved_state=day_pure,
                inventory_matches_live=day_inv_ok,
            )
        )

    final_obs = records[-1].observation if records else initial_obs
    return LogisticsRunResult(
        initial=initial_obs,
        records=records,
        all_spawns=all_spawns,
        all_despawns=all_despawns,
        parcel_transitions=parcel_transitions,
        final=final_obs,
        observe_checks_passed=obs_passed,
        observe_checks_total=obs_total,
        inspect_checks_passed=0,
        inspect_checks_total=0,
        inventory_checks_passed=inv_passed,
        inventory_checks_total=inv_total,
        unresolved_unknowns=unresolved,
    )


def format_operational_report(res: LogisticsRunResult) -> str:
    """Format the operational report (identical schema to driver.py, omitting external inspect count)."""
    full = format_report(res)
    lines = []
    for line in full.splitlines():
        if line.startswith("Totals: "):
            # Compare operational totals (spawns, despawns, full_lifecycle, observe_pure, inventory_consistent);
            # inspect_pure is 61/61 in the external-driver version and 0/0 in the in-world version because
            # no external parcel inspection occurs.
            parts = [p for p in line.split(", ") if not p.startswith("inspect_pure=")]
            lines.append(", ".join(parts))
        else:
            lines.append(line)
    return "\n".join(lines)


def main() -> int:
    sel_res = run_logistics_select()
    num_res = run_logistics(program_path=NUMERIC_PROGRAM_PATH)

    sel_op = format_operational_report(sel_res)
    num_op = format_operational_report(num_res)
    print(format_report(sel_res))

    if sel_res.observe_checks_passed != sel_res.observe_checks_total:
        print("ERROR: Clerk.observe mutated world state!", file=sys.stderr)
        return 1
    if sel_res.inventory_checks_passed != sel_res.inventory_checks_total:
        print("ERROR: Observed inventory diverged from live parcels!", file=sys.stderr)
        return 1
    if sel_op != num_op:
        print("ERROR: In-world select_one operational report diverged from logistics_numeric!", file=sys.stderr)
        return 1
    print("\n[MATCH] Operational report matches programs/logistics_numeric/ byte-for-byte!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
