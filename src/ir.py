"""TOPOS-Ξ Intermediate Representation (Stage 3).

Normalizes Stage 2 AST into 4 core IR node types:
- StateDecl: space/mapping property declarations and transition parameters
- Transition: named mappings and anonymous lambda transitions
- Branch: match expressions (with BranchCase arms)
- Call: path steps (both MappingCall and bare string steps) and nested calls

Container types:
- IRProgram: top-level container holding IRSpace list
- IRSpace: per-space container holding StateDecl list and Transition list

Conversion depends strictly on the AST (never on SemanticAnalyzer).
"""
from dataclasses import dataclass, field, is_dataclass
from typing import Any, Dict, FrozenSet, List, Optional

try:
    from .ast_nodes import (
        TypeExpr, PropertyDef, InvariantDecl, Parameter, MappingCall,
        LambdaMapping, MatchCase, MatchExpr, MappingDef, SpaceDef,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ast_nodes import (
        TypeExpr, PropertyDef, InvariantDecl, Parameter, MappingCall,
        LambdaMapping, MatchCase, MatchExpr, MappingDef, SpaceDef,
    )


# Builtin step/call names explicitly special-cased in src/compiler.py:
# - init:        SemanticAnalyzer.analyze_path (L236, L239, L249)
# - fst:         SemanticAnalyzer.analyze_path (L207),
#                Interpreter._evaluate_arg (L317), Interpreter.execute_path (L424)
# - snd:         SemanticAnalyzer.analyze_path (L207),
#                Interpreter._evaluate_arg (L320), Interpreter.execute_path (L427)
# - pair:        SemanticAnalyzer.analyze_path (L212),
#                Interpreter._evaluate_arg (L313), Interpreter.execute_path (L430)
# - Measurement: Interpreter.execute_path (L431)
# - token:       Interpreter._evaluate_arg (L327)
# - init_pos:    Interpreter._evaluate_arg (L331)
# - read_char:   Interpreter._evaluate_arg (L336)
# - advance_pos: Interpreter._evaluate_arg (L340)
COMPILER_BUILTIN_NAMES: FrozenSet[str] = frozenset({
    "init",
    "fst",
    "snd",
    "pair",
    "Measurement",
    "token",
    "init_pos",
    "read_char",
    "advance_pos",
})

# Path terminator specified as builtin in Stage 3 spec §3/§5 (no explicit branch
# in src/compiler.py; passes through as a no-op, see core-freeze.md §4 #2).
CONVENTIONAL_BUILTIN_NAMES: FrozenSet[str] = frozenset({
    "end",
})

BUILTIN_NAMES: FrozenSet[str] = COMPILER_BUILTIN_NAMES | CONVENTIONAL_BUILTIN_NAMES


@dataclass(kw_only=True)
class IRNode:
    line: int = 0
    column: int = 0


@dataclass
class StateDecl(IRNode):
    name: str
    type: str
    default: Optional[Any] = None  # None | str | Call


@dataclass
class Call(IRNode):
    name: str
    args: List[Any] = field(default_factory=list)  # List[str | Call]


@dataclass
class BranchCase(IRNode):
    value: str
    steps: List[IRNode] = field(default_factory=list)


@dataclass
class Branch(IRNode):
    target: str
    cases: List[BranchCase] = field(default_factory=list)


@dataclass
class IRInvariant(IRNode):
    predicate: Optional[str] = None
    args: List[Any] = field(default_factory=list)  # List[str | Call]
    left: Optional[Any] = None  # None | str | Call
    op: Optional[str] = None
    right: Optional[Any] = None  # None | str | Call
    text: str = ""


@dataclass
class Transition(IRNode):
    name: Optional[str]  # None for anonymous lambda transitions
    input_type: Optional[str] = None
    output_type: Optional[str] = None
    params: List[StateDecl] = field(default_factory=list)
    states: List[StateDecl] = field(default_factory=list)
    body: List[IRNode] = field(default_factory=list)
    invariants: List[IRInvariant] = field(default_factory=list)


@dataclass
class IRSpace(IRNode):
    name: str
    states: List[StateDecl] = field(default_factory=list)
    transitions: List[Transition] = field(default_factory=list)
    invariants: List[IRInvariant] = field(default_factory=list)


@dataclass
class IRProgram:
    spaces: List[IRSpace] = field(default_factory=list)


def format_type(type_expr: Optional[TypeExpr]) -> Optional[str]:
    """Format an AST TypeExpr into its canonical string representation."""
    if type_expr is None:
        return None
    if type_expr.name == "*":
        left = format_type(type_expr.params[0])
        right = format_type(type_expr.params[1])
        if type_expr.params[0].name == "*":
            left = f"({left})"
        return f"{left} * {right}"
    if type_expr.params:
        inner = ", ".join(format_type(p) for p in type_expr.params)
        return f"{type_expr.name}<{inner}>"
    return type_expr.name


def _input_type_from_params(params: List[Parameter]) -> Optional[str]:
    if not params:
        return None
    if len(params) == 1:
        return format_type(params[0].type)
    return ", ".join(format_type(p.type) for p in params)


def _convert_call(node: MappingCall) -> Call:
    args = [
        _convert_call(arg) if isinstance(arg, MappingCall) else arg
        for arg in node.args
    ]
    return Call(name=node.name, args=args, line=node.line, column=node.column)


def _convert_property(prop: PropertyDef) -> StateDecl:
    default = (
        _convert_call(prop.default)
        if isinstance(prop.default, MappingCall)
        else prop.default
    )
    return StateDecl(
        name=prop.name,
        type=format_type(prop.type),
        default=default,
        line=prop.line,
        column=prop.column,
    )


def _convert_param(param: Parameter) -> StateDecl:
    return StateDecl(
        name=param.name,
        type=format_type(param.type),
        default=None,
        line=param.line,
        column=param.column,
    )


def _convert_steps(steps: List[Any], fallback_line: int, fallback_col: int) -> List[IRNode]:
    out: List[IRNode] = []
    for step in steps:
        if isinstance(step, MappingCall):
            out.append(_convert_call(step))
        elif isinstance(step, MatchExpr):
            cases = [
                BranchCase(
                    value=case.value,
                    steps=_convert_steps(case.path, case.line, case.column),
                    line=case.line,
                    column=case.column,
                )
                for case in step.cases
            ]
            out.append(Branch(
                target=step.target,
                cases=cases,
                line=step.line,
                column=step.column,
            ))
        elif isinstance(step, LambdaMapping):
            out.append(Transition(
                name=None,
                input_type=_input_type_from_params(step.params),
                output_type=None,
                params=[_convert_param(p) for p in step.params],
                states=[],
                body=_convert_steps(step.path, step.line, step.column),
                line=step.line,
                column=step.column,
            ))
        elif isinstance(step, str):
            # Stage 2 AST represents bare path steps as plain str without
            # individual token positions; inherit enclosing AST node position.
            out.append(Call(
                name=step,
                args=[],
                line=fallback_line,
                column=fallback_col,
            ))
        else:
            raise TypeError(f"Unsupported AST path step: {type(step).__name__}")
    return out


def _convert_invariant_val(val: Any) -> Any:
    if isinstance(val, MappingCall):
        return _convert_call(val)
    return val


def _convert_invariant(inv: InvariantDecl) -> IRInvariant:
    return IRInvariant(
        predicate=inv.predicate,
        args=[_convert_invariant_val(a) for a in inv.args],
        left=_convert_invariant_val(inv.left),
        op=inv.op,
        right=_convert_invariant_val(inv.right),
        text=inv.text,
        line=inv.line,
        column=inv.column,
    )


def _convert_mapping(node: MappingDef) -> Transition:
    if node.source is not None:
        input_type = format_type(node.source)
    else:
        input_type = _input_type_from_params(node.params)
    output_type = format_type(node.target) if node.target is not None else None
    return Transition(
        name=node.name,
        input_type=input_type,
        output_type=output_type,
        params=[_convert_param(p) for p in node.params],
        states=[_convert_property(p) for p in node.properties],
        body=_convert_steps(node.path, node.line, node.column),
        invariants=[_convert_invariant(inv) for inv in node.invariants],
        line=node.line,
        column=node.column,
    )


def _convert_space(space: SpaceDef) -> IRSpace:
    states = [_convert_property(p) for p in space.properties]
    transitions: List[Transition] = []
    for member in space.members:
        if isinstance(member, MappingDef):
            transitions.append(_convert_mapping(member))
        else:
            raise TypeError(f"Unsupported SpaceDef member: {type(member).__name__}")
    return IRSpace(
        name=space.name,
        states=states,
        transitions=transitions,
        invariants=[_convert_invariant(inv) for inv in space.invariants],
        line=space.line,
        column=space.column,
    )


def ast_to_ir(program: List[SpaceDef]) -> IRProgram:
    """Convert a parsed AST (List[SpaceDef]) into an IRProgram."""
    return IRProgram(spaces=[_convert_space(s) for s in program])


def ir_to_jsonable(ir: Any) -> Any:
    """Convert IR node(s) to JSON-serializable dicts with a 'node' type tag."""
    if isinstance(ir, IRNode):
        out = {"node": type(ir).__name__, "line": ir.line, "column": ir.column}
        for f in ir.__dataclass_fields__.values():
            if f.name in ("line", "column"):
                continue
            val = getattr(ir, f.name)
            if f.name == "invariants" and not val:
                continue
            out[f.name] = ir_to_jsonable(val)
        return out
    if isinstance(ir, IRProgram):
        return {
            "node": "IRProgram",
            "spaces": ir_to_jsonable(ir.spaces),
        }
    if isinstance(ir, (list, tuple)):
        return [ir_to_jsonable(x) for x in ir]
    if is_dataclass(ir):
        out = {"node": type(ir).__name__}
        for f in ir.__dataclass_fields__.values():
            out[f.name] = ir_to_jsonable(getattr(ir, f.name))
        return out
    return ir


def _normalize_ast_arg(arg: Any) -> Any:
    if isinstance(arg, MappingCall):
        return {
            "kind": "call",
            "name": arg.name,
            "args": [_normalize_ast_arg(a) for a in arg.args],
        }
    return arg


def normalize_ast_path(path: List[Any]) -> List[Dict[str, Any]]:
    """Normalize an AST path into a canonical structure for IR round-trip comparison."""
    result: List[Dict[str, Any]] = []
    for step in path:
        if isinstance(step, MappingCall):
            result.append({
                "kind": "call",
                "name": step.name,
                "args": [_normalize_ast_arg(a) for a in step.args],
            })
        elif isinstance(step, MatchExpr):
            result.append({
                "kind": "match",
                "target": step.target,
                "cases": [
                    {"value": c.value, "path": normalize_ast_path(c.path)}
                    for c in step.cases
                ],
            })
        elif isinstance(step, LambdaMapping):
            result.append({
                "kind": "lambda",
                "params": [
                    {"name": p.name, "type": format_type(p.type)}
                    for p in step.params
                ],
                "path": normalize_ast_path(step.path),
            })
        elif isinstance(step, str):
            result.append({
                "kind": "call",
                "name": step,
                "args": [],
            })
        else:
            raise TypeError(f"Unsupported AST path step: {type(step).__name__}")
    return result


def normalize_ast_paths(program: List[SpaceDef]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Normalize paths for every space and mapping in an AST program."""
    out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for space in program:
        space_paths: Dict[str, List[Dict[str, Any]]] = {}
        for member in space.members:
            if isinstance(member, MappingDef):
                space_paths[member.name] = normalize_ast_path(member.path)
        out[space.name] = space_paths
    return out


def _reconstruct_ir_arg(arg: Any) -> Any:
    if isinstance(arg, Call):
        return {
            "kind": "call",
            "name": arg.name,
            "args": [_reconstruct_ir_arg(a) for a in arg.args],
        }
    return arg


def _reconstruct_ir_steps(steps: List[IRNode]) -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for step in steps:
        if isinstance(step, Call):
            result.append({
                "kind": "call",
                "name": step.name,
                "args": [_reconstruct_ir_arg(a) for a in step.args],
            })
        elif isinstance(step, Branch):
            result.append({
                "kind": "match",
                "target": step.target,
                "cases": [
                    {"value": c.value, "path": _reconstruct_ir_steps(c.steps)}
                    for c in step.cases
                ],
            })
        elif isinstance(step, Transition):
            result.append({
                "kind": "lambda",
                "params": [
                    {"name": p.name, "type": p.type}
                    for p in step.params
                ],
                "path": _reconstruct_ir_steps(step.body),
            })
        else:
            raise TypeError(f"Unsupported IR step: {type(step).__name__}")
    return result


def reconstruct_paths(ir: IRProgram) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Reconstruct normalized path structures per space and mapping from IR."""
    out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for space in ir.spaces:
        space_paths: Dict[str, List[Dict[str, Any]]] = {}
        for tr in space.transitions:
            if tr.name is not None:
                space_paths[tr.name] = _reconstruct_ir_steps(tr.body)
        out[space.name] = space_paths
    return out


def collect_unresolved(ir: IRProgram) -> List[Dict[str, Any]]:
    """List path Call steps whose names are neither defined mappings nor builtins.

    Resolvable names:
    - Any named Transition defined in the same IRProgram
    - Names in BUILTIN_NAMES (extracted from src/compiler.py + 'end')

    Returns a list of dicts with keys: space, mapping, step, line, column.
    """
    defined_mappings = {
        tr.name
        for space in ir.spaces
        for tr in space.transitions
        if tr.name is not None
    }
    resolved = defined_mappings | BUILTIN_NAMES
    unresolved: List[Dict[str, Any]] = []

    def check_call(space_name: str, mapping_name: str, call: Call) -> None:
        if call.name not in resolved:
            unresolved.append({
                "space": space_name,
                "mapping": mapping_name,
                "step": call.name,
                "line": call.line,
                "column": call.column,
            })
        for arg in call.args:
            if isinstance(arg, Call):
                check_call(space_name, mapping_name, arg)

    def walk_steps(space_name: str, mapping_name: str, steps: List[IRNode]) -> None:
        for step in steps:
            if isinstance(step, Call):
                check_call(space_name, mapping_name, step)
            elif isinstance(step, Branch):
                for case in step.cases:
                    walk_steps(space_name, mapping_name, case.steps)
            elif isinstance(step, Transition):
                walk_steps(space_name, mapping_name, step.body)

    for space in ir.spaces:
        for tr in space.transitions:
            if tr.name is not None:
                walk_steps(space.name, tr.name, tr.body)

    return unresolved
