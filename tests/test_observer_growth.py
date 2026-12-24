#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi Stage 5c: Observer Growth (`programs/biosim_observer/`).

Verifies every qualification criterion of Stage 5c:
1. Static analysis (`check`, `verify`, `ir`), explicit C codegen rejection, Axiom 8
   unresolved visibility for both `BioTank.Keeper.command` and the observer's declared
   question `BioTank.Keeper.why_unexplained_drop`, and runtime entry-point enforcement.
2. Stage 1 (Memory): Observer's private memory properties accumulate monotonically across
   days (`obs_steps`, `last_day`, `prev_pop`, `cur_pop`, `peak_pop`, environment, trait
   distribution, `last_delta`, `calm_streak`).
3. Stage 2 (Adaptation): Adaptive view transitions (`summary -> detailed -> summary -> detailed`)
   during the autonomous 22-day run, plus a Controlled Probe on a bit-for-bit identical
   `BioTank` world state proving that differing observer memory histories alone produce
   distinct views (`summary` vs `detailed` vs `inquiry`).
4. Stage 3 (Question): Unexplained event (sharp population crash while environment is `rich`)
   raises `why_unexplained_drop` in the observed view ONLY in the contrast run where the
   unexplained event occurs — NEVER in the normal autonomous run (even during severe
   harsh-environment crashes on Days 6 and 21).
5. Growth closure: Structural AST/IR audit proving zero external parameters can instruct
   observer focus/memory/questions, `input command` is used solely for world interventions,
   and static negative probes (`Access Error` on external memory write, `Purity Error` on
   memory write inside `observe mapping`, `Boundary Error` on world-write bypassing `input`).
6. Observation purity across all runs & focus modes, plus byte-for-byte determinism matching
   `programs/biosim_observer/expected_runs.txt`.

Run:
  python3 tests/test_observer_growth.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OBS_DIR = ROOT / "programs" / "biosim_observer"
PROGRAM_PATH = OBS_DIR / "biosim_observer.topology"
DRIVER_PATH = OBS_DIR / "driver.py"
EXPECTED_RUNS_PATH = OBS_DIR / "expected_runs.txt"

sys.path.insert(0, str(ROOT))

from programs.biosim_observer.driver import (  # noqa: E402
    call_with_trace,
    format_full_report,
    load_world,
    run_control_probe,
    run_normal,
    run_unexplained_contrast,
    snapshot_full_state,
)
from src.ast_nodes import MappingDef, PropertyUpdate, ShapeDef, SpaceDef, UnknownDecl  # noqa: E402
from src.ir import (  # noqa: E402
    ast_to_ir,
    collect_unresolved,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402


def _run_cli(command: str, target: str, extra_args=None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "topos.py", command, target]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _run_cli_source(
    command: str, source: str, workdir: Path, name: str
) -> subprocess.CompletedProcess:
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    return _run_cli(command, str(fpath))


def test_case1_static_check_verify_ir_c_reject_and_axiom8_visibility():
    """Case 1: Static check/verify/ir, C rejection, Axiom 8 visibility, and entry-point rule."""
    assert PROGRAM_PATH.exists(), f"Missing {PROGRAM_PATH}"
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef) and ast[0].name == "BioTank"
    space = ast[0]

    shapes = {m.name: m for m in space.members if isinstance(m, ShapeDef)}
    assert set(shapes.keys()) == {"Organism", "Keeper"}
    assert shapes["Organism"].is_dynamic is True
    assert shapes["Keeper"].is_boundary is True

    # Both `input command` and `unknown why_unexplained_drop` are UnknownDecl on Keeper
    keeper_unknowns = [m for m in shapes["Keeper"].members if isinstance(m, UnknownDecl)]
    assert {u.qualified_name for u in keeper_unknowns} == {
        "BioTank.Keeper.command",
        "BioTank.Keeper.why_unexplained_drop",
    }

    # AST <-> IR roundtrip & Axiom 8 unresolved visibility
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    unres = collect_unresolved(ir)

    # Expect:
    #   - command: 1 decl + 3 usages (seed, advance_day, silent_blight)
    #   - why_unexplained_drop: 1 decl + 1 usage (observe)
    cmd_items = [u for u in unres if u["qualified_name"] == "BioTank.Keeper.command"]
    q_items = [u for u in unres if u["qualified_name"] == "BioTank.Keeper.why_unexplained_drop"]
    assert len(cmd_items) == 4, cmd_items
    assert len(q_items) == 2, q_items
    assert all(u["declared"] is True for u in unres)
    assert {u["kind"] for u in q_items} == {"unknown_decl", "unknown_usage"}
    q_usage = [u for u in q_items if u["kind"] == "unknown_usage"][0]
    assert q_usage["space"] == "BioTank.Keeper" and q_usage["mapping"] == "observe"

    # CLI check, verify, ir all report both declared unknowns
    p_check = _run_cli("check", "programs/biosim_observer/biosim_observer.topology")
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout
    assert "BioTank.Keeper.command" in p_check.stdout
    assert "BioTank.Keeper.why_unexplained_drop" in p_check.stdout

    p_verify = _run_cli("verify", "programs/biosim_observer/biosim_observer.topology")
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout
    assert "BioTank.Keeper.why_unexplained_drop" in p_verify.stdout

    p_ir = _run_cli("ir", "programs/biosim_observer/biosim_observer.topology")
    assert p_ir.returncode == 0, p_ir.stderr
    assert json.loads(p_ir.stdout)["unresolved"] == unres

    # C codegen explicitly rejects dynamic extension
    p_c = _run_cli("c", "programs/biosim_observer/biosim_observer.topology")
    assert p_c.returncode == 1 and p_c.stdout == ""
    assert "Codegen Error" in p_c.stderr and "dynamic" in p_c.stderr.lower()

    # Runtime entry-point restriction
    for bad_entry in ("BioTank.step_day", "BioTank.apply_silent_blight"):
        p_bad = _run_cli("run", "programs/biosim_observer/biosim_observer.topology", ["--entry", bad_entry])
        assert p_bad.returncode == 1 and "Entry Point Error" in p_bad.stderr

    p_ok = _run_cli("run", "programs/biosim_observer/biosim_observer.topology", ["--entry", "BioTank.Keeper.observe"])
    assert p_ok.returncode == 0 and "TOKEN(Keeper: TOKEN(Focus: (summary," in p_ok.stdout

    print("  [PASS] case1_static_check_verify_ir_c_reject_and_axiom8_visibility")


def test_case2_stage1_memory_accumulation():
    """Case 2: Observer memory accumulates daily (pop, traits, env, peak, delta, calm_streak)."""
    normal = run_normal()
    entries = [normal.initial, normal.seeded] + normal.records
    assert len(entries) == 24

    # Recorded step counter grows monotonically 0, 1, 2, ..., 23
    steps = [e.memory.steps for e in entries]
    assert steps == list(range(24)), f"Expected 0..23 recorded steps, got {steps}"

    # Peak population climbs monotonically and remembers the Day 4 peak (16) even after crash
    peaks = [e.memory.peak_pop for e in entries]
    assert peaks == sorted(peaks), f"Peak pop should be non-decreasing: {peaks}"
    assert normal.seeded.memory.peak_pop == 2
    assert normal.records[3].memory.peak_pop == 16  # Day 4
    assert normal.records[6].memory.peak_pop == 16  # Day 7 trough (pop=1) still remembers peak=16
    assert normal.records[-1].memory.peak_pop == 16

    # prev_pop chains accurately from previous step's cur_pop
    assert normal.initial.memory.prev_pop == "none"
    assert normal.seeded.memory.prev_pop == "none" and normal.seeded.memory.cur_pop == "2"
    prev_cur = normal.seeded.memory.cur_pop
    for rec in normal.records:
        assert rec.memory.prev_pop == prev_cur, (
            f"Day {rec.day}: expected prev_pop={prev_cur}, got {rec.memory.prev_pop}"
        )
        assert rec.memory.cur_pop == str(rec.view.pop)
        assert rec.memory.last_day == rec.day
        assert rec.memory.fast + rec.memory.steady + rec.memory.hardy == rec.view.pop
        prev_cur = rec.memory.cur_pop

    # Environment and trait distribution snapshots in memory reflect actual ecosystem shifts
    assert (normal.seeded.memory.fast, normal.seeded.memory.steady, normal.seeded.memory.hardy) == (2, 0, 0)
    assert normal.records[5].memory.env_band == "harsh"  # Day 6 crash
    assert (normal.records[-1].memory.fast, normal.records[-1].memory.steady, normal.records[-1].memory.hardy) == (0, 0, 7)

    # Delta & calm_streak track surges, crashes, and calm periods
    assert normal.records[2].memory.delta == "surge" and normal.records[2].memory.calm_streak == 0  # Day 3: 6->10
    assert normal.records[5].memory.delta == "crash" and normal.records[5].memory.calm_streak == 0  # Day 6: 14->2
    assert normal.records[7].memory.delta == "steady" and normal.records[7].memory.calm_streak == 2  # Day 8 calm restored
    assert normal.records[16].memory.calm_streak == 11  # Day 17 calm peak
    assert normal.records[17].memory.delta == "surge" and normal.records[17].memory.calm_streak == 0  # Day 18: 7->10

    print("  [PASS] case2_stage1_memory_accumulation")


def test_case3_stage2_adaptation_and_same_world_control_probe():
    """Case 3: Adaptive view transitions in-run + same exact world state with different histories."""
    normal = run_normal()

    # In-run adaptive transitions across the 22-day autonomous lifecycle
    assert normal.seeded.view.focus == "summary"
    day_focus = {r.day: r.view.focus for r in normal.records}

    # Days 1..2: calm summary (Env/Traits omitted)
    for d in (1, 2):
        assert day_focus[d] == "summary", (d, day_focus[d])
    # Days 3..7: bloom surge + post-surge vigilance + harsh crash + post-crash vigilance -> detailed
    for d in (3, 4, 5, 6, 7):
        assert day_focus[d] == "detailed", (d, day_focus[d])
    # Days 8..17: sustained calm -> returns to summary
    for d in range(8, 18):
        assert day_focus[d] == "summary", (d, day_focus[d])
    # Days 18..22: second bloom surge + second harsh crash -> detailed again
    for d in range(18, 23):
        assert day_focus[d] == "detailed", (d, day_focus[d])

    # Confirm actual structural difference in observed output between summary and detailed
    for rec in normal.records:
        if rec.view.focus == "summary":
            assert rec.view.food is None and rec.view.fast is None and rec.view.max_gen is None
        else:
            assert rec.view.food is not None and rec.view.fast is not None and rec.view.max_gen is not None

    # Controlled Probe: BIT-FOR-BIT IDENTICAL BioTank world state, differing observer memory only
    probe = run_control_probe()
    assert probe.worlds_identical is True, "Control probe BioTank worlds must be bit-for-bit identical"
    assert (probe.world_day, probe.world_pop, probe.world_food, probe.world_water) == (4, 16, 6, 7)

    by_name = {c.name: c for c in probe.cases}
    assert by_name["surge_history"].view.focus == "detailed"
    assert by_name["surge_history"].view.food == 6 and by_name["surge_history"].view.fast == 11
    assert by_name["surge_history"].view.question_unknown is None

    assert by_name["calm_history"].view.focus == "summary"
    assert by_name["calm_history"].view.food is None and by_name["calm_history"].view.fast is None
    assert by_name["calm_history"].view.question_unknown is None

    assert by_name["mystery_history"].view.focus == "inquiry"
    assert by_name["mystery_history"].view.food == 6 and by_name["mystery_history"].view.fast == 11
    assert by_name["mystery_history"].view.question_unknown == "why_unexplained_drop"
    assert by_name["mystery_history"].view.question_day == "4"

    # All 3 views are distinct strings despite identical BioTank world state
    raw_views = {c.view.raw for c in probe.cases}
    assert len(raw_views) == 3
    assert all(c.observe_pure for c in probe.cases)

    print("  [PASS] case3_stage2_adaptation_and_same_world_control_probe")


def test_case4_stage3_question_only_on_unexplained_event():
    """Case 4: Question appears ONLY in the run with an unexplained crash in normal env."""
    normal = run_normal()
    contrast = run_unexplained_contrast()

    # Normal run: even with severe harsh-environment crashes (Day 6: 14->2, Day 21: 13->8),
    # question NEVER appears.
    for entry in [normal.initial, normal.seeded] + normal.records:
        assert entry.view.focus != "inquiry", f"Unexpected inquiry on normal Day {entry.day}"
        assert entry.view.question_unknown is None
        assert entry.memory.mystery == "no"
        assert entry.memory.mystery_day == "none"

    # Contrast run: Days 0..3 have NO question
    assert contrast.seeded.view.focus == "summary" and contrast.seeded.view.question_unknown is None
    for idx in range(3):  # Days 1..3
        rec = contrast.records[idx]
        assert rec.view.question_unknown is None, f"Question fired early on Day {rec.day}"
        assert rec.memory.mystery == "no"

    # Day 4 (`silent_blight`): pop crashes 10 -> 2 while food=8, water=9 (`rich`),
    # triggering `inquiry` and raising `why_unexplained_drop`
    d4 = contrast.records[3]
    assert d4.day == 4 and d4.action == "silent_blight"
    assert d4.view.pop == 2 and d4.view.food == 8 and d4.view.water == 9 and d4.view.env_band == "rich"
    assert d4.memory.prev_pop == "10" and d4.memory.delta == "crash"
    assert d4.view.focus == "inquiry"
    assert d4.view.question_unknown == "why_unexplained_drop"
    assert d4.view.question_day == "4"
    assert d4.memory.mystery == "yes" and d4.memory.mystery_day == "4"

    # Days 5..10: question persists in the observed view even after recovery
    for rec in contrast.records[4:]:
        assert rec.view.focus == "inquiry", f"Question vanished on Day {rec.day}"
        assert rec.view.question_unknown == "why_unexplained_drop"
        assert rec.view.question_day == "4"

    # Verify runtime execution trace of `observe()` actually traverses step `why_unexplained_drop`
    interp, _ = load_world()
    call_with_trace(interp, "BioTank.Keeper.seed")
    for _ in range(3):
        call_with_trace(interp, "BioTank.Keeper.advance_day")
    _, pre_trace = call_with_trace(interp, "BioTank.Keeper.observe")
    assert "-> Step: why_unexplained_drop" not in pre_trace

    call_with_trace(interp, "BioTank.Keeper.silent_blight")
    _, post_trace = call_with_trace(interp, "BioTank.Keeper.observe")
    assert "-> Step: why_unexplained_drop" in post_trace, post_trace

    # Organic in-run contrast with ZERO state editing: all three have pop=2!
    #   - Normal Day 0 (seed):          pop=2, env=rich  -> summary, no Q
    #   - Normal Day 6 (advance_day):   pop=2, env=harsh -> detailed, no Q
    #   - Contrast Day 4 (silent_blight): pop=2, env=rich -> inquiry, HAS Q
    assert normal.seeded.view.pop == 2 and normal.seeded.memory.env_band == "rich"
    assert normal.records[5].view.pop == 2 and normal.records[5].view.env_band == "harsh"
    assert d4.view.pop == 2 and d4.view.env_band == "rich"
    assert (normal.seeded.view.focus, normal.records[5].view.focus, d4.view.focus) == (
        "summary",
        "detailed",
        "inquiry",
    )

    print("  [PASS] case4_stage3_question_only_on_unexplained_event")


def test_case5_growth_closure_structure_and_static_enforcement():
    """Case 5: Growth rules are closed inside Keeper; no external channel can control focus/memory."""
    src = PROGRAM_PATH.read_text(encoding="utf-8")
    ast = Parser(Lexer(src).tokenize()).parse_program()
    space = ast[0]
    keeper = [m for m in space.members if isinstance(m, ShapeDef) and m.name == "Keeper"][0]
    k_maps = {m.name: m for m in keeper.members if isinstance(m, MappingDef)}

    # 1. All observe mappings take 0 parameters (cannot accept external focus directives)
    obs_maps = [m for m in k_maps.values() if m.is_observation]
    assert {m.name for m in obs_maps} == {"observe", "observe_memory", "observe_count", "observe_live"}
    for m in obs_maps:
        assert len(m.params) == 0, f"Observe mapping {m.name} must take 0 params"

    # 2. All state-changing mappings on Keeper take 0 parameters (no external memory/focus setter)
    mutating_keeper_maps = [
        m for m in k_maps.values()
        if any(isinstance(st, PropertyUpdate) for st in m.path)
    ]
    assert {m.name for m in mutating_keeper_maps} == {"seed", "advance_day", "silent_blight"}
    for m in mutating_keeper_maps:
        assert len(m.params) == 0, f"Mutating Keeper mapping {m.name} must take 0 params"

    # 3. `why_unexplained_drop` is NEVER used in any intervention; `command` is NEVER in observe
    ir = ast_to_ir(ast)
    unres = collect_unresolved(ir)
    for u in unres:
        if u["kind"] != "unknown_usage":
            continue
        if u["qualified_name"] == "BioTank.Keeper.why_unexplained_drop":
            assert u["space"] == "BioTank.Keeper" and u["mapping"] == "observe"
        elif u["qualified_name"] == "BioTank.Keeper.command":
            assert u["space"] == "BioTank.Keeper" and u["mapping"] in {
                "seed",
                "advance_day",
                "silent_blight",
            }

    # 4. Static negative probes: external memory write, impure observe, and input-bypassing world write
    bad_cases = [
        (
            "external_write_to_keeper_memory",
            """\
space Mini {
    mapping hijack() {
        path { Mini.Keeper.mystery_flag := "yes" }
    }
    boundary shape Keeper {
        properties { mystery_flag: String = "no" }
        observe mapping observe() { path { mystery_flag } }
    }
}
""",
            "Access Error",
        ),
        (
            "impure_observe_writing_own_memory",
            """\
space Mini {
    boundary shape Keeper {
        properties { obs_steps: String = "0" }
        observe mapping observe() {
            path { obs_steps := "1" -> obs_steps }
        }
    }
}
""",
            "Purity Error",
        ),
        (
            "world_write_bypassing_input",
            """\
space Mini {
    properties { day: String = "0" }
    boundary mapping tick() { path { day := "1" -> day } }
    boundary shape Keeper {
        input command
        observe mapping observe() { path { end } }
        mapping sneak_world() {
            path { Mini.tick() }
        }
    }
}
""",
            "Boundary Error",
        ),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for label, bad_src, expected_err in bad_cases:
            for cmd in ("check", "verify"):
                p = _run_cli_source(cmd, bad_src, wd, f"{label}.topology")
                assert p.returncode == 1, f"{label} [{cmd}] unexpectedly passed"
                assert expected_err in (p.stdout + p.stderr), (
                    f"{label} [{cmd}] expected {expected_err!r}, got:\n{p.stdout}\n{p.stderr}"
                )

    print("  [PASS] case5_growth_closure_structure_and_static_enforcement")


def test_case6_observation_purity_and_determinism():
    """Case 6: Full observation purity across all runs/modes + byte-for-byte determinism."""
    normal = run_normal()
    contrast = run_unexplained_contrast()
    probe = run_control_probe()

    assert normal.observe_checks_passed == normal.observe_checks_total == 24
    assert normal.memory_checks_passed == normal.memory_checks_total == 24
    assert normal.live_checks_passed == normal.live_checks_total == 24

    assert contrast.observe_checks_passed == contrast.observe_checks_total == 12
    assert contrast.memory_checks_passed == contrast.memory_checks_total == 12
    assert contrast.live_checks_passed == contrast.live_checks_total == 12

    assert probe.worlds_identical and all(c.observe_pure for c in probe.cases)

    # Repeated calls in all 3 focus states (`summary`, `detailed`, `inquiry`) are pure & idempotent
    interp, _ = load_world()
    call_with_trace(interp, "BioTank.Keeper.seed")
    for expected_focus, steps_to_advance in [("summary", 0), ("detailed", 3)]:
        for _ in range(steps_to_advance):
            call_with_trace(interp, "BioTank.Keeper.advance_day")
        snap0 = snapshot_full_state(interp)
        v1, _ = call_with_trace(interp, "BioTank.Keeper.observe")
        v2, _ = call_with_trace(interp, "BioTank.Keeper.observe")
        m1, _ = call_with_trace(interp, "BioTank.Keeper.observe_memory")
        c1, _ = call_with_trace(interp, "BioTank.Keeper.observe_count")
        l1, _ = call_with_trace(interp, "BioTank.Keeper.observe_live")
        snap1 = snapshot_full_state(interp)
        assert v1 == v2 and expected_focus in str(v1)
        assert c1 == len(l1) and m1 is not None
        assert snap0 == snap1, f"Purity violated in {expected_focus} focus!"

    call_with_trace(interp, "BioTank.Keeper.silent_blight")
    snap0 = snapshot_full_state(interp)
    v1, _ = call_with_trace(interp, "BioTank.Keeper.observe")
    v2, _ = call_with_trace(interp, "BioTank.Keeper.observe")
    snap1 = snapshot_full_state(interp)
    assert v1 == v2 and "inquiry" in str(v1) and "why_unexplained_drop" in str(v1)
    assert snap0 == snap1, "Purity violated in inquiry focus!"

    # Determinism & exact match against expected_runs.txt
    assert EXPECTED_RUNS_PATH.exists(), f"Missing {EXPECTED_RUNS_PATH}"
    expected = EXPECTED_RUNS_PATH.read_text(encoding="utf-8")

    r1 = format_full_report(normal, contrast, probe) + "\n"
    r2 = format_full_report(run_normal(), run_unexplained_contrast(), run_control_probe()) + "\n"
    assert r1 == r2, "In-process runs are not deterministic!"
    assert r1 == expected, "In-process output diverged from expected_runs.txt!"

    p1 = subprocess.run([sys.executable, str(DRIVER_PATH)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    p2 = subprocess.run([sys.executable, str(DRIVER_PATH)], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert p1.returncode == 0 and p2.returncode == 0, p1.stderr + p2.stderr
    assert p1.stdout == p2.stdout == expected

    print("  [PASS] case6_observation_purity_and_determinism")


def main():
    test_case1_static_check_verify_ir_c_reject_and_axiom8_visibility()
    test_case2_stage1_memory_accumulation()
    test_case3_stage2_adaptation_and_same_world_control_probe()
    test_case4_stage3_question_only_on_unexplained_event()
    test_case5_growth_closure_structure_and_static_enforcement()
    test_case6_observation_purity_and_determinism()
    print("observer_growth: 6/6 cases passed")


if __name__ == "__main__":
    main()
