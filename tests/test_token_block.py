#!/usr/bin/env python3
"""Real Program #1 acceptance tests: Single-Track Section Token Control.

Verifies PROGRAM1_SPEC.md criteria 1-4 (and checks vacuity of all declared invariants):
1. normal.topology: `check` exit 0, `verify` exit 0, `run` exit 0,
   `c` generates C99 -> `gcc -std=c99 -Wall -Wextra -pedantic` compiles ->
   binary exits 0 and matches Interpreter runtime trace byte-for-byte.
2. double_entry.topology: `check` exits 1 statically with Composition Error
   (OccupiedSection vs EmptySection * Token), `verify` exits 1, `c` exits 1.
3. invariant_break.topology: `check` exits 0, `verify` exits 0, `run` exits non-0
   with `[Invariant] Violation: occupied_trains < 2`; compiled C exits non-0
   with matching `[Invariant] Violation` on stderr.
4. `topos.py ir` reports 0 unresolved steps for all 3 scenarios.
5. Vacuity checks: mutating each of the other 3 invariants (empty_trains = 0,
   token_count = 1, monotonic(seq)) also triggers `[Invariant] Violation` in
   both Interpreter and compiled C.

Run: python3 tests/test_token_block.py  (or pytest)
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROGRAM_DIR = ROOT / "programs" / "token_block"
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from src.ast_nodes import InvariantDecl  # noqa: E402
from src.ir import ast_to_ir, collect_unresolved, reconstruct_paths, normalize_ast_paths  # noqa: E402
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

ALL_SCENARIOS = [
    "normal.topology",
    "double_entry.topology",
    "invariant_break.topology",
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
    assert proc.stderr == "", f"gcc produced warnings for {stem}:\n{proc.stderr}"
    return bin_file


def test_parse_ir_and_zero_unresolved():
    """All 3 scenarios parse, round-trip through IR, declare all 4 invariants, and have 0 unresolved steps."""
    for fn in ALL_SCENARIOS:
        path = PROGRAM_DIR / fn
        assert path.exists(), f"Missing deliverable: {path}"
        src = path.read_text(encoding="utf-8")
        ast = Parser(Lexer(src).tokenize()).parse_program()
        ir = ast_to_ir(ast)

        # IR path round-trip consistency
        assert reconstruct_paths(ir) == normalize_ast_paths(ast), fn

        # Zero unresolved steps both via API and via CLI `topos.py ir`
        assert collect_unresolved(ir) == [], f"{fn}: unexpected unresolved steps: {collect_unresolved(ir)}"
        p_ir = run_cli("ir", f"programs/token_block/{fn}")
        assert p_ir.returncode == 0, f"{fn}: ir failed:\n{p_ir.stderr}"
        payload = json.loads(p_ir.stdout)
        assert payload["unresolved"] == [], f"{fn}: CLI ir unresolved != []: {payload['unresolved']}"

        # Verify all 4 required invariants are declared
        inv_texts = []
        for sp in ast:
            inv_texts.extend(inv.text for inv in sp.invariants if isinstance(inv, InvariantDecl))
            for m in sp.members:
                inv_texts.extend(inv.text for inv in m.invariants if isinstance(inv, InvariantDecl))
        assert inv_texts == [
            "empty_trains = 0",
            "occupied_trains < 2",
            "token_count = 1",
            "monotonic(seq)",
        ], f"{fn}: unexpected invariants: {inv_texts}"


def test_normal_check_verify_and_run():
    """Criterion 1 (Python side): normal.topology passes check, verify, and run (exit 0)."""
    target = "programs/token_block/normal.topology"

    p_check = run_cli("check", target)
    assert p_check.returncode == 0, f"check failed:\n{p_check.stdout}\n{p_check.stderr}"
    assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout

    p_verify = run_cli("verify", target)
    assert p_verify.returncode == 0, f"verify failed:\n{p_verify.stdout}\n{p_verify.stderr}"
    assert "[Verify] OK" in p_verify.stdout

    p_run = run_cli("run", target)
    assert p_run.returncode == 0, f"run failed:\n{p_run.stdout}\n{p_run.stderr}"
    rt = extract_runtime_section(p_run.stdout)
    # Confirm enter -> leave -> enter -> leave executed and sequence 1..4 progressed
    assert rt.count("[Exec] Mapping 'enter'") == 2, rt
    assert rt.count("[Exec] Mapping 'leave'") == 2, rt
    for k in ("1", "2", "3", "4"):
        assert f"[Match] Case '{k}' matched!" in rt, rt


def test_double_entry_static_rejection():
    """Criterion 2: double_entry.topology is statically rejected by check, verify, and c."""
    target = "programs/token_block/double_entry.topology"

    p_check = run_cli("check", target)
    assert p_check.returncode == 1, f"expected check exit 1, got {p_check.returncode}"
    assert "Composition Error in 'schedule'" in p_check.stdout, p_check.stdout
    assert "expects source EmptySection * Token" in p_check.stdout, p_check.stdout
    assert "previous output was OccupiedSection" in p_check.stdout, p_check.stdout

    p_verify = run_cli("verify", target)
    assert p_verify.returncode == 1, f"expected verify exit 1, got {p_verify.returncode}"
    assert "Composition Error in 'schedule'" in p_verify.stdout, p_verify.stdout

    p_c = run_cli("c", target)
    assert p_c.returncode == 1, f"expected c exit 1, got {p_c.returncode}"
    assert p_c.stdout == ""
    assert "Composition Error in 'schedule'" in p_c.stderr, p_c.stderr


def test_invariant_break_runtime_halt():
    """Criterion 3 (Python side): invariant_break.topology passes check/verify but halts at run."""
    target = "programs/token_block/invariant_break.topology"

    p_check = run_cli("check", target)
    assert p_check.returncode == 0, f"expected check exit 0:\n{p_check.stdout}\n{p_check.stderr}"

    p_verify = run_cli("verify", target)
    assert p_verify.returncode == 0, f"expected verify exit 0:\n{p_verify.stdout}\n{p_verify.stderr}"

    p_run = run_cli("run", target)
    combined = p_run.stdout + p_run.stderr
    assert p_run.returncode != 0, f"expected non-zero exit, got 0\n{combined}"
    assert "[Invariant] Violation: occupied_trains < 2" in combined, combined


def test_c_generation_compilation_and_parity():
    """Criteria 1 & 3 (C side): normal matches Interpreter byte-for-byte; invariant_break halts in C."""
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        _skip("gcc not found in PATH; skipping token_block C compilation and parity tests")

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)

        # 1. normal.topology: C exit 0 and byte-for-byte stdout parity with Interpreter
        gen_norm = run_cli("c", "programs/token_block/normal.topology")
        assert gen_norm.returncode == 0, gen_norm.stderr
        assert gen_norm.stderr == ""
        bin_norm = compile_c(gcc_path, gen_norm.stdout, workdir, "normal")

        c_norm = subprocess.run([str(bin_norm)], capture_output=True, text=True, timeout=30)
        assert c_norm.returncode == 0, c_norm.stderr
        assert c_norm.stderr == ""

        py_norm = run_cli("run", "programs/token_block/normal.topology")
        assert py_norm.returncode == 0, py_norm.stderr
        py_rt = extract_runtime_section(py_norm.stdout)
        assert c_norm.stdout == py_rt, (
            f"normal.topology C vs Interpreter mismatch:\n--- PY ---\n{py_rt}\n--- C ---\n{c_norm.stdout}"
        )

        # 2. invariant_break.topology: C compiles cleanly and exits non-0 with [Invariant] Violation
        gen_brk = run_cli("c", "programs/token_block/invariant_break.topology")
        assert gen_brk.returncode == 0, gen_brk.stderr
        assert gen_brk.stderr == ""
        bin_brk = compile_c(gcc_path, gen_brk.stdout, workdir, "invariant_break")

        c_brk = subprocess.run([str(bin_brk)], capture_output=True, text=True, timeout=30)
        assert c_brk.returncode != 0, "expected non-zero exit for C invariant_break"
        assert "[Invariant] Violation: occupied_trains < 2" in c_brk.stderr, c_brk.stderr

    return len(c_norm.stdout)


def test_other_declared_invariants_non_vacuous():
    """Verify the other 3 declared invariants (empty_trains=0, token_count=1, monotonic(seq)) also fire."""
    base_src = (PROGRAM_DIR / "normal.topology").read_text(encoding="utf-8")
    variants = [
        (
            "break_empty",
            base_src.replace("empty_trains: Number = 0", "empty_trains: Number = 1", 1),
            "[Invariant] Violation: empty_trains = 0",
        ),
        (
            "break_token",
            base_src.replace("token_count: Number = 1", "token_count: Number = 2", 1),
            "[Invariant] Violation: token_count = 1",
        ),
        (
            "break_monotonic",
            base_src.replace('"2" -> { path { step_seq("3") } }', '"2" -> { path { step_seq("1") } }', 1),
            "[Invariant] Violation: monotonic(seq)",
        ),
    ]
    gcc_path = shutil.which("gcc")
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        for name, mutated, expected_msg in variants:
            assert mutated != base_src, f"mutation failed to apply for {name}"
            f = workdir / f"{name}.topology"
            f.write_text(mutated, encoding="utf-8")

            p_run = run_cli("run", str(f))
            assert p_run.returncode != 0, f"{name}: expected non-zero run exit"
            assert expected_msg in (p_run.stdout + p_run.stderr), (
                f"{name}: missing {expected_msg!r} in:\n{p_run.stdout}\n{p_run.stderr}"
            )

            if gcc_path is not None:
                p_c = run_cli("c", str(f))
                assert p_c.returncode == 0, f"{name}: c gen failed:\n{p_c.stderr}"
                bin_f = compile_c(gcc_path, p_c.stdout, workdir, name)
                p_bin = subprocess.run([str(bin_f)], capture_output=True, text=True, timeout=30)
                assert p_bin.returncode != 0, f"{name}: expected non-zero C exit"
                assert expected_msg in p_bin.stderr, f"{name}: missing {expected_msg!r} in:\n{p_bin.stderr}"

    return len(variants)


if __name__ == "__main__":
    test_parse_ir_and_zero_unresolved()
    test_normal_check_verify_and_run()
    test_double_entry_static_rejection()
    test_invariant_break_runtime_halt()
    n_vac = test_other_declared_invariants_non_vacuous()

    c_summary = ""
    try:
        n_bytes = test_c_generation_compilation_and_parity()
        c_summary = f"C parity OK ({n_bytes} bytes exact), C invariant_break halt OK"
    except _SkipTest as exc:
        c_summary = f"C SKIPPED ({exc})"

    print(
        f"token_block: parse/IR/unresolved(0/0/0) OK, normal check/verify/run OK, "
        f"double_entry static reject OK, invariant_break runtime halt OK, "
        f"non-vacuity {n_vac}/3 OK, {c_summary}"
    )
