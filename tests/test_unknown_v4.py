#!/usr/bin/env python3
"""v4 Stage 3 acceptance tests: `unknown` declarations, pass-through, visibility, and undeclared errors.

Covers UNKNOWN_SPEC.md rules 1-5 and Axioms 8 / Decision 7:
1. `unknown <name>` declaration syntax (space & shape members, qualified_name,
   positions, JSON) and syntax rejection for invalid placements.
2. Declared unknown pass-through semantics:
   - runtime value `cv` passes through unchanged (primitives, tokens, pairs, None)
   - static type cursor is preserved unchanged (proven both positively via valid
     composition and negatively via Morphism Error / Composition Error across an
     unknown step)
   - local display name invariance in runtime traces
3. Visibility across check / ir / verify:
   - declared unknowns (including unused declarations) and all usage sites are
     enumerated as unresolved with full qualified name and exact line/column
   - all 17 existing examples have 0 false-positive unresolved items in IR
4. Undeclared undefined names are static errors in check, verify, and c:
   - bare step, call name, call argument, match target, property default,
     invariant operand/monotonic target, and all type positions (property,
     parameter, source/target, parameterized type, product type, lambda param,
     and using an `unknown` as a type)
5. Name collisions involving `unknown` are static errors in check, verify, and c:
   - unknown vs property / mapping / shape / unknown / parameter / local property /
     nested mapping / lambda parameter; coexistence across distinct containers OK
6. External reference to declared unknown via full qualified name:
   - cross-space, parent<->child shape, sibling shape, nested mapping -> full
     qualified name works; unqualified or partial name is a static error
7. C99 generation, gcc -std=c99 -Wall -Wextra -pedantic compilation, byte-for-byte
   runtime trace parity with Python Interpreter, and C rejection of undeclared names.
8. `init` and `end` built-in vocabulary verification.

Run: python3 tests/test_unknown_v4.py  (or pytest)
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

from src.ast_nodes import ASTNode, UnknownDecl, ast_to_jsonable  # noqa: E402
from src.compiler import SemanticAnalyzer  # noqa: E402
from src.ir import (  # noqa: E402
    IRNode,
    IRProgram,
    IRUnknown,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer, TokenType  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.verify import verify_ir  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")
STDLIB = str(ROOT / "src" / "stdlib")


def _run_cli_on_source(
    command: str, source: str, workdir: Path, name: str = "case.topology"
) -> subprocess.CompletedProcess:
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


def _compile_and_run_c(
    gcc_path: str, c_source: str, workdir: Path, stem: str
) -> subprocess.CompletedProcess:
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


def _assert_static_error_all_layers(
    source: str, label: str, expected_fragment: str = ""
) -> None:
    """Assert source is statically rejected by check, verify, and c."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", source, wd, f"{label}.topology")
        assert p_check.returncode == 1, (
            f"{label}: check expected exit 1, got {p_check.returncode}\n"
            f"{p_check.stdout}\n{p_check.stderr}"
        )
        if expected_fragment:
            assert expected_fragment in (p_check.stdout + p_check.stderr), (
                f"{label}: expected {expected_fragment!r} in check output:\n"
                f"{p_check.stdout}\n{p_check.stderr}"
            )

        p_verify = _run_cli_on_source("verify", source, wd, f"{label}.topology")
        assert p_verify.returncode == 1, (
            f"{label}: verify expected exit 1, got {p_verify.returncode}\n"
            f"{p_verify.stdout}\n{p_verify.stderr}"
        )
        if expected_fragment:
            assert expected_fragment in (p_verify.stdout + p_verify.stderr), (
                f"{label}: expected {expected_fragment!r} in verify output:\n"
                f"{p_verify.stdout}\n{p_verify.stderr}"
            )

        p_c = _run_cli_on_source("c", source, wd, f"{label}.topology")
        assert p_c.returncode == 1, f"{label}: c expected exit 1, got {p_c.returncode}"
        assert p_c.stdout == "", f"{label}: c stdout must be empty on error:\n{p_c.stdout}"
        assert p_c.stderr.strip() != "", f"{label}: c stderr must be non-empty"


def _walk_ast(node):
    if isinstance(node, ASTNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from _walk_ast(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from _walk_ast(x)


def _walk_ir(node):
    if isinstance(node, IRProgram):
        for s in node.spaces:
            yield from _walk_ir(s)
    elif isinstance(node, IRNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from _walk_ir(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from _walk_ir(x)


def test_case1_unknown_syntax_ast_ir_and_invalid_placements():
    """Case 1: `unknown` keyword, AST/IR nodes, qualified names, JSON, and invalid placements."""
    toks = Lexer("unknown MistCreature").tokenize()
    assert [(t.type, t.value) for t in toks if t.type != TokenType.EOF] == [
        (TokenType.KEYWORD, "unknown"),
        (TokenType.IDENTIFIER, "MistCreature"),
    ]

    src = """\
space World {
    unknown OuterEntity
    shape Forest {
        unknown MistCreature
        mapping wander(x: String) {
            path {
                x -> MistCreature
            }
        }
    }
    mapping main() {
        path {
            OuterEntity -> World.Forest.wander("hero")
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    outer_u = [m for m in ast[0].members if isinstance(m, UnknownDecl)]
    assert len(outer_u) == 1
    assert outer_u[0].name == "OuterEntity"
    assert outer_u[0].qualified_name == "World.OuterEntity"
    assert outer_u[0].line == 2 and outer_u[0].column == 5
    assert all(n.line >= 1 and n.column >= 1 for n in _walk_ast(ast))
    json.dumps(ast_to_jsonable(ast), ensure_ascii=False)

    ir = ast_to_ir(ast)
    ir_unks = [n for n in _walk_ir(ir) if isinstance(n, IRUnknown)]
    assert {(u.name, u.qualified_name) for u in ir_unks} == {
        ("OuterEntity", "World.OuterEntity"),
        ("MistCreature", "World.Forest.MistCreature"),
    }
    assert all(n.line >= 1 and n.column >= 1 for n in _walk_ir(ir))
    ir_json = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
    assert ir_json["spaces"][0]["unknowns"][0]["node"] == "IRUnknown"
    assert ir_json["spaces"][0]["shapes"][0]["unknowns"][0]["qualified_name"] == "World.Forest.MistCreature"
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)

    bad_syntax = {
        "toplevel_unknown": "unknown Lone\nspace A { mapping main() { path { end } } }",
        "unknown_in_mapping": "space A { mapping main() { unknown Ghost path { end } } }",
        "unknown_in_properties": "space A { properties { unknown Ghost } mapping main() { path { end } } }",
        "dotted_unknown_name": "space A { unknown B.C mapping main() { path { end } } }",
        "keyword_as_unknown": "space A { unknown space mapping main() { path { end } } }",
        "missing_unknown_name": "space A { unknown }",
        "unknown_as_mapping_name": "space A { mapping unknown() { path { end } } }",
        "properties_after_unknown": "space A { unknown G properties { x: Number = 1 } }",
    }
    for name, bad_src in bad_syntax.items():
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as e:
            assert POS_RE.search(str(e)), (name, str(e))
        else:
            raise AssertionError(f"{name}: expected SyntaxError")


def test_case2_declared_unknown_passthrough_value_and_type_cursor():
    """Case 2: Declared unknown preserves runtime cv AND static type cursor."""
    src_ok = """\
space StateA {}
space StateB {}

space World {
    properties {
        seed: String = "ALPHA"
    }
    unknown MistCreature
    unknown DistantVoice

    mapping step_ab(): StateA -> StateB {
        path {
            init
        }
    }

    mapping typed_flow(): StateA -> StateB {
        path {
            MistCreature -> step_ab -> DistantVoice
        }
    }

    mapping carry(val: String) {
        path {
            val -> MistCreature -> token("TAG", val) -> DistantVoice
        }
    }

    mapping main() {
        path {
            typed_flow -> pair(seed, carry("OK")) -> MistCreature -> snd
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_ok, wd, "passthrough.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "[SUCCESS] Semantic Analysis Complete." in p_check.stdout

        p_verify = _run_cli_on_source("verify", src_ok, wd, "passthrough.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src_ok, wd, "passthrough.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        # Verify cv passed through MistCreature and DistantVoice unchanged
        assert "-> Step: val (out: OK)" in py_rt, py_rt
        assert "-> Step: MistCreature (out: OK)" in py_rt, py_rt
        assert "-> Step: token (out: TOKEN(TAG: OK))" in py_rt, py_rt
        assert "-> Step: DistantVoice (out: TOKEN(TAG: OK))" in py_rt, py_rt
        assert "-> Step: MistCreature (out: (ALPHA, TOKEN(TAG: OK)))" in py_rt, py_rt
        assert "-> Step: snd (out: TOKEN(TAG: OK))" in py_rt, py_rt

        gcc_path = shutil.which("gcc")
        assert gcc_path is not None
        p_c = _run_cli_on_source("c", src_ok, wd, "passthrough.topology")
        assert p_c.returncode == 0, p_c.stderr
        assert p_c.stderr == ""
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "passthrough")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Prove type cursor is PRESERVED (not erased to None):
    # StateA -> StateB with only `MistCreature` keeps cursor at StateA -> Morphism Error!
    src_bad_morphism = """\
space StateA {}
space StateB {}
space World {
    unknown MistCreature
    mapping bad(): StateA -> StateB {
        path {
            MistCreature
        }
    }
}
"""
    _assert_static_error_all_layers(src_bad_morphism, "unknown_preserves_cursor_morphism", "Morphism Error")

    # Composition Error across a declared unknown step: f: A->B, then MistCreature (stays B), then f (expects A)
    src_bad_comp = """\
space StateA {}
space StateB {}
space World {
    unknown MistCreature
    mapping f(): StateA -> StateB { path { init } }
    mapping bad(): StateA -> StateB {
        path {
            f -> MistCreature -> f
        }
    }
}
"""
    _assert_static_error_all_layers(src_bad_comp, "unknown_preserves_cursor_comp", "Composition Error")


def test_case3_visibility_in_check_ir_verify_with_qname_and_positions():
    """Case 3: Declared unknowns (used & unused) are always enumerated as unresolved with qname & line:col."""
    src = """\
space World {
    unknown UnusedPhantom
    shape Forest {
        unknown MistCreature
        mapping patrol(x: String) {
            path {
                x -> MistCreature
            }
        }
    }
    mapping main() {
        path {
            World.Forest.MistCreature -> World.Forest.patrol("scout")
        }
    }
}
"""
    # Exact expected positions:
    # Line 2, col 5: `unknown UnusedPhantom`
    # Line 4, col 9: `unknown MistCreature`
    # Line 7, col 22: `MistCreature` (local usage in Forest.patrol)
    # Line 13, col 13: `World.Forest.MistCreature` (qualified usage in World.main)
    ast = Parser(Lexer(src).tokenize()).parse_program()
    ir = ast_to_ir(ast)

    # 1. IR API & CLI `topos.py ir`
    ir_unres = collect_unresolved(ir)
    got_ir = [
        (u["kind"], u["qualified_name"], u["line"], u["column"], u["declared"])
        for u in ir_unres
    ]
    assert ("unknown_decl", "World.UnusedPhantom", 2, 5, True) in got_ir, got_ir
    assert ("unknown_decl", "World.Forest.MistCreature", 4, 9, True) in got_ir, got_ir
    assert ("unknown_usage", "World.Forest.MistCreature", 7, 22, True) in got_ir, got_ir
    assert ("unknown_usage", "World.Forest.MistCreature", 13, 13, True) in got_ir, got_ir
    assert len(got_ir) == 4, got_ir

    # 2. SemanticAnalyzer API
    with contextlib.redirect_stdout(io.StringIO()):
        sa = SemanticAnalyzer(stdlib_path=STDLIB)
        sa.visit_list(ast)
    sa_unres = sa.get_unresolved()
    got_sa = [
        (u["kind"], u["qualified_name"], u["line"], u["column"], u["declared"])
        for u in sa_unres
    ]
    assert set(got_sa) == set(got_ir), f"SA={got_sa} != IR={got_ir}"

    # 3. CLI outputs: check, ir, verify MUST all list unresolved with qname & exact line:col
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        p_check = _run_cli_on_source("check", src, wd, "vis.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "[Unresolved]" in p_check.stdout, p_check.stdout
        assert "World.UnusedPhantom" in p_check.stdout and "2:5" in p_check.stdout, p_check.stdout
        assert "World.Forest.MistCreature" in p_check.stdout and "4:9" in p_check.stdout, p_check.stdout
        assert "7:22" in p_check.stdout and "13:13" in p_check.stdout, p_check.stdout

        p_ir = _run_cli_on_source("ir", src, wd, "vis.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        payload = json.loads(p_ir.stdout)
        cli_ir = [
            (u["kind"], u["qualified_name"], u["line"], u["column"], u["declared"])
            for u in payload["unresolved"]
        ]
        assert cli_ir == got_ir, cli_ir

        p_verify = _run_cli_on_source("verify", src, wd, "vis.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify][Unresolved]" in p_verify.stdout, p_verify.stdout
        assert "World.UnusedPhantom" in p_verify.stdout and "2:5" in p_verify.stdout, p_verify.stdout
        assert "World.Forest.MistCreature" in p_verify.stdout and "4:9" in p_verify.stdout, p_verify.stdout
        assert "7:22" in p_verify.stdout and "13:13" in p_verify.stdout, p_verify.stdout
        assert "[Verify] OK" in p_verify.stdout, p_verify.stdout

    # 4. Existing 17 examples have 0 false-positive unresolved items in IR
    for ex in sorted((ROOT / "examples").glob("*.topology")):
        ex_ir = ast_to_ir(Parser(Lexer(ex.read_text(encoding="utf-8")).tokenize()).parse_program())
        ex_unres = collect_unresolved(ex_ir)
        assert ex_unres == [], f"{ex.name}: unexpected unresolved: {ex_unres}"


def test_case4_undeclared_undefined_names_are_static_errors():
    """Case 4: Undeclared undefined steps, identifiers, calls, and types all fail statically."""
    undeclared_name_cases = {
        "bare_step": """\
space S {
    mapping main() {
        path { ghost_step }
    }
}
""",
        "bare_step_in_match": """\
space S {
    properties { flag: String = "a" }
    mapping main() {
        path {
            match(flag) {
                "a" -> { path { ghost_branch_step } }
            }
        }
    }
}
""",
        "bare_step_in_lambda": """\
space S {
    mapping main() {
        path {
            (x: Number) { path { ghost_lambda_step } }
        }
    }
}
""",
        "call_name_with_args": """\
space S {
    mapping main() {
        path { ghost_func("hi") }
    }
}
""",
        "call_name_zero_args": """\
space S {
    mapping main() {
        path { ghost_func() }
    }
}
""",
        "call_arg_ident": """\
space S {
    mapping main() {
        path { token(ghost_arg) }
    }
}
""",
        "nested_call_arg_ident": """\
space S {
    mapping main() {
        path { pair("ok", token(ghost_inner)) }
    }
}
""",
        "match_target_undef": """\
space S {
    mapping main() {
        path {
            match(ghost_target) {
                "a" -> { path { end } }
            }
        }
    }
}
""",
        "prop_default_ident": """\
space S {
    properties {
        x: String = ghost_val
    }
    mapping main() { path { end } }
}
""",
        "prop_default_call": """\
space S {
    properties {
        t: LexedToken = ghost_make()
    }
    mapping main() { path { end } }
}
""",
        "invariant_cmp_undef": """\
space S {
    properties {
        invariant ghost_num > 0
    }
    mapping main() { path { end } }
}
""",
        "invariant_monotonic_undef": """\
space S {
    properties {
        invariant monotonic(ghost_seq)
    }
    mapping main() { path { end } }
}
""",
    }
    for label, src in undeclared_name_cases.items():
        _assert_static_error_all_layers(src, label, "Undeclared undefined name")

    # Type positions (Rule 4: type names must also be checked!)
    undef_type_cases = {
        "prop_type_no_default": """\
space S {
    properties {
        x: GhostType
    }
    mapping main() { path { end } }
}
""",
        "prop_type_with_default": """\
space S {
    properties {
        x: GhostType = "v"
    }
    mapping main() { path { end } }
}
""",
        "param_type_undef": """\
space S {
    mapping f(x: GhostType) { path { x } }
}
""",
        "source_type_undef": """\
space S {
    mapping f(): GhostType -> Number { path { init } }
}
""",
        "target_type_undef": """\
space S {
    mapping f(): Number -> GhostType { path { init } }
}
""",
        "parameterized_type_arg_undef": """\
space S {
    properties {
        t: Topology<GhostType>
    }
    mapping main() { path { end } }
}
""",
        "product_type_undef": """\
space S {
    properties {
        p: Number * GhostType
    }
    mapping main() { path { end } }
}
""",
        "lambda_param_type_undef": """\
space S {
    mapping main() {
        path {
            (x: GhostType) { path { end } }
        }
    }
}
""",
        "local_prop_type_undef": """\
space S {
    mapping main() {
        properties {
            local_x: GhostType
        }
        path { end }
    }
}
""",
        "unknown_used_as_type": """\
space S {
    properties {
        x: MistCreature
    }
    unknown MistCreature
    mapping main() { path { end } }
}
""",
    }
    for label, src in undef_type_cases.items():
        _assert_static_error_all_layers(src, label, "Unknown type")

    # Qualified unknown used as type is also rejected
    _assert_static_error_all_layers(
        """\
space S {
    properties {
        x: S.MistCreature
    }
    unknown MistCreature
    mapping main() { path { end } }
}
""",
        "qualified_unknown_used_as_type",
        "Unresolved qualified type",
    )


def test_case5_unknown_collisions_and_cross_container_coexistence():
    """Case 5: Same-container collisions with `unknown` fail statically; distinct containers coexist."""
    collision_cases = {
        "unknown_vs_prop_space": """\
space S {
    properties { ghost: Number = 1 }
    unknown ghost
}
""",
        "unknown_vs_mapping_space": """\
space S {
    mapping ghost() { path { end } }
    unknown ghost
}
""",
        "mapping_after_unknown_space": """\
space S {
    unknown ghost
    mapping ghost() { path { end } }
}
""",
        "unknown_vs_shape_space": """\
space S {
    shape Ghost {}
    unknown Ghost
}
""",
        "unknown_vs_unknown_space": """\
space S {
    unknown Ghost
    unknown Ghost
}
""",
        "unknown_vs_prop_shape": """\
space S {
    shape Sub {
        properties { ghost: Number = 1 }
        unknown ghost
    }
}
""",
        "param_vs_unknown": """\
space S {
    unknown ghost
    mapping main(ghost: Number) { path { ghost } }
}
""",
        "local_prop_vs_unknown": """\
space S {
    unknown ghost
    mapping main() {
        properties { ghost: Number = 1 }
        path { ghost }
    }
}
""",
        "nested_mapping_vs_unknown": """\
space S {
    unknown ghost
    mapping main() {
        mapping ghost() { path { end } }
        path { ghost }
    }
}
""",
        "lambda_param_vs_unknown": """\
space S {
    unknown ghost
    mapping main() {
        path {
            (ghost: Number) { path { end } }
        }
    }
}
""",
    }
    for label, src in collision_cases.items():
        _assert_static_error_all_layers(src, label, "Name Collision")

    # Same local unknown name in distinct containers MUST coexist cleanly
    src_coexist = """\
space Alpha {
    unknown Phantom
    shape Cave {
        unknown Phantom
        mapping echo(x: String) {
            path { x -> Phantom }
        }
    }
    mapping run_a(x: String) {
        path { x -> Phantom -> Alpha.Cave.echo }
    }
}

space Beta {
    unknown Phantom
    mapping main() {
        path {
            Alpha.run_a("2") -> Phantom -> Alpha.Phantom -> Alpha.Cave.Phantom -> token("START", "1") -> Phantom
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_coexist, wd, "coexist_u.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "Alpha.Phantom" in p_check.stdout
        assert "Alpha.Cave.Phantom" in p_check.stdout
        assert "Beta.Phantom" in p_check.stdout

        p_verify = _run_cli_on_source("verify", src_coexist, wd, "coexist_u.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_run = _run_cli_on_source("run", src_coexist, wd, "coexist_u.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        # Local display name invariance: qualified names do not leak into runtime trace
        assert "Alpha.Phantom" not in py_rt and "Alpha.Cave.Phantom" not in py_rt
        assert "-> Step: Phantom (out: TOKEN(START: 1))" in py_rt
        assert "-> Step: Phantom (out: 2)" in py_rt

        p_c = _run_cli_on_source("c", src_coexist, wd, "coexist_u.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "coexist_u")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


def test_case6_external_qualified_unknown_and_scope_isolation():
    """Case 6: External reference to declared unknown via qualified name works; unqualified/partial fails."""
    src_ok = """\
space World {
    unknown WorldSpirit
    shape Forest {
        unknown MistCreature
        mapping walk(x: String) {
            mapping deep(y: String) {
                path {
                    y -> World.Forest.MistCreature -> World.WorldSpirit
                }
            }
            path {
                deep(x) -> MistCreature -> World.WorldSpirit
            }
        }
    }
    shape Village {
        mapping report(x: String) {
            path {
                x -> World.Forest.MistCreature
            }
        }
    }
}

space Observer {
    properties {
        tag: String = "PING"
    }
    mapping main() {
        path {
            tag
            -> World.WorldSpirit
            -> World.Forest.MistCreature
            -> World.Forest.walk
            -> World.Village.report
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src_ok, wd, "ext_u.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "World.WorldSpirit" in p_check.stdout
        assert "World.Forest.MistCreature" in p_check.stdout

        p_verify = _run_cli_on_source("verify", src_ok, wd, "ext_u.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_ir = _run_cli_on_source("ir", src_ok, wd, "ext_u.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        unres = json.loads(p_ir.stdout)["unresolved"]
        decl_qns = {u["qualified_name"] for u in unres if u["kind"] == "unknown_decl"}
        usage_qns = [u["qualified_name"] for u in unres if u["kind"] == "unknown_usage"]
        assert decl_qns == {"World.WorldSpirit", "World.Forest.MistCreature"}
        assert usage_qns.count("World.WorldSpirit") == 3, usage_qns
        assert usage_qns.count("World.Forest.MistCreature") == 4, usage_qns

        p_run = _run_cli_on_source("run", src_ok, wd, "ext_u.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "-> Step: WorldSpirit (out: PING)" in py_rt
        assert "-> Step: MistCreature (out: PING)" in py_rt
        assert "World.WorldSpirit" not in py_rt
        assert "World.Forest.MistCreature" not in py_rt

        p_c = _run_cli_on_source("c", src_ok, wd, "ext_u.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "ext_u")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"

    # Unqualified external references to `unknown` must fail statically
    ext_unqual_cases = [
        (
            "cross_space_unqual_unknown",
            """\
space World { unknown Spirit }
space Other { mapping main() { path { Spirit } } }
""",
            "Unqualified reference to external unknown",
        ),
        (
            "parent_space_unqual_child_unknown",
            """\
space World {
    shape Forest { unknown MistCreature }
    mapping main() { path { MistCreature } }
}
""",
            "Unqualified reference to external unknown",
        ),
        (
            "child_shape_unqual_parent_unknown",
            """\
space World {
    unknown WorldSpirit
    shape Forest { mapping main() { path { WorldSpirit } } }
}
""",
            "Unqualified reference to external unknown",
        ),
        (
            "nested_mapping_unqual_owner_unknown",
            """\
space World {
    unknown WorldSpirit
    mapping outer() {
        mapping inner() { path { WorldSpirit } }
        path { inner }
    }
}
""",
            "Unqualified reference to external unknown",
        ),
        (
            "partial_qualified_unknown",
            """\
space World {
    shape Forest { unknown MistCreature }
    mapping main() { path { Forest.MistCreature } }
}
""",
            "Unresolved qualified name",
        ),
    ]
    for label, bad_src, frag in ext_unqual_cases:
        _assert_static_error_all_layers(bad_src, label, frag)


def test_case7_init_end_builtins_and_unknown_in_match_lambda_c_parity():
    """Case 7: `init`/`end` stay built-in (0 unresolved), and declared unknown works in match/lambda with C parity."""
    src = """\
space World {
    properties {
        mode: String = "go"
    }
    unknown Shadow
    mapping main() {
        path {
            init
            -> token("SEED", mode)
            -> (v: String) { path { Shadow } }
            -> match(mode) {
                "go" -> { path { Shadow -> end } }
                _ -> { path { end } }
            }
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli_on_source("check", src, wd, "ml_u.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli_on_source("verify", src, wd, "ml_u.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify] OK" in p_verify.stdout

        p_ir = _run_cli_on_source("ir", src, wd, "ml_u.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        unres = json.loads(p_ir.stdout)["unresolved"]
        # Only World.Shadow (1 decl + 2 usages); init and end are NOT unresolved
        assert all(u["qualified_name"] == "World.Shadow" for u in unres), unres
        assert len(unres) == 3, unres

        p_run = _run_cli_on_source("run", src, wd, "ml_u.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "-> Step: Shadow (out: TOKEN(SEED: go))" in py_rt

        p_c = _run_cli_on_source("c", src, wd, "ml_u.topology")
        assert p_c.returncode == 0, p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "ml_u")
        assert c_run.returncode == 0, c_run.stderr
        assert c_run.stdout == py_rt, f"PY:\n{py_rt}\nC:\n{c_run.stdout}"


if __name__ == "__main__":
    cases = [
        ("case1_unknown_syntax_ast_ir_and_invalid_placements", test_case1_unknown_syntax_ast_ir_and_invalid_placements),
        ("case2_declared_unknown_passthrough_value_and_type_cursor", test_case2_declared_unknown_passthrough_value_and_type_cursor),
        ("case3_visibility_in_check_ir_verify_with_qname_and_positions", test_case3_visibility_in_check_ir_verify_with_qname_and_positions),
        ("case4_undeclared_undefined_names_are_static_errors", test_case4_undeclared_undefined_names_are_static_errors),
        ("case5_unknown_collisions_and_cross_container_coexistence", test_case5_unknown_collisions_and_cross_container_coexistence),
        ("case6_external_qualified_unknown_and_scope_isolation", test_case6_external_qualified_unknown_and_scope_isolation),
        ("case7_init_end_builtins_and_unknown_in_match_lambda_c_parity", test_case7_init_end_builtins_and_unknown_in_match_lambda_c_parity),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"unknown_v4: {len(cases)}/{len(cases)} cases passed")
