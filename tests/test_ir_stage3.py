#!/usr/bin/env python3
"""Stage 3 acceptance: Intermediate Representation (IR), round-trip, unresolved steps, CLI.

Criteria (STAGE3_AGY_SPEC.md):
1. examples 17/17 convert to IR and serialize via ir_to_jsonable / json.dumps
   (including semantically invalid examples 02, 07, 08, 10, 11, 12).
2. Round-trip match 17/17: reconstruct_paths(ir) matches normalize_ast_path(path).
3. Unresolved step enumeration on synthetic CRPG input lists exactly
   [process_input, update_quantum_states, resolve_events, render_state],
   excluding defined mappings (update) and builtins (init, end).
4. Existing regression tests stay unchanged and green.
5. `python3 topos.py ir examples/06_match.topology` outputs valid JSON with exit 0.

Run: python3 tests/test_ir_stage3.py  (or pytest)
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.lexer import Lexer  # noqa: E402
from src.parser import Parser  # noqa: E402
from src.ir import (  # noqa: E402
    BUILTIN_NAMES,
    Branch,
    BranchCase,
    Call,
    IRNode,
    IRProgram,
    IRSpace,
    StateDecl,
    Transition,
    ast_to_ir,
    collect_unresolved,
    ir_to_jsonable,
    normalize_ast_path,
    normalize_ast_paths,
    reconstruct_paths,
)

CRPG_SOURCE = """\
space GameSystem {
    properties {
        quantum_state: Topology<Boolean> = true
    }
    mapping update() {
        path {
            process_input -> update_quantum_states -> resolve_events -> render_state
        }
    }
    mapping main() {
        path {
            init -> update -> end
        }
    }
}
"""


def parse_source(source: str):
    return Parser(Lexer(source).tokenize()).parse_program()


def walk_ir(node):
    if isinstance(node, IRProgram):
        for s in node.spaces:
            yield from walk_ir(s)
    elif isinstance(node, IRNode):
        yield node
        for f in node.__dataclass_fields__.values():
            yield from walk_ir(getattr(node, f.name))
    elif isinstance(node, list):
        for x in node:
            yield from walk_ir(x)


def test_examples_ir_and_json():
    files = sorted((ROOT / "examples").glob("*.topology"))
    assert len(files) == 17
    total_nodes = 0
    for p in files:
        ast = parse_source(p.read_text(encoding="utf-8"))
        ir = ast_to_ir(ast)
        assert isinstance(ir, IRProgram), p.name
        nodes = list(walk_ir(ir))
        total_nodes += len(nodes)
        assert nodes, p.name
        assert all(n.line >= 1 and n.column >= 1 for n in nodes), p.name
        data = json.loads(json.dumps(ir_to_jsonable(ir), ensure_ascii=False))
        assert data["node"] == "IRProgram", p.name
        assert data["spaces"] and all(s["node"] == "IRSpace" for s in data["spaces"]), p.name
    return len(files), total_nodes


def test_examples_roundtrip():
    files = sorted((ROOT / "examples").glob("*.topology"))
    assert len(files) == 17
    matched = 0
    for p in files:
        ast = parse_source(p.read_text(encoding="utf-8"))
        ir = ast_to_ir(ast)
        reconstructed = reconstruct_paths(ir)
        expected = normalize_ast_paths(ast)
        assert reconstructed == expected, f"{p.name}: mismatch\n{reconstructed}\n!=\n{expected}"
        for space in ast:
            for member in space.members:
                assert reconstructed[space.name][member.name] == normalize_ast_path(member.path), (
                    p.name, space.name, member.name
                )
        matched += 1
    assert matched == 17
    return matched


def test_ir_structure_details():
    # Lambda embedded as anonymous Transition
    ast5 = parse_source((ROOT / "examples/05_lambda.topology").read_text(encoding="utf-8"))
    ir5 = ast_to_ir(ast5)
    main5 = ir5.spaces[0].transitions[0]
    assert main5.name == "main"
    assert main5.input_type is None and main5.output_type is None
    assert isinstance(main5.body[1], Transition)
    lam = main5.body[1]
    assert lam.name is None
    assert lam.input_type == "Qubit"
    assert lam.output_type is None
    assert len(lam.params) == 1 and lam.params[0].name == "q" and lam.params[0].type == "Qubit"
    assert isinstance(lam.body[0], Call) and lam.body[0].name == "Measurement"

    # Match converted to Branch
    ast6 = parse_source((ROOT / "examples/06_match.topology").read_text(encoding="utf-8"))
    ir6 = ast_to_ir(ast6)
    main6 = [t for t in ir6.spaces[0].transitions if t.name == "main"][0]
    assert isinstance(main6.body[1], Branch)
    br = main6.body[1]
    assert br.target == "q"
    assert [c.value for c in br.cases] == ["0", "1", "_"]
    assert all(isinstance(c, BranchCase) for c in br.cases)

    # Mapping-level properties -> Transition.states, param -> input_type
    ast4 = parse_source((ROOT / "examples/04_scoping.topology").read_text(encoding="utf-8"))
    ir4 = ast_to_ir(ast4)
    sub4 = [t for t in ir4.spaces[0].transitions if t.name == "sub_task"][0]
    assert sub4.input_type == "Qubit"
    assert sub4.output_type is None
    assert len(sub4.states) == 1 and isinstance(sub4.states[0], StateDecl)
    assert sub4.states[0].name == "local_id" and sub4.states[0].type == "Number"

    # Explicit source/target and product-type grouping
    ast13 = parse_source((ROOT / "examples/13_lexer_model.topology").read_text(encoding="utf-8"))
    ir13 = ast_to_ir(ast13)
    nt = [t for t in ir13.spaces[0].transitions if t.name == "next_token"][0]
    assert nt.input_type == "SourceStream * Position"
    assert nt.output_type == "(SourceStream * Position) * LexedToken"
    pair_call = nt.body[0]
    assert isinstance(pair_call, Call) and pair_call.name == "pair"
    assert isinstance(pair_call.args[1], Call) and pair_call.args[1].name == "token"


def test_unresolved_crpg_synthetic():
    ast = parse_source(CRPG_SOURCE)
    ir = ast_to_ir(ast)
    unresolved = collect_unresolved(ir)
    names = [u["step"] for u in unresolved]
    expected = [
        "process_input",
        "update_quantum_states",
        "resolve_events",
        "render_state",
    ]
    assert names == expected, f"got {names}, expected {expected}"
    assert "update" not in names
    assert "init" not in names
    assert "end" not in names
    for item in unresolved:
        assert item["space"] == "GameSystem"
        assert item["mapping"] == "update"
        assert item["line"] >= 1 and item["column"] >= 1
    assert {"init", "end", "Measurement", "fst", "snd", "pair"} <= BUILTIN_NAMES
    return names


def test_unresolved_nested_in_branch_lambda_and_args():
    src = """\
space Nested {
    mapping helper() { path { init } }
    mapping main(x: Number) {
        path {
            (y: Number) { path { unknown_in_lambda } } ->
            match (x) {
                "0" -> { path { pair(unknown_arg_call(x), helper) } }
                _ -> { path { end } }
            }
        }
    }
}
"""
    ir = ast_to_ir(parse_source(src))
    names = [u["step"] for u in collect_unresolved(ir)]
    assert names == ["unknown_in_lambda", "unknown_arg_call"], names


def test_cli_ir_command():
    proc = subprocess.run(
        [sys.executable, "topos.py", "ir", "examples/06_match.topology"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ir"]["node"] == "IRProgram"
    assert data["unresolved"] == []

    # Semantically invalid example must still produce IR with exit 0
    proc_sem = subprocess.run(
        [sys.executable, "topos.py", "ir", "examples/02_euler_check.topology"],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    assert proc_sem.returncode == 0, proc_sem.stderr
    data_sem = json.loads(proc_sem.stdout)
    assert data_sem["ir"]["node"] == "IRProgram"


if __name__ == "__main__":
    n_files, n_nodes = test_examples_ir_and_json()
    n_rt = test_examples_roundtrip()
    test_ir_structure_details()
    unresolved_names = test_unresolved_crpg_synthetic()
    test_unresolved_nested_in_branch_lambda_and_args()
    test_cli_ir_command()
    print(
        f"stage3: examples IR+JSON {n_files}/17 ({n_nodes} IR nodes), "
        f"roundtrip {n_rt}/17, CRPG unresolved {len(unresolved_names)}/4 "
        f"{unresolved_names}, CLI ir OK"
    )
