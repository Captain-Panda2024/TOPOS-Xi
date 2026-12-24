#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi Stage 5b: Biological Simulation (`programs/biosim/`).

Verifies every qualification criterion of Stage 5b:
1. Static analysis (`check`, `verify`, `ir`), explicit C codegen rejection, boundary
   entry-point enforcement, and structural absence of fixed slots / alive flags.
2. Emergent population dynamics from local rules:
   - Growth phase from few founders (`2 -> 16`) via reproduction.
   - Environmental-feedback decline phase (`16 -> 1`) via crowding-induced degradation.
   - Recovery and second cycle (`1 -> 14 -> 7`), confirming non-monotonic trajectory.
   - Both lifespan death (senescence) and environmental death occur.
3. Generational advancement (`max_gen` 0 -> 5) and trait distribution shift
   (`fast=2, steady=0, hardy=0` -> `fast=0, steady=0, hardy=7`), explainable by
   inheritance, deterministic mutation, and differential environmental selection.
4. Complete trace accounting: every spawn (`#1..#30`) and despawn (23 events) appears
   with its full world-issued qualified name (`BioTank.Organism#<seq>`), matching
   daily observation flow counts and final surviving population (`30 - 23 = 7`).
5. Observation purity and census consistency through `boundary shape Keeper`
   (`24/24` pure, `24/24` exact match with live instances, plus repeated-call purity).
6. Determinism: two independent runs (in-process and via CLI driver) produce
   byte-for-byte identical output matching `programs/biosim/expected_runs.txt`.

Run:
  python3 tests/test_biosim.py
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIOSIM_DIR = ROOT / "programs" / "biosim"
PROGRAM_PATH = BIOSIM_DIR / "biosim.topology"
DRIVER_PATH = BIOSIM_DIR / "driver.py"
EXPECTED_RUNS_PATH = BIOSIM_DIR / "expected_runs.txt"

sys.path.insert(0, str(ROOT))

from programs.biosim.driver import (  # noqa: E402
    _call_with_trace,
    _snapshot_world,
    format_report,
    load_world,
    run_biosim,
)
from src.ast_nodes import ShapeDef, SpaceDef, UnknownDecl  # noqa: E402
from src.ir import (  # noqa: E402
    ast_to_ir,
    collect_unresolved,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

QNAME_RE = re.compile(r"^BioTank\.Organism#(\d+)$")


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


def test_case1_static_check_verify_ir_c_reject_and_no_fixed_slots():
    """Case 1: Static check/verify/ir, C rejection, boundary entry-point rule, and slot-free structure."""
    assert PROGRAM_PATH.exists(), f"Missing {PROGRAM_PATH}"
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef) and ast[0].name == "BioTank"
    space = ast[0]

    # Confirm ZERO fixed-slot Ref properties on BioTank
    for prop in space.properties:
        assert prop.type.name != "Ref", f"Fixed Ref slot prohibited in BioTank: {prop.name}"
        assert not prop.name.startswith("slot"), f"Fixed slot name prohibited: {prop.name}"

    shapes = {m.name: m for m in space.members if isinstance(m, ShapeDef)}
    assert set(shapes.keys()) == {"Organism", "Keeper"}, f"Unexpected shapes: {shapes.keys()}"
    assert shapes["Organism"].is_dynamic is True and shapes["Organism"].is_boundary is False
    assert shapes["Keeper"].is_boundary is True and shapes["Keeper"].is_dynamic is False

    # Confirm ZERO alive-flag property on Organism (dead instances must be despawned)
    org_prop_names = {p.name for p in shapes["Organism"].properties}
    assert "alive" not in org_prop_names, "Organism must not use an 'alive' flag"
    assert {"trait", "age", "energy", "generation", "stage"}.issubset(org_prop_names)

    # Confirm `input command` desugared to UnknownDecl on Keeper
    keeper_unknowns = [m for m in shapes["Keeper"].members if isinstance(m, UnknownDecl)]
    assert [u.qualified_name for u in keeper_unknowns] == ["BioTank.Keeper.command"]

    # AST <-> IR roundtrip & unresolved check
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast), "AST<->IR roundtrip mismatch"
    unres = collect_unresolved(ir)
    assert len(unres) == 3, f"Expected 1 decl + 2 usages of BioTank.Keeper.command, got {unres}"
    assert all(
        u["declared"] is True and u["qualified_name"] == "BioTank.Keeper.command"
        for u in unres
    )

    # CLI check, verify, ir
    p_check = _run_cli("check", "programs/biosim/biosim.topology")
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout

    p_verify = _run_cli("verify", "programs/biosim/biosim.topology")
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout

    p_ir = _run_cli("ir", "programs/biosim/biosim.topology")
    assert p_ir.returncode == 0, p_ir.stderr
    assert json.loads(p_ir.stdout)["unresolved"] == unres

    # CLI C codegen explicit rejection (dynamic extension)
    p_c = _run_cli("c", "programs/biosim/biosim.topology")
    assert p_c.returncode == 1, f"Expected exit 1 from c command, got {p_c.returncode}"
    assert p_c.stdout == "", f"Expected empty stdout on C rejection, got {p_c.stdout!r}"
    assert "Codegen Error" in p_c.stderr and "dynamic" in p_c.stderr.lower(), p_c.stderr

    # Entry-point restriction: non-boundary BioTank.step_day rejected, boundary BioTank.Keeper.observe allowed
    p_bad_entry = _run_cli("run", "programs/biosim/biosim.topology", ["--entry", "BioTank.step_day"])
    assert p_bad_entry.returncode == 1, p_bad_entry.stdout + p_bad_entry.stderr
    assert "Entry Point Error" in p_bad_entry.stderr, p_bad_entry.stderr

    p_ok_entry = _run_cli("run", "programs/biosim/biosim.topology", ["--entry", "BioTank.Keeper.observe"])
    assert p_ok_entry.returncode == 0, p_ok_entry.stdout + p_ok_entry.stderr
    assert "TOKEN(Keeper: TOKEN(Census:" in p_ok_entry.stdout

    print("  [PASS] case1_static_check_verify_ir_c_reject_and_no_fixed_slots")


def test_case2_population_growth_and_environmental_feedback_decline():
    """Case 2: Growth from founders, environmental-feedback decline, recovery, and dual mortality."""
    res = run_biosim()

    # Initial world before seeding has 0 individuals; seeding introduces 2 founders
    assert res.initial.pop == 0
    assert res.seeded.observation.pop == 2

    pops = [res.seeded.observation.pop] + [r.observation.pop for r in res.records]
    foods = [r.observation.food for r in res.records]
    waters = [r.observation.water for r in res.records]

    # Growth phase: population expands strictly beyond founders (2 -> 16)
    peak_idx = pops.index(max(pops))
    assert pops[peak_idx] == 16 and peak_idx == 4, f"Expected peak=16 on Day 4, got pops={pops}"
    assert any(pops[i + 1] > pops[i] for i in range(len(pops) - 1)), "Missing growth phase"

    # Decline phase via environmental feedback: after peak, food/water degrade and pop drops (16 -> 1)
    assert min(foods) == 0 and min(waters) == 0, "Environment must visibly degrade under crowding"
    post_peak_min = min(pops[peak_idx + 1 :])
    trough_idx = pops.index(post_peak_min, peak_idx + 1)
    assert post_peak_min == 1 and trough_idx == 7, f"Expected trough=1 on Day 7, got pops={pops}"
    assert any(pops[i + 1] < pops[i] for i in range(peak_idx, len(pops) - 1)), "Missing decline phase"

    # Recovery & second cycle: environment recovers and population rebounds (1 -> 14 -> 7)
    assert res.records[10].observation.food == 10 and res.records[10].observation.water == 10
    second_peak = max(pops[trough_idx + 1 :])
    assert second_peak == 14, f"Expected second bloom peak=14, got {second_peak}"
    assert res.final.pop == 7 and res.final.pop < second_peak, "Expected second feedback decline"

    # Dual mortality: both lifespan (senescence) and environmental stress deaths occur
    total_sen = sum(r.observation.sen_deaths for r in res.records)
    total_env = sum(r.observation.env_deaths for r in res.records)
    assert total_sen == 4, f"Expected 4 senescence deaths, got {total_sen}"
    assert total_env == 19, f"Expected 19 environmental deaths, got {total_env}"

    # Verify senescence occurs across all three traits (Day 5: fast founders, Day 11: steady, Day 20: hardy)
    assert res.records[4].observation.sen_deaths == 2   # Day 5
    assert res.records[10].observation.sen_deaths == 1  # Day 11
    assert res.records[19].observation.sen_deaths == 1  # Day 20

    print("  [PASS] case2_population_growth_and_environmental_feedback_decline")


def test_case3_generation_advancement_and_trait_distribution_shift():
    """Case 3: Generations advance and trait distribution shifts via inheritance, mutation, and selection."""
    res = run_biosim()

    # Initial seeded distribution: 100% fast, Generation 0
    s0 = res.seeded.observation
    assert (s0.fast, s0.steady, s0.hardy) == (2, 0, 0)
    assert s0.max_gen == 0

    # Generational advancement reaches Generation 5 (final live individuals up to Gen 4)
    max_gen_reached = max(r.observation.max_gen for r in res.records)
    assert max_gen_reached == 5, f"Expected max_gen_reached=5, got {max_gen_reached}"
    assert res.final.max_gen == 4

    # All three traits emerge and coexist during the run (Days 18-20)
    coexist_days = [
        r.day for r in res.records
        if r.observation.fast > 0 and r.observation.steady > 0 and r.observation.hardy > 0
    ]
    assert coexist_days == [18, 19, 20], f"Expected all-3-trait coexistence on Days 18-20, got {coexist_days}"

    # Differential environmental selection during crowding crashes:
    # Day 6 (food=0, water=1): all 9 fast wiped out, 2 steady survive
    d5 = res.records[4].observation
    d6 = res.records[5].observation
    assert d5.fast == 9 and d6.fast == 0 and d6.steady == 2

    # Day 21 (food=0, water=0): all 5 fast wiped out, all 7 hardy survive
    d20 = res.records[19].observation
    d21 = res.records[20].observation
    assert d20.fast == 5 and d20.hardy == 7
    assert d21.fast == 0 and d21.hardy == 7

    # Final distribution (Day 22): decisively shifted from (2,0,0) to (0,0,7)
    sf = res.final
    assert (sf.fast, sf.steady, sf.hardy) == (0, 0, 7)
    assert (sf.fast, sf.steady, sf.hardy) != (s0.fast, s0.steady, s0.hardy)

    print("  [PASS] case3_generation_advancement_and_trait_distribution_shift")


def test_case4_full_qualified_name_trace_for_all_spawns_and_despawns():
    """Case 4: Every spawn and despawn event has full issued qualified name and exact flow accounting."""
    res = run_biosim()

    # All 30 spawns are monotonically numbered BioTank.Organism#1 .. #30 with no reuse/gaps
    assert len(res.all_spawns) == 30, f"Expected 30 spawns, got {len(res.all_spawns)}"
    spawn_seqs = []
    for q in res.all_spawns:
        m = QNAME_RE.match(q)
        assert m is not None, f"Malformed spawn qualified name: {q!r}"
        spawn_seqs.append(int(m.group(1)))
    assert spawn_seqs == list(range(1, 31)), f"Expected monotonic 1..30, got {spawn_seqs}"

    # All 23 despawns are well-formed, unique, and refer to previously spawned individuals
    assert len(res.all_despawns) == 23, f"Expected 23 despawns, got {len(res.all_despawns)}"
    assert len(set(res.all_despawns)) == 23, "Duplicate despawn detected"
    seen_spawned = set(res.seeded.spawned)
    seen_despawned = set()
    for rec in res.records:
        # Per-day trace count matches observed Births and SenDeaths + EnvDeaths
        assert len(rec.spawned) == rec.observation.births, (
            f"Day {rec.day}: trace spawns {len(rec.spawned)} != obs births {rec.observation.births}"
        )
        assert len(rec.despawned) == rec.observation.sen_deaths + rec.observation.env_deaths, (
            f"Day {rec.day}: trace despawns {len(rec.despawned)} != obs deaths "
            f"{rec.observation.sen_deaths + rec.observation.env_deaths}"
        )
        # In step_day, culling runs before breeding, so every despawned individual was already live
        for dq in rec.despawned:
            assert QNAME_RE.match(dq), f"Malformed despawn qualified name: {dq!r}"
            assert dq in seen_spawned, f"Day {rec.day}: despawned {dq} before spawn"
            assert dq not in seen_despawned, f"Day {rec.day}: double despawn of {dq}"
            seen_despawned.add(dq)
        for sq in rec.spawned:
            assert sq not in seen_spawned, f"Day {rec.day}: duplicate spawn {sq}"
            seen_spawned.add(sq)

    survivors = [q for q in res.all_spawns if q not in seen_despawned]
    assert len(survivors) == res.final.pop == 7
    assert survivors == [
        "BioTank.Organism#18",
        "BioTank.Organism#19",
        "BioTank.Organism#21",
        "BioTank.Organism#22",
        "BioTank.Organism#24",
        "BioTank.Organism#25",
        "BioTank.Organism#27",
    ], survivors

    print("  [PASS] case4_full_qualified_name_trace_for_all_spawns_and_despawns")


def test_case5_observation_purity_and_census_consistency():
    """Case 5: Keeper observations preserve full world state and match live population ground truth."""
    res = run_biosim()
    assert res.observe_checks_total == 24
    assert res.observe_checks_passed == 24, "Observation purity failed during run"
    assert res.census_checks_total == 24
    assert res.census_checks_passed == 24, "Observed trait distribution diverged from live instances"

    # Repeated calls to all three Keeper observe mappings do not mutate state and return identical values
    interp, _ = load_world()
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("BioTank.Keeper.seed", [])
        for _ in range(4):
            interp.execute_MappingDef("BioTank.Keeper.advance_day", [])

    snap_before = _snapshot_world(interp)
    o1, _ = _call_with_trace(interp, "BioTank.Keeper.observe")
    o2, _ = _call_with_trace(interp, "BioTank.Keeper.observe")
    c1, _ = _call_with_trace(interp, "BioTank.Keeper.observe_count")
    l1, _ = _call_with_trace(interp, "BioTank.Keeper.observe_live")
    snap_after = _snapshot_world(interp)

    assert o1 == o2, "Repeated observe() calls returned differing values"
    assert c1 == 16 and len(l1) == 16
    assert snap_before == snap_after, "Repeated Keeper observations mutated world state"

    print("  [PASS] case5_observation_purity_and_census_consistency")


def test_case6_determinism_and_expected_runs_exact_match():
    """Case 6: Two independent runs match byte-for-byte and equal programs/biosim/expected_runs.txt."""
    assert EXPECTED_RUNS_PATH.exists(), f"Missing {EXPECTED_RUNS_PATH}"
    expected = EXPECTED_RUNS_PATH.read_text(encoding="utf-8")

    # In-process determinism
    r1 = format_report(run_biosim()) + "\n"
    r2 = format_report(run_biosim()) + "\n"
    assert r1 == r2, "In-process runs are not deterministic!"
    assert r1 == expected, "Driver report diverged from expected_runs.txt!"

    # Subprocess CLI determinism
    p1 = subprocess.run(
        [sys.executable, str(DRIVER_PATH)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    p2 = subprocess.run(
        [sys.executable, str(DRIVER_PATH)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p1.returncode == 0 and p2.returncode == 0, f"Driver failed:\n{p1.stderr}\n{p2.stderr}"
    assert p1.stdout == p2.stdout, "Subprocess driver runs are not deterministic!"
    assert p1.stdout == expected, "Subprocess driver stdout diverged from expected_runs.txt!"

    print("  [PASS] case6_determinism_and_expected_runs_exact_match")


def main():
    test_case1_static_check_verify_ir_c_reject_and_no_fixed_slots()
    test_case2_population_growth_and_environmental_feedback_decline()
    test_case3_generation_advancement_and_trait_distribution_shift()
    test_case4_full_qualified_name_trace_for_all_spawns_and_despawns()
    test_case5_observation_purity_and_census_consistency()
    test_case6_determinism_and_expected_runs_exact_match()
    print("biosim: 6/6 cases passed")


if __name__ == "__main__":
    main()
