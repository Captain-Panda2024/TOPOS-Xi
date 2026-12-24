#!/usr/bin/env python3
"""Acceptance tests for the v4 sample collection (samples-v4/).

Pins the contract documented in samples-v4/README.md:

- Every positive sample passes `check`; every positive sample here is
  executable, so `run` must also succeed, and its Python runtime trace
  is compared byte-for-byte with the compiled C program's output.
  This includes 06_invariant_static.topology, whose path consists of
  bare type names: a bare stdlib step with no current value yields the
  name string itself in both implementations ("(out: Torus)").
- Every negative sample is rejected, at exactly the stage declared in
  the manifest below (syntax = Lexer/Parser, semantic =
  SemanticAnalyzer) and with an error message matching the declared
  reason. Each negative file must also state its expected result in
  its own header comment.
- The set of files on disk matches the manifest exactly, so a sample
  cannot be added or removed without updating this test and the
  README.

Run: python3 tests/test_v4_samples.py  (or pytest)
"""
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "src" / "runtime"
SAMPLES = ROOT / "samples-v4"
sys.path.insert(0, str(ROOT))

from src.compiler import Lexer, Parser, SemanticAnalyzer, SemanticError  # noqa: E402

STDLIB = str(ROOT / "src" / "stdlib")
RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"

# filename -> {"c_parity": bool}
POSITIVE = {
    "01_space_basics.topology": {"c_parity": True},
    "02_qualified_reference.topology": {"c_parity": True},
    "03_shape_basic.topology": {"c_parity": True},
    "04_nested_shape.topology": {"c_parity": True},
    "05_nested_mapping.topology": {"c_parity": True},
    "06_invariant_static.topology": {"c_parity": True},
    "07_dock_control.topology": {"c_parity": True},
    "08_basic_shape_v4.topology": {"c_parity": True},
    "09_example_shape_v4.topology": {"c_parity": True},
    "10_type_checker_v4.topology": {"c_parity": True},
    "11_error_handler_v4.topology": {"c_parity": True},
}

# filename -> (expected stage, expected error fragment)
NEGATIVE = {
    "01_unqualified_external_ref.topology": (
        "semantic",
        "Unqualified reference to external mapping 'greet'",
    ),
    "02_name_collision.topology": (
        "semantic",
        "Name Collision",
    ),
    "03_cross_container_property.topology": (
        "semantic",
        "properties are private to their owning container",
    ),
    "04_reserved_word_mapping.topology": (
        "syntax",
        "Expected TokenType.IDENTIFIER, got TokenType.KEYWORD",
    ),
    "05_missing_path.topology": (
        "syntax",
        "Expected",
    ),
    "06_toplevel_shape.topology": (
        "syntax",
        'Expected "space", got "shape"',
    ),
}


def _run_cli(command: str, fpath: Path) -> subprocess.CompletedProcess:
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


def _stage_judge(code: str):
    """(result, stage, error): stage is 'lexical' / 'syntax' / 'semantic' / None."""
    try:
        tokens = Lexer(code).tokenize()
    except SyntaxError as e:
        return ("FAIL", "lexical", str(e))
    try:
        ast = Parser(tokens).parse_program()
    except SyntaxError as e:
        return ("FAIL", "syntax", str(e))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            SemanticAnalyzer(stdlib_path=STDLIB).visit_list(ast)
    except SemanticError as e:
        return ("FAIL", "semantic", str(e))
    return ("PASS", None, None)


def test_sample_inventory_matches_manifest():
    on_disk_pos = sorted(p.name for p in (SAMPLES / "positive").glob("*.topology"))
    on_disk_neg = sorted(p.name for p in (SAMPLES / "negative").glob("*.topology"))
    assert on_disk_pos == sorted(POSITIVE), f"positive set drift: {on_disk_pos}"
    assert on_disk_neg == sorted(NEGATIVE), f"negative set drift: {on_disk_neg}"
    readme = (SAMPLES / "README.md").read_text(encoding="utf-8")
    for name in list(POSITIVE) + list(NEGATIVE):
        assert name in readme, f"{name} missing from samples-v4/README.md"
    # README must state that unimplemented areas are excluded.
    assert "未実装の領域は含まない" in readme


def test_positive_samples_check_run_and_c():
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None, "gcc required for C parity test"
    for name, opts in sorted(POSITIVE.items()):
        fpath = SAMPLES / "positive" / name
        code = fpath.read_text(encoding="utf-8")
        result = _stage_judge(code)
        assert result[0] == "PASS", f"{name} should pass all stages: {result}"

        p_check = _run_cli("check", fpath)
        assert p_check.returncode == 0, f"{name} check:\n{p_check.stdout}\n{p_check.stderr}"

        p_verify = _run_cli("verify", fpath)
        assert p_verify.returncode == 0, f"{name} verify:\n{p_verify.stdout}\n{p_verify.stderr}"
        assert "[Verify] OK" in p_verify.stdout, f"{name} verify output:\n{p_verify.stdout}"

        p_run = _run_cli("run", fpath)
        assert p_run.returncode == 0, f"{name} run:\n{p_run.stdout}\n{p_run.stderr}"
        py_rt = _extract_runtime(p_run.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            wd = Path(tmp)
            p_c = _run_cli("c", fpath)
            assert p_c.returncode == 0, f"{name} c generation:\n{p_c.stderr}"
            assert p_c.stderr == ""
            c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, fpath.stem)
            assert c_run.returncode == 0, f"{name} C run failed:\n{c_run.stderr}"
            assert opts["c_parity"], f"{name}: c_parity must stay enabled"
            assert c_run.stdout == py_rt, (
                f"{name}: Python/C runtime mismatch\nPY:\n{py_rt}\nC:\n{c_run.stdout}"
            )


def test_negative_samples_rejected_at_declared_stage():
    for name, (stage, fragment) in sorted(NEGATIVE.items()):
        fpath = SAMPLES / "negative" / name
        code = fpath.read_text(encoding="utf-8")
        # The file itself must declare its expected result and stage.
        header = "\n".join(code.splitlines()[:3])
        assert "NEGATIVE SAMPLE" in header, f"{name}: missing NEGATIVE header"
        assert f"REJECTED at the {stage} stage" in code, (
            f"{name}: header does not declare stage {stage}"
        )

        result, got_stage, err = _stage_judge(code)
        assert result == "FAIL", f"{name} should be rejected, but passed"
        assert got_stage == stage, (
            f"{name}: expected rejection at {stage} stage, got {got_stage}: {err}"
        )
        assert fragment in (err or ""), (
            f"{name}: error does not match declared reason.\n"
            f"expected fragment: {fragment}\nactual: {err}"
        )

        p_check = _run_cli("check", fpath)
        assert p_check.returncode == 1, (
            f"{name}: CLI check should exit 1, got {p_check.returncode}\n"
            f"{p_check.stdout}\n{p_check.stderr}"
        )


if __name__ == "__main__":
    cases = [
        ("sample_inventory_matches_manifest", test_sample_inventory_matches_manifest),
        ("positive_samples_check_run_and_c", test_positive_samples_check_run_and_c),
        ("negative_samples_rejected_at_declared_stage", test_negative_samples_rejected_at_declared_stage),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"v4_samples: {len(cases)}/{len(cases)} cases passed")
