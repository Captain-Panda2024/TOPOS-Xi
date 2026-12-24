"""TOPOS-Ξ Stage 4 + v4 Stage 1: IR to C99 transpiler.

Converts Stage 3 IR (IRProgram / IRSpace / StateDecl / Transition / Branch / Call)
directly into standalone C99 source code that includes "topos_runtime.h".
Depends strictly on src/ir.py and src/ast_nodes.LiteralStr (never imports
SemanticAnalyzer).

v4 Stage 1 changes:
- Transitions are identified by qualified name ("Space.mapping") internally.
- Local calls resolve ONLY within the owning space; cross-space calls require
  qualified names ("OtherSpace.mapping").
- Runtime variable resolution uses rt->current_space and the top local frame
  only (no scope-chain walk, no cross-space property walk).
- Display names printed in trace output remain local names.
- Bare steps naming stdlib symbols mirror the Interpreter: with no current
  value they yield the name string itself (e.g. a type-only path step
  `Torus` prints "(out: Torus)"); unknown bare steps pass through.
"""
import os
import re
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

try:
    from .ast_nodes import LiteralStr, NumberLitStr
    from .ir import (
        Branch,
        BranchCase,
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
        StateDecl,
        StateUpdate,
        Transition,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ast_nodes import LiteralStr, NumberLitStr
    from ir import (
        Branch,
        BranchCase,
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
        StateDecl,
        StateUpdate,
        Transition,
    )


EXTERNAL_PRIMITIVES = frozenset({"token", "init_pos", "read_char", "advance_pos"})


_STDLIB_STEP_NAMES: Optional[FrozenSet[str]] = None


def _stdlib_step_names() -> FrozenSet[str]:
    """Names the Interpreter treats as stdlib symbols in a bare path step.

    Mirrors the key set registered by src/compiler.py StdLibLoader: every
    ``[ENTITY: name]`` plus every ``[FUNCTION: name]`` alias found in the
    stdlib .htf files. The names are read from the data files next to this
    module (src/stdlib/) so codegen keeps its strict dependency rule
    (no SemanticAnalyzer / StdLibLoader import, no registration logging).

    Interpreter semantics for such a bare step (execute_path ->
    _evaluate_arg on a synthetic call): with no current value the step
    yields the name string itself; with a current value it yields that
    value unchanged. Unknown (non-stdlib) bare steps always pass the
    current value through unchanged.
    """
    global _STDLIB_STEP_NAMES
    if _STDLIB_STEP_NAMES is None:
        names = set()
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
        _STDLIB_STEP_NAMES = frozenset(names)
    return _STDLIB_STEP_NAMES


def _c_ident(name: str) -> str:
    """Sanitize a TOPOS identifier for safe use in a prefixed C identifier."""
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return sanitized if sanitized else "anon"


def _c_str(value: str) -> str:
    """Encode a Python str as a C99 double-quoted string literal."""
    out: List[str] = ['"']
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif 0x20 <= code <= 0x7E:
            out.append(ch)
        else:
            for b in ch.encode("utf-8"):
                out.append(f"\\{b:03o}")
    out.append('"')
    return "".join(out)


def _base_type_name(type_str: str) -> str:
    """Extract the head type name matching AST TypeExpr.name from an IR type string."""
    if not type_str:
        return ""
    if " * " in type_str or type_str == "*":
        return "*"
    lt = type_str.find("<")
    if lt != -1:
        return type_str[:lt]
    return type_str


def _display_local_name(name: str) -> str:
    if isinstance(name, str) and not isinstance(name, LiteralStr) and "." in name:
        return name.rsplit(".", 1)[-1]
    return str(name)


def _format_ir_expr(expr: Any) -> str:
    if isinstance(expr, IRNamedArg):
        return f"{expr.name} = {_format_ir_expr(expr.value)}"
    if isinstance(expr, Call):
        return f"{expr.name}({', '.join(_format_ir_expr(a) for a in expr.args)})"
    if isinstance(expr, IRComparisonExpr):
        return f"{_format_ir_expr(expr.left)} {expr.op} {_format_ir_expr(expr.right)}"
    if isinstance(expr, IRUnaryExpr):
        inner = _format_ir_expr(expr.operand)
        if isinstance(expr.operand, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
            return f"{expr.op}({inner})"
        return f"{expr.op}{inner}"
    if isinstance(expr, IRBinaryExpr):
        ls = _format_ir_expr(expr.left)
        rs = _format_ir_expr(expr.right)
        if isinstance(expr.left, IRBinaryExpr) and expr.op in ("*", "/") and expr.left.op in ("+", "-"):
            ls = f"({ls})"
        if isinstance(expr.right, IRBinaryExpr):
            if expr.op in ("*", "/") or (expr.op == "-" and expr.right.op in ("+", "-")):
                rs = f"({rs})"
        return f"{ls} {expr.op} {rs}"
    return str(expr)


class _CCodegen:
    def __init__(self, program: IRProgram):
        self.program = program
        self._tmp_counter = 0
        self._helper_counter = 0
        # Flattened containers in pre-order declaration order:
        # (cid, kind_label ("Space"|"Shape"), qname, IRSpace|IRShape)
        self.containers: List[Tuple[int, str, str, Any]] = []
        # Map TOPOS qualified mapping name ("World.Dungeon.enter") -> C function name
        self.mapping_c_names: Dict[str, str] = {}
        # Declared unknown qualified names ("World.Forest.MistCreature")
        self.declared_unknowns: set = set()
        # All named transitions (direct & nested):
        # (owner_cid (-1 if nested), owner_container_qname, tr_qname, c_name, Transition)
        self.named_transitions: List[Tuple[int, Optional[str], str, str, Transition]] = []
        # Helper functions (lambdas and branch cases): (decl, body_lines)
        self.helper_decls: List[str] = []
        self.helper_defs: List[str] = []
        # Per-container field deduplication map: cid -> {prop_name: c_field_name}
        self.space_fields: Dict[int, Dict[str, str]] = {}
        # Runtime invariant state tracking (Stage 5)
        self._mono_counter = 0
        self._mono_ids: Dict[int, int] = {}
        self.mono_decls: List[str] = []
        self.spaces_with_runtime_invs: Dict[int, List[IRInvariant]] = {}
        self.spaces_with_ready_flag: set = set()

    @staticmethod
    def _is_runtime_invariant(inv: IRInvariant) -> bool:
        return inv.predicate != "preserves_euler_characteristic"

    def _resolve_mapping_c_name(
        self,
        name: str,
        current_space: Optional[str],
        current_mapping: Optional[str] = None,
    ) -> Optional[str]:
        if isinstance(name, LiteralStr):
            return None
        if "." in name:
            return self.mapping_c_names.get(name)
        if current_mapping is not None:
            fn = self.mapping_c_names.get(f"{current_mapping}.{name}")
            if fn is not None:
                return fn
        if current_space is not None:
            return self.mapping_c_names.get(f"{current_space}.{name}")
        return None

    def _resolve_unknown_qname(
        self,
        name: str,
        current_space: Optional[str],
    ) -> Optional[str]:
        if isinstance(name, LiteralStr):
            return None
        if "." in name:
            return name if name in self.declared_unknowns else None
        if current_space is not None:
            qn = f"{current_space}.{name}"
            if qn in self.declared_unknowns:
                return qn
        return None

    def _get_mono_id(self, inv: IRInvariant) -> int:
        key = id(inv)
        if key not in self._mono_ids:
            self._mono_counter += 1
            mid = self._mono_counter
            self._mono_ids[key] = mid
            self.mono_decls.append(f"static int g_mono_init_{mid} = 0;")
            self.mono_decls.append(f"static double g_mono_prev_{mid} = 0.0;")
        return self._mono_ids[key]

    def _emit_invariant_check(
        self,
        inv: IRInvariant,
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        current_mapping: Optional[str] = None,
        call_depth_expr: str = "0",
    ) -> None:
        if not self._is_runtime_invariant(inv):
            return
        if inv.predicate == "monotonic":
            mid = self._get_mono_id(inv)
            var_name = str(inv.args[0]) if inv.args else ""
            field_name = str(inv.args[1]) if len(inv.args) >= 2 else ""
            lines.append(
                f"{indent}topos_inv_check_monotonic("
                f"rt, {_c_str(var_name)}, {_c_str(field_name)}, "
                f"&g_mono_init_{mid}, &g_mono_prev_{mid}, "
                f"{_c_str(inv.text)}, {inv.line}, {inv.column});"
            )
            return
        if inv.predicate is None and inv.op:
            lines.append(f"{indent}{{")
            inner = indent + "    "
            lv = self._emit_eval_arg(
                inv.left, inner, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr,
            )
            rv = self._emit_eval_arg(
                inv.right, inner, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr,
            )
            lines.append(
                f"{inner}topos_inv_check_cmp("
                f"rt, {lv}, \"{inv.op}\", {rv}, "
                f"{_c_str(inv.text)}, {inv.line}, {inv.column});"
            )
            lines.append(f"{indent}}}")

    def _emit_invariants(
        self,
        invariants: List[IRInvariant],
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        skip_local_monotonic: set = None,
        current_mapping: Optional[str] = None,
        call_depth_expr: str = "0",
    ) -> None:
        for inv in invariants:
            if (
                skip_local_monotonic
                and inv.predicate == "monotonic"
                and inv.args
                and inv.args[0] in skip_local_monotonic
            ):
                continue
            self._emit_invariant_check(
                inv, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr,
            )

    def _next_tmp(self, prefix: str = "_t") -> str:
        self._tmp_counter += 1
        return f"{prefix}{self._tmp_counter}"

    def _next_helper_id(self) -> int:
        self._helper_counter += 1
        return self._helper_counter

    def generate(self) -> str:
        # 1. Flatten container tree (spaces + nested shapes) in declaration order
        #    and assign unique C names to all named transitions (direct & nested)
        map_idx = 0
        space_has_mappings: set = set()

        def register_transition_tree(
            tr: Transition,
            owner_cid: int,
            owner_qname: Optional[str],
            parent_qname: str,
        ) -> None:
            nonlocal map_idx
            if tr.name is None:
                return
            tr_qname = tr.qualified_name or f"{parent_qname}.{tr.name}"
            c_name = f"topos_map_{map_idx}_{_c_ident(tr_qname)}"
            map_idx += 1
            self.named_transitions.append((owner_cid, owner_qname, tr_qname, c_name, tr))
            self.mapping_c_names[tr_qname] = c_name
            if owner_cid >= 0:
                space_has_mappings.add(owner_cid)
            for sub in tr.transitions:
                register_transition_tree(sub, -1, None, tr_qname)

        def register_container_tree(container: Any, kind_label: str, qname: str) -> None:
            cid = len(self.containers)
            self.containers.append((cid, kind_label, qname, container))
            for unk in container.unknowns:
                self.declared_unknowns.add(unk.qualified_name or f"{qname}.{unk.name}")
            for tr in container.transitions:
                register_transition_tree(tr, cid, qname, qname)
            for sh in container.shapes:
                sh_qname = sh.qualified_name or f"{qname}.{sh.name}"
                register_container_tree(sh, "Shape", sh_qname)

        for space in self.program.spaces:
            register_container_tree(space, "Space", space.qualified_name or space.name)

        # 2. Build container structs (one per space / shape)
        struct_lines: List[str] = []
        for cid, _, qname, container in self.containers:
            struct_type = f"ToposSpace_{cid}_{_c_ident(qname)}"
            fields: Dict[str, str] = {}
            struct_lines.append("typedef struct {")
            if container.states:
                for st in container.states:
                    if st.name not in fields:
                        field_name = f"prop_{_c_ident(st.name)}"
                        fields[st.name] = field_name
                        struct_lines.append(f"    ToposValue {field_name};")
            else:
                struct_lines.append("    int _dummy;")
            struct_lines.append(f"}} {struct_type};")
            struct_lines.append(f"static {struct_type} g_space_{cid};")
            rt_invs = [inv for inv in container.invariants if self._is_runtime_invariant(inv)]
            if rt_invs:
                self.spaces_with_runtime_invs[cid] = rt_invs
                if cid in space_has_mappings:
                    self.spaces_with_ready_flag.add(cid)
                    struct_lines.append(f"static int g_space_ready_{cid} = 0;")
            struct_lines.append("")
            self.space_fields[cid] = fields

        # 3. Generate definitions for all named transitions (also populates helper_decls/defs)
        mapping_decls: List[str] = []
        mapping_defs: List[str] = []
        for owner_cid, owner_qname, tr_qname, c_name, tr in self.named_transitions:
            decl = (
                f"static ToposValue {c_name}"
                f"(ToposRuntime *rt, const ToposValue *args, int argc, int depth);"
            )
            mapping_decls.append(decl)
            mapping_defs.append(
                self._emit_mapping_def(owner_cid, owner_qname, tr_qname, c_name, tr)
            )

        # 3.5. Generate per-container invariant checker functions
        space_inv_decls: List[str] = []
        space_inv_defs: List[str] = []
        for cid, rt_invs in self.spaces_with_runtime_invs.items():
            qname = self.containers[cid][2]
            fn = f"topos_check_space_invs_{cid}"
            space_inv_decls.append(f"static void {fn}(ToposRuntime *rt);")
            s_lines = [
                f"static void {fn}(ToposRuntime *rt) {{",
                "    int _prev_space = rt->current_space;",
                f"    rt->current_space = {cid};",
            ]
            self._emit_invariants(rt_invs, "    ", s_lines, qname, current_mapping=None)
            s_lines.append("    rt->current_space = _prev_space;")
            s_lines.append("}")
            space_inv_defs.append("\n".join(s_lines))

        # 4. Generate main()
        main_def = self._emit_main()

        # 5. Assemble complete C99 translation unit
        parts: List[str] = [
            "/* Generated by TOPOS-Xi Stage 4 C99 Transpiler (src/codegen.py) */",
            '#include "topos_runtime.h"',
            "",
        ]
        if struct_lines:
            parts.extend(struct_lines)
        if self.mono_decls:
            parts.extend(self.mono_decls)
            parts.append("")
        if mapping_decls or self.helper_decls or space_inv_decls:
            parts.append("/* Forward declarations */")
            parts.extend(mapping_decls)
            parts.extend(self.helper_decls)
            parts.extend(space_inv_decls)
            parts.append("")
        for hdef in self.helper_defs:
            parts.append(hdef)
            parts.append("")
        for sdef in space_inv_defs:
            parts.append(sdef)
            parts.append("")
        for mdef in mapping_defs:
            parts.append(mdef)
            parts.append("")
        parts.append(main_def)
        parts.append("")
        return "\n".join(parts)

    def _emit_eval_arg(
        self,
        arg: Any,
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        current_mapping: Optional[str] = None,
        call_depth_expr: str = "0",
        in_arith: bool = False,
    ) -> str:
        """Emit C statements evaluating an IR argument; return C variable holding ToposValue."""
        res = self._next_tmp("_v")
        if isinstance(arg, IRComparisonExpr):
            lv = self._emit_eval_arg(
                arg.left, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr, in_arith=True,
            )
            rv = self._emit_eval_arg(
                arg.right, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr, in_arith=True,
            )
            lines.append(
                f"{indent}ToposValue {res} = topos_cmp_op(rt, {lv}, \"{arg.op}\", {rv}, {arg.line}, {arg.column});"
            )
            return res
        if isinstance(arg, IRBinaryExpr):
            lv = self._emit_eval_arg(
                arg.left, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr, in_arith=True,
            )
            rv = self._emit_eval_arg(
                arg.right, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr, in_arith=True,
            )
            lines.append(
                f"{indent}ToposValue {res} = topos_num_binop({lv}, '{arg.op}', {rv}, {arg.line}, {arg.column});"
            )
            return res
        if isinstance(arg, IRUnaryExpr):
            vv = self._emit_eval_arg(
                arg.operand, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr, in_arith=True,
            )
            lines.append(
                f"{indent}ToposValue {res} = topos_num_neg({vv}, {arg.line}, {arg.column});"
            )
            return res
        if isinstance(arg, Call):
            if arg.name == "pair":
                a0 = (
                    self._emit_eval_arg(
                        arg.args[0], indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    if len(arg.args) > 0
                    else "topos_none()"
                )
                a1 = (
                    self._emit_eval_arg(
                        arg.args[1], indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    if len(arg.args) > 1
                    else "topos_none()"
                )
                lines.append(f"{indent}ToposValue {res} = topos_pair(rt, {a0}, {a1});")
                return res
            if arg.name == "fst":
                a0 = (
                    self._emit_eval_arg(
                        arg.args[0], indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    if len(arg.args) > 0
                    else "topos_none()"
                )
                lines.append(f"{indent}ToposValue {res} = topos_arg_fst({a0});")
                return res
            if arg.name == "snd":
                a0 = (
                    self._emit_eval_arg(
                        arg.args[0], indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    if len(arg.args) > 0
                    else "topos_none()"
                )
                lines.append(f"{indent}ToposValue {res} = topos_arg_snd({a0});")
                return res
            if arg.name in EXTERNAL_PRIMITIVES:
                arg_vars = [
                    self._emit_eval_arg(
                        a, indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    for a in arg.args
                ]
                if arg_vars:
                    arr = self._next_tmp("_args")
                    init_list = ", ".join(arg_vars)
                    lines.append(f"{indent}ToposValue {arr}[{len(arg_vars)}] = {{ {init_list} }};")
                    lines.append(
                        f"{indent}ToposValue {res} = topos_ext_{arg.name}(rt, {arr}, {len(arg_vars)});"
                    )
                else:
                    lines.append(f"{indent}ToposValue {res} = topos_ext_{arg.name}(rt, NULL, 0);")
                return res
            fn = self._resolve_mapping_c_name(arg.name, current_space, current_mapping)
            if fn is not None:
                d_arg = call_depth_expr if in_arith else "0"
                arg_vars = [
                    self._emit_eval_arg(
                        a, indent, lines, current_space, current_mapping,
                        call_depth_expr=call_depth_expr, in_arith=in_arith,
                    )
                    for a in arg.args
                ]
                if arg_vars:
                    arr = self._next_tmp("_args")
                    init_list = ", ".join(arg_vars)
                    lines.append(f"{indent}ToposValue {arr}[{len(arg_vars)}] = {{ {init_list} }};")
                    lines.append(f"{indent}ToposValue {res} = {fn}(rt, {arr}, {len(arg_vars)}, {d_arg});")
                else:
                    lines.append(f"{indent}ToposValue {res} = {fn}(rt, NULL, 0, {d_arg});")
                return res
            lines.append(f"{indent}ToposValue {res} = topos_str(rt, {_c_str(arg.name)});")
            return res

        if isinstance(arg, NumberLitStr):
            lines.append(f"{indent}ToposValue {res} = topos_number({repr(float(arg))});")
            return res

        if isinstance(arg, LiteralStr):
            lines.append(f"{indent}ToposValue {res} = topos_str(rt, {_c_str(str(arg))});")
            return res

        if isinstance(arg, str):
            lines.append(f"{indent}ToposValue {res} = topos_eval_ident_or_lit(rt, {_c_str(arg)});")
            return res

        lines.append(f"{indent}ToposValue {res} = topos_none();")
        return res

    def _emit_state_init(
        self,
        state: StateDecl,
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        space_slot: Tuple[int, str] = None,
        current_mapping: Optional[str] = None,
        call_depth_expr: str = "0",
    ) -> None:
        """Emit C statements initializing a StateDecl (container property or mapping local property)."""
        val_var = self._next_tmp("_prop")
        if state.default is None:
            lines.append(f"{indent}ToposValue {val_var} = topos_none();")
        elif isinstance(state.default, (Call, IRBinaryExpr, IRComparisonExpr, IRUnaryExpr, NumberLitStr)):
            ev = self._emit_eval_arg(
                state.default, indent, lines, current_space, current_mapping,
                call_depth_expr=call_depth_expr,
            )
            lines.append(f"{indent}ToposValue {val_var} = {ev};")
        elif isinstance(state.default, LiteralStr):
            lines.append(f"{indent}ToposValue {val_var} = topos_str(rt, {_c_str(str(state.default))});")
        else:
            lines.append(
                f"{indent}ToposValue {val_var} = topos_eval_ident_or_lit(rt, {_c_str(str(state.default))});"
            )

        base_type = _base_type_name(state.type)
        lines.append(
            f"{indent}{val_var} = topos_coerce_property(rt, {_c_str(base_type)}, {val_var});"
        )
        lines.append(f"{indent}topos_print_init({_c_str(state.name)}, {val_var});")

        if space_slot is not None:
            s_idx, field_name = space_slot
            qname = state.qualified_name or f"{current_space}.{state.name}"
            lines.append(f"{indent}g_space_{s_idx}.{field_name} = {val_var};")
            lines.append(
                f"{indent}topos_register_space_prop("
                f"rt, {s_idx}, {_c_str(state.name)}, {_c_str(qname)}, {_c_str(base_type)}, &g_space_{s_idx}.{field_name});"
            )
        else:
            lines.append(f"{indent}topos_scope_set(rt, {_c_str(state.name)}, {val_var});")

    def _emit_lambda_helper(
        self, tr: Transition, current_space: Optional[str], current_mapping: Optional[str] = None
    ) -> str:
        hid = self._next_helper_id()
        fn_name = f"topos_lambda_{hid}"
        self.helper_decls.append(
            f"static ToposValue {fn_name}(ToposRuntime *rt, ToposValue cv, int depth);"
        )
        lines: List[str] = [
            f"static ToposValue {fn_name}(ToposRuntime *rt, ToposValue cv, int depth) {{",
            "    (void)depth;",
            "    topos_scope_push(rt);",
        ]
        self._emit_steps(tr.body, "    ", lines, current_space, current_mapping)
        lines.append("    topos_scope_pop(rt);")
        lines.append("    return cv;")
        lines.append("}")
        self.helper_defs.append("\n".join(lines))
        return fn_name

    def _emit_case_helper(
        self, case: BranchCase, current_space: Optional[str], current_mapping: Optional[str] = None
    ) -> str:
        hid = self._next_helper_id()
        fn_name = f"topos_case_{hid}"
        self.helper_decls.append(
            f"static ToposValue {fn_name}(ToposRuntime *rt, ToposValue cv, int depth);"
        )
        lines: List[str] = [
            f"static ToposValue {fn_name}(ToposRuntime *rt, ToposValue cv, int depth) {{",
            "    (void)rt;",
            "    (void)depth;",
        ]
        self._emit_steps(case.steps, "    ", lines, current_space, current_mapping)
        lines.append("    return cv;")
        lines.append("}")
        self.helper_defs.append("\n".join(lines))
        return fn_name

    def _emit_bare_dispatch(
        self,
        name: str,
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        current_mapping: Optional[str] = None,
    ) -> None:
        if name == "fst":
            lines.append(f"{indent}cv = topos_step_fst(cv, depth);")
        elif name == "snd":
            lines.append(f"{indent}cv = topos_step_snd(cv, depth);")
        elif name == "Measurement":
            lines.append(f"{indent}cv = topos_step_measurement(rt, cv);")
        else:
            fn = self._resolve_mapping_c_name(name, current_space, current_mapping)
            if fn is not None:
                lines.append(f"{indent}if (cv.kind != TOPOS_NONE) {{")
                lines.append(f"{indent}    ToposValue _ca[1] = {{ cv }};")
                lines.append(f"{indent}    cv = {fn}(rt, _ca, 1, depth + 1);")
                lines.append(f"{indent}}} else {{")
                lines.append(f"{indent}    cv = {fn}(rt, NULL, 0, depth + 1);")
                lines.append(f"{indent}}}")
            elif name in EXTERNAL_PRIMITIVES:
                lines.append(f"{indent}if (cv.kind != TOPOS_NONE) {{")
                lines.append(f"{indent}    ToposValue _ca[1] = {{ cv }};")
                lines.append(f"{indent}    cv = topos_ext_{name}(rt, _ca, 1);")
                lines.append(f"{indent}}} else {{")
                lines.append(f"{indent}    cv = topos_ext_{name}(rt, NULL, 0);")
                lines.append(f"{indent}}}")
            elif self._resolve_unknown_qname(name, current_space) is not None:
                unk_qn = self._resolve_unknown_qname(name, current_space)
                lines.append(f"{indent}/* declared unknown pass-through '{unk_qn}' */")
            elif name in _stdlib_step_names():
                # Interpreter: a bare stdlib step with no current value
                # yields the name string itself; with a value it passes
                # that value through (see _stdlib_step_names).
                lines.append(f"{indent}if (cv.kind == TOPOS_NONE) {{")
                lines.append(f"{indent}    cv = topos_str(rt, {_c_str(name)});")
                lines.append(f"{indent}}}")
            else:
                lines.append(f"{indent}/* pass-through step '{name}' */")

    def _emit_steps(
        self,
        steps: List[IRNode],
        indent: str,
        lines: List[str],
        current_space: Optional[str],
        current_mapping: Optional[str] = None,
    ) -> None:
        for step in steps:
            if isinstance(step, StateUpdate):
                lines.append(f"{indent}{{")
                inner = indent + "    "
                val_v = self._emit_eval_arg(
                    step.value, inner, lines, current_space, current_mapping,
                    call_depth_expr="depth + 1",
                )
                lines.append(
                    f"{inner}topos_step_update_prop(rt, {_c_str(step.target)}, {val_v}, cv, depth);"
                )
                lines.append(f"{indent}}}")
            elif isinstance(step, (IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
                lines.append(f"{indent}{{")
                inner = indent + "    "
                val_v = self._emit_eval_arg(
                    step, inner, lines, current_space, current_mapping,
                    call_depth_expr="depth + 1", in_arith=True,
                )
                lines.append(f"{inner}cv = {val_v};")
                lines.append(f"{inner}topos_print_step(depth, {_c_str(_format_ir_expr(step))}, cv);")
                lines.append(f"{indent}}}")
            elif isinstance(step, Transition):
                fn = self._emit_lambda_helper(step, current_space, current_mapping)
                lines.append(f"{indent}cv = {fn}(rt, cv, depth + 1);")
            elif isinstance(step, Branch):
                case_fns = [
                    self._emit_case_helper(c, current_space, current_mapping) for c in step.cases
                ]
                case_vals = [str(c.value).strip('"') for c in step.cases]
                lines.append(f"{indent}{{")
                tv = self._next_tmp("_tv")
                if isinstance(step.target, IRComparisonExpr):
                    cmp_v = self._emit_eval_arg(
                        step.target, indent + "    ", lines, current_space, current_mapping,
                        call_depth_expr="depth + 1", in_arith=True,
                    )
                    lines.append(
                        f"{indent}    const char *{tv} = topos_match_val_to_cstr(rt, {cmp_v});"
                    )
                else:
                    lines.append(
                        f"{indent}    const char *{tv} = topos_match_resolve(rt, {_c_str(step.target)}, cv);"
                    )
                if case_vals:
                    pats = self._next_tmp("_pats")
                    arm = self._next_tmp("_arm")
                    pat_list = ", ".join(_c_str(v) for v in case_vals)
                    lines.append(f"{indent}    static const char *const {pats}[] = {{ {pat_list} }};")
                    lines.append(
                        f"{indent}    int {arm} = topos_match_select({tv}, {pats}, {len(case_vals)});"
                    )
                    lines.append(f"{indent}    switch ({arm}) {{")
                    for idx, (cval, cfn) in enumerate(zip(case_vals, case_fns)):
                        lines.append(f"{indent}        case {idx}:")
                        lines.append(f"{indent}            topos_print_match(depth, {_c_str(cval)});")
                        lines.append(f"{indent}            cv = {cfn}(rt, cv, depth + 1);")
                        lines.append(f"{indent}            break;")
                    lines.append(f"{indent}        default:")
                    lines.append(f"{indent}            break;")
                    lines.append(f"{indent}    }}")
                else:
                    lines.append(f"{indent}    (void){tv};")
                lines.append(f"{indent}}}")
            elif isinstance(step, Call):
                lines.append(f"{indent}{{")
                inner = indent + "    "
                display_name = _display_local_name(step.name)
                if not step.explicit_call and not step.args:
                    if isinstance(step.name, NumberLitStr):
                        lines.append(f"{inner}cv = topos_number({repr(float(step.name))});")
                    elif isinstance(step.name, LiteralStr):
                        lines.append(f"{inner}/* literal pass-through step */")
                    else:
                        vvar = self._next_tmp("_var")
                        lines.append(
                            f"{inner}ToposValue {vvar} = topos_resolve_var(rt, {_c_str(step.name)});"
                        )
                        lines.append(f"{inner}if ({vvar}.kind != TOPOS_NONE) {{")
                        lines.append(f"{inner}    cv = {vvar};")
                        lines.append(f"{inner}}} else {{")
                        self._emit_bare_dispatch(
                            step.name, inner + "    ", lines, current_space, current_mapping
                        )
                        lines.append(f"{inner}}}")
                else:
                    if step.name == "fst":
                        lines.append(f"{inner}cv = topos_step_fst(cv, depth);")
                    elif step.name == "snd":
                        lines.append(f"{inner}cv = topos_step_snd(cv, depth);")
                    elif step.name == "pair":
                        a0 = (
                            self._emit_eval_arg(
                                step.args[0], inner, lines, current_space, current_mapping,
                                call_depth_expr="depth + 1",
                            )
                            if len(step.args) > 0
                            else "topos_none()"
                        )
                        a1 = (
                            self._emit_eval_arg(
                                step.args[1], inner, lines, current_space, current_mapping,
                                call_depth_expr="depth + 1",
                            )
                            if len(step.args) > 1
                            else "topos_none()"
                        )
                        lines.append(f"{inner}cv = topos_pair(rt, {a0}, {a1});")
                    elif step.name == "Measurement":
                        lines.append(f"{inner}cv = topos_step_measurement(rt, cv);")
                    else:
                        fn = self._resolve_mapping_c_name(
                            step.name, current_space, current_mapping
                        )
                        if fn is not None:
                            if step.args:
                                arg_vars = [
                                    self._emit_eval_arg(
                                        a, inner, lines, current_space, current_mapping,
                                        call_depth_expr="depth + 1",
                                    )
                                    for a in step.args
                                ]
                                arr = self._next_tmp("_ca")
                                lines.append(
                                    f"{inner}ToposValue {arr}[{len(arg_vars)}] = {{ {', '.join(arg_vars)} }};"
                                )
                                lines.append(
                                    f"{inner}cv = {fn}(rt, {arr}, {len(arg_vars)}, depth + 1);"
                                )
                            else:
                                lines.append(f"{inner}cv = {fn}(rt, NULL, 0, depth + 1);")
                        elif step.name in EXTERNAL_PRIMITIVES:
                            if step.args:
                                arg_vars = [
                                    self._emit_eval_arg(
                                        a, inner, lines, current_space, current_mapping,
                                        call_depth_expr="depth + 1",
                                    )
                                    for a in step.args
                                ]
                                arr = self._next_tmp("_ca")
                                lines.append(
                                    f"{inner}ToposValue {arr}[{len(arg_vars)}] = {{ {', '.join(arg_vars)} }};"
                                )
                                lines.append(
                                    f"{inner}cv = topos_ext_{step.name}(rt, {arr}, {len(arg_vars)});"
                                )
                            else:
                                lines.append(f"{inner}cv = topos_ext_{step.name}(rt, NULL, 0);")
                        elif self._resolve_unknown_qname(step.name, current_space) is not None:
                            for a in step.args:
                                av = self._emit_eval_arg(
                                    a, inner, lines, current_space, current_mapping,
                                    call_depth_expr="depth + 1",
                                )
                                lines.append(f"{inner}(void){av};")
                        else:
                            lines.append(f"{inner}/* pass-through call step '{step.name}' */")
                lines.append(f"{inner}topos_print_step(depth, {_c_str(display_name)}, cv);")
                lines.append(f"{indent}}}")
            else:
                raise TypeError(f"Unsupported IR step in codegen: {type(step).__name__}")

    def _emit_mapping_def(
        self,
        owner_cid: int,
        owner_qname: Optional[str],
        tr_qname: str,
        c_name: str,
        tr: Transition,
    ) -> str:
        lines: List[str] = [
            f"static ToposValue {c_name}"
            f"(ToposRuntime *rt, const ToposValue *args, int argc, int depth) {{",
            "    topos_check_depth(depth);",
            f"    topos_print_exec({_c_str(tr.name)}, depth);",
            "    int _prev_space = rt->current_space;",
            f"    rt->current_space = {owner_cid};",
            "    topos_scope_push(rt);",
        ]
        for idx, param in enumerate(tr.params):
            lines.append(
                f"    if (argc > {idx}) topos_scope_set(rt, {_c_str(param.name)}, args[{idx}]);"
            )
        for st in tr.states:
            self._emit_state_init(
                st, "    ", lines, owner_qname, space_slot=None, current_mapping=tr_qname,
                call_depth_expr="depth + 1",
            )
        if tr.invariants:
            self._emit_invariants(
                tr.invariants, "    ", lines, owner_qname, current_mapping=tr_qname,
                call_depth_expr="depth + 1",
            )
        lines.append("    ToposValue cv = (argc > 0) ? args[0] : topos_none();")
        self._emit_steps(tr.body, "    ", lines, owner_qname, current_mapping=tr_qname)
        if tr.invariants:
            local_names = {p.name for p in tr.params} | {s.name for s in tr.states}
            self._emit_invariants(
                tr.invariants, "    ", lines, owner_qname,
                skip_local_monotonic=local_names, current_mapping=tr_qname,
                call_depth_expr="depth + 1",
            )
        lines.append("    topos_scope_pop(rt);")
        if owner_cid in self.spaces_with_ready_flag:
            lines.append(f"    if (g_space_ready_{owner_cid}) topos_check_space_invs_{owner_cid}(rt);")
        lines.append("    rt->current_space = _prev_space;")
        lines.append("    return cv;")
        lines.append("}")
        return "\n".join(lines)

    def _emit_main(self) -> str:
        lines: List[str] = [
            "int main(void) {",
            "    ToposRuntime rt_storage;",
            "    ToposRuntime *rt = &rt_storage;",
            "    topos_runtime_init(rt);",
            '    printf("\\n--- 4. Execution (Runtime) ---\\n");',
        ]
        for cid, kind_label, qname, container in self.containers:
            lines.append(
                f'    printf("[Run] Entering {kind_label}: %s\\n", {_c_str(container.name)});'
            )
            lines.append(f"    rt->current_space = {cid};")
            if container.states:
                fields = self.space_fields[cid]
                for st in container.states:
                    self._emit_state_init(
                        st, "    ", lines, qname, space_slot=(cid, fields[st.name]),
                        current_mapping=None,
                    )
            else:
                lines.append(f"    (void)g_space_{cid};")
            if cid in self.spaces_with_ready_flag:
                lines.append(f"    g_space_ready_{cid} = 1;")
            if cid in self.spaces_with_runtime_invs:
                lines.append(f"    topos_check_space_invs_{cid}(rt);")

        lines.append("    rt->current_space = -1;")
        for _, _, _, c_name, _ in self.named_transitions:
            lines.append(f"    (void){c_name};")

        top_main_candidates = [
            c_name
            for _, _, tr_qname, c_name, tr in self.named_transitions
            if tr.name == "main" and tr_qname.count(".") == 1
        ]
        all_main_candidates = [
            c_name
            for _, _, _, c_name, tr in self.named_transitions
            if tr.name == "main"
        ]
        main_candidates = top_main_candidates or all_main_candidates
        if main_candidates:
            main_fn = main_candidates[-1]
            lines.append('    printf("\\n[Entry] Calling \'main\'...\\n");')
            lines.append(f"    (void){main_fn}(rt, NULL, 0, 0);")

        lines.append("    topos_runtime_destroy(rt);")
        lines.append("    return 0;")
        lines.append("}")
        return "\n".join(lines)


def _detect_dynamic_extension(ir_program: IRProgram) -> Optional[str]:
    """Detect any dynamic generation extension feature in an IRProgram.

    Returns a descriptive reason string if present, or None if the program
    does not use the dynamic generation extension.
    """
    dynamic_ops = ("spawn", "despawn", "count_of", "instances_of", "for_each", "select_one")

    def type_has_ref(type_str: Optional[str]) -> bool:
        if not type_str or not isinstance(type_str, str):
            return False
        return "Ref<" in type_str or "List<" in type_str

    def expr_reason(expr: Any) -> Optional[str]:
        if isinstance(expr, IRNamedArg):
            return expr_reason(expr.value)
        if isinstance(expr, (IRBinaryExpr, IRComparisonExpr)):
            return expr_reason(expr.left) or expr_reason(expr.right)
        if isinstance(expr, IRUnaryExpr):
            return expr_reason(expr.operand)
        if isinstance(expr, Call):
            if expr.name in dynamic_ops and (expr.explicit_call or bool(expr.args)):
                return f"dynamic operation '{expr.name}(...)' at {expr.line}:{expr.column}"
            for arg in expr.args:
                r = expr_reason(arg)
                if r is not None:
                    return r
        return None

    def steps_reason(steps: List[IRNode]) -> Optional[str]:
        for step in steps:
            if isinstance(step, (Call, IRBinaryExpr, IRComparisonExpr, IRUnaryExpr)):
                r = expr_reason(step)
                if r is not None:
                    return r
            elif isinstance(step, StateUpdate):
                r = expr_reason(step.value)
                if r is not None:
                    return r
            elif isinstance(step, Branch):
                if isinstance(step.target, IRComparisonExpr):
                    r = expr_reason(step.target)
                    if r is not None:
                        return r
                for case in step.cases:
                    r = steps_reason(case.steps)
                    if r is not None:
                        return r
            elif isinstance(step, Transition):
                for p in step.params:
                    if type_has_ref(p.type):
                        return f"reference type '{p.type}' at {p.line}:{p.column}"
                r = steps_reason(step.body)
                if r is not None:
                    return r
        return None

    def transition_reason(tr: Transition) -> Optional[str]:
        if type_has_ref(tr.input_type):
            return f"reference type '{tr.input_type}' at {tr.line}:{tr.column}"
        if type_has_ref(tr.output_type):
            return f"reference type '{tr.output_type}' at {tr.line}:{tr.column}"
        for p in tr.params:
            if type_has_ref(p.type):
                return f"reference type '{p.type}' at {p.line}:{p.column}"
        for st in tr.states:
            if type_has_ref(st.type):
                return f"reference type '{st.type}' at {st.line}:{st.column}"
            r = expr_reason(st.default)
            if r is not None:
                return r
        for inv in tr.invariants:
            r = expr_reason(inv.left) or expr_reason(inv.right)
            if r is not None:
                return r
        r = steps_reason(tr.body)
        if r is not None:
            return r
        for sub in tr.transitions:
            r = transition_reason(sub)
            if r is not None:
                return r
        return None

    def container_reason(container: Any, qname: str) -> Optional[str]:
        if isinstance(container, IRShape) and container.is_dynamic:
            return f"dynamic shape '{qname}' at {container.line}:{container.column}"
        for st in container.states:
            if type_has_ref(st.type):
                return f"reference type '{st.type}' at {st.line}:{st.column}"
            r = expr_reason(st.default)
            if r is not None:
                return r
        for inv in container.invariants:
            r = expr_reason(inv.left) or expr_reason(inv.right)
            if r is not None:
                return r
        for tr in container.transitions:
            r = transition_reason(tr)
            if r is not None:
                return r
        for sh in container.shapes:
            sh_q = sh.qualified_name or f"{qname}.{sh.name}"
            r = container_reason(sh, sh_q)
            if r is not None:
                return r
        return None

    for space in ir_program.spaces:
        r = container_reason(space, space.qualified_name or space.name)
        if r is not None:
            return r
    return None


def ir_to_c(ir_program: IRProgram) -> str:
    """Transpile a Stage 3 IRProgram into C99 source code."""
    if not isinstance(ir_program, IRProgram):
        raise TypeError(f"Expected IRProgram, got {type(ir_program).__name__}")
    dyn_reason = _detect_dynamic_extension(ir_program)
    if dyn_reason is not None:
        raise NotImplementedError(
            f"C codegen does not support the dynamic generation extension ({dyn_reason}); "
            f"use the Python interpreter ('topos.py run') instead"
        )
    return _CCodegen(ir_program).generate()
