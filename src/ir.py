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
import os
import re
from dataclasses import dataclass, field, is_dataclass
from typing import Any, Dict, FrozenSet, List, Optional, Set

try:
    from .ast_nodes import (
        LiteralStr, TypeExpr, PropertyDef, InvariantDecl, Parameter, NamedArg, MappingCall,
        BinaryExpr, ComparisonExpr, UnaryExpr, PropertyUpdate, LambdaMapping, MatchCase, MatchExpr,
        MappingDef, UnknownDecl, ShapeDef, SpaceDef,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ast_nodes import (
        LiteralStr, TypeExpr, PropertyDef, InvariantDecl, Parameter, NamedArg, MappingCall,
        BinaryExpr, ComparisonExpr, UnaryExpr, PropertyUpdate, LambdaMapping, MatchCase, MatchExpr,
        MappingDef, UnknownDecl, ShapeDef, SpaceDef,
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

_STDLIB_NAMES_CACHE: Optional[FrozenSet[str]] = None


def _stdlib_names() -> FrozenSet[str]:
    """Load global stdlib entity/function names from src/stdlib/*.htf without SemanticAnalyzer."""
    global _STDLIB_NAMES_CACHE
    if _STDLIB_NAMES_CACHE is None:
        names: Set[str] = set()
        stdlib_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stdlib")
        try:
            entries = sorted(os.listdir(stdlib_dir))
        except OSError:
            entries = []
        for entry in entries:
            if not entry.endswith(".htf"):
                continue
            try:
                with open(os.path.join(stdlib_dir, entry), encoding="utf-8") as fh:
                    content = fh.read()
            except OSError:
                continue
            names.update(re.findall(r"\[ENTITY:\s*(\w+)\]", content))
            names.update(re.findall(r"\[FUNCTION:\s*(\w+)\]", content))
        _STDLIB_NAMES_CACHE = frozenset(names)
    return _STDLIB_NAMES_CACHE


@dataclass(kw_only=True)
class IRNode:
    line: int = 0
    column: int = 0


@dataclass
class StateDecl(IRNode):
    name: str
    type: str
    default: Optional[Any] = None  # None | str | Call
    qualified_name: Optional[str] = None


@dataclass
class IRNamedArg(IRNode):
    name: str
    value: Any  # str | Call


@dataclass
class Call(IRNode):
    name: str
    args: List[Any] = field(default_factory=list)  # List[str | Call | IRBinaryExpr | IRUnaryExpr | IRNamedArg]
    explicit_call: bool = False


@dataclass
class IRBinaryExpr(IRNode):
    op: str
    left: Any
    right: Any


@dataclass
class IRComparisonExpr(IRNode):
    op: str
    left: Any
    right: Any


@dataclass
class IRUnaryExpr(IRNode):
    op: str
    operand: Any


@dataclass
class StateUpdate(IRNode):
    target: str
    value: Any  # str | Call | IRBinaryExpr | IRUnaryExpr


@dataclass
class BranchCase(IRNode):
    value: str
    steps: List[IRNode] = field(default_factory=list)


@dataclass
class Branch(IRNode):
    target: Any  # str or IRComparisonExpr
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
    qualified_name: Optional[str] = None
    transitions: List['Transition'] = field(default_factory=list)
    is_observation: bool = False
    boundary_only: bool = False


@dataclass
class IRUnknown(IRNode):
    name: str
    qualified_name: Optional[str] = None
    params: List[StateDecl] = field(default_factory=list)


@dataclass
class IRShape(IRNode):
    name: str
    states: List[StateDecl] = field(default_factory=list)
    transitions: List[Transition] = field(default_factory=list)
    shapes: List['IRShape'] = field(default_factory=list)
    unknowns: List[IRUnknown] = field(default_factory=list)
    invariants: List[IRInvariant] = field(default_factory=list)
    qualified_name: Optional[str] = None
    is_boundary: bool = False
    is_dynamic: bool = False


@dataclass
class IRSpace(IRNode):
    name: str
    states: List[StateDecl] = field(default_factory=list)
    transitions: List[Transition] = field(default_factory=list)
    shapes: List[IRShape] = field(default_factory=list)
    unknowns: List[IRUnknown] = field(default_factory=list)
    invariants: List[IRInvariant] = field(default_factory=list)
    qualified_name: Optional[str] = None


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


def _convert_expr(expr: Any) -> Any:
    if isinstance(expr, MappingCall):
        return _convert_call(expr)
    if isinstance(expr, BinaryExpr):
        return IRBinaryExpr(
            op=expr.op,
            left=_convert_expr(expr.left),
            right=_convert_expr(expr.right),
            line=expr.line,
            column=expr.column,
        )
    if isinstance(expr, ComparisonExpr):
        return IRComparisonExpr(
            op=expr.op,
            left=_convert_expr(expr.left),
            right=_convert_expr(expr.right),
            line=expr.line,
            column=expr.column,
        )
    if isinstance(expr, UnaryExpr):
        return IRUnaryExpr(
            op=expr.op,
            operand=_convert_expr(expr.operand),
            line=expr.line,
            column=expr.column,
        )
    return expr


def _convert_arg(arg: Any) -> Any:
    if isinstance(arg, NamedArg):
        return IRNamedArg(
            name=arg.name,
            value=_convert_expr(arg.value),
            line=arg.line,
            column=arg.column,
        )
    return _convert_expr(arg)


def _convert_call(node: MappingCall) -> Call:
    args = [_convert_arg(arg) for arg in node.args]
    return Call(
        name=node.name, args=args, explicit_call=True, line=node.line, column=node.column
    )


def _convert_property(prop: PropertyDef, owner_qname: Optional[str] = None) -> StateDecl:
    default = _convert_expr(prop.default)
    qname = prop.qualified_name or (f"{owner_qname}.{prop.name}" if owner_qname else None)
    return StateDecl(
        name=prop.name,
        type=format_type(prop.type),
        default=default,
        qualified_name=qname,
        line=prop.line,
        column=prop.column,
    )


def _convert_param(param: Parameter, owner_qname: Optional[str] = None) -> StateDecl:
    qname = param.qualified_name or (f"{owner_qname}.{param.name}" if owner_qname else None)
    return StateDecl(
        name=param.name,
        type=format_type(param.type),
        default=None,
        qualified_name=qname,
        line=param.line,
        column=param.column,
    )


def _convert_steps(steps: List[Any], fallback_line: int, fallback_col: int) -> List[IRNode]:
    out: List[IRNode] = []
    for step in steps:
        if isinstance(step, MappingCall):
            out.append(_convert_call(step))
        elif isinstance(step, (BinaryExpr, ComparisonExpr, UnaryExpr)):
            out.append(_convert_expr(step))
        elif isinstance(step, PropertyUpdate):
            val = _convert_expr(step.value)
            out.append(StateUpdate(
                target=step.target,
                value=val,
                line=step.line,
                column=step.column,
            ))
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
                target=_convert_expr(step.target),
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
            s_line = getattr(step, "line", 0) or fallback_line
            s_col = getattr(step, "column", 0) or fallback_col
            out.append(Call(
                name=step,
                args=[],
                line=s_line,
                column=s_col,
            ))
        else:
            raise TypeError(f"Unsupported AST path step: {type(step).__name__}")
    return out


def _convert_invariant_val(val: Any) -> Any:
    return _convert_expr(val)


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


def _convert_mapping(node: MappingDef, owner_qname: Optional[str] = None) -> Transition:
    if node.source is not None:
        input_type = format_type(node.source)
    else:
        input_type = _input_type_from_params(node.params)
    output_type = format_type(node.target) if node.target is not None else None
    tr_qname = node.qualified_name or (f"{owner_qname}.{node.name}" if owner_qname else node.name)
    nested_transitions = [_convert_mapping(sub, tr_qname) for sub in node.members]
    return Transition(
        name=node.name,
        input_type=input_type,
        output_type=output_type,
        params=[_convert_param(p, tr_qname) for p in node.params],
        states=[_convert_property(p, tr_qname) for p in node.properties],
        body=_convert_steps(node.path, node.line, node.column),
        invariants=[_convert_invariant(inv) for inv in node.invariants],
        qualified_name=tr_qname,
        transitions=nested_transitions,
        is_observation=node.is_observation,
        boundary_only=node.boundary_only,
        line=node.line,
        column=node.column,
    )


def _convert_unknown(unk: UnknownDecl, parent_qname: str) -> IRUnknown:
    qname = unk.qualified_name or f"{parent_qname}.{unk.name}"
    return IRUnknown(
        name=unk.name,
        qualified_name=qname,
        params=[_convert_param(p, qname) for p in unk.params],
        line=unk.line,
        column=unk.column,
    )


def _convert_shape(shape: ShapeDef, parent_qname: str) -> IRShape:
    shape_qname = shape.qualified_name or f"{parent_qname}.{shape.name}"
    states = [_convert_property(p, shape_qname) for p in shape.properties]
    transitions: List[Transition] = []
    shapes: List[IRShape] = []
    unknowns: List[IRUnknown] = []
    for member in shape.members:
        if isinstance(member, MappingDef):
            transitions.append(_convert_mapping(member, shape_qname))
        elif isinstance(member, ShapeDef):
            shapes.append(_convert_shape(member, shape_qname))
        elif isinstance(member, UnknownDecl):
            unknowns.append(_convert_unknown(member, shape_qname))
        else:
            raise TypeError(f"Unsupported ShapeDef member: {type(member).__name__}")
    return IRShape(
        name=shape.name,
        states=states,
        transitions=transitions,
        shapes=shapes,
        unknowns=unknowns,
        invariants=[_convert_invariant(inv) for inv in shape.invariants],
        qualified_name=shape_qname,
        is_boundary=shape.is_boundary,
        is_dynamic=shape.is_dynamic,
        line=shape.line,
        column=shape.column,
    )


def _convert_space(space: SpaceDef) -> IRSpace:
    space_qname = space.qualified_name or space.name
    states = [_convert_property(p, space_qname) for p in space.properties]
    transitions: List[Transition] = []
    shapes: List[IRShape] = []
    unknowns: List[IRUnknown] = []
    for member in space.members:
        if isinstance(member, MappingDef):
            transitions.append(_convert_mapping(member, space_qname))
        elif isinstance(member, ShapeDef):
            shapes.append(_convert_shape(member, space_qname))
        elif isinstance(member, UnknownDecl):
            unknowns.append(_convert_unknown(member, space_qname))
        else:
            raise TypeError(f"Unsupported SpaceDef member: {type(member).__name__}")
    return IRSpace(
        name=space.name,
        states=states,
        transitions=transitions,
        shapes=shapes,
        unknowns=unknowns,
        invariants=[_convert_invariant(inv) for inv in space.invariants],
        qualified_name=space_qname,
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
            if f.name == "qualified_name" and val is None:
                continue
            if f.name == "shapes" and not val:
                continue
            if f.name == "unknowns" and not val:
                continue
            if f.name == "transitions" and isinstance(ir, Transition) and not val:
                continue
            if f.name == "params" and isinstance(ir, IRUnknown) and not val:
                continue
            if f.name == "explicit_call":
                continue
            if f.name in ("is_boundary", "is_dynamic", "is_observation", "boundary_only") and not val:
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
    if isinstance(arg, NamedArg):
        return {
            "kind": "named_arg",
            "name": arg.name,
            "value": _normalize_ast_arg(arg.value),
        }
    if isinstance(arg, MappingCall):
        return {
            "kind": "call",
            "name": arg.name,
            "args": [_normalize_ast_arg(a) for a in arg.args],
        }
    if isinstance(arg, BinaryExpr):
        return {
            "kind": "binary",
            "op": arg.op,
            "left": _normalize_ast_arg(arg.left),
            "right": _normalize_ast_arg(arg.right),
        }
    if isinstance(arg, ComparisonExpr):
        return {
            "kind": "comparison",
            "op": arg.op,
            "left": _normalize_ast_arg(arg.left),
            "right": _normalize_ast_arg(arg.right),
        }
    if isinstance(arg, UnaryExpr):
        return {
            "kind": "unary",
            "op": arg.op,
            "operand": _normalize_ast_arg(arg.operand),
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
        elif isinstance(step, (BinaryExpr, ComparisonExpr, UnaryExpr)):
            result.append(_normalize_ast_arg(step))
        elif isinstance(step, PropertyUpdate):
            result.append({
                "kind": "update",
                "target": step.target,
                "value": _normalize_ast_arg(step.value),
            })
        elif isinstance(step, MatchExpr):
            result.append({
                "kind": "match",
                "target": _normalize_ast_arg(step.target),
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


def _collect_ast_mapping_paths(
    m: MappingDef, prefix: str, target: Dict[str, List[Dict[str, Any]]]
) -> None:
    key = f"{prefix}.{m.name}" if prefix else m.name
    target[key] = normalize_ast_path(m.path)
    for sub in m.members:
        _collect_ast_mapping_paths(sub, key, target)


def _collect_ast_container_paths(
    node: Any, qname: str, out: Dict[str, Dict[str, List[Dict[str, Any]]]]
) -> None:
    container_paths: Dict[str, List[Dict[str, Any]]] = {}
    for member in node.members:
        if isinstance(member, MappingDef):
            _collect_ast_mapping_paths(member, "", container_paths)
    out[qname] = container_paths
    for member in node.members:
        if isinstance(member, ShapeDef):
            sub_qname = member.qualified_name or f"{qname}.{member.name}"
            _collect_ast_container_paths(member, sub_qname, out)


def normalize_ast_paths(program: List[SpaceDef]) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Normalize paths for every space, shape, and mapping (including nested) in an AST program."""
    out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for space in program:
        qname = space.qualified_name or space.name
        _collect_ast_container_paths(space, qname, out)
    return out


def _reconstruct_ir_arg(arg: Any) -> Any:
    if isinstance(arg, IRNamedArg):
        return {
            "kind": "named_arg",
            "name": arg.name,
            "value": _reconstruct_ir_arg(arg.value),
        }
    if isinstance(arg, Call):
        return {
            "kind": "call",
            "name": arg.name,
            "args": [_reconstruct_ir_arg(a) for a in arg.args],
        }
    if isinstance(arg, IRBinaryExpr):
        return {
            "kind": "binary",
            "op": arg.op,
            "left": _reconstruct_ir_arg(arg.left),
            "right": _reconstruct_ir_arg(arg.right),
        }
    if isinstance(arg, IRComparisonExpr):
        return {
            "kind": "comparison",
            "op": arg.op,
            "left": _reconstruct_ir_arg(arg.left),
            "right": _reconstruct_ir_arg(arg.right),
        }
    if isinstance(arg, IRUnaryExpr):
        return {
            "kind": "unary",
            "op": arg.op,
            "operand": _reconstruct_ir_arg(arg.operand),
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
        elif isinstance(step, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
            result.append(_reconstruct_ir_arg(step))
        elif isinstance(step, StateUpdate):
            result.append({
                "kind": "update",
                "target": step.target,
                "value": _reconstruct_ir_arg(step.value),
            })
        elif isinstance(step, Branch):
            result.append({
                "kind": "match",
                "target": _reconstruct_ir_arg(step.target),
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


def _collect_ir_transition_paths(
    tr: Transition, prefix: str, target: Dict[str, List[Dict[str, Any]]]
) -> None:
    if tr.name is None:
        return
    key = f"{prefix}.{tr.name}" if prefix else tr.name
    target[key] = _reconstruct_ir_steps(tr.body)
    for sub in tr.transitions:
        _collect_ir_transition_paths(sub, key, target)


def _collect_ir_container_paths(
    container: Any, qname: str, out: Dict[str, Dict[str, List[Dict[str, Any]]]]
) -> None:
    container_paths: Dict[str, List[Dict[str, Any]]] = {}
    for tr in container.transitions:
        _collect_ir_transition_paths(tr, "", container_paths)
    out[qname] = container_paths
    for sh in container.shapes:
        sub_qname = sh.qualified_name or f"{qname}.{sh.name}"
        _collect_ir_container_paths(sh, sub_qname, out)


def reconstruct_paths(ir: IRProgram) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
    """Reconstruct normalized path structures per space, shape, and mapping from IR."""
    out: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
    for space in ir.spaces:
        qname = space.qualified_name or space.name
        _collect_ir_container_paths(space, qname, out)
    return out


def collect_unresolved(ir: IRProgram) -> List[Dict[str, Any]]:
    """List declared unknowns (declarations + usages) and undeclared unresolved path steps.

    v4 Stage 3 (Axiom 8 / Decision 7):
    - Every declared `unknown <name>` in any space/shape is enumerated with its
      qualified name, line, and column (kind='unknown_decl', declared=True).
    - Every path step referencing a declared unknown (locally or by qualified
      name) is enumerated with its full qualified name, line, and column
      (kind='unknown_usage', declared=True).
    - Any remaining path Call step whose name does not resolve to a local/qualified
      mapping, local/owning-container state/parameter, space/shape type, builtin,
      or stdlib entity/function is enumerated as kind='undeclared', declared=False.

    Returns a list of dicts containing keys:
      kind, space, mapping, step, qualified_name, declared, line, column.
    """
    space_names: Set[str] = set()
    shape_qnames: Set[str] = set()
    dynamic_shape_qnames: Set[str] = set()
    dynamic_shape_parents: Dict[str, str] = {}
    container_dynamic_shapes: Dict[str, Dict[str, str]] = {}
    species_mappings: Dict[str, FrozenSet[str]] = {}
    species_props: Dict[str, FrozenSet[str]] = {}
    qualified_mappings: Set[str] = set()
    qualified_mapping_outputs: Dict[str, Optional[str]] = {}
    qualified_unknowns: Dict[str, IRUnknown] = {}
    container_unknowns: Dict[str, Dict[str, IRUnknown]] = {}
    container_states: Dict[str, FrozenSet[str]] = {}
    container_state_types: Dict[str, Dict[str, str]] = {}
    container_shapes: Dict[str, FrozenSet[str]] = {}
    stdlib_names = _stdlib_names()

    def register_tr(tr: Transition, owner_qname: str, allow_static_call: bool = True) -> None:
        if tr.name is None:
            return
        qn = tr.qualified_name or f"{owner_qname}.{tr.name}"
        if allow_static_call:
            qualified_mappings.add(qn)
            qualified_mapping_outputs[qn] = tr.output_type
        for sub in tr.transitions:
            register_tr(sub, qn, allow_static_call=allow_static_call)

    def register_container(container: Any, qname: str, is_dynamic_container: bool = False) -> None:
        container_states[qname] = frozenset(st.name for st in container.states)
        container_state_types[qname] = {st.name: st.type for st in container.states}
        container_shapes[qname] = frozenset(
            sh.name for sh in container.shapes if not sh.is_dynamic
        )
        dyn_map: Dict[str, str] = {}
        for sh in container.shapes:
            if sh.is_dynamic:
                sh_qname = sh.qualified_name or f"{qname}.{sh.name}"
                dyn_map[sh.name] = sh_qname
                dynamic_shape_qnames.add(sh_qname)
                dynamic_shape_parents[sh_qname] = qname
                species_mappings[sh_qname] = frozenset(
                    tr.name for tr in sh.transitions if tr.name is not None
                )
                species_props[sh_qname] = frozenset(st.name for st in sh.states)
        container_dynamic_shapes[qname] = dyn_map
        u_map: Dict[str, IRUnknown] = {}
        for unk in container.unknowns:
            uqn = unk.qualified_name or f"{qname}.{unk.name}"
            u_map[unk.name] = unk
            qualified_unknowns[uqn] = unk
        container_unknowns[qname] = u_map
        for tr in container.transitions:
            register_tr(tr, qname, allow_static_call=not is_dynamic_container)
        for sh in container.shapes:
            sh_qname = sh.qualified_name or f"{qname}.{sh.name}"
            if not sh.is_dynamic:
                shape_qnames.add(sh_qname)
            register_container(sh, sh_qname, is_dynamic_container=sh.is_dynamic)

    for space in ir.spaces:
        sq = space.qualified_name or space.name
        space_names.add(sq)
        register_container(space, sq)

    def extract_ref_species(type_str: Optional[str], owner_qname: Optional[str]) -> Optional[str]:
        if not type_str or not isinstance(type_str, str):
            return None
        s = type_str.strip()
        if not (s.startswith("Ref<") and s.endswith(">")):
            return None
        inner = s[4:-1].strip()
        if "." in inner:
            return inner if inner in dynamic_shape_qnames else None
        if owner_qname is not None:
            return container_dynamic_shapes.get(owner_qname, {}).get(inner)
        return None

    def extract_list_ref_species(type_str: Optional[str], owner_qname: Optional[str]) -> Optional[str]:
        if not type_str or not isinstance(type_str, str):
            return None
        s = type_str.strip()
        if not (s.startswith("List<") and s.endswith(">")):
            return None
        return extract_ref_species(s[5:-1].strip(), owner_qname)

    def resolve_owned_species_arg(arg: Any, owner_qname: Optional[str]) -> Optional[str]:
        if owner_qname is None or not isinstance(arg, str) or isinstance(arg, LiteralStr):
            return None
        dyn_map = container_dynamic_shapes.get(owner_qname, {})
        if "." in arg:
            prefix = f"{owner_qname}."
            if arg.startswith(prefix):
                local_sp = arg[len(prefix):]
                if "." not in local_sp and local_sp in dyn_map:
                    return dyn_map[local_sp]
            return None
        return dyn_map.get(arg)

    def infer_list_expr_species(
        expr: Any,
        owner_qname: Optional[str],
        list_ref_var_species: Dict[str, str],
    ) -> Optional[str]:
        if isinstance(expr, Call):
            if expr.name == "instances_of" and expr.explicit_call and len(expr.args) == 1:
                return resolve_owned_species_arg(expr.args[0], owner_qname)
            tr_q = expr.name if "." in expr.name else (
                f"{owner_qname}.{expr.name}" if owner_qname else expr.name
            )
            out_t = qualified_mapping_outputs.get(tr_q)
            if out_t is not None:
                tr_owner = tr_q.rsplit(".", 1)[0] if "." in tr_q else owner_qname
                return extract_list_ref_species(out_t, tr_owner)
            return None
        if isinstance(expr, str) and not isinstance(expr, LiteralStr):
            sp = list_ref_var_species.get(expr)
            if sp is not None:
                return sp
            if owner_qname is not None and expr.startswith(f"{owner_qname}."):
                local_p = expr[len(owner_qname) + 1:]
                if "." not in local_p:
                    return list_ref_var_species.get(local_p)
        return None

    unresolved: List[Dict[str, Any]] = []

    def check_arg_expr(
        container_name: str,
        owner_container: Optional[str],
        mapping_name: str,
        arg: Any,
        fallback_line: int,
        fallback_col: int,
        local_mappings: FrozenSet[str],
        local_vars: FrozenSet[str],
        local_shapes: FrozenSet[str],
        local_unknowns: Dict[str, IRUnknown],
        ref_var_species: Dict[str, str],
        list_ref_var_species: Dict[str, str],
    ) -> None:
        if isinstance(arg, IRNamedArg):
            check_arg_expr(
                container_name, owner_container, mapping_name, arg.value,
                arg.line or fallback_line, arg.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
            return
        if isinstance(arg, (IRBinaryExpr, IRComparisonExpr)):
            check_arg_expr(
                container_name, owner_container, mapping_name, arg.left,
                arg.line or fallback_line, arg.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
            check_arg_expr(
                container_name, owner_container, mapping_name, arg.right,
                arg.line or fallback_line, arg.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
            return
        if isinstance(arg, IRUnaryExpr):
            check_arg_expr(
                container_name, owner_container, mapping_name, arg.operand,
                arg.line or fallback_line, arg.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
            return
        if isinstance(arg, Call):
            check_call(
                container_name, owner_container, mapping_name, arg,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
        elif isinstance(arg, str) and not isinstance(arg, LiteralStr):
            a_line = getattr(arg, "line", 0) or fallback_line
            a_col = getattr(arg, "column", 0) or fallback_col
            if "." in arg and arg in qualified_unknowns:
                unresolved.append({
                    "kind": "unknown_usage",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": arg,
                    "qualified_name": arg,
                    "declared": True,
                    "line": a_line,
                    "column": a_col,
                })
            elif "." not in arg and arg in local_unknowns:
                unk = local_unknowns[arg]
                uqn = unk.qualified_name or f"{owner_container}.{unk.name}"
                unresolved.append({
                    "kind": "unknown_usage",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": arg,
                    "qualified_name": uqn,
                    "declared": True,
                    "line": a_line,
                    "column": a_col,
                })

    def check_call(
        container_name: str,
        owner_container: Optional[str],
        mapping_name: str,
        call: Call,
        local_mappings: FrozenSet[str],
        local_vars: FrozenSet[str],
        local_shapes: FrozenSet[str],
        local_unknowns: Dict[str, IRUnknown],
        ref_var_species: Dict[str, str],
        list_ref_var_species: Dict[str, str],
    ) -> None:
        if not isinstance(call.name, LiteralStr):
            # Dynamic extension operators: spawn(Species, prop = val, ...), count_of(Species),
            # instances_of(Species), despawn(ref), for_each(list_expr, mapping, ...)
            if call.name == "spawn":
                sp_q = (
                    resolve_owned_species_arg(call.args[0], owner_container)
                    if (call.explicit_call and len(call.args) >= 1)
                    else None
                )
                if sp_q is not None:
                    for extra in call.args[1:]:
                        check_arg_expr(
                            container_name, owner_container, mapping_name, extra,
                            call.line, call.column,
                            local_mappings, local_vars, local_shapes, local_unknowns,
                            ref_var_species, list_ref_var_species,
                        )
                    return
                unresolved.append({
                    "kind": "undeclared",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": None,
                    "declared": False,
                    "line": call.line,
                    "column": call.column,
                })
                return
            if call.name == "instances_of":
                sp_q = (
                    resolve_owned_species_arg(call.args[0], owner_container)
                    if (call.explicit_call and len(call.args) == 1)
                    else None
                )
                if sp_q is not None:
                    return
                unresolved.append({
                    "kind": "undeclared",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": None,
                    "declared": False,
                    "line": call.line,
                    "column": call.column,
                })
                return
            if call.name == "count_of":
                sp_q = (
                    resolve_owned_species_arg(call.args[0], owner_container)
                    if (call.explicit_call and 1 <= len(call.args) <= 2)
                    else None
                )
                if sp_q is not None:
                    if len(call.args) == 2:
                        pred_vars = local_vars | species_props.get(sp_q, frozenset())
                        check_arith_expr(
                            container_name, owner_container, mapping_name, call.args[1],
                            call.line, call.column,
                            local_mappings, pred_vars, local_shapes, local_unknowns,
                            ref_var_species, list_ref_var_species,
                        )
                    return
                unresolved.append({
                    "kind": "undeclared",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": None,
                    "declared": False,
                    "line": call.line,
                    "column": call.column,
                })
                return
            if call.name == "select_one":
                sp_q = (
                    resolve_owned_species_arg(call.args[0], owner_container)
                    if (call.explicit_call and len(call.args) == 2)
                    else None
                )
                if sp_q is not None:
                    pred_vars = local_vars | species_props.get(sp_q, frozenset())
                    check_arith_expr(
                        container_name, owner_container, mapping_name, call.args[1],
                        call.line, call.column,
                        local_mappings, pred_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
                    return
                unresolved.append({
                    "kind": "undeclared",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": None,
                    "declared": False,
                    "line": call.line,
                    "column": call.column,
                })
                return
            if call.name == "for_each":
                if call.explicit_call and len(call.args) >= 2 and owner_container is not None:
                    check_arg_expr(
                        container_name, owner_container, mapping_name, call.args[0],
                        call.line, call.column,
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
                    sp_q = infer_list_expr_species(call.args[0], owner_container, list_ref_var_species)
                    target_arg = call.args[1]
                    target_ok = False
                    if (
                        sp_q is not None
                        and dynamic_shape_parents.get(sp_q) == owner_container
                        and isinstance(target_arg, str)
                        and not isinstance(target_arg, LiteralStr)
                    ):
                        if "." in target_arg:
                            if target_arg in qualified_mappings:
                                target_ok = True
                            elif target_arg.startswith(f"{sp_q}."):
                                m_part = target_arg[len(sp_q) + 1:]
                                if "." not in m_part and m_part in species_mappings.get(sp_q, frozenset()):
                                    target_ok = True
                        else:
                            if target_arg in species_mappings.get(sp_q, frozenset()) or target_arg in local_mappings:
                                target_ok = True
                    if not target_ok:
                        unresolved.append({
                            "kind": "undeclared",
                            "space": container_name,
                            "mapping": mapping_name,
                            "step": str(target_arg) if sp_q is not None else call.name,
                            "qualified_name": None,
                            "declared": False,
                            "line": getattr(target_arg, "line", 0) or call.line,
                            "column": getattr(target_arg, "column", 0) or call.column,
                        })
                    for extra in call.args[2:]:
                        check_arg_expr(
                            container_name, owner_container, mapping_name, extra,
                            call.line, call.column,
                            local_mappings, local_vars, local_shapes, local_unknowns,
                            ref_var_species, list_ref_var_species,
                        )
                    return
                unresolved.append({
                    "kind": "undeclared",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": None,
                    "declared": False,
                    "line": call.line,
                    "column": call.column,
                })
                return
            if call.name == "despawn" and call.explicit_call and len(call.args) == 1 and owner_container is not None:
                check_arg_expr(
                    container_name, owner_container, mapping_name, call.args[0],
                    call.line, call.column,
                    local_mappings, local_vars, local_shapes, local_unknowns,
                    ref_var_species, list_ref_var_species,
                )
                return

            if "." in call.name and call.name in qualified_unknowns:
                unresolved.append({
                    "kind": "unknown_usage",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": call.name,
                    "declared": True,
                    "line": call.line,
                    "column": call.column,
                })
            elif "." not in call.name and call.name in local_unknowns:
                unk = local_unknowns[call.name]
                uqn = unk.qualified_name or f"{owner_container}.{unk.name}"
                unresolved.append({
                    "kind": "unknown_usage",
                    "space": container_name,
                    "mapping": mapping_name,
                    "step": call.name,
                    "qualified_name": uqn,
                    "declared": True,
                    "line": call.line,
                    "column": call.column,
                })
            else:
                if call.name in BUILTIN_NAMES or call.name in ("true", "false", "_"):
                    is_resolved = True
                elif "." in call.name:
                    is_self_prop = (
                        owner_container is not None
                        and call.name.startswith(f"{owner_container}.")
                        and "." not in call.name[len(owner_container) + 1:]
                        and call.name[len(owner_container) + 1:] in container_states.get(owner_container, frozenset())
                    )
                    is_self_species_map = (
                        owner_container is not None
                        and owner_container in dynamic_shape_qnames
                        and call.name.startswith(f"{owner_container}.")
                        and "." not in call.name[len(owner_container) + 1:]
                        and call.name[len(owner_container) + 1:] in species_mappings.get(owner_container, frozenset())
                    )
                    is_ref_method = False
                    recv, meth = call.name.rsplit(".", 1)
                    sp_target = ref_var_species.get(recv)
                    if sp_target is None and owner_container is not None and recv.startswith(f"{owner_container}."):
                        local_p = recv[len(owner_container) + 1:]
                        if "." not in local_p:
                            sp_target = ref_var_species.get(local_p)
                    if sp_target is not None and meth in species_mappings.get(sp_target, frozenset()):
                        is_ref_method = True
                    is_resolved = (
                        call.name in qualified_mappings
                        or call.name in shape_qnames
                        or is_self_prop
                        or is_self_species_map
                        or is_ref_method
                    )
                else:
                    is_resolved = (
                        call.name in local_mappings
                        or call.name in local_vars
                        or call.name in local_shapes
                        or call.name in space_names
                        or call.name in stdlib_names
                    )
                if not is_resolved:
                    unresolved.append({
                        "kind": "undeclared",
                        "space": container_name,
                        "mapping": mapping_name,
                        "step": call.name,
                        "qualified_name": None,
                        "declared": False,
                        "line": call.line,
                        "column": call.column,
                    })
        for arg in call.args:
            check_arg_expr(
                container_name, owner_container, mapping_name, arg,
                call.line, call.column,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )

    def check_arith_expr(
        container_name: str,
        owner_container: Optional[str],
        mapping_name: str,
        expr: Any,
        fallback_line: int,
        fallback_col: int,
        local_mappings: FrozenSet[str],
        local_vars: FrozenSet[str],
        local_shapes: FrozenSet[str],
        local_unknowns: Dict[str, IRUnknown],
        ref_var_species: Dict[str, str],
        list_ref_var_species: Dict[str, str],
    ) -> None:
        if isinstance(expr, (IRBinaryExpr, IRComparisonExpr)):
            check_arith_expr(
                container_name, owner_container, mapping_name, expr.left,
                expr.line or fallback_line, expr.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
            check_arith_expr(
                container_name, owner_container, mapping_name, expr.right,
                expr.line or fallback_line, expr.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
        elif isinstance(expr, IRUnaryExpr):
            check_arith_expr(
                container_name, owner_container, mapping_name, expr.operand,
                expr.line or fallback_line, expr.column or fallback_col,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
        elif isinstance(expr, Call):
            check_call(
                container_name, owner_container, mapping_name, expr,
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )
        elif isinstance(expr, str) and not isinstance(expr, LiteralStr):
            e_line = getattr(expr, "line", 0) or fallback_line
            e_col = getattr(expr, "column", 0) or fallback_col
            check_call(
                container_name, owner_container, mapping_name,
                Call(name=expr, args=[], line=e_line, column=e_col),
                local_mappings, local_vars, local_shapes, local_unknowns,
                ref_var_species, list_ref_var_species,
            )

    def walk_steps(
        container_name: str,
        owner_container: Optional[str],
        mapping_name: str,
        steps: List[IRNode],
        local_mappings: FrozenSet[str],
        local_vars: FrozenSet[str],
        local_shapes: FrozenSet[str],
        local_unknowns: Dict[str, IRUnknown],
        container_own_states: FrozenSet[str],
        ref_var_species: Dict[str, str],
        list_ref_var_species: Dict[str, str],
    ) -> None:
        for step in steps:
            if isinstance(step, Call):
                check_call(
                    container_name, owner_container, mapping_name, step,
                    local_mappings, local_vars, local_shapes, local_unknowns,
                    ref_var_species, list_ref_var_species,
                )
            elif isinstance(step, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
                check_arith_expr(
                    container_name, owner_container, mapping_name, step,
                    step.line, step.column,
                    local_mappings, local_vars, local_shapes, local_unknowns,
                    ref_var_species, list_ref_var_species,
                )
            elif isinstance(step, StateUpdate):
                is_valid_target = False
                if owner_container is not None:
                    if "." in step.target:
                        prefix = f"{owner_container}."
                        if step.target.startswith(prefix):
                            local_p = step.target[len(prefix):]
                            if "." not in local_p and local_p in container_own_states:
                                is_valid_target = True
                    elif step.target in container_own_states:
                        is_valid_target = True
                if not is_valid_target:
                    unresolved.append({
                        "kind": "invalid_write",
                        "space": container_name,
                        "mapping": mapping_name,
                        "step": step.target,
                        "qualified_name": None,
                        "declared": False,
                        "line": step.line,
                        "column": step.column,
                    })
                if isinstance(step.value, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
                    check_arith_expr(
                        container_name, owner_container, mapping_name, step.value,
                        step.line, step.column,
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
                elif isinstance(step.value, Call):
                    check_call(
                        container_name, owner_container, mapping_name, step.value,
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
                elif isinstance(step.value, str) and not isinstance(step.value, LiteralStr):
                    v_line = getattr(step.value, "line", 0) or step.line
                    v_col = getattr(step.value, "column", 0) or step.column
                    check_call(
                        container_name, owner_container, mapping_name,
                        Call(name=step.value, args=[], line=v_line, column=v_col),
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
            elif isinstance(step, Branch):
                if isinstance(step.target, IRComparisonExpr):
                    check_arith_expr(
                        container_name, owner_container, mapping_name, step.target,
                        step.target.line or step.line, step.target.column or step.column,
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        ref_var_species, list_ref_var_species,
                    )
                for case in step.cases:
                    walk_steps(
                        container_name, owner_container, mapping_name, case.steps,
                        local_mappings, local_vars, local_shapes, local_unknowns,
                        container_own_states, ref_var_species, list_ref_var_species,
                    )
            elif isinstance(step, Transition):
                lam_vars = frozenset(p.name for p in step.params) | container_own_states
                lam_refs: Dict[str, str] = {}
                lam_list_refs: Dict[str, str] = {}
                if owner_container is not None:
                    for st_n, st_t in container_state_types.get(owner_container, {}).items():
                        sp_q = extract_ref_species(st_t, owner_container)
                        if sp_q is not None:
                            lam_refs[st_n] = sp_q
                        lsp_q = extract_list_ref_species(st_t, owner_container)
                        if lsp_q is not None:
                            lam_list_refs[st_n] = lsp_q
                for p in step.params:
                    sp_q = extract_ref_species(p.type, owner_container)
                    if sp_q is not None:
                        lam_refs[p.name] = sp_q
                    lsp_q = extract_list_ref_species(p.type, owner_container)
                    if lsp_q is not None:
                        lam_list_refs[p.name] = lsp_q
                walk_steps(
                    container_name, owner_container, mapping_name, step.body,
                    local_mappings, lam_vars, local_shapes, local_unknowns,
                    container_own_states, lam_refs, lam_list_refs,
                )

    def walk_transition(
        container_name: str,
        owner_container: Optional[str],
        tr: Transition,
        rel_prefix: str,
        container_local_mappings: FrozenSet[str],
        container_own_states: FrozenSet[str],
        container_own_shapes: FrozenSet[str],
        container_own_unknowns: Dict[str, IRUnknown],
    ) -> None:
        if tr.name is None:
            return
        rel_name = f"{rel_prefix}.{tr.name}" if rel_prefix else tr.name
        own_inner = frozenset(sub.name for sub in tr.transitions if sub.name is not None)
        local_mappings = container_local_mappings | own_inner
        tr_vars = (
            frozenset(p.name for p in tr.params)
            | frozenset(s.name for s in tr.states)
            | container_own_states
        )
        ref_var_species: Dict[str, str] = {}
        list_ref_var_species: Dict[str, str] = {}
        if owner_container is not None:
            for st_n, st_t in container_state_types.get(owner_container, {}).items():
                sp_q = extract_ref_species(st_t, owner_container)
                if sp_q is not None:
                    ref_var_species[st_n] = sp_q
                lsp_q = extract_list_ref_species(st_t, owner_container)
                if lsp_q is not None:
                    list_ref_var_species[st_n] = lsp_q
        for p in tr.params:
            sp_q = extract_ref_species(p.type, owner_container)
            if sp_q is not None:
                ref_var_species[p.name] = sp_q
            lsp_q = extract_list_ref_species(p.type, owner_container)
            if lsp_q is not None:
                list_ref_var_species[p.name] = lsp_q
        for s in tr.states:
            sp_q = extract_ref_species(s.type, owner_container)
            if sp_q is not None:
                ref_var_species[s.name] = sp_q
            lsp_q = extract_list_ref_species(s.type, owner_container)
            if lsp_q is not None:
                list_ref_var_species[s.name] = lsp_q
        walk_steps(
            container_name, owner_container, rel_name, tr.body,
            local_mappings, tr_vars, container_own_shapes, container_own_unknowns,
            container_own_states, ref_var_species, list_ref_var_species,
        )
        # Nested mappings do not inherit enclosing mapping/container local names
        for sub in tr.transitions:
            walk_transition(
                container_name, None, sub, rel_name,
                frozenset(), frozenset(), frozenset(), {},
            )

    def walk_container(container: Any, qname: str) -> None:
        for unk in container.unknowns:
            uqn = unk.qualified_name or f"{qname}.{unk.name}"
            unresolved.append({
                "kind": "unknown_decl",
                "space": qname,
                "mapping": None,
                "step": unk.name,
                "qualified_name": uqn,
                "declared": True,
                "line": unk.line,
                "column": unk.column,
            })
        direct_mappings = frozenset(
            tr.name for tr in container.transitions if tr.name is not None
        )
        own_states = container_states.get(qname, frozenset())
        own_shapes = container_shapes.get(qname, frozenset())
        own_unknowns = container_unknowns.get(qname, {})
        for tr in container.transitions:
            walk_transition(
                qname, qname, tr, "",
                direct_mappings, own_states, own_shapes, own_unknowns,
            )
        for sh in container.shapes:
            sh_qname = sh.qualified_name or f"{qname}.{sh.name}"
            walk_container(sh, sh_qname)

    for space in ir.spaces:
        walk_container(space, space.qualified_name or space.name)

    return unresolved
