#!/usr/bin/env python3
"""Acceptance tests for TOPOS-Xi calculator-level numeric arithmetic.

Covers all specification requirements (2026-12-24 Captain ruling: "計算は電卓程度"):
1. Four arithmetic operators (+, -, *, /), parentheses, precedence, left-associativity,
   unary minus, AST/IR JSON serialization, and AST<->IR round-trip.
2. All value positions: `:=` RHS, mapping arguments, `spawn` initial arguments,
   `invariant` comparison both sides, `path` value position, and property initializers.
3. Division by zero explicit runtime error in BOTH Python Interpreter and compiled C99.
4. Calculator decimal & display semantics (3.0 -> "3", 2.5 -> "2.5", 0.1 + 0.2 -> "0.3",
   1 / 3 -> "0.333333333333333", -0 -> "0", count_of -> Number matching "3") with
   byte-for-byte Python/C99 parity.
5. Static guarantees integrated with expressions across `check`, `verify`, `ir`, `c`:
   - Static name resolution, ownership isolation, and Number operand type checking
   - No side effects (spawn/despawn/for_each/:=) inside arithmetic expressions
   - Observation purity (`observe mapping`) catches mutating calls hidden inside expressions
   - Intervention input-point traversal catches mutating calls hidden inside expressions
   - `boundary mapping` access restriction applies inside expressions
   - Recursion depth limit (10) still triggers for recursive calls inside expressions (Python & C)
6. Invariant numeric comparisons (`<`, `>`, `=`) with expressions on both sides (pass & halt
   with non-vacuity proof in both Python and C99).
7. Existing program rewrite demonstration (`programs/logistics_numeric/logistics_numeric.topology`):
   discrete lookup tables replaced with arithmetic; runtime report matches
   `programs/logistics/expected_runs.txt` byte-for-byte while original files stay untouched.

Run: python3 tests/test_numeric.py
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

from src.ast_nodes import BinaryExpr, UnaryExpr, ast_to_jsonable  # noqa: E402
from src.compiler import Interpreter, SemanticAnalyzer, SemanticError  # noqa: E402
from src.ir import (  # noqa: E402
    IRBinaryExpr,
    IRUnaryExpr,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from programs.logistics.driver import format_report, run_logistics  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")


def _run_cli(command: str, source: str, workdir: Path, name: str = "case.topology"):
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "topos.py", command, str(fpath)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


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
    """Run check, verify, ir round-trip, run (Python), and c -> gcc -> run, asserting exact byte match."""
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
    """Assert source is statically rejected by check, verify, and (optionally) c."""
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


def _exec_python(source: str):
    ast = Parser(Lexer(source).tokenize()).parse_program()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sa = SemanticAnalyzer(stdlib_path=str(STDLIB_DIR))
        sa.visit_list(ast)
        interp = Interpreter(sa.symbol_table)
        res = interp.run(ast)
    return res, buf.getvalue(), interp


def test_case1_arithmetic_precedence_parens_associativity_and_ir():
    """Case 1: +, -, *, /, parentheses, precedence, left-associativity, unary minus, AST/IR & C parity."""
    src = """\
space Calc {
    properties {
        r_prec: Number = 2 + 3 * 4
        r_paren: Number = (2 + 3) * 4
        r_sub_left: Number = 10 - 3 - 2
        r_div_left: Number = 20 / 4 / 2
        r_mixed: Number = (10 + 2) / (1 + 2) + 7 * 2 - 5
        r_neg: Number = -5 + 8
        r_neg_paren: Number = -(2 + 3) * 2
    }

    mapping main() {
        path {
            pair(
                pair(r_prec, pair(r_paren, r_sub_left)),
                pair(pair(r_div_left, r_mixed), pair(r_neg, r_neg_paren))
            )
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    # Verify AST structure for precedence: 2 + (3 * 4)
    p_prec = ast[0].properties[0].default
    assert isinstance(p_prec, BinaryExpr) and p_prec.op == "+"
    assert p_prec.left == "2" and isinstance(p_prec.right, BinaryExpr) and p_prec.right.op == "*"
    # Verify left-associativity: (10 - 3) - 2
    p_sub = ast[0].properties[2].default
    assert isinstance(p_sub, BinaryExpr) and p_sub.op == "-"
    assert isinstance(p_sub.left, BinaryExpr) and p_sub.left.op == "-"
    assert p_sub.right == "2"
    # Verify unary minus AST
    p_neg = ast[0].properties[5].default
    assert isinstance(p_neg, BinaryExpr) and isinstance(p_neg.left, UnaryExpr)
    assert p_neg.left.op == "-"

    # Verify IR nodes & 0 unresolved
    ir = ast_to_ir(ast)
    assert isinstance(ir.spaces[0].states[0].default, IRBinaryExpr)
    assert isinstance(ir.spaces[0].states[5].default.left, IRUnaryExpr)
    assert collect_unresolved(ir) == []

    py_rt = _assert_py_and_c_parity(src, "calc_prec")
    # 2+3*4=14, (2+3)*4=20, 10-3-2=5, 20/4/2=2.5, 12/3+14-5=13, -5+8=3, -(2+3)*2=-10
    assert "((14, (20, 5)), ((2.5, 13), (3, -10)))" in py_rt, py_rt


def test_case2_all_value_positions():
    """Case 2: Expressions in := RHS, mapping args, invariant both sides, path value pos, and spawn init args."""
    # 2a: := RHS, mapping args, invariant both sides, path value position, chained path expression (Python & C)
    src_core = """\
space Positions {
    properties {
        base: Number = 3
        acc: Number = 0
        invariant acc + base > 0
        invariant (base + 1) * 2 = 8
    }

    mapping add_scaled(a: Number, b: Number) -> Number {
        properties {
            local_sum: Number = a + b * 2
            invariant local_sum > a - 1
        }
        path {
            local_sum + 1
        }
    }

    mapping double(x: Number): Number -> Number {
        path {
            x * 2
        }
    }

    mapping main() {
        path {
            // := RHS
            acc := base * 2 + 4 ->
            // mapping arguments + path value expression chaining into next step
            add_scaled(acc - 2, base + 1) ->
            // path value expression starting with '(' (must NOT be misparsed as lambda)
            (acc + base) * 2 ->
            double
        }
    }
}
"""
    py_rt = _assert_py_and_c_parity(src_core, "all_positions_core")
    assert "[Update] Positions.acc: 0 -> 10" in py_rt, py_rt
    # add_scaled(8, 4) -> local_sum = 8 + 8 = 16 -> 16 + 1 = 17
    assert "-> Step: add_scaled (out: 17)" in py_rt, py_rt
    # (10 + 3) * 2 = 26 -> double -> 52
    assert "-> Step: (acc + base) * 2 (out: 26)" in py_rt, py_rt
    assert "-> Step: double (out: 52)" in py_rt, py_rt

    # 2b: spawn initial arguments + count_of in arithmetic expression & invariant (Python dynamic ext)
    src_spawn = """\
space Factory {
    properties {
        unit_cost: Number = 4
        slot: Ref<Crate>
        invariant count_of(Crate) * unit_cost < 20
    }

    dynamic shape Crate {
        properties {
            weight: Number = 1
            price: Number = 1
            invariant weight + price > 0
        }
        mapping total() -> Number {
            path { weight + price }
        }
    }

    mapping make_and_measure(n: Number) -> Number {
        path {
            slot := spawn(Crate, weight = n * 2 + 1, price = (n + unit_cost) / 2) ->
            slot.total() + count_of(Crate) * 10
        }
    }

    mapping main() -> Number {
        path {
            make_and_measure(3)
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_chk = _run_cli("check", src_spawn, wd, "spawn_expr.topology")
        assert p_chk.returncode == 0, p_chk.stdout + p_chk.stderr
        p_ver = _run_cli("verify", src_spawn, wd, "spawn_expr.topology")
        assert p_ver.returncode == 0 and "[Verify] OK" in p_ver.stdout
    res, trace, _ = _exec_python(src_spawn)
    # weight = 3*2+1 = 7, price = (3+4)/2 = 3.5 -> total = 10.5, count_of = 1 -> 10.5 + 10 = 20.5
    assert res == 20.5, f"Expected 20.5, got {res!r}"
    assert "[Init] Property 'weight' set to: 7" in trace, trace
    assert "[Init] Property 'price' set to: 3.5" in trace, trace


def test_case3_division_by_zero_python_and_c():
    """Case 3: Division by zero is an explicit runtime error in BOTH Python and C99."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    div0_cases = [
        (
            "direct_literal_zero",
            """\
space Div0 {
    mapping main() {
        path { 10 / 0 }
    }
}
""",
        ),
        (
            "computed_zero_divisor",
            """\
space Div0Computed {
    properties {
        a: Number = 6
        b: Number = 3
        out: Number = 0
    }
    mapping main() {
        path {
            out := a / (b - 3) -> out
        }
    }
}
""",
        ),
        (
            "div0_in_invariant",
            """\
space Div0Inv {
    properties {
        x: Number = 0
        invariant 1 / x > 0
    }
    mapping main() { path { x } }
}
""",
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for label, src in div0_cases:
            # Must pass static check & verify (division by zero is runtime)
            assert _run_cli("check", src, wd, f"{label}.topology").returncode == 0
            assert _run_cli("verify", src, wd, f"{label}.topology").returncode == 0

            # Python Interpreter must exit non-zero and report Division by zero
            p_py = _run_cli("run", src, wd, f"{label}.topology")
            assert p_py.returncode != 0, f"{label} (PY) expected non-zero exit"
            assert "Division by zero" in (p_py.stdout + p_py.stderr), p_py.stderr

            # C99 compiled binary must exit non-zero and report Division by zero
            p_c = _run_cli("c", src, wd, f"{label}.topology")
            assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, label)
            assert c_run.returncode != 0, f"{label} (C) expected non-zero exit"
            assert "Division by zero" in c_run.stderr, c_run.stderr


def test_case4_calculator_display_and_logistics_count_of_match():
    """Case 4: Calculator number display (3.0 -> '3', decimals, -0 -> '0', 1/3) matches Python & C, and heals count_of match."""
    src_fmt = """\
space Display {
    properties {
        n_whole: Number = 3.0
        n_div_int: Number = 6 / 2
        n_div_dec: Number = 10 / 4
        n_third: Number = 1 / 3
        n_point3: Number = 0.1 + 0.2
        n_neg_zero: Number = -1 * 0
        n_neg_int: Number = -6 / 2
        n_neg_dec: Number = -5 / 2
        s_from_num: String = 3.0
    }

    mapping check_match(v: Number) {
        path {
            match(v) {
                "3" -> { path { pair("MATCHED", v) } }
                _ -> { path { pair("MISSED", v) } }
            }
        }
    }

    mapping main() {
        path {
            pair(
                pair(pair(n_whole, n_div_int), pair(n_div_dec, n_third)),
                pair(pair(n_point3, n_neg_zero), pair(pair(n_neg_int, n_neg_dec), pair(s_from_num, check_match(n_div_int))))
            )
        }
    }
}
"""
    py_rt = _assert_py_and_c_parity(src_fmt, "calc_display")
    assert "[Init] Property 'n_whole' set to: 3\n" in py_rt, py_rt
    assert "[Init] Property 'n_div_int' set to: 3\n" in py_rt, py_rt
    assert "[Init] Property 'n_div_dec' set to: 2.5\n" in py_rt, py_rt
    assert "[Init] Property 'n_third' set to: 0.333333333333333\n" in py_rt, py_rt
    assert "[Init] Property 'n_point3' set to: 0.3\n" in py_rt, py_rt
    assert "[Init] Property 'n_neg_zero' set to: 0\n" in py_rt, py_rt
    assert "[Init] Property 'n_neg_int' set to: -3\n" in py_rt, py_rt
    assert "[Init] Property 'n_neg_dec' set to: -2.5\n" in py_rt, py_rt
    assert "[Init] Property 's_from_num' set to: 3\n" in py_rt, py_rt
    assert "(MATCHED, 3)" in py_rt, py_rt
    assert "3.0" not in py_rt, f"Unexpected '.0' in calculator output:\n{py_rt}"

    # Logistics wound fix: `live_n: Number = count_of(Box)` matches "3" cleanly (NOT "3.0")
    src_count_match = """\
space Shelf {
    dynamic shape Box {
        properties { id: Number = 1 }
    }
    mapping check_three() -> String {
        properties {
            live_n: Number = count_of(Box)
        }
        path {
            match(live_n) {
                "3" -> { path { token("OK", live_n) } }
                _ -> { path { token("FAIL", live_n) } }
            }
        }
    }
    mapping main() -> String {
        path {
            spawn(Box) -> spawn(Box) -> spawn(Box) ->
            check_three()
        }
    }
}
"""
    res, trace, _ = _exec_python(src_count_match)
    assert res == "TOKEN(OK: 3)", f"Expected TOKEN(OK: 3), got {res!r}\n{trace}"
    assert "[Match] Case '3' matched!" in trace, trace


def test_case5_static_checks_purity_boundary_and_termination():
    """Case 5: Static resolution, type checks, no side effects in expr, purity/boundary call edges, and depth guard."""
    # 5a: Observation mapping hiding a mutating call inside an arithmetic expression -> Purity Error
    src_impure_path = """\
space World {
    properties { x: Number = 1 }
    mapping bump() -> Number {
        path { x := x + 1 -> x }
    }
    boundary shape Obs {
        observe mapping sneaky() -> Number {
            path { 1 + World.bump() * 2 }
        }
    }
}
"""
    _assert_static_rejected(src_impure_path, "impure_expr_in_path", "Purity Error")

    # 5b: Observation mapping hiding a mutating call inside a local property expression -> Purity Error
    src_impure_local = """\
space World {
    properties { x: Number = 1 }
    mapping bump() -> Number {
        path { x := x + 1 -> x }
    }
    boundary shape Obs {
        observe mapping sneaky() -> Number {
            properties {
                v: Number = (World.bump() + 1) / 2
            }
            path { v }
        }
    }
}
"""
    _assert_static_rejected(src_impure_local, "impure_expr_in_local", "Purity Error")

    # 5c: Observation mapping hiding a mutating call inside an invariant expression -> Purity Error
    src_impure_inv = """\
space World {
    properties { x: Number = 1 }
    mapping bump() -> Number {
        path { x := x + 1 -> x }
    }
    boundary shape Obs {
        observe mapping sneaky() -> Number {
            properties {
                invariant World.bump() + 1 > 0
            }
            path { 1 }
        }
    }
}
"""
    _assert_static_rejected(src_impure_inv, "impure_expr_in_inv", "Purity Error")

    # 5d: Intervention hiding a mutating call inside an arithmetic expression without `input` -> Boundary Error
    src_no_input_expr = """\
space World {
    properties { x: Number = 1 }
    mapping bump() -> Number {
        path { x := x + 1 -> x }
    }
    boundary shape Gate {
        input trigger
        mapping bypass() -> Number {
            path { 10 + World.bump() }
        }
    }
}
"""
    _assert_static_rejected(src_no_input_expr, "intervention_expr_no_input", "Boundary Error")

    # 5e: Pure observation mapping calling pure read mapping inside arithmetic expression -> ALLOWED (PY & C parity)
    src_pure_obs = """\
space World {
    properties { x: Number = 7 }
    boundary mapping read_x() -> Number {
        path { x }
    }
    boundary shape Obs {
        observe mapping main() -> Number {
            path { (World.read_x() + 3) * 2 }
        }
    }
}
"""
    py_rt = _assert_py_and_c_parity(src_pure_obs, "pure_obs_expr")
    assert "(out: 20)" in py_rt, py_rt

    # 5f: Non-boundary container calling boundary mapping inside arithmetic expression -> Access Error
    src_bypass_boundary = """\
space World {
    properties { x: Number = 5 }
    boundary mapping secret() -> Number { path { x } }
    mapping cheat() -> Number {
        path { 1 + secret() }
    }
}
"""
    _assert_static_rejected(src_bypass_boundary, "boundary_bypass_in_expr", "Access Error")

    # 5g: Undeclared name, cross-container property, non-Number operands, side-effect ops in expr -> Static Errors
    _assert_static_rejected(
        "space S { mapping main() -> Number { path { 1 + ghost } } }",
        "undeclared_in_expr",
        "Undeclared undefined name 'ghost'",
    )
    _assert_static_rejected(
        """\
space W {
    shape V { properties { g: Number = 1 } }
    mapping main() -> Number { path { 1 + W.V.g } }
}
""",
        "cross_prop_in_expr",
        "Access Error",
    )
    _assert_static_rejected(
        'space S { mapping main() -> Number { path { "abc" + 1 } } }',
        "string_lit_in_expr",
        "Type Mismatch",
    )
    _assert_static_rejected(
        "space S { properties { s: String = \"x\" } mapping main() -> Number { path { s + 1 } } }",
        "string_var_in_expr",
        "Type Mismatch",
    )
    _assert_static_rejected(
        "space S { properties { b: Boolean = true } mapping main() -> Number { path { b * 2 } } }",
        "bool_var_in_expr",
        "Type Mismatch",
    )
    _assert_static_rejected(
        "space S { properties { b: Boolean = 1 + 2 } mapping main() { path { b } } }",
        "arith_to_bool_prop",
        "Type Mismatch",
    )
    _assert_static_rejected(
        """\
space S {
    dynamic shape Item { properties { v: Number = 1 } }
    mapping main() -> Number { path { spawn(Item) + 1 } }
}
""",
        "spawn_inside_arith",
        "Spawn Error",
        check_c=False,
    )
    _assert_static_rejected(
        """\
space S {
    properties { r: Ref<Item> }
    dynamic shape Item { properties { v: Number = 1 } }
    mapping main() -> Number { path { despawn(r) + 1 } }
}
""",
        "despawn_inside_arith",
        "Despawn Error",
        check_c=False,
    )

    # 5h: Recursion depth limit (10) holds for recursive calls inside arithmetic expressions (Python & C)
    src_rec = """\
space DeepArith {
    mapping loop(n: Number) -> Number {
        path { 1 + loop(n + 1) }
    }
    mapping main() -> Number {
        path { loop(0) }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_py = _run_cli("run", src_rec, wd, "deep_arith.topology")
        assert p_py.returncode != 0
        assert "Recursion depth exceeded" in (p_py.stdout + p_py.stderr)

        p_c = _run_cli("c", src_rec, wd, "deep_arith.topology")
        assert p_c.returncode == 0
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "deep_arith", allow_warnings=True)
        assert c_run.returncode != 0
        assert "Recursion depth exceeded" in c_run.stderr

    # 5i: Syntax errors on malformed arithmetic expressions raise positioned SyntaxError
    for label, bad_src in (
        ("trailing_op", "space S { mapping main() { path { 1 + } } }"),
        ("unclosed_paren", "space S { mapping main() { path { (1 + 2 } } }"),
        ("assign_in_expr", "space S { properties { x: Number = 1 } mapping main() { path { 1 + (x := 2) } } }"),
    ):
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as exc:
            assert POS_RE.search(str(exc)), (label, str(exc))
        else:
            raise AssertionError(f"{label}: expected SyntaxError")


def test_case6_invariant_numeric_comparisons_python_and_c():
    """Case 6: Invariant numeric comparisons (<, >, =) with arithmetic on both sides (pass, halt, non-vacuity, PY & C)."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    src_ok = """\
space Ledger {
    properties {
        left: Number = 6
        right: Number = 4
        total: Number = 10
        invariant left + right = total
        invariant left / 2 < right
        invariant left * 2 > total - 3
    }

    mapping transfer(amount: Number) {
        path {
            left := left - amount ->
            right := right + amount ->
            pair(left, right)
        }
    }

    mapping main() {
        path {
            transfer(2)
        }
    }
}
"""
    # transfer(2): left=4, right=6, total=10 -> 4+6=10 (ok), 4/2=2<6 (ok), 4*2=8 > 7 (ok)
    py_rt = _assert_py_and_c_parity(src_ok, "inv_arith_ok")
    assert "[Update] Ledger.left: 6 -> 4" in py_rt, py_rt
    assert "[Update] Ledger.right: 4 -> 6" in py_rt, py_rt

    # Violating case: transfer(3) -> left=3, right=7 -> left * 2 = 6 > 7 is FALSE
    src_bad = src_ok.replace("transfer(2)", "transfer(3)")
    src_no_inv = src_bad.replace("invariant left * 2 > total - 3", "")

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_bad = _run_cli("run", src_bad, wd, "inv_arith_bad.topology")
        assert p_bad.returncode != 0
        assert "[Invariant] Violation: left * 2 > total - 3" in (p_bad.stdout + p_bad.stderr)

        p_bad_c = _run_cli("c", src_bad, wd, "inv_arith_bad.topology")
        assert p_bad_c.returncode == 0
        c_bad = _compile_and_run_c(gcc_path, p_bad_c.stdout, wd, "inv_arith_bad")
        assert c_bad.returncode != 0
        assert "[Invariant] Violation: left * 2 > total - 3" in c_bad.stderr

        # Non-vacuity: removing that invariant lets transfer(3) succeed
        p_nv = _run_cli("run", src_no_inv, wd, "inv_arith_nv.topology")
        assert p_nv.returncode == 0, p_nv.stdout + p_nv.stderr


def test_case7_logistics_numeric_rewrite_matches_original_expected():
    """Case 7: Numeric rewrite of logistics eliminates discrete arithmetic tables and matches expected_runs.txt byte-for-byte."""
    orig_path = ROOT / "programs" / "logistics" / "logistics.topology"
    rewritten_path = ROOT / "programs" / "logistics_numeric" / "logistics_numeric.topology"
    expected_path = ROOT / "programs" / "logistics" / "expected_runs.txt"

    orig_src = orig_path.read_text(encoding="utf-8")
    rewritten_src = rewritten_path.read_text(encoding="utf-8")
    expected_text = expected_path.read_text(encoding="utf-8").strip()

    # Discrete arithmetic lookup tables are eliminated in the numeric rewrite
    for removed_helper in ("inc_count", "dec_small", "num_to_stock_str", "calc_free_slots"):
        assert f"mapping {removed_helper}" in orig_src
        assert f"mapping {removed_helper}" not in rewritten_src

    # Uses arithmetic expressions and numeric invariants
    assert "day := day + 1" in rewritten_src
    assert "ttl := ttl - 1" in rewritten_src
    assert "capacity - live_n" in rewritten_src
    assert "invariant stock_count + free_slots = capacity" in rewritten_src
    assert "invariant count_of(Parcel) < capacity + 1" in rewritten_src

    # Line count reduction verified
    orig_lines = len(orig_src.splitlines())
    new_lines = len(rewritten_src.splitlines())
    assert new_lines < orig_lines, f"Expected fewer lines: {new_lines} vs {orig_lines}"

    # Passes check, verify, ir (0 undeclared, 7 declared unknowns), and explicit C dynamic rejection
    rel = "programs/logistics_numeric/logistics_numeric.topology"
    p_check = _run_cli_file("check", rel)
    assert p_check.returncode == 0, p_check.stdout + p_check.stderr
    p_verify = _run_cli_file("verify", rel)
    assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout, p_verify.stdout + p_verify.stderr
    p_ir = _run_cli_file("ir", rel)
    assert p_ir.returncode == 0, p_ir.stderr
    ir_payload = json.loads(p_ir.stdout)
    assert all(u.get("declared") for u in ir_payload["unresolved"])
    assert len(ir_payload["unresolved"]) == 7

    p_c = _run_cli_file("c", rel)
    assert p_c.returncode == 1 and p_c.stdout == ""
    assert "dynamic" in p_c.stderr.lower()

    # Execute via the UNMODIFIED original logistics driver and verify byte-for-byte match with expected_runs.txt
    res = run_logistics(program_path=rewritten_path)
    report = format_report(res).strip()
    assert report == expected_text, (
        f"Numeric rewrite output diverged from original expected_runs.txt!\n"
        f"--- EXPECTED ---\n{expected_text}\n--- ACTUAL ---\n{report}"
    )
    assert res.observe_checks_passed == res.observe_checks_total == 21
    assert res.inspect_checks_passed == res.inspect_checks_total == 61
    assert res.inventory_checks_passed == res.inventory_checks_total == 21


if __name__ == "__main__":
    cases = [
        ("case1_arithmetic_precedence_parens_associativity_and_ir", test_case1_arithmetic_precedence_parens_associativity_and_ir),
        ("case2_all_value_positions", test_case2_all_value_positions),
        ("case3_division_by_zero_python_and_c", test_case3_division_by_zero_python_and_c),
        ("case4_calculator_display_and_logistics_count_of_match", test_case4_calculator_display_and_logistics_count_of_match),
        ("case5_static_checks_purity_boundary_and_termination", test_case5_static_checks_purity_boundary_and_termination),
        ("case6_invariant_numeric_comparisons_python_and_c", test_case6_invariant_numeric_comparisons_python_and_c),
        ("case7_logistics_numeric_rewrite_matches_original_expected", test_case7_logistics_numeric_rewrite_matches_original_expected),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"numeric: {len(cases)}/{len(cases)} cases passed")
