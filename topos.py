#!/usr/bin/env python3
import sys
import os
import json
import argparse
from src.compiler import Lexer, Parser, SemanticAnalyzer, Interpreter, SemanticError
from src.ir import ast_to_ir, ir_to_jsonable, collect_unresolved

def main():
    parser = argparse.ArgumentParser(description="TOPOS-Xi Command Line Interface")
    parser.add_argument("command", choices=["check", "run", "ir"], help="Command to execute")
    parser.add_argument("file", help="Path to the .topology file")
    
    args = parser.parse_args()
    
    try:
        with open(args.file, 'r') as f:
            code = f.read()
    except FileNotFoundError:
        err_stream = sys.stderr if args.command == "ir" else sys.stdout
        print(f"Error: File '{args.file}' not found.", file=err_stream)
        sys.exit(1)

    if args.command != "ir":
        print(f"--- Processing {args.file} ---")
    
    # 1. Lexing
    lexer = Lexer(code)
    try:
        tokens = lexer.tokenize()
    except SyntaxError as e:
        err_stream = sys.stderr if args.command == "ir" else sys.stdout
        print(f"Syntax Error during Lexing: {e}", file=err_stream)
        sys.exit(1)

    # 2. Parsing
    parser_obj = Parser(tokens)
    try:
        ast = parser_obj.parse_program()
    except SyntaxError as e:
        err_stream = sys.stderr if args.command == "ir" else sys.stdout
        print(f"Syntax Error during Parsing: {e}", file=err_stream)
        sys.exit(1)

    # 2.5. IR emission (independent of Semantic Analysis)
    if args.command == "ir":
        ir_program = ast_to_ir(ast)
        payload = {
            "ir": ir_to_jsonable(ir_program),
            "unresolved": collect_unresolved(ir_program),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    # 3. Semantic Analysis
    stdlib_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'src', 'stdlib')
    analyzer = SemanticAnalyzer(stdlib_path=stdlib_path)
    try:
        analyzer.visit_list(ast)
        print("\n[SUCCESS] Semantic Analysis Complete.")
    except SemanticError as e:
        print(f"\n[FAILURE] Semantic Error: {e}")
        sys.exit(1)

    # 4. Run (if requested)
    if args.command == "run":
        interpreter = Interpreter(analyzer.symbol_table)
        interpreter.run(ast)

if __name__ == "__main__":
    main()
