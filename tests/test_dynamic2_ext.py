#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi Stage 5a: Minimal Dynamic Generation Extensions (2 items).

Covers:
1. Live instance listing (`instances_of(Species)` -> `List<Ref<Species>>`):
   - Live instances only (despawned excluded), deterministic creation/seq order,
     empty list, snapshot immutability, type checking of `List<Ref<Species>>`.
2. Full-population iteration (`for_each(list_expr, mapping, extra_args...)`):
   - Applying species mappings (with and without arguments) to all live instances,
     applying parent mappings taking `Ref<Species>` (enabling parent-only spawn/despawn),
     deterministic seq-order execution, empty-list no-op, snapshot safety during
     spawn/despawn, dead-reference detection, ambiguity/arity/type checks.
3. Parent-only static restrictions for `instances_of` and `for_each`:
   - Rejected in child `shape`, `boundary shape`, other `space`, nested `mapping`,
     container `properties`, and non-parent holding a `List<Ref<Species>>`,
     by BOTH `check` (SemanticAnalyzer) and `verify` (verify_ir).
4. Boundary purity & intervention checks integration:
   - `instances_of` as pure read allowed via `observe mapping`.
   - Read-only `for_each` allowed via `observe mapping`.
   - Mutating (`:=`), spawning (`spawn`), and despawning (`despawn`) `for_each`
     reachable from `observe mapping` statically rejected with `Purity Error`.
   - State-changing `for_each` reachable from non-observe boundary mapping without
     `input` statically rejected with `Boundary Error`.
   - `boundary mapping` bypass via `for_each` rejected with `Access Error`.
5. `spawn` initial arguments (`spawn(Species, prop = val, ...)`):
   - Full/partial specification, arbitrary order, defaults preserved for omitted props,
     expressions/calls as values, multi-type (`Number`/`String`/`Boolean`/`Ref<Species>`),
     parent-to-child trait inheritance, species invariant enforcement on initial values,
     AST (`NamedArg`)/IR (`IRNamedArg`) roundtrip + JSON + 0 unresolved,
     and backward-compatible 0-arg `spawn(Species)`.
6. Static type & name checking of `spawn` initial arguments:
   - Unknown property name, species mapping name, duplicate property name,
     positional extra arg, non-spawn named arg syntax error, type mismatches
     (`Number`<-`String`, `String`<-`Number`, `Boolean`<-`Number`, variable mismatch,
     wrong species `Ref<Other>`), all rejected by BOTH `check` and `verify`.
7. Explicit C codegen rejection for all new dynamic2 features (`ir_to_c` & `topos.py c`).
8. Slot-free population demonstration program:
   - Zero fixed `slotN` properties; population size governed purely by local rules
     (feeding, division with trait inheritance, starvation culling); bulk operations
     expressed as single `for_each` calls; population grows beyond any fixed slot
     count (2 -> 4 -> 8 -> ... -> culled) deterministically with pure boundary observation.

Run: python3 tests/test_dynamic2_ext.py
"""
import contextlib
import copy
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STDLIB = str(ROOT / "src" / "stdlib")
sys.path.insert(0, str(ROOT))

from src.ast_nodes import NamedArg, ast_to_jsonable  # noqa: E402
from src.codegen import ir_to_c  # noqa: E402
from src.compiler import InstanceRef, Interpreter, SemanticAnalyzer  # noqa: E402
from src.ir import (  # noqa: E402
    IRNamedArg,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.verify import verify_ir  # noqa: E402

POS_RE = re.compile(r"(line \d+|\d+:\d+)")


def _run_cli(
    command: str,
    source: str,
    workdir: Path,
    name: str = "case.topology",
    extra_args=None,
) -> subprocess.CompletedProcess:
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    cmd = [sys.executable, "topos.py", command, str(fpath)]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _exec_source(source: str, entry_point: str = "main"):
    """Parse, analyze, verify IR, and execute in Python Interpreter."""
    ast = Parser(Lexer(source).tokenize()).parse_program()
    with contextlib.redirect_stdout(io.StringIO()):
        analyzer = SemanticAnalyzer(stdlib_path=STDLIB)
        analyzer.visit_list(ast)
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast), "AST<->IR roundtrip mismatch"
    unres = [u for u in collect_unresolved(ir) if not u.get("declared", True)]
    assert unres == [], f"Unexpected undeclared unresolved items in IR: {unres}"
    issues = verify_ir(ir, analyzer.symbol_table)
    assert not issues, f"verify_ir failed unexpectedly: {issues}"
    buf = io.StringIO()
    interp = Interpreter(analyzer.symbol_table)
    with contextlib.redirect_stdout(buf):
        res = interp.run(ast, entry_point=entry_point)
    return res, buf.getvalue(), interp


def _load_world(source: str):
    """Parse, analyze, verify IR, initialize containers, and return Interpreter."""
    ast = Parser(Lexer(source).tokenize()).parse_program()
    with contextlib.redirect_stdout(io.StringIO()):
        analyzer = SemanticAnalyzer(stdlib_path=STDLIB)
        analyzer.visit_list(ast)
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast), "AST<->IR roundtrip mismatch"
    unres = [u for u in collect_unresolved(ir) if not u.get("declared", True)]
    assert unres == [], f"Unexpected undeclared unresolved items in IR: {unres}"
    issues = verify_ir(ir, analyzer.symbol_table)
    assert not issues, f"verify_ir failed unexpectedly: {issues}"
    interp = Interpreter(analyzer.symbol_table)
    with contextlib.redirect_stdout(io.StringIO()):
        for node in ast:
            interp._register_container_mappings(node, node.qualified_name or node.name)
        for node in ast:
            interp.execute(node)
    return interp, analyzer


def _assert_static_rejected(source: str, label: str, expected_fragment: str) -> None:
    """Assert source is statically rejected by BOTH check (SemanticAnalyzer) AND verify (verify_ir)."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in ("check", "verify"):
            p = _run_cli(cmd, source, wd, f"{label}.topology")
            assert p.returncode == 1, (
                f"{label} [{cmd}] expected exit 1, got {p.returncode}\n"
                f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
            )
            combined = p.stdout + p.stderr
            if expected_fragment:
                assert expected_fragment in combined, (
                    f"{label} [{cmd}] expected {expected_fragment!r} in:\n{combined}"
                )


def test_case1_instances_of_live_only_and_deterministic_order():
    """Case 1: `instances_of(Species)` returns live instances only in deterministic creation (seq) order."""
    src = """\
space Pond {
    properties {
        p1: Ref<Plankton>
        p2: Ref<Plankton>
        p3: Ref<Plankton>
        p4: Ref<Plankton>
        snap: List<Ref<Plankton>>
    }

    dynamic shape Plankton {
        properties {
            energy: Number = 3
        }
        mapping read() -> Number {
            path { energy }
        }
    }

    dynamic shape Fry {
        properties {
            size: Number = 1
        }
        mapping read() -> Number {
            path { size }
        }
    }

    mapping list_plankton() -> List<Ref<Plankton>> {
        path { instances_of(Plankton) }
    }

    mapping list_fry() -> List<Ref<Fry>> {
        path { instances_of(Fry) }
    }

    mapping lifecycle() -> List<Ref<Plankton>> {
        path {
            p1 := spawn(Plankton) ->
            p2 := spawn(Plankton) ->
            p3 := spawn(Plankton) ->
            despawn(p2) ->
            p4 := spawn(Plankton) ->
            snap := instances_of(Plankton) ->
            despawn(p1) ->
            instances_of(Plankton)
        }
    }
}
"""
    interp1, _ = _load_world(src)
    interp2, _ = _load_world(src)
    with contextlib.redirect_stdout(io.StringIO()):
        empty_p = interp1.execute_MappingDef("Pond.list_plankton")
        empty_f = interp1.execute_MappingDef("Pond.list_fry")
        final1 = interp1.execute_MappingDef("Pond.lifecycle")
        snap1 = interp1.runtime_state["Pond"]["properties"]["snap"]
        final2 = interp2.execute_MappingDef("Pond.lifecycle")

    assert empty_p == [] and empty_f == [], f"Expected empty lists initially, got {empty_p}, {empty_f}"
    # Snapshot taken before despawn(p1) retains [#1, #3, #4] in seq order
    assert [r.qname for r in snap1] == [
        "Pond.Plankton#1",
        "Pond.Plankton#3",
        "Pond.Plankton#4",
    ], snap1
    # Final live list excludes despawned #2 and #1, preserving creation/seq order [#3, #4]
    assert [r.qname for r in final1] == [
        "Pond.Plankton#3",
        "Pond.Plankton#4",
    ], final1
    assert all(isinstance(r, InstanceRef) for r in final1)
    assert [r.seq for r in final1] == [3, 4]
    # Determinism across runs
    assert final1 == final2

    # Type checking of List<Ref<Species>>
    bad_list_types = [
        ("list_zero_args", "List", "Type Error"),
        ("list_two_args", "List<Ref<Plankton>, Ref<Plankton>>", "Type Error"),
        ("list_non_ref", "List<Number>", "Type Error"),
        ("list_static_shape_ref", "List<Ref<Rock>>", "Type Error"),
    ]
    for label, bad_t, frag in bad_list_types:
        _assert_static_rejected(
            f"""\
space Pond {{
    properties {{ xs: {bad_t} }}
    shape Rock {{ mapping m() {{ path {{ end }} }} }}
    dynamic shape Plankton {{ mapping m() {{ path {{ end }} }} }}
}}
""",
            label,
            frag,
        )

    # Assigning List<Ref<Fry>> to List<Ref<Plankton>> -> Type Mismatch
    _assert_static_rejected(
        """\
space Pond {
    properties { xs: List<Ref<Plankton>> }
    dynamic shape Plankton { mapping m() { path { end } } }
    dynamic shape Fry { mapping m() { path { end } } }
    mapping bad() {
        path { xs := instances_of(Fry) }
    }
}
""",
        "list_species_mismatch",
        "Type Mismatch",
    )

    # Return type mismatch: instances_of(Plankton) in mapping returning List<Ref<Fry>>
    _assert_static_rejected(
        """\
space Pond {
    dynamic shape Plankton { mapping m() { path { end } } }
    dynamic shape Fry { mapping m() { path { end } } }
    mapping bad_ret() -> List<Ref<Fry>> {
        path { instances_of(Plankton) }
    }
}
""",
        "list_return_mismatch",
        "Morphism Error",
    )

    print("  [PASS] case1_instances_of_live_only_and_deterministic_order")


def test_case2_for_each_species_and_parent_mappings_order_and_snapshot():
    """Case 2: `for_each` applies species mappings (with/without args) and parent mappings in seq order."""
    src = """\
space Tank {
    properties {
        p_dead: Ref<Cell>
        order_log: String = ""
    }

    dynamic shape Cell {
        properties {
            energy: Number = 2
            tag: String = "A"
        }

        mapping boost(v: Number) -> Number {
            path {
                energy := v ->
                energy
            }
        }

        mapping mark_done() -> String {
            path {
                tag := "done" ->
                tag
            }
        }

        mapping get_energy() -> Number {
            path { energy }
        }

        mapping get_tag() -> String {
            path { tag }
        }
    }

    mapping record_tag(c: Ref<Cell>) {
        properties {
            t: String = c.get_tag()
        }
        path {
            order_log := t
        }
    }

    mapping cull_low(c: Ref<Cell>) {
        properties {
            e: Number = c.get_energy()
        }
        path {
            match(e) {
                "1.0" -> { path { despawn(c) } }
                _ -> { path { end } }
            }
        }
    }

    mapping main() -> Number {
        path {
            // Empty list iteration must succeed as a no-op
            for_each(instances_of(Cell), mark_done) ->
            spawn(Cell, energy = 1, tag = "first") ->
            p_dead := spawn(Cell, energy = 5, tag = "removed") ->
            spawn(Cell, energy = 4, tag = "third") ->
            spawn(Cell, energy = 1, tag = "fourth") ->
            despawn(p_dead) ->
            // Parent mapping over live instances (#1, #3, #4): last visited must be "fourth"
            for_each(instances_of(Cell), record_tag) ->
            // Cull low-energy cells (#1 and #4) via parent mapping in a single iteration
            for_each(instances_of(Cell), cull_low) ->
            // Species mapping with extra argument applied to remaining live instance (#3)
            for_each(instances_of(Cell), boost, 9) ->
            // Qualified species mapping applied to remaining live instance (#3)
            for_each(instances_of(Cell), Tank.Cell.mark_done) ->
            count_of(Cell)
        }
    }
}
"""
    res, trace, interp = _exec_source(src)
    assert res == 1, f"Expected 1 surviving cell, got {res!r}"
    assert interp.live_instances["Tank.Cell"] == ["Tank.Cell#3"]
    assert interp.runtime_state["Tank.Cell#3"]["properties"]["energy"] == 9.0
    assert interp.runtime_state["Tank.Cell#3"]["properties"]["tag"] == "done"
    # Order check: record_tag visited #1("first"), #3("third"), #4("fourth") in deterministic seq order
    assert interp.runtime_state["Tank"]["properties"]["order_log"] == "fourth"
    idx1 = trace.find("[Update] Tank.order_log:  -> first")
    idx3 = trace.find("[Update] Tank.order_log: first -> third")
    idx4 = trace.find("[Update] Tank.order_log: third -> fourth")
    assert 0 <= idx1 < idx3 < idx4, f"Expected deterministic seq order in trace:\n{trace}"

    # Verify stored local List<Ref<Cell>> works with for_each
    local_list_src = """\
space Tank {
    dynamic shape Cell {
        properties { energy: Number = 1 }
        mapping bump() { path { energy := 7 } }
    }
    mapping run_local() {
        properties {
            live: List<Ref<Cell>> = instances_of(Cell)
        }
        path {
            for_each(live, bump)
        }
    }
    mapping main() -> Number {
        path {
            spawn(Cell) ->
            spawn(Cell) ->
            run_local() ->
            count_of(Cell)
        }
    }
}
"""
    res_loc, _, interp_loc = _exec_source(local_list_src)
    assert res_loc == 2
    assert interp_loc.runtime_state["Tank.Cell#1"]["properties"]["energy"] == 7.0
    assert interp_loc.runtime_state["Tank.Cell#2"]["properties"]["energy"] == 7.0

    # Snapshot safety: spawning inside for_each iterates only over the pre-loop snapshot (no infinite loop)
    snap_spawn_src = """\
space Tank {
    dynamic shape Cell {
        properties { gen: Number = 1 }
        mapping get_gen() -> Number { path { gen } }
    }
    mapping clone_one(c: Ref<Cell>) {
        properties { g: Number = c.get_gen() }
        path { spawn(Cell, gen = g) }
    }
    mapping main() -> Number {
        path {
            spawn(Cell, gen = 1) ->
            spawn(Cell, gen = 2) ->
            for_each(instances_of(Cell), clone_one) ->
            count_of(Cell)
        }
    }
}
"""
    res_snap, _, interp_snap = _exec_source(snap_spawn_src)
    assert res_snap == 4, f"Expected 4 after doubling 2 cells once, got {res_snap}"
    assert interp_snap.runtime_state["Tank.Cell#3"]["properties"]["gen"] == 1.0
    assert interp_snap.runtime_state["Tank.Cell#4"]["properties"]["gen"] == 2.0

    # Dead reference inside a stale captured list raises Dead Reference Error on species mapping call
    dead_list_src = """\
space Tank {
    properties {
        p: Ref<Cell>
        stale: List<Ref<Cell>>
    }
    dynamic shape Cell {
        properties { energy: Number = 1 }
        mapping tick() { path { energy := 2 } }
    }
    mapping main() {
        path {
            p := spawn(Cell) ->
            stale := instances_of(Cell) ->
            despawn(p) ->
            for_each(stale, tick)
        }
    }
}
"""
    try:
        _exec_source(dead_list_src)
    except RuntimeError as exc:
        assert "Dead Reference Error" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Dead Reference Error for despawned ref in stale list")

    # Static errors on for_each misuse: non-list, missing method, ambiguous name, wrong arity, wrong species method
    _assert_static_rejected(
        """\
space Tank {
    properties { p: Ref<Cell> }
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping main() {
        path {
            p := spawn(Cell) ->
            for_each(p, tick)
        }
    }
}
""",
        "for_each_non_list",
        "Type Mismatch",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping main() {
        path { for_each(instances_of(Cell), nonexistent) }
    }
}
""",
        "for_each_missing_method",
        "has no mapping 'nonexistent'",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping tick(c: Ref<Cell>) { path { end } }
    mapping main() {
        path { for_each(instances_of(Cell), tick) }
    }
}
""",
        "for_each_ambiguous_name",
        "Ambiguous mapping",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Cell { mapping feed(n: Number) { path { n } } }
    mapping main() {
        path { for_each(instances_of(Cell), feed) }
    }
}
""",
        "for_each_wrong_arity",
        "Call Error",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Cell { mapping tick() { path { end } } }
    dynamic shape Other { mapping tick() { path { end } } }
    mapping main() {
        path { for_each(instances_of(Cell), Tank.Other.tick) }
    }
}
""",
        "for_each_other_species_mapping",
        "Species Error",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping bad() {
        properties { x: Number = for_each(instances_of(Cell), tick) }
        path { x }
    }
}
""",
        "for_each_outside_path",
        "only allowed inside a mapping path",
    )

    print("  [PASS] case2_for_each_species_and_parent_mappings_order_and_snapshot")


def test_case3_parent_only_static_restrictions():
    """Case 3: `instances_of` and `for_each` are strictly limited to direct mappings of the species's parent."""
    cases = {
        "instances_of_from_child_shape": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    shape Helper {
        mapping leak() -> List<Ref<World.Cell>> {
            path { instances_of(World.Cell) }
        }
    }
}
""",
            "Access Error",
        ),
        "instances_of_from_boundary_shape": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    boundary shape Keeper {
        observe mapping leak() -> List<Ref<World.Cell>> {
            path { instances_of(World.Cell) }
        }
    }
}
""",
            "Access Error",
        ),
        "instances_of_from_other_space": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
}
space Outsider {
    mapping leak() -> List<Ref<World.Cell>> {
        path { instances_of(World.Cell) }
    }
}
""",
            "Access Error",
        ),
        "instances_of_from_nested_mapping": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping outer() {
        mapping inner() -> List<Ref<World.Cell>> {
            path { instances_of(World.Cell) }
        }
        path { inner() }
    }
}
""",
            "Access Error",
        ),
        "instances_of_in_container_properties": (
            """\
space World {
    properties {
        live: List<Ref<Cell>> = instances_of(Cell)
    }
    dynamic shape Cell { mapping tick() { path { end } } }
}
""",
            "Access Error",
        ),
        "for_each_from_child_shape_with_passed_list": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    shape Helper {
        mapping run_all(xs: List<Ref<World.Cell>>) {
            path { for_each(xs, tick) }
        }
    }
}
""",
            "Access Error",
        ),
        "for_each_from_boundary_shape_with_passed_list": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    boundary shape Keeper {
        observe mapping peek(xs: List<Ref<World.Cell>>) {
            path { for_each(xs, tick) }
        }
    }
}
""",
            "Access Error",
        ),
        "for_each_from_other_space_with_passed_list": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
}
space Outsider {
    mapping run_all(xs: List<Ref<World.Cell>>) {
        path { for_each(xs, tick) }
    }
}
""",
            "Access Error",
        ),
        "for_each_from_nested_mapping": (
            """\
space World {
    dynamic shape Cell { mapping tick() { path { end } } }
    mapping outer() {
        mapping inner(xs: List<Ref<World.Cell>>) {
            path { for_each(xs, tick) }
        }
        path { inner(instances_of(Cell)) }
    }
}
""",
            "Access Error",
        ),
        "instances_of_from_grandparent_space": (
            """\
space World {
    shape Pond {
        dynamic shape Cell { mapping tick() { path { end } } }
        mapping seed() -> Ref<Cell> { path { spawn(Cell) } }
    }
    mapping leak() -> List<Ref<World.Pond.Cell>> {
        path { instances_of(World.Pond.Cell) }
    }
}
""",
            "Access Error",
        ),
        "for_each_from_grandparent_space": (
            """\
space World {
    shape Pond {
        dynamic shape Cell { mapping tick() { path { end } } }
        mapping live() -> List<Ref<Cell>> { path { instances_of(Cell) } }
    }
    mapping run_all(xs: List<Ref<World.Pond.Cell>>) {
        path { for_each(xs, tick) }
    }
}
""",
            "Access Error",
        ),
    }
    for label, (src, frag) in cases.items():
        _assert_static_rejected(src, label, frag)

    print("  [PASS] case3_parent_only_static_restrictions")


def test_case4_boundary_purity_and_intervention_integration():
    """Case 4: Pure `instances_of`/read-only `for_each` allowed; mutating/spawn/despawn `for_each` rejected."""
    # Positive: observe mapping reading instances_of and read-only for_each is pure
    pure_src = """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping read() -> Number { path { energy } }
        mapping decay() { path { energy := 1 } }
    }

    boundary mapping get_live() -> List<Ref<Cell>> {
        path { instances_of(Cell) }
    }

    boundary mapping scan_all() {
        path { for_each(instances_of(Cell), read) }
    }

    mapping add_cell() -> Ref<Cell> {
        path { spawn(Cell, energy = 5) }
    }

    mapping decay_all() {
        path { for_each(instances_of(Cell), decay) }
    }

    boundary shape Keeper {
        input act

        observe mapping see_live() -> List<Ref<World.Cell>> {
            path { World.get_live() }
        }

        observe mapping see_scan() {
            path { World.scan_all() }
        }

        mapping do_spawn() {
            path {
                act ->
                World.add_cell()
            }
        }

        mapping do_decay() {
            path {
                act ->
                World.decay_all()
            }
        }
    }
}
"""
    interp, _ = _load_world(pure_src)
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("World.Keeper.do_spawn")
        interp.execute_MappingDef("World.Keeper.do_spawn")
        before_state = copy.deepcopy(interp.runtime_state)
        before_live = copy.deepcopy(interp.live_instances)
        before_cnt = copy.deepcopy(interp.species_counters)
        live_seen = interp.execute_MappingDef("World.Keeper.see_live")
        interp.execute_MappingDef("World.Keeper.see_scan")
    assert [r.qname for r in live_seen] == ["World.Cell#1", "World.Cell#2"]
    assert interp.runtime_state == before_state
    assert interp.live_instances == before_live
    assert interp.species_counters == before_cnt

    # Negative 1: observe mapping reaching property update (`:=`) via `for_each` -> Purity Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping decay() { path { energy := 1 } }
    }
    mapping decay_all() {
        path { for_each(instances_of(Cell), decay) }
    }
    boundary shape Keeper {
        observe mapping bad_obs() {
            path { World.decay_all() }
        }
    }
}
""",
        "purity_for_each_update",
        "Purity Error",
    )

    # Negative 2: observe mapping reaching `spawn` via `for_each` -> Purity Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping read() -> Number { path { energy } }
    }
    mapping clone_one(c: Ref<Cell>) {
        path { spawn(Cell, energy = c.read()) }
    }
    mapping breed_all() {
        path { for_each(instances_of(Cell), clone_one) }
    }
    boundary shape Keeper {
        observe mapping bad_obs_spawn() {
            path { World.breed_all() }
        }
    }
}
""",
        "purity_for_each_spawn",
        "Purity Error",
    )

    # Negative 3: observe mapping reaching `despawn` via `for_each` -> Purity Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping read() -> Number { path { energy } }
    }
    mapping kill_one(c: Ref<Cell>) {
        path { despawn(c) }
    }
    mapping purge_all() {
        path { for_each(instances_of(Cell), kill_one) }
    }
    boundary shape Keeper {
        observe mapping bad_obs_despawn() {
            path { World.purge_all() }
        }
    }
}
""",
        "purity_for_each_despawn",
        "Purity Error",
    )

    # Negative 4: non-observe boundary mapping reaching state-changing `for_each` without `input` -> Boundary Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping decay() { path { energy := 1 } }
    }
    mapping decay_all() {
        path { for_each(instances_of(Cell), decay) }
    }
    boundary shape Keeper {
        input act
        mapping sneaky() {
            path { World.decay_all() }
        }
    }
}
""",
        "boundary_for_each_missing_input",
        "Boundary Error",
    )

    # Negative 5: `for_each` calling a species `boundary mapping` from non-boundary parent -> Access Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        boundary mapping secret() -> Number { path { energy } }
    }
    mapping bypass() {
        path { for_each(instances_of(Cell), secret) }
    }
    boundary shape Keeper {
        observe mapping ok() { path { end } }
    }
}
""",
        "for_each_boundary_mapping_bypass",
        "Access Error",
    )

    print("  [PASS] case4_boundary_purity_and_intervention_integration")


def test_case5_spawn_initial_args_inheritance_and_no_arg_compat():
    """Case 5: `spawn` initial arguments (basic, partial, inheritance, invariants, AST/IR) & 0-arg compat."""
    src = """\
space Bio {
    properties {
        default_one: Ref<Organism>
        custom_one: Ref<Organism>
        child_one: Ref<Organism>
        partial_one: Ref<Organism>
    }

    dynamic shape Organism {
        properties {
            energy: Number = 3
            gene: String = "wild"
            fertile: Boolean = true
            parent_ref: Ref<Bio.Organism>
            invariant energy > 0
        }

        mapping get_energy() -> Number { path { energy } }
        mapping get_gene() -> String { path { gene } }
        mapping is_fertile() -> Boolean { path { fertile } }
        mapping get_parent() -> Ref<Bio.Organism> { path { parent_ref } }
    }

    mapping reproduce(p: Ref<Organism>, child_e: Number) -> Ref<Organism> {
        path {
            spawn(Organism, gene = p.get_gene(), energy = child_e, fertile = false, parent_ref = p)
        }
    }

    mapping main() -> Number {
        path {
            // 0-arg spawn: uses all declared defaults (Stage 4 compatible)
            default_one := spawn(Organism) ->
            // Full named initial arguments (order independent)
            custom_one := spawn(Organism, gene = "swift", energy = 8, fertile = true) ->
            // Inheritance: child inherits parent's gene and reference
            child_one := reproduce(custom_one, 4) ->
            // Partial named initial arguments: omitted fields use defaults
            partial_one := spawn(Organism, gene = "calm") ->
            count_of(Organism)
        }
    }
}
"""
    # Check AST NamedArg & IR IRNamedArg + JSON + roundtrip
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ast_json = json.loads(json.dumps(ast_to_jsonable(ast), ensure_ascii=False))
    assert any(
        "NamedArg" in json.dumps(m)
        for m in ast_json[0]["members"]
    ), "AST JSON must contain NamedArg"
    ir = ast_to_ir(ast)
    ir_json = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
    assert "IRNamedArg" in json.dumps(ir_json), "IR JSON must contain IRNamedArg"
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    assert collect_unresolved(ir) == []

    # Check runtime behavior
    res, _, interp = _exec_source(src)
    assert res == 4, f"Expected 4 organisms, got {res}"

    # #1: 0-arg default spawn
    p1 = interp.runtime_state["Bio.Organism#1"]["properties"]
    assert p1["energy"] == 3.0 and p1["gene"] == "wild" and p1["fertile"] is True and p1["parent_ref"] is None

    # #2: custom initial args
    p2 = interp.runtime_state["Bio.Organism#2"]["properties"]
    assert p2["energy"] == 8.0 and p2["gene"] == "swift" and p2["fertile"] is True

    # #3: inherited from #2
    p3 = interp.runtime_state["Bio.Organism#3"]["properties"]
    assert p3["energy"] == 4.0 and p3["gene"] == "swift" and p3["fertile"] is False
    assert isinstance(p3["parent_ref"], InstanceRef) and p3["parent_ref"].qname == "Bio.Organism#2"

    # #4: partial initial args (gene overridden, energy/fertile keep defaults)
    p4 = interp.runtime_state["Bio.Organism#4"]["properties"]
    assert p4["energy"] == 3.0 and p4["gene"] == "calm" and p4["fertile"] is True

    # Species invariant violation on spawn initial value raises RuntimeError and does not add to live_instances
    inv_fail_src = """\
space Bio {
    dynamic shape Organism {
        properties {
            energy: Number = 3
            invariant energy > 0
        }
        mapping read() -> Number { path { energy } }
    }
    mapping main() {
        path { spawn(Organism, energy = 0) }
    }
}
"""
    try:
        _exec_source(inv_fail_src)
    except RuntimeError as exc:
        assert "[Invariant] Violation" in str(exc), str(exc)
    else:
        raise AssertionError("Expected RuntimeError when spawn initial value violates species invariant")

    print("  [PASS] case5_spawn_initial_args_inheritance_and_no_arg_compat")


def test_case6_spawn_initial_args_static_type_and_name_checking():
    """Case 6: Unknown property names, duplicates, positional args, and type mismatches rejected statically."""
    bad_cases = {
        "spawn_unknown_prop": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, nonexistent = 5) }
    }
}
""",
            "has no property 'nonexistent'",
        ),
        "spawn_mapping_name_as_prop": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping tick() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, tick = 5) }
    }
}
""",
            "has no property 'tick'",
        ),
        "spawn_duplicate_prop": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, energy = 1, energy = 2) }
    }
}
""",
            "Duplicate initial argument 'energy'",
        ),
        "spawn_positional_extra_arg": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, 5) }
    }
}
""",
            "must be named 'property = value'",
        ),
        "spawn_named_as_first_arg": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(energy = 5) }
    }
}
""",
            "Spawn Error",
        ),
        "spawn_number_gets_string_lit": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, energy = "5") }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_string_gets_number_lit": (
            """\
space Bio {
    dynamic shape Cell {
        properties { gene: String = "a" }
        mapping m() { path { gene } }
    }
    mapping main() {
        path { spawn(Cell, gene = 42) }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_boolean_gets_number_lit": (
            """\
space Bio {
    dynamic shape Cell {
        properties { alive: Boolean = true }
        mapping m() { path { alive } }
    }
    mapping main() {
        path { spawn(Cell, alive = 1) }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_number_gets_string_var": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main(label: String) {
        path { spawn(Cell, energy = label) }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_string_gets_number_var": (
            """\
space Bio {
    dynamic shape Cell {
        properties { gene: String = "a" }
        mapping m() { path { gene } }
    }
    mapping main(n: Number) {
        path { spawn(Cell, gene = n) }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_wrong_species_ref": (
            """\
space Bio {
    properties { f: Ref<Fry> }
    dynamic shape Cell {
        properties { mate: Ref<Bio.Cell> }
        mapping m() { path { end } }
    }
    dynamic shape Fry {
        mapping m() { path { end } }
    }
    mapping main() {
        path {
            f := spawn(Fry) ->
            spawn(Cell, mate = f)
        }
    }
}
""",
            "Type Mismatch",
        ),
        "spawn_undeclared_rhs_var": (
            """\
space Bio {
    dynamic shape Cell {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path { spawn(Cell, energy = ghost_var) }
    }
}
""",
            "Name Error",
        ),
    }
    for label, (src, frag) in bad_cases.items():
        _assert_static_rejected(src, label, frag)

    # Named arguments outside `spawn(...)` must raise positioned SyntaxError
    bad_syntax = """\
space Bio {
    mapping helper(x: Number) -> Number { path { x } }
    mapping main() -> Number { path { helper(x = 1) } }
}
"""
    try:
        Parser(Lexer(bad_syntax).tokenize()).parse_program()
    except SyntaxError as exc:
        assert POS_RE.search(str(exc)), str(exc)
    else:
        raise AssertionError("Expected SyntaxError for named argument on non-spawn call")

    print("  [PASS] case6_spawn_initial_args_static_type_and_name_checking")


def test_case7_c_codegen_explicit_rejection():
    """Case 7: C codegen (`ir_to_c` & `topos.py c`) explicitly rejects all new Stage 5a dynamic features."""
    src = """\
space Tank {
    dynamic shape Plankton {
        properties {
            energy: Number = 2
            gene: String = "a"
        }
        mapping tick() { path { energy := 1 } }
    }
    mapping main() -> Number {
        path {
            spawn(Plankton, energy = 3, gene = "fast") ->
            for_each(instances_of(Plankton), tick) ->
            count_of(Plankton)
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ir = ast_to_ir(ast)
    try:
        ir_to_c(ir)
    except NotImplementedError as exc:
        assert "dynamic generation extension" in str(exc).lower(), str(exc)
    else:
        raise AssertionError("Expected NotImplementedError from ir_to_c")

    with tempfile.TemporaryDirectory() as tmp:
        p = _run_cli("c", src, Path(tmp), "dyn2_c_reject.topology")
        assert p.returncode == 1, f"Expected exit 1, got {p.returncode}"
        assert p.stdout == "", f"Expected empty stdout on C rejection, got:\n{p.stdout}"
        assert "Codegen Error" in p.stderr and "dynamic" in p.stderr.lower(), p.stderr

    print("  [PASS] case7_c_codegen_explicit_rejection")


def test_case8_slot_free_population_demo():
    """Case 8: Slot-free population simulation — rules (not text slots) govern population size & inheritance."""
    # Notice: ZERO fixed slot properties (no slot1..slotN, no s1_active..sN_active).
    # Population starts with 2 founders (genes "alpha" and "beta"), grows via division with
    # trait inheritance (`spawn(Cell, energy = "2", gene = g)`), reaches 8 individuals (>4 slots!),
    # then faces a famine where all individuals decay in 1 `for_each` and starved ones are culled
    # in 1 `for_each`. Observed purely through `boundary shape Observer`.
    src = """\
space Culture {
    dynamic shape Cell {
        properties {
            energy: String = "2"
            gene: String = "wild"
        }

        mapping nourish() -> String {
            path {
                match(energy) {
                    "0" -> { path { energy := "1" -> energy } }
                    "1" -> { path { energy := "2" -> energy } }
                    "2" -> { path { energy := "3" -> energy } }
                    "3" -> { path { energy := "4" -> energy } }
                    _ -> { path { energy } }
                }
            }
        }

        mapping metabolize() -> String {
            path {
                match(energy) {
                    "4" -> { path { energy := "3" -> energy } }
                    "3" -> { path { energy := "2" -> energy } }
                    "2" -> { path { energy := "1" -> energy } }
                    "1" -> { path { energy := "0" -> energy } }
                    _ -> { path { energy } }
                }
            }
        }

        mapping spend_division() -> String {
            path {
                energy := "2" ->
                energy
            }
        }

        mapping get_energy() -> String { path { energy } }
        mapping get_gene() -> String { path { gene } }
    }

    mapping seed_founders() {
        path {
            spawn(Cell, energy = "3", gene = "alpha") ->
            spawn(Cell, energy = "3", gene = "beta")
        }
    }

    mapping divide_if_ready(c: Ref<Cell>) {
        properties {
            e: String = c.get_energy()
            g: String = c.get_gene()
        }
        path {
            match(e) {
                "4" -> {
                    path {
                        c.spend_division() ->
                        spawn(Cell, energy = "2", gene = g)
                    }
                }
                _ -> { path { end } }
            }
        }
    }

    mapping cull_if_starved(c: Ref<Cell>) {
        properties {
            e: String = c.get_energy()
        }
        path {
            match(e) {
                "0" -> { path { despawn(c) } }
                _ -> { path { end } }
            }
        }
    }

    // One bulk step of rich growth: nourish all, divide all ready (with gene inheritance)
    mapping rich_cycle() {
        path {
            for_each(instances_of(Cell), nourish) ->
            for_each(instances_of(Cell), divide_if_ready)
        }
    }

    // One bulk step of famine: metabolize all, cull all starved
    mapping famine_cycle() {
        path {
            for_each(instances_of(Cell), metabolize) ->
            for_each(instances_of(Cell), cull_if_starved)
        }
    }

    boundary mapping population_size() -> Number {
        path { count_of(Cell) }
    }

    boundary mapping live_snapshot() -> List<Ref<Cell>> {
        path { instances_of(Cell) }
    }

    boundary shape Observer {
        input command

        observe mapping see_count() -> Number {
            path { Culture.population_size() }
        }

        observe mapping see_live() -> List<Ref<Culture.Cell>> {
            path { Culture.live_snapshot() }
        }

        mapping start() {
            path {
                command ->
                Culture.seed_founders()
            }
        }

        mapping feed_round() {
            path {
                command ->
                Culture.rich_cycle()
            }
        }

        mapping starve_round() {
            path {
                command ->
                Culture.famine_cycle()
            }
        }
    }
}
"""
    # Confirm zero slot properties in Culture
    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert ast[0].properties == [], f"Expected zero fixed-slot properties in Culture, got {ast[0].properties}"

    interp, _ = _load_world(src)

    def observe_pure():
        st_before = copy.deepcopy(interp.runtime_state)
        lv_before = copy.deepcopy(interp.live_instances)
        cn_before = copy.deepcopy(interp.species_counters)
        with contextlib.redirect_stdout(io.StringIO()):
            cnt = interp.execute_MappingDef("Culture.Observer.see_count")
            live = interp.execute_MappingDef("Culture.Observer.see_live")
        assert interp.runtime_state == st_before
        assert interp.live_instances == lv_before
        assert interp.species_counters == cn_before
        return cnt, live

    c0, l0 = observe_pure()
    assert c0 == 0 and l0 == []

    # Seed 2 founders (energy=3, genes "alpha", "beta")
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Culture.Observer.start")
    c1, l1 = observe_pure()
    assert c1 == 2

    # Round 1 rich: 3->4 -> divide -> 4 cells (all energy=2, 2 alpha + 2 beta)
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Culture.Observer.feed_round")
    c2, l2 = observe_pure()
    assert c2 == 4

    # Round 2 rich: 2->3 (no division yet -> 4 cells)
    # Round 3 rich: 3->4 -> divide -> 8 cells (beyond any 4-slot cap! 4 alpha + 4 beta)
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Culture.Observer.feed_round")
        interp.execute_MappingDef("Culture.Observer.feed_round")
    c3, l3 = observe_pure()
    assert c3 == 8, f"Expected 8 cells after second doubling, got {c3}"
    genes = [interp.runtime_state[r.qname]["properties"]["gene"] for r in l3]
    assert genes.count("alpha") == 4 and genes.count("beta") == 4, f"Unexpected gene distribution: {genes}"
    assert [r.seq for r in l3] == [1, 2, 3, 4, 5, 6, 7, 8], "Expected deterministic seq order 1..8"

    # Two rounds of famine: all cells have energy=2 -> 1 -> 0 -> all 8 culled cleanly in 1 for_each
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Culture.Observer.starve_round")
    c4, _ = observe_pure()
    assert c4 == 8
    with contextlib.redirect_stdout(io.StringIO()):
        interp.execute_MappingDef("Culture.Observer.starve_round")
    c5, l5 = observe_pure()
    assert c5 == 0 and l5 == []
    assert interp.species_counters["Culture.Cell"] == 8

    print("  [PASS] case8_slot_free_population_demo")


def main():
    test_case1_instances_of_live_only_and_deterministic_order()
    test_case2_for_each_species_and_parent_mappings_order_and_snapshot()
    test_case3_parent_only_static_restrictions()
    test_case4_boundary_purity_and_intervention_integration()
    test_case5_spawn_initial_args_inheritance_and_no_arg_compat()
    test_case6_spawn_initial_args_static_type_and_name_checking()
    test_case7_c_codegen_explicit_rejection()
    test_case8_slot_free_population_demo()
    print("dynamic2_ext: 8/8 cases passed")


if __name__ == "__main__":
    main()
