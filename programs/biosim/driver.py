#!/usr/bin/env python3
"""Driver for TOPOS-Xi Stage 5b Biological Simulation (`biosim.topology`).

Executes programs/biosim/biosim.topology using the real TOPOS-Xi Lexer, Parser,
SemanticAnalyzer, and Interpreter:
  - Seeds founders once via `BioTank.Keeper.seed`, then advances autonomous local rules
    purely via `BioTank.Keeper.advance_day` for N days (no external script for spawning,
    feeding, or culling).
  - Observes the ecosystem strictly through `BioTank.Keeper.observe()`, verifying
    observation purity across every single observation call (zero mutation to
    `runtime_state`, `live_instances`, `species_counters`, or `despawned_instances`).
  - Cross-checks that the trait distribution reported in `Keeper.observe()` matches the
    actual live `BioTank.Organism` instances on every day.
  - Collects every `[Spawn]` and `[Despawn]` trace event with its world-issued
    qualified name (`BioTank.Organism#<seq>`).

Run:
  python3 programs/biosim/driver.py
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
PROGRAM_PATH = Path(__file__).resolve().parent / "biosim.topology"
STDLIB_DIR = ROOT / "src" / "stdlib"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compiler import InstanceRef, Interpreter, Lexer, Pair, Parser, SemanticAnalyzer  # noqa: E402

OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*TOKEN\(Census:\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Env:\s*\(TOKEN\(Food:\s*(\d+)\),\s*TOKEN\(Water:\s*(\d+)\)\)\),\s*\("
    r"TOKEN\(Pop:\s*(\d+)\),\s*\("
    r"TOKEN\(Traits:\s*\(TOKEN\(fast:\s*(\d+)\),\s*\(TOKEN\(steady:\s*(\d+)\),\s*TOKEN\(hardy:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(MaxGen:\s*(\d+)\),\s*"
    r"TOKEN\(Flow:\s*\(TOKEN\(Births:\s*(\d+)\),\s*\(TOKEN\(SenDeaths:\s*(\d+)\),\s*TOKEN\(EnvDeaths:\s*(\d+)\)\)\)\)"
    r"\)\)\)\)\)\)\)$"
)
EVENT_RE = re.compile(r"\[(Spawn|Despawn)\]\s+(\S+)")

DEFAULT_DAYS = 22


@dataclass(frozen=True)
class Observation:
    raw: str
    day: int
    food: int
    water: int
    pop: int
    fast: int
    steady: int
    hardy: int
    max_gen: int
    births: int
    sen_deaths: int
    env_deaths: int


@dataclass
class StepRecord:
    day: int
    action: str
    observation: Observation
    spawned: List[str]
    despawned: List[str]
    observe_preserved_state: bool
    census_matches_live: bool


@dataclass
class BiosimRunResult:
    initial: Observation
    seeded: StepRecord
    records: List[StepRecord]
    all_spawns: List[str]
    all_despawns: List[str]
    final: Observation
    observe_checks_passed: int
    observe_checks_total: int
    census_checks_passed: int
    census_checks_total: int
    unresolved_unknowns: List[Dict[str, Any]]


def parse_observation(raw: str) -> Observation:
    m = OBS_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Unexpected observation format from BioTank.Keeper.observe: {raw!r}")
    return Observation(
        raw=raw,
        day=int(m.group(1)),
        food=int(m.group(2)),
        water=int(m.group(3)),
        pop=int(m.group(4)),
        fast=int(m.group(5)),
        steady=int(m.group(6)),
        hardy=int(m.group(7)),
        max_gen=int(m.group(8)),
        births=int(m.group(9)),
        sen_deaths=int(m.group(10)),
        env_deaths=int(m.group(11)),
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


def _live_trait_ground_truth(interp: Interpreter) -> Tuple[int, int, int, int, int]:
    live_qnames = interp.live_instances.get("BioTank.Organism", [])
    fast = steady = hardy = max_g = 0
    for q in live_qnames:
        props = interp.runtime_state[q]["properties"]
        tr = props["trait"]
        gn = int(props["generation"])
        if gn > max_g:
            max_g = gn
        if tr == "fast":
            fast += 1
        elif tr == "steady":
            steady += 1
        elif tr == "hardy":
            hardy += 1
        else:
            raise ValueError(f"Unknown trait {tr!r} on live instance {q}")
    return len(live_qnames), fast, steady, hardy, max_g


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


def _observe_and_verify(interp: Interpreter) -> Tuple[Observation, bool, bool]:
    before = _snapshot_world(interp)
    raw, _ = _call_with_trace(interp, "BioTank.Keeper.observe")
    after = _snapshot_world(interp)
    pure_ok = before == after
    obs = parse_observation(str(raw))
    pop_gt, f_gt, s_gt, h_gt, g_gt = _live_trait_ground_truth(interp)
    census_ok = (
        obs.pop == pop_gt
        and obs.fast == f_gt
        and obs.steady == s_gt
        and obs.hardy == h_gt
        and obs.max_gen == g_gt
        and (obs.fast + obs.steady + obs.hardy == obs.pop)
    )
    return obs, pure_ok, census_ok


def _extract_events(trace: str) -> Tuple[List[str], List[str]]:
    spawned: List[str] = []
    despawned: List[str] = []
    for kind, inst_qname in EVENT_RE.findall(trace):
        if kind == "Spawn":
            spawned.append(inst_qname)
        elif kind == "Despawn":
            despawned.append(inst_qname)
    return spawned, despawned


def run_biosim(
    days: int = DEFAULT_DAYS,
    program_path: Path = PROGRAM_PATH,
) -> BiosimRunResult:
    interp, unresolved = load_world(program_path)

    obs_passed = obs_total = 0
    census_passed = census_total = 0

    def record_obs() -> Tuple[Observation, bool, bool]:
        nonlocal obs_passed, obs_total, census_passed, census_total
        obs, pure_ok, census_ok = _observe_and_verify(interp)
        obs_total += 1
        census_total += 1
        if pure_ok:
            obs_passed += 1
        if census_ok:
            census_passed += 1
        return obs, pure_ok, census_ok

    initial_obs, _, _ = record_obs()

    all_spawns: List[str] = []
    all_despawns: List[str] = []

    # Introduce founding individuals once via Keeper.seed
    _, seed_trace = _call_with_trace(interp, "BioTank.Keeper.seed")
    seed_spawns, seed_despawns = _extract_events(seed_trace)
    all_spawns.extend(seed_spawns)
    all_despawns.extend(seed_despawns)
    seed_obs, seed_pure, seed_census = record_obs()
    seeded = StepRecord(
        day=seed_obs.day,
        action="seed",
        observation=seed_obs,
        spawned=seed_spawns,
        despawned=seed_despawns,
        observe_preserved_state=seed_pure,
        census_matches_live=seed_census,
    )

    # Autonomous daily evolution via Keeper.advance_day (no external script)
    records: List[StepRecord] = []
    for _ in range(days):
        _, trace = _call_with_trace(interp, "BioTank.Keeper.advance_day")
        spawned, despawned = _extract_events(trace)
        all_spawns.extend(spawned)
        all_despawns.extend(despawned)
        obs, pure_ok, census_ok = record_obs()
        records.append(
            StepRecord(
                day=obs.day,
                action="advance_day",
                observation=obs,
                spawned=spawned,
                despawned=despawned,
                observe_preserved_state=pure_ok,
                census_matches_live=census_ok,
            )
        )

    final_obs = records[-1].observation if records else seeded.observation
    return BiosimRunResult(
        initial=initial_obs,
        seeded=seeded,
        records=records,
        all_spawns=all_spawns,
        all_despawns=all_despawns,
        final=final_obs,
        observe_checks_passed=obs_passed,
        observe_checks_total=obs_total,
        census_checks_passed=census_passed,
        census_checks_total=census_total,
        unresolved_unknowns=unresolved,
    )


def _format_step_line(day: int, action: str, obs: Observation, spawned: List[str], despawned: List[str]) -> str:
    ev_parts = [f"+{q}" for q in spawned] + [f"-{q}" for q in despawned]
    ev_str = ", ".join(ev_parts) if ev_parts else "(none)"
    return (
        f"Day {day:2d} | act={action:11s} | food={obs.food:2d} water={obs.water:2d} "
        f"| pop={obs.pop:2d} (F={obs.fast:2d}, S={obs.steady:2d}, H={obs.hardy:2d}) "
        f"| maxG={obs.max_gen} | +{obs.births:2d} -{obs.sen_deaths + obs.env_deaths:2d}"
        f"(sen={obs.sen_deaths:2d},env={obs.env_deaths:2d}) | events={ev_str}"
    )


def format_report(res: BiosimRunResult) -> str:
    lines = [
        "=== BioTank Simulation Run (Species: BioTank.Organism, Boundary: BioTank.Keeper) ===",
        _format_step_line(res.initial.day, "(init)", res.initial, [], []),
        _format_step_line(res.seeded.day, res.seeded.action, res.seeded.observation, res.seeded.spawned, res.seeded.despawned),
    ]
    for rec in res.records:
        lines.append(_format_step_line(rec.day, rec.action, rec.observation, rec.spawned, rec.despawned))

    pops = [res.seeded.observation.pop] + [r.observation.pop for r in res.records]
    peak_pop = max(pops)
    min_after_seed = min(pops)
    total_sen = sum(r.observation.sen_deaths for r in res.records)
    total_env = sum(r.observation.env_deaths for r in res.records)
    total_repro = sum(r.observation.births for r in res.records)
    max_gen_ever = max([res.seeded.observation.max_gen] + [r.observation.max_gen for r in res.records])

    lines.append(
        f"Summary: initial_seeded={res.seeded.observation.pop} "
        f"(F={res.seeded.observation.fast}, S={res.seeded.observation.steady}, H={res.seeded.observation.hardy}), "
        f"peak={peak_pop}, min={min_after_seed}, "
        f"final={res.final.pop} (F={res.final.fast}, S={res.final.steady}, H={res.final.hardy}), "
        f"max_gen_reached={max_gen_ever}"
    )
    lines.append(
        f"Totals: spawns={len(res.all_spawns)} (founders={len(res.seeded.spawned)}, births={total_repro}), "
        f"despawns={len(res.all_despawns)} (senescence={total_sen}, env={total_env}), "
        f"observe_pure={res.observe_checks_passed}/{res.observe_checks_total}, "
        f"census_consistent={res.census_checks_passed}/{res.census_checks_total}"
    )
    lines.append(f"AllSpawns: {', '.join(res.all_spawns)}")
    lines.append(f"AllDespawns: {', '.join(res.all_despawns)}")
    return "\n".join(lines)


def main() -> int:
    res = run_biosim()
    print(format_report(res))
    if res.observe_checks_passed != res.observe_checks_total:
        print("ERROR: Observation mutated state!", file=sys.stderr)
        return 1
    if res.census_checks_passed != res.census_checks_total:
        print("ERROR: Observed census did not match live instances!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
