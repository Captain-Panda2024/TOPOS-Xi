#!/usr/bin/env python3
"""examples17本の合否固定テスト（第0段、2026-12-21実測）。

期待値は現状の実測であり、理想ではない。失敗6本のうち多くは
意図的なエラー例（不正な合成・射影・崩壊を検証器が弾く）で、
01 Booleanと09 Torus->KleinBottleは2026-12-21に修正済みで成功。分類は examples/EXPECTED.md。
実行: python3 -m pytest tests/test_examples.py -q
pytest無しでも: python3 tests/test_examples.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ファイル名 -> check終了コード（0=成功, 1=失敗）
EXPECTED_CHECK = {
    "01_quantum_basic.topology": 0,
    "02_euler_check.topology": 1,
    "03_recursion.topology": 0,
    "04_scoping.topology": 0,
    "05_lambda.topology": 0,
    "06_match.topology": 0,
    "07_category_composition.topology": 1,
    "08_categorical_errors.topology": 1,
    "09_manifold_orientation.topology": 0,
    "10_product_spaces.topology": 1,
    "11_projections.topology": 1,
    "12_product_properties.topology": 1,
    "13_lexer_model.topology": 0,
    "14_real_lexer.topology": 0,
    "15_lexer_position.topology": 0,
    "16_bootstrap_lexer.topology": 0,
    "17_vocabulary_lexer.topology": 0,
}

# check失敗時のエラーメッセージに含まれるべき断片
EXPECTED_ERROR = {
    "02_euler_check.topology": "Topological Violation",
    "07_category_composition.topology": "invalid_comp",
    "08_categorical_errors.topology": "mismatch",
    "10_product_spaces.topology": "Topological Violation",
    "11_projections.topology": "invalid_projection",
    "12_product_properties.topology": "invalid_collapse",
}


def run_topos(command, filename):
    proc = subprocess.run(
        [sys.executable, "topos.py", command, f"examples/{filename}"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    return proc.returncode, proc.stdout + proc.stderr


def test_examples_check():
    for filename, expected in EXPECTED_CHECK.items():
        code, out = run_topos("check", filename)
        assert code == expected, f"{filename}: check={code}, expected {expected}\n{out}"
        fragment = EXPECTED_ERROR.get(filename)
        if fragment:
            assert fragment in out, f"{filename}: error fragment {fragment!r} not in output\n{out}"


def test_examples_run():
    for filename, expected in EXPECTED_CHECK.items():
        if expected == 0:
            code, out = run_topos("run", filename)
            assert code == 0, f"{filename}: run={code}\n{out}"


if __name__ == "__main__":
    test_examples_check()
    print("check: 17/17 as expected")
    test_examples_run()
    print("run: 11/11 exit 0")
