#!/usr/bin/env python3
"""Acceptance tests for the TOPOS-Xi Dynamic Generation extension.

Verifies all requirements and the 4 coexistence pillars:
1. Species declaration (`dynamic shape`), syntax, AST/IR, invalid placements, collisions.
2. Spawning (`spawn(Species)`), deterministic world-issued qualified names
   (`<parent>.<species>#<seq>`), monotonic non-reused counters, per-instance state isolation,
   species invariants, and parent-only ownership of spawning.
3. First-class typed reference values (`Ref<Species>`), static species type checking,
   cross-container passing, and invoking species mappings via `<ref>.<mapping>(...)`.
4. Despawn (`despawn(ref)`) and runtime detection of dead references (both method calls
   and double despawn) plus unset (`None`) reference detection.
5. Population observation (`count_of(Species)`), parent-only ownership, and preservation of
   property ownership and boundary rules (observation purity, input-point traversal,
   `boundary mapping` bypass prohibition).
6. Pillar 1 maintenance: undeclared names remain static errors, dynamically generated
   instances cannot be named directly in source text, and species templates cannot be
   called or accessed statically as singletons.
7. Explicit C codegen rejection (`topos.py c` and `ir_to_c`) with non-zero exit and
   clear error message (never emitting broken C).
8. End-to-end verification of `programs/aquarium_dynamic/` benchmark (driver, expected_runs,
   CLI `check`/`verify`/`ir`/`run`/`c`, and boundary entry-point restriction).

Run: python3 tests/test_dynamic_ext.py
"""
import contextlib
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

from src.ast_nodes import ShapeDef, ast_to_jsonable  # noqa: E402
from src.codegen import ir_to_c  # noqa: E402
from src.compiler import InstanceRef, Interpreter, SemanticAnalyzer, SemanticError  # noqa: E402
from src.ir import (  # noqa: E402
    IRShape,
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
    """Parse, analyze, and execute a program in Python Interpreter; return (result, trace)."""
    ast = Parser(Lexer(source).tokenize()).parse_program()
    with contextlib.redirect_stdout(io.StringIO()):
        analyzer = SemanticAnalyzer(stdlib_path=STDLIB)
        analyzer.visit_list(ast)
    ir = ast_to_ir(ast)
    issues = verify_ir(ir, analyzer.symbol_table)
    assert not issues, f"verify_ir failed unexpectedly: {issues}"
    buf = io.StringIO()
    interp = Interpreter(analyzer.symbol_table)
    with contextlib.redirect_stdout(buf):
        res = interp.run(ast, entry_point=entry_point)
    return res, buf.getvalue(), interp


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


def test_case1_species_declaration_syntax_ast_ir_and_placements():
    """Case 1: `dynamic shape` parses cleanly, distinguishes from static `shape`, preserves `dynamic` as ident."""
    src = """\
space Pond {
    properties {
        dynamic: String = "still_valid_ident"
        slot: Ref<Plankton>
    }

    shape Rock {
        properties {
            weight: Number = 5
        }
        mapping info() -> Number {
            path { weight }
        }
    }

    dynamic shape Plankton {
        properties {
            energy: Number = 3
        }
        mapping status() -> Number {
            path { energy }
        }
    }

    mapping main() -> Number {
        path {
            slot := spawn(Plankton) ->
            count_of(Plankton)
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    space = ast[0]
    shapes = {m.name: m for m in space.members if isinstance(m, ShapeDef)}
    assert shapes["Rock"].is_dynamic is False
    assert shapes["Plankton"].is_dynamic is True
    assert shapes["Plankton"].is_boundary is False
    assert shapes["Plankton"].qualified_name == "Pond.Plankton"

    # AST JSON serializes cleanly and omits is_dynamic on static shape
    ast_json = json.loads(json.dumps(ast_to_jsonable(ast), ensure_ascii=False))
    members_j = {m["name"]: m for m in ast_json[0]["members"] if m["node"] == "ShapeDef"}
    assert "is_dynamic" not in members_j["Rock"]
    assert members_j["Plankton"]["is_dynamic"] is True

    # IR preserves is_dynamic, round-trips paths, and reports 0 unresolved
    ir = ast_to_ir(ast)
    ir_shapes = {s.name: s for s in ir.spaces[0].shapes}
    assert isinstance(ir_shapes["Plankton"], IRShape)
    assert ir_shapes["Rock"].is_dynamic is False
    assert ir_shapes["Plankton"].is_dynamic is True
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    assert collect_unresolved(ir) == []
    ir_json = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
    ir_sh_j = {s["name"]: s for s in ir_json["spaces"][0]["shapes"]}
    assert "is_dynamic" not in ir_sh_j["Rock"]
    assert ir_sh_j["Plankton"]["is_dynamic"] is True

    # Invalid syntax placements must raise positioned SyntaxError
    bad_syntax_cases = {
        "toplevel_dynamic_shape": "dynamic shape P { mapping m() { path { end } } }",
        "dynamic_mapping": "space S { dynamic mapping m() { path { end } } }",
        "boundary_dynamic_shape": "space S { boundary dynamic shape P { mapping m() { path { end } } } }",
        "dynamic_boundary_shape": "space S { dynamic boundary shape P { mapping m() { path { end } } } }",
        "nested_shape_in_dynamic": "space S { dynamic shape P { shape Sub { mapping m() { path { end } } } } }",
        "nested_dynamic_in_dynamic": "space S { dynamic shape P { dynamic shape Sub { mapping m() { path { end } } } } }",
        "dynamic_in_boundary": "space S { boundary shape B { dynamic shape P { mapping m() { path { end } } } } }",
        "observe_in_dynamic": "space S { dynamic shape P { observe mapping m() { path { end } } } }",
        "input_in_dynamic": "space S { dynamic shape P { input x mapping m() { path { end } } } }",
    }
    for label, bad_src in bad_syntax_cases.items():
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as exc:
            assert POS_RE.search(str(exc)), (label, str(exc))
        else:
            raise AssertionError(f"{label}: expected SyntaxError")

    # Same-container collisions with dynamic shape
    collision_cases = {
        "prop_vs_dynamic": "space S { properties { P: Number = 1 } dynamic shape P { mapping m() { path { end } } } }",
        "shape_vs_dynamic": "space S { shape P { mapping m() { path { end } } } dynamic shape P { mapping m() { path { end } } } }",
        "mapping_vs_dynamic": "space S { mapping P() { path { end } } dynamic shape P { mapping m() { path { end } } } }",
        "dup_dynamic": "space S { dynamic shape P { mapping m() { path { end } } } dynamic shape P { mapping m() { path { end } } } }",
    }
    for label, bad_src in collision_cases.items():
        _assert_static_rejected(bad_src, label, "Name Collision")

    print("  [PASS] case1_species_declaration_syntax_ast_ir_and_placements")


def test_case2_spawn_deterministic_names_isolation_and_invariants():
    """Case 2: Spawning produces deterministic world-issued names, never reuses seqs, isolates per-instance state."""
    src = """\
space Tank {
    properties {
        p1: Ref<Plankton>
        p2: Ref<Plankton>
        p3: Ref<Plankton>
        f1: Ref<Fry>
    }

    dynamic shape Plankton {
        properties {
            energy: Number = 3
            invariant energy > 0
        }
        mapping set_energy(v: Number) -> Number {
            path {
                energy := v ->
                energy
            }
        }
        mapping get_energy() -> Number {
            path { energy }
        }
    }

    dynamic shape Fry {
        properties {
            size: Number = 1
        }
        mapping get_size() -> Number {
            path { size }
        }
    }

    mapping main() {
        path {
            p1 := spawn(Plankton) ->
            p2 := spawn(Plankton) ->
            f1 := spawn(Fry) ->
            p1.set_energy(9) ->
            despawn(p1) ->
            p3 := spawn(Plankton) ->
            pair(p2.get_energy(), p3.get_energy())
        }
    }
}
"""
    res1, trace1, interp1 = _exec_source(src)
    res2, trace2, _ = _exec_source(src)

    # Deterministic across runs
    assert trace1 == trace2, "Runtime trace must be deterministic"
    assert repr(res1) == repr(res2) == "(3.0, 3.0)", f"Unexpected result: {res1}"

    # Dynamic species must NOT be entered/instantiated at container startup
    assert "[Run] Entering Shape: Plankton" not in trace1
    assert "[Run] Entering Shape: Fry" not in trace1

    # Issued names in trace: monotonic non-reused per (parent, species)
    assert "[Spawn] Tank.Plankton#1" in trace1
    assert "[Spawn] Tank.Plankton#2" in trace1
    assert "[Spawn] Tank.Fry#1" in trace1
    assert "[Update] Tank.Plankton#1.energy: 3.0 -> 9.0" in trace1
    assert "[Despawn] Tank.Plankton#1" in trace1
    assert "[Spawn] Tank.Plankton#3" in trace1
    assert interp1.live_instances["Tank.Plankton"] == ["Tank.Plankton#2", "Tank.Plankton#3"]
    assert interp1.live_instances["Tank.Fry"] == ["Tank.Fry#1"]
    assert interp1.species_counters["Tank.Plankton"] == 3
    assert interp1.species_counters["Tank.Fry"] == 1

    # Species invariant violation on dynamic instance raises RuntimeError
    inv_break_src = """\
space Tank {
    properties {
        p: Ref<Plankton>
    }
    dynamic shape Plankton {
        properties {
            energy: Number = 3
            invariant energy > 0
        }
        mapping drain() -> Number {
            path {
                energy := 0 ->
                energy
            }
        }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.drain()
        }
    }
}
"""
    try:
        _exec_source(inv_break_src)
    except RuntimeError as exc:
        assert "[Invariant] Violation" in str(exc), str(exc)
    else:
        raise AssertionError("Expected invariant violation RuntimeError on dynamic instance")

    # Static ownership & placement rejections for spawn
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Plankton { mapping m() { path { end } } }
    shape Other {
        mapping bad() { path { spawn(Tank.Plankton) } }
    }
}
""",
        "spawn_from_child_shape",
        "Access Error",
    )
    _assert_static_rejected(
        """\
space Tank {
    properties { p: Ref<Plankton> = spawn(Plankton) }
    dynamic shape Plankton { mapping m() { path { end } } }
}
""",
        "spawn_in_container_props",
        "Spawn Error",
    )
    _assert_static_rejected(
        """\
space Tank {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping bad() {
        properties { p: Ref<Plankton> = spawn(Plankton) }
        path { p }
    }
}
""",
        "spawn_in_local_props",
        "Spawn Error",
    )
    _assert_static_rejected(
        """\
space Tank {
    shape Rock { mapping m() { path { end } } }
    mapping bad() { path { spawn(Rock) } }
}
""",
        "spawn_static_shape",
        "Dynamic Error",
    )

    print("  [PASS] case2_spawn_deterministic_names_isolation_and_invariants")


def test_case3_reference_values_type_checking_and_operations():
    """Case 3: Typed Ref<Species> values pass across containers and are checked statically against species."""
    src = """\
space World {
    properties {
        holder: Ref<Plankton>
    }

    dynamic shape Plankton {
        properties {
            energy: Number = 4
        }
        mapping boost(v: Number) -> Number {
            path {
                energy := v ->
                energy
            }
        }
        mapping read() -> Number {
            path { energy }
        }
    }

    shape Helper {
        mapping operate(target: Ref<World.Plankton>) -> Number {
            path {
                target.boost(7) ->
                target.read()
            }
        }
    }

    mapping main() -> Number {
        path {
            holder := spawn(Plankton) ->
            World.Helper.operate(holder)
        }
    }
}
"""
    res, trace, _ = _exec_source(src)
    assert res == 7.0, f"Expected 7.0, got {res!r}"
    assert "[Update] World.Plankton#1.energy: 4.0 -> 7.0" in trace

    # Wrong species Ref<Fry> passed to Ref<Plankton> parameter -> Type Mismatch
    _assert_static_rejected(
        """\
space World {
    properties { f: Ref<Fry> }
    dynamic shape Plankton { mapping m() { path { end } } }
    dynamic shape Fry { mapping m() { path { end } } }
    mapping need_p(p: Ref<Plankton>) { path { p.m() } }
    mapping main() {
        path {
            f := spawn(Fry) ->
            need_p(f)
        }
    }
}
""",
        "wrong_species_param",
        "Type Mismatch",
    )

    # Wrong species assigned to Ref<Plankton> property -> Type Mismatch
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton { mapping m() { path { end } } }
    dynamic shape Fry { mapping m() { path { end } } }
    mapping main() {
        path {
            p := spawn(Fry)
        }
    }
}
""",
        "wrong_species_update",
        "Type Mismatch",
    )

    # Return type mismatch: spawn(Plankton) in mapping returning Ref<Fry> -> Morphism Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    dynamic shape Fry { mapping m() { path { end } } }
    mapping bad_ret() -> Ref<Fry> {
        path { spawn(Plankton) }
    }
}
""",
        "wrong_species_return",
        "Morphism Error",
    )

    # Using dynamic shape directly as value type without Ref<...> -> Type Error
    _assert_static_rejected(
        """\
space World {
    properties { p: Plankton }
    dynamic shape Plankton { mapping m() { path { end } } }
}
""",
        "bare_species_type",
        "Type Error",
    )

    # Ref<StaticShape>, Ref<Number>, bare Ref, Ref<A, B> -> Type Error
    for label, bad_type in [
        ("ref_static_shape", "Ref<Rock>"),
        ("ref_number", "Ref<Number>"),
        ("ref_zero_args", "Ref"),
        ("ref_two_args", "Ref<Plankton, Plankton>"),
    ]:
        _assert_static_rejected(
            f"""\
space World {{
    properties {{ x: {bad_type} }}
    shape Rock {{ mapping m() {{ path {{ end }} }} }}
    dynamic shape Plankton {{ mapping m() {{ path {{ end }} }} }}
}}
""",
            label,
            "Type Error",
        )

    # Calling nonexistent method on reference -> Name Error
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton { mapping live() { path { end } } }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.nonexistent()
        }
    }
}
""",
        "ref_missing_method",
        "has no mapping 'nonexistent'",
    )

    # Wrong arity & wrong arg type on species mapping call
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        mapping set_n(n: Number) { path { n } }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.set_n()
        }
    }
}
""",
        "ref_wrong_arity",
        "Call Error",
    )
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        mapping set_n(n: Number) { path { n } }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.set_n("not_a_number")
        }
    }
}
""",
        "ref_wrong_arg_type",
        "Type Mismatch",
    )

    # Calling method on unset (None) Ref slot -> RuntimeError
    null_ref_src = """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        mapping ping() -> String { path { "ok" } }
    }
    mapping main() {
        path { p.ping() }
    }
}
"""
    try:
        _exec_source(null_ref_src)
    except RuntimeError as exc:
        assert "Null Reference Error" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Null Reference Error on unset ref")

    print("  [PASS] case3_reference_values_type_checking_and_operations")


def test_case4_despawn_and_dead_reference_error_detection():
    """Case 4: Despawn removes instance and subsequent operations or double-despawn raise RuntimeError."""
    # Dead ref method call via alias
    dead_call_src = """\
space World {
    properties {
        p: Ref<Plankton>
        alias: Ref<Plankton>
    }
    dynamic shape Plankton {
        properties { energy: Number = 5 }
        mapping read() -> Number { path { energy } }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            alias := p ->
            despawn(p) ->
            alias.read()
        }
    }
}
"""
    try:
        _exec_source(dead_call_src)
    except RuntimeError as exc:
        assert "Dead Reference Error" in str(exc), str(exc)
        assert "World.Plankton#1" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Dead Reference Error when calling mapping on despawned instance")

    # Double despawn must also raise Dead Reference Error
    double_despawn_src = """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            despawn(p) ->
            despawn(p)
        }
    }
}
"""
    try:
        _exec_source(double_despawn_src)
    except RuntimeError as exc:
        assert "Dead Reference Error" in str(exc), str(exc)
        assert "World.Plankton#1" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Dead Reference Error on double despawn")

    # Static checks for despawn misuse
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() { path { despawn(123) } }
}
""",
        "despawn_non_ref",
        "Despawn Error",
    )
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    shape External {
        mapping kill_it(p: Ref<World.Plankton>) { path { despawn(p) } }
    }
}
""",
        "despawn_from_non_parent",
        "Access Error",
    )

    print("  [PASS] case4_despawn_and_dead_reference_error_detection")


def test_case5_population_observation_ownership_and_boundary_rules():
    """Case 5: `count_of`, property ownership, `boundary mapping`, purity, and input traversal."""
    src = """\
space World {
    properties {
        a: Ref<Plankton>
        b: Ref<Plankton>
    }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        mapping decay() -> Number {
            path {
                energy := 1 ->
                energy
            }
        }
        boundary mapping inspect_energy() -> Number {
            path { energy }
        }
    }

    mapping add_one() -> Ref<Plankton> {
        path { spawn(Plankton) }
    }

    mapping remove_a() {
        path { despawn(a) }
    }

    mapping spawn_both() {
        path {
            a := spawn(Plankton) ->
            b := spawn(Plankton)
        }
    }

    boundary mapping current_count() -> Number {
        path { count_of(Plankton) }
    }

    boundary shape Keeper {
        input decision

        observe mapping see_count() -> Number {
            path { World.current_count() }
        }

        observe mapping see_one(p: Ref<World.Plankton>) -> Number {
            path { p.inspect_energy() }
        }

        mapping populate() {
            path {
                decision ->
                World.spawn_both()
            }
        }

        mapping prune() {
            path {
                decision ->
                World.remove_a()
            }
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    with contextlib.redirect_stdout(io.StringIO()):
        analyzer = SemanticAnalyzer(stdlib_path=STDLIB)
        analyzer.visit_list(ast)
        issues = verify_ir(ast_to_ir(ast), analyzer.symbol_table)
        assert not issues, issues
        interp = Interpreter(analyzer.symbol_table)
        for node in ast:
            interp._register_container_mappings(node, node.qualified_name or node.name)
        for node in ast:
            interp.execute(node)

        c0 = interp.execute_MappingDef("World.Keeper.see_count")
        interp.execute_MappingDef("World.Keeper.populate")
        c1 = interp.execute_MappingDef("World.Keeper.see_count")
        b_ref = interp.runtime_state["World"]["properties"]["b"]
        e_b = interp.execute_MappingDef("World.Keeper.see_one", [b_ref])
        interp.execute_MappingDef("World.Keeper.prune")
        c2 = interp.execute_MappingDef("World.Keeper.see_count")

    assert (c0, c1, c2) == (0, 2, 1), f"Expected (0, 2, 1), got {(c0, c1, c2)}"
    assert e_b == 2.0, f"Expected 2.0, got {e_b}"

    # Pillar 4: Direct read/write of dynamic instance property via reference -> Access Error
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.energy
        }
    }
}
""",
        "read_instance_prop_via_ref",
        "Access Error",
    )
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        mapping m() { path { energy } }
    }
    mapping main() {
        path {
            p := spawn(Plankton) ->
            p.energy := 9
        }
    }
}
""",
        "write_instance_prop_via_ref",
        "Access Error",
    )

    # Pillar 4: `count_of` outside parent container -> Access Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    boundary shape Keeper {
        observe mapping leak() -> Number {
            path { count_of(World.Plankton) }
        }
    }
}
""",
        "count_of_from_non_parent",
        "Access Error",
    )

    # Pillar 4: `boundary mapping` of dynamic species cannot be called from non-boundary container
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        boundary mapping secret() -> Number { path { energy } }
    }
    mapping bypass() -> Number {
        path {
            p := spawn(Plankton) ->
            p.secret()
        }
    }
}
""",
        "boundary_mapping_on_species_bypass",
        "Access Error",
    )

    # Boundary purity: `observe mapping` reaching `spawn`, `despawn`, or `p.mutate()` -> Purity Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping make_one() -> Ref<Plankton> { path { spawn(Plankton) } }
    boundary shape Keeper {
        observe mapping impure_spawn() -> Ref<World.Plankton> {
            path { World.make_one() }
        }
    }
}
""",
        "observe_reaches_spawn",
        "Purity Error",
    )
    _assert_static_rejected(
        """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        mapping mutate() -> Number { path { energy := 1 -> energy } }
    }
    boundary shape Keeper {
        observe mapping impure_ref_call(x: Ref<World.Plankton>) -> Number {
            path { x.mutate() }
        }
    }
}
""",
        "observe_reaches_ref_mutate",
        "Purity Error",
    )

    # Boundary intervention without input point reaching `spawn` -> Boundary Error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping make_one() -> Ref<Plankton> { path { spawn(Plankton) } }
    boundary shape Keeper {
        input decision
        mapping sneaky_spawn() -> Ref<World.Plankton> {
            path { World.make_one() }
        }
    }
}
""",
        "intervention_spawn_without_input",
        "Boundary Error",
    )

    print("  [PASS] case5_population_observation_ownership_and_boundary_rules")


def test_case6_pillar1_static_name_resolution_and_no_direct_instance_naming():
    """Case 6: Pillar 1 — undeclared names remain static errors; instances cannot be named in text."""
    # Undeclared name in dynamic program is still a static error
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() { path { ghost_step } }
}
""",
        "undeclared_name_still_error",
        "Undeclared undefined name",
    )

    # Naming issued instance with `#` fails lexing
    try:
        Lexer("space World { mapping main() { path { World.Plankton#1 } } }").tokenize()
    except SyntaxError as exc:
        assert "#" in str(exc), str(exc)
    else:
        raise AssertionError("Expected SyntaxError for '#' in instance name")

    # Naming instance with numeric dot segment `World.Plankton.1` fails parsing
    try:
        Parser(
            Lexer("space World { mapping main() { path { World.Plankton.1 } } }").tokenize()
        ).parse_program()
    except SyntaxError:
        pass
    else:
        raise AssertionError("Expected SyntaxError for numeric segment '.1'")

    # Naming instance via synthesized identifier `World.Plankton_1` or `Plankton_1` fails statically
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() { path { World.Plankton_1 } }
}
""",
        "named_instance_qualified_underscore",
        "Unresolved qualified name",
    )
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() { path { Plankton_1 } }
}
""",
        "named_instance_local_underscore",
        "Undeclared undefined name",
    )

    # Calling species mapping statically (without a reference value) fails statically
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping tick() { path { end } } }
    mapping main() { path { World.Plankton.tick() } }
}
""",
        "static_call_on_species",
        "Species Error",
    )

    # Reading species property statically from parent fails statically
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton {
        properties { energy: Number = 3 }
        mapping m() { path { energy } }
    }
    mapping main() { path { World.Plankton.energy } }
}
""",
        "static_prop_read_on_species",
        "Access Error",
    )

    # Using species name bare in path fails statically
    _assert_static_rejected(
        """\
space World {
    dynamic shape Plankton { mapping m() { path { end } } }
    mapping main() { path { Plankton } }
}
""",
        "bare_species_in_path",
        "Species Error",
    )

    print("  [PASS] case6_pillar1_static_name_resolution_and_no_direct_instance_naming")


def test_case7_c_codegen_explicit_rejection():
    """Case 7: C codegen explicitly rejects programs using dynamic generation (never emits broken C)."""
    src = """\
space World {
    properties { p: Ref<Plankton> }
    dynamic shape Plankton {
        properties { energy: Number = 2 }
        mapping read() -> Number { path { energy } }
    }
    mapping main() -> Number {
        path {
            p := spawn(Plankton) ->
            count_of(Plankton)
        }
    }
}
"""
    # Direct API ir_to_c raises NotImplementedError
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ir = ast_to_ir(ast)
    try:
        ir_to_c(ir)
    except NotImplementedError as exc:
        assert "dynamic generation" in str(exc).lower(), str(exc)
    else:
        raise AssertionError("Expected ir_to_c to raise NotImplementedError for dynamic generation")

    # CLI `topos.py c` rejects with exit 1, empty stdout, clear stderr
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p = _run_cli("c", src, wd, "dyn_c_reject.topology")
        assert p.returncode == 1, f"Expected exit 1, got {p.returncode}"
        assert p.stdout == "", f"Expected empty stdout on C rejection, got:\n{p.stdout}"
        assert "dynamic generation" in p.stderr.lower(), f"Expected explicit stderr:\n{p.stderr}"

    print("  [PASS] case7_c_codegen_explicit_rejection")


def test_case8_benchmark_aquarium_dynamic():
    """Case 8: End-to-end verification of `programs/aquarium_dynamic/` benchmark."""
    bench_dir = ROOT / "programs" / "aquarium_dynamic"
    prog_path = bench_dir / "aquarium_dynamic.topology"
    driver_path = bench_dir / "driver.py"
    expected_path = bench_dir / "expected_runs.txt"

    # CLI check & verify pass
    p_check = subprocess.run(
        [sys.executable, "topos.py", "check", str(prog_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    assert "[Unresolved] unknown declaration 'Aquarium.Keeper.decision'" in p_check.stdout

    p_verify = subprocess.run(
        [sys.executable, "topos.py", "verify", str(prog_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
    assert "[Verify] OK" in p_verify.stdout

    # CLI ir reports 0 undeclared and declared unknowns for decision
    p_ir = subprocess.run(
        [sys.executable, "topos.py", "ir", str(prog_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_ir.returncode == 0, p_ir.stderr
    ir_payload = json.loads(p_ir.stdout)
    undeclared = [u for u in ir_payload["unresolved"] if not u["declared"]]
    assert undeclared == [], f"Unexpected undeclared items in benchmark IR: {undeclared}"

    # CLI run through boundary entry point shows all spawn/despawn events with full names
    p_run = subprocess.run(
        [sys.executable, "topos.py", "run", str(prog_path), "--entry", "Aquarium.Keeper.run_demo"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_run.returncode == 0, p_run.stdout + p_run.stderr
    for seq in range(1, 6):
        assert f"[Spawn] Aquarium.Plankton#{seq}" in p_run.stdout
    for seq in (1, 2, 4):
        assert f"[Despawn] Aquarium.Plankton#{seq}" in p_run.stdout

    # Boundary entry-point restriction rejects non-boundary entry point
    p_bad_entry = subprocess.run(
        [sys.executable, "topos.py", "run", str(prog_path), "--entry", "Aquarium.advance_day"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_bad_entry.returncode == 1
    assert "Entry Point Error" in p_bad_entry.stderr

    # CLI c explicitly rejects the benchmark
    p_c = subprocess.run(
        [sys.executable, "topos.py", "c", str(prog_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_c.returncode == 1
    assert p_c.stdout == ""
    assert "dynamic generation" in p_c.stderr.lower()

    # Driver matches expected_runs.txt exactly and demonstrates increase & decrease
    p_drv = subprocess.run(
        [sys.executable, str(driver_path)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert p_drv.returncode == 0, p_drv.stdout + p_drv.stderr
    expected_txt = expected_path.read_text(encoding="utf-8")
    assert p_drv.stdout == expected_txt, (
        f"Driver output differs from expected_runs.txt!\nGOT:\n{p_drv.stdout}\nEXPECTED:\n{expected_txt}"
    )
    assert "initial=0" in p_drv.stdout
    assert "spawns=5" in p_drv.stdout
    assert "despawns=3" in p_drv.stdout
    assert "final=2" in p_drv.stdout
    assert "observe_pure=7/7" in p_drv.stdout

    print("  [PASS] case8_benchmark_aquarium_dynamic")


if __name__ == "__main__":
    test_case1_species_declaration_syntax_ast_ir_and_placements()
    test_case2_spawn_deterministic_names_isolation_and_invariants()
    test_case3_reference_values_type_checking_and_operations()
    test_case4_despawn_and_dead_reference_error_detection()
    test_case5_population_observation_ownership_and_boundary_rules()
    test_case6_pillar1_static_name_resolution_and_no_direct_instance_naming()
    test_case7_c_codegen_explicit_rejection()
    test_case8_benchmark_aquarium_dynamic()
    print("dynamic_ext: 8/8 cases passed")
