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
        ASTNode, TypeExpr, PropertyDef, InvariantDecl, Parameter, MappingCall,
        LambdaMapping, MatchCase, MatchExpr, MappingDef, SpaceDef,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from lexer import Token, TokenType
    from ast_nodes import (
        ASTNode, TypeExpr, PropertyDef, InvariantDecl, Parameter, MappingCall,
        LambdaMapping, MatchCase, MatchExpr, MappingDef, SpaceDef,
    )

BUILTIN_TYPE_KEYWORDS = {'Boolean', 'Number', 'String'}


def _format_value_or_call(expr: Any) -> str:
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

    def parse_program(self) -> List[SpaceDef]:
        ss = []
        while self.peek().type != TokenType.EOF:
            ss.append(self.parse_space())
        return ss

    def parse_space(self) -> SpaceDef:
        start = self.consume(TokenType.KEYWORD, 'space')
        n = self.consume(TokenType.IDENTIFIER).value
        self.consume(TokenType.DELIMITER, '{')
        ps, invs, ms = [], [], []
        if self.peek().value == 'properties':
            ps, invs = self.parse_properties()
        while self.peek().value != '}':
            t = self.peek()
            if t.type == TokenType.EOF:
                raise SyntaxError(
                    f'Expected "mapping" or "}}" in space "{n}", got end of input at {t.line}:{t.column}')
            if t.value == 'mapping':
                ms.append(self.parse_mapping())
            else:
                raise SyntaxError(
                    f'Unexpected token "{t.value}" in space "{n}" at {t.line}:{t.column}')
        self.consume(TokenType.DELIMITER, '}')
        return SpaceDef(n, ps, ms, invariants=invs, line=start.line, column=start.column)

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
        if t.type == TokenType.IDENTIFIER or (
                t.type == TokenType.KEYWORD and t.value in BUILTIN_TYPE_KEYWORDS):
            self.consume()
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
        return TypeExpr(t.value, ps, line=t.line, column=t.column)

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

    def parse_value_or_call(self) -> Any:
        t = self.peek()
        if t.type == TokenType.IDENTIFIER:
            name_tok = self.consume(TokenType.IDENTIFIER)
            if self.peek().value == '(':
                self.consume(TokenType.DELIMITER, '(')
                args = []
                while self.peek().value != ')':
                    args.append(self.parse_value_or_call())
                    if self.peek().value == ',':
                        self.consume(TokenType.DELIMITER, ',')
                self.consume(TokenType.DELIMITER, ')')
                return MappingCall(name_tok.value, args,
                                   line=name_tok.line, column=name_tok.column)
            return name_tok.value
        if t.type in (TokenType.STRING, TokenType.NUMBER):
            return self.consume().value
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
                target = self.consume(TokenType.IDENTIFIER).value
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
            else:
                path.append(self.parse_value_or_call())
            if self.peek().value == '->':
                self.consume(TokenType.OPERATOR, '->')
        self.consume(TokenType.DELIMITER, '}')
        return path

    def parse_mapping(self) -> MappingDef:
        start = self.consume(TokenType.KEYWORD, 'mapping')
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
        props, invs = self.parse_properties() if self.peek().value == 'properties' else ([], [])
        path = self.parse_path_content()
        self.consume(TokenType.DELIMITER, '}')
        return MappingDef(n, ps, props, path, ss, st, invariants=invs,
                          line=start.line, column=start.column)
