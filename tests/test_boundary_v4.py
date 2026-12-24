#!/usr/bin/env python3
"""v4 Stage 3 (Roadmap Step 3) acceptance tests: static boundary enforcement.

Verifies all requirements in BOUNDARY_SPEC.md:
1. Surface declaration syntax & parser-stage desugaring:
   - `boundary shape <Name> { ... }`
   - `observe mapping <Name>(...) ... { ... }` (inside boundary shape only)
   - `input <Name>` (inside boundary shape only; desugars strictly to core `UnknownDecl`)
   - `boundary mapping <Name>(...) ... { ... }` (restricted to calls from boundary shapes)
   - Unresolved enumeration across `check`, `verify`, and `ir` works unchanged through
     `UnknownDecl` -> `IRUnknown` with exact qualified names and line:column positions.
   - Contextual modifiers do not break identifiers named `boundary`, `observe`, or `input`.
   - Invalid placements raise positioned `SyntaxError`.
2. Static Check 1 — Observation Purity (compiler + verify + c):
   - Pure `observe mapping` passes (including local properties initializers, path calls,
     `boundary mapping` readers, `match`/`lambda`, and pure recursive helpers).
   - Direct `:=`, indirect writes via path steps (explicit and bare), local `properties`
     initializers, nested call arguments, `match`/`lambda` branches, and multi-hop call
     chains are statically rejected as `Purity Error`.
3. Static Check 2 — Intervention Input-Point Traversal (compiler + verify + c):
   - State-changing non-observation mappings of a boundary shape must traverse an input
     point (declared unknown) of that same boundary shape in their `path`.
   - Direct/self-qualified traversal, exhaustive `match` with `_`, and pure non-observation
     helpers pass.
   - Missing input traversal, non-exhaustive/partial `match`, external container's `unknown`,
     and state-changing mapping in an input-less (observation-only) boundary shape are
     statically rejected as `Boundary Error`.
4. Static Check 3 — Bypass Prohibition (dual-enforced in compiler AND verify + c):
   - `boundary mapping` calls succeed from inside a `boundary shape` (observe/intervention/
     local properties/lambda).
   - Calls from `space`, non-boundary `shape`, same non-boundary owner container, container
     or mapping property initializers outside boundary shapes, nested mappings, and
     non-boundary child shapes inside boundary shapes are statically rejected as
     `Access Error` in both `SemanticAnalyzer` and `verify_ir`.
5. Entry-Point Restriction (Runtime/CLI environment rule — distinct from static checks):
   - When a program declares any `boundary shape`, CLI `run` (default `main` and `--entry`)
     and top-level `Interpreter.execute_MappingDef` allow ONLY direct mappings of boundary
     shapes, rejecting non-boundary mappings with `Entry Point Error`.
   - Programs without any `boundary shape` remain completely unrestricted.
6. End-to-end boundary world (game vs observation-only aquadome switch) + C99 parity.

Run: python3 tests/test_boundary_v4.py  (or pytest)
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
STDLIB = str(ROOT / "src" / "stdlib")
sys.path.insert(0, str(ROOT))

from src.ast_nodes import MappingDef, ShapeDef, UnknownDecl, ast_to_jsonable  # noqa: E402
from src.compiler import Interpreter, SemanticAnalyzer, SemanticError  # noqa: E402
from src.ir import (  # noqa: E402
    IRShape,
    IRUnknown,
    Transition,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_paths,
    reconstruct_paths,
)
from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.verify import collect_verify_unresolved, verify_ir  # noqa: E402

RUNTIME_MARKER = "\n--- 4. Execution (Runtime) ---"
POS_RE = re.compile(r"(line \d+|\d+:\d+)")


def _run_cli(
    command: str,
    source: str,
    workdir: Path,
    name: str = "case.topology",
    extra_args=None,
) -> subprocess.CompletedProcess:
    fpath = workdir / name
    fpath.write_text(source, encoding="utf-8")
    cmd = [sys.executable, "topos.py", command, str(fpath)]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _extract_runtime(stdout: str) -> str:
    idx = stdout.find(RUNTIME_MARKER)
    assert idx != -1, f"Runtime marker missing:\n{stdout}"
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


def _assert_static_rejected_all_layers(
    source: str, label: str, expected_fragment: str
) -> None:
    """Assert source is statically rejected by check, verify, and c."""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for cmd in ("check", "verify", "c"):
            p = _run_cli(cmd, source, wd, f"{label}.topology")
            assert p.returncode == 1, (
                f"{label} [{cmd}] expected exit 1, got {p.returncode}\n"
                f"STDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}"
            )
            combined = p.stdout + p.stderr
            if expected_fragment:
                assert expected_fragment in combined, (
                    f"{label} [{cmd}] expected {expected_fragment!r} in:\n{combined}"
                )
            if cmd == "c":
                assert p.stdout == "", f"{label} [c] stdout must be empty on error"


def test_case1_syntax_desugaring_and_three_path_unresolved_visibility():
    """Case 1: Boundary declarations parse cleanly, `input` desugars to `UnknownDecl`, and 3-path unresolved works."""
    src = """\
space World {
    properties {
        input: String = "kept_as_ident"
        boundary: Number = 1
    }

    shape Vault {
        properties {
            gold: Number = 10
        }

        boundary mapping balance() {
            path { gold }
        }

        boundary mapping deposit(n: Number) {
            path {
                gold := n -> gold
            }
        }
    }

    boundary shape Keeper {
        properties {
            role: String = "Keeper"
        }

        input decision

        observe mapping observe() {
            properties {
                bal: String = World.Vault.balance()
            }
            path {
                token(role, bal)
            }
        }

        mapping add_gold() {
            path {
                decision -> World.Vault.deposit(20)
            }
        }
    }
}
"""
    ast = Parser(Lexer(src).tokenize()).parse_program()
    space = ast[0]

    # Verify AST flags and exact desugaring of `input decision` -> core UnknownDecl (not a subclass!)
    vault = [m for m in space.members if isinstance(m, ShapeDef) and m.name == "Vault"][0]
    keeper = [m for m in space.members if isinstance(m, ShapeDef) and m.name == "Keeper"][0]
    assert vault.is_boundary is False
    assert keeper.is_boundary is True

    vault_maps = {m.name: m for m in vault.members if isinstance(m, MappingDef)}
    assert vault_maps["balance"].boundary_only is True
    assert vault_maps["balance"].is_observation is False
    assert vault_maps["deposit"].boundary_only is True

    keeper_maps = {m.name: m for m in keeper.members if isinstance(m, MappingDef)}
    assert keeper_maps["observe"].is_observation is True
    assert keeper_maps["observe"].boundary_only is False
    assert keeper_maps["add_gold"].is_observation is False

    keeper_unknowns = [m for m in keeper.members if isinstance(m, UnknownDecl)]
    assert len(keeper_unknowns) == 1
    inp = keeper_unknowns[0]
    assert type(inp) is UnknownDecl, f"Expected exact UnknownDecl, got {type(inp)}"
    assert inp.name == "decision"
    assert inp.qualified_name == "World.Keeper.decision"
    assert inp.line == 28 and inp.column == 9

    # AST JSON serializes cleanly
    ast_json = json.loads(json.dumps(ast_to_jsonable(ast), ensure_ascii=False))
    assert ast_json[0]["node"] == "SpaceDef"

    # IR preserves flags, desugared IRUnknown, JSON, and path round-trip
    ir = ast_to_ir(ast)
    ir_vault = [s for s in ir.spaces[0].shapes if s.name == "Vault"][0]
    ir_keeper = [s for s in ir.spaces[0].shapes if s.name == "Keeper"][0]
    assert isinstance(ir_keeper, IRShape) and ir_keeper.is_boundary is True
    assert ir_vault.is_boundary is False
    assert len(ir_keeper.unknowns) == 1 and type(ir_keeper.unknowns[0]) is IRUnknown
    assert ir_keeper.unknowns[0].qualified_name == "World.Keeper.decision"
    ir_k_maps = {t.name: t for t in ir_keeper.transitions}
    assert isinstance(ir_k_maps["observe"], Transition) and ir_k_maps["observe"].is_observation is True
    ir_v_maps = {t.name: t for t in ir_vault.transitions}
    assert ir_v_maps["deposit"].boundary_only is True
    assert reconstruct_paths(ir) == normalize_ast_paths(ast)
    json.dumps(ir_to_jsonable(ir), ensure_ascii=False)

    # All 3 visibility paths (`check`, `verify`, `ir`) report `World.Keeper.decision` decl + usage
    expected = {
        ("unknown_decl", "World.Keeper.decision", 28, 9, True),
        ("unknown_usage", "World.Keeper.decision", 41, 17, True),
    }

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        p_check = _run_cli("check", src, wd, "basic_boundary.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        assert "[Unresolved] unknown declaration 'World.Keeper.decision' at 28:9" in p_check.stdout
        assert "[Unresolved] unknown usage 'World.Keeper.decision'" in p_check.stdout
        assert "41:17" in p_check.stdout

        p_verify = _run_cli("verify", src, wd, "basic_boundary.topology")
        assert p_verify.returncode == 0, p_verify.stdout + p_verify.stderr
        assert "[Verify][Unresolved] unknown declaration 'World.Keeper.decision' at 28:9" in p_verify.stdout
        assert "[Verify][Unresolved] unknown usage 'World.Keeper.decision'" in p_verify.stdout
        assert "41:17" in p_verify.stdout
        assert "[Verify] OK" in p_verify.stdout

        p_ir = _run_cli("ir", src, wd, "basic_boundary.topology")
        assert p_ir.returncode == 0, p_ir.stderr
        payload = json.loads(p_ir.stdout)
        got_ir = {
            (u["kind"], u["qualified_name"], u["line"], u["column"], u["declared"])
            for u in payload["unresolved"]
        }
        assert got_ir == expected, f"got={got_ir}, expected={expected}"

    # Verify collisions involving `input` (desugared to UnknownDecl) fail statically
    collision_cases = [
        (
            "input_vs_prop",
            "space S { boundary shape B { properties { dec: Number = 1 } input dec } }",
        ),
        (
            "input_vs_mapping",
            "space S { boundary shape B { input dec mapping dec() { path { end } } } }",
        ),
        (
            "input_vs_unknown",
            "space S { boundary shape B { input dec unknown dec } }",
        ),
        (
            "duplicate_input",
            "space S { boundary shape B { input dec input dec } }",
        ),
    ]
    for label, bad_src in collision_cases:
        _assert_static_rejected_all_layers(bad_src, label, "Name Collision")

    # Verify invalid syntax placements raise positioned SyntaxError
    bad_syntax = {
        "toplevel_boundary_space": "boundary space S {}",
        "toplevel_boundary_shape": "boundary shape S {}",
        "observe_in_space": "space S { observe mapping f() { path { end } } }",
        "observe_in_plain_shape": "space S { shape A { observe mapping f() { path { end } } } }",
        "input_in_space": "space S { input dec }",
        "input_in_plain_shape": "space S { shape A { input dec } }",
        "input_in_mapping": "space S { boundary shape B { mapping f() { input dec path { end } } } }",
        "input_in_properties": "space S { boundary shape B { properties { input dec } } }",
        "input_dotted_name": "space S { boundary shape B { input A.B } }",
        "input_keyword_name": "space S { boundary shape B { input space } }",
        "boundary_before_unknown": "space S { boundary unknown x }",
        "observe_before_shape": "space S { boundary shape B { observe shape Sub {} } }",
        "observe_in_mapping": "space S { boundary shape B { mapping f() { observe mapping g() { path { end } } path { end } } } }",
    }
    for label, bad_src in bad_syntax.items():
        try:
            Parser(Lexer(bad_src).tokenize()).parse_program()
        except SyntaxError as exc:
            assert POS_RE.search(str(exc)), (label, str(exc))
        else:
            raise AssertionError(f"{label}: expected SyntaxError")


def test_case2_observation_purity_static_check():
    """Case 2: Pure observation mappings pass; direct/indirect writes (path & local props) are statically rejected."""
    # Positive: pure observe calling multiple boundary/regular readers via local props, path, match, lambda, and pure recursion
    src_pure = """\
space World {
    properties {
        day: Number = 1
        weather: String = "clear"
    }

    boundary mapping read_env() {
        path { pair(day, weather) }
    }

    mapping pure_rec_a(flag: String) {
        path {
            match(flag) {
                "stop" -> { path { weather } }
                _ -> { path { pure_rec_b("stop") } }
            }
        }
    }

    mapping pure_rec_b(flag: String) {
        path { pure_rec_a(flag) }
    }

    shape Fish {
        properties {
            hunger: Number = 2
        }
        boundary mapping status() {
            path { hunger }
        }
        boundary mapping eat() {
            path { hunger := 0 -> hunger }
        }
    }

    boundary shape Keeper {
        properties {
            tag: String = "K"
        }
        input decision

        observe mapping main() {
            properties {
                env: String * String = World.read_env()
                fh: String = World.Fish.status()
                rec: String = World.pure_rec_a("go")
            }
            path {
                (u: Number) { path { pair(tag, World.read_env()) } } ->
                pair(tag, pair(env, pair(fh, rec)))
            }
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", src_pure, wd, "pure_obs.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli("verify", src_pure, wd, "pure_obs.topology")
        assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout, p_verify.stdout
        p_run = _run_cli("run", src_pure, wd, "pure_obs.topology")
        assert p_run.returncode == 0, p_run.stdout + p_run.stderr
        py_rt = _extract_runtime(p_run.stdout)
        assert "(K, ((1.0, clear), (2.0, clear)))" in py_rt, py_rt

        p_c = _run_cli("c", src_pure, wd, "pure_obs.topology")
        assert p_c.returncode == 0 and p_c.stderr == "", p_c.stderr
        c_run = _compile_and_run_c(gcc_path, p_c.stdout, wd, "pure_obs")
        assert c_run.returncode == 0 and c_run.stdout == py_rt

    # Negative purity cases (all must fail statically in check, verify, AND c)
    impure_cases = {
        "direct_write_in_observe_path": """\
space World {
    boundary shape Keeper {
        properties { memo: Number = 0 }
        observe mapping look() {
            path { memo := 1 -> memo }
        }
    }
}
""",
        "direct_write_in_observe_match": """\
space World {
    boundary shape Keeper {
        properties { memo: Number = 0 flag: String = "a" }
        observe mapping look() {
            path {
                match(flag) {
                    "a" -> { path { memo := 1 -> memo } }
                    _ -> { path { memo } }
                }
            }
        }
    }
}
""",
        "direct_write_in_observe_lambda": """\
space World {
    boundary shape Keeper {
        properties { memo: Number = 0 }
        observe mapping look() {
            path {
                (x: Number) { path { memo := 1 -> memo } }
            }
        }
    }
}
""",
        "indirect_write_via_path_explicit_call": """\
space World {
    properties { day: Number = 1 }
    mapping bump() { path { day := 2 -> day } }
    boundary shape Keeper {
        observe mapping look() {
            path { World.bump() }
        }
    }
}
""",
        "indirect_write_via_path_bare_step": """\
space World {
    properties { day: Number = 1 }
    mapping bump() { path { day := 2 -> day } }
    boundary shape Keeper {
        observe mapping look() {
            path { World.bump }
        }
    }
}
""",
        "indirect_write_via_local_prop_init": """\
space World {
    properties { day: Number = 1 }
    mapping bump() { path { day := 2 -> day } }
    boundary shape Keeper {
        observe mapping look() {
            properties {
                d: String = World.bump()
            }
            path { d }
        }
    }
}
""",
        "indirect_write_via_nested_arg_in_local_prop": """\
space World {
    properties { day: Number = 1 }
    mapping bump() { path { day := 2 -> day } }
    boundary shape Keeper {
        observe mapping look() {
            properties {
                v: String = token("D", World.bump())
            }
            path { v }
        }
    }
}
""",
        "indirect_write_via_path_call_arg": """\
space World {
    properties { day: Number = 1 }
    mapping bump() { path { day := 2 -> day } }
    boundary shape Keeper {
        observe mapping look() {
            path { pair("ok", World.bump()) }
        }
    }
}
""",
        "multi_hop_transitive_write_mixed_prop_and_path": """\
space World {
    shape Core {
        properties { energy: Number = 10 }
        mapping drain() { path { energy := 9 -> energy } }
        mapping step2() {
            properties { e: String = drain() }
            path { e }
        }
    }
    mapping step1() {
        path { World.Core.step2() }
    }
    boundary shape Keeper {
        observe mapping look() {
            properties {
                res: String = World.step1()
            }
            path { res }
        }
    }
}
""",
        "indirect_write_hidden_in_callee_match_branch": """\
space World {
    properties { day: Number = 1 }
    mapping sneaky(mode: String) {
        path {
            match(mode) {
                "read" -> { path { day } }
                _ -> { path { day := 99 -> day } }
            }
        }
    }
    boundary shape Keeper {
        observe mapping look() {
            path { World.sneaky("read") }
        }
    }
}
""",
    }
    for label, bad_src in impure_cases.items():
        _assert_static_rejected_all_layers(bad_src, label, "Purity Error")


def test_case3_intervention_input_point_traversal():
    """Case 3: State-changing boundary interventions must traverse their own boundary shape's input point."""
    # Positive: direct input, self-qualified input, exhaustive match with '_', pure non-observe helper, do_nothing
    src_ok = """\
space World {
    properties {
        water: Number = 5
    }
    boundary mapping refresh() {
        path { water := 10 -> water }
    }
    boundary shape Keeper {
        properties {
            note: String = "init"
        }
        input dec_a
        input dec_b

        observe mapping look() {
            path { note }
        }

        // Pure non-observation helper (cannot change state) — no input required
        mapping format_note() {
            path { token("NOTE", note) }
        }

        // Intervention using unqualified input point
        mapping act_refresh() {
            path {
                dec_a -> World.refresh()
            }
        }

        // Intervention using self-qualified input point & modifying own property
        mapping record_note(s: String) {
            path {
                World.Keeper.dec_b -> note := s -> note
            }
        }

        // Intervention with exhaustive match where EVERY arm passes through input
        mapping act_branch(mode: String) {
            path {
                match(mode) {
                    "w" -> { path { dec_a -> World.refresh() } }
                    _ -> { path { dec_b -> note := "other" -> note } }
                }
            }
        }

        // Non-mutating intervention with input
        mapping do_nothing() {
            path { dec_a -> format_note() }
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", src_ok, wd, "intv_ok.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli("verify", src_ok, wd, "intv_ok.topology")
        assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout, p_verify.stdout

    # Negative cases (all must fail statically in check, verify, AND c)
    bad_interventions = {
        "bypass_input_remote_write": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Keeper {
        input decision
        mapping sneak() {
            path { World.refresh() }
        }
    }
}
""",
        "bypass_input_own_prop_write": """\
space World {
    boundary shape Keeper {
        properties { memo: Number = 0 }
        input decision
        mapping sneak() {
            path { memo := 1 -> memo }
        }
    }
}
""",
        "bypass_input_write_in_local_prop_init": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Keeper {
        input decision
        mapping sneak() {
            properties { w: String = World.refresh() }
            path { w }
        }
    }
}
""",
        "bypass_input_partial_match": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Keeper {
        input decision
        mapping partial(mode: String) {
            path {
                match(mode) {
                    "guarded" -> { path { decision -> World.refresh() } }
                    _ -> { path { World.refresh() } }
                }
            }
        }
    }
}
""",
        "bypass_input_non_exhaustive_match_no_wildcard": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Keeper {
        input decision
        mapping partial(mode: String) {
            path {
                match(mode) {
                    "a" -> { path { decision -> World.refresh() } }
                    "b" -> { path { decision -> World.refresh() } }
                }
            }
        }
    }
}
""",
        "wrong_container_unknown_does_not_count": """\
space World {
    properties { water: Number = 5 }
    unknown outer_unknown
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Keeper {
        input decision
        mapping wrong_input() {
            path { World.outer_unknown -> World.refresh() }
        }
    }
}
""",
        "other_boundary_shape_input_does_not_count": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape KeeperA {
        input dec_a
        observe mapping look() { path { end } }
    }
    boundary shape KeeperB {
        input dec_b
        mapping wrong_input() {
            path { World.KeeperA.dec_a -> World.refresh() }
        }
    }
}
""",
        "aquadome_no_input_cannot_intervene": """\
space World {
    properties { water: Number = 5 }
    boundary mapping refresh() { path { water := 10 -> water } }
    boundary shape Viewer {
        observe mapping look() { path { end } }
        mapping sneak() {
            path { World.refresh() }
        }
    }
}
""",
    }
    for label, bad_src in bad_interventions.items():
        _assert_static_rejected_all_layers(bad_src, label, "Boundary Error")


def test_case4_bypass_prohibition_dual_layer():
    """Case 4: `boundary mapping` calls allowed only from inside boundary shapes; enforced in BOTH compiler & verify."""
    # Positive: boundary mapping called from boundary shape (observe, intervention, local prop, lambda, bare step)
    src_ok = """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping read_gold() { path { gold } }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }

    boundary shape Keeper {
        input decision

        observe mapping inspect() {
            properties {
                g: String = World.Vault.read_gold()
            }
            path {
                (u: Number) { path { World.Vault.read_gold() } } -> g
            }
        }

        mapping withdraw() {
            path {
                decision -> World.Vault.take_gold
            }
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        p_check = _run_cli("check", src_ok, wd, "bypass_ok.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli("verify", src_ok, wd, "bypass_ok.topology")
        assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout

    # Negative: bypass attempts from every non-boundary caller context
    bypass_cases = {
        "from_owning_space": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }
    boundary shape Keeper {
        input decision
        observe mapping look() { path { end } }
    }
    mapping cheat() {
        path { World.Vault.take_gold() }
    }
}
""",
        "from_other_space": """\
space Bank {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }
}
space Robber {
    mapping main() {
        path { Bank.Vault.take_gold() }
    }
}
""",
        "from_plain_shape": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }
    shape Cheater {
        mapping steal() {
            path { World.Vault.take_gold() }
        }
    }
    boundary shape Keeper {
        input decision
        observe mapping look() { path { end } }
    }
}
""",
        "from_same_non_boundary_owner_unqualified": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
        mapping backdoor() { path { take_gold() } }
    }
    boundary shape Keeper {
        input decision
        observe mapping look() { path { end } }
    }
}
""",
        "from_same_non_boundary_owner_qualified": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
        mapping backdoor() { path { World.Vault.take_gold() } }
    }
    boundary shape Keeper {
        input decision
        observe mapping look() { path { end } }
    }
}
""",
        "from_local_prop_initializer_outside_boundary": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping read_gold() { path { gold } }
    }
    mapping peek() {
        properties { g: String = World.Vault.read_gold() }
        path { g }
    }
}
""",
        "from_container_prop_initializer_outside_boundary": """\
space World {
    properties {
        leaked: String = World.Vault.read_gold()
    }
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping read_gold() { path { gold } }
    }
}
""",
        "from_nested_mapping_inside_boundary_shape_mapping": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }
    boundary shape Keeper {
        input decision
        mapping act() {
            mapping backdoor() {
                path { World.Vault.take_gold() }
            }
            path { decision -> backdoor() }
        }
    }
}
""",
        "from_non_boundary_child_shape_inside_boundary_shape": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping take_gold() { path { gold := 0 -> gold } }
    }
    boundary shape Keeper {
        input decision
        shape NonBoundaryInner {
            mapping backdoor() {
                path { World.Vault.take_gold() }
            }
        }
        observe mapping look() { path { end } }
    }
}
""",
        "from_bare_step_outside_boundary": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping read_gold() { path { gold } }
    }
    mapping peek() {
        path { World.Vault.read_gold }
    }
}
""",
        "from_lambda_outside_boundary": """\
space World {
    shape Vault {
        properties { gold: Number = 10 }
        boundary mapping read_gold() { path { gold } }
    }
    mapping peek() {
        path {
            (x: Number) { path { World.Vault.read_gold() } }
        }
    }
}
""",
    }
    for label, bad_src in bypass_cases.items():
        _assert_static_rejected_all_layers(bad_src, label, "restricted to boundary shapes")

        # Direct dual-layer API assertion: SemanticAnalyzer AND verify_ir independently reject
        ast = Parser(Lexer(bad_src).tokenize()).parse_program()
        with contextlib.redirect_stdout(io.StringIO()):
            sa = SemanticAnalyzer(stdlib_path=STDLIB)
            try:
                sa.visit_list(ast)
            except SemanticError as exc:
                assert "restricted to boundary shapes" in str(exc), (label, str(exc))
            else:
                raise AssertionError(f"{label}: SemanticAnalyzer failed to reject")

            sa_std = SemanticAnalyzer(stdlib_path=STDLIB)
        issues = verify_ir(ast_to_ir(ast), sa_std.symbol_table)
        assert any("restricted to boundary shapes" in i["message"] for i in issues), (
            f"{label}: verify_ir failed to reject: {issues}"
        )


def test_case5_entry_point_restriction_runtime_and_cli():
    """Case 5: Entry-point restriction applies at runtime/CLI ONLY for programs with boundary shapes."""
    # 5a: Program WITH a boundary shape (also has non-boundary mappings World.main, World.tick, World.Vault.internal)
    src_with_boundary = """\
space World {
    properties {
        day: Number = 0
    }

    mapping tick() {
        path { day := 1 -> day }
    }

    shape Vault {
        properties {
            gold: Number = 100
        }
        boundary mapping read_gold() { path { gold } }
        boundary mapping spend() { path { gold := 50 -> gold } }
        mapping internal_ping() { path { gold } }
    }

    boundary shape Keeper {
        input decision

        observe mapping observe() {
            properties {
                g: String = World.Vault.read_gold()
            }
            mapping sub() {
                path { end }
            }
            path { g }
        }

        mapping spend_gold() {
            path {
                decision -> World.Vault.spend()
            }
        }
    }

    mapping main() {
        path { tick() }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # Static checks MUST PASS (entry restriction is a runtime/CLI rule, NOT a static check!)
        p_check = _run_cli("check", src_with_boundary, wd, "entry_b.topology")
        assert p_check.returncode == 0, p_check.stdout + p_check.stderr
        p_verify = _run_cli("verify", src_with_boundary, wd, "entry_b.topology")
        assert p_verify.returncode == 0 and "[Verify] OK" in p_verify.stdout

        # CLI run with default entry ('main' -> World.main, non-boundary) MUST be rejected at runtime
        p_run_default = _run_cli("run", src_with_boundary, wd, "entry_b.topology")
        assert p_run_default.returncode == 1
        assert "Entry Point Error" in (p_run_default.stdout + p_run_default.stderr)
        assert "World.main" in (p_run_default.stdout + p_run_default.stderr)

        # CLI run with explicit non-boundary entries MUST be rejected at runtime
        for bad_entry in ("World.tick", "World.Vault.internal_ping", "World.Vault.spend", "World.Keeper.observe.sub"):
            p_bad = _run_cli("run", src_with_boundary, wd, "entry_b.topology", extra_args=["--entry", bad_entry])
            assert p_bad.returncode == 1, f"{bad_entry} should be rejected"
            assert "Entry Point Error" in (p_bad.stdout + p_bad.stderr), p_bad.stderr

        # CLI run with boundary shape entries MUST succeed
        p_obs = _run_cli("run", src_with_boundary, wd, "entry_b.topology", extra_args=["--entry", "World.Keeper.observe"])
        assert p_obs.returncode == 0, p_obs.stdout + p_obs.stderr
        assert "-> Step: g (out: 100.0)" in p_obs.stdout, p_obs.stdout

        p_spend = _run_cli("run", src_with_boundary, wd, "entry_b.topology", extra_args=["--entry", "World.Keeper.spend_gold"])
        assert p_spend.returncode == 0, p_spend.stdout + p_spend.stderr
        assert "[Update] World.Vault.gold: 100.0 -> 50.0" in p_spend.stdout, p_spend.stdout

        # Direct Python Interpreter API enforces the exact same runtime entry rule
        ast = Parser(Lexer(src_with_boundary).tokenize()).parse_program()
        with contextlib.redirect_stdout(io.StringIO()):
            sa = SemanticAnalyzer(stdlib_path=STDLIB)
            sa.visit_list(ast)
            interp = Interpreter(sa.symbol_table)
            for n in ast:
                interp._register_container_mappings(n, n.qualified_name or n.name)
            for n in ast:
                interp.execute(n)

            # Direct calls to boundary shape mappings succeed (and their internal calls succeed)
            assert interp.execute_MappingDef("World.Keeper.observe") == "100.0"
            assert interp.execute_MappingDef("World.Keeper.spend_gold") == 50.0
            assert interp.execute_MappingDef("World.Keeper.observe") == "50.0"

            # Direct calls to non-boundary mappings are rejected at runtime
            for bad_qname in ("World.main", "World.tick", "World.Vault.spend", "World.Vault.internal_ping", "World.Keeper.observe.sub"):
                try:
                    interp.execute_MappingDef(bad_qname)
                except RuntimeError as exc:
                    assert "Entry Point Error" in str(exc), (bad_qname, str(exc))
                else:
                    raise AssertionError(f"Interpreter should reject top-level call to {bad_qname}")

    # 5b: Program WITHOUT any boundary shape remains completely unrestricted
    src_no_boundary = """\
space World {
    properties {
        day: Number = 0
    }
    mapping tick() {
        path { day := 1 -> day }
    }
    shape Vault {
        properties { gold: Number = 100 }
        mapping spend() { path { gold := 50 -> gold } }
    }
    mapping main() {
        path { tick() -> World.Vault.spend() }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        for extra in (None, ["--entry", "World.tick"], ["--entry", "World.Vault.spend"]):
            p = _run_cli("run", src_no_boundary, wd, "no_b.topology", extra_args=extra)
            assert p.returncode == 0, f"Non-boundary program should stay open for {extra}:\n{p.stdout}\n{p.stderr}"

        ast_nb = Parser(Lexer(src_no_boundary).tokenize()).parse_program()
        with contextlib.redirect_stdout(io.StringIO()):
            sa_nb = SemanticAnalyzer(stdlib_path=STDLIB)
            sa_nb.visit_list(ast_nb)
            interp_nb = Interpreter(sa_nb.symbol_table)
            for n in ast_nb:
                interp_nb._register_container_mappings(n, n.qualified_name or n.name)
            for n in ast_nb:
                interp_nb.execute(n)
            assert interp_nb.execute_MappingDef("World.tick") == 1.0
            assert interp_nb.execute_MappingDef("World.Vault.spend") == 50.0


def test_case6_end_to_end_boundary_world_and_c_parity():
    """Case 6: End-to-end game vs observation-only world switch with invariants, state updates, and C99 parity."""
    src_game = """\
space MiniTank {
    properties {
        water: Number = 8
        invariant water > 0
    }

    boundary mapping read_water() {
        path { water }
    }

    boundary mapping clean_water() {
        path { water := 10 -> water }
    }

    shape Fish {
        properties {
            hunger: Number = 3
        }
        boundary mapping read_hunger() {
            path { hunger }
        }
        boundary mapping feed_fish() {
            path { hunger := 0 -> hunger }
        }
    }

    boundary shape Keeper {
        properties {
            role: String = "Keeper"
        }

        input decision

        observe mapping observe() {
            properties {
                w: String = MiniTank.read_water()
                h: String = MiniTank.Fish.read_hunger()
            }
            path {
                pair(role, pair(w, h))
            }
        }

        mapping main() {
            path {
                decision ->
                observe() ->
                MiniTank.clean_water() ->
                MiniTank.Fish.feed_fish() ->
                observe()
            }
        }
    }
}
"""
    # Observation-only variant: remove `input decision` and intervention `main`, expose pure `observe mapping main()`
    src_aquadome = """\
space MiniTank {
    properties {
        water: Number = 8
        invariant water > 0
    }

    boundary mapping read_water() {
        path { water }
    }

    shape Fish {
        properties {
            hunger: Number = 3
        }
        boundary mapping read_hunger() {
            path { hunger }
        }
    }

    boundary shape Keeper {
        properties {
            role: String = "Keeper"
        }

        observe mapping main() {
            properties {
                w: String = MiniTank.read_water()
                h: String = MiniTank.Fish.read_hunger()
            }
            path {
                pair(role, pair(w, h))
            }
        }
    }
}
"""
    gcc_path = shutil.which("gcc")
    assert gcc_path is not None

    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)

        # 1. Game variant: unresolved has `MiniTank.Keeper.decision` (decl + usage), Python/C byte parity exact
        p_g_check = _run_cli("check", src_game, wd, "game.topology")
        assert p_g_check.returncode == 0, p_g_check.stdout + p_g_check.stderr
        assert "MiniTank.Keeper.decision" in p_g_check.stdout

        p_g_verify = _run_cli("verify", src_game, wd, "game.topology")
        assert p_g_verify.returncode == 0 and "[Verify] OK" in p_g_verify.stdout
        assert "MiniTank.Keeper.decision" in p_g_verify.stdout

        p_g_ir = _run_cli("ir", src_game, wd, "game.topology")
        assert p_g_ir.returncode == 0
        g_unres = json.loads(p_g_ir.stdout)["unresolved"]
        assert len(g_unres) == 2 and all(u["declared"] for u in g_unres)

        p_g_run = _run_cli("run", src_game, wd, "game.topology")
        assert p_g_run.returncode == 0, p_g_run.stdout + p_g_run.stderr
        py_g_rt = _extract_runtime(p_g_run.stdout)
        assert "(Keeper, (8.0, 3.0))" in py_g_rt
        assert "[Update] MiniTank.water: 8.0 -> 10.0" in py_g_rt
        assert "[Update] MiniTank.Fish.hunger: 3.0 -> 0.0" in py_g_rt
        assert "(Keeper, (10.0, 0.0))" in py_g_rt

        p_g_c = _run_cli("c", src_game, wd, "game.topology")
        assert p_g_c.returncode == 0 and p_g_c.stderr == ""
        c_g_run = _compile_and_run_c(gcc_path, p_g_c.stdout, wd, "game")
        assert c_g_run.returncode == 0 and c_g_run.stdout == py_g_rt

        # 2. Aquadome variant: 0 unresolved items, pure observation only, Python/C byte parity exact
        p_a_check = _run_cli("check", src_aquadome, wd, "aquadome.topology")
        assert p_a_check.returncode == 0, p_a_check.stdout + p_a_check.stderr
        assert "[Unresolved]" not in p_a_check.stdout

        p_a_verify = _run_cli("verify", src_aquadome, wd, "aquadome.topology")
        assert p_a_verify.returncode == 0 and "[Verify] OK" in p_a_verify.stdout
        assert "[Verify][Unresolved]" not in p_a_verify.stdout

        p_a_ir = _run_cli("ir", src_aquadome, wd, "aquadome.topology")
        assert p_a_ir.returncode == 0
        assert json.loads(p_a_ir.stdout)["unresolved"] == []

        p_a_run = _run_cli("run", src_aquadome, wd, "aquadome.topology")
        assert p_a_run.returncode == 0, p_a_run.stdout + p_a_run.stderr
        py_a_rt = _extract_runtime(p_a_run.stdout)
        assert "(Keeper, (8.0, 3.0))" in py_a_rt
        assert "[Update]" not in py_a_rt

        p_a_c = _run_cli("c", src_aquadome, wd, "aquadome.topology")
        assert p_a_c.returncode == 0 and p_a_c.stderr == ""
        c_a_run = _compile_and_run_c(gcc_path, p_a_c.stdout, wd, "aquadome")
        assert c_a_run.returncode == 0 and c_a_run.stdout == py_a_rt


if __name__ == "__main__":
    cases = [
        (
            "case1_syntax_desugaring_and_three_path_unresolved_visibility",
            test_case1_syntax_desugaring_and_three_path_unresolved_visibility,
        ),
        (
            "case2_observation_purity_static_check",
            test_case2_observation_purity_static_check,
        ),
        (
            "case3_intervention_input_point_traversal",
            test_case3_intervention_input_point_traversal,
        ),
        (
            "case4_bypass_prohibition_dual_layer",
            test_case4_bypass_prohibition_dual_layer,
        ),
        (
            "case5_entry_point_restriction_runtime_and_cli",
            test_case5_entry_point_restriction_runtime_and_cli,
        ),
        (
            "case6_end_to_end_boundary_world_and_c_parity",
            test_case6_end_to_end_boundary_world_and_c_parity,
        ),
    ]
    for name, fn in cases:
        fn()
        print(f"  [PASS] {name}")
    print(f"boundary_v4: {len(cases)}/{len(cases)} cases passed")
