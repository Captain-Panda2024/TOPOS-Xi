#!/usr/bin/env python3
"""Stage 4 acceptance tests: IR -> C99 transpiler, runtime, and `topos.py c`.

Criteria (STAGE4_AGY_SPEC.md):
1. All 11 runnable examples (01, 03, 04, 05, 06, 09, 13, 14, 15, 16, 17):
   `topos.py c` generates C99 -> `gcc -std=c99` compiles -> executable exits 0
   -> stdout matches live `topos.py run` runtime section under §5 canonicalization
   and internal consistency checks (for 04 and 06).
2. All 6 semantically invalid examples (02, 07, 08, 10, 11, 12):
   `topos.py c` exits 1 with empty stdout and non-empty stderr.
3. Lex/parse errors and missing files also exit 1 with empty stdout and stderr message.
4. When `gcc` is unavailable, compile/exec tests are explicitly marked skipped
   (never silently passed).

Run: python3 tests/test_c_stage4.py  (or pytest)
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "src" / "runtime"
sys.path.insert(0, str(ROOT))

from src.codegen import ir_to_c  # noqa: E402
from src.ir import ast_to_ir  # noqa: E402
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402

PASSING_EXAMPLES = [
    "01_quantum_basic.topology",
    "03_recursion.topology",
    "04_scoping.topology",
    "05_lambda.topology",
    "06_match.topology",
    "09_manifold_orientation.topology",
    "13_lexer_model.topology",
    "14_real_lexer.topology",
    "15_lexer_position.topology",
    "16_bootstrap_lexer.topology",
    "17_vocabulary_lexer.topology",
]

FAILING_EXAMPLES = [
    "02_euler_check.topology",
    "07_category_composition.topology",
    "08_categorical_errors.topology",
    "10_product_spaces.topology",
    "11_projections.topology",
    "12_product_properties.topology",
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


def canon(text: str) -> str:
    """Canonicalize quantum measurement outcomes (0/1) per STAGE4_AGY_SPEC §5."""
    text = re.sub(r"\(out: [01]\)", "(out: <M>)", text)
    text = re.sub(
        r"\[Match\] Case '[01]' matched!",
        "[Match] Case '<M>' matched!",
        text,
    )
    return text


def canon_06(text: str) -> str:
    """Canonicalize 06_match branch names (step_a/step_b -> step_X) on top of canon()."""
    return re.sub(r"step_[ab]", "step_X", canon(text))


def extract_runtime_section(full_stdout: str) -> str:
    idx = full_stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker not found in output:\n{full_stdout}"
    return full_stdout[idx:]


def check_04_consistency(raw_trace: str, label: str) -> str:
    m_meas = re.search(r"-> Step: Measurement \(out: ([01])\)", raw_trace)
    assert m_meas, f"{label}: missing Measurement outcome in:\n{raw_trace}"
    d = m_meas.group(1)
    assert f"-> Step: end (out: {d})" in raw_trace, (
        f"{label}: end step does not match Measurement={d}:\n{raw_trace}"
    )
    assert f"-> Step: sub_task (out: {d})" in raw_trace, (
        f"{label}: sub_task step does not match Measurement={d}:\n{raw_trace}"
    )
    return d


def check_06_consistency(raw_trace: str, label: str) -> str:
    has_0 = "[Match] Case '0' matched!" in raw_trace
    has_1 = "[Match] Case '1' matched!" in raw_trace
    assert has_0 ^ has_1, f"{label}: expected exactly one of Case '0'/'1':\n{raw_trace}"
    if has_0:
        assert "[Exec] Mapping 'step_a'" in raw_trace, f"{label}: missing step_a:\n{raw_trace}"
        assert "[Exec] Mapping 'step_b'" not in raw_trace, f"{label}: unexpected step_b:\n{raw_trace}"
        assert "-> Step: Measurement (out: None)" in raw_trace, f"{label}: missing step_a body:\n{raw_trace}"
        assert "-> Step: step_a (out: None)" in raw_trace, f"{label}: missing step_a step:\n{raw_trace}"
        return "0"
    assert "[Exec] Mapping 'step_b'" in raw_trace, f"{label}: missing step_b:\n{raw_trace}"
    assert "[Exec] Mapping 'step_a'" not in raw_trace, f"{label}: unexpected step_a:\n{raw_trace}"
    assert "-> Step: init (out: None)" in raw_trace, f"{label}: missing step_b body:\n{raw_trace}"
    assert "-> Step: step_b (out: None)" in raw_trace, f"{label}: missing step_b step:\n{raw_trace}"
    return "1"


def run_cli(command: str, target: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "topos.py", command, target],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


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


def test_codegen_ir_only_api():
    """ir_to_c accepts Stage 3 IRProgram directly without AST/SemanticAnalyzer."""
    src = (ROOT / "examples/13_lexer_model.topology").read_text(encoding="utf-8")
    ir = ast_to_ir(Parser(Lexer(src).tokenize()).parse_program())
    c_code = ir_to_c(ir)
    assert '#include "topos_runtime.h"' in c_code
    assert "int main(void)" in c_code


def test_c_command_rejects_invalid_examples():
    """All 6 semantically invalid examples exit 1 with empty stdout."""
    rejected = 0
    for fn in FAILING_EXAMPLES:
        proc = run_cli("c", f"examples/{fn}")
        assert proc.returncode == 1, f"{fn}: expected exit 1, got {proc.returncode}"
        assert proc.stdout == "", f"{fn}: expected empty stdout, got:\n{proc.stdout}"
        assert proc.stderr.strip() != "", f"{fn}: expected error on stderr"
        rejected += 1
    assert rejected == 6
    return rejected


def test_c_command_rejects_syntax_and_missing_files():
    """Lex/parse errors and missing files exit 1 with empty stdout and stderr message."""
    proc_missing = run_cli("c", "examples/does_not_exist.topology")
    assert proc_missing.returncode == 1
    assert proc_missing.stdout == ""
    assert proc_missing.stderr.strip() != ""

    with tempfile.TemporaryDirectory() as tmp:
        bad_lex = Path(tmp) / "bad_lex.topology"
        bad_lex.write_text("space S { @@@ }\n", encoding="utf-8")
        p_lex = run_cli("c", str(bad_lex))
        assert p_lex.returncode == 1
        assert p_lex.stdout == ""
        assert "Syntax Error" in p_lex.stderr

        bad_parse = Path(tmp) / "bad_parse.topology"
        bad_parse.write_text("space S { mapping main( { path { init } } }\n", encoding="utf-8")
        p_parse = run_cli("c", str(bad_parse))
        assert p_parse.returncode == 1
        assert p_parse.stdout == ""
        assert "Syntax Error" in p_parse.stderr


def test_c_generate_compile_and_match_passing_examples():
    """All 11 runnable examples generate C, compile with gcc -std=c99, and match Interpreter."""
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        _skip("gcc not found in PATH; skipping C compilation and execution tests")

    generated = 0
    compiled = 0
    matched = 0

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        for fn in PASSING_EXAMPLES:
            gen_proc = run_cli("c", f"examples/{fn}")
            assert gen_proc.returncode == 0, f"{fn}: `topos.py c` failed:\n{gen_proc.stderr}"
            assert gen_proc.stderr == "", f"{fn}: unexpected stderr on `topos.py c`:\n{gen_proc.stderr}"
            assert '#include "topos_runtime.h"' in gen_proc.stdout
            generated += 1

            bin_file = compile_c(gcc_path, gen_proc.stdout, workdir, Path(fn).stem)
            compiled += 1

            if fn == "06_match.topology":
                # Observe both '0' (step_a -> Measurement) and '1' (step_b -> init)
                # dynamically on both Interpreter and C, checking internal consistency
                # on every run and matching same-outcome traces + canon_06.
                py_by_outcome = {}
                c_by_outcome = {}
                for _ in range(40):
                    if len(py_by_outcome) < 2:
                        p_py = run_cli("run", f"examples/{fn}")
                        assert p_py.returncode == 0, p_py.stderr
                        py_rt = extract_runtime_section(p_py.stdout)
                        d_py = check_06_consistency(py_rt, f"{fn} (Interpreter)")
                        py_by_outcome.setdefault(d_py, py_rt)
                    if len(c_by_outcome) < 2:
                        p_c = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
                        assert p_c.returncode == 0, p_c.stderr
                        d_c = check_06_consistency(p_c.stdout, f"{fn} (C)")
                        c_by_outcome.setdefault(d_c, p_c.stdout)
                    if len(py_by_outcome) == 2 and len(c_by_outcome) == 2:
                        break

                common = sorted(set(py_by_outcome) & set(c_by_outcome))
                assert common, f"{fn}: failed to observe matching measurement outcome"
                for outcome in common:
                    assert canon_06(c_by_outcome[outcome]) == canon_06(py_by_outcome[outcome]), (
                        f"{fn} (outcome {outcome}) canon_06 mismatch:\n"
                        f"--- PY ---\n{py_by_outcome[outcome]}\n--- C ---\n{c_by_outcome[outcome]}"
                    )
                    assert c_by_outcome[outcome] == py_by_outcome[outcome], (
                        f"{fn} (outcome {outcome}) exact mismatch:\n"
                        f"--- PY ---\n{py_by_outcome[outcome]}\n--- C ---\n{c_by_outcome[outcome]}"
                    )
                matched += 1
            else:
                p_c = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
                assert p_c.returncode == 0, f"{fn}: C binary exited {p_c.returncode}:\n{p_c.stderr}"
                p_py = run_cli("run", f"examples/{fn}")
                assert p_py.returncode == 0, f"{fn}: `topos.py run` failed:\n{p_py.stderr}"
                py_rt = extract_runtime_section(p_py.stdout)
                c_rt = p_c.stdout

                if fn == "04_scoping.topology":
                    check_04_consistency(py_rt, f"{fn} (Interpreter)")
                    check_04_consistency(c_rt, f"{fn} (C)")
                    assert canon(c_rt) == canon(py_rt), (
                        f"{fn}: canonical output mismatch:\n"
                        f"--- PY ---\n{canon(py_rt)}\n--- C ---\n{canon(c_rt)}"
                    )
                else:
                    assert canon(c_rt) == canon(py_rt), (
                        f"{fn}: canonical output mismatch:\n"
                        f"--- PY ---\n{canon(py_rt)}\n--- C ---\n{canon(c_rt)}"
                    )
                    assert c_rt == py_rt, (
                        f"{fn}: exact output mismatch:\n"
                        f"--- PY ---\n{py_rt}\n--- C ---\n{c_rt}"
                    )
                matched += 1

    assert generated == 11 and compiled == 11 and matched == 11
    return generated, compiled, matched


def test_recursion_depth_limit_in_c():
    """Depth > 10 prints RuntimeError to stderr and exits 1."""
    gcc_path = shutil.which("gcc")
    if gcc_path is None:
        _skip("gcc not found in PATH; skipping recursion depth test")

    src = """\
space DeepRec {
    mapping loop() {
        path { loop }
    }
    mapping main() {
        path { loop }
    }
}
"""
    ir = ast_to_ir(Parser(Lexer(src).tokenize()).parse_program())
    c_code = ir_to_c(ir)
    with tempfile.TemporaryDirectory() as tmp:
        bin_file = compile_c(gcc_path, c_code, Path(tmp), "deep_rec")
        proc = subprocess.run([str(bin_file)], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 1, f"expected exit 1, got {proc.returncode}"
        assert "RuntimeError: Recursion depth exceeded: 11" in proc.stderr, proc.stderr


if __name__ == "__main__":
    test_codegen_ir_only_api()
    n_rej = test_c_command_rejects_invalid_examples()
    test_c_command_rejects_syntax_and_missing_files()

    compile_summary = ""
    try:
        n_gen, n_comp, n_match = test_c_generate_compile_and_match_passing_examples()
        test_recursion_depth_limit_in_c()
        compile_summary = (
            f"generated {n_gen}/11, compiled {n_comp}/11, matched {n_match}/11, "
            f"recursion depth guard OK"
        )
    except _SkipTest as exc:
        compile_summary = f"SKIPPED ({exc})"

    print(
        f"stage4: {compile_summary}; "
        f"rejected invalid {n_rej}/6, syntax/missing error checks OK"
    )
