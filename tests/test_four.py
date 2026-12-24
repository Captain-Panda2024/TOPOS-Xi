#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi four-feature milestone (2026-12-24).

Covers all 4 specifications:
1. Single selection (`select_one(Species, pred)`) and predicate `count_of(Species, pred)`:
   - Basic selection with bare species properties + caller scope + arithmetic expressions
   - Deterministic tie-breaking by earliest spawn order (including after despawns)
   - Zero-candidate absent Ref -> existing Dead Reference Error on method call / despawn
   - Predicate `count_of(Species, pred)` (plus backward-compatible 1-arg `count_of(Species)`)
   - Purity & boundary integration (allowed in `observe mapping`; mutating calls hidden in
     predicates statically caught as Purity Error / Boundary Error)
   - Static negative checks (Access Error, Dynamic Error, Type Mismatch, Name Collision,
     Name Error, Spawn Error, C codegen rejection)
2. Value-carrying input points (`input name(p1: Scalar, ...)`):
   - Scalar-only parameter type checking (`Number` / `String` / `Boolean` allowed;
     `Ref`, `List`, world/shape types, product types, stdlib entities statically rejected)
   - Call-site arity & type checking, bare use rejection, 0-arg input rejecting args
   - Static rejection of undeclared value inflow into intervention mappings
   - Stage 3 boundary checks unchanged (observation purity, input traversal, bypass ban)
   - Runtime invariant violation detection via existing post-transition invariant re-check
     in BOTH Python and compiled C99 (with byte-for-byte parity on valid runs)
3. Comparison generalization (`<`, `>`, `=`):
   - In `invariant`, `match(...)` condition position, predicates, and Boolean value positions
   - Arithmetic expressions as operands; Python & C99 byte-for-byte parity
   - Static rejection of non-numeric `<`/`>`, mismatched `=`, chained `a < b < c`,
     and comparisons used in arithmetic; no logical connectives (`and`/`or`/`not`)
4. Arithmetic overflow (non-finite `inf` / `-inf` / `NaN`):
   - Runtime error at the overflowing operation in BOTH Python and compiled C99
     (mul overflow, negative overflow, add overflow, div overflow), with byte-identical
     stdout up to the error point and finite large-number parity
5. In-world FEFO rewrite demonstration (`programs/logistics_select/`):
   - Matches `programs/logistics_numeric/` operational run result identically while
     eliminating external parcel inspection and keeping original program files untouched.

Run: python3 tests/test_four.py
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
STDLIB_DIR = ROOT / "src" / "stdlib"
sys.path.insert(0, str(ROOT))

from src.ast_nodes import ComparisonExpr, ShapeDef, UnknownDecl, ast_to_jsonable  # noqa: E402
from src.compiler import InstanceRef, Interpreter, SemanticAnalyzer, SemanticError  # noqa: E402
from src.ir import (  # noqa: E402
    IRComparisonExpr,
    IRUnknown,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from programs.logistics.driver import run_logistics  # noqa: E402
from programs.logistics_select.driver import (  # noqa: E402
    NUMERIC_PROGRAM_PATH,
    SELECT_PROGRAM_PATH,
    format_operational_report,
    run_logistics_select,
)

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")


def _run_cli(command: str, source: str, workdir: Path, name: str = "case.topology", extra_args=None):
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    cmd = [sys.executable, "topos.py", command, str(fpath)]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30)


def _run_cli_file(command: str, rel_path: str):
    return subprocess.run(
        [sys.executable, "topos.py", command, rel_path],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _extract_runtime(stdout: str) -> str:
    idx = stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker missing:\n{stdout}"
    return stdout[idx:]


def _compile_and_run_c(
    gcc_path: str, c_source: str, workdir: Path, stem: str, allow_warnings: bool = False
):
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
    if not allow_warnings:
        assert comp.stderr == "", f"gcc warnings for {stem}:\n{comp.stderr}"
    return subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)


def _assert_py_and_c_parity(source: str, label: str):
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None, "gcc is required for C parity verification"

    ast = Parser(Lexer(source).tokenize()).parse_program()
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast), f"{label}: IR roundtrip mismatch"
    json.dumps(ast_to_jsonable(ast), ensure_ascii=False)
    json.dumps(ir_to_jsonable(ir), ensure_ascii=False)

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", source, wd, f"{label}.topology")
        assert p_check.returncode == 0, f"{label} check failed:\n{p_check.stdout}\n{p_check.stderr}"

        p_verify = _run_cli("verify", source, wd, f"{label}.topology")
        assert p_verify.returncode == 0, f"{label} verify failed:\n{p_verify.stdout}\n{p_verify.stderr}"
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli("run", source, wd, f"{label}.topology")
        assert p_run.returncode == 0, f"{label} run failed:\n{p_run.stdout}\n{p_run.stderr}"
        py_rt = _extract_runtime(p_run.stdout)

        p_c = _run_cli("c", source, wd, f"{label}.topology")
        assert p_c.returncode == 0 and p_c.stderr == "", f"{label} c failed:\n{p_c.stderr}"
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, label)
        assert c_run.returncode == 0 and c_run.stderr == "", (
            f"{label} C exec failed (rc={c_run.returncode}):\n{c_run.stderr}"
        )
        assert c_run.stdout == py_rt, (
            f"{label} Python/C byte mismatch:\n--- PY ---\n{py_rt}\n--- C ---\n{c_run.stdout}"
        )
        return py_rt


def _assert_static_rejected(source: str, label: str, expected_fragment: str = "", check_c: bool = True):
    cmds = ("check", "verify", "c") if check_c else ("check", "verify")
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in cmds:
            p = _run_cli(cmd, source, wd, f"{label}.topology")
            assert p.returncode == 1, (
                f"{label} [{cmd}] expected rc=1, got rc={p.returncode}:\n"
                f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
            )
            combined = p.stdout + p.stderr
            if expected_fragment:
                assert expected_fragment in combined, (
                    f"{label} [{cmd}] missing {expected_fragment!r} in:\n{combined}"
                )


def _exec_python(source: str, entry_point: str = "main", args=None):
    ast = Parser(Lexer(source).tokenize()).parse_program()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sa = SemanticAnalyzer(stdlib_path=str(STDLIB_DIR))
        sa.visit_list(ast)
        interp = Interpreter(sa.symbol_table)
        if args is None:
            res = interp.run(ast, entry_point=entry_point)
        else:
            for node in ast:
                interp._register_container_mappings(node, node.qualified_name or node.name)
            for node in ast:
                interp.execute(node)
            res = interp.execute_MappingDef(entry_point, args)
    return res, buf.getvalue(), interp


def test_case1_select_one_basic_spawn_order_tie_and_absent_dead_ref():
    """Case 1: select_one basic predicate, deterministic spawn-order tie-breaking, absent Ref -> Dead Reference Error, static checks."""
    src = """\
space Depot {
    properties {
        today: Number = 3
        first_pick: Ref<Parcel>
        second_pick: Ref<Parcel>
        zone_pick: Ref<Parcel>
        absent_pick: Ref<Parcel>
    }

    dynamic shape Parcel {
        properties {
            tag: String = "a"
            zone: String = "north"
            expiry: Number = 5
        }
        mapping get_tag() -> String { path { tag } }
    }

    mapping find_by_zone(want_zone: String) -> Ref<Parcel> {
        path {
            select_one(Parcel, zone = want_zone)
        }
    }

    mapping run_ties() -> String {
        path {
            // Spawn 4 parcels: #1(expiry=2), #2(expiry=6), #3(expiry=2), #4(expiry=2)
            spawn(Parcel, tag = "p1", zone = "south", expiry = 2) ->
            spawn(Parcel, tag = "p2", zone = "north", expiry = 6) ->
            spawn(Parcel, tag = "p3", zone = "east", expiry = 2) ->
            spawn(Parcel, tag = "p4", zone = "east", expiry = 2) ->
            // Earliest spawn matching expiry < today (2 < 3) must be #1
            first_pick := select_one(Parcel, expiry < today) ->
            despawn(first_pick) ->
            // After despawning #1, tie between #3 and #4 must pick #3 (earlier spawn)
            second_pick := select_one(Parcel, expiry + 1 = today) ->
            // Caller parameter in predicate: tie between #3 and #4 in "east" must pick #3
            zone_pick := find_by_zone("east") ->
            // Zero candidates -> absent Ref
            absent_pick := select_one(Parcel, expiry > 100) ->
            second_pick.get_tag()
        }
    }

    mapping use_absent_method() -> String {
        path {
            absent_pick.get_tag()
        }
    }

    mapping use_absent_despawn() {
        path {
            despawn(absent_pick)
        }
    }

    mapping main() -> String {
        path { run_ties() }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ir = ast_to_ir(ast)
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    assert collect_unresolved(ir) == []
    json.dumps(ast_to_jsonable(ast), ensure_ascii=False)
    json.dumps(ir_to_jsonable(ir), ensure_ascii=False)

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli("check", src, wd, "sel.topology").returncode == 0
        p_ver = _run_cli("verify", src, wd, "sel.topology")
        assert p_ver.returncode == 0 and "[Verify] OK" in p_ver.stdout
        # C codegen explicitly rejects dynamic select_one
        p_c = _run_cli("c", src, wd, "sel.topology")
        assert p_c.returncode == 1 and "Codegen Error" in p_c.stderr

    res, _, interp = _exec_python(src)
    assert res == "p3", f"Expected p3, got {res!r}"
    props = interp.runtime_state["Depot"]["properties"]
    assert props["first_pick"].qname == "Depot.Parcel#1"
    assert props["second_pick"].qname == "Depot.Parcel#3"
    assert props["zone_pick"].qname == "Depot.Parcel#3"
    assert isinstance(props["absent_pick"], InstanceRef)
    assert props["absent_pick"].seq == 0

    # Using absent Ref via method call must raise existing Dead Reference Error
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            interp.execute_MappingDef("Depot.use_absent_method", [])
    except RuntimeError as exc:
        assert "Dead Reference Error" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Dead Reference Error on absent Ref method call")

    # Using absent Ref via despawn must raise existing Dead Reference Error
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            interp.execute_MappingDef("Depot.use_absent_despawn", [])
    except RuntimeError as exc:
        assert "Dead Reference Error" in str(exc), str(exc)
    else:
        raise AssertionError("Expected Dead Reference Error on absent Ref despawn")

    # Static negative checks (both check and verify)
    bad_cases = {
        "select_non_parent": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    shape Other {
        mapping bad() -> Ref<W.Item> { path { select_one(W.Item, v = 1) } }
    }
}
""",
            "Access Error",
        ),
        "select_wrong_arity": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bad() -> Ref<Item> { path { select_one(Item) } }
}
""",
            "Dynamic Error",
        ),
        "select_non_comparison_pred": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bad() -> Ref<Item> { path { select_one(Item, v) } }
}
""",
            "Dynamic Error",
        ),
        "select_type_mismatch_lt": (
            """\
space W {
    dynamic shape Item { properties { name: String = "a" } }
    mapping bad() -> Ref<Item> { path { select_one(Item, name < 5) } }
}
""",
            "Type Mismatch",
        ),
        "select_type_mismatch_eq": (
            """\
space W {
    dynamic shape Item { properties { name: String = "a" } }
    mapping bad() -> Ref<Item> { path { select_one(Item, name = 5) } }
}
""",
            "Type Mismatch",
        ),
        "select_ambiguous_name_collision": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bad(v: Number) -> Ref<Item> { path { select_one(Item, v = 1) } }
}
""",
            "Name Collision",
        ),
        "select_undeclared_pred_name": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bad() -> Ref<Item> { path { select_one(Item, ghost = 1) } }
}
""",
            "Name Error",
        ),
        "select_spawn_in_pred": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bad() -> Ref<Item> { path { select_one(Item, v = spawn(Item)) } }
}
""",
            "Spawn Error",
        ),
    }
    for label, (bad_src, frag) in bad_cases.items():
        _assert_static_rejected(bad_src, label, frag, check_c=False)

    print("  [PASS] case1_select_one_basic_spawn_order_tie_and_absent_dead_ref")


def test_case2_count_of_with_predicate_and_purity():
    """Case 2: Predicate count_of, 1-arg compatibility, invariant usage, and observation purity."""
    src = """\
space Inventory {
    properties {
        cutoff: Number = 3
        invariant count_of(Parcel, ttl = 0) < 3
    }

    dynamic shape Parcel {
        properties {
            status: String = "received"
            ttl: Number = 3
        }
        mapping store() { path { status := "stored" } }
        mapping get_ttl() -> Number { path { ttl } }
    }

    mapping seed() {
        path {
            spawn(Parcel, status = "stored", ttl = 0) ->
            spawn(Parcel, status = "stored", ttl = 2) ->
            spawn(Parcel, status = "received", ttl = 4) ->
            spawn(Parcel, status = "stored", ttl = 5)
        }
    }

    boundary mapping summary_view() -> Number {
        path {
            count_of(Parcel) * 1000
            + count_of(Parcel, status = "stored") * 100
            + count_of(Parcel, ttl < cutoff) * 10
            + count_of(Parcel, ttl * 2 > 6)
        }
    }

    boundary mapping peek_urgent_ttl() -> Number {
        properties {
            p: Ref<Parcel> = select_one(Parcel, ttl < cutoff)
        }
        path {
            p.get_ttl()
        }
    }

    boundary shape Observer {
        input trigger

        observe mapping obs_counts() -> Number {
            path { Inventory.summary_view() }
        }

        observe mapping obs_select() -> Number {
            path { Inventory.peek_urgent_ttl() }
        }

        mapping init_world() {
            path {
                trigger ->
                Inventory.seed()
            }
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        assert _run_cli("check", src, wd, "cnt.topology").returncode == 0
        p_ver = _run_cli("verify", src, wd, "cnt.topology")
        assert p_ver.returncode == 0 and "[Verify] OK" in p_ver.stdout

    ast = Parser(Lexer(src).tokenize()).parse_program()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sa = SemanticAnalyzer(stdlib_path=str(STDLIB_DIR))
        sa.visit_list(ast)
        interp = Interpreter(sa.symbol_table)
        for node in ast:
            interp._register_container_mappings(node, node.qualified_name or node.name)
        for node in ast:
            interp.execute(node)
        interp.execute_MappingDef("Inventory.Observer.init_world", [])
        # Pure observe using predicate count_of
        # total=4, stored=3, ttl<3=2 (0,2), ttl*2>6=2 (4,5) -> 4322
        before_state = json.dumps(
            {k: str(v["properties"]) for k, v in interp.runtime_state.items()}, sort_keys=True
        )
        c_val = interp.execute_MappingDef("Inventory.Observer.obs_counts", [])
        s_val = interp.execute_MappingDef("Inventory.Observer.obs_select", [])
        after_state = json.dumps(
            {k: str(v["properties"]) for k, v in interp.runtime_state.items()}, sort_keys=True
        )
    assert c_val == 4322, f"Expected 4322, got {c_val!r}"
    assert s_val == 0, f"Expected 0 (earliest ttl<3 parcel), got {s_val!r}"
    assert before_state == after_state, "observe mapping mutated world state"

    # Impure call hidden inside select_one / count_of predicate must be caught statically
    impure_select = """\
space W {
    properties { x: Number = 0 }
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bump() -> Number { path { x := x + 1 -> x } }
    boundary mapping sneaky() -> Ref<Item> {
        path { select_one(Item, v < bump()) }
    }
    boundary shape Obs {
        observe mapping bad() -> Ref<W.Item> {
            path { W.sneaky() }
        }
    }
}
"""
    _assert_static_rejected(impure_select, "impure_select_pred", "Purity Error", check_c=False)

    impure_count = """\
space W {
    properties { x: Number = 0 }
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bump() -> Number { path { x := x + 1 -> x } }
    boundary mapping sneaky() -> Number {
        path { count_of(Item, v < bump()) }
    }
    boundary shape Obs {
        observe mapping bad() -> Number {
            path { W.sneaky() }
        }
    }
}
"""
    _assert_static_rejected(impure_count, "impure_count_pred", "Purity Error", check_c=False)

    # Intervention hiding mutating call inside predicate without input -> Boundary Error
    bypass_input_pred = """\
space W {
    properties { x: Number = 0 }
    dynamic shape Item { properties { v: Number = 1 } }
    mapping bump() -> Number { path { x := x + 1 -> x } }
    mapping sneaky() -> Number { path { count_of(Item, v < bump()) } }
    boundary shape Gate {
        input trig
        mapping bad() -> Number { path { W.sneaky() } }
    }
}
"""
    _assert_static_rejected(bypass_input_pred, "bypass_input_pred", "Boundary Error", check_c=False)

    print("  [PASS] case2_count_of_with_predicate_and_purity")


def test_case3_value_carrying_input_points_types_and_static_rejection():
    """Case 3: Value-carrying scalar input points — AST/IR/unresolved, C parity, and static rejections."""
    src_ok = """\
space System {
    properties {
        limit: Number = 10
        mode: String = "idle"
        armed: Boolean = false
    }

    boundary mapping configure(n: Number, m: String, a: Boolean) {
        path {
            limit := n ->
            mode := m ->
            armed := a
        }
    }

    boundary mapping status() -> Number * (String * Boolean) {
        path {
            pair(limit, pair(mode, armed))
        }
    }

    boundary shape Panel {
        input set_config(n: Number, m: String, a: Boolean)
        input ping

        observe mapping read() -> Number * (String * Boolean) {
            path { System.status() }
        }

        mapping apply(n: Number, m: String, a: Boolean) {
            path {
                set_config(n, m, a) ->
                System.configure(n, m, a)
            }
        }

        mapping main() -> Number * (String * Boolean) {
            path {
                ping ->
                apply(25, "run", true) ->
                read()
            }
        }
    }
}
"""
    ast = Parser(Lexer(src_ok).tokenize()).parse_program()
    panel = [m for m in ast[0].members if isinstance(m, ShapeDef) and m.name == "Panel"][0]
    unks = [m for m in panel.members if isinstance(m, UnknownDecl)]
    assert [u.name for u in unks] == ["set_config", "ping"]
    assert [(p.name, p.type.name) for p in unks[0].params] == [
        ("n", "Number"), ("m", "String"), ("a", "Boolean")
    ]
    assert unks[1].params == []

    ir = ast_to_ir(ast)
    unres = collect_unresolved(ir)
    assert all(u["declared"] for u in unres), unres
    assert any(u["kind"] == "unknown_decl" and u["qualified_name"] == "System.Panel.set_config" for u in unres)
    assert any(u["kind"] == "unknown_usage" and u["qualified_name"] == "System.Panel.set_config" for u in unres)

    py_rt = _assert_py_and_c_parity(src_ok, "typed_input_ok")
    assert "(25, (run, True))" in py_rt, py_rt

    # Static rejections for non-scalar input params, type/arity errors, and undeclared inflow
    bad_cases = {
        "input_ref_param": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    boundary shape Gate {
        input take_ref(p: Ref<W.Item>)
    }
}
""",
            "Boundary Error",
            False,
        ),
        "input_list_param": (
            """\
space W {
    dynamic shape Item { properties { v: Number = 1 } }
    boundary shape Gate {
        input take_list(ps: List<Ref<W.Item>>)
    }
}
""",
            "Boundary Error",
            False,
        ),
        "input_shape_param": (
            """\
space W {
    shape Vault { properties { k: Number = 1 } }
    boundary shape Gate {
        input take_vault(v: W.Vault)
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_space_param": (
            """\
space W {
    boundary shape Gate {
        input take_world(w: W)
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_product_param": (
            """\
space W {
    boundary shape Gate {
        input take_pair(p: Number * String)
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_stdlib_entity_param": (
            """\
space W {
    boundary shape Gate {
        input take_pos(pos: Position)
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_duplicate_param": (
            """\
space W {
    boundary shape Gate {
        input dup(x: Number, x: String)
    }
}
""",
            "Name Collision",
            True,
        ),
        "input_call_wrong_arity": (
            """\
space W {
    properties { x: Number = 0 }
    mapping set_x(n: Number) { path { x := n } }
    boundary shape Gate {
        input inp(a: Number, b: String)
        mapping apply(a: Number) {
            path { inp(a) -> W.set_x(a) }
        }
    }
}
""",
            "Call Error",
            True,
        ),
        "input_call_type_mismatch": (
            """\
space W {
    properties { x: Number = 0 }
    mapping set_x(n: Number) { path { x := n } }
    boundary shape Gate {
        input inp(a: Number)
        mapping apply(s: String) {
            path { inp(s) -> W.set_x(1) }
        }
    }
}
""",
            "Type Mismatch",
            True,
        ),
        "input_typed_used_bare": (
            """\
space W {
    properties { x: Number = 0 }
    mapping set_x(n: Number) { path { x := n } }
    boundary shape Gate {
        input inp(a: Number)
        mapping apply(a: Number) {
            path { inp -> W.set_x(a) }
        }
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_zero_arg_given_value": (
            """\
space W {
    properties { x: Number = 0 }
    mapping set_x(n: Number) { path { x := n } }
    boundary shape Gate {
        input trig
        mapping apply(a: Number) {
            path { trig(a) -> W.set_x(a) }
        }
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_undeclared_extra_param_inflow": (
            """\
space W {
    properties { x: Number = 0  y: Number = 0 }
    mapping set_xy(a: Number, b: Number) { path { x := a -> y := b } }
    boundary shape Gate {
        input inp(a: Number)
        mapping apply(a: Number, secret_b: Number) {
            path {
                inp(a) ->
                W.set_xy(a, secret_b)
            }
        }
    }
}
""",
            "Boundary Error",
            True,
        ),
        "input_undeclared_ref_inflow_via_typed_boundary": (
            """\
space W {
    dynamic shape Item {
        properties { v: Number = 1 }
        mapping bump() { path { v := v + 1 } }
    }
    mapping touch(p: Ref<Item>) { path { p.bump() } }
    boundary shape Gate {
        input inp(n: Number)
        mapping sneak(n: Number, p: Ref<W.Item>) {
            path {
                inp(n) ->
                W.touch(p)
            }
        }
    }
}
""",
            "Boundary Error",
            False,
        ),
        "stage3_missing_input_unchanged": (
            """\
space W {
    properties { x: Number = 0 }
    mapping set_x(n: Number) { path { x := n } }
    boundary shape Gate {
        input inp(a: Number)
        mapping sneak(a: Number) {
            path { W.set_x(a) }
        }
    }
}
""",
            "Boundary Error",
            True,
        ),
    }
    for label, (bad_src, frag, check_c) in bad_cases.items():
        _assert_static_rejected(bad_src, label, frag, check_c=check_c)

    print("  [PASS] case3_value_carrying_input_points_types_and_static_rejection")


def test_case4_value_carrying_input_invariant_recheck():
    """Case 4: Value arriving through typed input breaking invariant is caught by existing post-transition invariant re-check (Python & C)."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    def make_world(input_val: int) -> str:
        return f"""\
space Tank {{
    properties {{
        level: Number = 5
        invariant level > 0
        invariant level < 10
    }}

    boundary mapping set_level(n: Number) {{
        path {{
            level := n ->
            level
        }}
    }}

    boundary shape Gate {{
        input level_cmd(n: Number)

        mapping apply(n: Number) -> Number {{
            path {{
                level_cmd(n) ->
                Tank.set_level(n)
            }}
        }}

        mapping main() -> Number {{
            path {{
                level_cmd({input_val}) ->
                Tank.set_level({input_val})
            }}
        }}
    }}
}}
"""

    # Valid value (7): passes both Python and C with byte parity
    py_rt = _assert_py_and_c_parity(make_world(7), "input_inv_ok")
    assert "[Update] Tank.level: 5 -> 7" in py_rt, py_rt

    # Invalid values (15 breaks level < 10; -2 breaks level > 0): runtime invariant violation in BOTH Python & C
    for label, bad_val, expected_inv in (
        ("input_inv_high", 15, "level < 10"),
        ("input_inv_low", -2, "level > 0"),
    ):
        src = make_world(bad_val)
        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            assert _run_cli("check", src, wd, f"{label}.topology").returncode == 0
            assert _run_cli("verify", src, wd, f"{label}.topology").returncode == 0

            p_py = _run_cli("run", src, wd, f"{label}.topology")
            assert p_py.returncode != 0, f"{label} (PY) expected invariant halt"
            assert "[Invariant] Violation" in p_py.stderr and expected_inv in p_py.stderr, p_py.stderr

            p_c = _run_cli("c", src, wd, f"{label}.topology")
            assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, label)
            assert c_run.returncode != 0, f"{label} (C) expected invariant halt"
            assert "[Invariant] Violation" in c_run.stderr and expected_inv in c_run.stderr, c_run.stderr

    print("  [PASS] case4_value_carrying_input_invariant_recheck")


def test_case5_generalized_comparisons_match_predicate_and_c_parity():
    """Case 5: Generalized <, >, = in match condition, Boolean values, invariants, and predicates (Python & C parity)."""
    src = """\
space CmpWorld {
    properties {
        a: Number = 3
        b: Number = 7
        tag: String = "alpha"
        flag: Boolean = 2 + 2 = 4
        invariant a + b > 5
    }

    mapping emit(v: String) -> String {
        path { v }
    }

    mapping classify(x: Number, y: Number, s: String) -> String {
        path {
            match(x * 2 < y + 1) {
                true -> {
                    path {
                        match(s = "alpha") {
                            true -> { path { emit("lt_alpha") } }
                            false -> { path { emit("lt_other") } }
                        }
                    }
                }
                false -> {
                    path {
                        match(x = y) {
                            true -> { path { emit("eq") } }
                            false -> {
                                path {
                                    match(x - 1 > y) {
                                        true -> { path { emit("gt_gap") } }
                                        false -> { path { emit("gt_close") } }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    mapping check_bool_var() -> String {
        path {
            match(flag = true) {
                true -> { path { emit("flag_is_true") } }
                false -> { path { emit("flag_is_false") } }
            }
        }
    }

    mapping main() {
        path {
            flag := a > b ->
            pair(
                pair(classify(3, 7, "alpha"), classify(3, 7, "beta")),
                pair(pair(classify(5, 5, "alpha"), classify(8, 5, "alpha")), check_bool_var())
            )
        }
    }
}
"""
    py_rt = _assert_py_and_c_parity(src, "general_cmp")
    # 3*2=6 < 8 -> lt_alpha / lt_other; 5=5 -> eq; 8-1=7 > 5 -> gt_gap; flag := 3 > 7 -> False -> flag_is_false
    assert "((lt_alpha, lt_other), ((eq, gt_gap), flag_is_false))" in py_rt, py_rt

    # Negative tests for comparisons & non-existence of logical connectives
    bad_syntax_cases = [
        ("chained_cmp", "space S { mapping main() { path { match(1 < 2 < 3) { true -> { path { end } } } } } }"),
        ("no_and_connective", "space S { properties { a: Number = 1  b: Number = 2 } mapping main() { path { match(a < 2 and b > 1) { true -> { path { end } } } } } }"),
        ("no_or_connective", "space S { properties { a: Number = 1  b: Number = 2 } mapping main() { path { match(a < 2 or b > 1) { true -> { path { end } } } } } }"),
    ]
    for label, bad_src in bad_syntax_cases:
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as exc:
            assert POS_RE.search(str(exc)), (label, str(exc))
        else:
            raise AssertionError(f"{label}: expected SyntaxError")

    bad_semantic_cases = {
        "cmp_lt_string": (
            'space S { properties { s: String = "a" } mapping main() { path { match(s < 5) { true -> { path { end } } } } } }',
            "Type Mismatch",
        ),
        "cmp_gt_bool": (
            'space S { properties { f: Boolean = true } mapping main() { path { match(f > 0) { true -> { path { end } } } } } }',
            "Type Mismatch",
        ),
        "cmp_eq_num_str": (
            'space S { properties { n: Number = 1 } mapping main() { path { match(n = "1") { true -> { path { end } } } } } }',
            "Type Mismatch",
        ),
        "cmp_in_arith": (
            "space S { properties { x: Number = 1 } mapping main() -> Number { path { (x < 5) + 1 } } }",
            "Type Mismatch",
        ),
    }
    for label, (bad_src, frag) in bad_semantic_cases.items():
        _assert_static_rejected(bad_src, label, frag, check_c=True)

    print("  [PASS] case5_generalized_comparisons_match_predicate_and_c_parity")


def test_case6_arithmetic_overflow_python_and_c():
    """Case 6: Arithmetic overflow (non-finite inf/-inf) raises runtime error in BOTH Python and C99."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    # Finite large calculation below IEEE-754 max (~1.8e308) succeeds with byte parity
    src_finite = """\
space BigFinite {
    properties {
        a: Number = 100000000000000000000
        b: Number = a * a
        c: Number = b * b
        d: Number = c * c
        e: Number = d * 100000000000000000000
    }
    mapping main() -> Number {
        path { e }
    }
}
"""
    py_rt = _assert_py_and_c_parity(src_finite, "big_finite")
    assert "(out: 1e+180)" in py_rt, py_rt

    overflow_cases = [
        (
            "overflow_mul_pos",
            """\
space OvMul {
    properties {
        a: Number = 100000000000000000000
        b: Number = a * a
        c: Number = b * b
        d: Number = c * c
    }
    mapping main() -> Number {
        path {
            d * d
        }
    }
}
""",
        ),
        (
            "overflow_mul_neg",
            """\
space OvNeg {
    properties {
        a: Number = 100000000000000000000
        b: Number = a * a
        c: Number = b * b
        d: Number = c * c
    }
    mapping main() -> Number {
        path {
            (-d) * d
        }
    }
}
""",
        ),
        (
            "overflow_add",
            """\
space OvAdd {
    properties {
        a: Number = 100000000000000000000
        b: Number = a * a
        c: Number = b * b
        d: Number = c * c
        big: Number = d * 100000000000000000000 * 100000000000000000000 * 100000000000000000000 * 100000000000000000000 * 100000000000000000000 * 100000000000000000000 * 100000000000000000000 * 100000000
    }
    mapping main() -> Number {
        path {
            big + big
        }
    }
}
""",
        ),
        (
            "overflow_div",
            """\
space OvDiv {
    properties {
        a: Number = 100000000000000000000
        b: Number = a * a
        c: Number = b * b
        d: Number = c * c
        tiny: Number = 1 / d
    }
    mapping main() -> Number {
        path {
            d / tiny
        }
    }
}
""",
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for label, src in overflow_cases:
            assert _run_cli("check", src, wd, f"{label}.topology").returncode == 0
            assert _run_cli("verify", src, wd, f"{label}.topology").returncode == 0

            p_py = _run_cli("run", src, wd, f"{label}.topology")
            assert p_py.returncode != 0, f"{label} (PY) expected non-zero exit"
            assert "Arithmetic overflow" in p_py.stderr, p_py.stderr
            py_rt_prefix = _extract_runtime(p_py.stdout)

            p_c = _run_cli("c", src, wd, f"{label}.topology")
            assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, label)
            assert c_run.returncode != 0, f"{label} (C) expected non-zero exit"
            assert "Arithmetic overflow" in c_run.stderr, c_run.stderr
            # Exact stdout parity up to the point of overflow
            assert c_run.stdout == py_rt_prefix, (
                f"{label} stdout mismatch before overflow:\n--- PY ---\n{py_rt_prefix}\n--- C ---\n{c_run.stdout}"
            )

    print("  [PASS] case6_arithmetic_overflow_python_and_c")


def test_case7_logistics_select_rewrite_matches_logistics_numeric():
    """Case 7: In-world FEFO select_one rewrite matches logistics_numeric operational output byte-for-byte."""
    rel_sel = "programs/logistics_select/logistics_select.topology"
    p_chk = _run_cli_file("check", rel_sel)
    assert p_chk.returncode == 0, p_chk.stdout + p_chk.stderr
    p_ver = _run_cli_file("verify", rel_sel)
    assert p_ver.returncode == 0 and "[Verify] OK" in p_ver.stdout, p_ver.stdout + p_ver.stderr
    p_ir = _run_cli_file("ir", rel_sel)
    assert p_ir.returncode == 0, p_ir.stderr
    ir_payload = json.loads(p_ir.stdout)
    undeclared = [u for u in ir_payload["unresolved"] if not u.get("declared")]
    declared = [u for u in ir_payload["unresolved"] if u.get("declared")]
    assert undeclared == [], f"Unexpected undeclared in logistics_select: {undeclared}"
    assert len(declared) == 6, f"Expected 3 decls + 3 usages = 6 declared unknowns, got {len(declared)}"

    # C codegen explicitly rejects dynamic select_one program
    p_c = _run_cli_file("c", rel_sel)
    assert p_c.returncode == 1 and "Codegen Error" in p_c.stderr

    # Structural audit: Clerk uses typed scalar inputs and accepts ZERO Ref parameters
    ast = Parser(Lexer(SELECT_PROGRAM_PATH.read_text(encoding="utf-8")).tokenize()).parse_program()
    clerk = [m for m in ast[0].members if isinstance(m, ShapeDef) and m.name == "Clerk"][0]
    clerk_inputs = {m.name: m for m in clerk.members if isinstance(m, UnknownDecl)}
    assert set(clerk_inputs.keys()) == {"order_decision", "ship_decision", "day_trigger"}
    assert [(p.name, p.type.name) for p in clerk_inputs["order_decision"].params] == [
        ("decision", "String"), ("zone", "String"), ("ttl", "Number")
    ]
    assert [(p.name, p.type.name) for p in clerk_inputs["ship_decision"].params] == [("route", "String")]
    for m in clerk.members:
        if hasattr(m, "params") and not isinstance(m, UnknownDecl):
            for p in m.params:
                assert "Ref" not in str(p.type), f"Clerk.{m.name} must not accept Ref param: {p}"

    # Run both versions and compare full operational reports byte-for-byte
    sel_res = run_logistics_select(program_path=SELECT_PROGRAM_PATH)
    num_res = run_logistics(program_path=NUMERIC_PROGRAM_PATH)
    sel_report = format_operational_report(sel_res)
    num_report = format_operational_report(num_res)

    assert sel_res.observe_checks_passed == sel_res.observe_checks_total == 21
    assert sel_res.inventory_checks_passed == sel_res.inventory_checks_total == 21
    assert sel_res.inspect_checks_total == 0, "In-world select_one must perform zero external parcel inspections"
    assert sel_report == num_report, (
        f"In-world select_one report diverged from logistics_numeric!\n"
        f"--- SELECT ---\n{sel_report}\n--- NUMERIC ---\n{num_report}"
    )

    # Determinism check (second independent run identical)
    sel_res2 = run_logistics_select(program_path=SELECT_PROGRAM_PATH)
    assert format_operational_report(sel_res2) == sel_report

    print("  [PASS] case7_logistics_select_rewrite_matches_logistics_numeric")


def main():
    test_case1_select_one_basic_spawn_order_tie_and_absent_dead_ref()
    test_case2_count_of_with_predicate_and_purity()
    test_case3_value_carrying_input_points_types_and_static_rejection()
    test_case4_value_carrying_input_invariant_recheck()
    test_case5_generalized_comparisons_match_predicate_and_c_parity()
    test_case6_arithmetic_overflow_python_and_c()
    test_case7_logistics_select_rewrite_matches_logistics_numeric()
    print("four: 7/7 cases passed")


if __name__ == "__main__":
    main()
