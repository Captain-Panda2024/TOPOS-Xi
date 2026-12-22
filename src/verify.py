"""TOPOS-Ξ Stage 5: Static verification over Stage 3 IR.

Independent static verification layer operating on IRProgram + stdlib symbol
table. Mirrors SemanticAnalyzer.analyze_path rules over IR type strings and
verifies declared `preserves_euler_characteristic()` invariants without
aborting on the first error.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

try:
    from .ir import (
        Branch,
        Call,
        IRInvariant,
        IRNode,
        IRProgram,
        IRSpace,
        Transition,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ir import (
        Branch,
        Call,
        IRInvariant,
        IRNode,
        IRProgram,
        IRSpace,
        Transition,
    )


_TYPE_TOKEN_RE = re.compile(r"\s*(?:([A-Za-z_][A-Za-z0-9_]*)|([\(\)<>,\*]))")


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
    symbol_table: Dict[str, Any],
) -> Dict[str, Any]:
    if t is None:
        return {}
    if t.name in scope:
        return _resolve_type_properties(scope[t.name], scope, symbol_table)
    if t.name == "*" and len(t.params) == 2:
        lp = _resolve_type_properties(t.params[0], scope, symbol_table)
        rp = _resolve_type_properties(t.params[1], scope, symbol_table)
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
    return symbol_table.get(t.name, {}).get("properties", {})


def verify_ir(ir_program: IRProgram, symbol_table: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Run static verification over an IRProgram using the stdlib symbol table.

    Returns a list of error dicts: {"message": str, "line": int, "column": int}.
    Collects all issues across all transitions without stopping at the first error.
    """
    issues: List[Dict[str, Any]] = []

    space_names: Set[str] = {s.name for s in ir_program.spaces}
    transitions_by_name: Dict[str, Transition] = {}
    for space in ir_program.spaces:
        for tr in space.transitions:
            if tr.name is not None:
                transitions_by_name[tr.name] = tr

    def add_issue(message: str, line: int, column: int) -> None:
        issues.append({"message": message, "line": line, "column": column})

    def infer_type(val: Any, scope: Dict[str, _VType]) -> _VType:
        if isinstance(val, Call):
            if val.name in transitions_by_name:
                t = _parse_type_str(transitions_by_name[val.name].output_type)
                return t if t is not None else _VType("Unknown")
            info = symbol_table.get(val.name, {})
            target = info.get("target")
            if isinstance(target, str):
                t = _parse_type_str(target)
                return t if t is not None else _VType("Unknown")
            return _VType("Unknown")
        if isinstance(val, str):
            if val in scope:
                return scope[val]
            if (
                val in symbol_table
                or val in space_names
                or val in transitions_by_name
            ):
                return _VType(val)
            try:
                float(val)
                return _VType("Number")
            except ValueError:
                return _VType("String")
        return _VType("Unknown")

    def verify_steps(
        context_name: str,
        steps: List[IRNode],
        expected_src: Optional[_VType],
        expected_dst: Optional[_VType],
        scope: Dict[str, _VType],
        fallback_line: int,
        fallback_col: int,
    ) -> None:
        if not steps:
            add_issue(
                f"Path in '{context_name}' must have at least one step.",
                fallback_line,
                fallback_col,
            )
            return

        cursor_type = expected_src
        for step in steps:
            if isinstance(step, Transition):
                lam_scope = dict(scope)
                for p in step.params:
                    pt = _parse_type_str(p.type)
                    if pt is not None:
                        lam_scope[p.name] = pt
                verify_steps(
                    "anonymous",
                    step.body,
                    None,
                    None,
                    lam_scope,
                    step.line,
                    step.column,
                )
                cursor_type = None
                continue

            if isinstance(step, Branch):
                for case in step.cases:
                    verify_steps(
                        f"case {case.value}",
                        case.steps,
                        cursor_type,
                        None,
                        scope,
                        case.line,
                        case.column,
                    )
                cursor_type = None
                continue

            if not isinstance(step, Call):
                continue

            step_name = step.name
            if step_name in ("fst", "snd"):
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
                if len(step.args) == 2:
                    cursor_type = _VType(
                        "*",
                        [infer_type(step.args[0], scope), infer_type(step.args[1], scope)],
                    )
                else:
                    add_issue(
                        f"Pair Error in '{context_name}': 'pair' requires 2 arguments",
                        step.line,
                        step.column,
                    )
                continue

            sym = symbol_table.get(step_name, {})
            is_type_step = (
                step_name in space_names
                or sym.get("type") in ("Space", "Manifold")
                or sym.get("class") in ("Shape", "Manifold")
            )
            if is_type_step:
                next_type = _VType(step_name)
                if cursor_type is not None and not _is_equivalent(
                    cursor_type, next_type, scope
                ):
                    cp = _resolve_type_properties(cursor_type, scope, symbol_table)
                    np_ = _resolve_type_properties(next_type, scope, symbol_table)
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
            if step_name in transitions_by_name:
                tr_ref = transitions_by_name[step_name]
                ss = _parse_type_str(tr_ref.input_type)
                st = _parse_type_str(tr_ref.output_type)
            else:
                raw_src = sym.get("source")
                raw_dst = sym.get("target")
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
                    sp = _resolve_type_properties(expected_src, scope, symbol_table)
                    dp = _resolve_type_properties(expected_dst, scope, symbol_table)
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
    ) -> None:
        in_t = _parse_type_str(tr.input_type)
        out_t = _parse_type_str(tr.output_type)
        if in_t is None or out_t is None:
            return
        in_props = _resolve_type_properties(in_t, scope, symbol_table)
        out_props = _resolve_type_properties(out_t, scope, symbol_table)
        in_chi = in_props.get("euler_characteristic")
        out_chi = out_props.get("euler_characteristic")
        if in_chi is not None and out_chi is not None and in_chi != out_chi:
            add_issue(
                f"Invariant Violation (preserves_euler_characteristic) in '{tr.name}': {in_t}(X={in_chi}) -> {out_t}(X={out_chi})",
                inv.line,
                inv.column,
            )

    for space in ir_program.spaces:
        space_euler_invs = [
            inv
            for inv in space.invariants
            if inv.predicate == "preserves_euler_characteristic"
        ]
        for tr in space.transitions:
            if tr.name is None:
                continue
            scope: Dict[str, _VType] = {}
            for p in tr.params:
                pt = _parse_type_str(p.type)
                if pt is not None:
                    scope[p.name] = pt
            expected_src = _parse_type_str(tr.input_type)
            expected_dst = _parse_type_str(tr.output_type)
            verify_steps(
                tr.name,
                tr.body,
                expected_src,
                expected_dst,
                scope,
                tr.line,
                tr.column,
            )
            tr_euler_invs = [
                inv
                for inv in tr.invariants
                if inv.predicate == "preserves_euler_characteristic"
            ]
            for inv in space_euler_invs + tr_euler_invs:
                check_euler_invariant(inv, tr, scope)

    return issues
