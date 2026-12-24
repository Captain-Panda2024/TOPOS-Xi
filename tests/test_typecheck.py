#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi static argument type checking + comparison completion (2026-12-24).

Specification: ~/workspace/topos-xi/TYPECHECK_SPEC.md
1. Static argument type checking at every mapping call site:
   - Correctly typed calls pass (literal / arithmetic expression / call result /
     property reference / select_one / count_of results).
   - Wrong-typed literal, expression, and call-result arguments are rejected
     statically (SemanticAnalyzer `check` AND independent IR `verify` AND `c`),
     uniformly inside and outside boundary shapes.
   - The pre-existing hole is closed: a wrong-typed literal can no longer reach
     past a typed input point by travelling through an intervention mapping's
     formal parameter (the caller of the intervention mapping is now checked).
   - A value coming from a declared unknown has no statically determinable
     type (`Unknown`) and is not rejected (interpretation recorded in
     docs/specs/language/TYPECHECK_NOTES.md, pending Captain ruling).
2. Comparison operators `<=`, `>=`, `!=` completed:
   - Lexer/parser accept them everywhere comparisons were already usable
     (invariant, match condition position, select_one/count_of predicates,
     general Boolean value positions).
   - Semantics are the usual ones; Python interpreter and generated C99 agree
     byte-for-byte (runtime output parity via the CLI, gcc-compiled C).
   - Static rejection: non-numeric operands for `<=`/`>=`, type-mismatched
     `!=`, and chained comparisons `a <= b <= c` (SyntaxError).

Run: python3 tests/test_typecheck.py
"""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "src" / "runtime"
STDLIB_DIR = ROOT / "src" / "stdlib"
sys.path.insert(0, str(ROOT))

from src.compiler import Interpreter, SemanticAnalyzer  # noqa: E402
from src.ir import ast_to_ir, ir_to_jsonable, normalize_ast_paths, reconstruct_paths  # noqa: E402
from src.ast_nodes import ast_to_jsonable  # noqa: E402
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"


def _run_cli(command: str, source: str, workdir: Path, name: str = "case.topology", extra_args=None):
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    cmd = [sys.executable, "topos.py", command, str(fpath)]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=30)


def _extract_runtime(stdout: str) -> str:
    idx = stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker missing:\n{stdout}"
    return stdout[idx:]


def _compile_and_run_c(gcc_path: str, c_source: str, workdir: Path, stem: str):
    c_file = workdir / f"{stem}.c"
    bin_file = workdir / f"{stem}.out"
    c_file.write_text(c_source, encoding="utf-8")
    comp = subprocess.run(
        [gcc_path, "-std=c99", "-Wall", "-Wextra", "-pedantic",
         f"-I{RUNTIME_DIR}", str(c_file), "-o", str(bin_file), "-lm"],
        capture_output=True, text=True, timeout=30,
    )
    assert comp.returncode == 0, f"gcc failed for {stem}:\n{comp.stderr}\n{c_source}"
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


def _assert_static_rejected(source: str, label: str, expected_fragment: str = ""):
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in ("check", "verify", "c"):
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


def _assert_static_passes(source: str, label: str):
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in ("check", "verify"):
            p = _run_cli(cmd, source, wd, f"{label}.topology")
            assert p.returncode == 0, (
                f"{label} [{cmd}] expected rc=0, got rc={p.returncode}:\n"
                f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
            )


def _exec_python(source: str, entry_point: str = "main"):
    ast = Parser(Lexer(source).tokenize()).parse_program()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sa = SemanticAnalyzer(stdlib_path=str(STDLIB_DIR))
        sa.visit_list(ast)
        interp = Interpreter(sa.symbol_table)
        res = interp.run(ast, entry_point=entry_point)
    return res, buf.getvalue()


def test_case1_correct_type_calls_pass_and_run_parity():
    """Case 1: correctly typed calls pass for every argument form (literal,
    arithmetic expression, call result, property reference) and run with
    Python/C parity."""
    src = """\
space W {
    properties {
        n: Number = 4
        s: String = "hi"
    }
    mapping id_num(x: Number) -> Number { path { x } }
    mapping id_str(x: String) -> String { path { x } }
    mapping id_bool(x: Boolean) -> Boolean { path { x } }
    mapping main() -> Number {
        path {
            id_num(3) -> id_num(1 + 2) -> id_num(id_num(5)) -> id_num(n)
            -> id_str("ok") -> id_str(s) -> id_bool(true) -> id_num(7)
        }
    }
}
"""
    rt = _assert_py_and_c_parity(src, "case1")
    assert "out: 7" in rt, f"case1 unexpected runtime tail:\n{rt}"

    # Product-typed parameter: pair(...) result checked structurally.
    src_pair = """\
space W {
    mapping take_pair(p: Number * String) -> Number * String { path { p } }
    mapping main() -> Number * String { path { take_pair(pair(1, "a")) } }
}
"""
    _assert_static_passes(src_pair, "case1_pair")
    print("  [PASS] case1_correct_type_calls_pass_and_run_parity")


def test_case2_wrong_literal_rejected_outside_boundary():
    """Case 2: wrong-typed literals at ordinary (non-boundary) call sites are
    rejected statically by check, verify, and c alike."""
    base = """\
space W {
    mapping take_num(x: Number) -> Number { path { x } }
    mapping take_str(x: String) -> String { path { x } }
    mapping take_bool(x: Boolean) -> Boolean { path { x } }
    mapping main() -> Number { path { CALL } }
}
"""
    _assert_static_rejected(
        base.replace("CALL", 'take_num("hello")'), "case2_str_to_num", "Type Mismatch")
    _assert_static_rejected(
        base.replace("CALL", "take_str(42)"), "case2_num_to_str", "Type Mismatch")
    _assert_static_rejected(
        base.replace("CALL", "take_bool(1)"), "case2_num_to_bool", "Type Mismatch")
    _assert_static_rejected(
        base.replace("CALL", 'take_bool("true")'), "case2_str_to_bool", "Type Mismatch")
    print("  [PASS] case2_wrong_literal_rejected_outside_boundary")


def test_case3_wrong_expression_and_property_ref_rejected():
    """Case 3: wrong-typed non-literal expressions (property references,
    arithmetic results, comparison results, product results) are rejected."""
    src = """\
space W {
    properties {
        n: Number = 4
        s: String = "hi"
        b: Boolean = true
    }
    mapping take_num(x: Number) -> Number { path { x } }
    mapping take_str(x: String) -> String { path { x } }
    mapping take_pair(p: Number * String) -> Number * String { path { p } }
    mapping main() -> Number { path { CALL } }
}
"""
    # Property reference of the wrong type (String property -> Number param)
    _assert_static_rejected(src.replace("CALL", "take_num(s)"), "case3_propref", "Type Mismatch")
    # Property reference of the wrong type (Boolean property -> Number param)
    _assert_static_rejected(src.replace("CALL", "take_num(b)"), "case3_boolprop", "Type Mismatch")
    # Arithmetic expression result (Number) -> String param
    _assert_static_rejected(src.replace("CALL", "take_str(n + 1)"), "case3_arith", "Type Mismatch")
    # Comparison expression result (Boolean) -> Number param
    _assert_static_rejected(src.replace("CALL", "take_num((n < 5))"), "case3_cmp", "Type Mismatch")
    # Product with swapped component types -> product param
    _assert_static_rejected(
        src.replace("CALL", 'take_pair(pair("a", 1))'), "case3_pair", "Type Mismatch")
    print("  [PASS] case3_wrong_expression_and_property_ref_rejected")


def test_case4_wrong_call_result_rejected():
    """Case 4: a call result whose declared return type mismatches the
    parameter type is rejected, including through a chain of calls."""
    src = """\
space W {
    mapping inner() -> String { path { "x" } }
    mapping inner_num() -> Number { path { 1 } }
    mapping take_num(x: Number) -> Number { path { x } }
    mapping take_str(x: String) -> String { path { x } }
    mapping main() -> Number { path { CALL } }
}
"""
    _assert_static_rejected(src.replace("CALL", "take_num(inner())"), "case4_result", "Type Mismatch")
    _assert_static_rejected(
        src.replace("CALL", "take_num(take_str(inner_num()))"), "case4_chain", "Type Mismatch")
    # Correctly typed call result passes.
    _assert_static_passes(src.replace("CALL", "take_num(inner_num())"), "case4_ok")
    print("  [PASS] case4_wrong_call_result_rejected")


def test_case5_select_one_and_count_of_result_types_checked():
    """Case 5: select_one results carry Ref<Species> and count_of results
    carry Number when used as call arguments; mismatches are rejected."""
    src = """\
space Depot {
    properties {
        today: Number = 3
    }
    dynamic shape Parcel {
        properties {
            expiry: Number = 5
        }
        mapping get_expiry() -> Number { path { expiry } }
    }
    mapping take_num(x: Number) -> Number { path { x } }
    mapping take_ref(r: Ref<Parcel>) -> Number { path { 1 } }
    mapping main() -> Number {
        path {
            spawn(Parcel, expiry = 2) ->
            take_num(count_of(Parcel, expiry < today)) ->
            take_ref(select_one(Parcel, expiry < today)) ->
            take_num(9)
        }
    }
}
"""
    _assert_static_passes(src, "case5_ok")

    wrong1 = src.replace(
        "take_num(count_of(Parcel, expiry < today))",
        "take_ref(count_of(Parcel, expiry < today))")
    _assert_static_rejected(wrong1, "case5_count_to_ref", "Type Mismatch")

    wrong2 = src.replace(
        "take_ref(select_one(Parcel, expiry < today))",
        "take_num(select_one(Parcel, expiry < today))")
    _assert_static_rejected(wrong2, "case5_select_to_num", "Type Mismatch")
    print("  [PASS] case5_select_one_and_count_of_result_types_checked")


def test_case6_boundary_intervention_route_blocked():
    """Case 6: the typed-input bypass is closed. A wrong-typed literal that
    previously travelled through an intervention mapping's formal parameter
    and reached past the typed input point is now rejected at the call site
    of the intervention mapping; wrong literals inside the boundary shape
    are rejected as well. The correctly typed version passes."""
    src = """\
space W {
    boundary shape Gate {
        properties {
            x: Number = 0
        }
        input feed(v: Number)
        mapping helper(n: Number) -> Number { path { n } }
        mapping apply(n: Number) -> Number {
            path { feed(n) -> x := helper(n) -> x }
        }
    }
    mapping main() -> Number { path { W.Gate.apply(5) } }
}
"""
    _assert_static_passes(src, "case6_ok")

    # The spec's hole: wrong literal -> intervention parameter -> input point.
    wrong_outside = src.replace("W.Gate.apply(5)", 'W.Gate.apply("oops")')
    _assert_static_rejected(wrong_outside, "case6_via_param", "Type Mismatch")

    # Wrong literal at a call site inside the boundary shape.
    wrong_inside = src.replace("x := helper(n)", 'x := helper("oops")')
    _assert_static_rejected(wrong_inside, "case6_inside", "Type Mismatch")
    print("  [PASS] case6_boundary_intervention_route_blocked")


def test_case7_declared_unknown_value_is_unknown_typed():
    """Case 7: a value coming from a declared unknown (plain `unknown` step
    or a typed input point used as a value) has no statically determinable
    type, so it is not rejected as a call argument. This is the recorded
    interpretation in TYPECHECK_NOTES.md (pending Captain ruling); the typed
    input point's own arguments remain fully checked (case 6 / test_four)."""
    src = """\
space W {
    unknown ext
    mapping take(n: Number) -> Number { path { n } }
    mapping main() -> Number { path { take(ext) } }
}
"""
    _assert_static_passes(src, "case7_unknown_arg")

    src_input = """\
space W {
    boundary shape Gate {
        properties {
            x: Number = 0
        }
        input feed(v: Number)
        mapping take(n: Number) -> Number { path { n } }
        mapping apply(n: Number) -> Number {
            path { feed(n) -> x := take(feed(n)) -> x }
        }
    }
    mapping main() -> Number { path { W.Gate.apply(5) } }
}
"""
    _assert_static_passes(src_input, "case7_input_value")
    print("  [PASS] case7_declared_unknown_value_is_unknown_typed")


def test_case8_comparison_operators_semantics_python():
    """Case 8: `<=`, `>=`, `!=` semantics in the Python interpreter
    (boundary values included), plus `=`/`!=` on strings and booleans."""
    table = [
        ("2", "<=", "3", True),
        ("3", "<=", "3", True),
        ("4", "<=", "3", False),
        ("2", ">=", "3", False),
        ("3", ">=", "3", True),
        ("4", ">=", "3", True),
        ("2", "!=", "3", True),
        ("3", "!=", "3", False),
        ("2.5", "<=", "2.5", True),
        ("-1", ">=", "0", False),
        ('"a"', "!=", '"b"', True),
        ('"a"', "!=", '"a"', False),
        ("true", "!=", "false", True),
        ("true", "!=", "true", False),
    ]
    for left, op, right, expected in table:
        src = (
            "space W {\n"
            "    mapping main() -> Boolean {\n"
            f"        path {{ ({left} {op} {right}) }}\n"
            "    }\n"
            "}\n"
        )
        res, _out = _exec_python(src)
        assert res is expected, f"case8: {left} {op} {right} -> {res!r}, expected {expected}"
    print("  [PASS] case8_comparison_operators_semantics_python")


def test_case9_comparison_operators_python_c_parity():
    """Case 9: `<=`/`>=`/`!=` in every position comparisons are usable —
    container invariant, mapping invariant, match condition position,
    Boolean property default and `:=` right-hand side — with byte-for-byte
    Python/C runtime parity. The select_one/count_of predicate positions
    are exercised in a dynamic-extension program, which the C codegen
    rejects by design (see test_dynamic_ext case 7), so those are run on
    the Python interpreter and statically checked instead."""
    src = """\
space W {
    properties {
        a: Number = 3
        limit: Number = 5
        flag: Boolean = a <= limit
        note: Boolean = false
        invariant a <= limit
        invariant a >= 1
        invariant a != 4
    }
    mapping check_inv(x: Number) -> Boolean {
        properties {
            cap: Number = 10
            invariant x <= cap
            invariant x != cap
        }
        path { (x >= 1) }
    }
    mapping main() -> Boolean {
        path {
            note := (a != 4) ->
            check_inv(3) ->
            match (a <= limit) {
                true -> { path { (a >= 3) } }
                false -> { path { flag } }
            }
        }
    }
}
"""
    rt = _assert_py_and_c_parity(src, "case9")
    assert "out: True" in rt, f"case9 unexpected runtime tail:\n{rt}"

    src_dyn = """\
space Depot {
    properties {
        today: Number = 3
        picked: Ref<Parcel>
    }
    dynamic shape Parcel {
        properties {
            zone: String = "north"
            expiry: Number = 5
        }
        mapping get_zone() -> String { path { zone } }
    }
    mapping count_fresh() -> Number { path { count_of(Parcel, expiry >= today) } }
    mapping run() -> String {
        path {
            spawn(Parcel, zone = "south", expiry = 1) ->
            spawn(Parcel, zone = "north", expiry = 9) ->
            picked := select_one(Parcel, zone != "south") ->
            count_fresh() ->
            picked.get_zone()
        }
    }
    mapping main() -> String { path { run() } }
}
"""
    _assert_static_passes(src_dyn, "case9_dyn")
    res, _out = _exec_python(src_dyn)
    assert res == "north", f"case9 dynamic predicates: expected 'north', got {res!r}"
    print("  [PASS] case9_comparison_operators_python_c_parity")


def test_case10_comparison_static_rejections():
    """Case 10: static rejection of non-numeric `<=`/`>=` operands,
    type-mismatched `!=`, and chained comparisons."""
    base = """\
space W {
    properties {
        n: Number = 4
        s: String = "hi"
    }
    mapping main() -> Boolean { path { EXPR } }
}
"""
    _assert_static_rejected(base.replace("EXPR", '("x" <= 1)'), "case10_str_le", "Type Mismatch")
    _assert_static_rejected(base.replace("EXPR", '(1 <= "x")'), "case10_le_str", "Type Mismatch")
    _assert_static_rejected(base.replace("EXPR", "(s <= s)"), "case10_strprop_le", "Type Mismatch")
    _assert_static_rejected(base.replace("EXPR", "(n >= s)"), "case10_ge_mixed", "Type Mismatch")
    _assert_static_rejected(base.replace("EXPR", '(n != "s")'), "case10_ne_mismatch", "Type Mismatch")
    _assert_static_rejected(base.replace("EXPR", "(1 <= 2 <= 3)"), "case10_chain", "Syntax Error")
    print("  [PASS] case10_comparison_static_rejections")


def main():
    test_case1_correct_type_calls_pass_and_run_parity()
    test_case2_wrong_literal_rejected_outside_boundary()
    test_case3_wrong_expression_and_property_ref_rejected()
    test_case4_wrong_call_result_rejected()
    test_case5_select_one_and_count_of_result_types_checked()
    test_case6_boundary_intervention_route_blocked()
    test_case7_declared_unknown_value_is_unknown_typed()
    test_case8_comparison_operators_semantics_python()
    test_case9_comparison_operators_python_c_parity()
    test_case10_comparison_static_rejections()
    print("typecheck: 10/10 cases passed")


if __name__ == "__main__":
    main()
