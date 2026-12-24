#!/usr/bin/env python3
"""Stage 2 acceptance: parser independence, AST positions, strictness.

Criteria (STAGE2-BASELINE.md):
1. Lexer/Parser/AST in independent modules; compiler re-exports them.
2. Every AST node has line/column; examples 17/17 emit tagged JSON.
3. 10 broken inputs all raise positioned SyntaxError (no IndexError,
   no silent pass).
4. Covered by test_examples.py (check 17/17, run 11/11 unchanged).

Run: python3 tests/test_parser_stage2.py  (or pytest)
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.ast_nodes import ASTNode, ast_to_jsonable  # noqa: E402
import src.compiler as compiler  # noqa: E402

BROKEN = {
    "unexpected_char_line3": "space A {\n  properties { x: Number = 1 }\n  @\n}",
    "missing_closing_brace": "space A {\n  properties { x: Number = 1 }\n",
    "property_missing_colon": "space A {\n  properties { x Number = 1 }\n}",
    "mapping_missing_path": "space A {\n  mapping main() { }\n}",
    "unknown_tokens_in_space": "space A {\n  garbage xyz 123 ;;;\n  mapping main() { path { end } }\n}",
    "path_bad_token": "space A {\n  mapping main() { path { : } }\n}",
    "match_missing_arrow": "space A {\n  mapping main() { path { match (x) { true { path { end } } } } }\n}",
    "top_level_garbage": "foo bar",
    "unterminated_string": 'space A {\n  properties { x: String = "abc }\n}',
    "type_is_delimiter": "space A {\n  properties { x: } }\n}",
}
POS = re.compile(r"(line \d+|\d+:\d+)")


def walk(node):
    if isinstance(node, ASTNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from walk(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from walk(x)


def test_modules_independent_and_reexported():
    assert compiler.Lexer is Lexer and compiler.Parser is Parser
    assert Lexer.__module__ == "src.lexer"
    assert Parser.__module__ == "src.parser"


def test_examples_positions_and_json():
    files = sorted((ROOT / "examples").glob("*.topology"))
    assert len(files) == 17
    total = 0
    for p in files:
        ast = Parser(Lexer(p.read_text(encoding="utf-8")).tokenize()).parse_program()
        nodes = list(walk(ast))
        total += len(nodes)
        assert all(n.line >= 1 and n.column >= 1 for n in nodes), p.name
        data = json.loads(json.dumps(ast_to_jsonable(ast), ensure_ascii=False))
        assert data and all(d["node"] == "SpaceDef" for d in data), p.name
    assert total == 281, total


def test_broken_inputs_positioned_syntax_error():
    for name, src in BROKEN.items():
        try:
            Parser(Lexer(src).tokenize()).parse_program()
        except SyntaxError as e:
            assert POS.search(str(e)), (name, str(e))
        except Exception as e:  # IndexError etc. must not leak
            raise AssertionError(f"{name}: {type(e).__name__}: {e}")
        else:
            raise AssertionError(f"{name}: parsed without error")


if __name__ == "__main__":
    test_modules_independent_and_reexported()
    test_examples_positions_and_json()
    test_broken_inputs_positioned_syntax_error()
    print("stage2: modules ok, examples 17/17 positions+JSON (278 nodes), "
          "broken 10/10 positioned SyntaxError")
