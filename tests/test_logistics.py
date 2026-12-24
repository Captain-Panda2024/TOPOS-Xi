#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi Generality Benchmark (Stage 2): Inventory & Logistics.

Verifies every qualification criterion of `programs/logistics/`:
1. Static analysis (`check`, `verify`, `ir`), AST<->IR roundtrip, Axiom 8 visibility
   of declared boundary inputs (`order_decision`, `ship_decision`, `day_trigger`),
   explicit C codegen rejection, boundary entry-point restriction, and slot-free /
   alive-flag-free structure.
2. Complete parcel lifecycle and full qualified-name trace:
   - Order-driven `spawn` (`Warehouse.Parcel#1` .. `#12`, monotonic, no reuse).
   - Full transition chain (`received -> stored -> shipped -> delivered`) verified
     directly from Interpreter `[Update]` traces for every parcel.
   - Immediate `despawn` upon delivery, daily conservation (`prev + in - del == cur`),
     and exact flow/trace accounting.
3. Full-capacity rule enforcement (`free_slots == 0` blocks `spawn` on Days 2, 3, 5
   for 4 total rejections, keeping `stock <= 5`), distinct from external `decline`
   (Day 6), and all shelf-pressure bands (`open`, `tight`, `full`) observed.
4. Expiration warning (`WARN` / `expired >= 1`) appearing in `Clerk.observe()` on
   Days 3, 4, 6 and clearing back to `OK` once expired parcels are shipped & delivered;
   both `Ref<Warehouse.Parcel>` shipping and zone-based shipping exercised.
5. Observation purity across all `Clerk` observe mappings (`21/21` `observe`,
   `61/61` `observe_live`/`inspect_parcel`, `21/21` live-ground-truth match),
   repeated-call purity, dead-reference runtime error after delivery despawn, and
   static boundary/purity/ownership negative probes.
6. Determinism: two independent runs (in-process and CLI driver) match byte-for-byte
   and equal `programs/logistics/expected_runs.txt`.

Run:
  python3 tests/test_logistics.py
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGISTICS_DIR = ROOT / "programs" / "logistics"
PROGRAM_PATH = LOGISTICS_DIR / "logistics.topology"
DRIVER_PATH = LOGISTICS_DIR / "driver.py"
EXPECTED_RUNS_PATH = LOGISTICS_DIR / "expected_runs.txt"

sys.path.insert(0, str(ROOT))

from programs.logistics.driver import (  # noqa: E402
    CAPACITY,
    call_with_trace,
    format_report,
    load_world,
    run_logistics,
    snapshot_world,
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

QNAME_RE = re.compile(r"^Warehouse\.Parcel#(\d+)$")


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


def test_case1_static_check_verify_ir_c_reject_and_structure():
    """Case 1: Static check/verify/ir, Axiom 8 inputs, C reject, entry-point rule, slot-free structure."""
    assert PROGRAM_PATH.exists(), f"Missing {PROGRAM_PATH}"
    src = PROGRAM_PATH.read_text(encoding="utf-8")

    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef) and ast[0].name == "Warehouse"
    space = ast[0]

    # Zero fixed Ref<Parcel> slots on Warehouse
    for prop in space.properties:
        assert prop.type.name != "Ref", f"Fixed Ref slot prohibited in Warehouse: {prop.name}"
        assert not prop.name.startswith("slot"), f"Fixed slot name prohibited: {prop.name}"

    shapes = {m.name: m for m in space.members if isinstance(m, ShapeDef)}
    assert set(shapes.keys()) == {"Parcel", "Clerk"}, f"Unexpected shapes: {shapes.keys()}"
    assert shapes["Parcel"].is_dynamic is True and shapes["Parcel"].is_boundary is False
    assert shapes["Clerk"].is_boundary is True and shapes["Clerk"].is_dynamic is False

    # Zero alive flag on Parcel; required domain properties present
    parcel_props = {p.name for p in shapes["Parcel"].properties}
    assert "alive" not in parcel_props, "Parcel must not use an 'alive' flag"
    assert {"status", "zone", "ttl"}.issubset(parcel_props)

    # All three `input` declarations desugared to UnknownDecl on Clerk
    clerk_unknowns = [m for m in shapes["Clerk"].members if isinstance(m, UnknownDecl)]
    assert {u.qualified_name for u in clerk_unknowns} == {
        "Warehouse.Clerk.order_decision",
        "Warehouse.Clerk.ship_decision",
        "Warehouse.Clerk.day_trigger",
    }

    # AST <-> IR roundtrip & Axiom 8 unresolved visibility
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast), "AST<->IR roundtrip mismatch"
    unres = collect_unresolved(ir)
    # 3 declarations + 4 usages (advance_day, handle_order, ship_parcel, ship_by_zone) = 7
    assert len(unres) == 7, f"Expected 7 unresolved entries (3 decl + 4 usage), got {unres}"
    assert all(u["declared"] is True for u in unres)
    by_qname = {}
    for u in unres:
        by_qname.setdefault(u["qualified_name"], []).append(u["kind"])
    assert sorted(by_qname["Warehouse.Clerk.order_decision"]) == ["unknown_decl", "unknown_usage"]
    assert sorted(by_qname["Warehouse.Clerk.day_trigger"]) == ["unknown_decl", "unknown_usage"]
    assert sorted(by_qname["Warehouse.Clerk.ship_decision"]) == [
        "unknown_decl",
        "unknown_usage",
        "unknown_usage",
    ]

    # CLI check, verify, ir
    p_check = _run_cli("check", "programs/logistics/logistics.topology")
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout
    for q in (
        "Warehouse.Clerk.order_decision",
        "Warehouse.Clerk.ship_decision",
        "Warehouse.Clerk.day_trigger",
    ):
        assert q in p_check.stdout, f"Missing {q} in check output"

    p_verify = _run_cli("verify", "programs/logistics/logistics.topology")
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout

    p_ir = _run_cli("ir", "programs/logistics/logistics.topology")
    assert p_ir.returncode == 0, p_ir.stderr
    assert json.loads(p_ir.stdout)["unresolved"] == unres

    # CLI C codegen explicit rejection (dynamic extension)
    p_c = _run_cli("c", "programs/logistics/logistics.topology")
    assert p_c.returncode == 1, f"Expected exit 1 from c command, got {p_c.returncode}"
    assert p_c.stdout == "", f"Expected empty stdout on C rejection, got {p_c.stdout!r}"
    assert "Codegen Error" in p_c.stderr and "dynamic" in p_c.stderr.lower(), p_c.stderr

    # Entry-point restriction: non-boundary Warehouse mappings rejected; Clerk.observe allowed
    for bad_entry in (
        "Warehouse.step_day",
        "Warehouse.receive_order",
        "Warehouse.dispatch_by_zone",
    ):
        p_bad = _run_cli("run", "programs/logistics/logistics.topology", ["--entry", bad_entry])
        assert p_bad.returncode == 1, p_bad.stdout + p_bad.stderr
        assert "Entry Point Error" in p_bad.stderr, p_bad.stderr

    p_ok = _run_cli(
        "run", "programs/logistics/logistics.topology", ["--entry", "Warehouse.Clerk.observe"]
    )
    assert p_ok.returncode == 0, p_ok.stdout + p_ok.stderr
    assert "TOKEN(Clerk: TOKEN(Inventory:" in p_ok.stdout

    print("  [PASS] case1_static_check_verify_ir_c_reject_and_structure")


def test_case2_full_lifecycle_transitions_and_qualified_name_traces():
    """Case 2: Every parcel spawns on order, completes received->stored->shipped->delivered, and despawns."""
    res = run_logistics()

    assert res.initial.stock == 0 and res.initial.free_slots == CAPACITY
    assert res.final.stock == 0 and res.final.free_slots == CAPACITY

    # All 12 spawns are monotonically numbered Warehouse.Parcel#1 .. #12 with no gaps or reuse
    assert len(res.all_spawns) == 12, f"Expected 12 spawns, got {len(res.all_spawns)}"
    seqs = []
    for q in res.all_spawns:
        m = QNAME_RE.match(q)
        assert m is not None, f"Malformed spawn qualified name: {q!r}"
        seqs.append(int(m.group(1)))
    assert seqs == list(range(1, 13)), f"Expected monotonic 1..12, got {seqs}"

    # All 12 despawns are unique, well-formed, and refer to previously spawned parcels
    assert len(res.all_despawns) == 12, f"Expected 12 despawns, got {len(res.all_despawns)}"
    assert len(set(res.all_despawns)) == 12, "Duplicate despawn detected"

    seen_spawned = set()
    seen_despawned = set()
    prev_stock = res.initial.stock
    for rec in res.records:
        obs = rec.observation
        # Conservation law: prev_stock + accepted - delivered == cur_stock
        assert prev_stock + obs.accepted - obs.delivered == obs.stock, (
            f"Day {rec.day}: conservation failed ({prev_stock} + {obs.accepted} - {obs.delivered} != {obs.stock})"
        )
        assert obs.stock + obs.free_slots == CAPACITY
        assert obs.received + obs.stored + obs.shipped == obs.stock
        assert obs.north + obs.south + obs.east == obs.stock

        # Per-day trace counts match observed daily flows
        assert len(rec.spawned) == obs.accepted, (
            f"Day {rec.day}: trace spawns {len(rec.spawned)} != obs accepted {obs.accepted}"
        )
        assert len(rec.despawned) == obs.delivered, (
            f"Day {rec.day}: trace despawns {len(rec.despawned)} != obs delivered {obs.delivered}"
        )

        # In each day, morning deliveries despawn previously spawned parcels before new arrivals spawn
        for dq in rec.despawned:
            assert QNAME_RE.match(dq), f"Malformed despawn qualified name: {dq!r}"
            assert dq in seen_spawned, f"Day {rec.day}: despawned {dq} before spawn"
            assert dq not in seen_despawned, f"Day {rec.day}: double despawn of {dq}"
            seen_despawned.add(dq)
        for sq in rec.spawned:
            assert sq not in seen_spawned, f"Day {rec.day}: duplicate spawn {sq}"
            seen_spawned.add(sq)

        prev_stock = obs.stock

    # Every parcel #1..#12 must have completed the full 4-stage transition chain in trace
    expected_chain = [
        ("received", "stored"),
        ("stored", "shipped"),
        ("shipped", "delivered"),
    ]
    for q in res.all_spawns:
        assert res.parcel_transitions.get(q) == expected_chain, (
            f"{q}: expected full lifecycle {expected_chain}, got {res.parcel_transitions.get(q)}"
        )
        assert q in seen_despawned, f"{q} was not despawned after delivery"

    print("  [PASS] case2_full_lifecycle_transitions_and_qualified_name_traces")


def test_case3_full_capacity_rejection_and_shelf_pressure():
    """Case 3: Full-capacity rule blocks orders when free_slots==0; shelf pressures open/tight/full appear."""
    res = run_logistics()

    # Stock never exceeds capacity (5) on any day (morning or end-of-day)
    for rec in res.records:
        assert 0 <= rec.morning_obs.stock <= CAPACITY
        assert 0 <= rec.observation.stock <= CAPACITY

    # Full-capacity rejections by Warehouse.receive_order occur on Days 2, 3, and 5 (4 total)
    rej_by_day = {r.day: r.observation.rejected for r in res.records if r.observation.rejected > 0}
    assert rej_by_day == {2: 1, 3: 1, 5: 2}, f"Unexpected full-capacity rejections: {rej_by_day}"
    assert sum(rej_by_day.values()) == 4

    # On every day with full-capacity rejection, end-of-day shelf pressure is 'full' (free_slots == 0)
    for d in rej_by_day:
        rec = res.records[d - 1]
        assert rec.observation.free_slots == 0 and rec.observation.shelf_pressure == "full"

    # External decline (Clerk order_decision="decline") happens on Day 6 when shelves are NOT full
    dec_by_day = {r.day: r.observation.declined for r in res.records if r.observation.declined > 0}
    assert dec_by_day == {6: 1}, f"Unexpected external declines: {dec_by_day}"
    assert res.records[5].observation.rejected == 0
    assert res.records[5].observation.free_slots == 1
    assert res.records[5].observation.shelf_pressure == "tight"

    # All three shelf pressure levels ('open', 'tight', 'full') appear in end-of-day observations
    pressures = {res.initial.shelf_pressure} | {r.observation.shelf_pressure for r in res.records}
    assert pressures == {"open", "tight", "full"}, f"Missing shelf pressure bands: {pressures}"

    print("  [PASS] case3_full_capacity_rejection_and_shelf_pressure")


def test_case4_expiration_warnings_and_both_shipping_paths():
    """Case 4: Expired parcel warnings appear in Clerk.observe() and clear upon delivery; both ship paths used."""
    res = run_logistics()

    warn_days = [r.day for r in res.records if r.observation.expired_alert == "WARN"]
    ok_days = [r.day for r in res.records if r.observation.expired_alert == "OK"]
    assert warn_days == [3, 4, 6], f"Expected WARN on Days [3, 4, 6], got {warn_days}"
    assert ok_days == [1, 2, 5, 7, 8, 9, 10], f"Unexpected OK days: {ok_days}"

    # Verify alert status strictly agrees with expired count on every morning & end-of-day observation
    for obs in [res.initial] + [r.morning_obs for r in res.records] + [r.observation for r in res.records]:
        if obs.expired > 0:
            assert obs.expired_alert == "WARN"
        else:
            assert obs.expired_alert == "OK"

    # Confirm both direct Ref shipping (`ref:...`) and zone-rule shipping (`zone:...`) were exercised
    all_ship_actions = [a for r in res.records for a in r.ship_actions]
    ref_ships = [a for a in all_ship_actions if a.startswith("ref:")]
    zone_ships = [a for a in all_ship_actions if a.startswith("zone:")]
    assert len(ref_ships) == 8, f"Expected 8 Ref-based shipments, got {ref_ships}"
    assert len(zone_ships) == 4, f"Expected 4 zone-based shipments, got {zone_ships}"
    assert len(all_ship_actions) == 12

    print("  [PASS] case4_expiration_warnings_and_both_shipping_paths")


def test_case5_observation_purity_dead_ref_and_static_boundary_probes():
    """Case 5: Observation purity (21/21 + 61/61), dead-ref runtime error, and static negative probes."""
    res = run_logistics()
    assert res.observe_checks_total == 21 and res.observe_checks_passed == 21
    assert res.inspect_checks_total == 61 and res.inspect_checks_passed == 61
    assert res.inventory_checks_total == 21 and res.inventory_checks_passed == 21

    # Repeated-call purity on a populated warehouse + dead-reference check after despawn
    interp, _ = load_world()
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Warehouse.Clerk.advance_day", [])
        interp.execute_MappingDef("Warehouse.Clerk.handle_order", ["accept", "north", "3"])
        interp.execute_MappingDef("Warehouse.Clerk.advance_day", [])

    snap_before = snapshot_world(interp)
    o1, _ = call_with_trace(interp, "Warehouse.Clerk.observe")
    o2, _ = call_with_trace(interp, "Warehouse.Clerk.observe")
    c1, _ = call_with_trace(interp, "Warehouse.Clerk.observe_count")
    live1, _ = call_with_trace(interp, "Warehouse.Clerk.observe_live")
    assert len(live1) == 1
    p_ref = live1[0]
    p1, _ = call_with_trace(interp, "Warehouse.Clerk.inspect_parcel", [p_ref])
    p2, _ = call_with_trace(interp, "Warehouse.Clerk.inspect_parcel", [p_ref])
    snap_after = snapshot_world(interp)

    assert o1 == o2 and p1 == p2 and c1 == 1
    assert str(p1) == "TOKEN(Parcel: (stored, (north, 2)))"
    assert snap_before == snap_after, "Repeated Clerk observations mutated world state"

    # Ship and deliver p_ref -> despawns -> using p_ref must fail with Dead Reference Error
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Warehouse.Clerk.ship_parcel", [p_ref])
        interp.execute_MappingDef("Warehouse.Clerk.advance_day", [])

    for bad_op in ("Warehouse.Clerk.inspect_parcel", "Warehouse.Clerk.ship_parcel"):
        failed = False
        try:
            call_with_trace(interp, bad_op, [p_ref])
        except RuntimeError as exc:
            assert "Dead Reference Error" in str(exc), str(exc)
            failed = True
        assert failed, f"Expected Dead Reference Error calling {bad_op} on despawned ref"

    # Static negative probes: bypass boundary mapping, impure observe, bypass input point
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # (a) Non-boundary Warehouse calling Parcel's `boundary mapping inspect` -> Access Error
        bad_bypass = """\
space W {
    dynamic shape P {
        properties { status: String = "received" }
        boundary mapping inspect() -> String { path { status } }
    }
    mapping peek(p: Ref<P>) -> String {
        path { p.inspect() }
    }
}
"""
        for cmd in ("check", "verify"):
            r = _run_cli_source(cmd, bad_bypass, wd, "bad_bypass.topology")
            assert r.returncode == 1 and "Access Error" in (r.stdout + r.stderr), r.stdout + r.stderr

        # (b) Observe mapping calling mutating Warehouse mapping -> Purity Error
        bad_impure = """\
space W {
    properties { day: String = "0" }
    mapping bump() { path { day := "1" } }
    boundary shape Clerk {
        input cmd
        observe mapping bad_obs() {
            path { W.bump() }
        }
    }
}
"""
        for cmd in ("check", "verify"):
            r = _run_cli_source(cmd, bad_impure, wd, "bad_impure.topology")
            assert r.returncode == 1 and "Purity Error" in (r.stdout + r.stderr), r.stdout + r.stderr

        # (c) Clerk mutating mapping without traversing any Clerk `input` -> Boundary Error
        bad_no_input = """\
space W {
    properties { day: String = "0" }
    mapping bump() { path { day := "1" } }
    boundary shape Clerk {
        input cmd
        mapping sneak() {
            path { W.bump() }
        }
    }
}
"""
        for cmd in ("check", "verify"):
            r = _run_cli_source(cmd, bad_no_input, wd, "bad_no_input.topology")
            assert r.returncode == 1 and "Boundary Error" in (r.stdout + r.stderr), r.stdout + r.stderr

    print("  [PASS] case5_observation_purity_dead_ref_and_static_boundary_probes")


def test_case6_determinism_and_expected_runs_exact_match():
    """Case 6: Two independent runs match byte-for-byte and equal programs/logistics/expected_runs.txt."""
    assert EXPECTED_RUNS_PATH.exists(), f"Missing {EXPECTED_RUNS_PATH}"
    expected = EXPECTED_RUNS_PATH.read_text(encoding="utf-8")

    # In-process determinism
    r1 = format_report(run_logistics()) + "\n"
    r2 = format_report(run_logistics()) + "\n"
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
    test_case1_static_check_verify_ir_c_reject_and_structure()
    test_case2_full_lifecycle_transitions_and_qualified_name_traces()
    test_case3_full_capacity_rejection_and_shelf_pressure()
    test_case4_expiration_warnings_and_both_shipping_paths()
    test_case5_observation_purity_dead_ref_and_static_boundary_probes()
    test_case6_determinism_and_expected_runs_exact_match()
    print("logistics: 6/6 cases passed")


if __name__ == "__main__":
    main()
