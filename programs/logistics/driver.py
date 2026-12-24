#!/usr/bin/env python3
"""Driver for TOPOS-Xi Generality Benchmark (Stage 2): Inventory & Logistics (`logistics.topology`).

Executes programs/logistics/logistics.topology using the real TOPOS-Xi Lexer,
Parser, SemanticAnalyzer, and Interpreter:
  - All warehouse state updates, parcel spawning/despawning, capacity blocking,
    and lifecycle transitions run inside TOPOS-Xi mappings invoked strictly
    through `boundary shape Clerk`.
  - All external decisions (`order_decision` and `ship_decision`) inspect ONLY
    pure observations returned by `Warehouse.Clerk.observe()`,
    `Warehouse.Clerk.observe_live()`, and `Warehouse.Clerk.inspect_parcel(p)`.
  - Verifies observation purity before and after EVERY observation call (zero
    mutation to `runtime_state`, `live_instances`, `species_counters`, or
    `despawned_instances`).
  - Cross-checks that `Clerk.observe()` matches the live `Warehouse.Parcel`
    ground truth on every day.
  - Collects every `[Spawn]`, `[Despawn]`, and `[Update] <qname>.status: ...`
    event with full world-issued qualified names (`Warehouse.Parcel#<seq>`).

Run:
  python3 programs/logistics/driver.py
"""
from __future__ import annotations

import contextlib
import copy
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
PROGRAM_PATH = Path(__file__).resolve().parent / "logistics.topology"
STDLIB_DIR = ROOT / "src" / "stdlib"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compiler import InstanceRef, Interpreter, Lexer, Pair, Parser, SemanticAnalyzer  # noqa: E402

OBS_RE = re.compile(
    r"^TOKEN\(Clerk:\s*TOKEN\(Inventory:\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Shelf:\s*\(TOKEN\(Stock:\s*(\d+)\),\s*\(TOKEN\(Free:\s*(\d+)\),\s*TOKEN\(Pressure:\s*(open|tight|full)\)\)\)\),\s*\("
    r"TOKEN\(Status:\s*\(TOKEN\(Received:\s*(\d+)\),\s*\(TOKEN\(Stored:\s*(\d+)\),\s*TOKEN\(Shipped:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(Zones:\s*\(TOKEN\(North:\s*(\d+)\),\s*\(TOKEN\(South:\s*(\d+)\),\s*TOKEN\(East:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(Alert:\s*\(TOKEN\(Expired:\s*(\d+)\),\s*TOKEN\(Status:\s*(OK|WARN)\)\)\),\s*"
    r"TOKEN\(Flow:\s*\(TOKEN\(Accepted:\s*(\d+)\),\s*\(TOKEN\(Rejected:\s*(\d+)\),\s*\("
    r"TOKEN\(Declined:\s*(\d+)\),\s*\(TOKEN\(Shipped:\s*(\d+)\),\s*TOKEN\(Delivered:\s*(\d+)\)\)\)\)\)\)"
    r"\)\)\)\)\)\)\)$"
)
PARCEL_RE = re.compile(
    r"^TOKEN\(Parcel:\s*\((received|stored|shipped|delivered),\s*\((north|south|east),\s*(\d+)\)\)\)$"
)
EVENT_RE = re.compile(r"\[(Spawn|Despawn)\]\s+(\S+)")
STATUS_UPDATE_RE = re.compile(
    r"\[Update\]\s+(Warehouse\.Parcel#\d+)\.status:\s*(\w+)\s*->\s*(\w+)"
)

CAPACITY = 5

# Daily incoming orders: (destination_zone, initial_ttl)
DAILY_ORDERS: Dict[int, List[Tuple[str, str]]] = {
    1: [("north", "3"), ("south", "2"), ("east", "4")],
    2: [("north", "4"), ("east", "2"), ("south", "3")],
    3: [("north", "3"), ("east", "3")],
    4: [("south", "3"), ("north", "2")],
    5: [("east", "4"), ("south", "3"), ("north", "3")],
    6: [("south", "4"), ("east", "1")],
    7: [("north", "4")],
    8: [("east", "3")],
    9: [],
    10: [],
}

# Daily dispatch plan: (max_shipments, preferred_route_zone_or_None)
DAILY_SHIP_PLAN: Dict[int, Tuple[int, Optional[str]]] = {
    1: (0, None),
    2: (1, "north"),
    3: (2, "east"),
    4: (1, None),
    5: (2, None),
    6: (2, "south"),
    7: (1, "east"),
    8: (2, None),
    9: (1, "east"),
    10: (1, None),
}

DEFAULT_DAYS = 10


@dataclass(frozen=True)
class Observation:
    raw: str
    day: int
    stock: int
    free_slots: int
    shelf_pressure: str
    received: int
    stored: int
    shipped: int
    north: int
    south: int
    east: int
    expired: int
    expired_alert: str
    accepted: int
    rejected: int
    declined: int
    day_shipped: int
    delivered: int


@dataclass(frozen=True)
class ParcelView:
    ref: InstanceRef
    qname: str
    status: str
    zone: str
    ttl: int


@dataclass
class DayRecord:
    day: int
    observation: Observation
    morning_obs: Observation
    orders_arrived: int
    ship_actions: List[str]
    spawned: List[str]
    despawned: List[str]
    status_transitions: List[Tuple[str, str, str]]
    observe_preserved_state: bool
    inventory_matches_live: bool


@dataclass
class LogisticsRunResult:
    initial: Observation
    records: List[DayRecord]
    all_spawns: List[str]
    all_despawns: List[str]
    parcel_transitions: Dict[str, List[Tuple[str, str]]]
    final: Observation
    observe_checks_passed: int
    observe_checks_total: int
    inspect_checks_passed: int
    inspect_checks_total: int
    inventory_checks_passed: int
    inventory_checks_total: int
    unresolved_unknowns: List[Dict[str, Any]]


def parse_observation(raw: str) -> Observation:
    m = OBS_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Unexpected observation format from Warehouse.Clerk.observe: {raw!r}")
    return Observation(
        raw=raw,
        day=int(m.group(1)),
        stock=int(m.group(2)),
        free_slots=int(m.group(3)),
        shelf_pressure=m.group(4),
        received=int(m.group(5)),
        stored=int(m.group(6)),
        shipped=int(m.group(7)),
        north=int(m.group(8)),
        south=int(m.group(9)),
        east=int(m.group(10)),
        expired=int(m.group(11)),
        expired_alert=m.group(12),
        accepted=int(m.group(13)),
        rejected=int(m.group(14)),
        declined=int(m.group(15)),
        day_shipped=int(m.group(16)),
        delivered=int(m.group(17)),
    )


def parse_parcel_view(ref: InstanceRef, raw: str) -> ParcelView:
    m = PARCEL_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Unexpected parcel view from Warehouse.Clerk.inspect_parcel: {raw!r}")
    return ParcelView(
        ref=ref,
        qname=ref.qname,
        status=m.group(1),
        zone=m.group(2),
        ttl=int(m.group(3)),
    )


def _snapshot_value(val: Any) -> Any:
    if isinstance(val, Pair):
        return ("Pair", _snapshot_value(val.left), _snapshot_value(val.right))
    if isinstance(val, InstanceRef):
        return ("Ref", val.qname)
    if isinstance(val, dict):
        return {k: _snapshot_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_snapshot_value(x) for x in val]
    return val


def snapshot_world(interp: Interpreter) -> Dict[str, Any]:
    rt_snap: Dict[str, Any] = {}
    for k, entry in interp.runtime_state.items():
        rt_snap[k] = {
            "properties": {
                pk: _snapshot_value(pv) for pk, pv in entry.get("properties", {}).items()
            }
        }
    return {
        "runtime_state": rt_snap,
        "live_instances": {k: list(v) for k, v in interp.live_instances.items()},
        "species_counters": dict(interp.species_counters),
        "despawned": sorted(interp.despawned_instances),
    }


def _live_inventory_ground_truth(interp: Interpreter) -> Dict[str, Any]:
    live_qnames = interp.live_instances.get("Warehouse.Parcel", [])
    rec = sto = shp = north = south = east = exp = 0
    for q in live_qnames:
        props = interp.runtime_state[q]["properties"]
        st = props["status"]
        zn = props["zone"]
        tl = int(props["ttl"])
        if st == "received":
            rec += 1
        elif st == "stored":
            sto += 1
        elif st == "shipped":
            shp += 1
        else:
            raise ValueError(f"Unexpected live parcel status {st!r} on {q}")
        if zn == "north":
            north += 1
        elif zn == "south":
            south += 1
        elif zn == "east":
            east += 1
        else:
            raise ValueError(f"Unexpected live parcel zone {zn!r} on {q}")
        if tl == 0:
            exp += 1
    stock = len(live_qnames)
    free_slots = max(0, CAPACITY - stock)
    pressure = "full" if free_slots == 0 else ("tight" if free_slots == 1 else "open")
    alert = "WARN" if exp > 0 else "OK"
    return {
        "stock": stock,
        "free_slots": free_slots,
        "pressure": pressure,
        "received": rec,
        "stored": sto,
        "shipped": shp,
        "north": north,
        "south": south,
        "east": east,
        "expired": exp,
        "alert": alert,
    }


def load_world(program_path: Path = PROGRAM_PATH) -> Tuple[Interpreter, List[Dict[str, Any]]]:
    code = program_path.read_text(encoding="utf-8")
    tokens = Lexer(code).tokenize()
    ast = Parser(tokens).parse_program()

    with contextlib.redirect_stdout(io.StringIO()):
        analyzer = SemanticAnalyzer(stdlib_path=str(STDLIB_DIR))
        analyzer.visit_list(ast)
        unresolved = copy.deepcopy(analyzer.get_unresolved())
        interp = Interpreter(analyzer.symbol_table)
        for node in ast:
            interp._register_container_mappings(node, node.qualified_name or node.name)
        for node in ast:
            interp.execute(node)

    return interp, unresolved


def call_with_trace(
    interp: Interpreter, qname: str, args: Optional[List[Any]] = None
) -> Tuple[Any, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = interp.execute_MappingDef(qname, args or [])
    return res, buf.getvalue()


def _extract_trace_events(
    trace: str,
) -> Tuple[List[str], List[str], List[Tuple[str, str, str]]]:
    spawned: List[str] = []
    despawned: List[str] = []
    for kind, inst_qname in EVENT_RE.findall(trace):
        if kind == "Spawn":
            spawned.append(inst_qname)
        elif kind == "Despawn":
            despawned.append(inst_qname)
    transitions = STATUS_UPDATE_RE.findall(trace)
    return spawned, despawned, transitions


def decide_order(zone: str, ttl: str) -> str:
    """External order policy resolving `Warehouse.Clerk.order_decision`.

    Declines orders whose TTL is <= 1 (cannot clear receive -> store -> ship
    before expiration). Accepts all other orders so Warehouse's full-capacity
    rule governs acceptance when shelves are full.
    """
    if int(ttl) <= 1:
        return "decline"
    return "accept"


def run_logistics(
    days: int = DEFAULT_DAYS,
    program_path: Path = PROGRAM_PATH,
) -> LogisticsRunResult:
    interp, unresolved = load_world(program_path)

    obs_passed = obs_total = 0
    insp_passed = insp_total = 0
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

    def inspect_all_live_pure() -> Tuple[List[ParcelView], bool]:
        nonlocal insp_passed, insp_total
        all_ok = True
        before = snapshot_world(interp)
        refs, _ = call_with_trace(interp, "Warehouse.Clerk.observe_live")
        after = snapshot_world(interp)
        ok_live = before == after
        insp_total += 1
        if ok_live:
            insp_passed += 1
        all_ok = all_ok and ok_live

        views: List[ParcelView] = []
        for ref in refs:
            b_i = snapshot_world(interp)
            raw_p, _ = call_with_trace(interp, "Warehouse.Clerk.inspect_parcel", [ref])
            a_i = snapshot_world(interp)
            ok_i = b_i == a_i
            insp_total += 1
            if ok_i:
                insp_passed += 1
            all_ok = all_ok and ok_i
            views.append(parse_parcel_view(ref, str(raw_p)))
        return views, all_ok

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

        # Phase A: Morning clock advance (deliveries/despawn -> TTL aging -> shelving)
        _, tr_day = call_with_trace(interp, "Warehouse.Clerk.advance_day")
        record_trace(tr_day, day_spawns, day_despawns, day_trans)
        morning_obs, m_pure, m_inv = observe_pure()
        day_pure = day_pure and m_pure
        day_inv_ok = day_inv_ok and m_inv

        # Phase B: Incoming orders (external decision via Clerk.handle_order)
        orders = DAILY_ORDERS.get(day_num, [])
        for zone, ttl in orders:
            decision = decide_order(zone, ttl)
            _, tr_ord = call_with_trace(
                interp, "Warehouse.Clerk.handle_order", [decision, zone, ttl]
            )
            record_trace(tr_ord, day_spawns, day_despawns, day_trans)

        # Phase C: Shipping decisions (strictly from pure Clerk observations)
        max_ships, preferred_route = DAILY_SHIP_PLAN.get(day_num, (0, None))
        shipped_this_day = 0
        route_used = False

        while shipped_this_day < max_ships:
            views, insp_ok = inspect_all_live_pure()
            day_pure = day_pure and insp_ok
            stored_views = [v for v in views if v.status == "stored"]
            if not stored_views:
                break

            # Priority 1: Clear any expired stored parcel (ttl == 0) via direct Ref dispatch.
            expired_stored = [v for v in stored_views if v.ttl == 0]
            if expired_stored:
                target = expired_stored[0]
                _, tr_sh = call_with_trace(
                    interp, "Warehouse.Clerk.ship_parcel", [target.ref]
                )
                record_trace(tr_sh, day_spawns, day_despawns, day_trans)
                ship_actions.append(f"ref:{target.qname}(exp)")
                shipped_this_day += 1
                continue

            # Priority 2: If a preferred truck route is scheduled and has stored parcels,
            # dispatch via zone-based rule (`ship_by_zone`) when route != "north", or direct
            # Ref dispatch on Day 2 north route.
            if preferred_route is not None and not route_used:
                route_matches = [v for v in stored_views if v.zone == preferred_route]
                if route_matches:
                    route_used = True
                    if preferred_route == "north":
                        target = route_matches[0]
                        _, tr_sh = call_with_trace(
                            interp, "Warehouse.Clerk.ship_parcel", [target.ref]
                        )
                        record_trace(tr_sh, day_spawns, day_despawns, day_trans)
                        ship_actions.append(f"ref:{target.qname}(north)")
                    else:
                        _, tr_sh = call_with_trace(
                            interp, "Warehouse.Clerk.ship_by_zone", [preferred_route]
                        )
                        record_trace(tr_sh, day_spawns, day_despawns, day_trans)
                        ship_actions.append(f"zone:{preferred_route}")
                    shipped_this_day += 1
                    continue

            # Priority 3: Urgent stored parcels (ttl == 1), otherwise oldest stored parcel,
            # via direct Ref dispatch (`ship_parcel`).
            urgent_stored = [v for v in stored_views if v.ttl == 1]
            target = urgent_stored[0] if urgent_stored else stored_views[0]
            _, tr_sh = call_with_trace(
                interp, "Warehouse.Clerk.ship_parcel", [target.ref]
            )
            record_trace(tr_sh, day_spawns, day_despawns, day_trans)
            tag = "urg" if target.ttl == 1 else target.zone
            ship_actions.append(f"ref:{target.qname}({tag})")
            shipped_this_day += 1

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
        inspect_checks_passed=insp_passed,
        inspect_checks_total=insp_total,
        inventory_checks_passed=inv_passed,
        inventory_checks_total=inv_total,
        unresolved_unknowns=unresolved,
    )


def _format_day_line(
    obs: Observation,
    spawned: List[str],
    despawned: List[str],
) -> str:
    ev_parts = [f"+{q}" for q in spawned] + [f"-{q}" for q in despawned]
    ev_str = ", ".join(ev_parts) if ev_parts else "(none)"
    return (
        f"Day {obs.day:2d} | stock={obs.stock}/{CAPACITY} free={obs.free_slots} ({obs.shelf_pressure:5s}) "
        f"| R={obs.received} St={obs.stored} Sh={obs.shipped} "
        f"| Z(N={obs.north},S={obs.south},E={obs.east}) "
        f"| alert={obs.expired_alert:4s}(exp={obs.expired}) "
        f"| flow(in={obs.accepted},rej={obs.rejected},dec={obs.declined},shp={obs.day_shipped},del={obs.delivered}) "
        f"| events={ev_str}"
    )


def format_report(res: LogisticsRunResult) -> str:
    lines = [
        "=== Warehouse Logistics Run (Species: Warehouse.Parcel, Boundary: Warehouse.Clerk) ===",
        _format_day_line(res.initial, [], []),
    ]
    for rec in res.records:
        lines.append(_format_day_line(rec.observation, rec.spawned, rec.despawned))

    total_acc = sum(r.observation.accepted for r in res.records)
    total_rej = sum(r.observation.rejected for r in res.records)
    total_dec = sum(r.observation.declined for r in res.records)
    total_shp = sum(r.observation.day_shipped for r in res.records)
    total_del = sum(r.observation.delivered for r in res.records)
    full_days = [r.day for r in res.records if r.observation.rejected > 0]
    warn_days = [r.day for r in res.records if r.observation.expired_alert == "WARN"]

    expected_chain = [
        ("received", "stored"),
        ("stored", "shipped"),
        ("shipped", "delivered"),
    ]
    completed_full = [
        q
        for q in res.all_spawns
        if res.parcel_transitions.get(q) == expected_chain and q in res.all_despawns
    ]

    lines.append(
        f"Summary: capacity={CAPACITY}, days={len(res.records)}, "
        f"accepted={total_acc}, rejected_full={total_rej} (days={full_days}), "
        f"declined={total_dec}, shipped={total_shp}, delivered={total_del}, "
        f"final_stock={res.final.stock}, warn_days={warn_days}"
    )
    lines.append(
        f"Totals: spawns={len(res.all_spawns)}, despawns={len(res.all_despawns)}, "
        f"full_lifecycle={len(completed_full)}/{len(res.all_spawns)}, "
        f"observe_pure={res.observe_checks_passed}/{res.observe_checks_total}, "
        f"inspect_pure={res.inspect_checks_passed}/{res.inspect_checks_total}, "
        f"inventory_consistent={res.inventory_checks_passed}/{res.inventory_checks_total}"
    )
    lines.append(f"AllSpawns: {', '.join(res.all_spawns)}")
    lines.append(f"AllDespawns: {', '.join(res.all_despawns)}")
    lines.append("=== Parcel Lifecycle Trace (Spawn -> Status Transitions -> Despawn) ===")
    for q in res.all_spawns:
        trs = res.parcel_transitions.get(q, [])
        tr_str = " -> ".join(f"{a}->{b}" for a, b in trs) if trs else "(none)"
        desp_tag = "[Despawn]" if q in res.all_despawns else "(live)"
        lines.append(f"  {q}: [Spawn] -> {tr_str} -> {desp_tag}")
    return "\n".join(lines)


def main() -> int:
    res = run_logistics()
    print(format_report(res))
    if res.observe_checks_passed != res.observe_checks_total:
        print("ERROR: Clerk.observe mutated world state!", file=sys.stderr)
        return 1
    if res.inspect_checks_passed != res.inspect_checks_total:
        print("ERROR: Clerk.observe_live/inspect_parcel mutated world state!", file=sys.stderr)
        return 1
    if res.inventory_checks_passed != res.inventory_checks_total:
        print("ERROR: Observed inventory diverged from live parcels!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
