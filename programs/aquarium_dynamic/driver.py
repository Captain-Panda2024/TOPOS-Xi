#!/usr/bin/env python3
"""Driver for TOPOS-Xi Dynamic Generation Benchmark (`aquarium_dynamic.topology`).

Executes programs/aquarium_dynamic/aquarium_dynamic.topology using the real TOPOS-Xi
Lexer, Parser, SemanticAnalyzer, and Interpreter:
  - Observes the aquarium strictly through `boundary shape Keeper`'s `observe()`.
  - Verifies observation purity (no state or population mutation across every `observe()`).
  - Drives a 6-day lifecycle of dynamically generated `Aquarium.Plankton` instances,
    recording initial population, spawn-driven increases, despawn-driven decreases,
    final population, and every `[Spawn]` / `[Despawn]` trace event with its issued
    qualified name.

Run:
  python3 programs/aquarium_dynamic/driver.py
"""
from __future__ import annotations

import contextlib
import copy
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
PROGRAM_PATH = Path(__file__).resolve().parent / "aquarium_dynamic.topology"
STDLIB_DIR = ROOT / "src" / "stdlib"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compiler import InstanceRef, Interpreter, Lexer, Pair, Parser, SemanticAnalyzer  # noqa: E402

OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*TOKEN\(Summary:\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Water:\s*(\d+)\),\s*"
    r"TOKEN\(PlanktonCount:\s*(\d+)\)\)\)\)\)$"
)
EVENT_RE = re.compile(r"\[(Spawn|Despawn)\]\s+(\S+)")


@dataclass(frozen=True)
class Observation:
    raw: str
    day: int
    water: int
    plankton_count: int


@dataclass
class DayRecord:
    day: int
    action: str
    observation: Observation
    spawned: List[str]
    despawned: List[str]
    observe_preserved_state: bool


@dataclass
class DynamicRunResult:
    initial: Observation
    records: List[DayRecord]
    all_spawns: List[str]
    all_despawns: List[str]
    final: Observation
    observe_checks_passed: int
    observe_checks_total: int
    unresolved_unknowns: List[Dict[str, Any]]


def parse_observation(raw: str) -> Observation:
    m = OBS_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Unexpected observation format from Aquarium.Keeper.observe: {raw!r}")
    return Observation(
        raw=raw,
        day=int(m.group(1)),
        water=int(m.group(2)),
        plankton_count=int(m.group(3)),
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


def _snapshot_world(interp: Interpreter) -> Dict[str, Any]:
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


def _call_with_trace(interp: Interpreter, qname: str) -> Tuple[Any, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = interp.execute_MappingDef(qname, [])
    return res, buf.getvalue()


def _observe_and_verify_pure(interp: Interpreter) -> Tuple[Observation, bool]:
    before = _snapshot_world(interp)
    raw, _ = _call_with_trace(interp, "Aquarium.Keeper.observe")
    after = _snapshot_world(interp)
    return parse_observation(str(raw)), (before == after)


SCENARIO_ACTIONS = [
    "seed_pair",
    "seed_one",
    "wait_day",
    "feed_and_seed",
    "harvest_day",
    "feed_and_seed",
]


def run_dynamic_aquarium(program_path: Path = PROGRAM_PATH) -> DynamicRunResult:
    interp, unresolved = load_world(program_path)

    obs_passed = 0
    obs_total = 0

    initial_obs, ok0 = _observe_and_verify_pure(interp)
    obs_total += 1
    if ok0:
        obs_passed += 1

    records: List[DayRecord] = []
    all_spawns: List[str] = []
    all_despawns: List[str] = []

    for action in SCENARIO_ACTIONS:
        _, trace = _call_with_trace(interp, f"Aquarium.Keeper.{action}")
        spawned: List[str] = []
        despawned: List[str] = []
        for kind, inst_qname in EVENT_RE.findall(trace):
            if kind == "Spawn":
                spawned.append(inst_qname)
                all_spawns.append(inst_qname)
            elif kind == "Despawn":
                despawned.append(inst_qname)
                all_despawns.append(inst_qname)

        obs, pure_ok = _observe_and_verify_pure(interp)
        obs_total += 1
        if pure_ok:
            obs_passed += 1

        records.append(
            DayRecord(
                day=obs.day,
                action=action,
                observation=obs,
                spawned=spawned,
                despawned=despawned,
                observe_preserved_state=pure_ok,
            )
        )

    final_obs = records[-1].observation if records else initial_obs
    return DynamicRunResult(
        initial=initial_obs,
        records=records,
        all_spawns=all_spawns,
        all_despawns=all_despawns,
        final=final_obs,
        observe_checks_passed=obs_passed,
        observe_checks_total=obs_total,
        unresolved_unknowns=unresolved,
    )


def format_report(res: DynamicRunResult) -> str:
    lines = [
        "=== Dynamic Aquarium Run (Species: Aquarium.Plankton, Boundary: Aquarium.Keeper) ===",
        f"Day {res.initial.day:2d} | act={'(init)':13s} | water={res.initial.water:2d} | plankton={res.initial.plankton_count} | events=(none)",
    ]
    for rec in res.records:
        ev_parts = [f"+{q}" for q in rec.spawned] + [f"-{q}" for q in rec.despawned]
        ev_str = ", ".join(ev_parts) if ev_parts else "(none)"
        lines.append(
            f"Day {rec.day:2d} | act={rec.action:13s} | water={rec.observation.water:2d} "
            f"| plankton={rec.observation.plankton_count} | events={ev_str}"
        )
    lines.append(
        f"Summary: initial={res.initial.plankton_count}, "
        f"spawns={len(res.all_spawns)} ({', '.join(res.all_spawns)}), "
        f"despawns={len(res.all_despawns)} ({', '.join(res.all_despawns)}), "
        f"final={res.final.plankton_count}, "
        f"observe_pure={res.observe_checks_passed}/{res.observe_checks_total}"
    )
    return "\n".join(lines)


def main() -> int:
    res = run_dynamic_aquarium()
    print(format_report(res))
    if res.observe_checks_passed != res.observe_checks_total:
        print("ERROR: Observation mutated state!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
