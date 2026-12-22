"""TOPOS-Ξ AST node definitions (Stage 2: parser independence, AST freeze).

Every node carries the source position (line/column, 1-based) of the token
that starts it. Position fields are keyword-only with default 0 so existing
positional construction (e.g. TypeExpr(name, [])) keeps working; 0 means
"synthesized node, no source position".

ast_to_jsonable() converts a node (or list of nodes) into plain dicts with
a "node" type tag, suitable for json.dumps.
"""
from dataclasses import dataclass, field, is_dataclass
from typing import Any, List, Optional


@dataclass(kw_only=True)
class ASTNode:
    line: int = 0
    column: int = 0


@dataclass
class TypeExpr(ASTNode):
    name: str
    params: List['TypeExpr'] = None

    def __repr__(self):
        if self.name == '*':
            return f"{self.params[0]} * {self.params[1]}"
        if self.params:
            return f"{self.name}<{', '.join(map(str, self.params))}>"
        return self.name


@dataclass
class PropertyDef(ASTNode):
    name: str
    type: TypeExpr
    default: Optional[Any] = None


@dataclass
class InvariantDecl(ASTNode):
    predicate: Optional[str] = None
    args: List[Any] = field(default_factory=list)  # List[str | MappingCall]
    left: Optional[Any] = None
    op: Optional[str] = None
    right: Optional[Any] = None
    text: str = ""


@dataclass
class Parameter(ASTNode):
    name: str
    type: TypeExpr


@dataclass
class MappingCall(ASTNode):
    name: str
    args: List[Any]  # str or MappingCall


@dataclass
class LambdaMapping(ASTNode):
    params: List[Parameter]
    path: List[Any]


@dataclass
class MatchCase(ASTNode):
    value: str
    path: List[Any]


@dataclass
class MatchExpr(ASTNode):
    target: str
    cases: List[MatchCase]


@dataclass
class MappingDef(ASTNode):
    name: str
    params: List[Parameter]
    properties: List[PropertyDef]
    path: List[Any]  # List[str | MappingCall | LambdaMapping | MatchExpr]
    source: Optional[TypeExpr] = None
    target: Optional[TypeExpr] = None
    invariants: List[InvariantDecl] = field(default_factory=list)


@dataclass
class SpaceDef(ASTNode):
    name: str
    properties: List[PropertyDef]
    members: List[ASTNode]
    invariants: List[InvariantDecl] = field(default_factory=list)


def ast_to_jsonable(node: Any) -> Any:
    """Convert AST node(s) to JSON-serializable dicts with a type tag."""
    if isinstance(node, ASTNode):
        out = {"node": type(node).__name__, "line": node.line, "column": node.column}
        for f in node.__dataclass_fields__.values():
            if f.name in ("line", "column"):
                continue
            val = getattr(node, f.name)
            if f.name == "invariants" and not val:
                continue
            out[f.name] = ast_to_jsonable(val)
        return out
    if isinstance(node, (list, tuple)):
        return [ast_to_jsonable(x) for x in node]
    if is_dataclass(node):
        return {k: ast_to_jsonable(v) for k, v in vars(node).items()}
    return node
