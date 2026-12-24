#!/usr/bin/env python3
import sys
import os
import io
import json
import argparse
import contextlib
from src.compiler import Lexer, Parser, SemanticAnalyzer, Interpreter, SemanticError
from src.ir import ast_to_ir, ir_to_jsonable, collect_unresolved
from src.codegen import ir_to_c
from src.verify import verify_ir, collect_verify_unresolved

def main():
    parser = argparse.ArgumentParser(description="TOPOS-Xi Command Line Interface")
    parser.add_argument("command", choices=["check", "run", "ir", "c", "verify"], help="Command to execute")
    parser.add_argument("file", help="Path to the .topology file")
    parser.add_argument(
        "--entry",
        default=None,
        help="Entry point mapping name for 'run' (local or qualified; default: main)",
    )
    
    args = parser.parse_args()
    
    try:
        with open(args.file, 'r') as f:
            code = f.read()
    except FileNotFoundError:
        err_stream = sys.stderr if args.command in ("ir", "c", "verify") else sys.stdout
        print(f"Error: File '{args.file}' not found.", file=err_stream)
        sys.exit(1)

    if args.command not in ("ir", "c", "verify"):
        print(f"--- Processing {args.file} ---")
    
    # 1. Lexing
    lexer = Lexer(code)
    try:
        tokens = lexer.tokenize()
    except SyntaxError as e:
        err_stream = sys.stderr if args.command in ("ir", "c", "verify") else sys.stdout
        print(f"Syntax Error during Lexing: {e}", file=err_stream)
        sys.exit(1)

    # 2. Parsing
    parser_obj = Parser(tokens)
    try:
        ast = parser_obj.parse_program()
    except SyntaxError as e:
        err_stream = sys.stderr if args.command in ("ir", "c", "verify") else sys.stdout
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
    if args.command == "verify":
        with contextlib.redirect_stdout(io.StringIO()):
            analyzer = SemanticAnalyzer(stdlib_path=stdlib_path)
        ir_program = ast_to_ir(ast)
        issues = verify_ir(ir_program, analyzer.symbol_table)
        declared_unresolved = collect_verify_unresolved(ir_program)
        for u in declared_unresolved:
            if u["kind"] == "unknown_decl":
                print(
                    f"[Verify][Unresolved] unknown declaration '{u['qualified_name']}' "
                    f"at {u['line']}:{u['column']}"
                )
            else:
                loc = f"{u['space']}.{u['mapping']}" if u.get("mapping") else u["space"]
                print(
                    f"[Verify][Unresolved] unknown usage '{u['qualified_name']}' "
                    f"(step '{u['step']}') in '{loc}' at {u['line']}:{u['column']}"
                )
        if issues:
            for issue in issues:
                print(f"[Verify] {issue['message']} at {issue['line']}:{issue['column']}")
            sys.exit(1)
        print("[Verify] OK")
        return
    if args.command == "c":
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                analyzer = SemanticAnalyzer(stdlib_path=stdlib_path)
                analyzer.visit_list(ast)
        except SemanticError as e:
            print(f"[FAILURE] Semantic Error: {e}", file=sys.stderr)
            sys.exit(1)
        ir_program = ast_to_ir(ast)
        try:
            c_code = ir_to_c(ir_program)
        except NotImplementedError as e:
            print(f"[FAILURE] Codegen Error: {e}", file=sys.stderr)
            sys.exit(1)
        sys.stdout.write(c_code)
        return

    analyzer = SemanticAnalyzer(stdlib_path=stdlib_path)
    try:
        analyzer.visit_list(ast)
        for u in analyzer.get_unresolved():
            if u["kind"] == "unknown_decl":
                print(
                    f"[Unresolved] unknown declaration '{u['qualified_name']}' "
                    f"at {u['line']}:{u['column']}"
                )
            else:
                loc = f"{u['space']}.{u['mapping']}" if u.get("mapping") else u["space"]
                print(
                    f"[Unresolved] unknown usage '{u['qualified_name']}' "
                    f"(step '{u['step']}') in '{loc}' at {u['line']}:{u['column']}"
                )
        print("\n[SUCCESS] Semantic Analysis Complete.")
    except SemanticError as e:
        print(f"\n[FAILURE] Semantic Error: {e}")
        sys.exit(1)

    # 4. Run (if requested)
    if args.command == "run":
        interpreter = Interpreter(analyzer.symbol_table)
        entry_point = args.entry if args.entry is not None else "main"
        try:
            interpreter.run(ast, entry_point=entry_point, require_entry=(args.entry is not None))
        except RuntimeError as e:
            print(f"\n[FAILURE] Runtime Error: {e}", file=sys.stderr)
            sys.exit(1)

if __name__ == "__main__":
    main()
