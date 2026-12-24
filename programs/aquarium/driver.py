#!/usr/bin/env python3
"""Driver for TOPOS-Xi Real Program #2: Tropical Fish Aquarium.

Executes programs/aquarium/aquarium.topology using the real TOPOS-Xi Lexer,
Parser, SemanticAnalyzer, and Interpreter (no simulation logic is bypassed or
re-implemented in Python):
  - All state transitions happen inside TOPOS-Xi mappings (`init_world`,
    `tick_day`, `Keeper.feed`, `Keeper.change_water`, `Keeper.do_nothing`).
  - All state views come strictly through `Aquarium.Keeper.observe`.
  - Observation non-mutation is verified before and after every `observe` call.
  - External player decisions (resolving `Aquarium.Keeper.decision`) inspect
    ONLY the observation returned by `Aquarium.Keeper.observe`.

Modes:
  1. aquadome (observation-only): no Keeper intervention (input point closed).
     Fish die when water quality deteriorates below the lower bound (wq <= 2).
  2. game: driver supplies one Keeper intervention per day using a simple
     policy; all 3 fish survive all 20 days without invariant violation.

Run:
  python3 programs/aquarium/driver.py [--mode both|aquadome|game] [--days 20] [--check-c-parity]
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import io
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
PROGRAM_PATH = Path(__file__).resolve().parent / "aquarium.topology"
STDLIB_DIR = ROOT / "src" / "stdlib"
RUNTIME_DIR = ROOT / "src" / "runtime"

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.compiler import Interpreter, Lexer, Pair, Parser, SemanticAnalyzer  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"

OBS_RE = re.compile(
    r"^TOKEN\(Keeper:\s*\(\("
    r"TOKEN\(Day:\s*(\d+)\),\s*\("
    r"TOKEN\(Water:\s*(\d+)\),\s*"
    r"TOKEN\(Anubias:\s*(\d+)\)\)\),\s*\("
    r"TOKEN\(NeonTetra:\s*\((\d+),\s*(alive|dead)\)\),\s*\("
    r"TOKEN\(Guppy:\s*\((\d+),\s*(alive|dead)\)\),\s*"
    r"TOKEN\(Platy:\s*\((\d+),\s*(alive|dead)\)\)\)\)\)\)$"
)


@dataclass(frozen=True)
class FishView:
    species: str
    hunger: int
    alive: bool


@dataclass(frozen=True)
class Observation:
    raw: str
    day: int
    water: int
    plant_growth: int
    fishes: Tuple[FishView, FishView, FishView]

    @property
    def alive_count(self) -> int:
        return sum(1 for f in self.fishes if f.alive)

    @property
    def all_alive(self) -> bool:
        return all(f.alive for f in self.fishes)

    @property
    def max_hunger(self) -> int:
        return max(f.hunger for f in self.fishes)


@dataclass
class DayRecord:
    day: int
    action: str
    observation: Observation
    water_invariant_ok: bool
    water_invariant_error: Optional[str]
    observe_preserved_state: bool


@dataclass
class RunResult:
    mode: str
    days: int
    initial: Observation
    records: List[DayRecord]
    first_death_day: Optional[int]
    first_invariant_violation_day: Optional[int]
    all_survived: bool
    observe_checks_passed: int
    observe_checks_total: int
    unresolved_unknowns: List[Dict[str, Any]]


def parse_observation(raw: str) -> Observation:
    m = OBS_RE.match(raw.strip())
    if not m:
        raise ValueError(f"Unexpected observation format from Aquarium.Keeper.observe: {raw!r}")
    day = int(m.group(1))
    water = int(m.group(2))
    plant = int(m.group(3))
    fishes = (
        FishView("NeonTetra", int(m.group(4)), m.group(5) == "alive"),
        FishView("Guppy", int(m.group(6)), m.group(7) == "alive"),
        FishView("Platy", int(m.group(8)), m.group(9) == "alive"),
    )
    return Observation(raw=raw, day=day, water=water, plant_growth=plant, fishes=fishes)


def _snapshot_value(val: Any) -> Any:
    if isinstance(val, Pair):
        return ("Pair", _snapshot_value(val.left), _snapshot_value(val.right))
    if isinstance(val, dict):
        return {k: _snapshot_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_snapshot_value(x) for x in val]
    return val


def _snapshot_runtime_state(interp: Interpreter) -> Dict[str, Dict[str, Any]]:
    snap: Dict[str, Dict[str, Any]] = {}
    for k, entry in interp.runtime_state.items():
        snap[k] = {
            "properties": {pk: _snapshot_value(pv) for pk, pv in entry.get("properties", {}).items()}
        }
    return snap


def _load_aquarium(program_path: Path = PROGRAM_PATH) -> Tuple[Interpreter, List[Dict[str, Any]]]:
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


def _call_mapping(interp: Interpreter, qname: str, args: Optional[List[Any]] = None) -> Any:
    with contextlib.redirect_stdout(io.StringIO()):
        return interp.execute_MappingDef(qname, args or [])


def _observe_and_verify_pure(interp: Interpreter, world_state: Any) -> Tuple[Observation, bool]:
    before_cv = _snapshot_value(world_state)
    before_rt = _snapshot_runtime_state(interp)
    raw = _call_mapping(interp, "Aquarium.Keeper.observe", [world_state])
    after_cv = _snapshot_value(world_state)
    after_rt = _snapshot_runtime_state(interp)
    preserved = (before_cv == after_cv) and (before_rt == after_rt)
    return parse_observation(str(raw)), preserved


def _check_water_invariant(interp: Interpreter, water_str: str) -> Tuple[bool, Optional[str]]:
    try:
        _call_mapping(interp, "Aquarium.verify_water_quality", [water_str])
        return True, None
    except RuntimeError as exc:
        return False, str(exc)


def choose_keeper_action(obs: Observation) -> str:
    """Simple external policy resolving Aquarium.Keeper.decision from observation only."""
    if obs.water <= 5:
        return "change_water"
    if obs.max_hunger >= 5:
        return "feed"
    return "do_nothing"


def run_simulation(mode: str, days: int = 20, program_path: Path = PROGRAM_PATH) -> RunResult:
    if mode not in ("aquadome", "game"):
        raise ValueError(f"Unsupported mode: {mode!r}")

    interp, unresolved = _load_aquarium(program_path)
    world_state = _call_mapping(interp, "Aquarium.init_world")

    obs_checks_passed = 0
    obs_checks_total = 0

    initial_obs, ok0 = _observe_and_verify_pure(interp, world_state)
    obs_checks_total += 1
    if ok0:
        obs_checks_passed += 1

    records: List[DayRecord] = []
    first_death_day: Optional[int] = None
    first_inv_day: Optional[int] = None

    current_obs = initial_obs
    for _ in range(days):
        if mode == "aquadome":
            # Observation-only: input point is closed; Keeper never intervenes.
            action = "(none)"
        else:
            # Game: resolve Aquarium.Keeper.decision externally from observation only.
            action = choose_keeper_action(current_obs)
            world_state = _call_mapping(interp, f"Aquarium.Keeper.{action}", [world_state])

        world_state = _call_mapping(interp, "Aquarium.tick_day", [world_state])
        post_obs, obs_ok = _observe_and_verify_pure(interp, world_state)
        obs_checks_total += 1
        if obs_ok:
            obs_checks_passed += 1

        inv_ok, inv_err = _check_water_invariant(interp, str(post_obs.water))
        if not post_obs.all_alive and first_death_day is None:
            first_death_day = post_obs.day
        if not inv_ok and first_inv_day is None:
            first_inv_day = post_obs.day

        records.append(
            DayRecord(
                day=post_obs.day,
                action=action,
                observation=post_obs,
                water_invariant_ok=inv_ok,
                water_invariant_error=inv_err,
                observe_preserved_state=obs_ok,
            )
        )
        current_obs = post_obs

    return RunResult(
        mode=mode,
        days=days,
        initial=initial_obs,
        records=records,
        first_death_day=first_death_day,
        first_invariant_violation_day=first_inv_day,
        all_survived=records[-1].observation.all_alive if records else initial_obs.all_alive,
        observe_checks_passed=obs_checks_passed,
        observe_checks_total=obs_checks_total,
        unresolved_unknowns=unresolved,
    )


def run_aquadome(days: int = 20) -> RunResult:
    return run_simulation("aquadome", days=days)


def run_game(days: int = 20) -> RunResult:
    return run_simulation("game", days=days)


def format_observation_line(day: int, action: str, obs: Observation, inv_ok: bool) -> str:
    fish_parts = [
        f"{f.species}(h={f.hunger},{'ALIVE' if f.alive else 'DEAD'})"
        for f in obs.fishes
    ]
    inv_tag = "OK" if inv_ok else "VIOLATION(wq<=2)"
    return (
        f"Day {day:2d} | act={action:12s} | water={obs.water:2d} | plant={obs.plant_growth:2d} | "
        f"{' '.join(fish_parts)} | inv={inv_tag}"
    )


def format_run_report(res: RunResult) -> str:
    title = (
        "Run 1: Aqua Dome (Observation-Only / Input Point Closed)"
        if res.mode == "aquadome"
        else "Run 2: Game (Keeper Interventions via External Policy)"
    )
    lines = [
        f"=== {title} ===",
        format_observation_line(res.initial.day, "(init)", res.initial, True),
    ]
    for rec in res.records:
        lines.append(
            format_observation_line(rec.day, rec.action, rec.observation, rec.water_invariant_ok)
        )
    lines.append(
        f"Summary ({res.mode}): days={res.days}, all_survived={res.all_survived}, "
        f"first_death_day={res.first_death_day}, "
        f"first_invariant_violation_day={res.first_invariant_violation_day}, "
        f"observe_pure={res.observe_checks_passed}/{res.observe_checks_total}"
    )
    return "\n".join(lines)


def verify_python_c_parity(program_path: Path = PROGRAM_PATH) -> Tuple[bool, int, str]:
    """Verify byte-for-byte Python Interpreter vs compiled C99 runtime trace parity."""
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        return False, 0, "gcc not found in PATH"

    rel = str(program_path)
    p_run = subprocess.run(
        [sys.executable, "topos.py", "run", rel],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if p_run.returncode != 0:
        return False, 0, f"topos.py run failed:\n{p_run.stdout}\n{p_run.stderr}"
    idx = p_run.stdout.find(RUNTIME_MARKER)
    if idx == -1:
        return False, 0, "runtime marker missing from topos.py run output"
    py_rt = p_run.stdout[idx:]

    p_c = subprocess.run(
        [sys.executable, "topos.py", "c", rel],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if p_c.returncode != 0 or p_c.stderr != "":
        return False, 0, f"topos.py c failed:\n{p_c.stderr}"

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        c_file = wd / "aquarium.c"
        bin_file = wd / "aquarium.out"
        c_file.write_text(p_c.stdout, encoding="utf-8")
        comp = subprocess.run(
            [
                gcc_path,
                "-std=c99",
                "-Wall",
                "-Wextra",
                "-pedantic",
                f"-I{RUNTIME_DIR}",
                str(c_file),
                "-o",
                str(bin_file),
                "-lm",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if comp.returncode != 0 or comp.stderr != "":
            return False, 0, f"gcc failed/warned:\n{comp.stderr}"
        c_run = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
        if c_run.returncode != 0 or c_run.stderr != "":
            return False, 0, f"C binary failed:\n{c_run.stderr}"
        if c_run.stdout != py_rt:
            return False, 0, f"trace mismatch: py={len(py_rt)} bytes, c={len(c_run.stdout)} bytes"
        return True, len(c_run.stdout), "exact byte-for-byte match (0 gcc warnings)"


def main() -> int:
    parser = argparse.ArgumentParser(description="TOPOS-Xi Aquarium Driver")
    parser.add_argument(
        "--mode",
        choices=["both", "aquadome", "game"],
        default="both",
        help="Simulation mode to execute",
    )
    parser.add_argument("--days", type=int, default=20, help="Number of days to simulate (default: 20)")
    parser.add_argument(
        "--check-c-parity",
        action="store_true",
        help="Also verify Python vs C99 runtime trace parity on aquarium.topology",
    )
    args = parser.parse_args()

    modes = ["aquadome", "game"] if args.mode == "both" else [args.mode]
    for i, m in enumerate(modes):
        if i > 0:
            print()
        res = run_simulation(m, days=args.days)
        print(format_run_report(res))
        if res.observe_checks_passed != res.observe_checks_total:
            print("ERROR: Observation mutated state!", file=sys.stderr)
            return 1

    if args.check_c_parity:
        ok, nbytes, detail = verify_python_c_parity()
        print(f"\n=== Python/C99 Parity Check ===\nstatus={'OK' if ok else 'FAIL'} ({nbytes} bytes, {detail})")
        if not ok:
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
