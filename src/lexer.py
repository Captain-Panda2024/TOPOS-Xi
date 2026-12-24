"""TOPOS-Ξ lexer (Stage 2: split out of compiler.py, behavior unchanged)."""
import re
from enum import Enum, auto
from dataclasses import dataclass
from typing import List


class TokenType(Enum):
    KEYWORD = auto()
    IDENTIFIER = auto()
    NUMBER = auto()
    STRING = auto()
    OPERATOR = auto()
    DELIMITER = auto()
    EOF = auto()


@dataclass
class Token:
    type: TokenType
    value: str
    line: int
    column: int


class Lexer:
    KEYWORDS = {
        'space', 'shape', 'mapping', 'path', 'properties',
        'quantum', 'topology', 'transform', 'verify', 'invariant',
        'unknown',
        'Boolean', 'Number', 'String', 'match'
    }

    TOKEN_SPEC = [
        ('NUMBER',   r'\d+(\.\d*)?'),
        ('COMMENT',  r'//.*'),
        ('IDENTIFIER', r'[A-Za-z_][A-Za-z0-9_]*'),
        ('OPERATOR', r'->|:=|<=|>=|!=|[=<>+\-*/]'),
        ('DELIMITER', r'[\{\}\(\)\[\],;:\.]'),
        ('STRING',   r'"[^"]*"'),
        ('SKIP',     r'[ \t]+'),
        ('NEWLINE',  r'\n'),
        ('MISMATCH', r'.'),
    ]

    def __init__(self, source_code: str):
        self.source_code = source_code
        self.tokens = []

    def tokenize(self) -> List[Token]:
        line_num = 1
        line_start = 0
        re_token = re.compile('|'.join(f'(?P<{name}>{pattern})' for name, pattern in self.TOKEN_SPEC))

        for mo in re_token.finditer(self.source_code):
            kind = mo.lastgroup
            value = mo.group()
            column = mo.start() - line_start + 1

            if kind == 'NUMBER':
                self.tokens.append(Token(TokenType.NUMBER, value, line_num, column))
            elif kind == 'IDENTIFIER':
                type = TokenType.KEYWORD if value in self.KEYWORDS else TokenType.IDENTIFIER
                self.tokens.append(Token(type, value, line_num, column))
            elif kind == 'OPERATOR':
                self.tokens.append(Token(TokenType.OPERATOR, value, line_num, column))
            elif kind == 'DELIMITER':
                self.tokens.append(Token(TokenType.DELIMITER, value, line_num, column))
            elif kind == 'STRING':
                self.tokens.append(Token(TokenType.STRING, value[1:-1], line_num, column))
            elif kind == 'NEWLINE':
                line_start = mo.end()
                line_num += 1
            elif kind == 'SKIP' or kind == 'COMMENT':
                continue
            elif kind == 'MISMATCH':
                raise SyntaxError(f'Unexpected character {value!r} at line {line_num}, column {column}')

        self.tokens.append(Token(TokenType.EOF, '', line_num, 0))
        return self.tokens
