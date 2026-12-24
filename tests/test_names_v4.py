#!/usr/bin/env python3
"""v4 Stage 1 acceptance tests: Qualified Names, Container-Scoped Resolution, and Collisions.

Covers NAMES_SPEC.md rules 1-5 and required test cases:
1. Lexer & Parser: `.` delimiter vs decimal literals, qualified_name syntax,
   positioned SyntaxError on malformed qualified names, AST/IR qualified_name metadata.
2. Coexistence of same-named mappings (and properties) in separate spaces,
   invoked correctly via local and qualified names, with identical Python & C output
   and invariant local display names.
3. Cross-container reference via qualified name succeeds across check, verify, ir
   (0 unresolved), run, and C99 (with byte-for-byte parity) — including typed
   composition where separate spaces define same-named mappings with different types.
4. Unqualified cross-container reference is a static error in check, verify, and c
   (and reported unresolved by ir). Unresolved qualified names are also static errors.
5. Same-container name collisions are static errors in check, verify, and c:
   - property vs property (space-level, mapping-level, space vs mapping local)
   - property vs mapping (space property vs mapping, mapping local vs space mapping)
   - parameter vs mapping
   - parameter vs parameter
   - parameter vs property (space property, mapping local)
   - mapping vs mapping, space vs space, lambda parameter collision
6. Cross-container property isolation & abolition of scope-chain / cross-space lookup:
   - other space property referenced locally -> static error + unresolved at runtime
   - other space property referenced by qualified name -> static error + unresolved at runtime
   - caller mapping's local property referenced by callee mapping -> static error +
     unresolved at runtime in both Interpreter and C runtime (even bypassing SemanticAnalyzer)
   - string literal matching another space's property name is NOT falsely rejected.

Run: python3 tests/test_names_v4.py  (or pytest)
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

from src.ast_nodes import ast_to_jsonable  # noqa: E402
from src.compiler import Interpreter, SemanticAnalyzer, SemanticError  # noqa: E402
from src.codegen import ir_to_c  # noqa: E402
from src.ir import ast_to_ir, collect_unresolved, ir_to_jsonable  # noqa: E402
from src.lexer import Lexer, TokenType  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.verify import verify_ir  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")


class _SkipTest(Exception):
    pass


def _skip(reason: str) -> None:
    try:
        import pytest  # type: ignore
    except ImportError:
        raise _SkipTest(reason)
    pytest.skip(reason)


def _run_cli_on_source(command: str, source: str, workdir: Path, name: str = "case.topology") -> subprocess.CompletedProcess:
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


def _compile_and_run_c(gcc_path: str, c_source: str, workdir: Path, stem: str) -> subprocess.CompletedProcess:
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


def _assert_static_error_all_layers(source: str, label: str, expected_fragment: str = "") -> None:
    """Assert source is statically rejected by check, verify, and c."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", source, wd, f"{label}.topology")
        assert p_check.returncode == 1, f"{label}: check expected exit 1, got {p_check.returncode}\n{p_check.stdout}\n{p_check.stderr}"
        if expected_fragment:
            assert expected_fragment in (p_check.stdout + p_check.stderr), (
                f"{label}: expected {expected_fragment!r} in check output:\n{p_check.stdout}\n{p_check.stderr}"
            )

        p_verify = _run_cli_on_source("verify", source, wd, f"{label}.topology")
        assert p_verify.returncode == 1, f"{label}: verify expected exit 1, got {p_verify.returncode}\n{p_verify.stdout}\n{p_verify.stderr}"
        if expected_fragment:
            assert expected_fragment in (p_verify.stdout + p_verify.stderr), (
                f"{label}: expected {expected_fragment!r} in verify output:\n{p_verify.stdout}\n{p_verify.stderr}"
            )

        p_c = _run_cli_on_source("c", source, wd, f"{label}.topology")
        assert p_c.returncode == 1, f"{label}: c expected exit 1, got {p_c.returncode}"
        assert p_c.stdout == "", f"{label}: c stdout must be empty on error:\n{p_c.stdout}"
        assert p_c.stderr.strip() != "", f"{label}: c stderr must be non-empty"


def test_case1_lexer_dot_and_qualified_name_syntax():
    """Case 1: `.` delimiter vs numeric decimal literal, qualified_name AST/IR, syntax errors."""
    # Decimal number stays single NUMBER token; SpaceA.helper splits into IDENT, DELIM('.'), IDENT
    toks = Lexer("3.14 SpaceA.helper 2. A.B.C").tokenize()
    non_eof = [(t.type, t.value) for t in toks if t.type != TokenType.EOF]
    assert non_eof == [
        (TokenType.NUMBER, "3.14"),
        (TokenType.IDENTIFIER, "SpaceA"),
        (TokenType.DELIMITER, "."),
        (TokenType.IDENTIFIER, "helper"),
        (TokenType.NUMBER, "2."),
        (TokenType.IDENTIFIER, "A"),
        (TokenType.DELIMITER, "."),
        (TokenType.IDENTIFIER, "B"),
        (TokenType.DELIMITER, "."),
        (TokenType.IDENTIFIER, "C"),
    ], non_eof

    # AST & IR carry qualified_name metadata and serialize cleanly to JSON
    src = """\
space Alpha {
    properties {
        pi: Number = 3.14
    }
    mapping step(x: Number) {
        properties {
            local_v: Number = 1
        }
        path { x }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    assert ast[0].qualified_name == "Alpha"
    assert ast[0].properties[0].qualified_name == "Alpha.pi"
    assert ast[0].members[0].qualified_name == "Alpha.step"
    assert ast[0].members[0].params[0].qualified_name == "Alpha.step.x"
    assert ast[0].members[0].properties[0].qualified_name == "Alpha.step.local_v"
    json.dumps(ast_to_jsonable(ast), ensure_ascii=False)

    ir = ast_to_ir(ast)
    assert ir.spaces[0].qualified_name == "Alpha"
    assert ir.spaces[0].states[0].qualified_name == "Alpha.pi"
    assert ir.spaces[0].transitions[0].qualified_name == "Alpha.step"
    json.dumps(ir_to_jsonable(ir), ensure_ascii=False)

    # Malformed qualified names raise positioned SyntaxError
    bad_syntax = {
        "leading_dot": "space A { mapping main() { path { .foo } } }",
        "trailing_dot": "space A { mapping main() { path { foo. } } }",
        "double_dot": "space A { mapping main() { path { A..foo } } }",
        "dot_number": "space A { mapping main() { path { A.123 } } }",
        "dot_in_space_def": "space A.B { mapping main() { path { end } } }",
        "dot_in_mapping_def": "space A { mapping A.main() { path { end } } }",
    }
    for name, bad_src in bad_syntax.items():
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as e:
            assert POS_RE.search(str(e)), (name, str(e))
        else:
            raise AssertionError(f"{name}: expected SyntaxError")


def test_case2_same_named_mappings_coexist_in_separate_spaces():
    """Case 2: Same-named mappings & properties in separate spaces coexist and run distinctly."""
    src = """\
space Alpha {
    properties {
        tag: String = "FROM_ALPHA"
    }
    mapping work() {
        path {
            tag
        }
    }
    mapping call_local() {
        path {
            work
        }
    }
}

space Beta {
    properties {
        tag: String = "FROM_BETA"
    }
    mapping work() {
        path {
            tag
        }
    }
    mapping main() {
        path {
            Alpha.work -> work -> Alpha.call_local -> Beta.work
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src, wd, "coexist.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src, wd, "coexist.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_ir = _run_cli_on_source("ir", src, wd, "coexist.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        ir_payload = json.loads(p_ir.stdout)
        # Alpha.work, work, Alpha.call_local, Beta.work are all resolved; only bare property `tag` steps remain
        unresolved_steps = [u["step"] for u in ir_payload["unresolved"]]
        assert "Alpha.work" not in unresolved_steps
        assert "Beta.work" not in unresolved_steps
        assert "Alpha.call_local" not in unresolved_steps
        assert "work" not in unresolved_steps

        p_run = _run_cli_on_source("run", src, wd, "coexist.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)

        # Verify each call resolved to its own space's mapping & property
        assert "-> Step: work (out: FROM_ALPHA)" in py_rt, py_rt
        assert "-> Step: work (out: FROM_BETA)" in py_rt, py_rt
        assert "-> Step: call_local (out: FROM_ALPHA)" in py_rt, py_rt
        # Display name invariance (Rule 5): qualified names do NOT leak into trace lines
        assert "Alpha.work" not in py_rt, py_rt
        assert "Beta.work" not in py_rt, py_rt
        assert "Alpha.call_local" not in py_rt, py_rt
        assert "[Exec] Mapping 'work'" in py_rt, py_rt
        assert "[Exec] Mapping 'call_local'" in py_rt, py_rt

        # C99 generation, compilation, and byte-for-byte parity with Interpreter
        gcc_path = shutil.which("gcc")
        if gcc_path is not None:
            p_c = _run_cli_on_source("c", src, wd, "coexist.topology")
            assert p_c.returncode == 0, p_c.stderr
            assert p_c.stderr == ""
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "coexist")
            assert c_run.returncode == 0, c_run.stderr
            assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


def test_case3_qualified_external_reference_passes_and_typechecks():
    """Case 3: Cross-container qualified reference passes check/verify/ir/run/c including typed composition."""
    src_ok = """\
space StateA {}
space StateB {}

space LibA {
    mapping step(): StateA -> StateB {
        path { init }
    }
    mapping wrap(x: String) {
        path { token("A", x) }
    }
}

space LibB {
    mapping step(): StateB -> StateA {
        path { init }
    }
    mapping wrap(x: String) {
        path { token("B", x) }
    }
}

space App {
    properties {
        msg: String = "hi"
    }
    mapping roundtrip(): StateA -> StateA {
        path {
            LibA.step -> LibB.step
        }
    }
    mapping main() {
        path {
            roundtrip -> pair(LibA.wrap(App.msg), LibB.wrap(msg))
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_ok, wd, "ext_ok.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src_ok, wd, "ext_ok.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_ir = _run_cli_on_source("ir", src_ok, wd, "ext_ok.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        assert json.loads(p_ir.stdout)["unresolved"] == []

        p_run = _run_cli_on_source("run", src_ok, wd, "ext_ok.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "(TOKEN(A: hi), TOKEN(B: hi))" in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        if gcc_path is not None:
            p_c = _run_cli_on_source("c", src_ok, wd, "ext_ok.topology")
            assert p_c.returncode == 0, p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "ext_ok")
            assert c_run.returncode == 0, c_run.stderr
            assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Verify type composition distinguishes LibA.step (StateA->StateB) from LibB.step (StateB->StateA)
    src_bad_comp = """\
space StateA {}
space StateB {}

space LibA {
    mapping step(): StateA -> StateB {
        path { init }
    }
}

space LibB {
    mapping step(): StateB -> StateA {
        path { init }
    }
}

space App {
    mapping bad(): StateA -> StateA {
        path {
            LibA.step -> LibA.step
        }
    }
}
"""
    _assert_static_error_all_layers(src_bad_comp, "bad_qualified_comp", "Composition Error")


def test_case4_unqualified_external_reference_and_unresolved_qualified_are_static_errors():
    """Case 4: Unqualified external mapping references and unresolved qualified names fail statically."""
    # 4a: Unqualified bare step referring to mapping in another space
    src_bare = """\
space Lib {
    mapping helper() {
        path { end }
    }
}

space App {
    mapping main() {
        path { helper }
    }
}
"""
    _assert_static_error_all_layers(src_bare, "unqual_ext_bare", "Unqualified reference to external mapping")
    # Also verify IR collect_unresolved reports `helper` as unresolved in App
    ir_bare = ast_to_ir(Parser(Lexer(src_bare).tokenize()).parse_program())
    assert [u["step"] for u in collect_unresolved(ir_bare)] == ["helper"]

    # 4b: Unqualified call expression referring to mapping in another space
    src_call = """\
space Lib {
    mapping helper(x: String) {
        path { x }
    }
}

space App {
    mapping main() {
        path { helper("hello") }
    }
}
"""
    _assert_static_error_all_layers(src_call, "unqual_ext_call", "Unqualified reference to external mapping")

    # 4c: Unqualified call inside nested argument / property default
    src_nested = """\
space Lib {
    mapping make() {
        path { token("X") }
    }
}

space App {
    properties {
        t: LexedToken = make()
    }
    mapping main() {
        path { end }
    }
}
"""
    _assert_static_error_all_layers(src_nested, "unqual_ext_prop_default", "Unqualified reference to external mapping")

    # 4d: Unresolved qualified name (non-existent space or member)
    src_missing_member = """\
space Lib {
    mapping helper() { path { end } }
}
space App {
    mapping main() { path { Lib.nonexistent } }
}
"""
    _assert_static_error_all_layers(src_missing_member, "unresolved_qname_member", "Unresolved qualified name")

    src_missing_space = """\
space App {
    mapping main() { path { Ghost.helper } }
}
"""
    _assert_static_error_all_layers(src_missing_space, "unresolved_qname_space", "Unresolved qualified name")


def test_case5_same_container_name_collisions_are_static_errors():
    """Case 5: All same-container name collisions (properties, params, mappings, shadowing) fail statically."""
    collision_cases = {
        "prop_vs_prop_space": """\
space S {
    properties {
        x: Number = 1
        x: Number = 2
    }
    mapping main() { path { end } }
}
""",
        "prop_vs_prop_mapping_local": """\
space S {
    mapping main() {
        properties {
            a: Number = 1
            a: Number = 2
        }
        path { end }
    }
}
""",
        "space_prop_vs_mapping_local_prop": """\
space S {
    properties {
        x: Number = 1
    }
    mapping main() {
        properties {
            x: Number = 2
        }
        path { end }
    }
}
""",
        "prop_vs_mapping_in_space": """\
space S {
    properties {
        foo: Number = 1
    }
    mapping foo() {
        path { end }
    }
}
""",
        "local_prop_vs_space_mapping": """\
space S {
    mapping helper() {
        path { end }
    }
    mapping main() {
        properties {
            helper: Number = 1
        }
        path { end }
    }
}
""",
        "param_vs_mapping": """\
space S {
    mapping helper() {
        path { end }
    }
    mapping main(helper: Number) {
        path { helper }
    }
}
""",
        "param_vs_self_mapping": """\
space S {
    mapping f(f: Number) {
        path { f }
    }
}
""",
        "param_vs_param": """\
space S {
    mapping f(a: Number, a: String) {
        path { a }
    }
}
""",
        "param_vs_space_prop": """\
space S {
    properties {
        p: Number = 1
    }
    mapping f(p: Number) {
        path { p }
    }
}
""",
        "param_vs_local_prop": """\
space S {
    mapping f(a: Number) {
        properties {
            a: Number = 2
        }
        path { a }
    }
}
""",
        "mapping_vs_mapping": """\
space S {
    mapping f() { path { end } }
    mapping f() { path { init } }
}
""",
        "space_vs_space": """\
space S { mapping a() { path { end } } }
space S { mapping b() { path { end } } }
""",
        "lambda_param_vs_mapping_param": """\
space S {
    mapping main(x: Number) {
        path {
            (x: Number) { path { end } }
        }
    }
}
""",
    }
    for label, src in collision_cases.items():
        _assert_static_error_all_layers(src, label, "Name Collision")


def test_case6_no_cross_space_property_and_no_scope_chain():
    """Case 6: Other-space properties and caller locals cannot be accessed (statically or at runtime)."""
    # 6a: Unqualified reference to another space's property (bare step, call arg, match target, invariant)
    src_other_prop_bare = """\
space Vault {
    properties {
        secret: Number = 42
    }
}
space Intruder {
    mapping main() {
        path { secret }
    }
}
"""
    _assert_static_error_all_layers(src_other_prop_bare, "other_prop_bare", "external property")

    src_other_prop_arg = """\
space Vault {
    properties {
        secret: Number = 42
    }
}
space Intruder {
    mapping main() {
        path { token(secret) }
    }
}
"""
    _assert_static_error_all_layers(src_other_prop_arg, "other_prop_arg", "external property")

    src_other_prop_match = """\
space Vault {
    properties {
        secret: String = "open"
    }
}
space Intruder {
    mapping main() {
        path {
            match(secret) {
                "open" -> { path { end } }
            }
        }
    }
}
"""
    _assert_static_error_all_layers(src_other_prop_match, "other_prop_match", "external property")

    # 6b: Qualified reference to another space's property (細部の決定3 / grammar-spec §4.2)
    src_other_prop_qual = """\
space Vault {
    properties {
        secret: Number = 42
    }
}
space Intruder {
    mapping main() {
        path { Vault.secret }
    }
}
"""
    _assert_static_error_all_layers(src_other_prop_qual, "other_prop_qual", "Access Error")

    # 6c: Caller mapping's local property referenced inside callee mapping (scope-chain abolition)
    src_scope_chain = """\
space Scoped {
    mapping callee() {
        path { caller_local }
    }
    mapping main() {
        properties {
            caller_local: Number = 99
        }
        path { callee }
    }
}
"""
    _assert_static_error_all_layers(src_scope_chain, "scope_chain_local", "local variable")

    # 6d: Direct runtime verification (bypassing SemanticAnalyzer) that BOTH Interpreter
    #     and C runtime do NOT walk scope chains or search other spaces' properties!
    for label, src, forbidden_val in (
        ("runtime_no_cross_space", src_other_prop_bare, "42.0"),
        ("runtime_no_cross_space_qual", src_other_prop_qual, "42.0"),
        ("runtime_no_scope_chain", src_scope_chain, "99.0"),
    ):
        ast = Parser(Lexer(src).tokenize()).parse_program()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            interp = Interpreter({})
            interp.run(ast)
        py_out = buf.getvalue()
        # In the callee/main step, the value must remain None (not leak 42.0 or 99.0)
        assert f"(out: {forbidden_val})" not in py_out, f"{label} (Interpreter leaked {forbidden_val}):\n{py_out}"

        gcc_path = shutil.which("gcc")
        if gcc_path is not None:
            ir = ast_to_ir(ast)
            c_src = ir_to_c(ir)
            with tempfile.TemporaryDirectory() as tmp:
                c_run = _compile_and_run_c(gcc_path, c_src, Path(tmp), label)
                assert c_run.returncode == 0, c_run.stderr
                assert f"(out: {forbidden_val})" not in c_run.stdout, (
                    f"{label} (C runtime leaked {forbidden_val}):\n{c_run.stdout}"
                )
                assert c_run.stdout == py_out, f"{label}: PY vs C mismatch:\nPY:\n{py_out}\nC:\n{c_run.stdout}"

    # 6e: String literal with same spelling as another space's property MUST NOT be rejected
    src_literal_ok = """\
space Vault {
    properties {
        secret: Number = 42
    }
}
space Caller {
    mapping main() {
        path { token("secret") }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_literal_ok, wd, "lit_ok.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli_on_source("verify", src_literal_ok, wd, "lit_ok.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        p_run = _run_cli_on_source("run", src_literal_ok, wd, "lit_ok.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "TOKEN(secret)" in py_rt, py_rt
        assert "TOKEN(42.0)" not in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        if gcc_path is not None:
            p_c = _run_cli_on_source("c", src_literal_ok, wd, "lit_ok.topology")
            assert p_c.returncode == 0, p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "lit_ok")
            assert c_run.returncode == 0, c_run.stderr
            assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


def test_case7_per_space_invariants_and_self_qualified_access():
    """Case 7: Same-named properties with distinct space invariants and self-qualified match/step."""
    src = """\
space Left {
    properties {
        val: Number = 1
        invariant val = 1
    }
    mapping get() {
        path { Left.val }
    }
}

space Right {
    properties {
        val: Number = 2
        flag: String = "ok"
        invariant val = 2
    }
    mapping get() {
        path {
            match(Right.flag) {
                "ok" -> { path { val } }
            }
        }
    }
    mapping main() {
        path {
            Left.get -> get
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src, wd, "inv_iso.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr

        p_verify = _run_cli_on_source("verify", src, wd, "inv_iso.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src, wd, "inv_iso.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "-> Step: val (out: 1.0)" in py_rt, py_rt
        assert "-> Step: val (out: 2.0)" in py_rt, py_rt
        assert "Left.val" not in py_rt and "Left.get" not in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        if gcc_path is not None:
            p_c = _run_cli_on_source("c", src, wd, "inv_iso.topology")
            assert p_c.returncode == 0, p_c.stderr
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "inv_iso")
            assert c_run.returncode == 0, c_run.stderr
            assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


if __name__ == "__main__":
    cases = [
        ("case1_lexer_dot_and_qualified_name_syntax", test_case1_lexer_dot_and_qualified_name_syntax),
        ("case2_same_named_mappings_coexist_in_separate_spaces", test_case2_same_named_mappings_coexist_in_separate_spaces),
        ("case3_qualified_external_reference_passes_and_typechecks", test_case3_qualified_external_reference_passes_and_typechecks),
        ("case4_unqualified_external_reference_and_unresolved_qualified", test_case4_unqualified_external_reference_and_unresolved_qualified_are_static_errors),
        ("case5_same_container_name_collisions", test_case5_same_container_name_collisions_are_static_errors),
        ("case6_no_cross_space_property_and_no_scope_chain", test_case6_no_cross_space_property_and_no_scope_chain),
        ("case7_per_space_invariants_and_self_qualified_access", test_case7_per_space_invariants_and_self_qualified_access),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"names_v4: {len(cases)}/{len(cases)} cases passed")
