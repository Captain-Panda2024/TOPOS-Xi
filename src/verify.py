"""TOPOS-Ξ Stage 5 + v4 Stage 1: Static verification over Stage 3 IR.

Independent static verification layer operating on IRProgram + stdlib symbol
table. Mirrors SemanticAnalyzer rules over IR (including v4 qualified-name
identity, container-scoped local resolution, external reference checks,
same-container collision checks, path composition, and
`preserves_euler_characteristic()` invariants) without aborting on the first
error.
"""
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from .ast_nodes import LiteralStr, NumberLitStr, StringLitStr
    from .ir import (
        Branch,
        Call,
        IRBinaryExpr,
        IRComparisonExpr,
        IRInvariant,
        IRNamedArg,
        IRNode,
        IRProgram,
        IRShape,
        IRSpace,
        IRUnaryExpr,
        IRUnknown,
        StateDecl,
        StateUpdate,
        Transition,
        collect_unresolved,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ast_nodes import LiteralStr, NumberLitStr, StringLitStr
    from ir import (
        Branch,
        Call,
        IRBinaryExpr,
        IRComparisonExpr,
        IRInvariant,
        IRNamedArg,
        IRNode,
        IRProgram,
        IRShape,
        IRSpace,
        IRUnaryExpr,
        IRUnknown,
        StateDecl,
        StateUpdate,
        Transition,
        collect_unresolved,
    )


_TYPE_TOKEN_RE = re.compile(
    r"\s*(?:([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)|([\(\)<>,\*]))"
)
_QUALIFIED_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")

BUILTIN_VALUE_NAMES = frozenset({
    "fst", "snd", "pair", "init", "end", "true", "false", "_",
})

DYNAMIC_OP_NAMES = frozenset({
    "spawn", "despawn", "count_of", "instances_of", "for_each", "select_one",
})

BUILTIN_TYPE_NAMES = frozenset({
    "Boolean", "Number", "String", "Topology", "Quantum",
})

SCALAR_TYPE_NAMES = frozenset({
    "Boolean", "Number", "String",
})


@dataclass
class _VType:
    name: str
    params: List["_VType"] = field(default_factory=list)

    def __str__(self) -> str:
        if self.name == "*" and len(self.params) == 2:
            left = str(self.params[0])
            right = str(self.params[1])
            if self.params[0].name == "*":
                left = f"({left})"
            return f"{left} * {right}"
        if self.params:
            return f"{self.name}<{', '.join(str(p) for p in self.params)}>"
        return self.name


def _tokenize_type_str(type_str: str) -> Optional[List[str]]:
    tokens: List[str] = []
    pos = 0
    n = len(type_str)
    while pos < n:
        if type_str[pos].isspace():
            pos += 1
            continue
        m = _TYPE_TOKEN_RE.match(type_str, pos)
        if not m:
            return None
        tok = m.group(1) or m.group(2)
        tokens.append(tok)
        pos = m.end()
    return tokens


def _parse_type_str(type_str: Optional[str]) -> Optional[_VType]:
    """Parse a canonical IR type string (format_type output) into a _VType tree.

    Returns None for empty/None inputs or unparseable strings (e.g. comma-separated
    multi-parameter lists from unannotated multi-parameter mappings).
    """
    if not type_str or not isinstance(type_str, str):
        return None
    tokens = _tokenize_type_str(type_str)
    if not tokens:
        return None
    idx = 0

    def peek() -> Optional[str]:
        return tokens[idx] if idx < len(tokens) else None

    def consume(expected: Optional[str] = None) -> Optional[str]:
        nonlocal idx
        if idx >= len(tokens):
            return None
        tok = tokens[idx]
        if expected is not None and tok != expected:
            return None
        idx += 1
        return tok

    def parse_type() -> Optional[_VType]:
        left = parse_atom()
        if left is None:
            return None
        if peek() == "*":
            consume("*")
            right = parse_type()
            if right is None:
                return None
            return _VType("*", [left, right])
        return left

    def parse_atom() -> Optional[_VType]:
        tok = peek()
        if tok is None:
            return None
        if tok == "(":
            consume("(")
            inner = parse_type()
            if inner is None or consume(")") is None:
                return None
            return inner
        if tok in (")", "<", ">", ",", "*"):
            return None
        name = consume()
        params: List[_VType] = []
        if peek() == "<":
            consume("<")
            while True:
                p = parse_type()
                if p is None:
                    return None
                params.append(p)
                if peek() == ">":
                    break
                if consume(",") is None:
                    return None
            if consume(">") is None:
                return None
        return _VType(name, params)

    parsed = parse_type()
    if parsed is None or idx != len(tokens):
        return None
    return parsed


def _is_equivalent(
    t1: Optional[_VType],
    t2: Optional[_VType],
    scope: Dict[str, _VType],
) -> bool:
    if t1 is None and t2 is None:
        return True
    if t1 is None or t2 is None:
        return False
    lhs = scope[t1.name] if t1.name in scope else t1
    rhs = scope[t2.name] if t2.name in scope else t2
    if lhs.name != rhs.name:
        return False
    if len(lhs.params) != len(rhs.params):
        return False
    return all(_is_equivalent(p1, p2, scope) for p1, p2 in zip(lhs.params, rhs.params))


def _resolve_type_properties(
    t: Optional[_VType],
    scope: Dict[str, _VType],
    stdlib_symbols: Dict[str, Any],
) -> Dict[str, Any]:
    if t is None:
        return {}
    if t.name in scope:
        return _resolve_type_properties(scope[t.name], scope, stdlib_symbols)
    if t.name == "*" and len(t.params) == 2:
        lp = _resolve_type_properties(t.params[0], scope, stdlib_symbols)
        rp = _resolve_type_properties(t.params[1], scope, stdlib_symbols)
        props: Dict[str, Any] = {}
        if lp.get("dimension") is not None and rp.get("dimension") is not None:
            props["dimension"] = lp["dimension"] + rp["dimension"]
        if (
            lp.get("euler_characteristic") is not None
            and rp.get("euler_characteristic") is not None
        ):
            props["euler_characteristic"] = (
                lp["euler_characteristic"] * rp["euler_characteristic"]
            )
        if (
            lp.get("is_orientable") is not None
            and rp.get("is_orientable") is not None
        ):
            props["is_orientable"] = lp["is_orientable"] and rp["is_orientable"]
        lfg, rfg = lp.get("fundamental_group"), rp.get("fundamental_group")
        if lfg and rfg:
            if lfg == "0":
                props["fundamental_group"] = rfg
            elif rfg == "0":
                props["fundamental_group"] = lfg
            else:
                props["fundamental_group"] = f"{lfg} x {rfg}"
        return props
    return stdlib_symbols.get(t.name, {}).get("properties", {})


def verify_ir(ir_program: IRProgram, symbol_table: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run static verification over an IRProgram using the stdlib symbol table.

    Returns a list of error dicts: {"message": str, "line": int, "column": int}.
    Collects all issues across all spaces and transitions without stopping at the first error.
    """
    issues: List[Dict[str, Any]] = []
    stdlib_symbols = {
        k: v for k, v in symbol_table.items()
        if isinstance(v, dict) and v.get("type") == "ExternalEntity"
    }

    def add_issue(message: str, line: int, column: int) -> None:
        issues.append({"message": message, "line": line, "column": column})

    # Pass 1: Collect qualified declarations & detect all same-container collisions
    space_names: Set[str] = set()
    shape_qnames: Set[str] = set()
    dynamic_shapes: Dict[str, IRShape] = {}
    dynamic_shape_parents: Dict[str, str] = {}
    boundary_shapes: Set[str] = set()
    qualified_unknowns: Dict[str, IRUnknown] = {}
    qualified_transitions: Dict[str, Tuple[Optional[str], Transition]] = {}
    qualified_states: Dict[str, Tuple[str, StateDecl]] = {}
    container_members: Dict[str, Dict[str, Tuple[str, Any]]] = {}
    mapping_inner_members: Dict[str, Dict[str, Transition]] = {}
    all_member_owners: Dict[str, List[Tuple[str, str]]] = {}

    def record_owner(local_name: str, owner_qname: str, kind: str) -> None:
        all_member_owners.setdefault(local_name, []).append((owner_qname, kind))

    def normalize_vtype(t: Optional[_VType], current_container: Optional[str]) -> Optional[_VType]:
        if t is None:
            return None
        if t.name == "*":
            return _VType("*", [normalize_vtype(p, current_container) for p in t.params])
        norm_params = [normalize_vtype(p, current_container) for p in t.params]
        name = t.name
        if "." not in name and current_container:
            c_mem = container_members.get(current_container, {})
            if name in c_mem and c_mem[name][0] in ("Shape", "Species"):
                name = f"{current_container}.{name}"
        return _VType(name, norm_params)

    def check_lambda_collisions(
        steps: List[IRNode],
        owner_container: Optional[str],
        mapping_qname: str,
        mapping_locals: Dict[str, str],
    ) -> None:
        c_mem = container_members.get(owner_container, {}) if owner_container else {}
        for step in steps:
            if isinstance(step, Transition):
                seen_lam: Dict[str, str] = {}
                for p in step.params:
                    if p.name in seen_lam:
                        add_issue(
                            f"Name Collision in lambda of '{mapping_qname}': Duplicate parameter '{p.name}'",
                            p.line,
                            p.column,
                        )
                    elif p.name in mapping_locals:
                        add_issue(
                            f"Name Collision in lambda of '{mapping_qname}': Lambda parameter '{p.name}' collides with {mapping_locals[p.name]} '{p.name}'",
                            p.line,
                            p.column,
                        )
                    elif p.name in c_mem:
                        add_issue(
                            f"Name Collision in lambda of '{mapping_qname}': Lambda parameter '{p.name}' collides with {c_mem[p.name][0].lower()} '{p.name}' in container '{owner_container}'",
                            p.line,
                            p.column,
                        )
                    else:
                        seen_lam[p.name] = "parameter"
                check_lambda_collisions(step.body, owner_container, mapping_qname, mapping_locals)
            elif isinstance(step, Branch):
                for case in step.cases:
                    check_lambda_collisions(case.steps, owner_container, mapping_qname, mapping_locals)

    def register_transition_internals(
        tr: Transition,
        mqname: str,
        owner_container: Optional[str],
        owning_members: Dict[str, Tuple[str, Any]],
    ) -> None:
        local_decls: Dict[str, str] = {}
        inner_map: Dict[str, Transition] = {}
        mapping_inner_members[mqname] = inner_map

        for p in tr.params:
            if p.name in local_decls:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Duplicate parameter '{p.name}'",
                    p.line,
                    p.column,
                )
            elif p.name in owning_members:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Parameter '{p.name}' collides with {owning_members[p.name][0].lower()} '{p.name}' in '{owner_container}'",
                    p.line,
                    p.column,
                )
            else:
                local_decls[p.name] = "parameter"
                record_owner(p.name, mqname, "Parameter")

        for lst in tr.states:
            if lst.name in local_decls:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Local property '{lst.name}' collides with existing {local_decls[lst.name]} '{lst.name}'",
                    lst.line,
                    lst.column,
                )
            elif lst.name in owning_members:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Local property '{lst.name}' collides with {owning_members[lst.name][0].lower()} '{lst.name}' in '{owner_container}'",
                    lst.line,
                    lst.column,
                )
            else:
                local_decls[lst.name] = "local property"
                record_owner(lst.name, mqname, "LocalProperty")

        for sub in tr.transitions:
            if sub.name is None:
                continue
            if sub.name in local_decls:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Nested mapping '{sub.name}' collides with existing {local_decls[sub.name]} '{sub.name}'",
                    sub.line,
                    sub.column,
                )
            elif sub.name in owning_members:
                add_issue(
                    f"Name Collision in mapping '{mqname}': Nested mapping '{sub.name}' collides with {owning_members[sub.name][0].lower()} '{sub.name}' in '{owner_container}'",
                    sub.line,
                    sub.column,
                )
            else:
                sub_qname = f"{mqname}.{sub.name}"
                local_decls[sub.name] = "nested mapping"
                inner_map[sub.name] = sub
                qualified_transitions[sub_qname] = (None, sub)
                record_owner(sub.name, mqname, "Mapping")

        check_lambda_collisions(tr.body, owner_container, mqname, local_decls)

        for sub in tr.transitions:
            if sub.name is None:
                continue
            sub_qname = f"{mqname}.{sub.name}"
            register_transition_internals(sub, sub_qname, owner_container=None, owning_members={})

    def register_container(container: Any, qname: str, kind_label: str) -> None:
        if isinstance(container, IRShape) and container.is_boundary:
            boundary_shapes.add(qname)
        c_mem: Dict[str, Tuple[str, Any]] = {}
        container_members[qname] = c_mem

        for st in container.states:
            if st.name in c_mem:
                add_issue(
                    f"Name Collision in {kind_label} '{qname}': Property '{st.name}' collides with existing {c_mem[st.name][0].lower()} '{st.name}'",
                    st.line,
                    st.column,
                )
            else:
                pqname = f"{qname}.{st.name}"
                c_mem[st.name] = ("Property", st)
                qualified_states[pqname] = (qname, st)
                record_owner(st.name, qname, "Property")

        for sh in container.shapes:
            if sh.name in c_mem:
                decl_label = "Dynamic shape" if sh.is_dynamic else "Shape"
                add_issue(
                    f"Name Collision in {kind_label} '{qname}': {decl_label} '{sh.name}' collides with existing {c_mem[sh.name][0].lower()} '{sh.name}'",
                    sh.line,
                    sh.column,
                )
            else:
                sh_qname = f"{qname}.{sh.name}"
                if sh.is_dynamic:
                    c_mem[sh.name] = ("Species", sh)
                    dynamic_shapes[sh_qname] = sh
                    dynamic_shape_parents[sh_qname] = qname
                    record_owner(sh.name, qname, "Species")
                else:
                    c_mem[sh.name] = ("Shape", sh)
                    shape_qnames.add(sh_qname)
                    record_owner(sh.name, qname, "Shape")

        for tr in container.transitions:
            if tr.name is None:
                continue
            if tr.name in c_mem:
                add_issue(
                    f"Name Collision in {kind_label} '{qname}': Mapping '{tr.name}' collides with existing {c_mem[tr.name][0].lower()} '{tr.name}'",
                    tr.line,
                    tr.column,
                )
            else:
                mqname = f"{qname}.{tr.name}"
                c_mem[tr.name] = ("Mapping", tr)
                qualified_transitions[mqname] = (qname, tr)
                record_owner(tr.name, qname, "Mapping")

        for unk in container.unknowns:
            if unk.name in c_mem:
                add_issue(
                    f"Name Collision in {kind_label} '{qname}': Unknown '{unk.name}' collides with existing {c_mem[unk.name][0].lower()} '{unk.name}'",
                    unk.line,
                    unk.column,
                )
            else:
                uqname = f"{qname}.{unk.name}"
                c_mem[unk.name] = ("Unknown", unk)
                qualified_unknowns[uqname] = unk
                record_owner(unk.name, qname, "Unknown")

        for sh in container.shapes:
            sh_qname = f"{qname}.{sh.name}"
            if sh.is_dynamic:
                if sh_qname in dynamic_shapes and c_mem.get(sh.name) == ("Species", sh):
                    register_container(sh, sh_qname, "dynamic shape")
            elif sh_qname in shape_qnames and c_mem.get(sh.name) == ("Shape", sh):
                register_container(sh, sh_qname, "shape")

        for tr in container.transitions:
            if tr.name is None:
                continue
            mqname = f"{qname}.{tr.name}"
            if c_mem.get(tr.name) == ("Mapping", tr):
                register_transition_internals(tr, mqname, owner_container=qname, owning_members=c_mem)

    for space in ir_program.spaces:
        if space.name in space_names:
            add_issue(
                f"Name Collision: Duplicate space '{space.name}'",
                space.line,
                space.column,
            )
            continue
        space_names.add(space.name)
        register_container(space, space.name, "space")

    def check_type_str(
        type_str: Optional[str],
        context_name: str,
        line: int,
        col: int,
        current_container: Optional[str] = None,
        local_scope: Optional[Dict[str, _VType]] = None,
    ) -> None:
        t = _parse_type_str(type_str)
        if t is None:
            return

        def walk_t(vt: _VType) -> None:
            if vt.name == "*":
                for p in vt.params:
                    walk_t(p)
                return
            if vt.name == "List":
                if len(vt.params) != 1:
                    add_issue(
                        f"Type Error in '{context_name}': 'List' requires exactly 1 type argument, got {len(vt.params)}",
                        line,
                        col,
                    )
                    return
                elem = vt.params[0]
                if elem.name != "Ref":
                    add_issue(
                        f"Type Error in '{context_name}': 'List<{elem}>' requires a Ref<Species> element type",
                        line,
                        col,
                    )
                    return
                walk_t(elem)
                return
            if vt.name == "Ref":
                if len(vt.params) != 1:
                    add_issue(
                        f"Type Error in '{context_name}': 'Ref' requires exactly 1 dynamic shape (species) type argument, got {len(vt.params)}",
                        line,
                        col,
                    )
                    return
                arg = vt.params[0]
                if arg.name == "*" or arg.params:
                    add_issue(
                        f"Type Error in '{context_name}': 'Ref<{arg}>' requires a dynamic shape (species) name",
                        line,
                        col,
                    )
                    return
                if "." in arg.name:
                    if arg.name in dynamic_shapes:
                        return
                    if arg.name in shape_qnames or arg.name in space_names or arg.name in qualified_transitions or arg.name in qualified_states or arg.name in qualified_unknowns:
                        add_issue(
                            f"Type Error in '{context_name}': 'Ref<{arg.name}>' requires a dynamic shape (species), got '{arg.name}'",
                            line,
                            col,
                        )
                    else:
                        add_issue(
                            f"Name Error in '{context_name}': Unresolved qualified type '{arg.name}'",
                            line,
                            col,
                        )
                    return
                is_local_sp = (
                    current_container is not None
                    and arg.name in container_members.get(current_container, {})
                    and container_members[current_container][arg.name][0] == "Species"
                )
                if is_local_sp:
                    return
                owners = all_member_owners.get(arg.name)
                if owners:
                    for owner_qname, owner_kind in owners:
                        if owner_kind == "Species":
                            add_issue(
                                f"Name Error in '{context_name}': Unqualified reference to external dynamic shape '{arg.name}' (defined in '{owner_qname}'; use qualified name 'Ref<{owner_qname}.{arg.name}>')",
                                line,
                                col,
                            )
                            return
                add_issue(
                    f"Type Error in '{context_name}': 'Ref<{arg.name}>' requires a dynamic shape (species), got '{arg.name}'",
                    line,
                    col,
                )
                return
            if "." in vt.name:
                if vt.name in dynamic_shapes:
                    add_issue(
                        f"Type Error in '{context_name}': Dynamic shape '{vt.name}' cannot be used directly as a value type; use 'Ref<{vt.name}>'",
                        line,
                        col,
                    )
                elif vt.name not in space_names and vt.name not in shape_qnames:
                    add_issue(
                        f"Name Error in '{context_name}': Unresolved qualified type '{vt.name}'",
                        line,
                        col,
                    )
            else:
                c_mem = container_members.get(current_container, {}) if current_container else {}
                if vt.name in c_mem and c_mem[vt.name][0] == "Species":
                    add_issue(
                        f"Type Error in '{context_name}': Dynamic shape '{current_container}.{vt.name}' cannot be used directly as a value type; use 'Ref<{vt.name}>'",
                        line,
                        col,
                    )
                    return
                is_local_shape = (
                    vt.name in c_mem
                    and c_mem[vt.name][0] == "Shape"
                )
                if (
                    vt.name not in BUILTIN_TYPE_NAMES
                    and vt.name not in stdlib_symbols
                    and vt.name not in space_names
                    and not (local_scope and vt.name in local_scope)
                    and not is_local_shape
                ):
                    owners = all_member_owners.get(vt.name)
                    reported_ext = False
                    if owners:
                        for owner_qname, owner_kind in owners:
                            if owner_kind == "Species":
                                add_issue(
                                    f"Name Error in '{context_name}': Unqualified reference to external dynamic shape '{vt.name}' (defined in '{owner_qname}'; use qualified name 'Ref<{owner_qname}.{vt.name}>')",
                                    line,
                                    col,
                                )
                                reported_ext = True
                                break
                            if owner_kind == "Shape":
                                add_issue(
                                    f"Name Error in '{context_name}': Unqualified reference to external shape '{vt.name}' (defined in '{owner_qname}'; use qualified name '{owner_qname}.{vt.name}')",
                                    line,
                                    col,
                                )
                                reported_ext = True
                                break
                    if not reported_ext:
                        add_issue(
                            f"Type Error in '{context_name}': Unknown type '{vt.name}'",
                            line,
                            col,
                        )
            for p in vt.params:
                walk_t(p)

        walk_t(t)

    def resolve_ref_receiver(
        recv_name: str,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        line: int,
        col: int,
        current_mapping: Optional[str],
    ) -> Optional[Tuple[str, Optional[_VType], bool]]:
        """Return (recv_name, norm_type, had_error) if recv_name is a known var/prop, else None."""
        if "." in recv_name:
            if recv_name in qualified_states:
                owner, st = qualified_states[recv_name]
                if owner != current_container:
                    caller_desc = current_container or current_mapping or context_name
                    add_issue(
                        f"Access Error in '{context_name}': Cannot access property '{recv_name}' from '{caller_desc}'; properties are private to their owning container",
                        line,
                        col,
                    )
                    return (recv_name, None, True)
                return (recv_name, normalize_vtype(_parse_type_str(st.type), current_container), False)
            return None
        if recv_name in local_scope:
            return (recv_name, local_scope[recv_name], False)
        c_mem = container_members.get(current_container, {}) if current_container else {}
        if recv_name in c_mem and c_mem[recv_name][0] == "Property":
            st = c_mem[recv_name][1]
            return (recv_name, normalize_vtype(_parse_type_str(st.type), current_container), False)
        return None

    def resolve_dynamic_species_arg(
        arg: Any,
        current_container: Optional[str],
        context_name: str,
        line: int,
        col: int,
        op_name: str,
    ) -> Optional[str]:
        if not isinstance(arg, str) or isinstance(arg, LiteralStr):
            add_issue(
                f"Dynamic Error in '{context_name}': '{op_name}' expects a dynamic shape (species) name",
                line,
                col,
            )
            return None
        if "." in arg:
            if arg in dynamic_shapes:
                parent = dynamic_shape_parents[arg]
                if parent != current_container:
                    caller_desc = current_container or context_name
                    add_issue(
                        f"Access Error in '{context_name}': Only direct mappings of parent container '{parent}' can call '{op_name}({arg})' (called from '{caller_desc}')",
                        line,
                        col,
                    )
                    return None
                return arg
            if arg in shape_qnames or arg in qualified_transitions or arg in qualified_states or arg in qualified_unknowns:
                add_issue(
                    f"Dynamic Error in '{context_name}': '{op_name}' requires a dynamic shape (species), got '{arg}'",
                    line,
                    col,
                )
            else:
                add_issue(
                    f"Name Error in '{context_name}': Unresolved qualified name '{arg}'",
                    line,
                    col,
                )
            return None
        c_mem = container_members.get(current_container, {}) if current_container else {}
        if arg in c_mem:
            if c_mem[arg][0] == "Species":
                return f"{current_container}.{arg}"
            add_issue(
                f"Dynamic Error in '{context_name}': '{op_name}' requires a dynamic shape (species), got {c_mem[arg][0].lower()} '{arg}'",
                line,
                col,
            )
            return None
        owners = all_member_owners.get(arg)
        if owners:
            owner_qname, owner_kind = owners[0]
            if owner_kind == "Species":
                caller_desc = current_container or context_name
                add_issue(
                    f"Access Error in '{context_name}': Only direct mappings of parent container '{owner_qname}' can call '{op_name}' on dynamic shape '{arg}' (called from '{caller_desc}')",
                    line,
                    col,
                )
            else:
                add_issue(
                    f"Dynamic Error in '{context_name}': '{op_name}' requires a dynamic shape (species), got {owner_kind.lower()} '{arg}'",
                    line,
                    col,
                )
            return None
        add_issue(
            f"Name Error in '{context_name}': Undeclared undefined name '{arg}' (declare with 'unknown {arg}' if intentionally unknown)",
            line,
            col,
        )
        return None

    def resolve_name(
        name: Any,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        line: int,
        col: int,
        has_call_args: bool = False,
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ) -> Tuple[str, Any]:
        """Resolve a name strictly in (local_scope, current_mapping, current_container) or via qualified name."""
        if isinstance(name, LiteralStr) or not isinstance(name, str):
            return ("Literal", None)

        def check_boundary_access(tr_ref: Transition, tr_qname: str) -> None:
            if tr_ref.boundary_only and (
                current_container is None or current_container not in boundary_shapes
            ):
                caller_desc = current_container or current_mapping or context_name
                add_issue(
                    f"Access Error in '{context_name}': Mapping '{tr_qname}' is restricted to boundary shapes and cannot be called from '{caller_desc}'",
                    line,
                    col,
                )

        if "." in name:
            if name in qualified_transitions:
                tr_owner, tr_ref = qualified_transitions[name]
                if tr_owner in dynamic_shapes and current_container != tr_owner:
                    add_issue(
                        f"Species Error in '{context_name}': Cannot call mapping '{name}' directly on dynamic shape '{tr_owner}'; invoke through a Ref<{tr_owner}> value",
                        line,
                        col,
                    )
                    return ("Error", None)
                check_boundary_access(tr_ref, name)
                return ("Mapping", qualified_transitions[name])
            if name in qualified_unknowns:
                return ("Unknown", name)
            if name in qualified_states:
                owner, st = qualified_states[name]
                if has_call_args:
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call property '{name}' as a mapping",
                        line,
                        col,
                    )
                elif owner != current_container:
                    caller_desc = current_container or current_mapping or context_name
                    add_issue(
                        f"Access Error in '{context_name}': Cannot access property '{name}' from '{caller_desc}'; properties are private to their owning container",
                        line,
                        col,
                    )
                return ("Property", st)
            if name in dynamic_shapes:
                if has_call_args:
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call dynamic shape '{name}' as a mapping; use spawn(...) instead",
                        line,
                        col,
                    )
                else:
                    add_issue(
                        f"Species Error in '{context_name}': Dynamic shape '{name}' cannot be used directly as a value; use spawn(...) or count_of(...)",
                        line,
                        col,
                    )
                return ("Error", None)
            if name in shape_qnames:
                if has_call_args:
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call shape '{name}' as a mapping",
                        line,
                        col,
                    )
                return ("Shape", name)
            # Check reference method call `<ref_var>.<member>`
            recv_name, member_name = name.rsplit(".", 1)
            recv_info = resolve_ref_receiver(
                recv_name, current_container, local_scope, context_name, line, col, current_mapping
            )
            if recv_info is not None:
                _, recv_type, had_err = recv_info
                if had_err:
                    return ("Error", None)
                if (
                    recv_type is None
                    or recv_type.name != "Ref"
                    or not recv_type.params
                    or recv_type.params[0].name not in dynamic_shapes
                ):
                    add_issue(
                        f"Type Error in '{context_name}': Cannot access '.{member_name}' on '{recv_name}' of non-reference type '{recv_type}'",
                        line,
                        col,
                    )
                    return ("Error", None)
                sp_q = recv_type.params[0].name
                sp_mem = container_members.get(sp_q, {})
                if member_name not in sp_mem:
                    add_issue(
                        f"Name Error in '{context_name}': Dynamic shape '{sp_q}' has no mapping '{member_name}'",
                        line,
                        col,
                    )
                    return ("Error", None)
                m_kind, m_node = sp_mem[member_name]
                if m_kind == "Property":
                    add_issue(
                        f"Access Error in '{context_name}': Cannot access property '{member_name}' of dynamic shape '{sp_q}' through reference '{recv_name}'; properties are private to the species's own mappings",
                        line,
                        col,
                    )
                    return ("Error", None)
                if m_kind != "Mapping":
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call {m_kind.lower()} '{member_name}' of dynamic shape '{sp_q}' as a mapping",
                        line,
                        col,
                    )
                    return ("Error", None)
                check_boundary_access(m_node, f"{sp_q}.{member_name}")
                return ("RefMapping", (sp_q, m_node))
            add_issue(
                f"Name Error in '{context_name}': Unresolved qualified name '{name}'",
                line,
                col,
            )
            return ("Error", None)

        if name in BUILTIN_VALUE_NAMES:
            return ("Builtin", name)

        if predicate_species is not None:
            sp_mem = container_members.get(predicate_species, {}).get(name)
            if sp_mem is not None and sp_mem[0] == "Property":
                in_caller_local = name in local_scope
                in_caller_inner = bool(
                    current_mapping and name in mapping_inner_members.get(current_mapping, {})
                )
                in_caller_container = bool(
                    current_container and name in container_members.get(current_container, {})
                )
                if in_caller_local or in_caller_inner or in_caller_container:
                    add_issue(
                        f"Name Collision in '{context_name}': Predicate name '{name}' is ambiguous between property of '{predicate_species}' and caller scope (rename caller binding or use qualified name)",
                        line,
                        col,
                    )
                    return ("Error", None)
                if has_call_args:
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call property '{name}' of dynamic shape '{predicate_species}' as a mapping",
                        line,
                        col,
                    )
                    return ("Error", None)
                return ("SpeciesProp", sp_mem[1])

        if name in local_scope:
            if has_call_args:
                add_issue(
                    f"Call Error in '{context_name}': Cannot call local variable '{name}' as a mapping",
                    line,
                    col,
                )
            return ("Local", local_scope[name])

        if current_mapping and name in mapping_inner_members.get(current_mapping, {}):
            sub_tr = mapping_inner_members[current_mapping][name]
            check_boundary_access(sub_tr, f"{current_mapping}.{name}")
            return ("Mapping", (None, sub_tr))

        c_mem = container_members.get(current_container, {}) if current_container else {}
        if name in c_mem:
            kind, node = c_mem[name]
            if kind == "Species":
                if has_call_args:
                    add_issue(
                        f"Call Error in '{context_name}': Cannot call dynamic shape '{name}' as a mapping; use spawn({name}) instead",
                        line,
                        col,
                    )
                else:
                    add_issue(
                        f"Species Error in '{context_name}': Dynamic shape '{name}' cannot be used directly as a value; use spawn({name}) or count_of({name})",
                        line,
                        col,
                    )
                return ("Error", None)
            if has_call_args and kind in ("Property", "Shape"):
                add_issue(
                    f"Call Error in '{context_name}': Cannot call {kind.lower()} '{name}' as a mapping",
                    line,
                    col,
                )
            if kind == "Mapping":
                check_boundary_access(node, f"{current_container}.{name}")
                return ("Mapping", (current_container, node))
            if kind == "Shape":
                return ("Shape", f"{current_container}.{name}")
            if kind == "Unknown":
                return ("Unknown", f"{current_container}.{name}")
            return (kind, node)

        if name in DYNAMIC_OP_NAMES:
            add_issue(
                f"Dynamic Error in '{context_name}': '{name}' must be called with arguments",
                line,
                col,
            )
            return ("Error", None)

        if name in space_names:
            if has_call_args:
                add_issue(
                    f"Call Error in '{context_name}': Cannot call space '{name}' as a mapping",
                    line,
                    col,
                )
            return ("Space", name)

        if name in stdlib_symbols:
            return ("Stdlib", stdlib_symbols[name])

        owners = all_member_owners.get(name)
        if owners:
            owner_qname, owner_kind = owners[0]
            caller_desc = current_container or current_mapping or context_name
            if owner_kind == "Mapping":
                add_issue(
                    f"Name Error in '{context_name}': Unqualified reference to external mapping '{name}' (defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')",
                    line,
                    col,
                )
            elif owner_kind == "Shape":
                add_issue(
                    f"Name Error in '{context_name}': Unqualified reference to external shape '{name}' (defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')",
                    line,
                    col,
                )
            elif owner_kind == "Species":
                add_issue(
                    f"Name Error in '{context_name}': Unqualified reference to external dynamic shape '{name}' (defined in '{owner_qname}')",
                    line,
                    col,
                )
            elif owner_kind == "Property":
                add_issue(
                    f"Access Error in '{context_name}': Cannot reference external property '{name}' (defined in '{owner_qname}') from '{caller_desc}'",
                    line,
                    col,
                )
            elif owner_kind == "Unknown":
                add_issue(
                    f"Name Error in '{context_name}': Unqualified reference to external unknown '{name}' (defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')",
                    line,
                    col,
                )
            else:
                add_issue(
                    f"Name Error in '{context_name}': Cannot reference local variable '{name}' outside its defining mapping ('{owner_qname}')",
                    line,
                    col,
                )
            return ("Error", None)

        add_issue(
            f"Name Error in '{context_name}': Undeclared undefined name '{name}' (declare with 'unknown {name}' if intentionally unknown)",
            line,
            col,
        )
        return ("Error", None)

    def check_value_compat(
        val: Any,
        target_type: _VType,
        scope: Dict[str, _VType],
        current_container: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        label: str,
        strict_literals: bool = False,
    ) -> None:
        tn = target_type.name
        if tn == "Unknown":
            # Declared-unknown / unannotated target type: nothing declared
            # to check against (statically undeterminable value type).
            return
        if tn == "Boolean":
            if isinstance(val, LiteralStr):
                add_issue(
                    f"Type Mismatch in '{context_name}': Expected Boolean for {label}, got '{val}'",
                    line,
                    col,
                )
            else:
                vt = infer_type(val, scope, current_container, current_mapping)
                if vt.name != "Unknown" and not _is_equivalent(vt, target_type, scope):
                    add_issue(
                        f"Type Mismatch in '{context_name}': Expected Boolean for {label}, got {vt}",
                        line,
                        col,
                    )
        elif tn == "Number":
            if isinstance(val, StringLitStr) and strict_literals:
                add_issue(
                    f"Type Mismatch in '{context_name}': Expected Number for {label}, got String '{val}'",
                    line,
                    col,
                )
            elif isinstance(val, LiteralStr):
                try:
                    float(val)
                except (ValueError, TypeError):
                    add_issue(
                        f"Type Mismatch in '{context_name}': Expected Number for {label}, got '{val}'",
                        line,
                        col,
                    )
            else:
                vt = infer_type(val, scope, current_container, current_mapping)
                if vt.name != "Unknown" and not _is_equivalent(vt, target_type, scope):
                    add_issue(
                        f"Type Mismatch in '{context_name}': Expected Number for {label}, got {vt}",
                        line,
                        col,
                    )
        elif tn == "String":
            if strict_literals:
                if isinstance(val, NumberLitStr):
                    add_issue(
                        f"Type Mismatch in '{context_name}': Expected String for {label}, got Number '{val}'",
                        line,
                        col,
                    )
                elif not isinstance(val, StringLitStr):
                    vt = infer_type(val, scope, current_container, current_mapping)
                    if vt.name != "Unknown" and not _is_equivalent(vt, target_type, scope):
                        add_issue(
                            f"Type Mismatch in '{context_name}': Expected String for {label}, got {vt}",
                            line,
                            col,
                        )
        elif tn in ("Ref", "List"):
            if isinstance(val, LiteralStr):
                add_issue(
                    f"Type Mismatch in '{context_name}': Expected {target_type} for {label}, got '{val}'",
                    line,
                    col,
                )
            else:
                vt = infer_type(val, scope, current_container, current_mapping)
                if not _is_equivalent(vt, target_type, scope):
                    add_issue(
                        f"Type Mismatch in '{context_name}': Expected {target_type} for {label}, got {vt}",
                        line,
                        col,
                    )
        else:
            vt = infer_type(val, scope, current_container, current_mapping)
            if vt.name != "Unknown" and not _is_equivalent(vt, target_type, scope):
                add_issue(
                    f"Type Mismatch in '{context_name}': Expected {target_type} for {label}, got {vt}",
                    line,
                    col,
                )

    def check_call_args(
        tr_owner: Optional[str],
        tr_ref: Transition,
        args: List[Any],
        scope: Dict[str, _VType],
        current_container: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        strict_arity: bool = False,
    ) -> None:
        tr_qn = tr_ref.qualified_name or (f"{tr_owner}.{tr_ref.name}" if tr_owner else (tr_ref.name or ""))
        if strict_arity and len(args) != len(tr_ref.params):
            add_issue(
                f"Call Error in '{context_name}': Mapping '{tr_qn}' expects {len(tr_ref.params)} argument(s), got {len(args)}",
                line,
                col,
            )
        for arg, param in zip(args, tr_ref.params):
            norm_pt = normalize_vtype(_parse_type_str(param.type), tr_owner)
            if norm_pt is not None:
                # Static argument type checking (TYPECHECK_SPEC §1): every
                # explicit argument at every call site, uniformly inside and
                # outside boundary shapes; literal strictness matches the
                # typed input-point call-site check.
                check_value_compat(
                    arg, norm_pt, scope, current_container, current_mapping,
                    context_name, line, col, label=f"parameter '{param.name}' of '{tr_qn}'",
                    strict_literals=True,
                )

    def resolve_for_each_target(
        target_arg: Any,
        sp_q: str,
        parent: str,
        current_container: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ) -> Optional[Tuple[str, Optional[str], Transition]]:
        def check_b_access(tr_ref: Transition, tr_qname: str) -> None:
            if tr_ref.boundary_only and (
                current_container is None or current_container not in boundary_shapes
            ):
                caller_desc = current_container or current_mapping or context_name
                add_issue(
                    f"Access Error in '{context_name}': Mapping '{tr_qname}' is restricted to boundary shapes and cannot be called from '{caller_desc}'",
                    line,
                    col,
                )

        if not isinstance(target_arg, str) or isinstance(target_arg, LiteralStr):
            add_issue(
                f"Dynamic Error in '{context_name}': 'for_each' second argument must be a mapping name",
                line,
                col,
            )
            return None
        if "." in target_arg:
            if target_arg in qualified_transitions:
                tr_owner, tr_ref = qualified_transitions[target_arg]
                if tr_owner in dynamic_shapes:
                    if tr_owner != sp_q:
                        add_issue(
                            f"Species Error in '{context_name}': Cannot apply mapping '{target_arg}' of species '{tr_owner}' to instances of '{sp_q}'",
                            line,
                            col,
                        )
                        return None
                    check_b_access(tr_ref, target_arg)
                    return ("species", tr_owner, tr_ref)
                check_b_access(tr_ref, target_arg)
                return ("mapping", tr_owner, tr_ref)
            if target_arg in qualified_states or target_arg in shape_qnames or target_arg in dynamic_shapes or target_arg in qualified_unknowns:
                add_issue(
                    f"Call Error in '{context_name}': Cannot apply non-mapping '{target_arg}' in 'for_each'; expected a mapping",
                    line,
                    col,
                )
            else:
                add_issue(
                    f"Name Error in '{context_name}': Unresolved mapping '{target_arg}' in 'for_each'",
                    line,
                    col,
                )
            return None

        sp_mem = container_members.get(sp_q, {}).get(target_arg)
        p_mem = container_members.get(parent, {}).get(target_arg)
        inner_tr = (
            mapping_inner_members.get(current_mapping, {}).get(target_arg)
            if current_mapping else None
        )
        sp_is_map = bool(sp_mem and sp_mem[0] == "Mapping")
        p_is_map = bool(p_mem and p_mem[0] == "Mapping")
        inner_is_map = inner_tr is not None

        if sp_is_map and (p_is_map or inner_is_map):
            add_issue(
                f"Name Error in '{context_name}': Ambiguous mapping '{target_arg}' in 'for_each' (defined in both '{sp_q}' and '{parent}'; use qualified name '{sp_q}.{target_arg}' or '{parent}.{target_arg}')",
                line,
                col,
            )
            return None
        if sp_is_map:
            tr_ref = sp_mem[1]
            check_b_access(tr_ref, f"{sp_q}.{target_arg}")
            return ("species", sp_q, tr_ref)
        if p_is_map:
            tr_ref = p_mem[1]
            check_b_access(tr_ref, f"{parent}.{target_arg}")
            return ("mapping", parent, tr_ref)
        if inner_is_map:
            check_b_access(inner_tr, f"{current_mapping}.{target_arg}")
            return ("mapping", None, inner_tr)
        if sp_mem is not None:
            add_issue(
                f"Call Error in '{context_name}': Cannot use {sp_mem[0].lower()} '{target_arg}' of '{sp_q}' as a mapping in 'for_each'",
                line,
                col,
            )
            return None
        if p_mem is not None:
            add_issue(
                f"Call Error in '{context_name}': Cannot use {p_mem[0].lower()} '{target_arg}' of '{parent}' as a mapping in 'for_each'",
                line,
                col,
            )
            return None
        add_issue(
            f"Name Error in '{context_name}': Dynamic shape '{sp_q}' has no mapping '{target_arg}'",
            line,
            col,
        )
        return None

    def check_dynamic_op_call(
        call: Call,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        current_mapping: Optional[str],
        in_path: bool,
    ) -> Optional[_VType]:
        line, col = call.line, call.column
        if call.name == "spawn":
            if not in_path:
                add_issue(
                    f"Spawn Error in '{context_name}': 'spawn' is only allowed inside a mapping path",
                    line,
                    col,
                )
                return None
            if len(call.args) < 1:
                add_issue(
                    f"Spawn Error in '{context_name}': 'spawn' requires at least 1 dynamic shape argument, got 0",
                    line,
                    col,
                )
                return None
            if isinstance(call.args[0], IRNamedArg):
                add_issue(
                    f"Spawn Error in '{context_name}': 'spawn' first argument must be a dynamic shape (species) name, not named argument '{call.args[0].name}'",
                    call.args[0].line or line,
                    call.args[0].column or col,
                )
                return None
            sp_q = resolve_dynamic_species_arg(
                call.args[0], current_container, context_name, line, col, "spawn"
            )
            if sp_q is None:
                return None
            sp_node = dynamic_shapes[sp_q]
            sp_props: Dict[str, Optional[_VType]] = {
                st.name: normalize_vtype(_parse_type_str(st.type), sp_q)
                for st in sp_node.states
            }
            seen_props: Set[str] = set()
            for init_arg in call.args[1:]:
                if not isinstance(init_arg, IRNamedArg):
                    add_issue(
                        f"Spawn Error in '{context_name}': Initial arguments to 'spawn' must be named 'property = value'",
                        line,
                        col,
                    )
                    continue
                i_line = init_arg.line or line
                i_col = init_arg.column or col
                if init_arg.name in seen_props:
                    add_issue(
                        f"Spawn Error in '{context_name}': Duplicate initial argument '{init_arg.name}' in 'spawn({sp_q}, ...)'",
                        i_line,
                        i_col,
                    )
                    continue
                seen_props.add(init_arg.name)
                if init_arg.name not in sp_props:
                    add_issue(
                        f"Spawn Error in '{context_name}': Dynamic shape '{sp_q}' has no property '{init_arg.name}'",
                        i_line,
                        i_col,
                    )
                    continue
                validate_expr(
                    init_arg.value, current_container, local_scope, context_name, i_line, i_col,
                    current_mapping=current_mapping, in_path=True,
                )
                prop_vt = sp_props[init_arg.name]
                if prop_vt is not None:
                    check_value_compat(
                        init_arg.value, prop_vt, local_scope, current_container, current_mapping,
                        context_name, i_line, i_col,
                        label=f"initial argument '{init_arg.name}' of '{sp_q}'",
                        strict_literals=True,
                    )
            return _VType("Ref", [_VType(sp_q)])
        if call.name == "despawn":
            if not in_path:
                add_issue(
                    f"Despawn Error in '{context_name}': 'despawn' is only allowed inside a mapping path",
                    line,
                    col,
                )
                return None
            if len(call.args) != 1:
                add_issue(
                    f"Despawn Error in '{context_name}': 'despawn' requires exactly 1 reference argument, got {len(call.args)}",
                    line,
                    col,
                )
                return None
            validate_expr(
                call.args[0], current_container, local_scope, context_name, line, col,
                current_mapping=current_mapping, in_path=True,
            )
            vt = infer_type(call.args[0], local_scope, current_container, current_mapping)
            if vt.name != "Ref" or not vt.params or vt.params[0].name not in dynamic_shapes:
                add_issue(
                    f"Despawn Error in '{context_name}': 'despawn' requires a Ref<Species> argument, got {vt}",
                    line,
                    col,
                )
                return None
            sp_q = vt.params[0].name
            parent = dynamic_shape_parents[sp_q]
            if parent != current_container:
                caller_desc = current_container or current_mapping or context_name
                add_issue(
                    f"Access Error in '{context_name}': Only direct mappings of parent container '{parent}' can despawn instances of '{sp_q}' (called from '{caller_desc}')",
                    line,
                    col,
                )
            return None
        if call.name == "count_of":
            if not (1 <= len(call.args) <= 2):
                add_issue(
                    f"Dynamic Error in '{context_name}': 'count_of' requires 1 or 2 arguments (species, optional comparison predicate), got {len(call.args)}",
                    line,
                    col,
                )
                return None
            sp_q = resolve_dynamic_species_arg(
                call.args[0], current_container, context_name, line, col, "count_of"
            )
            if sp_q is not None and len(call.args) == 2:
                pred = call.args[1]
                if not isinstance(pred, IRComparisonExpr):
                    add_issue(
                        f"Dynamic Error in '{context_name}': 'count_of' second argument must be a comparison predicate ('<', '>', '=')",
                        line,
                        col,
                    )
                else:
                    check_comparison_expr(
                        pred, current_container, local_scope, context_name,
                        current_mapping=current_mapping, predicate_species=sp_q,
                    )
            return _VType("Number") if sp_q is not None else None
        if call.name == "select_one":
            if len(call.args) != 2:
                add_issue(
                    f"Dynamic Error in '{context_name}': 'select_one' requires exactly 2 arguments (species, comparison predicate), got {len(call.args)}",
                    line,
                    col,
                )
                return None
            sp_q = resolve_dynamic_species_arg(
                call.args[0], current_container, context_name, line, col, "select_one"
            )
            if sp_q is None:
                return None
            pred = call.args[1]
            if not isinstance(pred, IRComparisonExpr):
                add_issue(
                    f"Dynamic Error in '{context_name}': 'select_one' second argument must be a comparison predicate ('<', '>', '=')",
                    line,
                    col,
                )
                return None
            check_comparison_expr(
                pred, current_container, local_scope, context_name,
                current_mapping=current_mapping, predicate_species=sp_q,
            )
            return _VType("Ref", [_VType(sp_q)])
        if call.name == "instances_of":
            if current_mapping is None:
                add_issue(
                    f"Access Error in '{context_name}': 'instances_of' is only allowed inside a direct mapping of the species's parent container",
                    line,
                    col,
                )
                return None
            if len(call.args) != 1:
                add_issue(
                    f"Dynamic Error in '{context_name}': 'instances_of' requires exactly 1 dynamic shape argument, got {len(call.args)}",
                    line,
                    col,
                )
                return None
            sp_q = resolve_dynamic_species_arg(
                call.args[0], current_container, context_name, line, col, "instances_of"
            )
            return _VType("List", [_VType("Ref", [_VType(sp_q)])]) if sp_q is not None else None
        if call.name == "for_each":
            if not in_path:
                add_issue(
                    f"Dynamic Error in '{context_name}': 'for_each' is only allowed inside a mapping path",
                    line,
                    col,
                )
                return None
            if len(call.args) < 2:
                add_issue(
                    f"Dynamic Error in '{context_name}': 'for_each' requires at least 2 arguments (list expression and mapping name), got {len(call.args)}",
                    line,
                    col,
                )
                return None
            list_expr = call.args[0]
            target_arg = call.args[1]
            extra_args = call.args[2:]
            validate_expr(
                list_expr, current_container, local_scope, context_name, line, col,
                current_mapping=current_mapping, in_path=True,
            )
            list_t = infer_type(list_expr, local_scope, current_container, current_mapping)
            if (
                list_t.name != "List"
                or not list_t.params
                or list_t.params[0].name != "Ref"
                or not list_t.params[0].params
                or list_t.params[0].params[0].name not in dynamic_shapes
            ):
                add_issue(
                    f"Type Mismatch in '{context_name}': 'for_each' first argument must have type List<Ref<Species>>, got {list_t}",
                    line,
                    col,
                )
                return None
            sp_q = list_t.params[0].params[0].name
            parent = dynamic_shape_parents[sp_q]
            if current_mapping is None or parent != current_container:
                caller_desc = current_container or current_mapping or context_name
                add_issue(
                    f"Access Error in '{context_name}': Only direct mappings of parent container '{parent}' can iterate over instances of '{sp_q}' with 'for_each' (called from '{caller_desc}')",
                    line,
                    col,
                )
                return None
            resolved = resolve_for_each_target(
                target_arg, sp_q, parent, current_container, current_mapping, context_name, line, col
            )
            for ex in extra_args:
                validate_expr(
                    ex, current_container, local_scope, context_name, line, col,
                    current_mapping=current_mapping, in_path=True,
                )
            if resolved is None:
                return None
            mode, tr_owner, tr_ref = resolved
            tr_qn = tr_ref.qualified_name or (f"{tr_owner}.{tr_ref.name}" if tr_owner else (tr_ref.name or ""))
            if mode == "species":
                check_call_args(
                    tr_owner, tr_ref, extra_args, local_scope, current_container,
                    current_mapping, context_name, line, col, strict_arity=True,
                )
            else:
                expected_ref = _VType("Ref", [_VType(sp_q)])
                if not tr_ref.params:
                    add_issue(
                        f"Call Error in '{context_name}': Mapping '{tr_qn}' used in 'for_each' must accept a first parameter of type {expected_ref}",
                        line,
                        col,
                    )
                    return None
                first_pt = normalize_vtype(_parse_type_str(tr_ref.params[0].type), tr_owner)
                if not _is_equivalent(first_pt, expected_ref, local_scope):
                    add_issue(
                        f"Type Mismatch in '{context_name}': First parameter '{tr_ref.params[0].name}' of '{tr_qn}' must have type {expected_ref}, got {first_pt}",
                        line,
                        col,
                    )
                if len(extra_args) != len(tr_ref.params) - 1:
                    add_issue(
                        f"Call Error in '{context_name}': Mapping '{tr_qn}' in 'for_each' expects {len(tr_ref.params) - 1} extra argument(s), got {len(extra_args)}",
                        line,
                        col,
                    )
                for ex, param in zip(extra_args, tr_ref.params[1:]):
                    norm_pt = normalize_vtype(_parse_type_str(param.type), tr_owner)
                    if norm_pt is not None:
                        check_value_compat(
                            ex, norm_pt, local_scope, current_container, current_mapping,
                            context_name, line, col,
                            label=f"parameter '{param.name}' of '{tr_qn}'",
                        )
            return None
        return None

    def check_numeric_operand(
        operand: Any,
        op: str,
        scope: Dict[str, _VType],
        current_container: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        predicate_species: Optional[str] = None,
        op_kind: str = "Arithmetic",
    ) -> None:
        if isinstance(operand, StringLitStr):
            add_issue(
                f"Type Mismatch in '{context_name}': {op_kind} operator '{op}' requires Number operand, got String '{operand}'",
                line,
                col,
            )
            return
        if isinstance(operand, NumberLitStr):
            return
        if isinstance(operand, LiteralStr):
            try:
                float(operand)
            except (ValueError, TypeError):
                add_issue(
                    f"Type Mismatch in '{context_name}': {op_kind} operator '{op}' requires Number operand, got '{operand}'",
                    line,
                    col,
                )
            return
        vt = infer_type(
            operand, scope, current_container, current_mapping, predicate_species=predicate_species
        )
        if vt.name not in ("Number", "Unknown"):
            add_issue(
                f"Type Mismatch in '{context_name}': {op_kind} operator '{op}' requires Number operand, got {vt}",
                line,
                col,
            )

    def check_comparison_expr(
        expr: IRComparisonExpr,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ) -> None:
        e_line = expr.line
        e_col = expr.column
        validate_expr(
            expr.left, current_container, local_scope, context_name,
            e_line, e_col, current_mapping=current_mapping,
            in_path=False, predicate_species=predicate_species,
        )
        validate_expr(
            expr.right, current_container, local_scope, context_name,
            e_line, e_col, current_mapping=current_mapping,
            in_path=False, predicate_species=predicate_species,
        )
        if expr.op in ("<", ">", "<=", ">="):
            check_numeric_operand(
                expr.left, expr.op, local_scope, current_container, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
                op_kind="Comparison",
            )
            check_numeric_operand(
                expr.right, expr.op, local_scope, current_container, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
                op_kind="Comparison",
            )
        elif expr.op in ("=", "!="):
            lt = infer_type(
                expr.left, local_scope, current_container, current_mapping,
                predicate_species=predicate_species,
            )
            rt = infer_type(
                expr.right, local_scope, current_container, current_mapping,
                predicate_species=predicate_species,
            )
            if lt.name != "Unknown" and rt.name != "Unknown" and not _is_equivalent(lt, rt, local_scope):
                add_issue(
                    f"Type Mismatch in '{context_name}': Cannot compare {lt} and {rt} with '{expr.op}'",
                    e_line,
                    e_col,
                )

    def check_unknown_usage(
        uqname: str,
        is_call: bool,
        args: List[Any],
        scope: Dict[str, _VType],
        current_container: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ) -> None:
        unk_node = qualified_unknowns.get(uqname)
        if unk_node is None:
            return
        if is_call:
            if len(unk_node.params) == 0:
                if len(args) > 0:
                    add_issue(
                        f"Boundary Error in '{context_name}': Input point '{uqname}' declares no parameters and cannot accept undeclared argument(s)",
                        line,
                        col,
                    )
                return
            if len(args) != len(unk_node.params):
                add_issue(
                    f"Call Error in '{context_name}': Input point '{uqname}' expects {len(unk_node.params)} argument(s), got {len(args)}",
                    line,
                    col,
                )
            for arg, param in zip(args, unk_node.params):
                validate_expr(
                    arg, current_container, scope, context_name, line, col,
                    current_mapping=current_mapping, in_path=False,
                )
                pt = _parse_type_str(param.type)
                if pt is not None:
                    check_value_compat(
                        arg, pt, scope, current_container, current_mapping,
                        context_name, line, col,
                        label=f"input parameter '{param.name}' of '{uqname}'",
                        strict_literals=True,
                    )
        else:
            if len(unk_node.params) > 0:
                add_issue(
                    f"Boundary Error in '{context_name}': Typed input point '{uqname}' requires {len(unk_node.params)} argument(s)",
                    line,
                    col,
                )

    def validate_expr(
        expr: Any,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        line: int,
        col: int,
        current_mapping: Optional[str] = None,
        in_path: bool = False,
        predicate_species: Optional[str] = None,
    ) -> None:
        if expr is None or isinstance(expr, LiteralStr):
            return
        if isinstance(expr, IRComparisonExpr):
            check_comparison_expr(
                expr, current_container, local_scope, context_name,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, IRBinaryExpr):
            e_line = expr.line or line
            e_col = expr.column or col
            validate_expr(
                expr.left, current_container, local_scope, context_name,
                e_line, e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            validate_expr(
                expr.right, current_container, local_scope, context_name,
                e_line, e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            check_numeric_operand(
                expr.left, expr.op, local_scope, current_container, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            check_numeric_operand(
                expr.right, expr.op, local_scope, current_container, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, IRUnaryExpr):
            e_line = expr.line or line
            e_col = expr.column or col
            validate_expr(
                expr.operand, current_container, local_scope, context_name,
                e_line, e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            check_numeric_operand(
                expr.operand, expr.op, local_scope, current_container, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, IRNamedArg):
            add_issue(
                f"Call Error in '{context_name}': Named argument '{expr.name} = ...' is only allowed inside 'spawn(...)'",
                expr.line or line,
                expr.column or col,
            )
            return
        if isinstance(expr, Call):
            e_line = expr.line or line
            e_col = expr.column or col
            if expr.name in DYNAMIC_OP_NAMES:
                check_dynamic_op_call(
                    expr, current_container, local_scope, context_name,
                    current_mapping=current_mapping, in_path=in_path,
                )
                return
            kind, resolved_obj = resolve_name(
                expr.name, current_container, local_scope, context_name,
                e_line, e_col, has_call_args=True,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            if kind == "Unknown":
                check_unknown_usage(
                    resolved_obj, True, expr.args, local_scope, current_container,
                    current_mapping, context_name, e_line, e_col,
                )
                return
            for arg in expr.args:
                validate_expr(
                    arg, current_container, local_scope, context_name,
                    e_line, e_col,
                    current_mapping=current_mapping, in_path=in_path,
                    predicate_species=predicate_species,
                )
            if kind in ("Mapping", "RefMapping"):
                tr_owner, tr_ref = resolved_obj
                check_call_args(
                    tr_owner, tr_ref, expr.args, local_scope, current_container,
                    current_mapping, context_name, e_line, e_col,
                    strict_arity=(kind == "RefMapping"),
                )
            return
        if isinstance(expr, str):
            kind, resolved_obj = resolve_name(
                expr, current_container, local_scope, context_name,
                line, col, has_call_args=False,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            if kind == "RefMapping":
                add_issue(
                    f"Call Error in '{context_name}': Reference mapping '{expr}' must be called with '()' in expression position",
                    line,
                    col,
                )
            elif kind == "Unknown":
                check_unknown_usage(
                    resolved_obj, False, [], local_scope, current_container,
                    current_mapping, context_name, line, col,
                )

    def validate_invariant(
        inv: IRInvariant,
        current_container: Optional[str],
        local_scope: Dict[str, _VType],
        context_name: str,
        current_mapping: Optional[str] = None,
    ) -> None:
        if inv.predicate is None:
            validate_expr(
                inv.left, current_container, local_scope, context_name, inv.line, inv.column,
                current_mapping=current_mapping,
            )
            validate_expr(
                inv.right, current_container, local_scope, context_name, inv.line, inv.column,
                current_mapping=current_mapping,
            )
            return
        if inv.predicate == "monotonic" and inv.args:
            arg0 = inv.args[0]
            if isinstance(arg0, str) and not isinstance(arg0, LiteralStr) and _QUALIFIED_IDENT_RE.fullmatch(arg0):
                resolve_name(
                    arg0, current_container, local_scope, context_name, inv.line, inv.column,
                    current_mapping=current_mapping,
                )

    def infer_type(
        val: Any,
        scope: Dict[str, _VType],
        current_container: Optional[str],
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ) -> _VType:
        if isinstance(val, IRComparisonExpr):
            return _VType("Boolean")
        if isinstance(val, (IRBinaryExpr, IRUnaryExpr)):
            return _VType("Number")
        if isinstance(val, Call):
            if val.name == "pair" and len(val.args) == 2:
                return _VType(
                    "*",
                    [
                        infer_type(val.args[0], scope, current_container, current_mapping, predicate_species),
                        infer_type(val.args[1], scope, current_container, current_mapping, predicate_species),
                    ],
                )
            if val.name in ("fst", "snd") and len(val.args) == 1:
                inner = infer_type(val.args[0], scope, current_container, current_mapping, predicate_species)
                if inner.name == "*" and len(inner.params) == 2:
                    return inner.params[0] if val.name == "fst" else inner.params[1]
                return _VType("Unknown")
            if val.name == "spawn" and len(val.args) >= 1 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if "." in arg0 and arg0 in dynamic_shapes:
                    return _VType("Ref", [_VType(arg0)])
                if "." not in arg0 and current_container:
                    c_m = container_members.get(current_container, {})
                    if arg0 in c_m and c_m[arg0][0] == "Species":
                        return _VType("Ref", [_VType(f"{current_container}.{arg0}")])
                return _VType("Unknown")
            if val.name == "select_one" and len(val.args) == 2 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if "." in arg0 and arg0 in dynamic_shapes:
                    return _VType("Ref", [_VType(arg0)])
                if "." not in arg0 and current_container:
                    c_m = container_members.get(current_container, {})
                    if arg0 in c_m and c_m[arg0][0] == "Species":
                        return _VType("Ref", [_VType(f"{current_container}.{arg0}")])
                return _VType("Unknown")
            if val.name == "instances_of" and len(val.args) == 1 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if "." in arg0 and arg0 in dynamic_shapes:
                    return _VType("List", [_VType("Ref", [_VType(arg0)])])
                if "." not in arg0 and current_container:
                    c_m = container_members.get(current_container, {})
                    if arg0 in c_m and c_m[arg0][0] == "Species":
                        return _VType("List", [_VType("Ref", [_VType(f"{current_container}.{arg0}")])])
                return _VType("Unknown")
            if val.name == "count_of" and 1 <= len(val.args) <= 2:
                return _VType("Number")
            if val.name in ("despawn", "for_each"):
                return _VType("Unknown")
            tr_info: Optional[Tuple[Optional[str], Transition]] = None
            if "." in val.name:
                tr_info = qualified_transitions.get(val.name)
                if tr_info is None:
                    recv_n, meth_n = val.name.rsplit(".", 1)
                    rt = None
                    if recv_n in scope:
                        rt = scope[recv_n]
                    elif "." not in recv_n and current_container and recv_n in container_members.get(current_container, {}):
                        mk, mn = container_members[current_container][recv_n]
                        if mk == "Property":
                            rt = normalize_vtype(_parse_type_str(mn.type), current_container)
                    elif "." in recv_n and recv_n in qualified_states:
                        ow, st_n = qualified_states[recv_n]
                        if ow == current_container:
                            rt = normalize_vtype(_parse_type_str(st_n.type), current_container)
                    if rt is not None and rt.name == "Ref" and rt.params and rt.params[0].name in dynamic_shapes:
                        sp_q = rt.params[0].name
                        sp_mem = container_members.get(sp_q, {})
                        if meth_n in sp_mem and sp_mem[meth_n][0] == "Mapping":
                            tr_info = (sp_q, sp_mem[meth_n][1])
            else:
                if current_mapping and val.name in mapping_inner_members.get(current_mapping, {}):
                    tr_info = (None, mapping_inner_members[current_mapping][val.name])
                elif current_container:
                    tr_info = qualified_transitions.get(f"{current_container}.{val.name}")
            if tr_info is not None:
                tr_owner, tr_ref = tr_info
                t = normalize_vtype(_parse_type_str(tr_ref.output_type), tr_owner)
                return t if t is not None else _VType("Unknown")
            info = stdlib_symbols.get(val.name, {})
            target = info.get("target")
            if isinstance(target, str):
                t = _parse_type_str(target)
                return t if t is not None else _VType("Unknown")
            return _VType("Unknown")
        if isinstance(val, str):
            if isinstance(val, StringLitStr):
                return _VType("String")
            if isinstance(val, NumberLitStr):
                return _VType("Number")
            if isinstance(val, LiteralStr):
                try:
                    float(val)
                    return _VType("Number")
                except ValueError:
                    return _VType("String")
            if val in ("true", "false"):
                return _VType("Boolean")
            if "." not in val and predicate_species is not None:
                sp_mem = container_members.get(predicate_species, {}).get(val)
                if sp_mem is not None and sp_mem[0] == "Property":
                    t = normalize_vtype(_parse_type_str(sp_mem[1].type), predicate_species)
                    if t is not None:
                        return t
            if "." in val and val in qualified_states:
                owner, st = qualified_states[val]
                if owner == current_container:
                    t = normalize_vtype(_parse_type_str(st.type), current_container)
                    if t is not None:
                        return t
            if val in qualified_unknowns:
                # A value coming from a declared unknown carries no
                # statically determinable type (Axiom 8).
                return _VType("Unknown")
            if val in scope:
                return scope[val]
            c_mem = container_members.get(current_container, {}) if current_container else {}
            if val in c_mem:
                kind, node = c_mem[val]
                if kind == "Property":
                    t = normalize_vtype(_parse_type_str(node.type), current_container)
                    if t is not None:
                        return t
                if kind == "Unknown":
                    return _VType("Unknown")
                if kind == "Shape":
                    return _VType(f"{current_container}.{val}")
                return _VType(val)
            if val in stdlib_symbols or val in space_names or val in shape_qnames:
                return _VType(val)
            try:
                float(val)
                return _VType("Number")
            except ValueError:
                return _VType("String")
        return _VType("Unknown")

    def verify_update_step(
        step: StateUpdate,
        current_container: Optional[str],
        scope: Dict[str, _VType],
        local_props: Set[str],
        context_name: str,
        current_mapping: Optional[str],
    ) -> None:
        target = step.target
        caller_desc = current_container or current_mapping or context_name
        target_type: Optional[_VType] = None

        if "." in target:
            if target in qualified_states:
                owner, st = qualified_states[target]
                if owner != current_container:
                    add_issue(
                        f"Access Error in '{context_name}': Cannot write property '{target}' from '{caller_desc}'; properties can only be modified by direct mappings of their owning container",
                        step.line,
                        step.column,
                    )
                else:
                    target_type = normalize_vtype(_parse_type_str(st.type), current_container)
            elif target in qualified_transitions:
                add_issue(
                    f"Write Error in '{context_name}': Cannot assign to mapping '{target}'; update target must be a property of the owning container",
                    step.line,
                    step.column,
                )
            elif target in qualified_unknowns:
                add_issue(
                    f"Write Error in '{context_name}': Cannot assign to unknown '{target}'; update target must be a property of the owning container",
                    step.line,
                    step.column,
                )
            elif target in shape_qnames:
                add_issue(
                    f"Write Error in '{context_name}': Cannot assign to shape '{target}'; update target must be a property of the owning container",
                    step.line,
                    step.column,
                )
            else:
                recv_n, mem_n = target.rsplit(".", 1)
                recv_info = resolve_ref_receiver(
                    recv_n, current_container, scope, context_name, step.line, step.column, current_mapping
                )
                if recv_info is not None:
                    _, recv_t, had_err = recv_info
                    if not had_err and recv_t is not None and recv_t.name == "Ref" and recv_t.params and recv_t.params[0].name in dynamic_shapes:
                        sp_q = recv_t.params[0].name
                        add_issue(
                            f"Access Error in '{context_name}': Cannot write property '{mem_n}' of dynamic shape '{sp_q}' through reference '{recv_n}'; properties can only be modified by direct mappings of their owning container",
                            step.line,
                            step.column,
                        )
                    elif not had_err:
                        add_issue(
                            f"Name Error in '{context_name}': Unresolved qualified name '{target}'",
                            step.line,
                            step.column,
                        )
                else:
                    add_issue(
                        f"Name Error in '{context_name}': Unresolved qualified name '{target}'",
                        step.line,
                        step.column,
                    )
        elif target in BUILTIN_VALUE_NAMES:
            add_issue(
                f"Write Error in '{context_name}': Cannot assign to builtin '{target}'; update target must be a property of the owning container",
                step.line,
                step.column,
            )
        elif target in scope:
            if target in local_props:
                add_issue(
                    f"Write Error in '{context_name}': Cannot modify local property '{target}'; mapping local properties are temporary bindings and immutable",
                    step.line,
                    step.column,
                )
            else:
                add_issue(
                    f"Write Error in '{context_name}': Cannot modify parameter '{target}'; only owning container properties can be updated",
                    step.line,
                    step.column,
                )
        elif current_mapping and target in mapping_inner_members.get(current_mapping, {}):
            add_issue(
                f"Write Error in '{context_name}': Cannot assign to nested mapping '{target}'; update target must be a property of the owning container",
                step.line,
                step.column,
            )
        elif current_container and target in container_members.get(current_container, {}):
            kind, node = container_members[current_container][target]
            if kind == "Property":
                target_type = normalize_vtype(_parse_type_str(node.type), current_container)
            else:
                add_issue(
                    f"Write Error in '{context_name}': Cannot assign to {kind.lower()} '{target}'; update target must be a property of the owning container",
                    step.line,
                    step.column,
                )
        elif target in space_names:
            add_issue(
                f"Write Error in '{context_name}': Cannot assign to space '{target}'; update target must be a property of the owning container",
                step.line,
                step.column,
            )
        elif target in stdlib_symbols:
            add_issue(
                f"Write Error in '{context_name}': Cannot assign to stdlib symbol '{target}'; update target must be a property of the owning container",
                step.line,
                step.column,
            )
        elif target in all_member_owners:
            owner_qname, owner_kind = all_member_owners[target][0]
            if owner_kind == "Property":
                add_issue(
                    f"Access Error in '{context_name}': Cannot write external property '{target}' (defined in '{owner_qname}') from '{caller_desc}'",
                    step.line,
                    step.column,
                )
            else:
                add_issue(
                    f"Write Error in '{context_name}': Cannot write external {owner_kind.lower()} '{target}' (defined in '{owner_qname}') from '{caller_desc}'",
                    step.line,
                    step.column,
                )
        else:
            add_issue(
                f"Name Error in '{context_name}': Undeclared undefined name '{target}' (declare with 'unknown {target}' if intentionally unknown)",
                step.line,
                step.column,
            )

        validate_expr(
            step.value,
            current_container,
            scope,
            context_name,
            step.line,
            step.column,
            current_mapping=current_mapping,
            in_path=True,
        )

        if target_type is not None:
            check_value_compat(
                step.value,
                target_type,
                scope,
                current_container,
                current_mapping,
                context_name,
                step.line,
                step.column,
                label=f"property '{target}'",
            )

    def verify_steps(
        context_name: str,
        steps: List[IRNode],
        expected_src: Optional[_VType],
        expected_dst: Optional[_VType],
        scope: Dict[str, _VType],
        current_container: Optional[str],
        fallback_line: int,
        fallback_col: int,
        current_mapping: Optional[str] = None,
        local_props: Optional[Set[str]] = None,
    ) -> None:
        if local_props is None:
            local_props = set()
        if not steps:
            add_issue(
                f"Path in '{context_name}' must have at least one step.",
                fallback_line,
                fallback_col,
            )
            return

        cursor_type = expected_src
        for step in steps:
            if isinstance(step, StateUpdate):
                verify_update_step(
                    step,
                    current_container,
                    scope,
                    local_props,
                    context_name,
                    current_mapping,
                )
                # Property update preserves cursor_type unchanged
                continue

            if isinstance(step, Transition):
                # No scope-chain copy from enclosing mapping; only lambda's own params
                lam_scope: Dict[str, _VType] = {}
                for p in step.params:
                    check_type_str(p.type, "anonymous", p.line, p.column, current_container)
                    pt = normalize_vtype(_parse_type_str(p.type), current_container)
                    if pt is not None:
                        lam_scope[p.name] = pt
                verify_steps(
                    "anonymous",
                    step.body,
                    None,
                    None,
                    lam_scope,
                    current_container,
                    step.line,
                    step.column,
                    current_mapping=current_mapping,
                    local_props=set(),
                )
                cursor_type = None
                continue

            if isinstance(step, Branch):
                if isinstance(step.target, IRComparisonExpr):
                    validate_expr(
                        step.target, current_container, scope, context_name,
                        step.target.line or step.line, step.target.column or step.column,
                        current_mapping=current_mapping, in_path=False,
                    )
                else:
                    resolve_name(
                        step.target, current_container, scope, context_name,
                        step.line, step.column, has_call_args=False,
                        current_mapping=current_mapping,
                    )
                for case in step.cases:
                    verify_steps(
                        f"case {case.value}",
                        case.steps,
                        cursor_type,
                        None,
                        scope,
                        current_container,
                        case.line,
                        case.column,
                        current_mapping=current_mapping,
                        local_props=local_props,
                    )
                cursor_type = None
                continue

            if isinstance(step, IRComparisonExpr):
                validate_expr(
                    step, current_container, scope, context_name,
                    step.line, step.column,
                    current_mapping=current_mapping, in_path=False,
                )
                cursor_type = _VType("Boolean")
                continue

            if isinstance(step, (IRBinaryExpr, IRUnaryExpr)):
                validate_expr(
                    step, current_container, scope, context_name,
                    step.line, step.column,
                    current_mapping=current_mapping, in_path=False,
                )
                cursor_type = _VType("Number")
                continue

            if not isinstance(step, Call):
                continue

            step_name = step.name
            is_explicit = step.explicit_call or bool(step.args)

            if not is_explicit and isinstance(step_name, NumberLitStr):
                cursor_type = _VType("Number")
                continue

            if is_explicit and step_name in DYNAMIC_OP_NAMES:
                dyn_t = check_dynamic_op_call(
                    step, current_container, scope, context_name,
                    current_mapping=current_mapping, in_path=True,
                )
                if dyn_t is not None:
                    cursor_type = dyn_t
                continue

            if step_name in ("fst", "snd"):
                for arg in step.args:
                    validate_expr(
                        arg, current_container, scope, context_name, step.line, step.column,
                        current_mapping=current_mapping, in_path=True,
                    )
                rc = (
                    scope[cursor_type.name]
                    if (cursor_type is not None and cursor_type.name in scope)
                    else cursor_type
                )
                if rc is None or rc.name != "*":
                    add_issue(
                        f"Projection Error in '{context_name}': '{step_name}' requires a Product Type source, got {cursor_type}",
                        step.line,
                        step.column,
                    )
                else:
                    cursor_type = rc.params[0] if step_name == "fst" else rc.params[1]
                continue

            if step_name == "pair":
                for arg in step.args:
                    validate_expr(
                        arg, current_container, scope, context_name, step.line, step.column,
                        current_mapping=current_mapping, in_path=True,
                    )
                if len(step.args) == 2:
                    cursor_type = _VType(
                        "*",
                        [
                            infer_type(step.args[0], scope, current_container, current_mapping),
                            infer_type(step.args[1], scope, current_container, current_mapping),
                        ],
                    )
                else:
                    add_issue(
                        f"Pair Error in '{context_name}': 'pair' requires 2 arguments",
                        step.line,
                        step.column,
                    )
                continue

            kind, resolved_obj = resolve_name(
                step_name,
                current_container,
                scope,
                context_name,
                step.line,
                step.column,
                has_call_args=is_explicit,
                current_mapping=current_mapping,
            )

            if kind == "Unknown":
                check_unknown_usage(
                    resolved_obj, is_explicit, step.args, scope, current_container,
                    current_mapping, context_name, step.line, step.column,
                )
                # Axiom 8: declared unknown preserves cursor_type unchanged
                continue

            for arg in step.args:
                validate_expr(
                    arg, current_container, scope, context_name, step.line, step.column,
                    current_mapping=current_mapping, in_path=True,
                )

            if is_explicit and kind in ("Mapping", "RefMapping"):
                tr_owner, tr_ref = resolved_obj
                check_call_args(
                    tr_owner, tr_ref, step.args, scope, current_container,
                    current_mapping, context_name, step.line, step.column,
                    strict_arity=(kind == "RefMapping"),
                )

            is_type_step = False
            type_step_name = step_name
            if kind in ("Space", "Shape"):
                is_type_step = True
                type_step_name = resolved_obj
            elif kind == "Stdlib":
                sym = resolved_obj
                if sym.get("type") in ("Space", "Manifold") or sym.get("class") in ("Shape", "Manifold"):
                    is_type_step = True

            if is_type_step:
                next_type = _VType(type_step_name)
                if cursor_type is not None and not _is_equivalent(
                    cursor_type, next_type, scope
                ):
                    cp = _resolve_type_properties(cursor_type, scope, stdlib_symbols)
                    np_ = _resolve_type_properties(next_type, scope, stdlib_symbols)
                    ce = cp.get("euler_characteristic")
                    ne = np_.get("euler_characteristic")
                    if ce is not None and ne is not None and ce != ne:
                        add_issue(
                            f"Topological Violation in '{context_name}': {cursor_type}(X={ce}) -> {step_name}(X={ne})",
                            step.line,
                            step.column,
                        )
                cursor_type = next_type
                continue

            ss: Optional[_VType] = None
            st: Optional[_VType] = None
            if kind in ("Mapping", "RefMapping"):
                tr_owner, tr_ref = resolved_obj
                if not (bool(step.args) and bool(tr_ref.params)):
                    ss = normalize_vtype(_parse_type_str(tr_ref.input_type), tr_owner)
                st = normalize_vtype(_parse_type_str(tr_ref.output_type), tr_owner)
            elif kind == "Stdlib":
                raw_src = resolved_obj.get("source")
                raw_dst = resolved_obj.get("target")
                if isinstance(raw_src, str):
                    ss = _parse_type_str(raw_src)
                if isinstance(raw_dst, str):
                    st = _parse_type_str(raw_dst)

            if (
                ss is not None
                and cursor_type is not None
                and not _is_equivalent(cursor_type, ss, scope)
                and step_name != "init"
            ):
                add_issue(
                    f"Composition Error in '{context_name}': Step '{step_name}' expects source {ss}, but previous output was {cursor_type}",
                    step.line,
                    step.column,
                )

            if st is not None:
                cursor_type = st
            elif step_name == "init":
                if expected_src is not None and expected_dst is not None:
                    sp = _resolve_type_properties(expected_src, scope, stdlib_symbols)
                    dp = _resolve_type_properties(expected_dst, scope, stdlib_symbols)
                    se, de = sp.get("euler_characteristic"), dp.get("euler_characteristic")
                    if se is not None and de is not None and se != de:
                        add_issue(
                            f"Topological Violation in '{context_name}': {expected_src}(X={se}) -> {expected_dst}(X={de})",
                            step.line,
                            step.column,
                        )
                    so, do = sp.get("is_orientable"), dp.get("is_orientable")
                    if so is not None and do is not None and so != do:
                        add_issue(
                            f"Orientation Violation in '{context_name}': {expected_src}(Orientable={so}) -> {expected_dst}(Orientable={do})",
                            step.line,
                            step.column,
                        )
                    sf, df = sp.get("fundamental_group"), dp.get("fundamental_group")
                    if sf and df and sf != df:
                        add_issue(
                            f"Homotopy Violation in '{context_name}': {expected_src}(pi1={sf}) -> {expected_dst}(pi1={df})",
                            step.line,
                            step.column,
                        )
                cursor_type = expected_dst

        has_init = any(
            isinstance(s, Call) and s.name == "init" and not s.args for s in steps
        )
        if (
            expected_dst is not None
            and cursor_type is not None
            and not _is_equivalent(cursor_type, expected_dst, scope)
            and not has_init
        ):
            add_issue(
                f"Morphism Error in '{context_name}': Expected final target {expected_dst}, but path ends with {cursor_type}",
                fallback_line,
                fallback_col,
            )

    def check_euler_invariant(
        inv: IRInvariant,
        tr: Transition,
        scope: Dict[str, _VType],
        owner_container: Optional[str],
    ) -> None:
        in_t = normalize_vtype(_parse_type_str(tr.input_type), owner_container)
        out_t = normalize_vtype(_parse_type_str(tr.output_type), owner_container)
        if in_t is None or out_t is None:
            return
        in_props = _resolve_type_properties(in_t, scope, stdlib_symbols)
        out_props = _resolve_type_properties(out_t, scope, stdlib_symbols)
        in_chi = in_props.get("euler_characteristic")
        out_chi = out_props.get("euler_characteristic")
        if in_chi is not None and out_chi is not None and in_chi != out_chi:
            add_issue(
                f"Invariant Violation (preserves_euler_characteristic) in '{tr.name}': {in_t}(X={in_chi}) -> {out_t}(X={out_chi})",
                inv.line,
                inv.column,
            )

    def verify_transition(
        tr: Transition,
        mqname: str,
        owner_container: Optional[str],
        container_euler_invs: List[IRInvariant],
    ) -> None:
        if tr.name is None:
            return
        scope: Dict[str, _VType] = {}
        for p in tr.params:
            check_type_str(p.type, tr.name, p.line, p.column, owner_container)
            pt = normalize_vtype(_parse_type_str(p.type), owner_container)
            scope[p.name] = pt if pt is not None else _VType("Unknown")
        check_type_str(tr.input_type, tr.name, tr.line, tr.column, owner_container, scope)
        check_type_str(tr.output_type, tr.name, tr.line, tr.column, owner_container, scope)
        for lst in tr.states:
            check_type_str(lst.type, tr.name, lst.line, lst.column, owner_container, scope)
            lt = normalize_vtype(_parse_type_str(lst.type), owner_container)
            if lst.default is not None:
                validate_expr(
                    lst.default, owner_container, scope, tr.name, lst.line, lst.column,
                    current_mapping=mqname, in_path=False,
                )
                if lt is not None and (
                    lt.name in ("Ref", "List")
                    or isinstance(lst.default, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr))
                ):
                    check_value_compat(
                        lst.default, lt, scope, owner_container, mqname,
                        tr.name, lst.line, lst.column, label=f"local property '{lst.name}'",
                    )
            scope[lst.name] = lt if lt is not None else _VType("Unknown")
        for inv in tr.invariants:
            validate_invariant(inv, owner_container, scope, tr.name, current_mapping=mqname)

        # Verify nested transitions with isolated scope & no owning container
        for sub in tr.transitions:
            if sub.name is not None:
                verify_transition(sub, f"{mqname}.{sub.name}", owner_container=None, container_euler_invs=[])

        local_prop_names: Set[str] = {lst.name for lst in tr.states}
        expected_src = normalize_vtype(_parse_type_str(tr.input_type), owner_container)
        expected_dst = normalize_vtype(_parse_type_str(tr.output_type), owner_container)
        verify_steps(
            tr.name,
            tr.body,
            expected_src,
            expected_dst,
            scope,
            owner_container,
            tr.line,
            tr.column,
            current_mapping=mqname,
            local_props=local_prop_names,
        )
        tr_euler_invs = [
            inv
            for inv in tr.invariants
            if inv.predicate == "preserves_euler_characteristic"
        ]
        for inv in container_euler_invs + tr_euler_invs:
            check_euler_invariant(inv, tr, scope, owner_container)

    def verify_container(container: Any, qname: str) -> None:
        for st in container.states:
            check_type_str(st.type, qname, st.line, st.column, qname)
            st_t = normalize_vtype(_parse_type_str(st.type), qname)
            if st.default is not None:
                validate_expr(st.default, qname, {}, qname, st.line, st.column, in_path=False)
                if st_t is not None and (
                    st_t.name in ("Ref", "List")
                    or isinstance(st.default, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr))
                ):
                    check_value_compat(
                        st.default, st_t, {}, qname, None,
                        qname, st.line, st.column, label=f"property '{st.name}'",
                    )
        for unk in container.unknowns:
            uqname = unk.qualified_name or f"{qname}.{unk.name}"
            seen_u_params: Set[str] = set()
            for up in unk.params:
                if up.name in seen_u_params:
                    add_issue(
                        f"Name Collision in input point '{uqname}': Duplicate parameter '{up.name}'",
                        up.line,
                        up.column,
                    )
                    continue
                seen_u_params.add(up.name)
                ut = _parse_type_str(up.type)
                if ut is None or ut.name not in SCALAR_TYPE_NAMES or ut.params:
                    add_issue(
                        f"Boundary Error in input point '{uqname}': Input point parameter '{up.name}' must have a scalar type (Number, String, or Boolean), got '{up.type}'",
                        up.line,
                        up.column,
                    )
        for inv in container.invariants:
            validate_invariant(inv, qname, {}, qname)

        container_euler_invs = [
            inv
            for inv in container.invariants
            if inv.predicate == "preserves_euler_characteristic"
        ]
        for tr in container.transitions:
            if tr.name is not None:
                verify_transition(tr, f"{qname}.{tr.name}", qname, container_euler_invs)
        for sh in container.shapes:
            verify_container(sh, f"{qname}.{sh.name}")

    # Pass 2: Verify space/shape states, invariants, and all transitions (including nested)
    for space in ir_program.spaces:
        verify_container(space, space.name)

    # Pass 3: Boundary static checks (Observation Purity + Intervention Input-Point Traversal)
    if boundary_shapes:
        def resolve_callee_qname(
            name: Any,
            owner_container: Optional[str],
            current_mapping: Optional[str],
            local_scope: Optional[Dict[str, _VType]] = None,
        ) -> Optional[str]:
            if isinstance(name, LiteralStr) or not isinstance(name, str):
                return None
            if "." in name:
                if name in qualified_transitions:
                    return name
                recv, meth = name.rsplit(".", 1)
                rt = None
                if local_scope and recv in local_scope:
                    rt = local_scope[recv]
                elif owner_container and "." not in recv and recv in container_members.get(owner_container, {}):
                    mk, mn = container_members[owner_container][recv]
                    if mk == "Property":
                        rt = normalize_vtype(_parse_type_str(mn.type), owner_container)
                elif "." in recv and recv in qualified_states:
                    ow, st_n = qualified_states[recv]
                    if ow == owner_container:
                        rt = normalize_vtype(_parse_type_str(st_n.type), owner_container)
                if rt is not None and rt.name == "Ref" and rt.params and rt.params[0].name in dynamic_shapes:
                    sp_q = rt.params[0].name
                    sp_mem = container_members.get(sp_q, {})
                    if meth in sp_mem and sp_mem[meth][0] == "Mapping":
                        return f"{sp_q}.{meth}"
                return None
            if current_mapping and name in mapping_inner_members.get(current_mapping, {}):
                return f"{current_mapping}.{name}"
            if owner_container and name in container_members.get(owner_container, {}):
                kind, _ = container_members[owner_container][name]
                if kind == "Mapping":
                    return f"{owner_container}.{name}"
            return None

        def resolve_for_each_callee_qname(
            call: Call,
            owner_container: Optional[str],
            mqname: str,
            local_scope: Optional[Dict[str, _VType]] = None,
        ) -> Optional[str]:
            if len(call.args) < 2:
                return None
            target_arg = call.args[1]
            if not isinstance(target_arg, str) or isinstance(target_arg, LiteralStr):
                return None
            if "." in target_arg:
                return target_arg if target_arg in qualified_transitions else None
            list_t = infer_type(call.args[0], local_scope or {}, owner_container, mqname)
            sp_q = None
            if (
                list_t.name == "List"
                and list_t.params
                and list_t.params[0].name == "Ref"
                and list_t.params[0].params
                and list_t.params[0].params[0].name in dynamic_shapes
            ):
                sp_q = list_t.params[0].params[0].name
            if sp_q is not None:
                sp_mem = container_members.get(sp_q, {}).get(target_arg)
                if sp_mem and sp_mem[0] == "Mapping":
                    return f"{sp_q}.{target_arg}"
            if owner_container:
                p_mem = container_members.get(owner_container, {}).get(target_arg)
                if p_mem and p_mem[0] == "Mapping":
                    return f"{owner_container}.{target_arg}"
            if mqname and target_arg in mapping_inner_members.get(mqname, {}):
                return f"{mqname}.{target_arg}"
            return None

        def collect_expr_callees(
            expr: Any,
            owner_container: Optional[str],
            mqname: str,
            callees: List[str],
            writes: Optional[List[Tuple[str, int, int]]] = None,
            local_scope: Optional[Dict[str, _VType]] = None,
        ) -> None:
            if isinstance(expr, IRNamedArg):
                collect_expr_callees(expr.value, owner_container, mqname, callees, writes, local_scope)
                return
            if isinstance(expr, (IRBinaryExpr, IRComparisonExpr)):
                collect_expr_callees(expr.left, owner_container, mqname, callees, writes, local_scope)
                collect_expr_callees(expr.right, owner_container, mqname, callees, writes, local_scope)
                return
            if isinstance(expr, IRUnaryExpr):
                collect_expr_callees(expr.operand, owner_container, mqname, callees, writes, local_scope)
                return
            if isinstance(expr, Call):
                if expr.name in ("spawn", "despawn") and writes is not None:
                    arg_txt = str(expr.args[0]) if expr.args else ""
                    writes.append((f"{expr.name}({arg_txt})", expr.line, expr.column))
                if expr.name == "for_each":
                    fe_q = resolve_for_each_callee_qname(expr, owner_container, mqname, local_scope)
                    if fe_q is not None:
                        callees.append(fe_q)
                    if expr.args:
                        collect_expr_callees(expr.args[0], owner_container, mqname, callees, writes, local_scope)
                    for arg in expr.args[2:]:
                        collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
                    return
                qn = resolve_callee_qname(expr.name, owner_container, mqname, local_scope)
                if qn is not None:
                    callees.append(qn)
                for arg in expr.args:
                    collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)

        def collect_body_effects(
            steps: List[IRNode],
            owner_container: Optional[str],
            mqname: str,
            writes: List[Tuple[str, int, int]],
            callees: List[str],
            local_scope: Optional[Dict[str, _VType]] = None,
        ) -> None:
            for step in steps:
                if isinstance(step, StateUpdate):
                    writes.append((f"property update '{step.target} := ...'", step.line, step.column))
                    collect_expr_callees(step.value, owner_container, mqname, callees, writes, local_scope)
                elif isinstance(step, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
                    collect_expr_callees(step, owner_container, mqname, callees, writes, local_scope)
                elif isinstance(step, Call):
                    if step.name in ("spawn", "despawn"):
                        arg_txt = str(step.args[0]) if step.args else ""
                        writes.append((f"{step.name}({arg_txt})", step.line, step.column))
                    if step.name == "for_each":
                        fe_q = resolve_for_each_callee_qname(step, owner_container, mqname, local_scope)
                        if fe_q is not None:
                            callees.append(fe_q)
                        if step.args:
                            collect_expr_callees(step.args[0], owner_container, mqname, callees, writes, local_scope)
                        for arg in step.args[2:]:
                            collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
                        continue
                    qn = resolve_callee_qname(step.name, owner_container, mqname, local_scope)
                    if qn is not None:
                        callees.append(qn)
                    for arg in step.args:
                        collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
                elif isinstance(step, Transition):
                    lam_scope: Dict[str, _VType] = {}
                    for p in step.params:
                        pt = normalize_vtype(_parse_type_str(p.type), owner_container)
                        if pt is not None:
                            lam_scope[p.name] = pt
                    collect_body_effects(step.body, owner_container, mqname, writes, callees, lam_scope)
                elif isinstance(step, Branch):
                    if isinstance(step.target, IRComparisonExpr):
                        collect_expr_callees(step.target, owner_container, mqname, callees, writes, local_scope)
                    for case in step.cases:
                        collect_body_effects(case.steps, owner_container, mqname, writes, callees, local_scope)

        direct_writes: Dict[str, List[Tuple[str, int, int]]] = {}
        direct_calls: Dict[str, List[str]] = {}
        for mqname, (tr_owner, tr_ref) in qualified_transitions.items():
            tr_scope: Dict[str, _VType] = {}
            for p in tr_ref.params:
                pt = normalize_vtype(_parse_type_str(p.type), tr_owner)
                if pt is not None:
                    tr_scope[p.name] = pt
            for st in tr_ref.states:
                lt = normalize_vtype(_parse_type_str(st.type), tr_owner)
                if lt is not None:
                    tr_scope[st.name] = lt
            writes: List[Tuple[str, int, int]] = []
            callees: List[str] = []
            for st in tr_ref.states:
                if st.default is not None:
                    collect_expr_callees(st.default, tr_owner, mqname, callees, writes, tr_scope)
            for inv in tr_ref.invariants:
                if inv.predicate is None:
                    collect_expr_callees(inv.left, tr_owner, mqname, callees, writes, tr_scope)
                    collect_expr_callees(inv.right, tr_owner, mqname, callees, writes, tr_scope)
            collect_body_effects(tr_ref.body, tr_owner, mqname, writes, callees, tr_scope)
            direct_writes[mqname] = writes
            direct_calls[mqname] = callees

        def find_reachable_write(start_mqname: str) -> Optional[Tuple[List[str], Tuple[str, int, int]]]:
            visited: Set[str] = {start_mqname}
            queue = deque([(start_mqname, [start_mqname])])
            while queue:
                curr, chain = queue.popleft()
                wlist = direct_writes.get(curr)
                if wlist:
                    return (chain, wlist[0])
                for nxt in direct_calls.get(curr, ()):
                    if nxt not in visited:
                        visited.add(nxt)
                        queue.append((nxt, chain + [nxt]))
            return None

        def steps_input_coverage(
            steps: List[IRNode],
            boundary_qname: str,
            own_unknowns: Dict[str, IRUnknown],
        ) -> Tuple[bool, Set[str]]:
            if not own_unknowns:
                return (False, set())
            passed_any = False
            passed_params: Set[str] = set()
            for step in steps:
                if isinstance(step, StateUpdate):
                    continue
                if isinstance(step, Transition):
                    sub_any, sub_params = steps_input_coverage(step.body, boundary_qname, own_unknowns)
                    if sub_any:
                        passed_any = True
                    passed_params |= sub_params
                elif isinstance(step, Branch):
                    if step.cases and any(str(c.value).strip('"') == "_" for c in step.cases):
                        branch_cov = [
                            steps_input_coverage(c.steps, boundary_qname, own_unknowns)
                            for c in step.cases
                        ]
                        if all(b[0] for b in branch_cov):
                            passed_any = True
                        if branch_cov:
                            passed_params |= set.intersection(*(b[1] for b in branch_cov))
                elif isinstance(step, Call):
                    if not isinstance(step.name, LiteralStr) and isinstance(step.name, str):
                        cand = step.name if "." in step.name else f"{boundary_qname}.{step.name}"
                        if cand in own_unknowns:
                            passed_any = True
                            unk_node = own_unknowns[cand]
                            if unk_node.params:
                                for arg in step.args:
                                    if isinstance(arg, str) and not isinstance(arg, LiteralStr) and "." not in arg:
                                        passed_params.add(arg)
            return (passed_any, passed_params)

        # Static Check 1: Observation Purity
        for mqname, (_, tr_ref) in qualified_transitions.items():
            if tr_ref.is_observation:
                hit = find_reachable_write(mqname)
                if hit is not None:
                    chain, (w_desc, w_line, w_col) = hit
                    add_issue(
                        f"Purity Error in observation mapping '{mqname}': Observation mapping cannot reach {w_desc} (call chain: {' -> '.join(chain)})",
                        w_line,
                        w_col,
                    )

        # Static Check 2: Intervention Input-Point Traversal (+ typed input value accounting)
        for b_qname in sorted(boundary_shapes):
            b_members = container_members.get(b_qname, {})
            own_unknowns: Dict[str, IRUnknown] = {
                f"{b_qname}.{m_name}": m_node
                for m_name, (m_kind, m_node) in b_members.items()
                if m_kind == "Unknown"
            }
            has_typed_inputs = any(bool(u.params) for u in own_unknowns.values())
            for m_name, (m_kind, m_node) in b_members.items():
                if m_kind != "Mapping" or m_node.is_observation:
                    continue
                mqname = f"{b_qname}.{m_name}"
                hit = find_reachable_write(mqname)
                if hit is None:
                    continue
                passed_any, passed_params = steps_input_coverage(m_node.body, b_qname, own_unknowns)
                if not passed_any:
                    chain, (w_desc, _, _) = hit
                    add_issue(
                        f"Boundary Error in intervention mapping '{mqname}': State-changing intervention (reaches {w_desc} via {' -> '.join(chain)}) must pass through an input point (declared unknown) of boundary shape '{b_qname}'",
                        m_node.line,
                        m_node.column,
                    )
                elif has_typed_inputs and m_node.params:
                    missing = [p.name for p in m_node.params if p.name not in passed_params]
                    if missing:
                        add_issue(
                            f"Boundary Error in intervention mapping '{mqname}': Undeclared value inflow — parameter(s) {', '.join(missing)} of '{mqname}' must pass through a typed input point of boundary shape '{b_qname}'",
                            m_node.line,
                            m_node.column,
                        )

    return issues


def collect_verify_unresolved(ir_program: IRProgram) -> List[Dict[str, Any]]:
    """Return declared unknown declarations and usages for verification visibility (Axiom 8)."""
    return [u for u in collect_unresolved(ir_program) if u.get("declared")]
