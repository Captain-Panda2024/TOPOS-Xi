#!/usr/bin/env python3
"""Acceptance tests for v4 Stage 4 Property-State Aquarium (`aquarium_state.topology`).

Verifies that the rewritten aquarium (using `:=` property updates with persistent
state owned by each container instead of passing a WorldState tuple) reproduces
the exact same outcomes as the original aquarium:
1. `topos.py check`, `verify`, and `ir` pass, enumerating `Aquarium.Keeper.decision`
   (1 declaration + 3 usages) and 0 undeclared names / 0 invalid writes.
2. Aqua Dome (observation-only, no intervention): water drops to 2 on Day 6,
   all 3 fish die (with hunger < 10), and `verify_water_quality()` triggers
   `[Invariant] Violation: water > 2`.
3. Game (external policy based solely on `Keeper.observe()`): all 3 fish survive
   all 20 days with 0 invariant violations, using all 3 actions.
4. Full 20-day reports for both Aqua Dome and Game match `expected_runs.txt`
   from the original aquarium line-for-line!
5. Observation purity: `Aquarium.Keeper.observe()` never mutates any container's
   properties (verified across all 21 observations per run and repeated calls).
6. Ownership write isolation: Keeper attempting to directly write Fish1's
   `hunger` (`Aquarium.Fish1.hunger := "0"`) is statically rejected across
   `check`, `verify`, `c`, and flagged in `ir`.
7. Python/C99 trace parity: 5-day fixed sequence, 20-day fixed game sequence,
   and Day-6 invariant violation halt match byte-for-byte between Python
   Interpreter and compiled C99 (`gcc -std=c99 -Wall -Wextra -pedantic`, 0 warnings),
   with `[Update]` records visible in the runtime trace.

Run: python3 tests/test_aquarium_state.py  (or pytest)
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AQUARIUM_DIR = ROOT / "programs" / "aquarium"
PROGRAM_PATH = AQUARIUM_DIR / "aquarium_state.topology"
EXPECTED_RUNS_PATH = AQUARIUM_DIR / "expected_runs.txt"
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from programs.aquarium.driver_state import (  # noqa: E402
    _call_mapping,
    _load_aquarium,
    _observe_and_verify_pure,
    format_run_report,
    run_aquadome,
    run_game,
)
from src.ast_nodes import ShapeDef, SpaceDef, UnknownDecl  # noqa: E402
from src.ir import ast_to_ir, collect_unresolved, normalize_ast_paths, reconstruct_paths  # noqa: E402
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"


def _run_cli(command: str, target: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "topos.py", command, target],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _extract_runtime(full_stdout: str) -> str:
    idx = full_stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker not found:\n{full_stdout}"
    return full_stdout[idx:]


def _compile_c(gcc_path: str, c_source: str, workdir: Path, stem: str) -> Path:
    c_file = workdir / f"{stem}.c"
    bin_file = workdir / f"{stem}.out"
    c_file.write_text(c_source, encoding="utf-8")
    proc = subprocess.run(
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
    assert proc.returncode == 0, f"gcc failed for {stem}:\n{proc.stderr}"
    assert proc.stderr == "", f"gcc warnings for {stem}:\n{proc.stderr}"
    return bin_file


def _replace_main_block(source: str, new_main: str) -> str:
    idx = source.index("    // Deterministic fixed-intervention run")
    return source[:idx] + new_main + "\n}\n"


def test_check_verify_ir_and_roundtrip():
    assert PROGRAM_PATH.exists(), f"Missing {PROGRAM_PATH}"
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef) and ast[0].name == "Aquarium"
    shapes = [m for m in ast[0].members if isinstance(m, ShapeDef)]
    assert [s.name for s in shapes] == ["Fish1", "Fish2", "Fish3", "Plant", "Keeper"]
    unknowns = [m for m in shapes[-1].members if isinstance(m, UnknownDecl)]
    assert [u.qualified_name for u in unknowns] == ["Aquarium.Keeper.decision"]

    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)

    p_check = _run_cli("check", "programs/aquarium/aquarium_state.topology")
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout
    assert "[Unresolved] unknown declaration 'Aquarium.Keeper.decision'" in p_check.stdout

    p_verify = _run_cli("verify", "programs/aquarium/aquarium_state.topology")
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout

    ir_unres = collect_unresolved(ir)
    assert len(ir_unres) == 4, ir_unres
    assert all(u["declared"] is True and u["qualified_name"] == "Aquarium.Keeper.decision" for u in ir_unres)

    p_ir = _run_cli("ir", "programs/aquarium/aquarium_state.topology")
    assert p_ir.returncode == 0, p_ir.stderr
    assert json.loads(p_ir.stdout)["unresolved"] == ir_unres


def test_aquadome_and_game_reproduce_original_outcomes():
    ad = run_aquadome(days=20)
    assert not ad.all_survived
    assert ad.first_death_day == 6
    assert ad.first_invariant_violation_day == 6
    assert ad.records[5].observation.water == 2
    assert ad.records[5].observation.alive_count == 0
    assert all(f.hunger < 10 for f in ad.records[5].observation.fishes)
    assert "[Invariant] Violation: water > 2" in (ad.records[5].water_invariant_error or "")
    assert ad.observe_checks_passed == ad.observe_checks_total == 21

    gm = run_game(days=20)
    assert gm.all_survived
    assert gm.first_death_day is None
    assert gm.first_invariant_violation_day is None
    assert {r.action for r in gm.records} == {"do_nothing", "change_water", "feed"}
    assert gm.records[-1].observation.day == 20
    assert gm.records[-1].observation.plant_growth == 10
    assert gm.records[-1].observation.alive_count == 3
    assert gm.observe_checks_passed == gm.observe_checks_total == 21

    # Exact line-for-line match against original aquarium's expected_runs.txt
    expected = EXPECTED_RUNS_PATH.read_text(encoding="utf-8")
    combined = format_run_report(ad) + "\n\n" + format_run_report(gm) + "\n"
    assert combined == expected

    # CLI driver output matches too
    p = subprocess.run(
        [sys.executable, "programs/aquarium/driver_state.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout == expected


def test_observation_purity_and_persistence():
    interp, _ = _load_aquarium(PROGRAM_PATH)
    obs1, ok1 = _observe_and_verify_pure(interp)
    obs2, ok2 = _observe_and_verify_pure(interp)
    assert ok1 and ok2 and obs1 == obs2

    _call_mapping(interp, "Aquarium.tick_day")
    obs3, ok3 = _observe_and_verify_pure(interp)
    obs4, ok4 = _observe_and_verify_pure(interp)
    assert ok3 and ok4 and obs3 == obs4
    assert obs3.day == 1 and obs3.water == 8


def test_ownership_write_isolation_in_aquarium():
    """Keeper cannot directly write Fish1's private property `hunger`."""
    src = PROGRAM_PATH.read_text(encoding="utf-8")
    broken = src.replace(
        "Aquarium.Fish1.eat() ->",
        'Aquarium.Fish1.hunger := "0" ->',
        1,
    )
    assert broken != src

    with tempfile.TemporaryDirectory() as tmp:
        fpath = Path(tmp) / "illegal_write.topology"
        fpath.write_text(broken, encoding="utf-8")
        for cmd in ("check", "verify", "c"):
            p = _run_cli(cmd, str(fpath))
            assert p.returncode == 1, f"{cmd} must reject cross-container write"
            assert "Access Error" in (p.stdout + p.stderr), p.stdout + p.stderr
        p_ir = _run_cli("ir", str(fpath))
        assert p_ir.returncode == 0
        unres = json.loads(p_ir.stdout)["unresolved"]
        assert any(u["kind"] == "invalid_write" and u["step"] == "Aquarium.Fish1.hunger" for u in unres), unres


def test_python_c_parity_and_invariant_halt():
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    src = PROGRAM_PATH.read_text(encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # 1. Delivered aquarium_state.topology (5-day fixed sequence)
        p_run = _run_cli("run", "programs/aquarium/aquarium_state.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "[Update] Aquarium.day: 0 -> 1" in py_rt
        assert "[Update] Aquarium.Plant.growth: 1 -> 2" in py_rt
        assert "[Update] Aquarium.water: 10 -> 8" in py_rt
        assert "[Update] Aquarium.Fish1.hunger: 1 -> 2" in py_rt

        p_c = _run_cli("c", "programs/aquarium/aquarium_state.topology")
        assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
        bin_main = _compile_c(gcc_path, p_c.stdout, wd, "aquarium_state_main")
        c_run = subprocess.run([str(bin_main)], capture_output=True, text=True, timeout=30)
        assert c_run.returncode == 0 and c_run.stderr == "", c_run.stderr
        assert c_run.stdout == py_rt, "aquarium_state.topology Python/C mismatch"
        n_bytes_5 = len(c_run.stdout)

        # 2. Full 20-day fixed game sequence in Python and C
        gm = run_game(days=20)
        steps = ["            Aquarium.Keeper.observe()"]
        for rec in gm.records:
            steps.append(f"            Aquarium.Keeper.{rec.action}() -> tick_day()")
        steps.append("            verify_water_quality()")
        steps.append("            Aquarium.Keeper.observe()")
        game20_main = (
            "    mapping main() {\n"
            "        path {\n"
            + " ->\n".join(steps)
            + "\n        }\n"
            "    }"
        )
        f20 = wd / "game_state_20days.topology"
        f20.write_text(_replace_main_block(src, game20_main), encoding="utf-8")

        p20_run = _run_cli("run", str(f20))
        assert p20_run.returncode == 0, p20_run.stdout + p20_run.stderr
        py20_rt = _extract_runtime(p20_run.stdout)
        assert "TOKEN(Day: 20)" in py20_rt
        assert "TOKEN(NeonTetra: (5, alive))" in py20_rt
        assert "TOKEN(Guppy: (6, alive))" in py20_rt
        assert "TOKEN(Platy: (5, alive))" in py20_rt

        p20_c = _run_cli("c", str(f20))
        assert p20_c.returncode == 0 and p20_c.stderr == "", p20_c.stderr
        bin20 = _compile_c(gcc_path, p20_c.stdout, wd, "game_state_20days")
        c20_run = subprocess.run([str(bin20)], capture_output=True, text=True, timeout=30)
        assert c20_run.returncode == 0 and c20_run.stderr == "", c20_run.stderr
        assert c20_run.stdout == py20_rt, "20-day property-state game Python/C mismatch"
        n_bytes_20 = len(c20_run.stdout)

        # 3. Day-6 Aqua Dome invariant violation halts BOTH Python and C
        inv_main = """\
    mapping main() {
        path {
            tick_day() ->
            tick_day() ->
            tick_day() ->
            tick_day() ->
            tick_day() ->
            tick_day() ->
            verify_water_quality()
        }
    }"""
        finv = wd / "aquadome_state_inv_day6.topology"
        finv.write_text(_replace_main_block(src, inv_main), encoding="utf-8")

        pinv_run = _run_cli("run", str(finv))
        assert pinv_run.returncode != 0
        assert "[Invariant] Violation: water > 2" in (pinv_run.stdout + pinv_run.stderr)

        pinv_c = _run_cli("c", str(finv))
        assert pinv_c.returncode == 0 and pinv_c.stderr == "", pinv_c.stderr
        bin_inv = _compile_c(gcc_path, pinv_c.stdout, wd, "aquadome_state_inv_day6")
        cinv_run = subprocess.run([str(bin_inv)], capture_output=True, text=True, timeout=30)
        assert cinv_run.returncode != 0
        assert "[Invariant] Violation: water > 2" in cinv_run.stderr

    return n_bytes_5, n_bytes_20


if __name__ == "__main__":
    test_check_verify_ir_and_roundtrip()
    test_aquadome_and_game_reproduce_original_outcomes()
    test_observation_purity_and_persistence()
    test_ownership_write_isolation_in_aquarium()
    n5, n20 = test_python_c_parity_and_invariant_halt()
    print(
        f"aquarium_state: check/verify/ir(unknown=4,undeclared=0) OK, "
        f"aquadome(death=Day 6, inv=Day 6, pure=21/21) OK, "
        f"game(20d all survived, pure=21/21) OK, matches expected_runs OK, "
        f"write-isolation OK, C parity OK (5-day {n5} bytes, 20-day {n20} bytes exact), "
        f"Day-6 C invariant halt OK"
    )
