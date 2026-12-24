#!/usr/bin/env python3
"""Real Program #2 acceptance tests: Tropical Fish Aquarium (v4).

Verifies AQUARIUM_SPEC.md criteria 1-4 and self-verification checks:
1. `topos.py check`, `verify`, and `ir` pass on `programs/aquarium/aquarium.topology`,
   enumerating `Aquarium.Keeper.decision` (declaration + 3 usages) as unresolved
   and reporting 0 undeclared names.
2. Aqua Dome (observation-only, no intervention) run: fish die from water quality
   deterioration on Day 6 (`water = 2 <= 2`, hunger < 10) and `verify_water_quality`
   triggers `[Invariant] Violation: wq > 2`.
3. Game run (external policy resolving Keeper's decision, <= 1 intervention/day):
   all 3 fish survive all 20 days with 0 invariant violations, using all 3 actions.
4. Observation purity: every `Aquarium.Keeper.observe` call leaves both `cv`
   state and Interpreter `runtime_state` unchanged (21/21 in each run).
5. Same world switches between Game (with input point) and Aqua Dome (without
   input point) purely by `Keeper` declaration difference (0 unresolved unknowns
   when input point is omitted, Day 6 fish death observed, Python/C parity).
6. Deterministic fixed-intervention execution matches byte-for-byte between
   Python Interpreter and compiled C99 (`gcc -std=c99 -Wall -Wextra -pedantic`,
   0 warnings): tested on `aquarium.topology` (5-day fixed sequence), a full
   20-day fixed game sequence, and a Day-6 invariant-violation halt in both
   Python and C.
7. Ownership isolation check: direct external property read from `Keeper` into
   `Fish1` is statically rejected by `check`, `verify`, and `c`.
8. Driver CLI output reproduces `programs/aquarium/expected_runs.txt`.

Run: python3 tests/test_aquarium.py  (or pytest)
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AQUARIUM_DIR = ROOT / "programs" / "aquarium"
PROGRAM_PATH = AQUARIUM_DIR / "aquarium.topology"
EXPECTED_RUNS_PATH = AQUARIUM_DIR / "expected_runs.txt"
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from programs.aquarium.driver import (  # noqa: E402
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


class _SkipTest(Exception):
    """Internal skip sentinel when running standalone without pytest."""


def _skip(reason: str) -> None:
    try:
        import pytest  # type: ignore
    except ImportError:
        raise _SkipTest(reason)
    pytest.skip(reason)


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
    assert idx != -1, f"Runtime marker not found in output:\n{full_stdout}"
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
    assert proc.stderr == "", f"gcc produced warnings for {stem}:\n{proc.stderr}"
    return bin_file


def _replace_main_block(source: str, new_main: str) -> str:
    idx = source.index("    // Deterministic fixed-intervention run")
    return source[:idx] + new_main + "\n}\n"


def test_check_verify_ir_and_unresolved_unknown():
    """Criterion 1: check/verify/ir succeed and enumerate Aquarium.Keeper.decision as unresolved."""
    assert PROGRAM_PATH.exists(), f"Missing {PROGRAM_PATH}"
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    # AST & IR structure + round-trip
    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef) and ast[0].name == "Aquarium"
    shapes = [m for m in ast[0].members if isinstance(m, ShapeDef)]
    assert [s.name for s in shapes] == ["Fish1", "Fish2", "Fish3", "Plant", "Keeper"]
    keeper = shapes[-1]
    unknowns = [m for m in keeper.members if isinstance(m, UnknownDecl)]
    assert [u.qualified_name for u in unknowns] == ["Aquarium.Keeper.decision"]

    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)

    # CLI check
    p_check = _run_cli("check", "programs/aquarium/aquarium.topology")
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout
    assert "[Unresolved] unknown declaration 'Aquarium.Keeper.decision'" in p_check.stdout
    assert "in 'Aquarium.Keeper.feed'" in p_check.stdout
    assert "in 'Aquarium.Keeper.change_water'" in p_check.stdout
    assert "in 'Aquarium.Keeper.do_nothing'" in p_check.stdout

    # CLI verify
    p_verify = _run_cli("verify", "programs/aquarium/aquarium.topology")
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout
    assert "[Verify][Unresolved] unknown declaration 'Aquarium.Keeper.decision'" in p_verify.stdout

    # CLI ir & API collect_unresolved: ONLY declared Aquarium.Keeper.decision, 0 undeclared
    ir_unres = collect_unresolved(ir)
    assert len(ir_unres) == 4, ir_unres
    assert all(u["declared"] is True and u["qualified_name"] == "Aquarium.Keeper.decision" for u in ir_unres)
    assert [u["kind"] for u in ir_unres] == [
        "unknown_decl",
        "unknown_usage",
        "unknown_usage",
        "unknown_usage",
    ]
    p_ir = _run_cli("ir", "programs/aquarium/aquarium.topology")
    assert p_ir.returncode == 0, p_ir.stderr
    payload = json.loads(p_ir.stdout)
    assert payload["unresolved"] == ir_unres


def test_aquadome_observation_only_death_day():
    """Criterion 2 (Aqua Dome): no intervention -> fish die from water deterioration on Day 6."""
    res = run_aquadome(days=20)
    assert res.initial.day == 0
    assert res.initial.water == 10
    assert res.initial.plant_growth == 1
    assert res.initial.all_alive

    assert not res.all_survived
    assert res.first_death_day == 6, f"Expected death on Day 6, got {res.first_death_day}"
    assert res.first_invariant_violation_day == 6

    # Days 1..5: all alive, water > 2
    for rec in res.records[:5]:
        assert rec.action == "(none)"
        assert rec.observation.all_alive, f"Day {rec.day} unexpectedly had dead fish"
        assert rec.observation.water > 2
        assert rec.water_invariant_ok
        assert rec.observe_preserved_state

    # Day 6: water hits 2 (<= 2), all 3 fish die while hunger < 10 (proves water-caused death)
    day6 = res.records[5]
    assert day6.day == 6
    assert day6.observation.water == 2
    assert day6.observation.alive_count == 0
    assert all(f.hunger < 10 for f in day6.observation.fishes), day6.observation.fishes
    assert not day6.water_invariant_ok
    assert day6.water_invariant_error is not None
    assert "[Invariant] Violation: wq > 2" in day6.water_invariant_error

    # Observation never mutates state across all 21 observations (Day 0..20)
    assert res.observe_checks_passed == res.observe_checks_total == 21


def test_game_run_20_days_all_survive():
    """Criterion 2 (Game): daily keeper interventions keep all 3 fish alive for 20 days."""
    res = run_game(days=20)
    assert res.all_survived
    assert res.first_death_day is None
    assert res.first_invariant_violation_day is None
    assert len(res.records) == 20

    actions_used = {rec.action for rec in res.records}
    assert actions_used == {"do_nothing", "change_water", "feed"}, actions_used

    for rec in res.records:
        assert rec.observation.all_alive, f"Fish died on Day {rec.day}"
        assert rec.observation.water > 2, f"Unsafe water on Day {rec.day}"
        assert rec.water_invariant_ok, rec.water_invariant_error
        assert rec.observe_preserved_state

    # Plant reaches full growth (10) and all 3 fish alive on Day 20
    day20 = res.records[-1].observation
    assert day20.day == 20
    assert day20.plant_growth == 10
    assert day20.alive_count == 3

    # Observation never mutates state across all 21 observations (Day 0..20)
    assert res.observe_checks_passed == res.observe_checks_total == 21


def test_observation_idempotence_and_state_invariance():
    """Criterion 3: repeated observation through Keeper.observe returns identical view and mutates nothing."""
    interp, _ = _load_aquarium(PROGRAM_PATH)
    world = _call_mapping(interp, "Aquarium.init_world")

    obs1, ok1 = _observe_and_verify_pure(interp, world)
    obs2, ok2 = _observe_and_verify_pure(interp, world)
    assert ok1 and ok2
    assert obs1 == obs2

    world = _call_mapping(interp, "Aquarium.tick_day", [world])
    obs3, ok3 = _observe_and_verify_pure(interp, world)
    obs4, ok4 = _observe_and_verify_pure(interp, world)
    assert ok3 and ok4
    assert obs3 == obs4
    assert obs3.day == 1 and obs3.water == 8


def test_same_world_declaration_switch_aquadome_vs_game():
    """Same world becomes pure Aqua Dome (0 unresolved unknowns) by removing Keeper's input point."""
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    # Strip ONLY `unknown decision` and intervention mappings from Keeper, leaving Keeper.observe
    # and the entire Aquarium / Fish1..3 / Plant world untouched.
    no_input_src = re.sub(
        r"\n\s*// Input point modeled as a declared unknown.*?unknown decision\n",
        "\n",
        src,
        count=1,
        flags=re.DOTALL,
    )
    no_input_src = re.sub(
        r"\n\s*// Intervention 1:.*?// --- World Initialization",
        "\n    }\n\n    // --- World Initialization",
        no_input_src,
        count=1,
        flags=re.DOTALL,
    )
    assert "\n        unknown decision\n" not in no_input_src
    assert "mapping feed(" not in no_input_src
    assert "mapping observe(" in no_input_src

    wtype = "(String * (String * String)) * ((String * String) * ((String * String) * (String * String)))"
    aquadome_main = f"""\
    mapping main() {{
        properties {{
            w0: {wtype} = init_world()
            w1: {wtype} = tick_day(w0)
            w2: {wtype} = tick_day(w1)
            w3: {wtype} = tick_day(w2)
            w4: {wtype} = tick_day(w3)
            w5: {wtype} = tick_day(w4)
            w6: {wtype} = tick_day(w5)
            obs6: String = Aquarium.Keeper.observe(w6)
        }}
        path {{
            obs6
        }}
    }}"""
    aquadome_src = _replace_main_block(no_input_src, aquadome_main)

    gcc_path = shutil.which("gcc")
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        fpath = wd / "aquadome_decl.topology"
        fpath.write_text(aquadome_src, encoding="utf-8")

        p_check = _run_cli("check", str(fpath))
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "[Unresolved]" not in p_check.stdout

        p_ir = _run_cli("ir", str(fpath))
        assert p_ir.returncode == 0, p_ir.stderr
        assert json.loads(p_ir.stdout)["unresolved"] == []

        p_verify = _run_cli("verify", str(fpath))
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli("run", str(fpath))
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "TOKEN(Water: 2)" in py_rt
        assert "TOKEN(NeonTetra: (7, dead))" in py_rt
        assert "TOKEN(Guppy: (8, dead))" in py_rt
        assert "TOKEN(Platy: (7, dead))" in py_rt

        if gcc_path is not None:
            p_c = _run_cli("c", str(fpath))
            assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
            bin_f = _compile_c(gcc_path, p_c.stdout, wd, "aquadome_decl")
            c_run = subprocess.run([str(bin_f)], capture_output=True, text=True, timeout=30)
            assert c_run.returncode == 0 and c_run.stderr == "", c_run.stderr
            assert c_run.stdout == py_rt


def test_python_c_parity_fixed_sequences_and_invariant_halt():
    """Deliverable 3: byte-for-byte Python/C trace parity on fixed sequences + Day-6 invariant halt."""
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        _skip("gcc not found in PATH; skipping aquarium C parity tests")

    src = PROGRAM_PATH.read_text(encoding="utf-8")
    wtype = "(String * (String * String)) * ((String * String) * ((String * String) * (String * String)))"

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # 1. Delivered aquarium.topology (5-day fixed intervention sequence)
        p_run = _run_cli("run", "programs/aquarium/aquarium.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)

        p_c = _run_cli("c", "programs/aquarium/aquarium.topology")
        assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
        bin_main = _compile_c(gcc_path, p_c.stdout, wd, "aquarium_main")
        c_run = subprocess.run([str(bin_main)], capture_output=True, text=True, timeout=30)
        assert c_run.returncode == 0 and c_run.stderr == "", c_run.stderr
        assert c_run.stdout == py_rt, "aquarium.topology Python/C mismatch"
        n_bytes_main = len(c_run.stdout)

        # 2. Full 20-day fixed game sequence (from run_game(20)) in Python & C
        game_res = run_game(days=20)
        step_lines = [f"            w0: {wtype} = init_world()"]
        for rec in game_res.records:
            prev = rec.day - 1
            step_lines.append(
                f"            w{rec.day}: {wtype} = tick_day(Aquarium.Keeper.{rec.action}(w{prev}))"
            )
        step_lines.append("            wq20: String = verify_water_quality(fst(snd(fst(w20))))")
        step_lines.append("            obs20: String = Aquarium.Keeper.observe(w20)")
        game20_main = (
            "    mapping main() {\n"
            "        properties {\n"
            + "\n".join(step_lines)
            + "\n        }\n"
            "        path {\n"
            "            obs20\n"
            "        }\n"
            "    }"
        )
        f20 = wd / "game_20days.topology"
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
        bin20 = _compile_c(gcc_path, p20_c.stdout, wd, "game_20days")
        c20_run = subprocess.run([str(bin20)], capture_output=True, text=True, timeout=30)
        assert c20_run.returncode == 0 and c20_run.stderr == "", c20_run.stderr
        assert c20_run.stdout == py20_rt, "20-day fixed game Python/C mismatch"
        n_bytes_20 = len(c20_run.stdout)

        # 3. Day-6 Aqua Dome invariant violation halts BOTH Python and C with `[Invariant] Violation: wq > 2`
        inv_main = f"""\
    mapping main() {{
        properties {{
            w0: {wtype} = init_world()
            w1: {wtype} = tick_day(w0)
            w2: {wtype} = tick_day(w1)
            w3: {wtype} = tick_day(w2)
            w4: {wtype} = tick_day(w3)
            w5: {wtype} = tick_day(w4)
            w6: {wtype} = tick_day(w5)
            wq6: String = verify_water_quality(fst(snd(fst(w6))))
        }}
        path {{
            wq6
        }}
    }}"""
        finv = wd / "aquadome_inv_day6.topology"
        finv.write_text(_replace_main_block(src, inv_main), encoding="utf-8")

        pinv_run = _run_cli("run", str(finv))
        assert pinv_run.returncode != 0
        assert "[Invariant] Violation: wq > 2" in (pinv_run.stdout + pinv_run.stderr)

        pinv_c = _run_cli("c", str(finv))
        assert pinv_c.returncode == 0 and pinv_c.stderr == "", pinv_c.stderr
        bin_inv = _compile_c(gcc_path, pinv_c.stdout, wd, "aquadome_inv_day6")
        cinv_run = subprocess.run([str(bin_inv)], capture_output=True, text=True, timeout=30)
        assert cinv_run.returncode != 0
        assert "[Invariant] Violation: wq > 2" in cinv_run.stderr

    return n_bytes_main, n_bytes_20


def test_ownership_isolation_enforced():
    """v4 rule: Keeper cannot directly read Fish1's private property `species`."""
    src = PROGRAM_PATH.read_text(encoding="utf-8")
    broken = src.replace(
        "f1_v: String = Aquarium.Fish1.status(fst(fishes))",
        "f1_v: String = Aquarium.Fish1.species",
        1,
    )
    assert broken != src

    with tempfile.TemporaryDirectory() as tmp:
        fpath = Path(tmp) / "leak.topology"
        fpath.write_text(broken, encoding="utf-8")
        for cmd in ("check", "verify", "c"):
            p = _run_cli(cmd, str(fpath))
            assert p.returncode == 1, f"{cmd} should reject cross-container property access"
            assert "Access Error" in (p.stdout + p.stderr), p.stdout + p.stderr


def test_driver_matches_expected_runs_record():
    """Recorded expected_runs.txt matches live driver execution."""
    assert EXPECTED_RUNS_PATH.exists(), f"Missing {EXPECTED_RUNS_PATH}"
    expected = EXPECTED_RUNS_PATH.read_text(encoding="utf-8")
    p = subprocess.run(
        [sys.executable, "programs/aquarium/driver.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout == expected
    # Sanity check direct report formatting matches too
    combined = format_run_report(run_aquadome(20)) + "\n\n" + format_run_report(run_game(20)) + "\n"
    assert combined == expected


if __name__ == "__main__":
    test_check_verify_ir_and_unresolved_unknown()
    test_aquadome_observation_only_death_day()
    test_game_run_20_days_all_survive()
    test_observation_idempotence_and_state_invariance()
    test_same_world_declaration_switch_aquadome_vs_game()
    test_ownership_isolation_enforced()
    test_driver_matches_expected_runs_record()

    c_summary = ""
    try:
        n_main, n_20 = test_python_c_parity_fixed_sequences_and_invariant_halt()
        c_summary = (
            f"C parity OK (5-day {n_main} bytes, 20-day {n_20} bytes exact), "
            f"Day-6 C invariant halt OK"
        )
    except _SkipTest as exc:
        c_summary = f"C SKIPPED ({exc})"

    print(
        f"aquarium: check/verify/ir(unknown=4,undeclared=0) OK, "
        f"aquadome(death=Day 6, inv=Day 6, pure=21/21) OK, "
        f"game(20d all survived, pure=21/21) OK, "
        f"declaration-switch(0 unresolved) OK, ownership-isolation OK, "
        f"expected_runs OK, {c_summary}"
    )
