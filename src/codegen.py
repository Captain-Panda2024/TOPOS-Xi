"""TOPOS-Ξ Stage 4: IR to C99 transpiler.

Converts Stage 3 IR (IRProgram / IRSpace / StateDecl / Transition / Branch / Call)
directly into standalone C99 source code that includes "topos_runtime.h".
Depends strictly on src/ir.py (never imports AST nodes or SemanticAnalyzer).
"""
import re
from typing import Any, Dict, List, Tuple

try:
    from .ir import (
        Branch,
        BranchCase,
        Call,
        IRInvariant,
        IRNode,
        IRProgram,
        IRSpace,
        StateDecl,
        Transition,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from ir import (
        Branch,
        BranchCase,
        Call,
        IRInvariant,
        IRNode,
        IRProgram,
        IRSpace,
        StateDecl,
        Transition,
    )


EXTERNAL_PRIMITIVES = frozenset({"token", "init_pos", "read_char", "advance_pos"})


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


class _CCodegen:
    def __init__(self, program: IRProgram):
        self.program = program
        self._tmp_counter = 0
        self._helper_counter = 0
        # Map TOPOS mapping name -> C function name (last definition wins, matching Interpreter.run)
        self.mapping_c_names: Dict[str, str] = {}
        # All named transitions with their assigned C function name
        self.named_transitions: List[Tuple[str, Transition]] = []
        # Helper functions (lambdas and branch cases): (decl, body_lines)
        self.helper_decls: List[str] = []
        self.helper_defs: List[str] = []
        # Per-space field deduplication map: space_idx -> {prop_name: c_field_name}
        self.space_fields: Dict[int, Dict[str, str]] = {}
        # Runtime invariant state tracking (Stage 5)
        self._mono_counter = 0
        self._mono_ids: Dict[int, int] = {}
        self.mono_decls: List[str] = []
        self.spaces_with_runtime_invs: Dict[int, List[IRInvariant]] = {}

    @staticmethod
    def _is_runtime_invariant(inv: IRInvariant) -> bool:
        return inv.predicate != "preserves_euler_characteristic"

    def _get_mono_id(self, inv: IRInvariant) -> int:
        key = id(inv)
        if key not in self._mono_ids:
            self._mono_counter += 1
            mid = self._mono_counter
            self._mono_ids[key] = mid
            self.mono_decls.append(f"static int g_mono_init_{mid} = 0;")
            self.mono_decls.append(f"static double g_mono_prev_{mid} = 0.0;")
        return self._mono_ids[key]

    def _emit_invariant_check(self, inv: IRInvariant, indent: str, lines: List[str]) -> None:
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
            lv = self._emit_eval_arg(inv.left, inner, lines)
            rv = self._emit_eval_arg(inv.right, inner, lines)
            op_ch = inv.op[0]
            lines.append(
                f"{inner}topos_inv_check_cmp("
                f"rt, {lv}, '{op_ch}', {rv}, "
                f"{_c_str(inv.text)}, {inv.line}, {inv.column});"
            )
            lines.append(f"{indent}}}")

    def _emit_invariants(
        self,
        invariants: List[IRInvariant],
        indent: str,
        lines: List[str],
        skip_local_monotonic: set = None,
    ) -> None:
        for inv in invariants:
            if (
                skip_local_monotonic
                and inv.predicate == "monotonic"
                and inv.args
                and inv.args[0] in skip_local_monotonic
            ):
                continue
            self._emit_invariant_check(inv, indent, lines)

    def _next_tmp(self, prefix: str = "_t") -> str:
        self._tmp_counter += 1
        return f"{prefix}{self._tmp_counter}"

    def _next_helper_id(self) -> int:
        self._helper_counter += 1
        return self._helper_counter

    def generate(self) -> str:
        # 1. Assign C names to all named transitions across all spaces
        map_idx = 0
        for space in self.program.spaces:
            for tr in space.transitions:
                if tr.name is not None:
                    c_name = f"topos_map_{map_idx}_{_c_ident(tr.name)}"
                    map_idx += 1
                    self.named_transitions.append((c_name, tr))
                    self.mapping_c_names[tr.name] = c_name

        # 2. Build space structs
        struct_lines: List[str] = []
        for s_idx, space in enumerate(self.program.spaces):
            struct_type = f"ToposSpace_{s_idx}_{_c_ident(space.name)}"
            fields: Dict[str, str] = {}
            struct_lines.append(f"typedef struct {{")
            if space.states:
                for st in space.states:
                    if st.name not in fields:
                        field_name = f"prop_{_c_ident(st.name)}"
                        fields[st.name] = field_name
                        struct_lines.append(f"    ToposValue {field_name};")
            else:
                struct_lines.append("    int _dummy;")
            struct_lines.append(f"}} {struct_type};")
            struct_lines.append(f"static {struct_type} g_space_{s_idx};")
            rt_invs = [inv for inv in space.invariants if self._is_runtime_invariant(inv)]
            if rt_invs:
                self.spaces_with_runtime_invs[s_idx] = rt_invs
                struct_lines.append(f"static int g_space_ready_{s_idx} = 0;")
            struct_lines.append("")
            self.space_fields[s_idx] = fields

        # 3. Generate definitions for all named transitions (which also populates helper_decls/defs)
        mapping_decls: List[str] = []
        mapping_defs: List[str] = []
        for c_name, tr in self.named_transitions:
            decl = (
                f"static ToposValue {c_name}"
                f"(ToposRuntime *rt, const ToposValue *args, int argc, int depth);"
            )
            mapping_decls.append(decl)
            mapping_defs.append(self._emit_mapping_def(c_name, tr))

        # 3.5. Generate space invariant checker functions (if any space has runtime invariants)
        space_inv_decls: List[str] = []
        space_inv_defs: List[str] = []
        if self.spaces_with_runtime_invs:
            for s_idx, rt_invs in self.spaces_with_runtime_invs.items():
                fn = f"topos_check_space_invs_{s_idx}"
                space_inv_decls.append(f"static void {fn}(ToposRuntime *rt);")
                s_lines = [f"static void {fn}(ToposRuntime *rt) {{"]
                self._emit_invariants(rt_invs, "    ", s_lines)
                s_lines.append("}")
                space_inv_defs.append("\n".join(s_lines))
            space_inv_decls.append("static void topos_check_all_space_invs(ToposRuntime *rt);")
            all_lines = ["static void topos_check_all_space_invs(ToposRuntime *rt) {"]
            for s_idx in self.spaces_with_runtime_invs:
                all_lines.append(f"    if (g_space_ready_{s_idx}) topos_check_space_invs_{s_idx}(rt);")
            all_lines.append("}")
            space_inv_defs.append("\n".join(all_lines))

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

    def _emit_eval_arg(self, arg: Any, indent: str, lines: List[str]) -> str:
        """Emit C statements evaluating an IR argument; return the C variable name holding ToposValue."""
        res = self._next_tmp("_v")
        if isinstance(arg, Call):
            if arg.name == "pair":
                a0 = self._emit_eval_arg(arg.args[0], indent, lines) if len(arg.args) > 0 else "topos_none()"
                a1 = self._emit_eval_arg(arg.args[1], indent, lines) if len(arg.args) > 1 else "topos_none()"
                lines.append(f"{indent}ToposValue {res} = topos_pair(rt, {a0}, {a1});")
                return res
            if arg.name == "fst":
                a0 = self._emit_eval_arg(arg.args[0], indent, lines) if len(arg.args) > 0 else "topos_none()"
                lines.append(f"{indent}ToposValue {res} = topos_arg_fst({a0});")
                return res
            if arg.name == "snd":
                a0 = self._emit_eval_arg(arg.args[0], indent, lines) if len(arg.args) > 0 else "topos_none()"
                lines.append(f"{indent}ToposValue {res} = topos_arg_snd({a0});")
                return res
            if arg.name in EXTERNAL_PRIMITIVES:
                arg_vars = [self._emit_eval_arg(a, indent, lines) for a in arg.args]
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
            if arg.name in self.mapping_c_names:
                fn = self.mapping_c_names[arg.name]
                arg_vars = [self._emit_eval_arg(a, indent, lines) for a in arg.args]
                # Interpreter._evaluate_arg calls execute_MappingDef with default depth=0
                if arg_vars:
                    arr = self._next_tmp("_args")
                    init_list = ", ".join(arg_vars)
                    lines.append(f"{indent}ToposValue {arr}[{len(arg_vars)}] = {{ {init_list} }};")
                    lines.append(f"{indent}ToposValue {res} = {fn}(rt, {arr}, {len(arg_vars)}, 0);")
                else:
                    lines.append(f"{indent}ToposValue {res} = {fn}(rt, NULL, 0, 0);")
                return res
            # Fallback matching Interpreter._evaluate_arg: unknown MappingCall returns its name
            lines.append(f"{indent}ToposValue {res} = topos_str(rt, {_c_str(arg.name)});")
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
        space_slot: Tuple[int, str] = None,
    ) -> None:
        """Emit C statements initializing a StateDecl (space property or mapping local property)."""
        val_var = self._next_tmp("_prop")
        if state.default is None:
            lines.append(f"{indent}ToposValue {val_var} = topos_none();")
        elif isinstance(state.default, Call):
            ev = self._emit_eval_arg(state.default, indent, lines)
            lines.append(f"{indent}ToposValue {val_var} = {ev};")
        else:
            # Plain string default in execute_PropertyDef is kept as literal string (not resolved as var)
            lines.append(f"{indent}ToposValue {val_var} = topos_str(rt, {_c_str(str(state.default))});")

        base_type = _base_type_name(state.type)
        lines.append(
            f"{indent}{val_var} = topos_coerce_property(rt, {_c_str(base_type)}, {val_var});"
        )
        lines.append(f"{indent}topos_print_init({_c_str(state.name)}, {val_var});")

        if space_slot is not None:
            s_idx, field_name = space_slot
            lines.append(f"{indent}g_space_{s_idx}.{field_name} = {val_var};")
            lines.append(
                f"{indent}topos_register_space_prop(rt, {_c_str(state.name)}, &g_space_{s_idx}.{field_name});"
            )
        else:
            lines.append(f"{indent}topos_scope_set(rt, {_c_str(state.name)}, {val_var});")

    def _emit_lambda_helper(self, tr: Transition) -> str:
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
        self._emit_steps(tr.body, "    ", lines)
        lines.append("    topos_scope_pop(rt);")
        lines.append("    return cv;")
        lines.append("}")
        self.helper_defs.append("\n".join(lines))
        return fn_name

    def _emit_case_helper(self, case: BranchCase) -> str:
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
        self._emit_steps(case.steps, "    ", lines)
        lines.append("    return cv;")
        lines.append("}")
        self.helper_defs.append("\n".join(lines))
        return fn_name

    def _emit_bare_dispatch(self, name: str, indent: str, lines: List[str]) -> None:
        if name == "fst":
            lines.append(f"{indent}cv = topos_step_fst(cv, depth);")
        elif name == "snd":
            lines.append(f"{indent}cv = topos_step_snd(cv, depth);")
        elif name == "Measurement":
            lines.append(f"{indent}cv = topos_step_measurement(rt, cv);")
        elif name in self.mapping_c_names:
            fn = self.mapping_c_names[name]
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
        else:
            lines.append(f"{indent}/* pass-through step '{name}' */")

    def _emit_steps(self, steps: List[IRNode], indent: str, lines: List[str]) -> None:
        for step in steps:
            if isinstance(step, Transition):
                fn = self._emit_lambda_helper(step)
                lines.append(f"{indent}cv = {fn}(rt, cv, depth + 1);")
            elif isinstance(step, Branch):
                case_fns = [self._emit_case_helper(c) for c in step.cases]
                case_vals = [str(c.value).strip('"') for c in step.cases]
                lines.append(f"{indent}{{")
                tv = self._next_tmp("_tv")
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
                if not step.args:
                    vvar = self._next_tmp("_var")
                    lines.append(
                        f"{inner}ToposValue {vvar} = topos_resolve_var(rt, {_c_str(step.name)});"
                    )
                    lines.append(f"{inner}if ({vvar}.kind != TOPOS_NONE) {{")
                    lines.append(f"{inner}    cv = {vvar};")
                    lines.append(f"{inner}}} else {{")
                    self._emit_bare_dispatch(step.name, inner + "    ", lines)
                    lines.append(f"{inner}}}")
                else:
                    if step.name == "fst":
                        lines.append(f"{inner}cv = topos_step_fst(cv, depth);")
                    elif step.name == "snd":
                        lines.append(f"{inner}cv = topos_step_snd(cv, depth);")
                    elif step.name == "pair":
                        a0 = self._emit_eval_arg(step.args[0], inner, lines)
                        a1 = (
                            self._emit_eval_arg(step.args[1], inner, lines)
                            if len(step.args) > 1
                            else "topos_none()"
                        )
                        lines.append(f"{inner}cv = topos_pair(rt, {a0}, {a1});")
                    elif step.name == "Measurement":
                        lines.append(f"{inner}cv = topos_step_measurement(rt, cv);")
                    elif step.name in self.mapping_c_names:
                        fn = self.mapping_c_names[step.name]
                        arg_vars = [self._emit_eval_arg(a, inner, lines) for a in step.args]
                        arr = self._next_tmp("_ca")
                        lines.append(
                            f"{inner}ToposValue {arr}[{len(arg_vars)}] = {{ {', '.join(arg_vars)} }};"
                        )
                        lines.append(
                            f"{inner}cv = {fn}(rt, {arr}, {len(arg_vars)}, depth + 1);"
                        )
                    elif step.name in EXTERNAL_PRIMITIVES:
                        arg_vars = [self._emit_eval_arg(a, inner, lines) for a in step.args]
                        arr = self._next_tmp("_ca")
                        lines.append(
                            f"{inner}ToposValue {arr}[{len(arg_vars)}] = {{ {', '.join(arg_vars)} }};"
                        )
                        lines.append(
                            f"{inner}cv = topos_ext_{step.name}(rt, {arr}, {len(arg_vars)});"
                        )
                    else:
                        lines.append(f"{inner}/* pass-through call step '{step.name}' */")
                lines.append(f"{inner}topos_print_step(depth, {_c_str(step.name)}, cv);")
                lines.append(f"{indent}}}")
            else:
                raise TypeError(f"Unsupported IR step in codegen: {type(step).__name__}")

    def _emit_mapping_def(self, c_name: str, tr: Transition) -> str:
        lines: List[str] = [
            f"static ToposValue {c_name}"
            f"(ToposRuntime *rt, const ToposValue *args, int argc, int depth) {{",
            "    topos_check_depth(depth);",
            f"    topos_print_exec({_c_str(tr.name)}, depth);",
            "    topos_scope_push(rt);",
        ]
        for idx, param in enumerate(tr.params):
            lines.append(
                f"    if (argc > {idx}) topos_scope_set(rt, {_c_str(param.name)}, args[{idx}]);"
            )
        for st in tr.states:
            self._emit_state_init(st, "    ", lines, space_slot=None)
        if tr.invariants:
            self._emit_invariants(tr.invariants, "    ", lines)
        lines.append("    ToposValue cv = (argc > 0) ? args[0] : topos_none();")
        self._emit_steps(tr.body, "    ", lines)
        if tr.invariants:
            local_names = {p.name for p in tr.params} | {s.name for s in tr.states}
            self._emit_invariants(tr.invariants, "    ", lines, skip_local_monotonic=local_names)
        lines.append("    topos_scope_pop(rt);")
        if self.spaces_with_runtime_invs:
            lines.append("    topos_check_all_space_invs(rt);")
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
        for s_idx, space in enumerate(self.program.spaces):
            lines.append(f'    printf("[Run] Entering Space: %s\\n", {_c_str(space.name)});')
            if space.states:
                fields = self.space_fields[s_idx]
                for st in space.states:
                    self._emit_state_init(st, "    ", lines, space_slot=(s_idx, fields[st.name]))
            else:
                lines.append(f"    (void)g_space_{s_idx};")
            if s_idx in self.spaces_with_runtime_invs:
                lines.append(f"    g_space_ready_{s_idx} = 1;")
                lines.append(f"    topos_check_space_invs_{s_idx}(rt);")

        for c_name, _ in self.named_transitions:
            lines.append(f"    (void){c_name};")

        if "main" in self.mapping_c_names:
            main_fn = self.mapping_c_names["main"]
            lines.append('    printf("\\n[Entry] Calling \'main\'...\\n");')
            lines.append(f"    (void){main_fn}(rt, NULL, 0, 0);")

        lines.append("    topos_runtime_destroy(rt);")
        lines.append("    return 0;")
        lines.append("}")
        return "\n".join(lines)


def ir_to_c(ir_program: IRProgram) -> str:
    """Transpile a Stage 3 IRProgram into C99 source code."""
    if not isinstance(ir_program, IRProgram):
        raise TypeError(f"Expected IRProgram, got {type(ir_program).__name__}")
    return _CCodegen(ir_program).generate()
