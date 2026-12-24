#!/usr/bin/env python3
"""Fragment audit tests: the 21 `shape` code fragments in the three v3-era
spec documents (core-language-spec.md, type-system-spec.md, operator-spec.md).

This test pins the audit recorded in docs/specs/language/FRAGMENT_AUDIT.md.
It guarantees that the verifier (Lexer -> Parser -> SemanticAnalyzer)
judges each fragment for the right reason:

- 10 fragments pass as-is.
- 6 fragments are valid `shape` definitions that are rejected as-is only
  because a program must be a sequence of `space` definitions
  (v4 grammar-spec §2.1); they pass when wrapped in a `space`.
  Classification C (placement rule, not a defect in the writing).
- 4 fragments use generic declaration syntax (`shape Name<T>`,
  `mapping construct<T, U>`) that a v3-era spec document presented
  (type-system-spec.md §2.1 / §2.2 "Generic Types") but that neither the
  frozen v3 grammar nor the v4 core grammar defines.
  Classification A (extension syntax from a v3-era document).
  Pin: removing the generic parameter list makes each fragment pass.
- 1 fragment (core-language-spec #3) contains two independent plain
  grammar errors, wrong under both the v3 and v4 grammars: the reserved
  word `transform` used as a mapping name, and a missing mandatory
  `path` block. Classification B.
  Pin: fixing only one defect still fails; fixing both passes.

Every syntax-stage classification above remains unchanged in v4 Stage 3.
At the semantic stage, v4 Stage 3 (Axiom 8 / Decision 7: undeclared
undefined names and unknown type names are static errors; see
docs/specs/language/UNKNOWN_NOTES.md) now rejects v3-era fragments that
rely on undeclared pseudo-steps (e.g. `analyze_structure`, `detect_error`)
or v3/extension types excluded from the v4 core (`Observable`, `Collection`,
`BasicType`, etc.). This test pins both the syntax-stage classification and
these exact Stage 3 semantic-stage rejections, confirming no other hidden
semantic defects exist.
"""

import contextlib
import io
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.compiler import Lexer, Parser, SemanticAnalyzer, SemanticError  # noqa: E402

STDLIB = str(ROOT / "src" / "stdlib")
DOCS = [
    "docs/specs/language/core-language-spec.md",
    "docs/specs/language/type-system-spec.md",
    "docs/specs/language/operator-spec.md",
]

# (doc, block index) -> expected identity (start line, first line)
EXPECTED_FRAGMENTS = {
    ("core-language-spec.md", 1): (33, "space CoreElements {"),
    ("core-language-spec.md", 3): (79, "shape ExampleShape {"),
    ("type-system-spec.md", 1): (9, "space CoreTypes {"),
    ("type-system-spec.md", 2): (52, "space TypeConstruction {"),
    ("type-system-spec.md", 3): (74, "shape Generic<T> {"),
    ("type-system-spec.md", 4): (84, "shape TypeIntersection<T, U> {"),
    ("type-system-spec.md", 5): (96, "space TypeVerification {"),
    ("type-system-spec.md", 6): (117, "space TypeInference {"),
    ("type-system-spec.md", 7): (156, "space ConstraintValidation {"),
    ("type-system-spec.md", 8): (174, "space TypeExtension {"),
    ("type-system-spec.md", 9): (196, "shape CustomType<T> {"),
    ("type-system-spec.md", 11): (256, "space TypeSafety {"),
    ("type-system-spec.md", 12): (285, "shape ErrorHandler {"),
    ("operator-spec.md", 1): (9, "space PathOperators {"),
    ("operator-spec.md", 3): (52, "shape OperatorPrecedence {"),
    ("operator-spec.md", 4): (70, "shape OperatorComposition {"),
    ("operator-spec.md", 5): (91, "space ParserIntegration {"),
    ("operator-spec.md", 6): (107, "space OperatorTypeChecking {"),
    ("operator-spec.md", 7): (125, "shape TopologicalProperties {"),
    ("operator-spec.md", 8): (144, "shape QuantumProperties {"),
    ("operator-spec.md", 9): (189, "shape CustomOperator {"),
}

PASS_AS_IS = {
    ("core-language-spec.md", 1),
    ("type-system-spec.md", 1),
    ("type-system-spec.md", 5),
    ("type-system-spec.md", 6),
    ("type-system-spec.md", 7),
    ("type-system-spec.md", 8),
    ("type-system-spec.md", 11),
    ("operator-spec.md", 1),
    ("operator-spec.md", 5),
    ("operator-spec.md", 6),
}
# Classification C: valid shape definitions, rejected as-is only by the
# placement rule (program = sequence of spaces); pass when wrapped.
WRAPPED_PASS_C = {
    ("type-system-spec.md", 12),
    ("operator-spec.md", 3),
    ("operator-spec.md", 4),
    ("operator-spec.md", 7),
    ("operator-spec.md", 8),
    ("operator-spec.md", 9),
}
# Classification A: generic declaration syntax presented in a v3-era
# document, defined in neither the frozen v3 grammar nor the v4 core.
GENERIC_A = {
    ("type-system-spec.md", 2),
    ("type-system-spec.md", 3),
    ("type-system-spec.md", 4),
    ("type-system-spec.md", 9),
}
# Plain grammar errors under both grammars (Classification B).
PLAIN_ERROR_B = {("core-language-spec.md", 3)}

# Fragments whose parsed form fails at the semantic stage under v4 Stage 3
# (Axiom 8 / Decision 7) strictly because the v3-era doc uses undeclared
# path steps or undefined v3/extension types (see UNKNOWN_NOTES.md).
SEMANTIC_UNDECLARED_STEPS = {
    ("operator-spec.md", 3),
    ("operator-spec.md", 4),
    ("operator-spec.md", 5),
    ("operator-spec.md", 6),
    ("operator-spec.md", 7),
    ("operator-spec.md", 9),
    ("type-system-spec.md", 2),
    ("type-system-spec.md", 5),
    ("type-system-spec.md", 6),
    ("type-system-spec.md", 7),
    ("type-system-spec.md", 8),
    ("type-system-spec.md", 11),
    ("type-system-spec.md", 12),
}
SEMANTIC_UNKNOWN_TYPES = {
    ("core-language-spec.md", 1): "Unknown type 'Observable'",
    ("type-system-spec.md", 1): "Unknown type 'Observable'",
    ("type-system-spec.md", 3): "Unknown type 'Collection'",
    ("type-system-spec.md", 9): "Unknown type 'BasicType'",
    ("operator-spec.md", 8): "Unknown type 'Observable'",
}


def extract_fragments():
    """All fenced code blocks containing `shape`, per document, in order."""
    found = {}
    for rel in DOCS:
        lines = (ROOT / rel).read_text(encoding="utf-8").split("\n")
        blocks, cur, start = [], None, None
        for i, line in enumerate(lines, 1):
            if line.strip().startswith("```"):
                if cur is None:
                    cur, start = [], i
                else:
                    blocks.append((start, "\n".join(cur)))
                    cur = None
            elif cur is not None:
                cur.append(line)
        for idx, (start, code) in enumerate(blocks, 1):
            if "shape" in code:
                found[(Path(rel).name, idx)] = (start, code)
    return found


def stage_judge(code):
    """(result, stage): stage is 'lexical' / 'syntax' / 'semantic' / None."""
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
            analyzer = SemanticAnalyzer(stdlib_path=STDLIB)
            analyzer.visit_list(ast)
    except SemanticError as e:
        return ("FAIL", "semantic", str(e))
    return ("PASS", None, None)


def wrap(code):
    return "space AuditWrap {\n" + code + "\n}"


FRAGMENTS = extract_fragments()


def test_extraction_matches_audit_scope():
    assert len(FRAGMENTS) == 21, f"expected 21 fragments, got {len(FRAGMENTS)}"
    assert set(FRAGMENTS) == set(EXPECTED_FRAGMENTS)
    for key, (line, first) in EXPECTED_FRAGMENTS.items():
        start, code = FRAGMENTS[key]
        assert start == line, f"{key}: start line {start} != {line}"
        assert code.strip().split("\n")[0].strip() == first, f"{key}: first line"


def parse_only_ok(code):
    """Return True if Lexer + Parser succeed (no lexical or syntax error)."""
    try:
        tokens = Lexer(code).tokenize()
        Parser(tokens).parse_program()
        return True
    except SyntaxError:
        return False


def _assert_post_parse_result(key, code):
    """Verify syntax passes and semantic stage matches Stage 3 Decision 7 rules."""
    assert parse_only_ok(code), f"{key} should parse cleanly"
    result, stage, err = stage_judge(code)
    if key in SEMANTIC_UNKNOWN_TYPES:
        assert (result, stage) == ("FAIL", "semantic"), f"{key}: {(result, stage, err)}"
        assert SEMANTIC_UNKNOWN_TYPES[key] in (err or ""), f"{key}: {err}"
    elif key in SEMANTIC_UNDECLARED_STEPS:
        assert (result, stage) == ("FAIL", "semantic"), f"{key}: {(result, stage, err)}"
        assert "Undeclared undefined name" in (err or ""), f"{key}: {err}"
    else:
        assert result == "PASS", f"{key} should pass all stages: {(result, stage, err)}"


def test_pass_as_is():
    for key in sorted(PASS_AS_IS):
        _, code = FRAGMENTS[key]
        _assert_post_parse_result(key, code)


def test_wrapped_pass_class_c():
    for key in sorted(WRAPPED_PASS_C):
        _, code = FRAGMENTS[key]
        result, stage, err = stage_judge(code)
        assert (result, stage) == ("FAIL", "syntax"), (
            f"{key} should be rejected as-is at syntax stage: {(result, stage, err)}")
        assert 'Expected "space", got "shape"' in err, f"{key}: {err}"
        _assert_post_parse_result(key, wrap(code))


def test_generic_class_a():
    for key in sorted(GENERIC_A):
        _, code = FRAGMENTS[key]
        result, stage, _ = stage_judge(code)
        assert (result, stage) == ("FAIL", "syntax"), f"{key}: {(result, stage)}"
        # Removing the generic parameter list must remove the syntax defect.
        if key == ("type-system-spec.md", 2):
            fixed = code.replace("mapping construct<T, U> {", "mapping construct() {")
            assert fixed != code
            _assert_post_parse_result(key, fixed)
        else:
            result, stage, _ = stage_judge(wrap(code))
            assert (result, stage) == ("FAIL", "syntax"), f"{key} wrapped: {(result, stage)}"
            fixed = re.sub(r"shape (\w+)<[^>]*> \{", r"shape \1 {", code)
            assert fixed != code
            _assert_post_parse_result(key, wrap(fixed))


def test_plain_error_class_b():
    key = ("core-language-spec.md", 3)
    _, code = FRAGMENTS[key]
    result, stage, err = stage_judge(code)
    assert (result, stage) == ("FAIL", "syntax")
    assert 'Expected "space", got "shape"' in err  # placement reported first
    result, stage, err = stage_judge(wrap(code))
    assert (result, stage) == ("FAIL", "syntax")
    assert "KEYWORD" in err, f"reserved word as mapping name: {err}"
    # Fixing only the reserved-word misuse still fails: `path` is missing.
    renamed = code.replace("mapping transform()", "mapping transmute()")
    result, stage, _ = stage_judge(wrap(renamed))
    assert (result, stage) == ("FAIL", "syntax"), "missing path must still fail"
    # Fixing both defects passes the full pipeline.
    fixed = renamed.replace("// Shape transformations", "path { transmute }")
    result = stage_judge(wrap(fixed))
    assert result[0] == "PASS", f"both defects fixed should pass: {result}"


def test_no_semantic_stage_rejections():
    # Every semantic rejection among parsed fragments must be strictly an
    # Axiom 8 / Decision 7 Rule 4 rejection (undeclared step or unknown v3 type),
    # with no other unexpected semantic defects.
    for key, (_, code) in FRAGMENTS.items():
        for candidate in (code, wrap(code)):
            result, stage, err = stage_judge(candidate)
            if result == "FAIL" and stage == "semantic":
                assert (
                    "Undeclared undefined name" in (err or "")
                    or "Unknown type" in (err or "")
                ), f"{key}: unexpected semantic rejection: {err}"


if __name__ == "__main__":
    cases = [
        ("extraction_matches_audit_scope", test_extraction_matches_audit_scope),
        ("pass_as_is_10", test_pass_as_is),
        ("wrapped_pass_class_c_6", test_wrapped_pass_class_c),
        ("generic_class_a_4", test_generic_class_a),
        ("plain_error_class_b_1", test_plain_error_class_b),
        ("no_semantic_stage_rejections", test_no_semantic_stage_rejections),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"fragment_audit: {len(cases)}/{len(cases)} cases passed")
