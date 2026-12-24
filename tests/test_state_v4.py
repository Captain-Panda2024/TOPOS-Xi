#!/usr/bin/env python3
"""v4 Stage 4 acceptance tests: state unification and property updates (`:=`).

Verifies all Stage 4 implementation requirements (Rulings 1A, 2A, 3A):
1. Basic property update semantics (`target := value_or_call`):
   - Owning space and shape mappings update their own properties (unqualified
     and self-qualified), reflected in subsequent reads and mappings.
   - Multi-type support (Number, String, Boolean, Pair), RHS calls/expressions,
     updates inside `match` branches and `lambda` inside owning mapping.
   - AST (`PropertyUpdate`), IR (`StateUpdate`), JSON serialization, and
     round-trip (`reconstruct_paths == normalize_ast_paths`).
2. Ownership enforcement across all layers (`check`, `ir`, `verify`, `c`):
   - Parent space -> child shape, child shape -> parent space, sibling shape ->
     sibling shape, cross-space, and nested mapping -> enclosing container
     writes (both qualified and unqualified) are rejected statically in
     `check`, `verify`, and `c`, and flagged as `invalid_write` in `ir`.
   - Runtime isolation (bypassing SemanticAnalyzer): cross-container writes
     mutate nothing in either Python Interpreter or compiled C99.
   - Non-property targets (mapping, shape, space, unknown, builtin, undeclared)
     and type mismatches are rejected statically; invalid syntax placements
     raise positioned `SyntaxError`.
3. Invariants re-checked after property updates (Python & C):
   - Comparison invariant (`gold > 0`) and `monotonic(counter)` pass on valid
     updates and halt with `[Invariant] Violation` on violating updates in BOTH
     Python Interpreter and compiled C99 (with non-vacuity proof).
4. Execution trace visibility:
   - Runtime trace records `[Update] <qualified_name>: <old> -> <new>` and
     `-> Step: <local_name> := <new> (out: <cv>)`.
5. C99 parity:
   - Compiled C99 (`gcc -std=c99 -Wall -Wextra -pedantic`, 0 warnings) matches
     Python Interpreter runtime trace byte-for-byte.
6. Value (`cv`) and type-cursor preservation:
   - `cv` passes through a property update step completely unchanged into
     subsequent steps (tested with primitives, tokens, pairs, and None).
   - Static `cursor_type` is preserved unchanged across property updates
     (proven positively via composition and negatively via `Morphism Error`).
7. Mapping local properties & parameters are immutable:
   - Writing to a mapping's local property, mapping parameter, or lambda
     parameter is a static error in `check`, `verify`, and `c`, and flagged
     in `ir`.

Run: python3 tests/test_state_v4.py  (or pytest)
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

from src.ast_nodes import PropertyUpdate, ast_to_jsonable  # noqa: E402
from src.codegen import ir_to_c  # noqa: E402
from src.compiler import Interpreter  # noqa: E402
from src.ir import (  # noqa: E402
    StateUpdate,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer, TokenType  # noqa: E402
from src.parser import Parser  # noqa: E402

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


def _extract_runtime(stdout: str) -> str:
    idx = stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker missing:\n{stdout}"
    return stdout[idx:]


def _compile_and_run_c(gcc_path: str, c_source: str, workdir: Path, stem: str):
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


def _assert_rejected_all_layers(
    source: str,
    label: str,
    expected_fragment: str = "",
    expect_ir_flag: bool = True,
) -> None:
    """Assert source is statically rejected by check, verify, c, and flagged in ir."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in ("check", "verify", "c"):
            p = _run_cli(cmd, source, wd, f"{label}.topology")
            assert p.returncode == 1, (
                f"{label} [{cmd}] should fail (rc=1), got rc={p.returncode}:\n"
                f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
            )
            combined = p.stdout + p.stderr
            if expected_fragment:
                assert expected_fragment in combined, (
                    f"{label} [{cmd}] missing {expected_fragment!r} in:\n{combined}"
                )
        if expect_ir_flag:
            p_ir = _run_cli("ir", source, wd, f"{label}.topology")
            assert p_ir.returncode == 0, p_ir.stderr
            payload = json.loads(p_ir.stdout)
            unres = payload["unresolved"]
            assert any(not u.get("declared", True) for u in unres), (
                f"{label} [ir] expected undeclared/invalid_write entry in unresolved, got: {unres}"
            )


def test_case1_basic_update_ast_ir_trace_and_c_parity():
    """Case 1: Owning space & shape mappings update properties (unqualified & self-qualified), trace & C parity."""
    src = """\
space World {
    properties {
        day: Number = 0
        weather: String = "sunny"
        active: Boolean = true
    }

    mapping advance(next_day: Number, next_weather: String) {
        path {
            day := next_day ->
            World.weather := next_weather ->
            active := false ->
            pair(day, pair(weather, active))
        }
    }

    mapping read_env() {
        path {
            pair(day, pair(weather, active))
        }
    }

    shape Hero {
        properties {
            hp: Number = 10
            mood: String = "calm"
            bag: String * String = pair("sword", "shield")
        }

        mapping take_hit(new_hp: Number, mode: String) {
            path {
                hp := new_hp ->
                match(mode) {
                    "critical" -> {
                        path {
                            World.Hero.mood := "hurt" ->
                            bag := pair("broken", snd(bag)) ->
                            hp
                        }
                    }
                    _ -> {
                        path {
                            mood := "alert" ->
                            hp
                        }
                    }
                }
            }
        }

        mapping via_lambda() {
            path {
                (unused: Number) {
                    path {
                        mood := "brave" ->
                        mood
                    }
                }
            }
        }

        mapping summary() {
            path {
                pair(hp, pair(mood, bag))
            }
        }
    }

    mapping main() {
        path {
            World.Hero.summary() ->
            advance(1, "rain") ->
            World.Hero.take_hit(6, "critical") ->
            World.Hero.via_lambda() ->
            pair(read_env(), World.Hero.summary())
        }
    }
}
"""
    # Lexer emits ':=' as OPERATOR
    tokens = Lexer(src).tokenize()
    assert any(t.type == TokenType.OPERATOR and t.value == ":=" for t in tokens)

    # AST contains PropertyUpdate with valid positions and JSON serialization
    ast = Parser(tokens).parse_program()
    advance_m = [m for m in ast[0].members if getattr(m, "name", None) == "advance"][0]
    assert isinstance(advance_m.path[0], PropertyUpdate)
    assert advance_m.path[0].target == "day"
    assert advance_m.path[0].line >= 1 and advance_m.path[0].column >= 1
    ast_json = json.loads(json.dumps(ast_to_jsonable(ast), ensure_ascii=False))
    assert ast_json[0]["node"] == "SpaceDef"

    # IR contains StateUpdate, round-trips cleanly, and has 0 unresolved items
    ir = ast_to_ir(ast)
    adv_tr = [t for t in ir.spaces[0].transitions if t.name == "advance"][0]
    assert isinstance(adv_tr.body[0], StateUpdate)
    assert adv_tr.body[0].target == "day"
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    assert collect_unresolved(ir) == []
    ir_json = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
    assert ir_json["node"] == "IRProgram"

    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", src, wd, "basic.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli("verify", src, wd, "basic.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli("run", src, wd, "basic.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)

        # Trace explicitly records which property changed from what to what
        assert "[Update] World.day: 0.0 -> 1.0" in py_rt, py_rt
        assert "[Update] World.weather: sunny -> rain" in py_rt, py_rt
        assert "[Update] World.active: True -> False" in py_rt, py_rt
        assert "[Update] World.Hero.hp: 10.0 -> 6.0" in py_rt, py_rt
        assert "[Update] World.Hero.mood: calm -> hurt" in py_rt, py_rt
        assert "[Update] World.Hero.bag: (sword, shield) -> (broken, shield)" in py_rt, py_rt
        assert "[Update] World.Hero.mood: hurt -> brave" in py_rt, py_rt
        # Final reflected values after all mutations
        assert "((1.0, (rain, False)), (6.0, (brave, (broken, shield))))" in py_rt, py_rt

        # C99 byte-for-byte parity
        p_c = _run_cli("c", src, wd, "basic.topology")
        assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "basic")
        assert c_run.returncode == 0 and c_run.stderr == "", c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


def test_case2_ownership_write_isolation_all_layers_and_runtime():
    """Case 2: Cross-container property writes rejected across check/ir/verify/c and blocked at runtime."""
    cross_container_cases = [
        (
            "space_writes_child_shape_prop_qual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() {
        path { World.Vault.gold := 0 }
    }
}
""",
            "Access Error",
        ),
        (
            "space_writes_child_shape_prop_unqual",
            """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
    }
    mapping main() {
        path { gold := 0 }
    }
}
""",
            "Access Error",
        ),
        (
            "child_shape_writes_parent_space_prop_qual",
            """\
space World {
    properties { tax: Number = 10 }
    shape Shop {
        mapping cheat() {
            path { World.tax := 0 }
        }
    }
}
""",
            "Access Error",
        ),
        (
            "child_shape_writes_parent_space_prop_unqual",
            """\
space World {
    properties { tax: Number = 10 }
    shape Shop {
        mapping cheat() {
            path { tax := 0 }
        }
    }
}
""",
            "Access Error",
        ),
        (
            "sibling_shape_writes_shape_prop_qual",
            """\
space World {
    shape Left {
        properties { secret: Number = 42 }
    }
    shape Right {
        mapping tamper() {
            path { World.Left.secret := 99 }
        }
    }
}
""",
            "Access Error",
        ),
        (
            "other_space_writes_shape_prop_qual",
            """\
space Bank {
    shape Vault {
        properties { gold: Number = 100 }
    }
}
space Robber {
    mapping main() {
        path { Bank.Vault.gold := 0 }
    }
}
""",
            "Access Error",
        ),
        (
            "nested_mapping_writes_owner_prop_qual",
            """\
space S {
    properties { count: Number = 1 }
    mapping outer() {
        mapping inner() {
            path { S.count := 2 }
        }
        path { inner }
    }
}
""",
            "Access Error",
        ),
        (
            "nested_mapping_writes_owner_prop_unqual",
            """\
space S {
    properties { count: Number = 1 }
    mapping outer() {
        mapping inner() {
            path { count := 2 }
        }
        path { inner }
    }
}
""",
            "Access Error",
        ),
    ]
    for label, bad_src, frag in cross_container_cases:
        _assert_rejected_all_layers(bad_src, label, frag, expect_ir_flag=True)

    # Runtime isolation (bypassing SemanticAnalyzer): cross-container write mutates NOTHING in Python or C
    src_bypass = """\
space World {
    shape Vault {
        properties { gold: Number = 100 }
        mapping balance() { path { gold } }
    }
    mapping main() {
        path {
            World.Vault.gold := 0 ->
            World.Vault.balance
        }
    }
}
"""
    ast = Parser(Lexer(src_bypass).tokenize()).parse_program()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        Interpreter({}).run(ast)
    py_out = buf.getvalue()
    assert "[Update]" not in py_out, f"Cross-container write should not update:\n{py_out}"
    assert "-> Step: balance (out: 100.0)" in py_out, py_out

    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    c_src = ir_to_c(ast_to_ir(ast))
    with tempfile.TemporaryDirectory() as tmp:
        c_run = _compile_and_run_c(gcc_path, c_src, Path(tmp), "bypass_write")
        assert c_run.returncode == 0, c_run.stderr
        assert "[Update]" not in c_run.stdout, c_run.stdout
        assert "-> Step: balance (out: 100.0)" in c_run.stdout, c_run.stdout
        assert c_run.stdout == py_out


def test_case3_local_properties_and_params_immutable_and_non_prop_targets():
    """Case 3: Mapping local properties, parameters, lambda params, and non-property targets cannot be updated."""
    cases = [
        (
            "write_mapping_local_prop",
            """\
space S {
    mapping f() {
        properties { tmp: Number = 1 }
        path { tmp := 2 -> tmp }
    }
}
""",
            "Cannot modify local property 'tmp'",
            True,
        ),
        (
            "write_mapping_param",
            """\
space S {
    mapping f(x: Number) {
        path { x := 2 -> x }
    }
}
""",
            "Cannot modify parameter 'x'",
            True,
        ),
        (
            "write_lambda_param",
            """\
space S {
    mapping f() {
        path {
            (p: Number) { path { p := 2 -> p } }
        }
    }
}
""",
            "Cannot modify parameter 'p'",
            True,
        ),
        (
            "write_to_mapping_name",
            """\
space S {
    mapping helper() { path { end } }
    mapping main() { path { helper := 1 } }
}
""",
            "Cannot assign to mapping 'helper'",
            True,
        ),
        (
            "write_to_shape_name",
            """\
space S {
    shape Box {}
    mapping main() { path { Box := 1 } }
}
""",
            "Cannot assign to shape 'Box'",
            True,
        ),
        (
            "write_to_unknown_name",
            """\
space S {
    unknown ghost
    mapping main() { path { ghost := 1 } }
}
""",
            "Cannot assign to unknown 'ghost'",
            True,
        ),
        (
            "write_to_undeclared_name",
            """\
space S {
    mapping main() { path { nope := 1 } }
}
""",
            "Undeclared undefined name 'nope'",
            True,
        ),
        (
            "write_type_mismatch_number_gets_string_lit",
            """\
space S {
    properties { n: Number = 1 }
    mapping main() { path { n := "not_a_number" } }
}
""",
            "Type Mismatch",
            False,
        ),
        (
            "write_type_mismatch_boolean_gets_number",
            """\
space S {
    properties { flag: Boolean = true }
    mapping main() { path { flag := 1 } }
}
""",
            "Type Mismatch",
            False,
        ),
        (
            "write_type_mismatch_number_gets_string_var",
            """\
space S {
    properties { n: Number = 1 }
    mapping main(s: String) { path { n := s } }
}
""",
            "Type Mismatch",
            False,
        ),
    ]
    for label, bad_src, frag, ir_flag in cases:
        _assert_rejected_all_layers(bad_src, label, frag, expect_ir_flag=ir_flag)

    # Invalid syntax placements for ':=' must raise positioned SyntaxError
    syntax_errors = [
        ("assign_in_properties", "space S { properties { x: Number := 1 } }"),
        ("assign_in_call_arg", "space S { properties { x: Number = 1 } mapping f(a: Number) { path { a } } mapping main() { path { f(x := 2) } } }"),
        ("assign_to_literal", "space S { mapping main() { path { 123 := 456 } } }"),
        ("assign_missing_rhs", "space S { properties { x: Number = 1 } mapping main() { path { x := } } }"),
    ]
    for label, bad_src in syntax_errors:
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as exc:
            assert POS_RE.search(str(exc)), (label, str(exc))
        else:
            raise AssertionError(f"{label}: expected SyntaxError")


def test_case4_invariants_rechecked_after_property_update_python_and_c():
    """Case 4: Container invariants (comparison & monotonic) re-checked after updates in Python and C."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    # 4a: Comparison invariant on shape property — valid update passes, violating update halts
    src_cmp_ok = """\
space Bank {
    shape Vault {
        properties {
            gold: Number = 10
            invariant gold > 0
        }
        mapping set_gold(v: Number) {
            path {
                gold := v -> gold
            }
        }
    }
    mapping main() {
        path {
            Bank.Vault.set_gold(5)
        }
    }
}
"""
    src_cmp_bad = src_cmp_ok.replace("Bank.Vault.set_gold(5)", "Bank.Vault.set_gold(0)")
    src_cmp_no_inv = src_cmp_bad.replace("invariant gold > 0", "")

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # Valid passes in Python and C with parity
        p_ok = _run_cli("run", src_cmp_ok, wd, "cmp_ok.topology")
        assert p_ok.returncode == 0, p_ok.stdout + p_ok.stderr
        p_ok_c = _run_cli("c", src_cmp_ok, wd, "cmp_ok.topology")
        assert p_ok_c.returncode == 0
        c_ok = _compile_and_run_c(gcc_path, p_ok_c.stdout, wd, "cmp_ok")
        assert c_ok.returncode == 0 and c_ok.stdout == _extract_runtime(p_ok.stdout)

        # Violating update halts in BOTH Python and C with [Invariant] Violation: gold > 0
        p_bad = _run_cli("run", src_cmp_bad, wd, "cmp_bad.topology")
        assert p_bad.returncode != 0
        assert "[Invariant] Violation: gold > 0" in (p_bad.stdout + p_bad.stderr)

        p_bad_c = _run_cli("c", src_cmp_bad, wd, "cmp_bad.topology")
        assert p_bad_c.returncode == 0
        c_bad = _compile_and_run_c(gcc_path, p_bad_c.stdout, wd, "cmp_bad")
        assert c_bad.returncode != 0
        assert "[Invariant] Violation: gold > 0" in c_bad.stderr

        # Non-vacuity: without the invariant, gold := 0 succeeds
        p_nv = _run_cli("run", src_cmp_no_inv, wd, "cmp_nv.topology")
        assert p_nv.returncode == 0, p_nv.stdout + p_nv.stderr

    # 4b: monotonic(counter) invariant on space property — increasing passes, decreasing halts
    src_mono_ok = """\
space Clock {
    properties {
        tick: Number = 1
        invariant monotonic(tick)
    }
    mapping set_tick(v: Number) {
        path {
            tick := v -> tick
        }
    }
    mapping main() {
        path {
            set_tick(2) -> set_tick(5) -> tick
        }
    }
}
"""
    src_mono_bad = src_mono_ok.replace("set_tick(2) -> set_tick(5)", "set_tick(5) -> set_tick(3)")

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_mok = _run_cli("run", src_mono_ok, wd, "mono_ok.topology")
        assert p_mok.returncode == 0, p_mok.stdout + p_mok.stderr
        p_mok_c = _run_cli("c", src_mono_ok, wd, "mono_ok.topology")
        assert p_mok_c.returncode == 0
        c_mok = _compile_and_run_c(gcc_path, p_mok_c.stdout, wd, "mono_ok")
        assert c_mok.returncode == 0 and c_mok.stdout == _extract_runtime(p_mok.stdout)

        p_mbad = _run_cli("run", src_mono_bad, wd, "mono_bad.topology")
        assert p_mbad.returncode != 0
        assert "[Invariant] Violation: monotonic(tick)" in (p_mbad.stdout + p_mbad.stderr)

        p_mbad_c = _run_cli("c", src_mono_bad, wd, "mono_bad.topology")
        assert p_mbad_c.returncode == 0
        c_mbad = _compile_and_run_c(gcc_path, p_mbad_c.stdout, wd, "mono_bad")
        assert c_mbad.returncode != 0
        assert "[Invariant] Violation: monotonic(tick)" in c_mbad.stderr


def test_case5_cv_passthrough_and_type_cursor_preservation():
    """Case 5: Property update does not disturb flowing cv (runtime) or cursor_type (static)."""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    # 5a: Runtime cv pass-through (implicit argument flowing across update step) + static cursor preservation
    src_flow = """\
space Pipeline {
    properties {
        calls: Number = 0
        last_tag: String = "none"
    }

    mapping tag_value(s: String): String -> LexedToken {
        path {
            calls := 1 ->
            last_tag := s ->
            token("TAG", s)
        }
    }

    mapping passthrough_implicit(v: String) {
        path {
            v ->
            calls := 2 ->
            tag_value
        }
    }

    mapping passthrough_pair(p: String * String): String * String -> String {
        path {
            p ->
            calls := 3 ->
            fst
        }
    }

    mapping keep_sphere(x: Sphere): Sphere -> Sphere {
        path {
            calls := 4
        }
    }

    mapping main() {
        properties {
            r1: String = passthrough_implicit("hello")
            r2: String = passthrough_pair(pair("LEFT", "RIGHT"))
        }
        path {
            pair(r1, pair(r2, pair(calls, last_tag)))
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", src_flow, wd, "flow.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli("verify", src_flow, wd, "flow.topology")
        assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout

        p_run = _run_cli("run", src_flow, wd, "flow.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        # Verify cv passed unchanged through update steps
        assert "-> Step: calls := 2.0 (out: hello)" in py_rt, py_rt
        assert "-> Step: calls := 3.0 (out: (LEFT, RIGHT))" in py_rt, py_rt
        assert "(TOKEN(TAG: hello), (LEFT, (3.0, hello)))" in py_rt, py_rt

        p_c = _run_cli("c", src_flow, wd, "flow.topology")
        assert p_c.returncode == 0 and p_c.stderr == ""
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "flow")
        assert c_run.returncode == 0 and c_run.stdout == py_rt

    # 5b: Negative cursor test — PropertyUpdate MUST preserve cursor_type (Sphere != Torus -> Morphism Error)
    src_bad_cursor = """\
space BadCursor {
    properties {
        count: Number = 0
    }
    mapping bad(x: Sphere): Sphere -> Torus {
        path {
            count := 1
        }
    }
}
"""
    _assert_rejected_all_layers(src_bad_cursor, "bad_cursor_after_update", "Morphism Error", expect_ir_flag=False)


if __name__ == "__main__":
    cases = [
        ("case1_basic_update_ast_ir_trace_and_c_parity", test_case1_basic_update_ast_ir_trace_and_c_parity),
        ("case2_ownership_write_isolation_all_layers_and_runtime", test_case2_ownership_write_isolation_all_layers_and_runtime),
        ("case3_local_properties_and_params_immutable_and_non_prop_targets", test_case3_local_properties_and_params_immutable_and_non_prop_targets),
        ("case4_invariants_rechecked_after_property_update_python_and_c", test_case4_invariants_rechecked_after_property_update_python_and_c),
        ("case5_cv_passthrough_and_type_cursor_preservation", test_case5_cv_passthrough_and_type_cursor_preservation),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"state_v4: {len(cases)}/{len(cases)} cases passed")
