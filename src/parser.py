"""TOPOS-Ξ parser (Stage 2: split out of compiler.py).

Stage 2 strictness (Captain approved 2026-12-21; examples impact measured 0):
- Unknown tokens inside a space body are a positioned SyntaxError, not
  silently skipped.
- A type name must be an identifier or a builtin type keyword
  (Boolean/Number/String); delimiters such as '}' no longer parse as types.
- Running past end of input (e.g. missing closing brace) raises a
  positioned SyntaxError instead of IndexError.

Every AST node gets line/column from the token that starts it.
"""
from typing import List, Optional, Any, Tuple

try:
    from .lexer import Token, TokenType
    from .ast_nodes import (
        ASTNode, LiteralStr, StringLitStr, NumberLitStr, IdentStr, TypeExpr, PropertyDef,
        InvariantDecl, Parameter, NamedArg, MappingCall, PropertyUpdate, LambdaMapping, MatchCase,
        MatchExpr, MappingDef, UnknownDecl, ShapeDef, SpaceDef,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from lexer import Token, TokenType
    from ast_nodes import (
        ASTNode, LiteralStr, StringLitStr, NumberLitStr, IdentStr, TypeExpr, PropertyDef,
        InvariantDecl, Parameter, NamedArg, MappingCall, PropertyUpdate, LambdaMapping, MatchCase,
        MatchExpr, MappingDef, UnknownDecl, ShapeDef, SpaceDef,
    )

BUILTIN_TYPE_KEYWORDS = {'Boolean', 'Number', 'String'}


def _format_value_or_call(expr: Any) -> str:
    if isinstance(expr, NamedArg):
        return f"{expr.name} = {_format_value_or_call(expr.value)}"
    if isinstance(expr, MappingCall):
        return f"{expr.name}({', '.join(_format_value_or_call(a) for a in expr.args)})"
    return str(expr)


class Parser:
    def __init__(self, tokens: List[Token]):
        self.tokens, self.pos = tokens, 0

    def peek(self) -> Token:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        # Past the end: report the EOF token so errors stay positioned.
        last = self.tokens[-1] if self.tokens else Token(TokenType.EOF, '', 1, 0)
        return Token(TokenType.EOF, '', last.line, last.column)

    def peek_ahead(self, offset: int = 1) -> Token:
        idx = self.pos + offset
        if idx < len(self.tokens):
            return self.tokens[idx]
        last = self.tokens[-1] if self.tokens else Token(TokenType.EOF, '', 1, 0)
        return Token(TokenType.EOF, '', last.line, last.column)

    def consume(self, et: Optional[TokenType] = None, ev: Optional[str] = None) -> Token:
        t = self.peek()
        if t.type == TokenType.EOF and (et is not TokenType.EOF):
            want = f'"{ev}"' if ev else str(et)
            raise SyntaxError(f'Expected {want}, got end of input at {t.line}:{t.column}')
        if et and t.type != et:
            raise SyntaxError(f'Expected {et}, got {t.type} at {t.line}:{t.column}')
        if ev and t.value != ev:
            raise SyntaxError(f'Expected "{ev}", got "{t.value}" at {t.line}:{t.column}')
        self.pos += 1
        return t

    def parse_qualified_name(self) -> Tuple[str, Token]:
        first = self.consume(TokenType.IDENTIFIER)
        parts = [first.value]
        while self.peek().type == TokenType.DELIMITER and self.peek().value == '.':
            self.consume(TokenType.DELIMITER, '.')
            seg = self.consume(TokenType.IDENTIFIER)
            parts.append(seg.value)
        return '.'.join(parts), first

    def parse_program(self) -> List[SpaceDef]:
        ss = []
        while self.peek().type != TokenType.EOF:
            ss.append(self.parse_space())
        return ss

    def _assign_mapping_qnames(self, m: MappingDef, mqname: str) -> None:
        m.qualified_name = mqname
        for param in m.params:
            param.qualified_name = f"{mqname}.{param.name}"
        for lprop in m.properties:
            lprop.qualified_name = f"{mqname}.{lprop.name}"
        for sub_m in m.members:
            self._assign_mapping_qnames(sub_m, f"{mqname}.{sub_m.name}")

    def _assign_container_qnames(self, node: ASTNode, qname: str) -> None:
        node.qualified_name = qname
        for prop in node.properties:
            prop.qualified_name = f"{qname}.{prop.name}"
        for member in node.members:
            if isinstance(member, MappingDef):
                self._assign_mapping_qnames(member, f"{qname}.{member.name}")
            elif isinstance(member, ShapeDef):
                self._assign_container_qnames(member, f"{qname}.{member.name}")
            elif isinstance(member, UnknownDecl):
                member.qualified_name = f"{qname}.{member.name}"

    def _parse_container_body(
        self, kind: str, name: str, is_boundary: bool = False, is_dynamic: bool = False
    ) -> Tuple[List[PropertyDef], List[InvariantDecl], List[ASTNode]]:
        self.consume(TokenType.DELIMITER, '{')
        ps, invs, ms = [], [], []
        if self.peek().type == TokenType.KEYWORD and self.peek().value == 'properties':
            ps, invs = self.parse_properties()
        while self.peek().value != '}':
            t = self.peek()
            if t.type == TokenType.EOF:
                raise SyntaxError(
                    f'Expected "mapping", "shape", "unknown", or "}}" in {kind} "{name}", '
                    f'got end of input at {t.line}:{t.column}')
            if t.type == TokenType.KEYWORD and t.value == 'mapping':
                ms.append(self.parse_mapping())
            elif t.type == TokenType.KEYWORD and t.value == 'shape':
                if is_dynamic:
                    raise SyntaxError(
                        f'Nested "shape" is not allowed inside dynamic shape "{name}" '
                        f'at {t.line}:{t.column}')
                ms.append(self.parse_shape())
            elif t.type == TokenType.KEYWORD and t.value == 'unknown':
                ms.append(self.parse_unknown())
            elif t.type == TokenType.IDENTIFIER and t.value == 'dynamic':
                if is_boundary or is_dynamic:
                    raise SyntaxError(
                        f'"dynamic shape" is not allowed inside {kind} "{name}" '
                        f'at {t.line}:{t.column}')
                t1 = self.peek_ahead(1)
                if t1.type == TokenType.KEYWORD and t1.value == 'shape':
                    d_start = self.consume(TokenType.IDENTIFIER, 'dynamic')
                    ms.append(self.parse_shape(is_dynamic=True, start_tok=d_start))
                else:
                    raise SyntaxError(
                        f'Expected "shape" after "dynamic" in {kind} "{name}", '
                        f'got "{t1.value}" at {t1.line}:{t1.column}')
            elif t.type == TokenType.IDENTIFIER and t.value == 'boundary':
                t1 = self.peek_ahead(1)
                if t1.type == TokenType.KEYWORD and t1.value == 'shape':
                    if is_dynamic:
                        raise SyntaxError(
                            f'"boundary shape" is not allowed inside dynamic shape "{name}" '
                            f'at {t.line}:{t.column}')
                    b_start = self.consume(TokenType.IDENTIFIER, 'boundary')
                    ms.append(self.parse_shape(is_boundary=True, start_tok=b_start))
                elif t1.type == TokenType.KEYWORD and t1.value == 'mapping':
                    b_start = self.consume(TokenType.IDENTIFIER, 'boundary')
                    ms.append(self.parse_mapping(boundary_only=True, start_tok=b_start))
                else:
                    raise SyntaxError(
                        f'Expected "shape" or "mapping" after "boundary" in {kind} "{name}", '
                        f'got "{t1.value}" at {t1.line}:{t1.column}')
            elif t.type == TokenType.IDENTIFIER and t.value == 'observe':
                if not is_boundary:
                    raise SyntaxError(
                        f'"observe mapping" is only allowed inside a boundary shape, '
                        f'not in {kind} "{name}" at {t.line}:{t.column}')
                t1 = self.peek_ahead(1)
                if t1.type == TokenType.KEYWORD and t1.value == 'mapping':
                    o_start = self.consume(TokenType.IDENTIFIER, 'observe')
                    ms.append(self.parse_mapping(is_observation=True, start_tok=o_start))
                else:
                    raise SyntaxError(
                        f'Expected "mapping" after "observe" in boundary shape "{name}", '
                        f'got "{t1.value}" at {t1.line}:{t1.column}')
            elif t.type == TokenType.IDENTIFIER and t.value == 'input':
                if not is_boundary:
                    raise SyntaxError(
                        f'"input" declaration is only allowed inside a boundary shape, '
                        f'not in {kind} "{name}" at {t.line}:{t.column}')
                ms.append(self.parse_input())
            else:
                raise SyntaxError(
                    f'Unexpected token "{t.value}" in {kind} "{name}" at {t.line}:{t.column}')
        self.consume(TokenType.DELIMITER, '}')
        return ps, invs, ms

    def parse_unknown(self) -> UnknownDecl:
        start = self.consume(TokenType.KEYWORD, 'unknown')
        name_tok = self.consume(TokenType.IDENTIFIER)
        return UnknownDecl(
            name_tok.value,
            qualified_name=name_tok.value,
            line=start.line,
            column=start.column,
        )

    def parse_input(self) -> UnknownDecl:
        """Desugar surface `input <identifier>` directly into core `UnknownDecl`."""
        start = self.consume(TokenType.IDENTIFIER, 'input')
        name_tok = self.consume(TokenType.IDENTIFIER)
        return UnknownDecl(
            name_tok.value,
            qualified_name=name_tok.value,
            line=start.line,
            column=start.column,
        )

    def parse_space(self) -> SpaceDef:
        start = self.consume(TokenType.KEYWORD, 'space')
        n = self.consume(TokenType.IDENTIFIER).value
        ps, invs, ms = self._parse_container_body('space', n)
        space = SpaceDef(n, ps, ms, invariants=invs, qualified_name=n,
                         line=start.line, column=start.column)
        self._assign_container_qnames(space, n)
        return space

    def parse_shape(
        self,
        is_boundary: bool = False,
        is_dynamic: bool = False,
        start_tok: Optional[Token] = None,
    ) -> ShapeDef:
        kw_tok = self.consume(TokenType.KEYWORD, 'shape')
        pos = start_tok or kw_tok
        n = self.consume(TokenType.IDENTIFIER).value
        kind = 'boundary shape' if is_boundary else ('dynamic shape' if is_dynamic else 'shape')
        ps, invs, ms = self._parse_container_body(
            kind, n, is_boundary=is_boundary, is_dynamic=is_dynamic
        )
        return ShapeDef(n, ps, ms, invariants=invs, qualified_name=n,
                        is_boundary=is_boundary, is_dynamic=is_dynamic,
                        line=pos.line, column=pos.column)

    def parse_properties(self) -> Tuple[List[PropertyDef], List[InvariantDecl]]:
        self.consume(TokenType.KEYWORD, 'properties')
        self.consume(TokenType.DELIMITER, '{')
        ps: List[PropertyDef] = []
        invs: List[InvariantDecl] = []
        while self.peek().value != '}':
            if self.peek().type == TokenType.KEYWORD and self.peek().value == 'invariant':
                invs.append(self.parse_invariant())
                continue
            name_tok = self.consume(TokenType.IDENTIFIER)
            self.consume(TokenType.DELIMITER, ':')
            t, d = self.parse_type(), None
            if self.peek().value == '=':
                self.consume(TokenType.OPERATOR, '=')
                d = self.parse_value_or_call()
            ps.append(PropertyDef(name_tok.value, t, d,
                                  line=name_tok.line, column=name_tok.column))
        self.consume(TokenType.DELIMITER, '}')
        return ps, invs

    def parse_invariant(self) -> InvariantDecl:
        start = self.consume(TokenType.KEYWORD, 'invariant')
        t0 = self.peek()
        t1 = self.peek_ahead(1)
        if (t0.type == TokenType.IDENTIFIER
                and t1.type == TokenType.DELIMITER
                and t1.value == '('):
            pred_tok = self.consume(TokenType.IDENTIFIER)
            self.consume(TokenType.DELIMITER, '(')
            args: List[Any] = []
            if self.peek().value != ')':
                while True:
                    args.append(self.parse_value_or_call())
                    if self.peek().value == ',':
                        self.consume(TokenType.DELIMITER, ',')
                        continue
                    break
            self.consume(TokenType.DELIMITER, ')')
            text = f"{pred_tok.value}({', '.join(_format_value_or_call(a) for a in args)})"
            return InvariantDecl(
                predicate=pred_tok.value,
                args=args,
                left=None,
                op=None,
                right=None,
                text=text,
                line=start.line,
                column=start.column,
            )

        left = self.parse_value_or_call()
        op_tok = self.peek()
        if op_tok.type != TokenType.OPERATOR or op_tok.value not in ('<', '>', '='):
            raise SyntaxError(
                f'Expected comparison operator ("<", ">", "="), got "{op_tok.value}" at {op_tok.line}:{op_tok.column}')
        self.consume(TokenType.OPERATOR)
        right = self.parse_value_or_call()
        text = f"{_format_value_or_call(left)} {op_tok.value} {_format_value_or_call(right)}"
        return InvariantDecl(
            predicate=None,
            args=[],
            left=left,
            op=op_tok.value,
            right=right,
            text=text,
            line=start.line,
            column=start.column,
        )

    def parse_type(self) -> TypeExpr:
        l = self.parse_type_atom()
        if self.peek().value == '*':
            self.consume(TokenType.OPERATOR, '*')
            return TypeExpr('*', [l, self.parse_type()],
                            line=l.line, column=l.column)
        return l

    def parse_type_atom(self) -> TypeExpr:
        t = self.peek()
        if t.value == '(':
            self.consume(TokenType.DELIMITER, '(')
            inner = self.parse_type()
            self.consume(TokenType.DELIMITER, ')')
            return inner
        if t.type == TokenType.KEYWORD and t.value in BUILTIN_TYPE_KEYWORDS:
            tok = self.consume()
            type_name = tok.value
        elif t.type == TokenType.IDENTIFIER:
            type_name, tok = self.parse_qualified_name()
        else:
            raise SyntaxError(
                f'Expected type name, got "{t.value}" at {t.line}:{t.column}')
        ps = []
        if self.peek().value == '<':
            self.consume(TokenType.OPERATOR, '<')
            while True:
                ps.append(self.parse_type())
                if self.peek().value == '>':
                    break
                self.consume(TokenType.DELIMITER, ',')
            self.consume(TokenType.OPERATOR, '>')
        return TypeExpr(type_name, ps, line=tok.line, column=tok.column)

    def parse_params(self) -> List[Parameter]:
        self.consume(TokenType.DELIMITER, '(')
        ps = []
        while self.peek().value != ')':
            name_tok = self.consume(TokenType.IDENTIFIER)
            self.consume(TokenType.DELIMITER, ':')
            ps.append(Parameter(name_tok.value, self.parse_type(),
                                line=name_tok.line, column=name_tok.column))
            if self.peek().value == ',':
                self.consume(TokenType.DELIMITER, ',')
        self.consume(TokenType.DELIMITER, ')')
        return ps

    def _parse_call_args(self, allow_named: bool = False) -> List[Any]:
        self.consume(TokenType.DELIMITER, '(')
        args: List[Any] = []
        while self.peek().value != ')':
            if (
                allow_named
                and self.peek().type == TokenType.IDENTIFIER
                and self.peek_ahead(1).type == TokenType.OPERATOR
                and self.peek_ahead(1).value == '='
            ):
                arg_name_tok = self.consume(TokenType.IDENTIFIER)
                self.consume(TokenType.OPERATOR, '=')
                arg_val = self.parse_value_or_call()
                args.append(NamedArg(
                    arg_name_tok.value,
                    arg_val,
                    line=arg_name_tok.line,
                    column=arg_name_tok.column,
                ))
            else:
                args.append(self.parse_value_or_call())
            if self.peek().value == ',':
                self.consume(TokenType.DELIMITER, ',')
        self.consume(TokenType.DELIMITER, ')')
        return args

    def parse_value_or_call(self) -> Any:
        t = self.peek()
        if t.type == TokenType.IDENTIFIER:
            name, name_tok = self.parse_qualified_name()
            if self.peek().value == '(':
                args = self._parse_call_args(allow_named=(name == 'spawn'))
                return MappingCall(name, args,
                                   line=name_tok.line, column=name_tok.column)
            return IdentStr(name, name_tok.line, name_tok.column)
        if t.type == TokenType.STRING:
            return StringLitStr(self.consume().value)
        if t.type == TokenType.NUMBER:
            return NumberLitStr(self.consume().value)
        raise SyntaxError(f'Unexpected token "{t.value}" at {t.line}:{t.column}')

    def parse_path_content(self) -> List[Any]:
        self.consume(TokenType.KEYWORD, 'path')
        self.consume(TokenType.DELIMITER, '{')
        path = []
        while self.peek().value != '}':
            t = self.peek()
            if t.type == TokenType.EOF:
                raise SyntaxError(
                    f'Expected path step or "}}", got end of input at {t.line}:{t.column}')
            if t.value == '(':
                lp = self.parse_params()
                self.consume(TokenType.DELIMITER, '{')
                lpc = self.parse_path_content()
                self.consume(TokenType.DELIMITER, '}')
                path.append(LambdaMapping(lp, lpc, line=t.line, column=t.column))
            elif t.value == 'match':
                self.consume(TokenType.KEYWORD, 'match')
                self.consume(TokenType.DELIMITER, '(')
                target, target_tok = self.parse_qualified_name()
                target = IdentStr(target, target_tok.line, target_tok.column)
                self.consume(TokenType.DELIMITER, ')')
                self.consume(TokenType.DELIMITER, '{')
                cs = []
                while self.peek().value != '}':
                    case_tok = self.peek()
                    if case_tok.type == TokenType.EOF:
                        raise SyntaxError(
                            f'Expected match case or "}}", got end of input at {case_tok.line}:{case_tok.column}')
                    v = self.consume().value
                    self.consume(TokenType.OPERATOR, '->')
                    self.consume(TokenType.DELIMITER, '{')
                    cpc = self.parse_path_content()
                    self.consume(TokenType.DELIMITER, '}')
                    cs.append(MatchCase(v, cpc, line=case_tok.line, column=case_tok.column))
                self.consume(TokenType.DELIMITER, '}')
                path.append(MatchExpr(target, cs, line=t.line, column=t.column))
            elif t.type == TokenType.IDENTIFIER:
                name, name_tok = self.parse_qualified_name()
                if self.peek().type == TokenType.OPERATOR and self.peek().value == ':=':
                    self.consume(TokenType.OPERATOR, ':=')
                    val = self.parse_value_or_call()
                    path.append(PropertyUpdate(
                        IdentStr(name, name_tok.line, name_tok.column),
                        val,
                        line=name_tok.line,
                        column=name_tok.column,
                    ))
                elif self.peek().value == '(':
                    args = self._parse_call_args(allow_named=(name == 'spawn'))
                    path.append(MappingCall(name, args,
                                            line=name_tok.line, column=name_tok.column))
                else:
                    path.append(IdentStr(name, name_tok.line, name_tok.column))
            else:
                path.append(self.parse_value_or_call())
            if self.peek().value == '->':
                self.consume(TokenType.OPERATOR, '->')
        self.consume(TokenType.DELIMITER, '}')
        return path

    def parse_mapping(
        self,
        is_observation: bool = False,
        boundary_only: bool = False,
        start_tok: Optional[Token] = None,
    ) -> MappingDef:
        kw_tok = self.consume(TokenType.KEYWORD, 'mapping')
        pos = start_tok or kw_tok
        n, ps = self.consume(TokenType.IDENTIFIER).value, self.parse_params()
        ss, st = None, None
        if self.peek().value == ':':
            self.consume(TokenType.DELIMITER, ':')
            ss = self.parse_type()
            self.consume(TokenType.OPERATOR, '->')
            st = self.parse_type()
        elif self.peek().value == '->':
            self.consume(TokenType.OPERATOR, '->')
            st = self.parse_type()
        self.consume(TokenType.DELIMITER, '{')
        props, invs = (
            self.parse_properties()
            if self.peek().type == TokenType.KEYWORD and self.peek().value == 'properties'
            else ([], [])
        )
        nested_mappings: List[MappingDef] = []
        while (
            (self.peek().type == TokenType.KEYWORD and self.peek().value == 'mapping')
            or (
                self.peek().type == TokenType.IDENTIFIER
                and self.peek().value == 'boundary'
                and self.peek_ahead(1).type == TokenType.KEYWORD
                and self.peek_ahead(1).value == 'mapping'
            )
        ):
            if self.peek().type == TokenType.IDENTIFIER and self.peek().value == 'boundary':
                b_start = self.consume(TokenType.IDENTIFIER, 'boundary')
                nested_mappings.append(self.parse_mapping(boundary_only=True, start_tok=b_start))
            else:
                nested_mappings.append(self.parse_mapping())
        path = self.parse_path_content()
        self.consume(TokenType.DELIMITER, '}')
        return MappingDef(n, ps, props, path, ss, st, invariants=invs,
                          members=nested_mappings, is_observation=is_observation,
                          boundary_only=boundary_only, line=pos.line, column=pos.column)
