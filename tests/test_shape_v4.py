#!/usr/bin/env python3
"""v4 Stage 2 acceptance tests: shape, nested shapes, nested mappings, ownership isolation, invariants, and IR.

Covers SHAPE_SPEC.md rules 1-6 and all required verification cases:
1. Basic shape: declaration (properties/mapping/shape, no boundary syntax),
   local & space-wide shapes (Axiom 3), internal mapping execution, local display
   name invariance, C99 generation/compilation & byte-for-byte stdout parity,
   plus structural syntax/call restrictions (no top-level shape, no space inside
   shape, no shape inside mapping, cannot call shape as a mapping).
2. Nested shapes & full qualified name references:
   multi-level nested shapes (World.Dungeon.Room.Chest), coexistence of same-named
   shapes/mappings/properties across containers, shape types & type-equivalence
   normalization, partial/unqualified external shape/mapping references rejected,
   same-container collisions involving shape rejected, C99 parity.
3. Nested mappings:
   definition & invocation (local inside outer mapping, full qualified name from
   outside), multi-level nested mappings, nested mapping inside a shape's mapping,
   strict isolation (nested mapping cannot read outer locals or ancestor container
   properties statically or at runtime in Python & C), nested mapping collisions,
   display name invariance & C99 parity.
4. Full ownership enforcement for properties (Decision 3 / grammar-spec §4.2):
   parent space -> child shape, child shape -> parent space, sibling shape -> sibling
   shape, other space -> shape, nested mapping -> owning container:
   - direct read (unqualified & qualified across bare step, call arg, match target,
     property default, invariant) is a static error in check, verify, and c.
   - direct write attempt (assignment in path / qualified property decl) is a static
     error in check, verify, and c.
   - runtime enforcement (bypassing SemanticAnalyzer) blocks leaks in BOTH
     Interpreter and C runtime with identical output.
   - self-qualified access inside owning shape and access via shape mapping calls
     succeed with Python/C parity.
5. Invariants inside shapes (static & runtime):
   - static `preserves_euler_characteristic()` in shape: valid passes, violated
     fails in check, verify, and c; scoped strictly to owning shape.
   - runtime comparison (`hp > 0`, `limit = 1`) and `monotonic(...)` inside shape
     and shape's mapping: valid passes with C parity; violated halts with
     `[Invariant] Violation` in BOTH Interpreter and compiled C.
6. IR round-trip & unresolved enumeration for programs containing shapes & nested mappings:
   - IR conversion, JSON serialization, source positions, qualified_name metadata.
   - `reconstruct_paths(ir) == normalize_ast_paths(ast)` across spaces, nested
     shapes, and nested mappings.
   - `collect_unresolved(ir)` (API and `topos.py ir`) accurately distinguishes
     resolved local/nested/qualified mappings from unresolved and unqualified
     cross-container steps.

Run: python3 tests/test_shape_v4.py  (or pytest)
"""
import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from src.ast_nodes import ASTNode, MappingDef, ShapeDef, SpaceDef, ast_to_jsonable  # noqa: E402
from src.codegen import ir_to_c  # noqa: E402
from src.compiler import Interpreter  # noqa: E402
from src.ir import (  # noqa: E402
    IRNode,
    IRProgram,
    IRShape,
    Transition,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")


def _run_cli_on_source(
    command: str, source: str, workdir: Path, name: str = "case.topology"
) -> subprocess.CompletedProcess:
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "topos.py", command, str(fpath)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _extract_runtime(stdout: str) -> str:
    idx = stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker not found:\n{stdout}"
    return stdout[idx:]


def _compile_and_run_c(
    gcc_path: str, c_source: str, workdir: Path, stem: str
) -> subprocess.CompletedProcess:
    c_file = workdir / f"{stem}.c"
    bin_file = workdir / f"{stem}.out"
    c_file.write_text(c_source, encoding="utf-8")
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
    assert comp.returncode == 0, f"gcc failed for {stem}:\n{comp.stderr}\n{c_source}"
    assert comp.stderr == "", f"gcc warnings for {stem}:\n{comp.stderr}"
    return subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)


def _assert_static_error_all_layers(
    source: str, label: str, expected_fragment: str = ""
) -> None:
    """Assert source is statically rejected by check, verify, and c."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", source, wd, f"{label}.topology")
        assert p_check.returncode == 1, (
            f"{label}: check expected exit 1, got {p_check.returncode}\n"
            f"{p_check.stdout}\n{p_check.stderr}"
        )
        if expected_fragment:
            assert expected_fragment in (p_check.stdout + p_check.stderr), (
                f"{label}: expected {expected_fragment!r} in check output:\n"
                f"{p_check.stdout}\n{p_check.stderr}"
            )

        p_verify = _run_cli_on_source("verify", source, wd, f"{label}.topology")
        assert p_verify.returncode == 1, (
            f"{label}: verify expected exit 1, got {p_verify.returncode}\n"
            f"{p_verify.stdout}\n{p_verify.stderr}"
        )
        if expected_fragment:
            assert expected_fragment in (p_verify.stdout + p_verify.stderr), (
                f"{label}: expected {expected_fragment!r} in verify output:\n"
                f"{p_verify.stdout}\n{p_verify.stderr}"
            )

        p_c = _run_cli_on_source("c", source, wd, f"{label}.topology")
        assert p_c.returncode == 1, f"{label}: c expected exit 1, got {p_c.returncode}"
        assert p_c.stdout == "", f"{label}: c stdout must be empty on error:\n{p_c.stdout}"
        assert p_c.stderr.strip() != "", f"{label}: c stderr must be non-empty"


def _walk_ast(node):
    if isinstance(node, ASTNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from _walk_ast(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from _walk_ast(x)


def _walk_ir(node):
    if isinstance(node, IRProgram):
        for s in node.spaces:
            yield from _walk_ir(s)
    elif isinstance(node, IRNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from _walk_ir(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from _walk_ir(x)


def test_case1_shape_basic_exec_display_and_c_parity():
    """Case 1: Basic shape declaration (local & field-like), execution, local display names, C parity, and syntax bounds."""
    src = """\
space World {
    properties {
        world_name: String = "Terra"
    }
    shape GravityField {
        properties {
            g: Number = 9.8
        }
        mapping strength() {
            path {
                g
            }
        }
    }
    shape Inn {
        properties {
            rooms: Number = 4
            label: String = "Rested"
        }
        mapping greet(guest: String) {
            path {
                token(label, guest)
            }
        }
        mapping check_in(guest: String) {
            path {
                greet(guest)
            }
        }
    }
    mapping main() {
        path {
            pair(World.GravityField.strength(), World.Inn.check_in(world_name))
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert len(ast) == 1 and isinstance(ast[0], SpaceDef)
    shapes = [m for m in ast[0].members if isinstance(m, ShapeDef)]
    assert [s.name for s in shapes] == ["GravityField", "Inn"]
    assert [s.qualified_name for s in shapes] == ["World.GravityField", "World.Inn"]
    assert shapes[1].properties[0].qualified_name == "World.Inn.rooms"
    assert shapes[1].members[0].qualified_name == "World.Inn.greet"
    assert all(n.line >= 1 and n.column >= 1 for n in _walk_ast(ast))

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src, wd, "basic_shape.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src, wd, "basic_shape.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src, wd, "basic_shape.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)

        # Verify expected runtime trace and local display name invariance
        assert "[Run] Entering Space: World" in py_rt, py_rt
        assert "[Run] Entering Shape: GravityField" in py_rt, py_rt
        assert "[Run] Entering Shape: Inn" in py_rt, py_rt
        assert "[Exec] Mapping 'strength'" in py_rt, py_rt
        assert "[Exec] Mapping 'check_in'" in py_rt, py_rt
        assert "[Exec] Mapping 'greet'" in py_rt, py_rt
        assert "(9.8, TOKEN(Rested: Terra))" in py_rt, py_rt
        # Qualified names must NOT leak into runtime trace
        assert "World.GravityField" not in py_rt, py_rt
        assert "World.Inn" not in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        assert gcc_path is not None, "gcc required for C parity test"
        p_c = _run_cli_on_source("c", src, wd, "basic_shape.topology")
        assert p_c.returncode == 0, p_c.stderr
        assert p_c.stderr == ""
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "basic_shape")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Structural syntax errors: top-level shape, space inside shape, shape inside mapping, dotted shape name
    bad_syntax = {
        "top_level_shape": "shape Lone { mapping f() { path { end } } }",
        "space_inside_shape": "space W { shape S { space Inner {} } }",
        "shape_inside_mapping": "space W { mapping m() { shape Inner {} path { end } } }",
        "dotted_shape_name": "space W { shape A.B { mapping f() { path { end } } } }",
        "properties_after_shape": "space W { shape A {} properties { x: Number = 1 } }",
    }
    for name, bad_src in bad_syntax.items():
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as e:
            assert POS_RE.search(str(e)), (name, str(e))
        else:
            raise AssertionError(f"{name}: expected SyntaxError")

    # Axiom 1: Calling a shape (locally or by qualified name) is a static Call Error
    _assert_static_error_all_layers(
        """\
space W {
    shape Box {}
    mapping main() { path { Box() } }
}
""",
        "call_local_shape",
        "Cannot call shape",
    )
    _assert_static_error_all_layers(
        """\
space W {
    shape Box {}
    mapping main() { path { W.Box() } }
}
""",
        "call_qualified_shape",
        "Cannot call shape",
    )


def test_case2_nested_shapes_qualified_refs_types_and_collisions():
    """Case 2: Nested shapes, full qualified names, shape types, coexistence, and collisions."""
    src_ok = """\
space World {
    shape Hero {}
    shape Dungeon {
        properties {
            tag: String = "DUNGEON"
        }
        shape Room {
            properties {
                tag: String = "ROOM"
            }
            shape Chest {
                properties {
                    tag: String = "CHEST"
                }
                mapping open(x: String) {
                    path {
                        token(tag, x)
                    }
                }
            }
            mapping enter(h: World.Hero): World.Hero -> World.Hero {
                path {
                    init
                }
            }
            mapping describe() {
                path {
                    World.Dungeon.Room.Chest.open(tag)
                }
            }
        }
        mapping describe() {
            path {
                pair(tag, World.Dungeon.Room.describe())
            }
        }
    }
    mapping journey(): Hero -> Hero {
        path {
            World.Dungeon.Room.enter
        }
    }
    mapping main() {
        path {
            journey -> World.Dungeon.describe
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_ok, wd, "nested_shapes.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src_ok, wd, "nested_shapes.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src_ok, wd, "nested_shapes.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "(DUNGEON, TOKEN(CHEST: ROOM))" in py_rt, py_rt
        assert "World.Dungeon" not in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        assert gcc_path is not None
        p_c = _run_cli_on_source("c", src_ok, wd, "nested_shapes.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "nested_shapes")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Partial/relative qualified name (missing outermost space `World.`) is a static error
    _assert_static_error_all_layers(
        """\
space World {
    shape Dungeon {
        mapping enter() { path { end } }
    }
    mapping main() {
        path { Dungeon.enter }
    }
}
""",
        "partial_qname_ref",
        "Unresolved qualified name",
    )

    # Unqualified reference to nested shape's mapping is a static error
    _assert_static_error_all_layers(
        """\
space World {
    shape Dungeon {
        mapping enter() { path { end } }
    }
    mapping main() {
        path { enter }
    }
}
""",
        "unqual_child_shape_mapping",
        "Unqualified reference to external mapping",
    )

    # Distinct shapes with same local name (World.Hero vs World.Dungeon.Hero) are distinct types
    _assert_static_error_all_layers(
        """\
space World {
    shape Hero {}
    shape Dungeon {
        shape Hero {}
        mapping step(): Hero -> Hero {
            path { init }
        }
    }
    mapping bad(): Hero -> Hero {
        path {
            World.Dungeon.step
        }
    }
}
""",
        "distinct_shape_types_mismatch",
        "Composition Error",
    )

    # Unqualified reference to sibling shape as a type is a static error
    _assert_static_error_all_layers(
        """\
space World {
    shape Hero {}
    shape Dungeon {
        mapping enter(h: Hero) { path { h } }
    }
}
""",
        "unqual_sibling_shape_type",
        "Unqualified reference to external shape",
    )

    # Same-container collisions involving shape
    shape_collisions = {
        "shape_vs_shape": """\
space W {
    shape A {}
    shape A {}
}
""",
        "shape_vs_prop": """\
space W {
    properties { A: Number = 1 }
    shape A {}
}
""",
        "shape_vs_mapping": """\
space W {
    shape A {}
    mapping A() { path { end } }
}
""",
        "param_vs_shape": """\
space W {
    shape A {}
    mapping main(A: Number) { path { A } }
}
""",
        "local_prop_vs_shape": """\
space W {
    shape A {}
    mapping main() {
        properties { A: Number = 1 }
        path { A }
    }
}
""",
        "nested_shape_inner_collision": """\
space W {
    shape D {
        properties { x: Number = 1 }
        mapping x() { path { end } }
    }
}
""",
    }
    for label, bad_src in shape_collisions.items():
        _assert_static_error_all_layers(bad_src, label, "Name Collision")


def test_case3_nested_mappings_definition_invocation_and_isolation():
    """Case 3: Nested mappings (definition, local/qualified invocation, isolation, collisions, C parity)."""
    src_ok = """\
space Calc {
    shape Pipeline {
        properties {
            prefix: String = "PIPE"
        }
        mapping run(item: String) {
            mapping step1(v: String) {
                mapping leaf(z: String) {
                    path {
                        token("LEAF", z)
                    }
                }
                path {
                    leaf(v)
                }
            }
            mapping step2(v: String) {
                path {
                    token("DONE", v)
                }
            }
            path {
                step1(item) -> step2 -> pair(prefix, step2(step1(item)))
            }
        }
    }
    mapping main() {
        path {
            pair(
                Calc.Pipeline.run("data"),
                Calc.Pipeline.run.step1.leaf("direct")
            )
        }
    }
}
"""
    ast = Parser(Lexer(src_ok).tokenize()).parse_program()
    pipeline = [m for m in ast[0].members if isinstance(m, ShapeDef)][0]
    run_m = [m for m in pipeline.members if isinstance(m, MappingDef)][0]
    assert run_m.qualified_name == "Calc.Pipeline.run"
    assert [sub.qualified_name for sub in run_m.members] == [
        "Calc.Pipeline.run.step1",
        "Calc.Pipeline.run.step2",
    ]
    assert run_m.members[0].members[0].qualified_name == "Calc.Pipeline.run.step1.leaf"

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_ok, wd, "nested_map.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src_ok, wd, "nested_map.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src_ok, wd, "nested_map.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "((PIPE, TOKEN(DONE: TOKEN(LEAF: data))), TOKEN(LEAF: direct))" in py_rt, py_rt
        # Local display names only
        assert "Calc.Pipeline" not in py_rt, py_rt
        assert "step1.leaf" not in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        assert gcc_path is not None
        p_c = _run_cli_on_source("c", src_ok, wd, "nested_map.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "nested_map")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Unqualified external call to a nested mapping is a static error
    _assert_static_error_all_layers(
        """\
space S {
    mapping outer() {
        mapping inner() { path { end } }
        path { inner }
    }
    mapping main() {
        path { inner }
    }
}
""",
        "unqual_nested_mapping_outside",
        "Unqualified reference to external mapping",
    )

    # Nested mapping cannot access outer mapping's parameter or local property (no scope chain)
    src_nested_outer_local = """\
space S {
    mapping outer(outer_p: Number) {
        mapping inner() {
            path { outer_p }
        }
        path { inner }
    }
    mapping main() {
        path { outer(77) }
    }
}
"""
    _assert_static_error_all_layers(src_nested_outer_local, "nested_reads_outer_param", "local variable")

    # Nested mapping cannot directly read enclosing space/shape property (Decision 3: direct mappings only)
    src_nested_owner_prop = """\
space S {
    properties {
        secret: Number = 55
    }
    mapping outer() {
        mapping inner() {
            path { S.secret }
        }
        path { inner }
    }
    mapping main() {
        path { outer }
    }
}
"""
    _assert_static_error_all_layers(src_nested_owner_prop, "nested_reads_owner_prop_qual", "Access Error")

    # Runtime check (bypassing SemanticAnalyzer): nested mapping leaks neither outer param nor space prop
    for label, src, forbidden in (
        ("rt_nested_no_outer_param", src_nested_outer_local, "77.0"),
        ("rt_nested_no_owner_prop", src_nested_owner_prop, "55.0"),
    ):
        ast_rt = Parser(Lexer(src).tokenize()).parse_program()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            Interpreter({}).run(ast_rt)
        py_out = buf.getvalue()
        assert f"(out: {forbidden})" not in py_out, f"{label} Python leaked {forbidden}:\n{py_out}"

        gcc_path = shutil.which("gcc")
        assert gcc_path is not None
        c_src = ir_to_c(ast_to_ir(ast_rt))
        with tempfile.TemporaryDirectory() as tmp:
            c_run = _compile_and_run_c(gcc_path, c_src, Path(tmp), label)
            assert c_run.returncode == 0, c_run.stderr
            assert f"(out: {forbidden})" not in c_run.stdout, (
                f"{label} C leaked {forbidden}:\n{c_run.stdout}"
            )
            assert c_run.stdout == py_out, f"{label} PY vs C mismatch:\nPY:\n{py_out}\nC:\n{c_run.stdout}"

    # Nested mapping name collisions
    nested_collisions = {
        "nested_vs_outer_param": """\
space S {
    mapping outer(h: Number) {
        mapping h() { path { end } }
        path { h }
    }
}
""",
        "nested_vs_outer_local": """\
space S {
    mapping outer() {
        properties { h: Number = 1 }
        mapping h() { path { end } }
        path { h }
    }
}
""",
        "nested_vs_space_member": """\
space S {
    properties { h: Number = 1 }
    mapping outer() {
        mapping h() { path { end } }
        path { h }
    }
}
""",
        "nested_vs_nested": """\
space S {
    mapping outer() {
        mapping h() { path { end } }
        mapping h() { path { init } }
        path { h }
    }
}
""",
    }
    for label, bad_src in nested_collisions.items():
        _assert_static_error_all_layers(bad_src, label, "Name Collision")


def test_case4_property_ownership_enforcement_reads_writes_and_runtime():
    """Case 4: Cross-container property direct reads & writes are statically rejected and runtime-isolated."""
    # 4a: Parent space reading child shape property (unqualified & qualified, step / arg / match / default / invariant)
    read_error_cases = [
        (
            "space_reads_shape_prop_qual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() { path { World.Vault.gold } }
}
""",
            "Access Error",
        ),
        (
            "space_reads_shape_prop_unqual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() { path { gold } }
}
""",
            "external property",
        ),
        (
            "shape_reads_parent_space_prop_qual",
            """\
space World {
    properties { tax: Number = 10 }
    shape Shop {
        mapping price() { path { World.tax } }
    }
}
""",
            "Access Error",
        ),
        (
            "shape_reads_parent_space_prop_unqual",
            """\
space World {
    properties { tax: Number = 10 }
    shape Shop {
        mapping price() { path { tax } }
    }
}
""",
            "external property",
        ),
        (
            "sibling_shape_reads_shape_prop_qual",
            """\
space World {
    shape Left {
        properties { secret: Number = 42 }
    }
    shape Right {
        mapping steal() { path { World.Left.secret } }
    }
}
""",
            "Access Error",
        ),
        (
            "other_space_reads_shape_prop_qual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
}
space Thief {
    mapping main() { path { token(World.Vault.gold) } }
}
""",
            "Access Error",
        ),
        (
            "other_space_match_on_shape_prop",
            """\
space World {
    shape Vault {
        properties { status: String = "locked" }
    }
}
space Thief {
    mapping main() {
        path {
            match(World.Vault.status) {
                "locked" -> { path { end } }
            }
        }
    }
}
""",
            "Access Error",
        ),
        (
            "prop_default_reads_other_shape_prop",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    shape Copy {
        properties { stolen: Number = World.Vault.gold }
    }
}
""",
            "Access Error",
        ),
        (
            "invariant_reads_other_shape_prop",
            """\
space World {
    properties {
        invariant World.Vault.gold > 0
    }
    shape Vault {
        properties { gold: Number = 100 }
    }
}
""",
            "Access Error",
        ),
        (
            "nested_shape_reads_parent_shape_prop",
            """\
space World {
    shape Outer {
        properties { hp: Number = 50 }
        shape Inner {
            mapping peek() { path { World.Outer.hp } }
        }
    }
}
""",
            "Access Error",
        ),
    ]
    for label, src, frag in read_error_cases:
        _assert_static_error_all_layers(src, label, frag)

    # 4b: Direct write attempts to another container's property (path assignment & qualified property decl)
    write_error_cases = [
        (
            "write_shape_prop_in_path_qual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() {
        path { World.Vault.gold = 0 }
    }
}
""",
        ),
        (
            "write_shape_prop_in_path_unqual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() {
        path { gold = 0 }
    }
}
""",
        ),
        (
            "write_shape_prop_in_properties_qual",
            """\
space World {
    properties {
        World.Vault.gold: Number = 0
    }
    shape Vault {
        properties { gold: Number = 100 }
    }
}
""",
        ),
    ]
    for label, src in write_error_cases:
        _assert_static_error_all_layers(src, label, "Syntax Error")

    # 4c: Runtime isolation (bypassing SemanticAnalyzer) in BOTH Interpreter and C runtime
    rt_isolation_cases = [
        (
            "rt_space_cannot_read_child_shape_prop",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() {
        path { World.Vault.gold -> gold }
    }
}
""",
            "100.0",
        ),
        (
            "rt_child_shape_cannot_read_parent_space_prop",
            """\
space World {
    properties { tax: Number = 88 }
    shape Shop {
        mapping peek() {
            path { World.tax -> tax }
        }
    }
    mapping main() {
        path { World.Shop.peek }
    }
}
""",
            "88.0",
        ),
        (
            "rt_sibling_shape_cannot_read_sibling_prop",
            """\
space World {
    shape Left {
        properties { secret: Number = 42 }
    }
    shape Right {
        mapping steal() {
            path { World.Left.secret -> secret }
        }
    }
    mapping main() {
        path { World.Right.steal }
    }
}
""",
            "42.0",
        ),
    ]
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    for label, src, forbidden in rt_isolation_cases:
        ast = Parser(Lexer(src).tokenize()).parse_program()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            Interpreter({}).run(ast)
        py_out = buf.getvalue()
        # The forbidden value may appear in [Init] Property, but MUST NOT appear in any Step output
        step_lines = [ln for ln in py_out.splitlines() if "-> Step:" in ln]
        assert step_lines and all(f"(out: {forbidden})" not in ln for ln in step_lines), (
            f"{label} Python leaked {forbidden}:\n{py_out}"
        )

        c_src = ir_to_c(ast_to_ir(ast))
        with tempfile.TemporaryDirectory() as tmp:
            c_run = _compile_and_run_c(gcc_path, c_src, Path(tmp), label)
            assert c_run.returncode == 0, c_run.stderr
            c_steps = [ln for ln in c_run.stdout.splitlines() if "-> Step:" in ln]
            assert c_steps and all(f"(out: {forbidden})" not in ln for ln in c_steps), (
                f"{label} C leaked {forbidden}:\n{c_run.stdout}"
            )
            assert c_run.stdout == py_out, f"{label} PY vs C mismatch:\nPY:\n{py_out}\nC:\n{c_run.stdout}"

    # 4d: Legal access — self-qualified inside owning shape & external access via mapping call
    src_legal = """\
space World {
    shape Vault {
        properties {
            gold: Number = 100
        }
        mapping read_gold() {
            path {
                World.Vault.gold
            }
        }
    }
    mapping main() {
        path {
            World.Vault.read_gold
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli_on_source("check", src_legal, wd, "legal_prop.topology").returncode == 0
        assert _run_cli_on_source("verify", src_legal, wd, "legal_prop.topology").returncode == 0
        p_run = _run_cli_on_source("run", src_legal, wd, "legal_prop.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "-> Step: gold (out: 100.0)" in py_rt, py_rt
        assert "-> Step: read_gold (out: 100.0)" in py_rt, py_rt
        p_c = _run_cli_on_source("c", src_legal, wd, "legal_prop.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "legal_prop")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


def test_case5_shape_invariants_static_and_runtime():
    """Case 5: Static & runtime invariants inside shapes (pass & detect in check/verify/run/c)."""
    # 5a: Static preserves_euler_characteristic() inside shape — valid (Torus -> KleinBottle)
    src_euler_ok = """\
space Geometry {
    shape Surface {
        properties {
            invariant preserves_euler_characteristic()
        }
        mapping deform(): Torus -> KleinBottle {
            path {
                Torus -> KleinBottle
            }
        }
    }
    mapping main() {
        path {
            Geometry.Surface.deform
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_euler_ok, wd, "shape_euler_ok.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli_on_source("verify", src_euler_ok, wd, "shape_euler_ok.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

    # 5b: Static preserves_euler_characteristic() inside shape — violated (Sphere -> Torus)
    #     Using a lambda step makes cursor_type indeterminate so detection comes STRICTLY
    #     from the shape's `preserves_euler_characteristic()` invariant (non-vacuous)!
    src_euler_bad = """\
space Geometry {
    shape Surface {
        properties {
            invariant preserves_euler_characteristic()
        }
        mapping tear(): Sphere -> Torus {
            path {
                (x: Sphere) { path { end } }
            }
        }
    }
}
"""
    _assert_static_error_all_layers(
        src_euler_bad, "shape_euler_bad", "preserves_euler_characteristic"
    )
    # Verify non-vacuity: removing the invariant from the shape lets the same mapping pass check/verify
    src_euler_without_inv = src_euler_bad.replace("invariant preserves_euler_characteristic()", "")
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli_on_source("check", src_euler_without_inv, wd, "no_inv.topology").returncode == 0
        assert _run_cli_on_source("verify", src_euler_without_inv, wd, "no_inv.topology").returncode == 0

    # Also verify container-scoped isolation of static invariant:
    # preserves_euler_characteristic() on parent space does NOT apply to child shape
    src_euler_scoped = """\
space Geometry {
    properties {
        invariant preserves_euler_characteristic()
    }
    shape Sub {
        mapping tear(): Sphere -> Torus {
            path {
                (x: Sphere) { path { end } }
            }
        }
    }
    mapping ok(): Torus -> KleinBottle {
        path { Torus -> KleinBottle }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli_on_source("check", src_euler_scoped, wd, "scoped_euler.topology").returncode == 0
        assert _run_cli_on_source("verify", src_euler_scoped, wd, "scoped_euler.topology").returncode == 0

    # 5c: Runtime shape comparison & mapping monotonic invariants — PASSING with C parity
    src_rt_ok = """\
space World {
    shape Reactor {
        properties {
            temp: Number = 50
            invariant temp > 0
            invariant temp < 100
        }
        mapping wrap(v: String) {
            path { v }
        }
        mapping tick(step_val: String) {
            properties {
                cur: String = wrap(step_val)
                invariant monotonic(cur)
            }
            path {
                match(cur) {
                    "1" -> { path { tick("2") } }
                    "2" -> { path { tick("3") } }
                    _ -> { path { temp } }
                }
            }
        }
    }
    mapping main() {
        path {
            World.Reactor.tick("1")
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli_on_source("check", src_rt_ok, wd, "shape_inv_ok.topology").returncode == 0
        assert _run_cli_on_source("verify", src_rt_ok, wd, "shape_inv_ok.topology").returncode == 0
        p_run = _run_cli_on_source("run", src_rt_ok, wd, "shape_inv_ok.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        p_c = _run_cli_on_source("c", src_rt_ok, wd, "shape_inv_ok.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "shape_inv_ok")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # 5d: Runtime shape property comparison VIOLATION — detected in BOTH Interpreter and C
    src_rt_cmp_bad = """\
space World {
    shape Reactor {
        properties {
            temp: Number = 0
            invariant temp > 0
        }
        mapping read_temp() {
            path { temp }
        }
    }
    mapping main() {
        path { World.Reactor.read_temp }
    }
}
"""
    # 5e: Runtime monotonic VIOLATION inside shape's mapping — detected in BOTH Interpreter and C
    src_rt_mono_bad = """\
space World {
    shape Counter {
        properties {
            ok: Number = 1
            invariant ok = 1
        }
        mapping wrap(v: String) {
            path { v }
        }
        mapping count(n: String) {
            properties {
                seen: String = wrap(n)
                invariant monotonic(seen)
            }
            path {
                match(seen) {
                    "3" -> { path { count("1") } }
                    _ -> { path { seen } }
                }
            }
        }
    }
    mapping main() {
        path { World.Counter.count("3") }
    }
}
"""
    for label, bad_src, expected_msg in (
        ("shape_cmp_bad", src_rt_cmp_bad, "[Invariant] Violation: temp > 0"),
        ("shape_mono_bad", src_rt_mono_bad, "[Invariant] Violation: monotonic(seen)"),
    ):
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            # Statically valid
            p_check = _run_cli_on_source("check", bad_src, wd, f"{label}.topology")
            assert p_check.returncode == 0, f"{label} check failed:\n{p_check.stdout}\n{p_check.stderr}"
            p_verify = _run_cli_on_source("verify", bad_src, wd, f"{label}.topology")
            assert p_verify.returncode == 0, f"{label} verify failed:\n{p_verify.stdout}\n{p_verify.stderr}"

            # Runtime halt in Python Interpreter
            p_run = _run_cli_on_source("run", bad_src, wd, f"{label}.topology")
            combined = p_run.stdout + p_run.stderr
            assert p_run.returncode != 0, f"{label}: Python expected non-0 exit\n{combined}"
            assert expected_msg in combined, f"{label}: missing {expected_msg!r} in:\n{combined}"

            # Runtime halt in compiled C99
            p_c = _run_cli_on_source("c", bad_src, wd, f"{label}.topology")
            assert p_c.returncode == 0, p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, label)
            assert c_run.returncode != 0, f"{label}: C expected non-0 exit"
            assert expected_msg in c_run.stderr, f"{label}: missing {expected_msg!r} in C stderr:\n{c_run.stderr}"


def test_case6_ir_roundtrip_and_unresolved_with_shapes_and_nested_mappings():
    """Case 6: IR conversion, JSON, path round-trip, and unresolved enumeration with shapes & nested mappings."""
    src = """\
space GameWorld {
    shape Dungeon {
        properties {
            depth: Number = 3
        }
        shape BossRoom {
            mapping battle() {
                mapping phase_one() {
                    path {
                        spawn_boss -> init
                    }
                }
                path {
                    phase_one -> loot_drop
                }
            }
        }
        mapping enter() {
            path {
                GameWorld.Dungeon.BossRoom.battle -> end
            }
        }
    }
    mapping main() {
        path {
            GameWorld.Dungeon.enter -> GameWorld.Dungeon.BossRoom.battle.phase_one -> mystery_ending
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ir = ast_to_ir(ast)

    # All IR nodes carry valid positions and serialize cleanly to JSON
    nodes = list(_walk_ir(ir))
    assert any(isinstance(n, IRShape) and n.qualified_name == "GameWorld.Dungeon" for n in nodes)
    assert any(isinstance(n, IRShape) and n.qualified_name == "GameWorld.Dungeon.BossRoom" for n in nodes)
    assert any(
        isinstance(n, Transition) and n.qualified_name == "GameWorld.Dungeon.BossRoom.battle.phase_one"
        for n in nodes
    )
    assert all(n.line >= 1 and n.column >= 1 for n in nodes)
    json_data = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
    assert json_data["node"] == "IRProgram"
    assert json_data["spaces"][0]["shapes"][0]["node"] == "IRShape"

    # IR round-trip exact match across space, nested shapes, and nested mappings
    expected = normalize_ast_paths(ast)
    reconstructed = reconstruct_paths(ir)
    assert reconstructed == expected, f"Mismatch:\n{reconstructed}\n!=\n{expected}"
    assert set(reconstructed.keys()) == {
        "GameWorld",
        "GameWorld.Dungeon",
        "GameWorld.Dungeon.BossRoom",
    }
    assert set(reconstructed["GameWorld.Dungeon.BossRoom"].keys()) == {
        "battle",
        "battle.phase_one",
    }

    # Unresolved enumeration via API and CLI `topos.py ir`
    unresolved = collect_unresolved(ir)
    got = [(u["space"], u["mapping"], u["step"]) for u in unresolved]
    assert got == [
        ("GameWorld", "main", "mystery_ending"),
        ("GameWorld.Dungeon.BossRoom", "battle", "loot_drop"),
        ("GameWorld.Dungeon.BossRoom", "battle.phase_one", "spawn_boss"),
    ], got
    for u in unresolved:
        assert u["line"] >= 1 and u["column"] >= 1

    with tempfile.TemporaryDirectory() as tmp:
        p_ir = _run_cli_on_source("ir", src, Path(tmp), "shape_ir.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        payload = json.loads(p_ir.stdout)
        assert payload["ir"]["node"] == "IRProgram"
        cli_got = [(u["space"], u["mapping"], u["step"]) for u in payload["unresolved"]]
        assert cli_got == got, cli_got


def test_case7_entry_precedence_and_shape_lambda_isolation():
    """Case 7: Top-level space `main` takes precedence over shape `main`; lambda inside shape stays isolated."""
    src = """\
space World {
    properties {
        world_tag: String = "WORLD"
    }
    shape Sub {
        properties {
            sub_tag: String = "SUB"
        }
        mapping main() {
            path {
                (x: String) { path { sub_tag } }
            }
        }
    }
    mapping main() {
        path {
            pair(world_tag, World.Sub.main())
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli_on_source("check", src, wd, "entry_prec.topology").returncode == 0
        assert _run_cli_on_source("verify", src, wd, "entry_prec.topology").returncode == 0
        p_run = _run_cli_on_source("run", src, wd, "entry_prec.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "(WORLD, SUB)" in py_rt, py_rt
        p_c = _run_cli_on_source("c", src, wd, "entry_prec.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "entry_prec")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Lambda inside shape must NOT access parent space property
    _assert_static_error_all_layers(
        """\
space World {
    properties { world_tag: String = "WORLD" }
    shape Sub {
        mapping f() {
            path {
                (x: String) { path { World.world_tag } }
            }
        }
    }
}
""",
        "lambda_in_shape_reads_parent_prop",
        "Access Error",
    )


if __name__ == "__main__":
    cases = [
        ("case1_shape_basic_exec_display_and_c_parity", test_case1_shape_basic_exec_display_and_c_parity),
        ("case2_nested_shapes_qualified_refs_types_and_collisions", test_case2_nested_shapes_qualified_refs_types_and_collisions),
        ("case3_nested_mappings_definition_invocation_and_isolation", test_case3_nested_mappings_definition_invocation_and_isolation),
        ("case4_property_ownership_enforcement_reads_writes_and_runtime", test_case4_property_ownership_enforcement_reads_writes_and_runtime),
        ("case5_shape_invariants_static_and_runtime", test_case5_shape_invariants_static_and_runtime),
        ("case6_ir_roundtrip_and_unresolved_with_shapes_and_nested_mappings", test_case6_ir_roundtrip_and_unresolved_with_shapes_and_nested_mappings),
        ("case7_entry_precedence_and_shape_lambda_isolation", test_case7_entry_precedence_and_shape_lambda_isolation),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"shape_v4: {len(cases)}/{len(cases)} cases passed")
