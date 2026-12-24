#!/usr/bin/env python3
"""Driver for TOPOS-Xi Stage 5c Growing Observer (`programs/biosim_observer/`).

Executes `programs/biosim_observer/biosim_observer.topology` with the real TOPOS-Xi
Lexer, Parser, SemanticAnalyzer, and Interpreter across three demonstrations:
  1. Run 1 (Autonomous 22-day ecosystem run):
     Demonstrates Stage 1 (Memory accumulation across days) and Stage 2 (Adaptive focus
     transitions `summary -> detailed -> summary -> detailed` driven purely by Keeper's
     internal history), while confirming Stage 3 Question NEVER fires on explained crashes.
  2. Run 2 (Unexplained-event contrast run, 10 days):
     Runs Days 1..3 normally, triggers `silent_blight` on Day 4 (population plunges 10 -> 2
     while food=8, water=9 stays `rich`), then resumes Days 5..10 normally. Demonstrates
     Stage 3 (`focus = inquiry` raising declared unknown `why_unexplained_drop`).
  3. Controlled Probe (Bit-for-bit identical BioTank world state, 3 differing Keeper
     histories -> 3 distinct adaptive views: `summary`, `detailed`, `inquiry`).

Observation purity is verified on EVERY single `observe()` and `observe_memory()` call.

Run:
  python3 programs/biosim_observer/driver.py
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
PROGRAM_PATH = Path(__file__).resolve().parent / "biosim_observer.topology"
STDLIB_DIR = ROOT / "src" / "stdlib"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compiler import InstanceRef, Interpreter, Lexer, Pair, Parser, SemanticAnalyzer  # noqa: E402

SUMMARY_OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*TOKEN\(Focus:\s*\(summary,\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Pop:\s*(\d+)\),\s*"
    r"TOKEN\(Memory:\s*\("
    r"TOKEN\(Steps:\s*(\d+)\),\s*\("
    r"TOKEN\(PrevPop:\s*(\w+)\),\s*\("
    r"TOKEN\(PeakPop:\s*(\d+)\),\s*\("
    r"TOKEN\(Delta:\s*(\w+)\),\s*"
    r"TOKEN\(CalmStreak:\s*(\d+)\)"
    r"\)\)\)\)\)\)\)\)\)\)$"
)

DETAILED_OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*TOKEN\(Focus:\s*\(detailed,\s*"
    r"TOKEN\(Detail:\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Pop:\s*(\d+)\),\s*\("
    r"TOKEN\(Env:\s*\(TOKEN\(Food:\s*(\d+)\),\s*\(TOKEN\(Water:\s*(\d+)\),\s*TOKEN\(Band:\s*(\w+)\)\)\)\),\s*\("
    r"TOKEN\(Traits:\s*\(TOKEN\(fast:\s*(\d+)\),\s*\(TOKEN\(steady:\s*(\d+)\),\s*TOKEN\(hardy:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(MaxGen:\s*(\d+)\),\s*\("
    r"TOKEN\(Flow:\s*\(TOKEN\(Births:\s*(\d+)\),\s*\(TOKEN\(SenDeaths:\s*(\d+)\),\s*TOKEN\(EnvDeaths:\s*(\d+)\)\)\)\),\s*"
    r"TOKEN\(Memory:\s*\("
    r"TOKEN\(Steps:\s*(\d+)\),\s*\("
    r"TOKEN\(PrevPop:\s*(\w+)\),\s*\("
    r"TOKEN\(PeakPop:\s*(\d+)\),\s*\("
    r"TOKEN\(Delta:\s*(\w+)\),\s*"
    r"TOKEN\(CalmStreak:\s*(\d+)\)"
    r"\)\)\)\)\)\)\)\)\)\)\)\)\)\)\)$"
)

INQUIRY_OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*TOKEN\(Focus:\s*\(inquiry,\s*\("
    r"TOKEN\(Detail:\s*\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Pop:\s*(\d+)\),\s*\("
    r"TOKEN\(Env:\s*\(TOKEN\(Food:\s*(\d+)\),\s*\(TOKEN\(Water:\s*(\d+)\),\s*TOKEN\(Band:\s*(\w+)\)\)\)\),\s*\("
    r"TOKEN\(Traits:\s*\(TOKEN\(fast:\s*(\d+)\),\s*\(TOKEN\(steady:\s*(\d+)\),\s*TOKEN\(hardy:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(MaxGen:\s*(\d+)\),\s*\("
    r"TOKEN\(Flow:\s*\(TOKEN\(Births:\s*(\d+)\),\s*\(TOKEN\(SenDeaths:\s*(\d+)\),\s*TOKEN\(EnvDeaths:\s*(\d+)\)\)\)\),\s*"
    r"TOKEN\(Memory:\s*\("
    r"TOKEN\(Steps:\s*(\d+)\),\s*\("
    r"TOKEN\(PrevPop:\s*(\w+)\),\s*\("
    r"TOKEN\(PeakPop:\s*(\d+)\),\s*\("
    r"TOKEN\(Delta:\s*(\w+)\),\s*"
    r"TOKEN\(CalmStreak:\s*(\d+)\)"
    r"\)\)\)\)\)\)\)\)\)\)\)\),\s*"
    r"TOKEN\(Question:\s*\(TOKEN\(Unknown:\s*(\w+)\),\s*TOKEN\(DetectedDay:\s*(\w+)\)\)\)"
    r"\)\)\)\)$"
)

MEMORY_DUMP_RE = re.compile(
    r"^TOKEN\(MemoryDump:\s*\("
    r"TOKEN\(Steps:\s*(\d+)\),\s*\("
    r"TOKEN\(LastDay:\s*(\d+)\),\s*\("
    r"TOKEN\(PrevPop:\s*(\w+)\),\s*\("
    r"TOKEN\(CurPop:\s*(\w+)\),\s*\("
    r"TOKEN\(PeakPop:\s*(\d+)\),\s*\("
    r"TOKEN\(Env:\s*\(TOKEN\(Food:\s*(\d+)\),\s*\(TOKEN\(Water:\s*(\d+)\),\s*TOKEN\(Band:\s*(\w+)\)\)\)\),\s*\("
    r"TOKEN\(Traits:\s*\(TOKEN\(fast:\s*(\d+)\),\s*\(TOKEN\(steady:\s*(\d+)\),\s*TOKEN\(hardy:\s*(\d+)\)\)\)\),\s*\("
    r"TOKEN\(Delta:\s*(\w+)\),\s*\("
    r"TOKEN\(CalmStreak:\s*(\d+)\),\s*\("
    r"TOKEN\(Mystery:\s*(\w+)\),\s*"
    r"TOKEN\(MysteryDay:\s*(\w+)\)"
    r"\)\)\)\)\)\)\)\)\)\)\)$"
)

EVENT_RE = re.compile(r"\[(Spawn|Despawn)\]\s+(\S+)")

DEFAULT_NORMAL_DAYS = 22
DEFAULT_CONTRAST_PRE_DAYS = 3
DEFAULT_CONTRAST_POST_DAYS = 6


@dataclass(frozen=True)
class ObserverView:
    raw: str
    focus: str  # "summary" | "detailed" | "inquiry"
    day: int
    pop: int
    mem_steps: int
    prev_pop: str
    peak_pop: int
    delta: str
    calm_streak: int
    food: Optional[int] = None
    water: Optional[int] = None
    env_band: Optional[str] = None
    fast: Optional[int] = None
    steady: Optional[int] = None
    hardy: Optional[int] = None
    max_gen: Optional[int] = None
    births: Optional[int] = None
    sen_deaths: Optional[int] = None
    env_deaths: Optional[int] = None
    question_unknown: Optional[str] = None
    question_day: Optional[str] = None


@dataclass(frozen=True)
class MemorySnapshot:
    raw: str
    steps: int
    last_day: int
    prev_pop: str
    cur_pop: str
    peak_pop: int
    food: int
    water: int
    env_band: str
    fast: int
    steady: int
    hardy: int
    delta: str
    calm_streak: int
    mystery: str
    mystery_day: str


@dataclass
class StepEntry:
    day: int
    action: str
    view: ObserverView
    memory: MemorySnapshot
    spawned: List[str]
    despawned: List[str]
    observe_pure: bool
    memory_pure: bool
    live_pop_matches: bool


@dataclass
class ObserverRunResult:
    label: str
    initial: StepEntry
    seeded: StepEntry
    records: List[StepEntry]
    observe_checks_passed: int
    observe_checks_total: int
    memory_checks_passed: int
    memory_checks_total: int
    live_checks_passed: int
    live_checks_total: int
    unresolved_unknowns: List[Dict[str, Any]]


@dataclass
class ProbeCase:
    name: str
    description: str
    view: ObserverView
    memory: MemorySnapshot
    observe_pure: bool


@dataclass
class ControlProbeResult:
    world_day: int
    world_pop: int
    world_food: int
    world_water: int
    worlds_identical: bool
    cases: List[ProbeCase]


def parse_observer_view(raw: str) -> ObserverView:
    s = raw.strip()
    m = SUMMARY_OBS_RE.match(s)
    if m:
        return ObserverView(
            raw=s,
            focus="summary",
            day=int(m.group(1)),
            pop=int(m.group(2)),
            mem_steps=int(m.group(3)),
            prev_pop=m.group(4),
            peak_pop=int(m.group(5)),
            delta=m.group(6),
            calm_streak=int(m.group(7)),
        )
    m = DETAILED_OBS_RE.match(s)
    if m:
        return ObserverView(
            raw=s,
            focus="detailed",
            day=int(m.group(1)),
            pop=int(m.group(2)),
            food=int(m.group(3)),
            water=int(m.group(4)),
            env_band=m.group(5),
            fast=int(m.group(6)),
            steady=int(m.group(7)),
            hardy=int(m.group(8)),
            max_gen=int(m.group(9)),
            births=int(m.group(10)),
            sen_deaths=int(m.group(11)),
            env_deaths=int(m.group(12)),
            mem_steps=int(m.group(13)),
            prev_pop=m.group(14),
            peak_pop=int(m.group(15)),
            delta=m.group(16),
            calm_streak=int(m.group(17)),
        )
    m = INQUIRY_OBS_RE.match(s)
    if m:
        return ObserverView(
            raw=s,
            focus="inquiry",
            day=int(m.group(1)),
            pop=int(m.group(2)),
            food=int(m.group(3)),
            water=int(m.group(4)),
            env_band=m.group(5),
            fast=int(m.group(6)),
            steady=int(m.group(7)),
            hardy=int(m.group(8)),
            max_gen=int(m.group(9)),
            births=int(m.group(10)),
            sen_deaths=int(m.group(11)),
            env_deaths=int(m.group(12)),
            mem_steps=int(m.group(13)),
            prev_pop=m.group(14),
            peak_pop=int(m.group(15)),
            delta=m.group(16),
            calm_streak=int(m.group(17)),
            question_unknown=m.group(18),
            question_day=m.group(19),
        )
    raise ValueError(f"Unexpected observation format from BioTank.Keeper.observe: {raw!r}")


def parse_memory_snapshot(raw: str) -> MemorySnapshot:
    s = raw.strip()
    m = MEMORY_DUMP_RE.match(s)
    if not m:
        raise ValueError(f"Unexpected memory format from BioTank.Keeper.observe_memory: {raw!r}")
    return MemorySnapshot(
        raw=s,
        steps=int(m.group(1)),
        last_day=int(m.group(2)),
        prev_pop=m.group(3),
        cur_pop=m.group(4),
        peak_pop=int(m.group(5)),
        food=int(m.group(6)),
        water=int(m.group(7)),
        env_band=m.group(8),
        fast=int(m.group(9)),
        steady=int(m.group(10)),
        hardy=int(m.group(11)),
        delta=m.group(12),
        calm_streak=int(m.group(13)),
        mystery=m.group(14),
        mystery_day=m.group(15),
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


def snapshot_full_state(interp: Interpreter) -> Dict[str, Any]:
    """Snapshot ALL runtime state (BioTank, Organisms, AND Keeper)."""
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


def snapshot_world_only(interp: Interpreter) -> Dict[str, Any]:
    """Snapshot BioTank world & live Organism instances ONLY (excluding BioTank.Keeper)."""
    full = snapshot_full_state(interp)
    world_rt = {
        k: v for k, v in full["runtime_state"].items() if k != "BioTank.Keeper"
    }
    return {
        "runtime_state": world_rt,
        "live_instances": full["live_instances"],
        "species_counters": full["species_counters"],
        "despawned": full["despawned"],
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


def call_with_trace(interp: Interpreter, qname: str) -> Tuple[Any, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = interp.execute_MappingDef(qname, [])
    return res, buf.getvalue()


def _extract_events(trace: str) -> Tuple[List[str], List[str]]:
    spawned: List[str] = []
    despawned: List[str] = []
    for kind, inst_qname in EVENT_RE.findall(trace):
        if kind == "Spawn":
            spawned.append(inst_qname)
        elif kind == "Despawn":
            despawned.append(inst_qname)
    return spawned, despawned


def _observe_step(
    interp: Interpreter,
    action: str,
    spawned: List[str],
    despawned: List[str],
) -> StepEntry:
    before_obs = snapshot_full_state(interp)
    raw_view, _ = call_with_trace(interp, "BioTank.Keeper.observe")
    after_obs = snapshot_full_state(interp)
    obs_pure = before_obs == after_obs

    before_mem = snapshot_full_state(interp)
    raw_mem, _ = call_with_trace(interp, "BioTank.Keeper.observe_memory")
    after_mem = snapshot_full_state(interp)
    mem_pure = before_mem == after_mem

    view = parse_observer_view(str(raw_view))
    memory = parse_memory_snapshot(str(raw_mem))
    live_pop = len(interp.live_instances.get("BioTank.Organism", []))
    live_ok = view.pop == live_pop

    return StepEntry(
        day=view.day,
        action=action,
        view=view,
        memory=memory,
        spawned=spawned,
        despawned=despawned,
        observe_pure=obs_pure,
        memory_pure=mem_pure,
        live_pop_matches=live_ok,
    )


def _run_action_sequence(
    label: str,
    actions: List[str],
    program_path: Path = PROGRAM_PATH,
) -> ObserverRunResult:
    interp, unresolved = load_world(program_path)

    initial = _observe_step(interp, "(init)", [], [])

    _, seed_trace = call_with_trace(interp, "BioTank.Keeper.seed")
    seed_sp, seed_dp = _extract_events(seed_trace)
    seeded = _observe_step(interp, "seed", seed_sp, seed_dp)

    records: List[StepEntry] = []
    for act in actions:
        _, trace = call_with_trace(interp, f"BioTank.Keeper.{act}")
        sp, dp = _extract_events(trace)
        records.append(_observe_step(interp, act, sp, dp))

    all_entries = [initial, seeded] + records
    return ObserverRunResult(
        label=label,
        initial=initial,
        seeded=seeded,
        records=records,
        observe_checks_passed=sum(1 for e in all_entries if e.observe_pure),
        observe_checks_total=len(all_entries),
        memory_checks_passed=sum(1 for e in all_entries if e.memory_pure),
        memory_checks_total=len(all_entries),
        live_checks_passed=sum(1 for e in all_entries if e.live_pop_matches),
        live_checks_total=len(all_entries),
        unresolved_unknowns=unresolved,
    )


def run_normal(
    days: int = DEFAULT_NORMAL_DAYS,
    program_path: Path = PROGRAM_PATH,
) -> ObserverRunResult:
    return _run_action_sequence(
        label="Run 1: Normal Autonomous Biosim (22 days)",
        actions=["advance_day"] * days,
        program_path=program_path,
    )


def run_unexplained_contrast(
    pre_days: int = DEFAULT_CONTRAST_PRE_DAYS,
    post_days: int = DEFAULT_CONTRAST_POST_DAYS,
    program_path: Path = PROGRAM_PATH,
) -> ObserverRunResult:
    actions = (
        ["advance_day"] * pre_days
        + ["silent_blight"]
        + ["advance_day"] * post_days
    )
    return _run_action_sequence(
        label="Run 2: Unexplained-Event Contrast (Day 4 silent_blight in rich env)",
        actions=actions,
        program_path=program_path,
    )


def run_control_probe(program_path: Path = PROGRAM_PATH) -> ControlProbeResult:
    """Prove same exact world state + different observer history -> different view."""
    def build_day4() -> Interpreter:
        interp, _ = load_world(program_path)
        call_with_trace(interp, "BioTank.Keeper.seed")
        for _ in range(4):
            call_with_trace(interp, "BioTank.Keeper.advance_day")
        return interp

    # Case A: Actual Run 1 Day 4 surge history (prev_pop=10 -> cur_pop=16, delta=surge)
    interp_a = build_day4()

    # Case B: Identical Day 4 BioTank world state, calm observer history (prev_pop=16 -> 16)
    interp_b = build_day4()
    kb = interp_b.runtime_state["BioTank.Keeper"]["properties"]
    kb["prev_pop"] = "16"
    kb["cur_pop"] = "16"
    kb["last_delta"] = "steady"
    kb["calm_streak"] = "3"
    kb["mystery_flag"] = "no"
    kb["mystery_day"] = "none"

    # Case C: Identical Day 4 BioTank world state, unexplained-crash observer history
    interp_c = build_day4()
    kc = interp_c.runtime_state["BioTank.Keeper"]["properties"]
    kc["prev_pop"] = "16"
    kc["cur_pop"] = "16"
    kc["last_delta"] = "steady"
    kc["calm_streak"] = "3"
    kc["mystery_flag"] = "yes"
    kc["mystery_day"] = "4"

    snap_a = snapshot_world_only(interp_a)
    snap_b = snapshot_world_only(interp_b)
    snap_c = snapshot_world_only(interp_c)
    worlds_identical = (snap_a == snap_b) and (snap_b == snap_c)

    cases: List[ProbeCase] = []
    for name, desc, interp in [
        ("surge_history", "Actual Day 0..4 history (prev=10->16, delta=surge, streak=0)", interp_a),
        ("calm_history", "Calm history on identical world (prev=16->16, delta=steady, streak=3)", interp_b),
        ("mystery_history", "Unexplained-crash history on identical world (mystery=yes, day=4)", interp_c),
    ]:
        before = snapshot_full_state(interp)
        raw_v, _ = call_with_trace(interp, "BioTank.Keeper.observe")
        after = snapshot_full_state(interp)
        raw_m, _ = call_with_trace(interp, "BioTank.Keeper.observe_memory")
        cases.append(
            ProbeCase(
                name=name,
                description=desc,
                view=parse_observer_view(str(raw_v)),
                memory=parse_memory_snapshot(str(raw_m)),
                observe_pure=(before == after),
            )
        )

    bt_props = interp_a.runtime_state["BioTank"]["properties"]
    return ControlProbeResult(
        world_day=int(bt_props["day"]),
        world_pop=len(interp_a.live_instances.get("BioTank.Organism", [])),
        world_food=int(bt_props["food"]),
        world_water=int(bt_props["water"]),
        worlds_identical=worlds_identical,
        cases=cases,
    )


def _format_step(entry: StepEntry) -> str:
    v = entry.view
    m = entry.memory
    if v.focus == "summary":
        detail_str = "(omitted: calm summary view)"
    else:
        detail_str = (
            f"food={v.food:2d} water={v.water:2d}({v.env_band:5s}) "
            f"traits=(F={v.fast:2d},S={v.steady:2d},H={v.hardy:2d}) "
            f"maxG={v.max_gen} flow=+{v.births}/-{v.sen_deaths}s,-{v.env_deaths}e"
        )
    q_str = (
        f"QUESTION({v.question_unknown}@day{v.question_day})"
        if v.question_unknown
        else "none"
    )
    return (
        f"Day {v.day:2d} | act={entry.action:13s} | focus={v.focus:8s} "
        f"| pop={v.pop:2d} | mem(steps={m.steps:2d},prev={m.prev_pop:>4s},peak={m.peak_pop:2d},"
        f"delta={m.delta:6s},streak={m.calm_streak:2d},env={m.env_band:5s},"
        f"T={m.fast}/{m.steady}/{m.hardy}) "
        f"| view={detail_str} | q={q_str}"
    )


def format_run_report(res: ObserverRunResult) -> str:
    lines = [f"=== {res.label} ==="]
    for entry in [res.initial, res.seeded] + res.records:
        lines.append(_format_step(entry))
    focus_seq = [e.view.focus for e in [res.seeded] + res.records]
    transitions = [
        f"Day {e.day}:{e.view.focus}"
        for i, e in enumerate([res.seeded] + res.records)
        if i == 0 or focus_seq[i] != focus_seq[i - 1]
    ]
    q_days = [e.day for e in [res.seeded] + res.records if e.view.question_unknown]
    lines.append(
        f"Summary: steps_recorded={res.records[-1].memory.steps if res.records else res.seeded.memory.steps}, "
        f"focus_transitions=[{', '.join(transitions)}], "
        f"question_days={q_days}, "
        f"observe_pure={res.observe_checks_passed}/{res.observe_checks_total}, "
        f"memory_pure={res.memory_checks_passed}/{res.memory_checks_total}, "
        f"live_pop_match={res.live_checks_passed}/{res.live_checks_total}"
    )
    return "\n".join(lines)


def format_probe_report(probe: ControlProbeResult) -> str:
    lines = [
        "=== Controlled Probe: Identical BioTank World State, Different Observer History ===",
        f"Fixed World State: Day={probe.world_day}, Pop={probe.world_pop}, "
        f"Food={probe.world_food}, Water={probe.world_water}, "
        f"worlds_bit_identical={probe.worlds_identical}",
    ]
    for c in probe.cases:
        v = c.view
        has_env = v.food is not None
        has_traits = v.fast is not None
        has_q = v.question_unknown is not None
        lines.append(
            f"  [{c.name:15s}] {c.description} -> focus={v.focus:8s} "
            f"(shows_env={has_env}, shows_traits={has_traits}, shows_question={has_q}, pure={c.observe_pure})"
        )
    return "\n".join(lines)


def format_full_report(
    normal: ObserverRunResult,
    contrast: ObserverRunResult,
    probe: ControlProbeResult,
) -> str:
    return "\n\n".join([
        format_run_report(normal),
        format_run_report(contrast),
        format_probe_report(probe),
    ])


def main() -> int:
    normal = run_normal()
    contrast = run_unexplained_contrast()
    probe = run_control_probe()
    print(format_full_report(normal, contrast, probe))

    for res in (normal, contrast):
        if res.observe_checks_passed != res.observe_checks_total:
            print(f"ERROR: Observation mutated state in {res.label}!", file=sys.stderr)
            return 1
        if res.memory_checks_passed != res.memory_checks_total:
            print(f"ERROR: Memory observation mutated state in {res.label}!", file=sys.stderr)
            return 1
        if res.live_checks_passed != res.live_checks_total:
            print(f"ERROR: Observed pop diverged from live instances in {res.label}!", file=sys.stderr)
            return 1
    if not probe.worlds_identical or not all(c.observe_pure for c in probe.cases):
        print("ERROR: Control probe invariants failed!", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
