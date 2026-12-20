#!/usr/bin/env python3
"""grammar-spec v3.1（言語核凍結）が examples 17本を説明できることの機械確認（第1段）。

examples からキーワード・構文要素・組み込みステップ名を抽出し、
仕様書に全て現れることを検証する。仕様にない構文が examples に
残っていないこと（差分ゼロ）の物差し。
実行: python3 -m pytest tests/test_grammar_coverage.py -q
pytest無しでも: python3 tests/test_grammar_coverage.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from compiler import Lexer, Parser, TokenType  # noqa: E402

SPEC = (ROOT / "docs/specs/language/grammar-spec.md").read_text(encoding="utf-8")
EXAMPLES = sorted((ROOT / "examples").glob("*.topology"))

# 構文要素 -> 仕様書に現れるべき文字列
CONSTRUCTS = {
    "space_definition": "space_definition",
    "properties_block": "properties_block",
    "mapping_definition": "mapping_definition",
    "path_block": "path_block",
    "lambda_mapping": "lambda_mapping",
    "match_expression": "match_expression",
    "product_type": "積型",
    "parameterized_type": "パラメータ付き型",
    "mapping_signature": "型注釈",
    "call_in_properties": "properties 内の関数呼び出し",
    "nested_call": "入れ子呼び出し",
    "wildcard_case": "ワイルドカード",
}


def collect():
    """examples 全体から使用要素を抽出する。"""
    used_keywords = set()
    used = set()
    step_names = set()
    type_names = set()

    def walk_path(path):
        for step in path:
            name = type(step).__name__
            if name == "LambdaMapping":
                used.add("lambda_mapping")
                walk_path(step.path)
            elif name == "MatchExpr":
                used.add("match_expression")
                for case in step.cases:
                    if case.value == "_":
                        used.add("wildcard_case")
                    walk_path(case.path)
            elif name == "MappingCall":
                step_names.add(step.name)
                for arg in step.args:
                    if type(arg).__name__ == "MappingCall":
                        used.add("nested_call")
                        step_names.add(arg.name)
            elif isinstance(step, str):
                step_names.add(step)

    def walk_type(t):
        if t is None:
            return
        if t.name == "*":
            used.add("product_type")
        elif t.params:
            used.add("parameterized_type")
            type_names.add(t.name)
        else:
            type_names.add(t.name)
        for p in t.params or []:
            walk_type(p)

    for path in EXAMPLES:
        source = path.read_text(encoding="utf-8")
        tokens = Lexer(source).tokenize()
        for tok in tokens:
            if tok.type == TokenType.KEYWORD:
                used_keywords.add(tok.value)
        ast = Parser(tokens).parse_program()
        for space in ast:
            used.add("space_definition")
            if space.properties:
                used.add("properties_block")
            for prop in space.properties:
                walk_type(prop.type)
                if type(prop.default).__name__ == "MappingCall":
                    used.add("call_in_properties")
            for member in space.members:
                used.add("mapping_definition")
                used.add("path_block")
                if member.source or member.target:
                    used.add("mapping_signature")
                walk_type(member.source)
                walk_type(member.target)
                for param in member.params:
                    walk_type(param.type)
                for prop in member.properties:
                    walk_type(prop.type)
                    if type(prop.default).__name__ == "MappingCall":
                        used.add("call_in_properties")
                walk_path(member.path)
    return used_keywords, used, step_names, type_names


def test_examples_count():
    assert len(EXAMPLES) == 17, f"examples={len(EXAMPLES)}"


def test_keywords_in_spec():
    used_keywords, _, _, _ = collect()
    for kw in sorted(used_keywords):
        assert f"'{kw}'" in SPEC or f"`{kw}`" in SPEC, f"keyword {kw!r} not in spec"


def test_constructs_in_spec():
    _, used, _, _ = collect()
    for construct in sorted(used):
        marker = CONSTRUCTS[construct]
        assert marker in SPEC, f"construct {construct} ({marker}) not in spec"


def test_step_and_type_names_in_spec():
    """examples のステップ名・型名が仕様か stdlib に根拠を持つこと。

    未定義ステップ名（end 等）は仕様 §7 の残件として明記されていること。
    """
    _, _, step_names, type_names = collect()
    stdlib = ""
    for htf in (ROOT / "src/stdlib").glob("*.htf"):
        stdlib += htf.read_text(encoding="utf-8")
    defined_mappings = set()
    for path in EXAMPLES:
        text = path.read_text(encoding="utf-8")
        defined_mappings |= set(re.findall(r"mapping\s+(\w+)", text))
        defined_mappings |= set(re.findall(r"space\s+(\w+)", text))
        # property / parameter names are variable definitions
        defined_mappings |= set(re.findall(r"^\s*(\w+)\s*:", text, re.M))
        defined_mappings |= set(re.findall(r"\((\w+)\s*:", text))
    for name in sorted(step_names | type_names):
        grounded = (
            name in SPEC
            or name in stdlib
            or name in defined_mappings
            or name in {"true", "false"}
        )
        assert grounded, f"{name!r} used in examples but grounded nowhere"


if __name__ == "__main__":
    test_examples_count()
    test_keywords_in_spec()
    test_constructs_in_spec()
    test_step_and_type_names_in_spec()
    kw, used, steps, types = collect()
    print(f"keywords: {sorted(kw)}")
    print(f"constructs: {sorted(used)}")
    print(f"step names: {sorted(steps)}")
    print(f"type names: {sorted(types)}")
    print("grammar coverage: OK (diff zero)")
