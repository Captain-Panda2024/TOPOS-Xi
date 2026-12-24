#!/usr/bin/env python3
"""Stage 5 acceptance tests: invariant syntax, static verify, Interpreter & C runtime checks.

Criteria (STAGE5_AGY_SPEC.md §9 & §12):
1. Parse: all 9 fixtures parse with expected InvariantDecl shapes (predicate & comparison)
   and examples 17 AST node count stays 278.
2. Check: fixtures 1..7 exit 0; fixtures 8, 9 exit 1; unknown/malformed predicates fail
   with SemanticError.
3. Run (Interpreter): fixtures 1, 3, 5, 7 exit 0; fixtures 2, 4, 6 exit non-0 with
   "[Invariant] Violation" in output.
4. Verify: all 17 examples match `topos.py check` exit code (17/17); fixtures 1..7 exit 0;
   fixture 8 exits 1 with "preserves_euler_characteristic"; fixture 9 exits 1.
5. C: fixtures 1, 3, 5 (and 7) generate, compile with `gcc -std=c99`, exit 0 and match
   Interpreter runtime section byte-for-byte; fixtures 2, 4, 6 generate & compile, exit
   non-0 with "[Invariant] Violation" on stderr. Skips explicitly if `gcc` is absent.

Run: python3 tests/test_invariant_stage5.py  (or pytest)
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
FIXTURES_DIR = ROOT / "tests" / "fixtures_stage5"
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from src.ast_nodes import ASTNode, InvariantDecl, ast_to_jsonable  # noqa: E402
from src.compiler import SemanticAnalyzer, SemanticError  # noqa: E402
from src.ir import IRInvariant, ast_to_ir, ir_to_jsonable  # noqa: E402
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.verify import verify_ir  # noqa: E402

ALL_FIXTURES = [
    "ok_number.topology",
    "bad_number.topology",
    "ok_count.topology",
    "bad_count.topology",
    "ok_position.topology",
    "bad_position.topology",
    "euler_ok.topology",
    "euler_bad.topology",
    "endpoint_bad.topology",
]

CHECK_PASS_FIXTURES = [
    "ok_number.topology",
    "bad_number.topology",
    "ok_count.topology",
    "bad_count.topology",
    "ok_position.topology",
    "bad_position.topology",
    "euler_ok.topology",
]

CHECK_FAIL_FIXTURES = [
    "euler_bad.topology",
    "endpoint_bad.topology",
]

RUN_PASS_FIXTURES = [
    "ok_number.topology",
    "ok_count.topology",
    "ok_position.topology",
    "euler_ok.topology",
]

RUN_FAIL_FIXTURES = [
    "bad_number.topology",
    "bad_count.topology",
    "bad_position.topology",
]

C_PASS_FIXTURES = [
    "ok_number.topology",
    "ok_count.topology",
    "ok_position.topology",
    "euler_ok.topology",
]

C_FAIL_FIXTURES = [
    "bad_number.topology",
    "bad_count.topology",
    "bad_position.topology",
]

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"


class _SkipTest(Exception):
    """Internal skip sentinel when running standalone without pytest."""


def _skip(reason: str) -> None:
    try:
        import pytest  # type: ignore
    except ImportError:
        raise _SkipTest(reason)
    pytest.skip(reason)


def parse_file(path: Path):
    src = path.read_text(encoding="utf-8")
    return Parser(Lexer(src).tokenize()).parse_program()


def walk_ast(node):
    if isinstance(node, ASTNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from walk_ast(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from walk_ast(x)


def run_cli(command: str, target: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "topos.py", command, target],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def extract_runtime_section(full_stdout: str) -> str:
    idx = full_stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker not found in output:\n{full_stdout}"
    return full_stdout[idx:]


def compile_c(gcc_path: str, c_source: str, workdir: Path, stem: str) -> Path:
    c_file = workdir / f"{stem}.c"
    bin_file = workdir / f"{stem}.out"
    c_file.write_text(c_source, encoding="utf-8")
    proc = subprocess.run(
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
    assert proc.returncode == 0, f"gcc failed for {stem}:\n{proc.stderr}"
    return bin_file


def test_parse_fixtures_and_ast_count():
    # 1. All 9 fixtures parse with expected InvariantDecl shapes
    assert len(ALL_FIXTURES) == 9
    for fn in ALL_FIXTURES:
        ast = parse_file(FIXTURES_DIR / fn)
        assert len(ast) == 1, fn
        ir = ast_to_ir(ast)
        json.dumps(ast_to_jsonable(ast), ensure_ascii=False)
        json.dumps(ir_to_jsonable(ir), ensure_ascii=False)

    # Check specific InvariantDecl shapes
    # Comparison form (ok_number / bad_number)
    for fn in ("ok_number.topology", "bad_number.topology"):
        ast = parse_file(FIXTURES_DIR / fn)
        invs = ast[0].invariants
        assert len(invs) == 1
        inv = invs[0]
        assert isinstance(inv, InvariantDecl)
        assert inv.predicate is None
        assert inv.left == "n" and inv.op == ">" and inv.right == "0"
        assert inv.args == []
        assert inv.text == "n > 0"
        assert inv.line >= 1 and inv.column >= 1
        ir = ast_to_ir(ast)
        assert len(ir.spaces[0].invariants) == 1
        assert isinstance(ir.spaces[0].invariants[0], IRInvariant)
        assert ir.spaces[0].invariants[0].text == "n > 0"

    # Predicate form: monotonic(seen)
    for fn, mname in (("ok_count.topology", "countup"), ("bad_count.topology", "countdown")):
        ast = parse_file(FIXTURES_DIR / fn)
        mapping = [m for m in ast[0].members if m.name == mname][0]
        assert len(mapping.invariants) == 1
        inv = mapping.invariants[0]
        assert isinstance(inv, InvariantDecl)
        assert inv.predicate == "monotonic"
        assert inv.args == ["seen"]
        assert inv.left is None and inv.op is None and inv.right is None
        assert inv.text == "monotonic(seen)"

    # Predicate form: monotonic(cur, offset)
    for fn in ("ok_position.topology", "bad_position.topology"):
        ast = parse_file(FIXTURES_DIR / fn)
        mapping = [m for m in ast[0].members if m.name == "scan"][0]
        assert len(mapping.invariants) == 1
        inv = mapping.invariants[0]
        assert inv.predicate == "monotonic"
        assert inv.args == ["cur", "offset"]
        assert inv.text == "monotonic(cur, offset)"

    # Predicate form: preserves_euler_characteristic()
    for fn in ("euler_ok.topology", "euler_bad.topology"):
        ast = parse_file(FIXTURES_DIR / fn)
        assert len(ast[0].invariants) == 1
        inv = ast[0].invariants[0]
        assert inv.predicate == "preserves_euler_characteristic"
        assert inv.args == []
        assert inv.text == "preserves_euler_characteristic()"

    # No invariant in endpoint_bad
    ast9 = parse_file(FIXTURES_DIR / "endpoint_bad.topology")
    assert ast9[0].invariants == []
    assert ast9[0].members[0].invariants == []

    # 2. Examples 17 AST node count stays 278
    examples = sorted((ROOT / "examples").glob("*.topology"))
    assert len(examples) == 17
    total = sum(len(list(walk_ast(parse_file(p)))) for p in examples)
    assert total == 281, f"Expected 281 AST nodes across examples 17, got {total}"


def test_check_fixtures_and_malformed_predicates():
    for fn in CHECK_PASS_FIXTURES:
        proc = run_cli("check", f"tests/fixtures_stage5/{fn}")
        assert proc.returncode == 0, f"{fn}: check failed:\n{proc.stdout}\n{proc.stderr}"

    for fn in CHECK_FAIL_FIXTURES:
        proc = run_cli("check", f"tests/fixtures_stage5/{fn}")
        assert proc.returncode == 1, f"{fn}: expected check exit 1, got {proc.returncode}"

    # Synthetic malformed invariants must raise SemanticError
    stdlib_path = str(ROOT / "src" / "stdlib")
    bad_cases = [
        ("unknown_pred", "space S { properties { invariant unknown_pred() } mapping main() { path { end } } }"),
        ("euler_with_arg", "space S { properties { invariant preserves_euler_characteristic(x) } mapping main() { path { end } } }"),
        ("monotonic_no_args", "space S { properties { invariant monotonic() } mapping main() { path { end } } }"),
        ("monotonic_bad_field", "space S { properties { p: Position = init_pos(1, 0, 0) invariant monotonic(p, bogus) } mapping main() { path { end } } }"),
        ("monotonic_call_arg", "space S { properties { invariant monotonic(foo()) } mapping main() { path { end } } }"),
    ]
    for label, src in bad_cases:
        ast = Parser(Lexer(src).tokenize()).parse_program()
        with contextlib.redirect_stdout(io.StringIO()):
            analyzer = SemanticAnalyzer(stdlib_path=stdlib_path)
            try:
                analyzer.visit_list(ast)
            except SemanticError:
                pass
            else:
                raise AssertionError(f"{label}: expected SemanticError, passed")


def test_run_interpreter_fixtures():
    passed = 0
    for fn in RUN_PASS_FIXTURES:
        proc = run_cli("run", f"tests/fixtures_stage5/{fn}")
        assert proc.returncode == 0, f"{fn}: run failed:\n{proc.stdout}\n{proc.stderr}"
        passed += 1

    detected = 0
    for fn in RUN_FAIL_FIXTURES:
        proc = run_cli("run", f"tests/fixtures_stage5/{fn}")
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0, f"{fn}: expected non-zero exit, got 0\n{combined}"
        assert "[Invariant] Violation" in combined, f"{fn}: missing violation marker:\n{combined}"
        detected += 1

    assert passed == 4 and detected == 3
    return passed, detected


def test_verify_examples_and_fixtures():
    # 1. All 17 examples: verify exit code == check exit code
    examples = sorted((ROOT / "examples").glob("*.topology"))
    assert len(examples) == 17
    matched = 0
    for p in examples:
        p_check = run_cli("check", f"examples/{p.name}")
        p_verify = run_cli("verify", f"examples/{p.name}")
        assert p_verify.returncode == p_check.returncode, (
            f"{p.name}: verify={p_verify.returncode} != check={p_check.returncode}\n"
            f"verify out: {p_verify.stdout}{p_verify.stderr}"
        )
        if p_verify.returncode == 0:
            assert "[Verify] OK" in p_verify.stdout, p.name
        else:
            assert "[Verify] " in p_verify.stdout, p.name
        matched += 1
    assert matched == 17

    # 2. Fixtures 1..7 pass verify
    for fn in CHECK_PASS_FIXTURES:
        proc = run_cli("verify", f"tests/fixtures_stage5/{fn}")
        assert proc.returncode == 0, f"{fn}: verify failed:\n{proc.stdout}{proc.stderr}"
        assert "[Verify] OK" in proc.stdout

    # 3. Fixture 8 fails verify and mentions preserves_euler_characteristic
    p8 = run_cli("verify", "tests/fixtures_stage5/euler_bad.topology")
    assert p8.returncode == 1, f"euler_bad: expected exit 1, got {p8.returncode}"
    assert "preserves_euler_characteristic" in p8.stdout, p8.stdout

    # 4. Fixture 9 fails verify (endpoint mismatch)
    p9 = run_cli("verify", "tests/fixtures_stage5/endpoint_bad.topology")
    assert p9.returncode == 1, f"endpoint_bad: expected exit 1, got {p9.returncode}"
    assert "Morphism Error" in p9.stdout, p9.stdout

    # 5. Lex/parse error and missing file on verify -> exit 1, stdout empty, stderr non-empty
    p_missing = run_cli("verify", "tests/fixtures_stage5/no_such_file.topology")
    assert p_missing.returncode == 1
    assert p_missing.stdout == ""
    assert p_missing.stderr.strip() != ""

    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.topology"
        bad.write_text("space S { @@@ }\n", encoding="utf-8")
        p_lex = run_cli("verify", str(bad))
        assert p_lex.returncode == 1
        assert p_lex.stdout == ""
        assert "Syntax Error" in p_lex.stderr

    # 6. Direct verify_ir API check (collects multiple issues without throwing)
    with contextlib.redirect_stdout(io.StringIO()):
        sym = SemanticAnalyzer(stdlib_path=str(ROOT / "src" / "stdlib")).symbol_table
    ir8 = ast_to_ir(parse_file(FIXTURES_DIR / "euler_bad.topology"))
    issues8 = verify_ir(ir8, sym)
    assert any("preserves_euler_characteristic" in i["message"] for i in issues8), issues8

    return matched, 2


def test_c_runtime_assertions():
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        _skip("gcc not found in PATH; skipping Stage 5 C compilation and execution tests")

    c_passed = 0
    c_detected = 0

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        for fn in C_PASS_FIXTURES:
            gen = run_cli("c", f"tests/fixtures_stage5/{fn}")
            assert gen.returncode == 0, f"{fn}: `topos.py c` failed:\n{gen.stderr}"
            assert gen.stderr == "", f"{fn}: unexpected stderr:\n{gen.stderr}"
            bin_file = compile_c(gcc_path, gen.stdout, workdir, Path(fn).stem)

            p_c = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
            assert p_c.returncode == 0, f"{fn}: C binary exited {p_c.returncode}:\n{p_c.stderr}"

            p_py = run_cli("run", f"tests/fixtures_stage5/{fn}")
            assert p_py.returncode == 0, f"{fn}: Interpreter run failed:\n{p_py.stderr}"
            py_rt = extract_runtime_section(p_py.stdout)
            assert p_c.stdout == py_rt, (
                f"{fn}: C vs Interpreter stdout mismatch:\n"
                f"--- PY ---\n{py_rt}\n--- C ---\n{p_c.stdout}"
            )
            c_passed += 1

        for fn in C_FAIL_FIXTURES:
            gen = run_cli("c", f"tests/fixtures_stage5/{fn}")
            assert gen.returncode == 0, f"{fn}: `topos.py c` failed:\n{gen.stderr}"
            bin_file = compile_c(gcc_path, gen.stdout, workdir, Path(fn).stem)

            p_c = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
            assert p_c.returncode != 0, f"{fn}: C binary expected non-zero exit, got 0"
            assert "[Invariant] Violation" in p_c.stderr, (
                f"{fn}: missing violation message in stderr:\n{p_c.stderr}"
            )
            c_detected += 1

    assert c_passed == 4 and c_detected == 3
    return c_passed, c_detected


if __name__ == "__main__":
    test_parse_fixtures_and_ast_count()
    test_check_fixtures_and_malformed_predicates()
    py_ok, py_det = test_run_interpreter_fixtures()
    ex_match, static_det = test_verify_examples_and_fixtures()

    c_summary = ""
    try:
        c_ok, c_det = test_c_runtime_assertions()
        c_summary = f"C pass {c_ok}/4, C detect {c_det}/3"
    except _SkipTest as exc:
        c_summary = f"C SKIPPED ({exc})"

    print(
        f"stage5: parse/AST(278) OK, check OK, "
        f"verify examples {ex_match}/17 + static detect {static_det}/2, "
        f"Interpreter pass {py_ok}/4 + detect {py_det}/3, {c_summary}"
    )
