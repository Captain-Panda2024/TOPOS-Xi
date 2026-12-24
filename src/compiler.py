"""TOPOS-Ξ compiler: semantic analyzer + interpreter.

Stage 2 split Lexer/Parser/AST into src/lexer.py, src/parser.py and
src/ast_nodes.py. This module re-exports them so existing imports
(topos.py, tests) keep working unchanged.

v4 Stage 1 (Qualified Names):
- Qualified names (dot-separated from outermost space) determine identity.
- Local names resolve ONLY within their own container (current mapping locals +
  direct members of owning space), plus top-level space names and global
  builtin/stdlib vocabulary. Scope-chain and cross-space lookups are abolished.
- Unqualified external references and unresolved/external-property qualified
  references are static errors.
- Same-container name collisions (properties, parameters, mappings, and
  shadowing of owning space members) are static errors.
- Runtime display names remain local names.
"""
import os
import re
import glob
import math
import random
from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Any, Dict, Tuple, Set

try:
    from .lexer import Lexer, Token, TokenType
    from .parser import Parser, _format_value_or_call
    from .ast_nodes import (
        ASTNode, LiteralStr, StringLitStr, NumberLitStr, IdentStr, TypeExpr, PropertyDef,
        InvariantDecl, Parameter, NamedArg, MappingCall, BinaryExpr, ComparisonExpr, UnaryExpr,
        PropertyUpdate, LambdaMapping, MatchCase, MatchExpr, MappingDef, UnknownDecl, ShapeDef,
        SpaceDef, ast_to_jsonable,
    )
except ImportError:  # direct module import (tests add src/ to sys.path)
    from lexer import Lexer, Token, TokenType
    from parser import Parser, _format_value_or_call
    from ast_nodes import (
        ASTNode, LiteralStr, StringLitStr, NumberLitStr, IdentStr, TypeExpr, PropertyDef,
        InvariantDecl, Parameter, NamedArg, MappingCall, BinaryExpr, ComparisonExpr, UnaryExpr,
        PropertyUpdate, LambdaMapping, MatchCase, MatchExpr, MappingDef, UnknownDecl, ShapeDef,
        SpaceDef, ast_to_jsonable,
    )

BUILTIN_VALUE_NAMES = frozenset({
    'fst', 'snd', 'pair', 'init', 'end', 'true', 'false', '_',
})

DYNAMIC_OP_NAMES = frozenset({
    'spawn', 'despawn', 'count_of', 'instances_of', 'for_each', 'select_one',
})

BUILTIN_TYPE_NAMES = frozenset({
    'Boolean', 'Number', 'String', 'Topology', 'Quantum',
})

SCALAR_TYPE_NAMES = frozenset({
    'Boolean', 'Number', 'String',
})

_QUALIFIED_IDENT_RE = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*')


def _display_local_name(name: str) -> str:
    if isinstance(name, str) and not isinstance(name, LiteralStr) and '.' in name:
        return name.rsplit('.', 1)[-1]
    return str(name)


def _normalize_number(x: float) -> Any:
    """Normalize a finite IEEE-754 double into calculator form (int when integral within 15 digits; -0.0 -> 0)."""
    if math.isnan(x) or math.isinf(x):
        return x
    if x == 0.0:
        return 0
    if x.is_integer() and abs(x) < 1e15:
        return int(x)
    return float(x)


def _format_number(x: Any) -> str:
    """Format a number in calculator style matching C's topos_format_double (%.15g, no trailing .0, -0 -> 0)."""
    if isinstance(x, bool):
        return "True" if x else "False"
    if isinstance(x, int):
        if abs(x) < 10**15:
            return str(x)
        x = float(x)
    if isinstance(x, float):
        if math.isnan(x):
            return "nan"
        if math.isinf(x):
            return "-inf" if x < 0 else "inf"
        if x == 0.0:
            x = 0.0
        return f"{x:.15g}"
    return str(x)


def _format_value(val: Any) -> str:
    """Format any runtime value consistently with C's topos_format_str."""
    if val is None:
        return "None"
    if isinstance(val, bool):
        return "True" if val else "False"
    if isinstance(val, (int, float)):
        return _format_number(val)
    if isinstance(val, Pair):
        return f"({_format_value(val.left)}, {_format_value(val.right)})"
    if isinstance(val, dict):
        parts = []
        for k, v in val.items():
            v_str = repr(v) if isinstance(v, str) else _format_value(v)
            parts.append(f"{k!r}: {v_str}")
        return "{" + ", ".join(parts) + "}"
    if isinstance(val, list):
        return "[" + ", ".join(_format_value(x) for x in val) + "]"
    return str(val)


# --- StdLib Loader ---

class StdLibLoader:
    def __init__(self, stdlib_path: str):
        self.stdlib_path = stdlib_path

    def load_definitions(self) -> Dict[str, Any]:
        definitions = {}
        htf_files = glob.glob(os.path.join(self.stdlib_path, "*.htf"))
        print(f"[StdLib] Loading from {self.stdlib_path}...")
        for file_path in htf_files:
            filename = os.path.basename(file_path)
            print(f"  -> Scanning {filename}")
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            entities = re.finditer(r'\[ENTITY:\s*(\w+)\]', content)
            for match in entities:
                entity_name = match.group(1)
                start_pos = match.end()
                class_match = re.search(r'\[CLASS:\s*([\w<>]+)\]', content[start_pos:])
                entity_type = "Unknown"
                if class_match:
                    entity_type = class_match.group(1)
                effect_match = re.search(r'\[EFFECT:\s*(\w+)\]', content[start_pos:])
                entity_effect = None
                if effect_match:
                    entity_effect = effect_match.group(1)

                # Parse Properties
                props = {}
                prop_block_match = re.search(r'\[PROPERTIES:\s*(.*?)\]', content[start_pos:], re.DOTALL)
                if prop_block_match:
                    block_content = prop_block_match.group(1)
                    euler_match = re.search(r'-\s*euler_characteristic:\s*Number\s*=\s*(-?\d+)', block_content)
                    if euler_match:
                        props['euler_characteristic'] = int(euler_match.group(1))
                    dim_match = re.search(r'-\s*dimension:\s*Number\s*=\s*(\d+)', block_content)
                    if dim_match:
                        props['dimension'] = int(dim_match.group(1))
                    orient_match = re.search(r'-\s*is_orientable:\s*Boolean\s*=\s*(true|false)', block_content)
                    if orient_match:
                        props['is_orientable'] = (orient_match.group(1) == 'true')
                    fg_match = re.search(r'-\s*fundamental_group:\s*String\s*=\s*"(.*?)"', block_content)
                    if fg_match:
                        props['fundamental_group'] = fg_match.group(1)

                # Parse Input/Output for Mappings
                source_type = None
                target_type = None
                input_match = re.search(r'\[INPUT:\s*([\w\*<>\s]+)\]', content[start_pos:])
                if input_match:
                    source_type = input_match.group(1).strip()
                output_match = re.search(r'\[OUTPUT:\s*([\w\*<>\s]+)\]', content[start_pos:])
                if output_match:
                    target_type = output_match.group(1).strip()

                print(f"    + Registering {entity_name} ({entity_type}) [Effect: {entity_effect}] [Props: {props}] [Sig: {source_type} -> {target_type}]")
                definitions[entity_name] = {
                    'type': 'ExternalEntity',
                    'class': entity_type,
                    'effect': entity_effect,
                    'properties': props,
                    'origin_file': filename,
                    'source': source_type,
                    'target': target_type,
                    'function_name': re.search(r'\[FUNCTION:\s*(\w+)\]', content[start_pos:]).group(1) if re.search(r'\[FUNCTION:\s*(\w+)\]', content[start_pos:]) else None
                }
                func_name = definitions[entity_name]['function_name']
                if func_name:
                    definitions[func_name] = definitions[entity_name]

        return definitions


# --- Semantic Analyzer (Type Checker & v4 Name/Collision Checker) ---

class SemanticError(Exception):
    pass


class SemanticAnalyzer:
    def __init__(self, stdlib_path: str = "TOPOS-Xi/src/stdlib"):
        loader = StdLibLoader(stdlib_path)
        self.stdlib_symbols = loader.load_definitions()
        # symbol_table holds stdlib global vocabulary + top-level spaces + qualified names
        # (never unqualified mappings/properties/shapes, preventing flat cross-container lookup)
        self.symbol_table: Dict[str, Any] = dict(self.stdlib_symbols)
        self.spaces: Dict[str, SpaceDef] = {}
        self.shapes: Dict[str, ShapeDef] = {}
        self.dynamic_shapes: Dict[str, ShapeDef] = {}
        self.dynamic_shape_parents: Dict[str, str] = {}
        self.boundary_shapes: Set[str] = set()
        self.qualified_symbols: Dict[str, Dict[str, Any]] = {}
        self.container_members: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.space_members = self.container_members  # backward-compatible alias
        self.mapping_inner_members: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.all_member_owners: Dict[str, List[Tuple[str, str]]] = {}
        self.declared_unknowns: List[Dict[str, Any]] = []
        self.unknown_usages: List[Dict[str, Any]] = []
        self._registered_spaces: Set[str] = set()
        self._current_space: Optional[str] = None
        self._current_mapping: Optional[str] = None
        self._in_visit_list: bool = False

    def get_unresolved(self) -> List[Dict[str, Any]]:
        """Return all declared unknowns and their usage sites (Axiom 8 visibility)."""
        return list(self.declared_unknowns) + list(self.unknown_usages)

    def _record_unknown_usage(
        self,
        qname: str,
        step_name: str,
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ):
        if current_mapping and current_space and current_mapping.startswith(f"{current_space}."):
            space_name = current_space
            mapping_rel: Optional[str] = current_mapping[len(current_space) + 1:]
        elif current_mapping:
            space_name = current_space or current_mapping.rsplit('.', 1)[0]
            mapping_rel = current_mapping.rsplit('.', 1)[-1]
            parts = current_mapping.split('.')
            for i in range(len(parts) - 1, 0, -1):
                cand = '.'.join(parts[:i])
                if cand in self.container_members:
                    space_name = cand
                    mapping_rel = '.'.join(parts[i:])
                    break
        else:
            space_name = current_space or context_name
            mapping_rel = None
        self.unknown_usages.append({
            'kind': 'unknown_usage',
            'space': space_name,
            'mapping': mapping_rel,
            'step': str(step_name),
            'qualified_name': qname,
            'declared': True,
            'line': line,
            'column': col,
        })

    def _record_owner(self, local_name: str, owner_qname: str, kind: str):
        self.all_member_owners.setdefault(local_name, []).append((owner_qname, kind))

    def _normalize_type(
        self, type_expr: Optional[TypeExpr], current_container: Optional[str]
    ) -> Optional[TypeExpr]:
        if type_expr is None:
            return None
        if type_expr.name == '*':
            return TypeExpr(
                '*',
                [self._normalize_type(p, current_container) for p in (type_expr.params or [])],
                line=type_expr.line,
                column=type_expr.column,
            )
        norm_params = [
            self._normalize_type(p, current_container) for p in (type_expr.params or [])
        ]
        name = type_expr.name
        if '.' not in name and current_container:
            mem = self.container_members.get(current_container, {}).get(name)
            if mem and mem.get('kind') in ('Shape', 'Species'):
                name = mem['qname']
        return TypeExpr(name, norm_params, line=type_expr.line, column=type_expr.column)

    def _check_lambda_collisions(
        self,
        steps: List[Any],
        owner_container: Optional[str],
        mapping_qname: str,
        mapping_locals: Dict[str, str],
    ):
        container_mem = self.container_members.get(owner_container, {}) if owner_container else {}
        for step in steps:
            if isinstance(step, LambdaMapping):
                seen_lam: Dict[str, str] = {}
                for p in step.params:
                    if p.name in seen_lam:
                        raise SemanticError(
                            f"Name Collision in lambda of '{mapping_qname}' at {p.line}:{p.column}: "
                            f"Duplicate parameter '{p.name}'"
                        )
                    if p.name in mapping_locals:
                        raise SemanticError(
                            f"Name Collision in lambda of '{mapping_qname}' at {p.line}:{p.column}: "
                            f"Lambda parameter '{p.name}' collides with {mapping_locals[p.name]} '{p.name}'"
                        )
                    if p.name in container_mem:
                        raise SemanticError(
                            f"Name Collision in lambda of '{mapping_qname}' at {p.line}:{p.column}: "
                            f"Lambda parameter '{p.name}' collides with {container_mem[p.name]['kind'].lower()} "
                            f"'{p.name}' in container '{owner_container}'"
                        )
                    seen_lam[p.name] = 'parameter'
                self._check_lambda_collisions(step.path, owner_container, mapping_qname, mapping_locals)
            elif isinstance(step, MatchExpr):
                for case in step.cases:
                    self._check_lambda_collisions(case.path, owner_container, mapping_qname, mapping_locals)

    def _register_mapping_internals(
        self,
        member: MappingDef,
        mqname: str,
        owner_container: Optional[str],
        owning_members: Dict[str, Dict[str, Any]],
    ):
        local_decls: Dict[str, str] = {}
        inner_map: Dict[str, Dict[str, Any]] = {}
        self.mapping_inner_members[mqname] = inner_map

        for param in member.params:
            if param.name in local_decls:
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {param.line}:{param.column}: "
                    f"Duplicate parameter '{param.name}'"
                )
            if param.name in owning_members:
                existing = owning_members[param.name]
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {param.line}:{param.column}: "
                    f"Parameter '{param.name}' collides with {existing['kind'].lower()} "
                    f"'{param.name}' in '{owner_container}'"
                )
            local_decls[param.name] = 'parameter'
            self._record_owner(param.name, mqname, 'Parameter')

        for lprop in member.properties:
            if lprop.name in local_decls:
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {lprop.line}:{lprop.column}: "
                    f"Local property '{lprop.name}' collides with existing "
                    f"{local_decls[lprop.name]} '{lprop.name}'"
                )
            if lprop.name in owning_members:
                existing = owning_members[lprop.name]
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {lprop.line}:{lprop.column}: "
                    f"Local property '{lprop.name}' collides with {existing['kind'].lower()} "
                    f"'{lprop.name}' in '{owner_container}'"
                )
            local_decls[lprop.name] = 'local property'
            self.qualified_symbols[mqname]['properties'][lprop.name] = lprop.type
            self._record_owner(lprop.name, mqname, 'LocalProperty')

        for sub_m in member.members:
            if sub_m.name in local_decls:
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {sub_m.line}:{sub_m.column}: "
                    f"Nested mapping '{sub_m.name}' collides with existing "
                    f"{local_decls[sub_m.name]} '{sub_m.name}'"
                )
            if sub_m.name in owning_members:
                existing = owning_members[sub_m.name]
                raise SemanticError(
                    f"Name Collision in mapping '{mqname}' at {sub_m.line}:{sub_m.column}: "
                    f"Nested mapping '{sub_m.name}' collides with {existing['kind'].lower()} "
                    f"'{sub_m.name}' in '{owner_container}'"
                )
            sub_qname = f"{mqname}.{sub_m.name}"
            sub_entry = {
                'type': 'Mapping',
                'kind': 'Mapping',
                'name': sub_m.name,
                'qname': sub_qname,
                'owner': mqname,
                'owner_container': None,
                'node': sub_m,
                'properties': {},
                'source': sub_m.source,
                'target': sub_m.target,
                'is_observation': sub_m.is_observation,
                'boundary_only': sub_m.boundary_only,
            }
            local_decls[sub_m.name] = 'nested mapping'
            inner_map[sub_m.name] = sub_entry
            self.qualified_symbols[sub_qname] = sub_entry
            self.symbol_table[sub_qname] = sub_entry
            self._record_owner(sub_m.name, mqname, 'Mapping')

        self._check_lambda_collisions(member.path, owner_container, mqname, local_decls)

        for sub_m in member.members:
            sub_qname = f"{mqname}.{sub_m.name}"
            # Nested mapping has no owning data container and does not inherit outer locals
            self._register_mapping_internals(sub_m, sub_qname, owner_container=None, owning_members={})

    def _register_container(self, node: ASTNode, qname: str, container_kind: str):
        kind_l = container_kind.lower()
        members_map: Dict[str, Dict[str, Any]] = {}
        self.container_members[qname] = members_map
        container_entry = self.qualified_symbols[qname]

        # Register container properties
        for prop in node.properties:
            if prop.name in members_map:
                existing = members_map[prop.name]
                raise SemanticError(
                    f"Name Collision in {kind_l} '{qname}' at {prop.line}:{prop.column}: "
                    f"Property '{prop.name}' collides with existing {existing['kind'].lower()} '{prop.name}'"
                )
            pqname = f"{qname}.{prop.name}"
            prop_entry = {
                'type': 'Property',
                'kind': 'Property',
                'name': prop.name,
                'qname': pqname,
                'owner': qname,
                'prop_type': prop.type,
                'node': prop,
            }
            members_map[prop.name] = prop_entry
            self.qualified_symbols[pqname] = prop_entry
            self.symbol_table[pqname] = prop_entry
            container_entry['properties'][prop.name] = prop.type
            self._record_owner(prop.name, qname, 'Property')

        # Register direct shapes, dynamic shapes (species), and mappings
        is_species_container = qname in self.dynamic_shapes
        for member in node.members:
            if isinstance(member, ShapeDef):
                if member.name in members_map:
                    existing = members_map[member.name]
                    decl_label = 'Dynamic shape' if member.is_dynamic else 'Shape'
                    raise SemanticError(
                        f"Name Collision in {kind_l} '{qname}' at {member.line}:{member.column}: "
                        f"{decl_label} '{member.name}' collides with existing {existing['kind'].lower()} '{member.name}'"
                    )
                sh_qname = f"{qname}.{member.name}"
                if member.is_dynamic:
                    species_entry = {
                        'type': 'Species',
                        'kind': 'Species',
                        'name': member.name,
                        'qname': sh_qname,
                        'owner': qname,
                        'parent': qname,
                        'properties': {},
                        'node': member,
                        'is_boundary': False,
                        'is_dynamic': True,
                    }
                    members_map[member.name] = species_entry
                    self.qualified_symbols[sh_qname] = species_entry
                    self.symbol_table[sh_qname] = species_entry
                    self.dynamic_shapes[sh_qname] = member
                    self.dynamic_shape_parents[sh_qname] = qname
                    self._record_owner(member.name, qname, 'Species')
                else:
                    shape_entry = {
                        'type': 'Shape',
                        'kind': 'Shape',
                        'name': member.name,
                        'qname': sh_qname,
                        'owner': qname,
                        'properties': {},
                        'node': member,
                        'is_boundary': member.is_boundary,
                        'is_dynamic': False,
                    }
                    members_map[member.name] = shape_entry
                    self.qualified_symbols[sh_qname] = shape_entry
                    self.symbol_table[sh_qname] = shape_entry
                    self.shapes[sh_qname] = member
                    if member.is_boundary:
                        self.boundary_shapes.add(sh_qname)
                    self._record_owner(member.name, qname, 'Shape')
            elif isinstance(member, MappingDef):
                if member.name in members_map:
                    existing = members_map[member.name]
                    raise SemanticError(
                        f"Name Collision in {kind_l} '{qname}' at {member.line}:{member.column}: "
                        f"Mapping '{member.name}' collides with existing {existing['kind'].lower()} '{member.name}'"
                    )
                mqname = f"{qname}.{member.name}"
                map_entry = {
                    'type': 'Mapping',
                    'kind': 'Mapping',
                    'name': member.name,
                    'qname': mqname,
                    'owner': qname,
                    'owner_container': qname,
                    'node': member,
                    'properties': {},
                    'source': member.source,
                    'target': member.target,
                    'is_observation': member.is_observation,
                    'boundary_only': member.boundary_only,
                    'is_species_mapping': is_species_container,
                    'species_qname': qname if is_species_container else None,
                }
                members_map[member.name] = map_entry
                self.qualified_symbols[mqname] = map_entry
                self.symbol_table[mqname] = map_entry
                self._record_owner(member.name, qname, 'Mapping')
            elif isinstance(member, UnknownDecl):
                if member.name in members_map:
                    existing = members_map[member.name]
                    raise SemanticError(
                        f"Name Collision in {kind_l} '{qname}' at {member.line}:{member.column}: "
                        f"Unknown '{member.name}' collides with existing {existing['kind'].lower()} '{member.name}'"
                    )
                uqname = f"{qname}.{member.name}"
                unk_entry = {
                    'type': 'Unknown',
                    'kind': 'Unknown',
                    'name': member.name,
                    'qname': uqname,
                    'owner': qname,
                    'node': member,
                }
                members_map[member.name] = unk_entry
                self.qualified_symbols[uqname] = unk_entry
                self.symbol_table[uqname] = unk_entry
                self._record_owner(member.name, qname, 'Unknown')
                self.declared_unknowns.append({
                    'kind': 'unknown_decl',
                    'space': qname,
                    'mapping': None,
                    'step': member.name,
                    'qualified_name': uqname,
                    'declared': True,
                    'line': member.line,
                    'column': member.column,
                })

        # Recurse into child shapes (static and dynamic)
        for member in node.members:
            if isinstance(member, ShapeDef):
                sub_label = 'Dynamic shape' if member.is_dynamic else 'Shape'
                self._register_container(member, f"{qname}.{member.name}", sub_label)

        # Register internals & check collisions for direct mappings
        for member in node.members:
            if isinstance(member, MappingDef):
                mqname = f"{qname}.{member.name}"
                self._register_mapping_internals(
                    member, mqname, owner_container=qname, owning_members=members_map
                )

    def _register_program(self, nodes: List[ASTNode]):
        """Pass 1: Register all spaces, shapes, properties, mappings by qualified name and check collisions."""
        for node in nodes:
            if not isinstance(node, SpaceDef):
                continue
            if node.name in self._registered_spaces:
                raise SemanticError(
                    f"Name Collision at {node.line}:{node.column}: Duplicate space '{node.name}'"
                )
            self._registered_spaces.add(node.name)
            self.spaces[node.name] = node
            space_entry = {
                'type': 'Space',
                'kind': 'Space',
                'name': node.name,
                'qname': node.name,
                'properties': {},
                'node': node,
            }
            self.qualified_symbols[node.name] = space_entry
            self.symbol_table[node.name] = space_entry
            self._register_container(node, node.name, 'Space')

        # Normalize registered mapping source/target types against their owning containers
        for entry in self.qualified_symbols.values():
            if entry.get('kind') == 'Mapping':
                owner_c = entry.get('owner_container')
                entry['source'] = self._normalize_type(entry.get('source'), owner_c)
                entry['target'] = self._normalize_type(entry.get('target'), owner_c)

    def _validate_type_expr(
        self,
        type_expr: Optional[TypeExpr],
        context_name: str,
        current_container: Optional[str] = None,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
    ):
        if type_expr is None:
            return
        if type_expr.name == '*':
            for p in type_expr.params or []:
                self._validate_type_expr(p, context_name, current_container, local_scope)
            return
        name = type_expr.name
        if name == 'List':
            params = type_expr.params or []
            if len(params) != 1:
                raise SemanticError(
                    f"Type Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"'List' requires exactly 1 type argument, got {len(params)}"
                )
            elem = params[0]
            if elem.name != 'Ref':
                raise SemanticError(
                    f"Type Error in '{context_name}' at {elem.line}:{elem.column}: "
                    f"'List<{elem}>' requires a Ref<Species> element type"
                )
            self._validate_type_expr(elem, context_name, current_container, local_scope)
            return

        if name == 'Ref':
            params = type_expr.params or []
            if len(params) != 1:
                raise SemanticError(
                    f"Type Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"'Ref' requires exactly 1 dynamic shape (species) type argument, got {len(params)}"
                )
            arg = params[0]
            if arg.name == '*' or arg.params:
                raise SemanticError(
                    f"Type Error in '{context_name}' at {arg.line}:{arg.column}: "
                    f"'Ref<{arg}>' requires a dynamic shape (species) name"
                )
            aname = arg.name
            if '.' in aname:
                if aname in self.dynamic_shapes:
                    return
                ent = self.qualified_symbols.get(aname)
                if ent is not None:
                    raise SemanticError(
                        f"Type Error in '{context_name}' at {arg.line}:{arg.column}: "
                        f"'Ref<{aname}>' requires a dynamic shape (species), got {ent['kind'].lower()} '{aname}'"
                    )
                raise SemanticError(
                    f"Name Error in '{context_name}' at {arg.line}:{arg.column}: "
                    f"Unresolved qualified type '{aname}'"
                )
            is_local_species = (
                current_container is not None
                and aname in self.container_members.get(current_container, {})
                and self.container_members[current_container][aname].get('kind') == 'Species'
            )
            if is_local_species:
                return
            owners = self.all_member_owners.get(aname)
            if owners:
                for owner_qname, owner_kind in owners:
                    if owner_kind == 'Species':
                        raise SemanticError(
                            f"Name Error in '{context_name}' at {arg.line}:{arg.column}: "
                            f"Unqualified reference to external dynamic shape '{aname}' "
                            f"(defined in '{owner_qname}'; use qualified name 'Ref<{owner_qname}.{aname}>')"
                        )
            raise SemanticError(
                f"Type Error in '{context_name}' at {arg.line}:{arg.column}: "
                f"'Ref<{aname}>' requires a dynamic shape (species), got '{aname}'"
            )

        if '.' in name:
            if name in self.dynamic_shapes:
                raise SemanticError(
                    f"Type Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"Dynamic shape '{name}' cannot be used directly as a value type; use 'Ref<{name}>'"
                )
            entry = self.qualified_symbols.get(name)
            if entry is None or entry.get('kind') not in ('Space', 'Shape'):
                raise SemanticError(
                    f"Name Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"Unresolved qualified type '{name}'"
                )
        else:
            c_mem = self.container_members.get(current_container, {}) if current_container else {}
            if name in c_mem and c_mem[name].get('kind') == 'Species':
                sp_q = c_mem[name]['qname']
                raise SemanticError(
                    f"Type Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"Dynamic shape '{sp_q}' cannot be used directly as a value type; use 'Ref<{name}>'"
                )
            is_local_shape = (
                name in c_mem
                and c_mem[name].get('kind') == 'Shape'
            )
            if (name not in BUILTIN_TYPE_NAMES
                    and name not in self.stdlib_symbols
                    and name not in self.spaces
                    and not (local_scope and name in local_scope)
                    and not is_local_shape):
                owners = self.all_member_owners.get(name)
                if owners:
                    for owner_qname, owner_kind in owners:
                        if owner_kind == 'Species':
                            raise SemanticError(
                                f"Name Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                                f"Unqualified reference to external dynamic shape '{name}' "
                                f"(defined in '{owner_qname}'; use qualified name 'Ref<{owner_qname}.{name}>')"
                            )
                        if owner_kind == 'Shape':
                            raise SemanticError(
                                f"Name Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                                f"Unqualified reference to external shape '{name}' "
                                f"(defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')"
                            )
                raise SemanticError(
                    f"Type Error in '{context_name}' at {type_expr.line}:{type_expr.column}: "
                    f"Unknown type '{name}'"
                )
        for p in type_expr.params or []:
            self._validate_type_expr(p, context_name, current_container, local_scope)

    def _check_boundary_access(
        self,
        entry: Dict[str, Any],
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ):
        if entry.get('kind') == 'Mapping' and entry.get('boundary_only'):
            if current_space is None or current_space not in self.boundary_shapes:
                caller_desc = current_space or current_mapping or context_name
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Mapping '{entry['qname']}' is restricted to boundary shapes "
                    f"and cannot be called from '{caller_desc}'"
                )

    def _resolve_ref_receiver(
        self,
        recv_name: str,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        line: int,
        col: int,
        current_mapping: Optional[str] = None,
    ) -> Optional[Tuple[str, TypeExpr]]:
        """If recv_name names an in-scope variable/property (or inaccessible external property),
        return (recv_name, normalized_type). Return None if recv_name does not exist as a variable."""
        if '.' in recv_name:
            entry = self.qualified_symbols.get(recv_name)
            if entry is not None and entry.get('kind') == 'Property':
                if entry.get('owner') != current_space:
                    caller_desc = current_space or current_mapping or context_name
                    raise SemanticError(
                        f"Access Error in '{context_name}' at {line}:{col}: "
                        f"Cannot access property '{recv_name}' from '{caller_desc}'; "
                        f"properties are private to their owning container"
                    )
                return (recv_name, self._normalize_type(entry['prop_type'], current_space))
            return None
        if local_scope and recv_name in local_scope:
            return (recv_name, self._normalize_type(local_scope[recv_name], current_space))
        if current_space and recv_name in self.container_members.get(current_space, {}):
            ent = self.container_members[current_space][recv_name]
            if ent.get('kind') == 'Property':
                return (recv_name, self._normalize_type(ent['prop_type'], current_space))
        return None

    def _resolve_species_method_entry(
        self,
        full_name: str,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        line: int,
        col: int,
        is_call: bool,
        current_mapping: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Resolve `<ref_var>.<method>` against the dynamic shape (species) definition."""
        if '.' not in full_name:
            return None
        recv_name, member_name = full_name.rsplit('.', 1)
        recv_info = self._resolve_ref_receiver(
            recv_name, current_space, local_scope, context_name, line, col, current_mapping
        )
        if recv_info is None:
            return None
        _, recv_type = recv_info
        if (
            recv_type is None
            or recv_type.name != 'Ref'
            or not recv_type.params
            or recv_type.params[0].name not in self.dynamic_shapes
        ):
            raise SemanticError(
                f"Type Error in '{context_name}' at {line}:{col}: "
                f"Cannot access '.{member_name}' on '{recv_name}' of non-reference type '{recv_type}'"
            )
        species_qname = recv_type.params[0].name
        sp_members = self.container_members.get(species_qname, {})
        if member_name not in sp_members:
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Dynamic shape '{species_qname}' has no mapping '{member_name}'"
            )
        mem = sp_members[member_name]
        if mem.get('kind') == 'Property':
            raise SemanticError(
                f"Access Error in '{context_name}' at {line}:{col}: "
                f"Cannot access property '{member_name}' of dynamic shape '{species_qname}' "
                f"through reference '{recv_name}'; properties are private to the species's own mappings"
            )
        if mem.get('kind') != 'Mapping':
            raise SemanticError(
                f"Call Error in '{context_name}' at {line}:{col}: "
                f"Cannot call {mem['kind'].lower()} '{member_name}' of dynamic shape '{species_qname}' as a mapping"
            )
        self._check_boundary_access(mem, current_space, current_mapping, context_name, line, col)
        return dict(mem, via_ref=True, receiver=recv_name, species_qname=species_qname)

    def _resolve_dynamic_species_arg(
        self,
        arg: Any,
        current_space: Optional[str],
        context_name: str,
        line: int,
        col: int,
        op_name: str,
    ) -> str:
        if not isinstance(arg, str) or isinstance(arg, LiteralStr):
            raise SemanticError(
                f"Dynamic Error in '{context_name}' at {line}:{col}: "
                f"'{op_name}' expects a dynamic shape (species) name"
            )
        if '.' in arg:
            if arg in self.dynamic_shapes:
                parent = self.dynamic_shape_parents[arg]
                if parent != current_space:
                    caller_desc = current_space or context_name
                    raise SemanticError(
                        f"Access Error in '{context_name}' at {line}:{col}: "
                        f"Only direct mappings of parent container '{parent}' can call '{op_name}({arg})' "
                        f"(called from '{caller_desc}')"
                    )
                return arg
            if arg in self.qualified_symbols:
                kind = self.qualified_symbols[arg]['kind'].lower()
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'{op_name}' requires a dynamic shape (species), got {kind} '{arg}'"
                )
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Unresolved qualified name '{arg}'"
            )
        if current_space and arg in self.container_members.get(current_space, {}):
            ent = self.container_members[current_space][arg]
            if ent.get('kind') == 'Species':
                return ent['qname']
            raise SemanticError(
                f"Dynamic Error in '{context_name}' at {line}:{col}: "
                f"'{op_name}' requires a dynamic shape (species), got {ent['kind'].lower()} '{arg}'"
            )
        owners = self.all_member_owners.get(arg)
        if owners:
            owner_qname, owner_kind = owners[0]
            if owner_kind == 'Species':
                caller_desc = current_space or context_name
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Only direct mappings of parent container '{owner_qname}' can call '{op_name}' "
                    f"on dynamic shape '{arg}' (called from '{caller_desc}')"
                )
            raise SemanticError(
                f"Dynamic Error in '{context_name}' at {line}:{col}: "
                f"'{op_name}' requires a dynamic shape (species), got {owner_kind.lower()} '{arg}'"
            )
        raise SemanticError(
            f"Name Error in '{context_name}' at {line}:{col}: "
            f"Undeclared undefined name '{arg}' "
            f"(declare with 'unknown {arg}' if intentionally unknown)"
        )

    def _check_value_compat(
        self,
        val: Any,
        target_type: TypeExpr,
        scope: Dict[str, TypeExpr],
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        label: str,
        strict_literals: bool = False,
    ):
        tn = target_type.name
        if tn == 'Unknown':
            # Declared-unknown / unannotated target type: no declared type to
            # check against (the value's type is statically undeterminable).
            return
        if tn == 'Boolean':
            if isinstance(val, LiteralStr):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected Boolean for {label}, got '{val}'"
                )
            vt = self._infer_type(val, scope, current_space, current_mapping)
            if vt.name != 'Unknown' and not self._is_equivalent(vt, target_type, scope):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected Boolean for {label}, got {vt}"
                )
        elif tn == 'Number':
            if isinstance(val, StringLitStr) and strict_literals:
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected Number for {label}, got String '{val}'"
                )
            if isinstance(val, LiteralStr):
                try:
                    float(val)
                except (ValueError, TypeError):
                    raise SemanticError(
                        f"Type Mismatch in '{context_name}' at {line}:{col}: "
                        f"Expected Number for {label}, got '{val}'"
                    )
            else:
                vt = self._infer_type(val, scope, current_space, current_mapping)
                if vt.name != 'Unknown' and not self._is_equivalent(vt, target_type, scope):
                    raise SemanticError(
                        f"Type Mismatch in '{context_name}' at {line}:{col}: "
                        f"Expected Number for {label}, got {vt}"
                    )
        elif tn == 'String':
            if strict_literals:
                if isinstance(val, NumberLitStr):
                    raise SemanticError(
                        f"Type Mismatch in '{context_name}' at {line}:{col}: "
                        f"Expected String for {label}, got Number '{val}'"
                    )
                if not isinstance(val, StringLitStr):
                    vt = self._infer_type(val, scope, current_space, current_mapping)
                    if vt.name != 'Unknown' and not self._is_equivalent(vt, target_type, scope):
                        raise SemanticError(
                            f"Type Mismatch in '{context_name}' at {line}:{col}: "
                            f"Expected String for {label}, got {vt}"
                        )
        elif tn in ('Ref', 'List'):
            if isinstance(val, LiteralStr):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected {target_type} for {label}, got '{val}'"
                )
            vt = self._infer_type(val, scope, current_space, current_mapping)
            if not self._is_equivalent(vt, target_type, scope):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected {target_type} for {label}, got {vt}"
                )
        else:
            vt = self._infer_type(val, scope, current_space, current_mapping)
            if vt.name != 'Unknown' and not self._is_equivalent(vt, target_type, scope):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"Expected {target_type} for {label}, got {vt}"
                )

    def _check_call_arguments(
        self,
        entry: Dict[str, Any],
        args: List[Any],
        scope: Dict[str, TypeExpr],
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        strict_arity: bool = False,
    ):
        m_node: MappingDef = entry['node']
        owner_c = entry.get('owner_container')
        if strict_arity and len(args) != len(m_node.params):
            raise SemanticError(
                f"Call Error in '{context_name}' at {line}:{col}: "
                f"Mapping '{entry['qname']}' expects {len(m_node.params)} argument(s), got {len(args)}"
            )
        for arg, param in zip(args, m_node.params):
            norm_pt = self._normalize_type(param.type, owner_c)
            if norm_pt is not None:
                # Static argument type checking (TYPECHECK_SPEC §1): every
                # explicit argument at every mapping call site is checked
                # against the callee's declared parameter type, uniformly
                # inside and outside boundary shapes. Literal strictness
                # matches the typed input-point call-site check.
                self._check_value_compat(
                    arg, norm_pt, scope, current_space, current_mapping,
                    context_name, line, col,
                    label=f"parameter '{param.name}' of '{entry['qname']}'",
                    strict_literals=True,
                )

    def _resolve_for_each_target(
        self,
        target_arg: Any,
        sp_qname: str,
        parent_qname: str,
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ) -> Tuple[str, Dict[str, Any]]:
        if not isinstance(target_arg, str) or isinstance(target_arg, LiteralStr):
            raise SemanticError(
                f"Dynamic Error in '{context_name}' at {line}:{col}: "
                f"'for_each' second argument must be a mapping name"
            )
        if '.' in target_arg:
            entry = self.qualified_symbols.get(target_arg)
            if entry is None:
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unresolved mapping '{target_arg}' in 'for_each'"
                )
            if entry.get('kind') != 'Mapping':
                raise SemanticError(
                    f"Call Error in '{context_name}' at {line}:{col}: "
                    f"Cannot apply {entry['kind'].lower()} '{target_arg}' in 'for_each'; expected a mapping"
                )
            if entry.get('is_species_mapping'):
                if entry.get('species_qname') != sp_qname:
                    raise SemanticError(
                        f"Species Error in '{context_name}' at {line}:{col}: "
                        f"Cannot apply mapping '{target_arg}' of species '{entry.get('species_qname')}' "
                        f"to instances of '{sp_qname}'"
                    )
                self._check_boundary_access(entry, current_space, current_mapping, context_name, line, col)
                return ('species', entry)
            self._check_boundary_access(entry, current_space, current_mapping, context_name, line, col)
            return ('mapping', entry)

        sp_mem = self.container_members.get(sp_qname, {}).get(target_arg)
        p_mem = self.container_members.get(parent_qname, {}).get(target_arg)
        inner_mem = (
            self.mapping_inner_members.get(current_mapping, {}).get(target_arg)
            if current_mapping else None
        )
        sp_is_map = bool(sp_mem and sp_mem.get('kind') == 'Mapping')
        p_is_map = bool(p_mem and p_mem.get('kind') == 'Mapping')
        inner_is_map = bool(inner_mem and inner_mem.get('kind') == 'Mapping')

        if sp_is_map and (p_is_map or inner_is_map):
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Ambiguous mapping '{target_arg}' in 'for_each' (defined in both '{sp_qname}' and '{parent_qname}'; "
                f"use qualified name '{sp_qname}.{target_arg}' or '{parent_qname}.{target_arg}')"
            )
        if sp_is_map:
            self._check_boundary_access(sp_mem, current_space, current_mapping, context_name, line, col)
            return ('species', sp_mem)
        if p_is_map:
            self._check_boundary_access(p_mem, current_space, current_mapping, context_name, line, col)
            return ('mapping', p_mem)
        if inner_is_map:
            self._check_boundary_access(inner_mem, current_space, current_mapping, context_name, line, col)
            return ('mapping', inner_mem)
        if sp_mem is not None:
            raise SemanticError(
                f"Call Error in '{context_name}' at {line}:{col}: "
                f"Cannot use {sp_mem['kind'].lower()} '{target_arg}' of '{sp_qname}' as a mapping in 'for_each'"
            )
        if p_mem is not None:
            raise SemanticError(
                f"Call Error in '{context_name}' at {line}:{col}: "
                f"Cannot use {p_mem['kind'].lower()} '{target_arg}' of '{parent_qname}' as a mapping in 'for_each'"
            )
        raise SemanticError(
            f"Name Error in '{context_name}' at {line}:{col}: "
            f"Dynamic shape '{sp_qname}' has no mapping '{target_arg}'"
        )

    def _check_dynamic_op_call(
        self,
        expr: MappingCall,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        current_mapping: Optional[str] = None,
        in_path: bool = False,
    ) -> Dict[str, Any]:
        line, col = expr.line, expr.column
        scope = local_scope or {}
        if expr.name == 'spawn':
            if not in_path:
                raise SemanticError(
                    f"Spawn Error in '{context_name}' at {line}:{col}: "
                    f"'spawn' is only allowed inside a mapping path"
                )
            if len(expr.args) < 1:
                raise SemanticError(
                    f"Spawn Error in '{context_name}' at {line}:{col}: "
                    f"'spawn' requires at least 1 dynamic shape argument, got 0"
                )
            if isinstance(expr.args[0], NamedArg):
                raise SemanticError(
                    f"Spawn Error in '{context_name}' at {expr.args[0].line}:{expr.args[0].column}: "
                    f"'spawn' first argument must be a dynamic shape (species) name, not named argument '{expr.args[0].name}'"
                )
            sp_qname = self._resolve_dynamic_species_arg(
                expr.args[0], current_space, context_name, line, col, 'spawn'
            )
            species_node = self.dynamic_shapes[sp_qname]
            sp_props: Dict[str, TypeExpr] = {
                p.name: self._normalize_type(p.type, sp_qname)
                for p in species_node.properties
            }
            seen_props: Set[str] = set()
            for init_arg in expr.args[1:]:
                if not isinstance(init_arg, NamedArg):
                    raise SemanticError(
                        f"Spawn Error in '{context_name}' at {line}:{col}: "
                        f"Initial arguments to 'spawn' must be named 'property = value'"
                    )
                if init_arg.name in seen_props:
                    raise SemanticError(
                        f"Spawn Error in '{context_name}' at {init_arg.line}:{init_arg.column}: "
                        f"Duplicate initial argument '{init_arg.name}' in 'spawn({sp_qname}, ...)'"
                    )
                seen_props.add(init_arg.name)
                if init_arg.name not in sp_props:
                    raise SemanticError(
                        f"Spawn Error in '{context_name}' at {init_arg.line}:{init_arg.column}: "
                        f"Dynamic shape '{sp_qname}' has no property '{init_arg.name}'"
                    )
                self._validate_expr_refs(
                    init_arg.value, current_space, scope, context_name,
                    line=init_arg.line or line, col=init_arg.column or col,
                    current_mapping=current_mapping, in_path=True,
                )
                self._check_value_compat(
                    init_arg.value, sp_props[init_arg.name], scope, current_space, current_mapping,
                    context_name, init_arg.line or line, init_arg.column or col,
                    label=f"initial argument '{init_arg.name}' of '{sp_qname}'",
                    strict_literals=True,
                )
            return {
                'kind': 'DynamicSpawn',
                'species_qname': sp_qname,
                'type': TypeExpr('Ref', [TypeExpr(sp_qname, [])]),
            }
        if expr.name == 'despawn':
            if not in_path:
                raise SemanticError(
                    f"Despawn Error in '{context_name}' at {line}:{col}: "
                    f"'despawn' is only allowed inside a mapping path"
                )
            if len(expr.args) != 1:
                raise SemanticError(
                    f"Despawn Error in '{context_name}' at {line}:{col}: "
                    f"'despawn' requires exactly 1 reference argument, got {len(expr.args)}"
                )
            self._validate_expr_refs(
                expr.args[0], current_space, scope, context_name,
                line=line, col=col, current_mapping=current_mapping, in_path=True,
            )
            vt = self._infer_type(expr.args[0], scope, current_space, current_mapping)
            if vt.name != 'Ref' or not vt.params or vt.params[0].name not in self.dynamic_shapes:
                raise SemanticError(
                    f"Despawn Error in '{context_name}' at {line}:{col}: "
                    f"'despawn' requires a Ref<Species> argument, got {vt}"
                )
            sp_qname = vt.params[0].name
            parent = self.dynamic_shape_parents[sp_qname]
            if parent != current_space:
                caller_desc = current_space or current_mapping or context_name
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Only direct mappings of parent container '{parent}' can despawn instances of '{sp_qname}' "
                    f"(called from '{caller_desc}')"
                )
            return {'kind': 'DynamicDespawn', 'species_qname': sp_qname}
        if expr.name == 'count_of':
            if not (1 <= len(expr.args) <= 2):
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'count_of' requires 1 or 2 arguments (species, optional comparison predicate), got {len(expr.args)}"
                )
            sp_qname = self._resolve_dynamic_species_arg(
                expr.args[0], current_space, context_name, line, col, 'count_of'
            )
            if len(expr.args) == 2:
                pred = expr.args[1]
                if not isinstance(pred, ComparisonExpr):
                    raise SemanticError(
                        f"Dynamic Error in '{context_name}' at {line}:{col}: "
                        f"'count_of' second argument must be a comparison predicate ('<', '>', '=')"
                    )
                self._check_comparison_expr(
                    pred, current_space, scope, context_name,
                    current_mapping=current_mapping, predicate_species=sp_qname,
                )
            return {
                'kind': 'DynamicCount',
                'species_qname': sp_qname,
                'type': TypeExpr('Number', []),
            }
        if expr.name == 'select_one':
            if len(expr.args) != 2:
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'select_one' requires exactly 2 arguments (species, comparison predicate), got {len(expr.args)}"
                )
            sp_qname = self._resolve_dynamic_species_arg(
                expr.args[0], current_space, context_name, line, col, 'select_one'
            )
            pred = expr.args[1]
            if not isinstance(pred, ComparisonExpr):
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'select_one' second argument must be a comparison predicate ('<', '>', '=')"
                )
            self._check_comparison_expr(
                pred, current_space, scope, context_name,
                current_mapping=current_mapping, predicate_species=sp_qname,
            )
            return {
                'kind': 'DynamicSelectOne',
                'species_qname': sp_qname,
                'type': TypeExpr('Ref', [TypeExpr(sp_qname, [])]),
            }
        if expr.name == 'instances_of':
            if current_mapping is None:
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"'instances_of' is only allowed inside a direct mapping of the species's parent container"
                )
            if len(expr.args) != 1:
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'instances_of' requires exactly 1 dynamic shape argument, got {len(expr.args)}"
                )
            sp_qname = self._resolve_dynamic_species_arg(
                expr.args[0], current_space, context_name, line, col, 'instances_of'
            )
            return {
                'kind': 'DynamicInstances',
                'species_qname': sp_qname,
                'type': TypeExpr('List', [TypeExpr('Ref', [TypeExpr(sp_qname, [])])]),
            }
        if expr.name == 'for_each':
            if not in_path:
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'for_each' is only allowed inside a mapping path"
                )
            if len(expr.args) < 2:
                raise SemanticError(
                    f"Dynamic Error in '{context_name}' at {line}:{col}: "
                    f"'for_each' requires at least 2 arguments (list expression and mapping name), got {len(expr.args)}"
                )
            list_expr = expr.args[0]
            target_arg = expr.args[1]
            extra_args = expr.args[2:]
            self._validate_expr_refs(
                list_expr, current_space, scope, context_name,
                line=line, col=col, current_mapping=current_mapping, in_path=True,
            )
            list_t = self._infer_type(list_expr, scope, current_space, current_mapping)
            if (
                list_t.name != 'List'
                or not list_t.params
                or list_t.params[0].name != 'Ref'
                or not list_t.params[0].params
                or list_t.params[0].params[0].name not in self.dynamic_shapes
            ):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"'for_each' first argument must have type List<Ref<Species>>, got {list_t}"
                )
            sp_qname = list_t.params[0].params[0].name
            parent = self.dynamic_shape_parents[sp_qname]
            if current_mapping is None or parent != current_space:
                caller_desc = current_space or current_mapping or context_name
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Only direct mappings of parent container '{parent}' can iterate over instances of '{sp_qname}' "
                    f"with 'for_each' (called from '{caller_desc}')"
                )
            mode, target_entry = self._resolve_for_each_target(
                target_arg, sp_qname, parent, current_space, current_mapping, context_name, line, col
            )
            for ex in extra_args:
                self._validate_expr_refs(
                    ex, current_space, scope, context_name,
                    line=line, col=col, current_mapping=current_mapping, in_path=True,
                )
            if mode == 'species':
                self._check_call_arguments(
                    target_entry, extra_args, scope, current_space, current_mapping,
                    context_name, line, col, strict_arity=True,
                )
            else:
                m_node: MappingDef = target_entry['node']
                owner_c = target_entry.get('owner_container')
                expected_ref = TypeExpr('Ref', [TypeExpr(sp_qname, [])])
                if not m_node.params:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Mapping '{target_entry['qname']}' used in 'for_each' must accept a first parameter of type {expected_ref}"
                    )
                first_pt = self._normalize_type(m_node.params[0].type, owner_c)
                if not self._is_equivalent(first_pt, expected_ref, scope):
                    raise SemanticError(
                        f"Type Mismatch in '{context_name}' at {line}:{col}: "
                        f"First parameter '{m_node.params[0].name}' of '{target_entry['qname']}' must have type {expected_ref}, got {first_pt}"
                    )
                if len(extra_args) != len(m_node.params) - 1:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Mapping '{target_entry['qname']}' in 'for_each' expects {len(m_node.params) - 1} extra argument(s), got {len(extra_args)}"
                    )
                for ex, param in zip(extra_args, m_node.params[1:]):
                    norm_pt = self._normalize_type(param.type, owner_c)
                    self._check_value_compat(
                        ex, norm_pt, scope, current_space, current_mapping,
                        context_name, line, col,
                        label=f"parameter '{param.name}' of '{target_entry['qname']}'",
                    )
            return {
                'kind': 'DynamicForEach',
                'species_qname': sp_qname,
                'target_qname': target_entry['qname'],
                'mode': mode,
            }
        raise SemanticError(f"Unknown dynamic operator '{expr.name}'")

    def _resolve_name(
        self,
        name: Any,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        line: int = 0,
        col: int = 0,
        is_call: bool = False,
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ) -> Dict[str, Any]:
        if isinstance(name, LiteralStr):
            return {'kind': 'Literal', 'name': str(name)}
        if not isinstance(name, str):
            return {'kind': 'Unknown', 'name': str(name)}

        # Case 1: Qualified name or `<ref>.<method>` (contains '.')
        if '.' in name:
            entry = self.qualified_symbols.get(name)
            if entry is None:
                ref_entry = self._resolve_species_method_entry(
                    name, current_space, local_scope, context_name,
                    line, col, is_call=is_call, current_mapping=current_mapping,
                )
                if ref_entry is not None:
                    return ref_entry
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unresolved qualified name '{name}'"
                )
            kind = entry.get('kind')
            if kind == 'Property':
                if is_call:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call property '{name}' as a mapping"
                    )
                if entry.get('owner') != current_space:
                    caller_desc = current_space or current_mapping or context_name
                    raise SemanticError(
                        f"Access Error in '{context_name}' at {line}:{col}: "
                        f"Cannot access property '{name}' from '{caller_desc}'; "
                        f"properties are private to their owning container"
                    )
                return entry
            if kind == 'Mapping':
                if entry.get('is_species_mapping') and current_space != entry.get('species_qname'):
                    sp_q = entry['species_qname']
                    raise SemanticError(
                        f"Species Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call mapping '{name}' directly on dynamic shape '{sp_q}'; "
                        f"invoke through a Ref<{sp_q}> value"
                    )
                self._check_boundary_access(
                    entry, current_space, current_mapping, context_name, line, col
                )
                return entry
            if kind == 'Unknown':
                return entry
            if kind == 'Species':
                if is_call:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call dynamic shape '{name}' as a mapping; use spawn(...) instead"
                    )
                raise SemanticError(
                    f"Species Error in '{context_name}' at {line}:{col}: "
                    f"Dynamic shape '{name}' cannot be used directly as a value; use spawn(...) or count_of(...)"
                )
            if kind in ('Space', 'Shape'):
                if is_call:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call {kind.lower()} '{name}' as a mapping"
                    )
                return entry
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Unresolved qualified name '{name}'"
            )

        # Case 2: Unqualified (local) name
        if name in BUILTIN_VALUE_NAMES:
            return {'kind': 'Builtin', 'name': name}

        if predicate_species is not None:
            sp_mem = self.container_members.get(predicate_species, {}).get(name)
            if sp_mem is not None and sp_mem.get('kind') == 'Property':
                in_caller_local = bool(local_scope and name in local_scope)
                in_caller_inner = bool(
                    current_mapping and name in self.mapping_inner_members.get(current_mapping, {})
                )
                in_caller_container = bool(
                    current_space and name in self.container_members.get(current_space, {})
                )
                if in_caller_local or in_caller_inner or in_caller_container:
                    raise SemanticError(
                        f"Name Collision in '{context_name}' at {line}:{col}: "
                        f"Predicate name '{name}' is ambiguous between property of '{predicate_species}' "
                        f"and caller scope (rename caller binding or use qualified name)"
                    )
                if is_call:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call property '{name}' of dynamic shape '{predicate_species}' as a mapping"
                    )
                return {
                    'kind': 'SpeciesProp',
                    'name': name,
                    'species_qname': predicate_species,
                    'prop_type': self._normalize_type(sp_mem['prop_type'], predicate_species),
                }

        if local_scope and name in local_scope:
            if is_call:
                raise SemanticError(
                    f"Call Error in '{context_name}' at {line}:{col}: "
                    f"Cannot call local variable '{name}' as a mapping"
                )
            return {'kind': 'Local', 'name': name, 'type': local_scope[name]}

        if current_mapping and name in self.mapping_inner_members.get(current_mapping, {}):
            entry = self.mapping_inner_members[current_mapping][name]
            self._check_boundary_access(
                entry, current_space, current_mapping, context_name, line, col
            )
            return entry

        if current_space and name in self.container_members.get(current_space, {}):
            entry = self.container_members[current_space][name]
            if entry.get('kind') == 'Species':
                if is_call:
                    raise SemanticError(
                        f"Call Error in '{context_name}' at {line}:{col}: "
                        f"Cannot call dynamic shape '{name}' as a mapping; use spawn({name}) instead"
                    )
                raise SemanticError(
                    f"Species Error in '{context_name}' at {line}:{col}: "
                    f"Dynamic shape '{name}' cannot be used directly as a value; use spawn({name}) or count_of({name})"
                )
            if is_call and entry.get('kind') in ('Property', 'Shape'):
                raise SemanticError(
                    f"Call Error in '{context_name}' at {line}:{col}: "
                    f"Cannot call {entry['kind'].lower()} '{name}' as a mapping"
                )
            if entry.get('kind') == 'Mapping':
                self._check_boundary_access(
                    entry, current_space, current_mapping, context_name, line, col
                )
            return entry

        if name in DYNAMIC_OP_NAMES:
            raise SemanticError(
                f"Dynamic Error in '{context_name}' at {line}:{col}: "
                f"'{name}' must be called with arguments"
            )

        # Top-level space name IS its own full qualified name
        if name in self.spaces:
            if is_call:
                raise SemanticError(
                    f"Call Error in '{context_name}' at {line}:{col}: "
                    f"Cannot call space '{name}' as a mapping"
                )
            return self.qualified_symbols[name]

        # Global default vocabulary (stdlib)
        if name in self.stdlib_symbols:
            return {'kind': 'Stdlib', 'name': name, 'info': self.stdlib_symbols[name]}

        # Check if this unqualified name refers to a member of ANOTHER container or mapping
        owners = self.all_member_owners.get(name)
        if owners:
            owner_qname, owner_kind = owners[0]
            caller_desc = current_space or current_mapping or context_name
            if owner_kind == 'Mapping':
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unqualified reference to external mapping '{name}' "
                    f"(defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')"
                )
            if owner_kind == 'Shape':
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unqualified reference to external shape '{name}' "
                    f"(defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')"
                )
            if owner_kind == 'Species':
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unqualified reference to external dynamic shape '{name}' "
                    f"(defined in '{owner_qname}')"
                )
            if owner_kind == 'Property':
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Cannot reference external property '{name}' (defined in '{owner_qname}') "
                    f"from '{caller_desc}'"
                )
            if owner_kind == 'Unknown':
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unqualified reference to external unknown '{name}' "
                    f"(defined in '{owner_qname}'; use qualified name '{owner_qname}.{name}')"
                )
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Cannot reference local variable '{name}' outside its defining mapping ('{owner_qname}')"
            )

        # Axiom 8 / Decision 7: Undeclared undefined names are static errors
        raise SemanticError(
            f"Name Error in '{context_name}' at {line}:{col}: "
            f"Undeclared undefined name '{name}' "
            f"(declare with 'unknown {name}' if intentionally unknown)"
        )

    def _check_numeric_operand(
        self,
        operand: Any,
        op: str,
        scope: Dict[str, TypeExpr],
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
        predicate_species: Optional[str] = None,
        op_kind: str = "Arithmetic",
    ):
        if isinstance(operand, StringLitStr):
            raise SemanticError(
                f"Type Mismatch in '{context_name}' at {line}:{col}: "
                f"{op_kind} operator '{op}' requires Number operand, got String '{operand}'"
            )
        if isinstance(operand, NumberLitStr):
            return
        if isinstance(operand, LiteralStr):
            try:
                float(operand)
            except (ValueError, TypeError):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {line}:{col}: "
                    f"{op_kind} operator '{op}' requires Number operand, got '{operand}'"
                )
            return
        vt = self._infer_type(
            operand, scope, current_space, current_mapping, predicate_species=predicate_species
        )
        if vt.name not in ('Number', 'Unknown'):
            raise SemanticError(
                f"Type Mismatch in '{context_name}' at {line}:{col}: "
                f"{op_kind} operator '{op}' requires Number operand, got {vt}"
            )

    def _check_comparison_expr(
        self,
        expr: ComparisonExpr,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ):
        e_line = expr.line
        e_col = expr.column
        scope = local_scope or {}
        self._validate_expr_refs(
            expr.left, current_space, scope, context_name,
            line=e_line, col=e_col, current_mapping=current_mapping,
            in_path=False, predicate_species=predicate_species,
        )
        self._validate_expr_refs(
            expr.right, current_space, scope, context_name,
            line=e_line, col=e_col, current_mapping=current_mapping,
            in_path=False, predicate_species=predicate_species,
        )
        if expr.op in ('<', '>', '<=', '>='):
            self._check_numeric_operand(
                expr.left, expr.op, scope, current_space, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
                op_kind="Comparison",
            )
            self._check_numeric_operand(
                expr.right, expr.op, scope, current_space, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
                op_kind="Comparison",
            )
        elif expr.op in ('=', '!='):
            lt = self._infer_type(
                expr.left, scope, current_space, current_mapping, predicate_species=predicate_species
            )
            rt = self._infer_type(
                expr.right, scope, current_space, current_mapping, predicate_species=predicate_species
            )
            if lt.name != 'Unknown' and rt.name != 'Unknown' and not self._is_equivalent(lt, rt, scope):
                raise SemanticError(
                    f"Type Mismatch in '{context_name}' at {e_line}:{e_col}: "
                    f"Cannot compare {lt} and {rt} with '{expr.op}'"
                )

    def _check_unknown_usage(
        self,
        res: Dict[str, Any],
        is_call: bool,
        args: List[Any],
        scope: Dict[str, TypeExpr],
        current_space: Optional[str],
        current_mapping: Optional[str],
        context_name: str,
        line: int,
        col: int,
    ):
        unk_node: UnknownDecl = res['node']
        uqname = res['qname']
        if is_call:
            if len(unk_node.params) == 0:
                if len(args) > 0:
                    raise SemanticError(
                        f"Boundary Error in '{context_name}' at {line}:{col}: "
                        f"Input point '{uqname}' declares no parameters and cannot accept undeclared argument(s)"
                    )
                return
            if len(args) != len(unk_node.params):
                raise SemanticError(
                    f"Call Error in '{context_name}' at {line}:{col}: "
                    f"Input point '{uqname}' expects {len(unk_node.params)} argument(s), got {len(args)}"
                )
            for arg, param in zip(args, unk_node.params):
                self._validate_expr_refs(
                    arg, current_space, scope, context_name,
                    line=line, col=col, current_mapping=current_mapping, in_path=False,
                )
                self._check_value_compat(
                    arg, param.type, scope, current_space, current_mapping,
                    context_name, line, col,
                    label=f"input parameter '{param.name}' of '{uqname}'",
                    strict_literals=True,
                )
        else:
            if len(unk_node.params) > 0:
                raise SemanticError(
                    f"Boundary Error in '{context_name}' at {line}:{col}: "
                    f"Typed input point '{uqname}' requires {len(unk_node.params)} argument(s)"
                )

    def _validate_expr_refs(
        self,
        expr: Any,
        current_space: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]],
        context_name: str,
        line: int = 0,
        col: int = 0,
        current_mapping: Optional[str] = None,
        in_path: bool = False,
        predicate_species: Optional[str] = None,
    ):
        if expr is None or isinstance(expr, LiteralStr):
            return
        if isinstance(expr, ComparisonExpr):
            self._check_comparison_expr(
                expr, current_space, local_scope, context_name,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, BinaryExpr):
            e_line = expr.line or line
            e_col = expr.column or col
            self._validate_expr_refs(
                expr.left, current_space, local_scope, context_name,
                line=e_line, col=e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            self._validate_expr_refs(
                expr.right, current_space, local_scope, context_name,
                line=e_line, col=e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            self._check_numeric_operand(
                expr.left, expr.op, local_scope or {}, current_space, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            self._check_numeric_operand(
                expr.right, expr.op, local_scope or {}, current_space, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, UnaryExpr):
            e_line = expr.line or line
            e_col = expr.column or col
            self._validate_expr_refs(
                expr.operand, current_space, local_scope, context_name,
                line=e_line, col=e_col, current_mapping=current_mapping,
                in_path=False, predicate_species=predicate_species,
            )
            self._check_numeric_operand(
                expr.operand, expr.op, local_scope or {}, current_space, current_mapping,
                context_name, e_line, e_col, predicate_species=predicate_species,
            )
            return
        if isinstance(expr, NamedArg):
            raise SemanticError(
                f"Syntax/Call Error in '{context_name}' at {expr.line or line}:{expr.column or col}: "
                f"Named argument '{expr.name} = ...' is only allowed inside 'spawn(...)'"
            )
        if isinstance(expr, MappingCall):
            e_line = expr.line or line
            e_col = expr.column or col
            if expr.name in DYNAMIC_OP_NAMES:
                self._check_dynamic_op_call(
                    expr, current_space, local_scope, context_name,
                    current_mapping=current_mapping, in_path=in_path,
                )
                return
            res = self._resolve_name(
                expr.name, current_space, local_scope, context_name,
                line=e_line, col=e_col, is_call=True,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            if res.get('kind') == 'Unknown':
                self._record_unknown_usage(
                    res['qname'], expr.name, current_space, current_mapping,
                    context_name, e_line, e_col,
                )
                self._check_unknown_usage(
                    res, True, expr.args, local_scope or {}, current_space, current_mapping,
                    context_name, e_line, e_col,
                )
                return
            for arg in expr.args:
                self._validate_expr_refs(
                    arg, current_space, local_scope, context_name,
                    line=e_line, col=e_col,
                    current_mapping=current_mapping, in_path=in_path,
                    predicate_species=predicate_species,
                )
            if res.get('kind') == 'Mapping':
                self._check_call_arguments(
                    res, expr.args, local_scope or {}, current_space, current_mapping,
                    context_name, e_line, e_col,
                    strict_arity=bool(res.get('via_ref')),
                )
            return
        if isinstance(expr, str):
            e_line = getattr(expr, 'line', 0) or line
            e_col = getattr(expr, 'column', 0) or col
            res = self._resolve_name(
                expr, current_space, local_scope, context_name,
                line=e_line, col=e_col, is_call=False,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            if res.get('via_ref'):
                raise SemanticError(
                    f"Call Error in '{context_name}' at {e_line}:{e_col}: "
                    f"Reference mapping '{expr}' must be called with '()' in expression position"
                )
            if res.get('kind') == 'Unknown':
                self._record_unknown_usage(
                    res['qname'], expr, current_space, current_mapping,
                    context_name, e_line, e_col,
                )
                self._check_unknown_usage(
                    res, False, [], local_scope or {}, current_space, current_mapping,
                    context_name, e_line, e_col,
                )

    def _check_euler_invariant(
        self,
        inv: InvariantDecl,
        node: MappingDef,
        scope: Dict[str, TypeExpr],
        owner_container: Optional[str],
    ):
        src = self._normalize_type(node.source, owner_container)
        dst = self._normalize_type(node.target, owner_container)
        if src is None or dst is None:
            return
        sp = self._resolve_type_properties(src, scope)
        dp = self._resolve_type_properties(dst, scope)
        se, de = sp.get('euler_characteristic'), dp.get('euler_characteristic')
        if se is not None and de is not None and se != de:
            raise SemanticError(
                f"Invariant Violation (preserves_euler_characteristic) in '{node.name}' "
                f"at {inv.line}:{inv.column}: {src}(X={se}) -> {dst}(X={de})"
            )

    def visit(self, node: ASTNode):
        method_name = f'visit_{type(node).__name__}'
        visitor = getattr(self, method_name, self.generic_visit)
        return visitor(node)

    def generic_visit(self, node: ASTNode):
        raise NotImplementedError(f'No visit_{type(node).__name__} method')

    def _resolve_callee_qname(
        self,
        name: Any,
        owner_container: Optional[str],
        current_mapping: Optional[str],
        local_scope: Optional[Dict[str, TypeExpr]] = None,
    ) -> Optional[str]:
        if isinstance(name, LiteralStr) or not isinstance(name, str):
            return None
        if '.' in name:
            entry = self.qualified_symbols.get(name)
            if entry and entry.get('kind') == 'Mapping':
                return name
            recv, meth = name.rsplit('.', 1)
            recv_type = None
            if local_scope and recv in local_scope:
                recv_type = self._normalize_type(local_scope[recv], owner_container)
            elif owner_container and '.' not in recv and recv in self.container_members.get(owner_container, {}):
                ent = self.container_members[owner_container][recv]
                if ent.get('kind') == 'Property':
                    recv_type = self._normalize_type(ent['prop_type'], owner_container)
            elif '.' in recv and recv in self.qualified_symbols:
                ent = self.qualified_symbols[recv]
                if ent.get('kind') == 'Property' and ent.get('owner') == owner_container:
                    recv_type = self._normalize_type(ent['prop_type'], owner_container)
            if (
                recv_type is not None
                and recv_type.name == 'Ref'
                and recv_type.params
                and recv_type.params[0].name in self.dynamic_shapes
            ):
                sp_q = recv_type.params[0].name
                mem = self.container_members.get(sp_q, {}).get(meth)
                if mem and mem.get('kind') == 'Mapping':
                    return mem['qname']
            return None
        if current_mapping and name in self.mapping_inner_members.get(current_mapping, {}):
            return self.mapping_inner_members[current_mapping][name]['qname']
        if owner_container and name in self.container_members.get(owner_container, {}):
            entry = self.container_members[owner_container][name]
            return entry['qname'] if entry.get('kind') == 'Mapping' else None
        return None

    def _resolve_for_each_callee_qname(
        self,
        call: MappingCall,
        owner_container: Optional[str],
        mqname: str,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
    ) -> Optional[str]:
        if len(call.args) < 2:
            return None
        target_arg = call.args[1]
        if not isinstance(target_arg, str) or isinstance(target_arg, LiteralStr):
            return None
        if '.' in target_arg:
            ent = self.qualified_symbols.get(target_arg)
            return target_arg if (ent and ent.get('kind') == 'Mapping') else None
        list_t = self._infer_type(call.args[0], local_scope or {}, owner_container, mqname)
        sp_q = None
        if (
            list_t.name == 'List'
            and list_t.params
            and list_t.params[0].name == 'Ref'
            and list_t.params[0].params
            and list_t.params[0].params[0].name in self.dynamic_shapes
        ):
            sp_q = list_t.params[0].params[0].name
        if sp_q is not None:
            sp_mem = self.container_members.get(sp_q, {}).get(target_arg)
            if sp_mem and sp_mem.get('kind') == 'Mapping':
                return sp_mem['qname']
        if owner_container:
            p_mem = self.container_members.get(owner_container, {}).get(target_arg)
            if p_mem and p_mem.get('kind') == 'Mapping':
                return p_mem['qname']
        if mqname and target_arg in self.mapping_inner_members.get(mqname, {}):
            return self.mapping_inner_members[mqname][target_arg]['qname']
        return None

    def _collect_expr_callees(
        self,
        expr: Any,
        owner_container: Optional[str],
        mqname: str,
        callees: List[str],
        writes: Optional[List[Tuple[str, int, int]]] = None,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
    ) -> None:
        if isinstance(expr, NamedArg):
            self._collect_expr_callees(expr.value, owner_container, mqname, callees, writes, local_scope)
            return
        if isinstance(expr, (BinaryExpr, ComparisonExpr)):
            self._collect_expr_callees(expr.left, owner_container, mqname, callees, writes, local_scope)
            self._collect_expr_callees(expr.right, owner_container, mqname, callees, writes, local_scope)
            return
        if isinstance(expr, UnaryExpr):
            self._collect_expr_callees(expr.operand, owner_container, mqname, callees, writes, local_scope)
            return
        if isinstance(expr, MappingCall):
            if expr.name in ('spawn', 'despawn') and writes is not None:
                arg_txt = str(expr.args[0]) if expr.args else ''
                writes.append((f"{expr.name}({arg_txt})", expr.line, expr.column))
            if expr.name == 'for_each':
                fe_q = self._resolve_for_each_callee_qname(expr, owner_container, mqname, local_scope)
                if fe_q is not None:
                    callees.append(fe_q)
                if expr.args:
                    self._collect_expr_callees(expr.args[0], owner_container, mqname, callees, writes, local_scope)
                for arg in expr.args[2:]:
                    self._collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
                return
            qn = self._resolve_callee_qname(expr.name, owner_container, mqname, local_scope)
            if qn is not None:
                callees.append(qn)
            for arg in expr.args:
                self._collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)

    def _collect_path_effects(
        self,
        steps: List[Any],
        owner_container: Optional[str],
        mqname: str,
        writes: List[Tuple[str, int, int]],
        callees: List[str],
        local_scope: Optional[Dict[str, TypeExpr]] = None,
    ) -> None:
        for step in steps:
            if isinstance(step, PropertyUpdate):
                writes.append((f"property update '{step.target} := ...'", step.line, step.column))
                self._collect_expr_callees(step.value, owner_container, mqname, callees, writes, local_scope)
            elif isinstance(step, (BinaryExpr, ComparisonExpr, UnaryExpr)):
                self._collect_expr_callees(step, owner_container, mqname, callees, writes, local_scope)
            elif isinstance(step, MappingCall):
                if step.name in ('spawn', 'despawn'):
                    arg_txt = str(step.args[0]) if step.args else ''
                    writes.append((f"{step.name}({arg_txt})", step.line, step.column))
                if step.name == 'for_each':
                    fe_q = self._resolve_for_each_callee_qname(step, owner_container, mqname, local_scope)
                    if fe_q is not None:
                        callees.append(fe_q)
                    if step.args:
                        self._collect_expr_callees(step.args[0], owner_container, mqname, callees, writes, local_scope)
                    for arg in step.args[2:]:
                        self._collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
                    continue
                qn = self._resolve_callee_qname(step.name, owner_container, mqname, local_scope)
                if qn is not None:
                    callees.append(qn)
                for arg in step.args:
                    self._collect_expr_callees(arg, owner_container, mqname, callees, writes, local_scope)
            elif isinstance(step, LambdaMapping):
                lam_scope = {p.name: self._normalize_type(p.type, owner_container) for p in step.params}
                self._collect_path_effects(step.path, owner_container, mqname, writes, callees, lam_scope)
            elif isinstance(step, MatchExpr):
                if isinstance(step.target, ComparisonExpr):
                    self._collect_expr_callees(step.target, owner_container, mqname, callees, writes, local_scope)
                for case in step.cases:
                    self._collect_path_effects(case.path, owner_container, mqname, writes, callees, local_scope)
            elif isinstance(step, str) and not isinstance(step, LiteralStr):
                qn = self._resolve_callee_qname(step, owner_container, mqname, local_scope)
                if qn is not None:
                    callees.append(qn)

    @staticmethod
    def _path_input_coverage(
        steps: List[Any],
        boundary_qname: str,
        own_unknowns: Dict[str, UnknownDecl],
    ) -> Tuple[bool, Set[str]]:
        if not own_unknowns:
            return (False, set())
        passed_any = False
        passed_params: Set[str] = set()
        for step in steps:
            if isinstance(step, PropertyUpdate):
                continue
            if isinstance(step, LambdaMapping):
                sub_any, sub_params = SemanticAnalyzer._path_input_coverage(
                    step.path, boundary_qname, own_unknowns
                )
                if sub_any:
                    passed_any = True
                passed_params |= sub_params
            elif isinstance(step, MatchExpr):
                if step.cases and any(str(c.value).strip('"') == '_' for c in step.cases):
                    branch_cov = [
                        SemanticAnalyzer._path_input_coverage(c.path, boundary_qname, own_unknowns)
                        for c in step.cases
                    ]
                    if all(b[0] for b in branch_cov):
                        passed_any = True
                    if branch_cov:
                        passed_params |= set.intersection(*(b[1] for b in branch_cov))
            elif isinstance(step, MappingCall):
                sn = step.name
                cand = sn if '.' in sn else f"{boundary_qname}.{sn}"
                if cand in own_unknowns:
                    passed_any = True
                    unk_node = own_unknowns[cand]
                    if unk_node.params:
                        for arg in step.args:
                            if isinstance(arg, str) and not isinstance(arg, LiteralStr) and '.' not in arg:
                                passed_params.add(arg)
            elif isinstance(step, str) and not isinstance(step, LiteralStr):
                cand = step if '.' in step else f"{boundary_qname}.{step}"
                if cand in own_unknowns:
                    passed_any = True
        return (passed_any, passed_params)

    def _check_boundary_rules(self) -> None:
        if not self.boundary_shapes:
            return
        direct_writes: Dict[str, List[Tuple[str, int, int]]] = {}
        direct_calls: Dict[str, List[str]] = {}
        for mqname, entry in self.qualified_symbols.items():
            if entry.get('kind') != 'Mapping':
                continue
            m_node: MappingDef = entry['node']
            owner_c = entry.get('owner_container')
            m_scope: Dict[str, TypeExpr] = {
                p.name: self._normalize_type(p.type, owner_c) for p in m_node.params
            }
            for prop in m_node.properties:
                m_scope[prop.name] = self._normalize_type(prop.type, owner_c)
            writes: List[Tuple[str, int, int]] = []
            callees: List[str] = []
            for prop in m_node.properties:
                if prop.default is not None:
                    self._collect_expr_callees(prop.default, owner_c, mqname, callees, writes, m_scope)
            for inv in m_node.invariants:
                if inv.predicate is None:
                    self._collect_expr_callees(inv.left, owner_c, mqname, callees, writes, m_scope)
                    self._collect_expr_callees(inv.right, owner_c, mqname, callees, writes, m_scope)
            self._collect_path_effects(m_node.path, owner_c, mqname, writes, callees, m_scope)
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

        # Static Check 1: Observation Purity
        for mqname, entry in self.qualified_symbols.items():
            if entry.get('kind') == 'Mapping' and entry.get('is_observation'):
                hit = find_reachable_write(mqname)
                if hit is not None:
                    chain, (w_desc, w_line, w_col) = hit
                    raise SemanticError(
                        f"Purity Error in observation mapping '{mqname}' at {w_line}:{w_col}: "
                        f"Observation mapping cannot reach {w_desc} "
                        f"(call chain: {' -> '.join(chain)})"
                    )

        # Static Check 2: Intervention Input-Point Traversal (+ typed input value accounting)
        for b_qname in sorted(self.boundary_shapes):
            b_members = self.container_members.get(b_qname, {})
            own_unknowns: Dict[str, UnknownDecl] = {
                ent['qname']: ent['node']
                for ent in b_members.values()
                if ent.get('kind') == 'Unknown'
            }
            has_typed_inputs = any(bool(u.params) for u in own_unknowns.values())
            for ent in b_members.values():
                if ent.get('kind') != 'Mapping' or ent.get('is_observation'):
                    continue
                mqname = ent['qname']
                m_node: MappingDef = ent['node']
                hit = find_reachable_write(mqname)
                if hit is None:
                    continue
                passed_any, passed_params = self._path_input_coverage(m_node.path, b_qname, own_unknowns)
                if not passed_any:
                    chain, (w_desc, _, _) = hit
                    raise SemanticError(
                        f"Boundary Error in intervention mapping '{mqname}' at {m_node.line}:{m_node.column}: "
                        f"State-changing intervention (reaches {w_desc} via {' -> '.join(chain)}) "
                        f"must pass through an input point (declared unknown) of boundary shape '{b_qname}'"
                    )
                if has_typed_inputs and m_node.params:
                    missing = [p.name for p in m_node.params if p.name not in passed_params]
                    if missing:
                        raise SemanticError(
                            f"Boundary Error in intervention mapping '{mqname}' at {m_node.line}:{m_node.column}: "
                            f"Undeclared value inflow — parameter(s) {', '.join(missing)} of '{mqname}' "
                            f"must pass through a typed input point of boundary shape '{b_qname}'"
                        )

    def visit_list(self, nodes: List[ASTNode]):
        self._register_program(nodes)
        prev_flag = self._in_visit_list
        self._in_visit_list = True
        try:
            for node in nodes:
                self.visit(node)
        finally:
            self._in_visit_list = prev_flag
        self._check_boundary_rules()

    def _visit_container(self, node: ASTNode, label: str):
        qname = node.qualified_name or node.name
        print(f"[Check] Analyzing {label}: {node.name}")
        prev_space = self._current_space
        prev_mapping = self._current_mapping
        self._current_space = qname
        self._current_mapping = None
        try:
            for prop in node.properties:
                self.visit_PropertyDef(prop, space_name=qname, local_scope={})
            for inv in node.invariants:
                self.visit_InvariantDecl(inv, current_space=qname, local_scope={}, context_name=qname)
            container_euler_invs = [
                inv for inv in node.invariants if inv.predicate == 'preserves_euler_characteristic'
            ]
            for member in node.members:
                self.visit(member)
                if isinstance(member, MappingDef) and container_euler_invs:
                    m_scope = {
                        p.name: self._normalize_type(p.type, qname) for p in member.params
                    }
                    for inv in container_euler_invs:
                        self._check_euler_invariant(inv, member, m_scope, qname)
        finally:
            self._current_space = prev_space
            self._current_mapping = prev_mapping

    def visit_SpaceDef(self, node: SpaceDef):
        if node.name not in self._registered_spaces:
            self._register_program([node])
        self._visit_container(node, "Space")
        if not self._in_visit_list:
            self._check_boundary_rules()

    def visit_ShapeDef(self, node: ShapeDef):
        label = "Dynamic Shape" if node.is_dynamic else "Shape"
        self._visit_container(node, label)

    def visit_UnknownDecl(self, node: UnknownDecl):
        qname = node.qualified_name or (
            f"{self._current_space}.{node.name}" if self._current_space else node.name
        )
        seen_params: Set[str] = set()
        for param in node.params:
            if param.name in seen_params:
                raise SemanticError(
                    f"Name Collision in input point '{qname}' at {param.line}:{param.column}: "
                    f"Duplicate parameter '{param.name}'"
                )
            seen_params.add(param.name)
            if param.type.name not in SCALAR_TYPE_NAMES or param.type.params:
                raise SemanticError(
                    f"Boundary Error in input point '{qname}' at {param.line}:{param.column}: "
                    f"Input point parameter '{param.name}' must have a scalar type "
                    f"(Number, String, or Boolean), got '{param.type}'"
                )
        print(f"  [Unknown] {qname} (unresolved)")

    def visit_InvariantDecl(
        self,
        node: InvariantDecl,
        current_space: Optional[str] = None,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
        context_name: str = "invariant",
        current_mapping: Optional[str] = None,
    ):
        if node.predicate is None:
            self._validate_expr_refs(
                node.left, current_space, local_scope, context_name, node.line, node.column,
                current_mapping=current_mapping,
            )
            self._validate_expr_refs(
                node.right, current_space, local_scope, context_name, node.line, node.column,
                current_mapping=current_mapping,
            )
            return
        if node.predicate == 'preserves_euler_characteristic':
            if len(node.args) != 0:
                raise SemanticError(
                    f"Invariant Error at {node.line}:{node.column}: "
                    f"'preserves_euler_characteristic' takes no arguments, got {len(node.args)}"
                )
            return
        if node.predicate == 'monotonic':
            if not (1 <= len(node.args) <= 2):
                raise SemanticError(
                    f"Invariant Error at {node.line}:{node.column}: "
                    f"'monotonic' requires 1 or 2 arguments, got {len(node.args)}"
                )
            arg0 = node.args[0]
            if (not isinstance(arg0, str)
                    or isinstance(arg0, LiteralStr)
                    or not _QUALIFIED_IDENT_RE.fullmatch(arg0)):
                raise SemanticError(
                    f"Invariant Error at {node.line}:{node.column}: "
                    f"'monotonic' first argument must be an identifier, got {arg0!r}"
                )
            if len(node.args) == 2:
                arg1 = node.args[1]
                if not isinstance(arg1, str) or arg1 not in ('line', 'column', 'offset'):
                    raise SemanticError(
                        f"Invariant Error at {node.line}:{node.column}: "
                        f"'monotonic' field must be one of line/column/offset, got {arg1!r}"
                    )
            if current_space is not None or current_mapping is not None:
                self._resolve_name(
                    arg0, current_space, local_scope, context_name,
                    line=node.line, col=node.column, is_call=False,
                    current_mapping=current_mapping,
                )
            return
        raise SemanticError(
            f"Invariant Error at {node.line}:{node.column}: "
            f"Unknown invariant predicate '{node.predicate}'"
        )

    def visit_PropertyDef(
        self,
        node: PropertyDef,
        space_name: str,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
        current_mapping: Optional[str] = None,
    ):
        print(f"  [Property] {node.name}: {node.type}")
        self._validate_type_expr(node.type, space_name, self._current_space, local_scope)
        if node.default is not None:
            self._validate_expr_refs(
                node.default, self._current_space, local_scope, space_name, node.line, node.column,
                current_mapping=current_mapping, in_path=False,
            )
            self._verify_assignment(
                node.type, node.default, self._current_space,
                local_scope=local_scope, current_mapping=current_mapping,
            )

    def visit_MappingDef(self, node: MappingDef):
        current_container = self._current_space
        mqname = node.qualified_name or (
            f"{self._current_mapping}.{node.name}" if self._current_mapping
            else (f"{current_container}.{node.name}" if current_container else node.name)
        )
        path_str = ' -> '.join(self._step_to_str(s) for s in node.path)
        type_str = f": {node.source} -> {node.target}" if node.source else ""
        print(f"  [Mapping] {node.name}{type_str}: {path_str}")

        prev_mapping = self._current_mapping
        self._current_mapping = mqname
        try:
            for p in node.params:
                self._validate_type_expr(p.type, node.name, current_container)
            scope = {
                p.name: self._normalize_type(p.type, current_container)
                for p in node.params
            } if node.params else {}
            self._validate_type_expr(node.source, node.name, current_container, scope)
            self._validate_type_expr(node.target, node.name, current_container, scope)

            for prop in node.properties:
                self.visit_PropertyDef(
                    prop, space_name=node.name, local_scope=scope, current_mapping=mqname
                )
                scope[prop.name] = self._normalize_type(prop.type, current_container)
            for inv in node.invariants:
                self.visit_InvariantDecl(
                    inv, current_space=current_container, local_scope=scope,
                    context_name=node.name, current_mapping=mqname,
                )

            # Visit nested mappings with isolated container/local scope
            for sub_m in node.members:
                prev_space = self._current_space
                self._current_space = None
                try:
                    self.visit_MappingDef(sub_m)
                finally:
                    self._current_space = prev_space

            norm_src = self._normalize_type(node.source, current_container)
            norm_dst = self._normalize_type(node.target, current_container)
            local_prop_names = {prop.name for prop in node.properties}
            self.analyze_path(
                node.name, node.path, norm_src, norm_dst, scope,
                current_space=current_container, current_mapping=mqname,
                local_props=local_prop_names,
            )
            for inv in node.invariants:
                if inv.predicate == 'preserves_euler_characteristic':
                    self._check_euler_invariant(inv, node, scope, current_container)
        finally:
            self._current_mapping = prev_mapping

    def visit_LambdaMapping(
        self,
        node: LambdaMapping,
        current_space: Optional[str] = None,
        current_mapping: Optional[str] = None,
    ):
        print(f"    [Lambda] Analyzing anonymous mapping...")
        for p in node.params:
            self._validate_type_expr(p.type, "anonymous", current_space)
        # No scope-chain copy from enclosing mapping; only lambda's own params
        scope = {p.name: self._normalize_type(p.type, current_space) for p in node.params}
        self.analyze_path(
            "anonymous", node.path, None, None, scope,
            current_space=current_space, current_mapping=current_mapping,
        )

    def visit_MatchExpr(
        self,
        node: MatchExpr,
        current_space: Optional[str] = None,
        scope: Optional[Dict[str, TypeExpr]] = None,
        current_mapping: Optional[str] = None,
    ):
        print(f"    [Match] Analyzing branching logic on '{node.target}'...")
        self._resolve_name(
            node.target, current_space, scope, f"match({node.target})",
            line=node.line, col=node.column, is_call=False,
            current_mapping=current_mapping,
        )
        for case in node.cases:
            self.analyze_path(
                f"case {case.value}", case.path, None, None, scope,
                current_space=current_space, current_mapping=current_mapping,
            )

    def _step_to_str(self, step):
        if isinstance(step, MappingCall):
            return step.name
        if isinstance(step, (BinaryExpr, ComparisonExpr, UnaryExpr)):
            return _format_value_or_call(step)
        if isinstance(step, PropertyUpdate):
            return f"{step.target} := {self._step_to_str(step.value)}"
        if isinstance(step, LambdaMapping):
            return "(lambda)"
        if isinstance(step, MatchExpr):
            return f"match({_format_value_or_call(step.target)})"
        return str(step)

    def _resolve_type_properties(self, type_expr: TypeExpr, scope: Dict[str, TypeExpr] = None) -> Dict[str, Any]:
        if not type_expr:
            return {}
        if scope and type_expr.name in scope:
            return self._resolve_type_properties(scope[type_expr.name], scope)
        if type_expr.name == '*':
            lp = self._resolve_type_properties(type_expr.params[0], scope)
            rp = self._resolve_type_properties(type_expr.params[1], scope)
            props = {}
            if lp.get('dimension') is not None and rp.get('dimension') is not None:
                props['dimension'] = lp['dimension'] + rp['dimension']
            if lp.get('euler_characteristic') is not None and rp.get('euler_characteristic') is not None:
                props['euler_characteristic'] = lp['euler_characteristic'] * rp['euler_characteristic']
            if lp.get('is_orientable') is not None and rp.get('is_orientable') is not None:
                props['is_orientable'] = lp['is_orientable'] and rp['is_orientable']
            lfg, rfg = lp.get('fundamental_group'), rp.get('fundamental_group')
            if lfg and rfg:
                if lfg == '0':
                    props['fundamental_group'] = rfg
                elif rfg == '0':
                    props['fundamental_group'] = lfg
                else:
                    props['fundamental_group'] = f"{lfg} x {rfg}"
            return props
        if type_expr.name in self.stdlib_symbols:
            return self.stdlib_symbols[type_expr.name].get('properties', {})
        if type_expr.name in self.qualified_symbols:
            return self.qualified_symbols[type_expr.name].get('properties', {})
        return {}

    def _is_equivalent(self, t1: TypeExpr, t2: TypeExpr, scope: Dict[str, TypeExpr]) -> bool:
        if t1 is None and t2 is None:
            return True
        if t1 is None or t2 is None:
            return False
        lhs = scope[t1.name] if t1.name in scope else t1
        rhs = scope[t2.name] if t2.name in scope else t2
        if lhs.name != rhs.name:
            return False
        if (lhs.params is None) != (rhs.params is None):
            return False
        if lhs.params:
            if len(lhs.params) != len(rhs.params):
                return False
            for p1, p2 in zip(lhs.params, rhs.params):
                if not self._is_equivalent(p1, p2, scope):
                    return False
        return True

    def _infer_type(
        self,
        val: Any,
        scope: Dict[str, TypeExpr],
        current_space: Optional[str] = None,
        current_mapping: Optional[str] = None,
        predicate_species: Optional[str] = None,
    ) -> TypeExpr:
        if isinstance(val, ComparisonExpr):
            return TypeExpr("Boolean", [])
        if isinstance(val, (BinaryExpr, UnaryExpr)):
            return TypeExpr("Number", [])
        if isinstance(val, MappingCall):
            if val.name == 'pair' and len(val.args) == 2:
                return TypeExpr(
                    '*',
                    [
                        self._infer_type(val.args[0], scope, current_space, current_mapping, predicate_species),
                        self._infer_type(val.args[1], scope, current_space, current_mapping, predicate_species),
                    ],
                )
            if val.name in ('fst', 'snd') and len(val.args) == 1:
                inner = self._infer_type(val.args[0], scope, current_space, current_mapping, predicate_species)
                if inner and inner.name == '*' and inner.params and len(inner.params) == 2:
                    return inner.params[0] if val.name == 'fst' else inner.params[1]
                return TypeExpr("Unknown", [])
            if val.name == 'spawn' and len(val.args) >= 1 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if '.' in arg0 and arg0 in self.dynamic_shapes:
                    return TypeExpr('Ref', [TypeExpr(arg0, [])])
                if '.' not in arg0 and current_space:
                    ent = self.container_members.get(current_space, {}).get(arg0)
                    if ent and ent.get('kind') == 'Species':
                        return TypeExpr('Ref', [TypeExpr(ent['qname'], [])])
                return TypeExpr('Unknown', [])
            if val.name == 'select_one' and len(val.args) == 2 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if '.' in arg0 and arg0 in self.dynamic_shapes:
                    return TypeExpr('Ref', [TypeExpr(arg0, [])])
                if '.' not in arg0 and current_space:
                    ent = self.container_members.get(current_space, {}).get(arg0)
                    if ent and ent.get('kind') == 'Species':
                        return TypeExpr('Ref', [TypeExpr(ent['qname'], [])])
                return TypeExpr('Unknown', [])
            if val.name == 'instances_of' and len(val.args) == 1 and isinstance(val.args[0], str) and not isinstance(val.args[0], LiteralStr):
                arg0 = val.args[0]
                if '.' in arg0 and arg0 in self.dynamic_shapes:
                    return TypeExpr('List', [TypeExpr('Ref', [TypeExpr(arg0, [])])])
                if '.' not in arg0 and current_space:
                    ent = self.container_members.get(current_space, {}).get(arg0)
                    if ent and ent.get('kind') == 'Species':
                        return TypeExpr('List', [TypeExpr('Ref', [TypeExpr(ent['qname'], [])])])
                return TypeExpr('Unknown', [])
            if val.name == 'count_of' and 1 <= len(val.args) <= 2:
                return TypeExpr('Number', [])
            if val.name in ('despawn', 'for_each'):
                return TypeExpr('Unknown', [])
            res = self._resolve_name(
                val.name, current_space, scope, val.name,
                line=val.line, col=val.column, is_call=True,
                current_mapping=current_mapping, predicate_species=predicate_species,
            )
            target = None
            if res['kind'] == 'Mapping':
                target = res.get('target')
            elif res['kind'] == 'Stdlib':
                target = res['info'].get('target')
            if isinstance(target, str):
                if '*' in target:
                    return TypeExpr('*', [TypeExpr(p.strip(), []) for p in target.split('*')])
                return TypeExpr(target, [])
            return target if isinstance(target, TypeExpr) else TypeExpr("Unknown", [])
        if isinstance(val, str):
            if isinstance(val, StringLitStr):
                return TypeExpr("String", [])
            if isinstance(val, NumberLitStr):
                return TypeExpr("Number", [])
            if isinstance(val, LiteralStr):
                try:
                    float(val)
                    return TypeExpr("Number", [])
                except ValueError:
                    return TypeExpr("String", [])
            if val in ('true', 'false'):
                return TypeExpr("Boolean", [])
            if '.' not in val and predicate_species is not None:
                sp_mem = self.container_members.get(predicate_species, {}).get(val)
                if sp_mem is not None and sp_mem.get('kind') == 'Property':
                    return self._normalize_type(sp_mem['prop_type'], predicate_species)
            if '.' in val and val in self.qualified_symbols:
                entry = self.qualified_symbols[val]
                if entry.get('kind') == 'Unknown':
                    # A value coming from a declared unknown carries no
                    # statically determinable type (Axiom 8).
                    return TypeExpr("Unknown", [])
                if entry.get('kind') == 'Property' and entry.get('owner') == current_space:
                    return self._normalize_type(entry['prop_type'], current_space)
            if val in scope:
                return scope[val]
            if current_space and val in self.container_members.get(current_space, {}):
                mem = self.container_members[current_space][val]
                if mem['kind'] == 'Property':
                    return self._normalize_type(mem['prop_type'], current_space)
                if mem['kind'] == 'Unknown':
                    return TypeExpr("Unknown", [])
                if mem['kind'] == 'Shape':
                    return TypeExpr(mem['qname'], [])
                return TypeExpr(val, [])
            if val in self.spaces or val in self.shapes or val in self.stdlib_symbols:
                return TypeExpr(val, [])
            try:
                float(val)
                return TypeExpr("Number", [])
            except ValueError:
                return TypeExpr("String", [])
        return TypeExpr("Unknown", [])

    def _check_property_update(
        self,
        step: PropertyUpdate,
        current_space: Optional[str],
        scope: Dict[str, TypeExpr],
        local_props: Set[str],
        context_name: str,
        current_mapping: Optional[str] = None,
    ):
        target = step.target
        line, col = step.line, step.column
        caller_desc = current_space or current_mapping or context_name
        target_type: Optional[TypeExpr] = None

        if '.' in target:
            entry = self.qualified_symbols.get(target)
            if entry is None:
                recv_name, mem_name = target.rsplit('.', 1)
                recv_info = self._resolve_ref_receiver(
                    recv_name, current_space, scope, context_name, line, col, current_mapping
                )
                if recv_info is not None:
                    _, recv_type = recv_info
                    if (
                        recv_type is not None
                        and recv_type.name == 'Ref'
                        and recv_type.params
                        and recv_type.params[0].name in self.dynamic_shapes
                    ):
                        sp_q = recv_type.params[0].name
                        raise SemanticError(
                            f"Access Error in '{context_name}' at {line}:{col}: "
                            f"Cannot write property '{mem_name}' of dynamic shape '{sp_q}' "
                            f"through reference '{recv_name}'; properties can only be modified by direct mappings of their owning container"
                        )
                raise SemanticError(
                    f"Name Error in '{context_name}' at {line}:{col}: "
                    f"Unresolved qualified name '{target}'"
                )
            kind = entry.get('kind')
            if kind == 'Property':
                if entry.get('owner') != current_space:
                    raise SemanticError(
                        f"Access Error in '{context_name}' at {line}:{col}: "
                        f"Cannot write property '{target}' from '{caller_desc}'; "
                        f"properties can only be modified by direct mappings of their owning container"
                    )
                target_type = self._normalize_type(entry['prop_type'], current_space)
            else:
                raise SemanticError(
                    f"Write Error in '{context_name}' at {line}:{col}: "
                    f"Cannot assign to {kind.lower()} '{target}'; "
                    f"update target must be a property of the owning container"
                )
        elif target in BUILTIN_VALUE_NAMES:
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot assign to builtin '{target}'; "
                f"update target must be a property of the owning container"
            )
        elif scope and target in scope:
            if target in local_props:
                raise SemanticError(
                    f"Write Error in '{context_name}' at {line}:{col}: "
                    f"Cannot modify local property '{target}'; "
                    f"mapping local properties are temporary bindings and immutable"
                )
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot modify parameter '{target}'; "
                f"only owning container properties can be updated"
            )
        elif current_mapping and target in self.mapping_inner_members.get(current_mapping, {}):
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot assign to nested mapping '{target}'; "
                f"update target must be a property of the owning container"
            )
        elif current_space and target in self.container_members.get(current_space, {}):
            entry = self.container_members[current_space][target]
            if entry.get('kind') == 'Property':
                target_type = self._normalize_type(entry['prop_type'], current_space)
            else:
                raise SemanticError(
                    f"Write Error in '{context_name}' at {line}:{col}: "
                    f"Cannot assign to {entry['kind'].lower()} '{target}'; "
                    f"update target must be a property of the owning container"
                )
        elif target in self.spaces:
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot assign to space '{target}'; "
                f"update target must be a property of the owning container"
            )
        elif target in self.stdlib_symbols:
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot assign to stdlib symbol '{target}'; "
                f"update target must be a property of the owning container"
            )
        elif self.all_member_owners.get(target):
            owner_qname, owner_kind = self.all_member_owners[target][0]
            if owner_kind == 'Property':
                raise SemanticError(
                    f"Access Error in '{context_name}' at {line}:{col}: "
                    f"Cannot write external property '{target}' (defined in '{owner_qname}') "
                    f"from '{caller_desc}'"
                )
            raise SemanticError(
                f"Write Error in '{context_name}' at {line}:{col}: "
                f"Cannot write external {owner_kind.lower()} '{target}' (defined in '{owner_qname}') "
                f"from '{caller_desc}'"
            )
        else:
            raise SemanticError(
                f"Name Error in '{context_name}' at {line}:{col}: "
                f"Undeclared undefined name '{target}' "
                f"(declare with 'unknown {target}' if intentionally unknown)"
            )

        self._validate_expr_refs(
            step.value, current_space, scope, context_name,
            line=line, col=col, current_mapping=current_mapping, in_path=True,
        )

        if target_type is not None:
            self._check_value_compat(
                step.value, target_type, scope, current_space, current_mapping,
                context_name, line, col, label=f"property '{target}'",
            )

    def analyze_path(
        self,
        context_name: str,
        path: List[Any],
        expected_src: Optional[TypeExpr],
        expected_dst: Optional[TypeExpr],
        scope: Dict[str, TypeExpr] = None,
        current_space: Optional[str] = None,
        current_mapping: Optional[str] = None,
        local_props: Optional[Set[str]] = None,
    ):
        if scope is None:
            scope = {}
        if local_props is None:
            local_props = set()
        if not path:
            raise SemanticError(f"Path in '{context_name}' must have at least one step.")
        cursor_type = expected_src
        for step in path:
            if isinstance(step, PropertyUpdate):
                self._check_property_update(
                    step, current_space, scope, local_props, context_name,
                    current_mapping=current_mapping,
                )
                # Property update preserves cursor_type unchanged
                continue

            if isinstance(step, ComparisonExpr):
                self._validate_expr_refs(
                    step, current_space, scope, context_name,
                    line=step.line, col=step.column,
                    current_mapping=current_mapping, in_path=False,
                )
                cursor_type = TypeExpr("Boolean", [])
                continue

            if isinstance(step, (BinaryExpr, UnaryExpr)):
                self._validate_expr_refs(
                    step, current_space, scope, context_name,
                    line=step.line, col=step.column,
                    current_mapping=current_mapping, in_path=False,
                )
                cursor_type = TypeExpr("Number", [])
                continue

            if isinstance(step, NumberLitStr):
                cursor_type = TypeExpr("Number", [])
                continue

            if isinstance(step, (LambdaMapping, MatchExpr)):
                if isinstance(step, LambdaMapping):
                    self.visit_LambdaMapping(
                        step, current_space=current_space, current_mapping=current_mapping
                    )
                elif isinstance(step, MatchExpr):
                    print(f"    [Match] Analyzing branching logic on '{_format_value_or_call(step.target)}'...")
                    if isinstance(step.target, ComparisonExpr):
                        self._validate_expr_refs(
                            step.target, current_space, scope, context_name,
                            line=step.target.line or step.line, col=step.target.column or step.column,
                            current_mapping=current_mapping, in_path=False,
                        )
                    else:
                        t_line = getattr(step.target, 'line', 0) or step.line
                        t_col = getattr(step.target, 'column', 0) or step.column
                        mres = self._resolve_name(
                            step.target, current_space, scope, context_name,
                            line=t_line, col=t_col, is_call=False,
                            current_mapping=current_mapping,
                        )
                        if mres.get('kind') == 'Unknown':
                            self._record_unknown_usage(
                                mres['qname'], step.target, current_space, current_mapping,
                                context_name, t_line, t_col,
                            )
                    for case in step.cases:
                        self.analyze_path(
                            f"case {case.value}", case.path, cursor_type, None, scope,
                            current_space=current_space, current_mapping=current_mapping,
                            local_props=local_props,
                        )
                cursor_type = None
                continue

            is_call = isinstance(step, MappingCall)
            step_name = step.name if is_call else step
            step_line = step.line if is_call else getattr(step, 'line', 0)
            step_col = step.column if is_call else getattr(step, 'column', 0)

            if is_call and step_name in DYNAMIC_OP_NAMES:
                dyn_res = self._check_dynamic_op_call(
                    step, current_space, scope, context_name,
                    current_mapping=current_mapping, in_path=True,
                )
                if dyn_res['kind'] in ('DynamicSpawn', 'DynamicCount', 'DynamicInstances', 'DynamicSelectOne'):
                    cursor_type = dyn_res['type']
                # DynamicDespawn and DynamicForEach preserve cursor_type unchanged
                continue

            if step_name in ('fst', 'snd'):
                if is_call:
                    for arg in step.args:
                        self._validate_expr_refs(
                            arg, current_space, scope, context_name, step_line, step_col,
                            current_mapping=current_mapping, in_path=True,
                        )
                rc = scope[cursor_type.name] if cursor_type and cursor_type.name in scope else cursor_type
                if not rc or rc.name != '*':
                    raise SemanticError(
                        f"Projection Error in '{context_name}': '{step_name}' requires a Product Type source, got {cursor_type}"
                    )
                cursor_type = rc.params[0] if step_name == 'fst' else rc.params[1]
                continue

            if step_name == 'pair':
                if is_call:
                    for arg in step.args:
                        self._validate_expr_refs(
                            arg, current_space, scope, context_name, step_line, step_col,
                            current_mapping=current_mapping, in_path=True,
                        )
                if is_call and len(step.args) == 2:
                    cursor_type = TypeExpr(
                        '*',
                        [
                            self._infer_type(step.args[0], scope, current_space, current_mapping),
                            self._infer_type(step.args[1], scope, current_space, current_mapping),
                        ],
                    )
                    continue
                raise SemanticError(f"Pair Error in '{context_name}': 'pair' requires 2 arguments")

            resolved = self._resolve_name(
                step_name, current_space, scope, context_name,
                line=step_line, col=step_col, is_call=is_call,
                current_mapping=current_mapping,
            )

            if resolved['kind'] == 'Unknown':
                self._record_unknown_usage(
                    resolved['qname'], step_name, current_space, current_mapping,
                    context_name, step_line, step_col,
                )
                self._check_unknown_usage(
                    resolved, is_call, step.args if is_call else [],
                    scope, current_space, current_mapping,
                    context_name, step_line, step_col,
                )
                # Axiom 8: declared unknown preserves cursor_type unchanged
                continue

            if is_call:
                for arg in step.args:
                    self._validate_expr_refs(
                        arg, current_space, scope, context_name, step_line, step_col,
                        current_mapping=current_mapping, in_path=True,
                    )

            if is_call and resolved.get('kind') == 'Mapping':
                self._check_call_arguments(
                    resolved, step.args, scope, current_space, current_mapping,
                    context_name, step_line, step_col,
                    strict_arity=bool(resolved.get('via_ref')),
                )

            ss = None
            st = None
            is_type_step = False
            type_step_name = step_name
            if resolved['kind'] == 'Mapping':
                ss, st = resolved.get('source'), resolved.get('target')
            elif resolved['kind'] == 'Space':
                is_type_step = True
                type_step_name = resolved.get('qname', step_name)
            elif resolved['kind'] == 'Shape':
                is_type_step = True
                type_step_name = resolved.get('qname', step_name)
            elif resolved['kind'] == 'Stdlib':
                info = resolved['info']
                ss, st = info.get('source'), info.get('target')
                if info.get('type') in ('Space', 'Manifold') or info.get('class') in ('Shape', 'Manifold'):
                    is_type_step = True

            if isinstance(ss, str):
                ss = TypeExpr('*', [TypeExpr(p.strip(), []) for p in ss.split('*')]) if '*' in ss else TypeExpr(ss, [])
            if isinstance(st, str):
                st = TypeExpr('*', [TypeExpr(p.strip(), []) for p in st.split('*')]) if '*' in st else TypeExpr(st, [])

            if is_type_step:
                step_type = TypeExpr(type_step_name, [])
                if cursor_type and not self._is_equivalent(cursor_type, step_type, scope):
                    cp = self._resolve_type_properties(cursor_type, scope)
                    np_ = self._resolve_type_properties(step_type, scope)
                    ce, ne = cp.get('euler_characteristic'), np_.get('euler_characteristic')
                    if ce is not None and ne is not None and ce != ne:
                        raise SemanticError(
                            f"Topological Violation in '{context_name}': {cursor_type}(X={ce}) -> {step_name}(X={ne})"
                        )
                cursor_type = step_type
                continue

            if ss and cursor_type and not self._is_equivalent(cursor_type, ss, scope) and step_name != 'init':
                raise SemanticError(
                    f"Composition Error in '{context_name}': Step '{step_name}' expects source {ss}, but previous output was {cursor_type}"
                )
            if st:
                cursor_type = st
            elif step_name == 'init':
                if expected_src and expected_dst:
                    sp = self._resolve_type_properties(expected_src, scope)
                    dp = self._resolve_type_properties(expected_dst, scope)
                    se, de = sp.get('euler_characteristic'), dp.get('euler_characteristic')
                    if se is not None and de is not None and se != de:
                        raise SemanticError(
                            f"Topological Violation in '{context_name}': {expected_src}(X={se}) -> {expected_dst}(X={de})"
                        )
                    so, do = sp.get('is_orientable'), dp.get('is_orientable')
                    if so is not None and do is not None and so != do:
                        raise SemanticError(
                            f"Orientation Violation in '{context_name}': {expected_src}(Orientable={so}) -> {expected_dst}(Orientable={do})"
                        )
                    sf, df = sp.get('fundamental_group'), dp.get('fundamental_group')
                    if sf and df and sf != df:
                        raise SemanticError(
                            f"Homotopy Violation in '{context_name}': {expected_src}(pi1={sf}) -> {expected_dst}(pi1={df})"
                        )
                cursor_type = expected_dst

        if (expected_dst and cursor_type
                and not self._is_equivalent(cursor_type, expected_dst, scope)
                and not any(isinstance(s, str) and not isinstance(s, LiteralStr) and s == 'init' for s in path)):
            raise SemanticError(
                f"Morphism Error in '{context_name}': Expected final target {expected_dst}, but path ends with {cursor_type}"
            )

        for step in path:
            if isinstance(step, (LambdaMapping, MatchExpr, PropertyUpdate, BinaryExpr, ComparisonExpr, UnaryExpr)):
                continue
            sn = step.name if isinstance(step, MappingCall) else step
            if sn in self.stdlib_symbols and self.stdlib_symbols[sn].get('effect') == 'Collapse_Wavefunction':
                print(f"      [WARNING] Step '{sn}' causes Wavefunction Collapse.")

    def _verify_assignment(
        self,
        target_type: TypeExpr,
        value: Any,
        current_container: Optional[str] = None,
        local_scope: Optional[Dict[str, TypeExpr]] = None,
        current_mapping: Optional[str] = None,
    ):
        tn = target_type.name
        scope = local_scope or {}
        if tn == 'Boolean':
            if isinstance(value, LiteralStr):
                raise SemanticError(f"Type Mismatch: Expected Boolean, got '{value}'")
            vt = self._infer_type(value, scope, current_container, current_mapping)
            if vt.name != 'Unknown' and not self._is_equivalent(vt, target_type, scope):
                raise SemanticError(f"Type Mismatch: Expected Boolean, got {vt}")
            return
        if tn == 'Number':
            if isinstance(value, (MappingCall, BinaryExpr, ComparisonExpr, UnaryExpr)):
                vt = self._infer_type(value, scope, current_container, current_mapping)
                if vt.name not in ('Number', 'Unknown'):
                    raise SemanticError(f"Type Mismatch: Expected Number, got {vt}")
                return
            if isinstance(value, str) and not isinstance(value, LiteralStr):
                vt = self._infer_type(value, scope, current_container, current_mapping)
                if vt.name not in ('Number', 'Unknown'):
                    raise SemanticError(f"Type Mismatch: Expected Number, got {vt}")
                return
            try:
                float(value)
            except (ValueError, TypeError):
                raise SemanticError(f"Type Mismatch: Expected Number, got '{value}'")
            return
        if tn in ('String', '*'):
            return
        if tn in ('Ref', 'List'):
            norm_t = self._normalize_type(target_type, current_container)
            if isinstance(value, LiteralStr):
                raise SemanticError(f"Type Mismatch: Expected {norm_t}, got '{value}'")
            vt = self._infer_type(value, scope, current_container, current_mapping)
            if not self._is_equivalent(vt, norm_t, scope):
                raise SemanticError(f"Type Mismatch: Expected {norm_t}, got {vt}")
            return
        is_local_shape = (
            current_container is not None
            and tn in self.container_members.get(current_container, {})
            and self.container_members[current_container][tn].get('kind') == 'Shape'
        )
        if tn in self.spaces or tn in self.shapes or tn in self.stdlib_symbols or is_local_shape:
            print(f"    [TypeCheck] Verified existence of type '{tn}' in Symbol Table.")
            return
        if tn in ('Topology', 'Quantum'):
            return
        raise SemanticError(f"Unknown Type: '{tn}'.")


# --- Quantum Simulator ---

class QuantumState:
    def __init__(self, alpha: complex = 1.0, beta: complex = 0.0):
        self.alpha, self.beta, self.last_result = alpha, beta, None

    def measure(self) -> str:
        self.last_result = '0' if random.random() < abs(self.alpha)**2 else '1'
        if self.last_result == '0':
            self.alpha, self.beta = 1.0, 0.0
        else:
            self.alpha, self.beta = 0.0, 1.0
        return self.last_result

    def __repr__(self):
        return self.last_result if self.last_result else f"{self.alpha:.2f}|0> + {self.beta:.2f}|1>"

    def __str__(self):
        return self.__repr__()


# --- Interpreter ---

@dataclass
class Pair:
    left: Any
    right: Any

    def __repr__(self):
        return f"({_format_value(self.left)}, {_format_value(self.right)})"


@dataclass(frozen=True)
class InstanceRef:
    """First-class reference value pointing to a dynamically spawned species instance."""
    qname: str
    species_qname: str
    parent_qname: str
    seq: int

    def __repr__(self):
        return f"Ref({self.qname})"

    def __str__(self):
        return f"Ref({self.qname})"


class Interpreter:
    def __init__(self, symbol_table: Dict[str, Any]):
        self.symbol_table = symbol_table
        self.stdlib_symbols = {
            k: v for k, v in symbol_table.items()
            if isinstance(v, dict) and v.get('type') == 'ExternalEntity'
        }
        self.runtime_state: Dict[str, Dict[str, Any]] = {}
        # Mappings indexed strictly by qualified name ("World.Dungeon.enter", etc.)
        self.mappings: Dict[str, MappingDef] = {}
        self.mapping_owners: Dict[str, Optional[str]] = {}
        self.boundary_shapes: Set[str] = set()
        self.unknowns: Set[str] = set()
        # Dynamic generation extension state
        self.dynamic_shapes: Dict[str, ShapeDef] = {}
        self.dynamic_shape_parents: Dict[str, str] = {}
        self.species_counters: Dict[str, int] = {}
        self.live_instances: Dict[str, List[str]] = {}
        self.instance_refs: Dict[str, InstanceRef] = {}
        self.instance_species: Dict[str, str] = {}
        self.despawned_instances: Set[str] = set()
        self.max_depth = 10
        # Current owning data container, current species (when inside an instance),
        # current mapping, & local frame ONLY
        self.current_space: Optional[str] = None
        self.current_species: Optional[str] = None
        self.current_mapping: Optional[str] = None
        self.current_locals: Dict[str, Any] = {}
        self._predicate_props: Optional[Dict[str, Any]] = None
        self._monotonic_prev: Dict[int, float] = {}

    @staticmethod
    def _try_float(val: Any) -> Optional[float]:
        if isinstance(val, bool):
            return None
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str):
            try:
                return float(val)
            except ValueError:
                return None
        return None

    def _check_invariant(self, inv: InvariantDecl):
        if inv.predicate == 'preserves_euler_characteristic':
            return
        if inv.predicate == 'monotonic':
            target_name = inv.args[0]
            val = self._resolve_var(target_name)
            if val is None:
                raise RuntimeError(
                    f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column} "
                    f"(evaluation error: unresolved variable '{target_name}')"
                )
            if len(inv.args) == 2:
                field_name = inv.args[1]
                if not isinstance(val, dict) or field_name not in val:
                    raise RuntimeError(
                        f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column} "
                        f"(evaluation error: missing field '{field_name}' on '{target_name}')"
                    )
                val = val[field_name]
            cur = self._try_float(val)
            if cur is None or math.isnan(cur):
                raise RuntimeError(
                    f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column} "
                    f"(evaluation error: non-numeric value {val!r})"
                )
            key = id(inv)
            if key not in self._monotonic_prev:
                self._monotonic_prev[key] = cur
                return
            prev = self._monotonic_prev[key]
            self._monotonic_prev[key] = cur
            if cur < prev:
                raise RuntimeError(
                    f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column} "
                    f"({cur} < {prev})"
                )
            return
        if inv.predicate is None:
            lv = self._evaluate_arg(inv.left)
            rv = self._evaluate_arg(inv.right)
            lf = self._try_float(lv)
            rf = self._try_float(rv)
            if lf is not None and rf is not None:
                if inv.op == '<':
                    ok = (lf < rf)
                elif inv.op == '>':
                    ok = (lf > rf)
                elif inv.op == '=':
                    ok = (lf == rf)
                elif inv.op == '<=':
                    ok = (lf <= rf)
                elif inv.op == '>=':
                    ok = (lf >= rf)
                elif inv.op == '!=':
                    ok = (lf != rf)
                else:
                    ok = False
                if not ok:
                    raise RuntimeError(
                        f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column}"
                    )
                return
            if inv.op in ('=', '!='):
                lv_cmp = str(lv) if isinstance(lv, QuantumState) else lv
                rv_cmp = str(rv) if isinstance(rv, QuantumState) else rv
                if (lv_cmp != rv_cmp) if inv.op == '=' else (lv_cmp == rv_cmp):
                    raise RuntimeError(
                        f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column}"
                    )
                return
            raise RuntimeError(
                f"[Invariant] Violation: {inv.text} at {inv.line}:{inv.column} "
                f"(evaluation error: non-numeric operand for '{inv.op}')"
            )

    def _check_invariants(self, invariants: List[InvariantDecl], skip_local_monotonic: Optional[set] = None):
        for inv in invariants:
            if (skip_local_monotonic is not None
                    and inv.predicate == 'monotonic'
                    and inv.args
                    and inv.args[0] in skip_local_monotonic):
                continue
            self._check_invariant(inv)

    def _find_entry_qname(self, entry_point: str) -> Optional[str]:
        if entry_point in self.mappings:
            return entry_point
        # Prefer direct mapping of a top-level space (e.g. "World.main") over shape/nested mappings
        top_matches = [
            qn for qn, m in self.mappings.items()
            if m.name == entry_point and qn.count('.') == 1
        ]
        if top_matches:
            return top_matches[-1]
        matches = [qn for qn, m in self.mappings.items() if m.name == entry_point]
        if matches:
            return matches[-1]
        return None

    def _register_mapping_tree(self, m: MappingDef, qname: str, owner_container: Optional[str]):
        self.mappings[qname] = m
        self.mapping_owners[qname] = owner_container
        for sub in m.members:
            sub_qname = sub.qualified_name or f"{qname}.{sub.name}"
            self._register_mapping_tree(sub, sub_qname, owner_container=None)

    def _register_container_mappings(self, node: ASTNode, qname: str):
        if isinstance(node, ShapeDef) and node.is_boundary:
            self.boundary_shapes.add(qname)
        for member in node.members:
            if isinstance(member, MappingDef):
                mqname = member.qualified_name or f"{qname}.{member.name}"
                self._register_mapping_tree(member, mqname, owner_container=qname)
            elif isinstance(member, ShapeDef):
                sh_qname = member.qualified_name or f"{qname}.{member.name}"
                if member.is_dynamic:
                    self.dynamic_shapes[sh_qname] = member
                    self.dynamic_shape_parents[sh_qname] = qname
                    self.species_counters[sh_qname] = 0
                    self.live_instances[sh_qname] = []
                self._register_container_mappings(member, sh_qname)
            elif isinstance(member, UnknownDecl):
                uqname = member.qualified_name or f"{qname}.{member.name}"
                self.unknowns.add(uqname)

    def _check_entry_point_allowed(self, qname: str) -> None:
        """Runtime/CLI environment rule: when boundary shapes exist, entry is restricted to their direct mappings."""
        if not self.boundary_shapes:
            return
        owner = self.mapping_owners.get(qname)
        if owner not in self.boundary_shapes:
            b_list = ", ".join(sorted(self.boundary_shapes))
            raise RuntimeError(
                f"[Entry] Entry Point Error: Program declares boundary shape(s) ({b_list}); "
                f"entry point '{qname}' is not a direct mapping of a boundary shape"
            )

    def _is_declared_unknown(self, name: Any) -> bool:
        if isinstance(name, LiteralStr) or not isinstance(name, str):
            return False
        if '.' in name:
            return name in self.unknowns
        if self.current_species is not None:
            return f"{self.current_species}.{name}" in self.unknowns
        if self.current_space is not None:
            return f"{self.current_space}.{name}" in self.unknowns
        return False

    def run(self, ast: List[ASTNode], entry_point: str = 'main', require_entry: bool = False):
        print("\n--- 4. Execution (Runtime) ---")
        for node in ast:
            if isinstance(node, SpaceDef):
                self._register_container_mappings(node, node.qualified_name or node.name)
        for node in ast:
            self.execute(node)
        entry_qname = self._find_entry_qname(entry_point)
        if entry_qname is not None:
            self._check_entry_point_allowed(entry_qname)
            entry_display = self.mappings[entry_qname].name
            print(f"\n[Entry] Calling '{entry_display}'...")
            return self.execute_MappingDef(entry_qname)
        if require_entry:
            raise RuntimeError(
                f"[Entry] Entry Point Error: Entry mapping '{entry_point}' not found"
            )
        return None

    def execute(self, node: ASTNode):
        m = getattr(self, f'execute_{type(node).__name__}', lambda n: None)
        return m(node)

    def _resolve_var(self, name: str):
        if isinstance(name, LiteralStr) or not isinstance(name, str):
            return None
        if '.' in name:
            # Qualified property name: only accessible within its owning space or dynamic instance
            if self.current_space is not None:
                prefixes = [f"{self.current_space}."]
                if self.current_species is not None:
                    prefixes.append(f"{self.current_species}.")
                for prefix in prefixes:
                    if name.startswith(prefix):
                        local_prop = name[len(prefix):]
                        if '.' not in local_prop:
                            props = self.runtime_state.get(self.current_space, {}).get('properties', {})
                            if local_prop in props:
                                return props[local_prop]
            return None
        # Predicate candidate property overlay (used during select_one / count_of predicate eval)
        if self._predicate_props is not None and name in self._predicate_props:
            return self._predicate_props[name]
        # Local frame ONLY (no scope-chain walk into callers)
        if name in self.current_locals:
            return self.current_locals[name]
        # Owning space properties ONLY (no cross-space walk)
        if self.current_space is not None:
            props = self.runtime_state.get(self.current_space, {}).get('properties', {})
            if name in props:
                return props[name]
        return None

    def _resolve_mapping_qname(self, name: str) -> Optional[str]:
        if isinstance(name, LiteralStr) or not isinstance(name, str):
            return None
        if '.' in name:
            return name if name in self.mappings else None
        if self.current_mapping is not None:
            sub_qname = f"{self.current_mapping}.{name}"
            if sub_qname in self.mappings:
                return sub_qname
        if self.current_species is not None:
            sp_qname = f"{self.current_species}.{name}"
            if sp_qname in self.mappings:
                return sp_qname
        if self.current_space is not None:
            qname = f"{self.current_space}.{name}"
            if qname in self.mappings:
                return qname
        return None

    def _resolve_dynamic_species(self, species_arg: Any, op_name: str) -> str:
        if not isinstance(species_arg, str) or isinstance(species_arg, LiteralStr):
            raise RuntimeError(f"[Dynamic] {op_name} Error: expected dynamic shape name, got {species_arg!r}")
        if '.' in species_arg:
            sp_qname = species_arg
        elif self.current_space is not None:
            sp_qname = f"{self.current_space}.{species_arg}"
        else:
            sp_qname = species_arg
        if sp_qname not in self.dynamic_shapes:
            raise RuntimeError(f"[Dynamic] {op_name} Error: unknown dynamic shape '{species_arg}'")
        parent = self.dynamic_shape_parents.get(sp_qname)
        if parent != self.current_space:
            raise RuntimeError(
                f"[Dynamic] Access Error: only parent container '{parent}' can call '{op_name}({species_arg})'"
            )
        return sp_qname

    def _spawn_instance(
        self,
        species_arg: Any,
        init_args: Optional[List[Any]] = None,
        depth: int = 0,
    ) -> InstanceRef:
        sp_qname = self._resolve_dynamic_species(species_arg, "Spawn")
        species_node = self.dynamic_shapes[sp_qname]
        parent_qname = self.dynamic_shape_parents[sp_qname]

        # Evaluate initial arguments in caller's context before switching to new instance
        declared_prop_names = {p.name for p in species_node.properties}
        init_values: Dict[str, Any] = {}
        if init_args:
            for iarg in init_args:
                if not isinstance(iarg, NamedArg):
                    raise RuntimeError(
                        f"[Dynamic] Spawn Error: initial arguments to 'spawn' must be named 'property = value'"
                    )
                if iarg.name not in declared_prop_names:
                    raise RuntimeError(
                        f"[Dynamic] Spawn Error: dynamic shape '{sp_qname}' has no property '{iarg.name}'"
                    )
                if iarg.name in init_values:
                    raise RuntimeError(
                        f"[Dynamic] Spawn Error: duplicate initial argument '{iarg.name}' in 'spawn({sp_qname}, ...)'"
                    )
                init_values[iarg.name] = self._evaluate_arg(iarg.value, depth=depth)

        seq = self.species_counters[sp_qname] + 1
        self.species_counters[sp_qname] = seq
        inst_qname = f"{sp_qname}#{seq}"
        ind = "  " * (depth + 1)
        print(f"{ind}  [Spawn] {inst_qname}")

        prev_space = self.current_space
        prev_species = self.current_species
        prev_mapping = self.current_mapping
        prev_locals = self.current_locals
        self.current_space = inst_qname
        self.current_species = sp_qname
        self.current_mapping = None
        self.current_locals = {}
        try:
            self.runtime_state[inst_qname] = {'properties': {}, 'prop_types': {}, 'invariants': []}
            for prop in species_node.properties:
                if prop.name in init_values:
                    val = self._coerce_property_value(prop.type.name, init_values[prop.name])
                    print(f"  [Init] Property '{prop.name}' set to: {_format_value(val)}")
                else:
                    val = self.execute(prop)
                self.runtime_state[inst_qname]['properties'][prop.name] = val
                self.runtime_state[inst_qname]['prop_types'][prop.name] = prop.type.name
            self.runtime_state[inst_qname]['invariants'] = list(species_node.invariants)
            self._check_invariants(species_node.invariants)
        except Exception:
            self.runtime_state.pop(inst_qname, None)
            raise
        finally:
            self.current_space = prev_space
            self.current_species = prev_species
            self.current_mapping = prev_mapping
            self.current_locals = prev_locals

        ref = InstanceRef(
            qname=inst_qname,
            species_qname=sp_qname,
            parent_qname=parent_qname,
            seq=seq,
        )
        self.live_instances[sp_qname].append(inst_qname)
        self.instance_refs[inst_qname] = ref
        self.instance_species[inst_qname] = sp_qname
        return ref

    def _despawn_instance(self, ref_val: Any, depth: int = 0) -> None:
        if not isinstance(ref_val, InstanceRef):
            raise RuntimeError(
                f"[Dynamic] Despawn Error: expected a live instance reference, got {ref_val!r}"
            )
        parent = self.dynamic_shape_parents.get(ref_val.species_qname)
        if parent != self.current_space:
            raise RuntimeError(
                f"[Dynamic] Access Error: only parent container '{parent}' can despawn '{ref_val.qname}'"
            )
        live_list = self.live_instances.get(ref_val.species_qname, [])
        if ref_val.qname in self.despawned_instances or ref_val.qname not in live_list:
            if ref_val.seq == 0:
                raise RuntimeError(
                    f"[Dynamic] Dead Reference Error: cannot despawn absent reference '{ref_val.qname}'"
                )
            raise RuntimeError(
                f"[Dynamic] Dead Reference Error: instance '{ref_val.qname}' is already despawned"
            )
        live_list.remove(ref_val.qname)
        self.instance_refs.pop(ref_val.qname, None)
        self.despawned_instances.add(ref_val.qname)
        self.runtime_state.pop(ref_val.qname, None)
        ind = "  " * (depth + 1)
        print(f"{ind}  [Despawn] {ref_val.qname}")

    def _eval_species_predicate(
        self, inst_qname: str, pred: ComparisonExpr, depth: int = 0
    ) -> bool:
        prev_pred = self._predicate_props
        self._predicate_props = self.runtime_state[inst_qname]['properties']
        try:
            return bool(self._eval_comparison(pred, depth=depth))
        finally:
            self._predicate_props = prev_pred

    def _select_one_instance(
        self, species_arg: Any, pred: ComparisonExpr, depth: int = 0
    ) -> InstanceRef:
        sp_qname = self._resolve_dynamic_species(species_arg, "SelectOne")
        parent_qname = self.dynamic_shape_parents[sp_qname]
        for inst_qname in self.live_instances.get(sp_qname, ()):
            if self._eval_species_predicate(inst_qname, pred, depth=depth):
                return self.instance_refs[inst_qname]
        return InstanceRef(
            qname=f"{sp_qname}#absent",
            species_qname=sp_qname,
            parent_qname=parent_qname,
            seq=0,
        )

    def _count_instances(
        self, species_arg: Any, pred: Optional[ComparisonExpr] = None, depth: int = 0
    ) -> int:
        sp_qname = self._resolve_dynamic_species(species_arg, "Count")
        live_list = self.live_instances.get(sp_qname, ())
        if pred is None:
            return len(live_list)
        return sum(
            1 for inst_qname in live_list
            if self._eval_species_predicate(inst_qname, pred, depth=depth)
        )

    def _list_instances(self, species_arg: Any) -> List[InstanceRef]:
        sp_qname = self._resolve_dynamic_species(species_arg, "Instances")
        return [
            self.instance_refs[q]
            for q in self.live_instances.get(sp_qname, ())
            if q in self.instance_refs
        ]

    def _for_each_instances(self, args: List[Any], depth: int = 0) -> None:
        if len(args) < 2:
            raise RuntimeError(
                f"[Dynamic] ForEach Error: 'for_each' requires at least 2 arguments, got {len(args)}"
            )
        list_val = self._evaluate_arg(args[0], depth=depth)
        if not isinstance(list_val, list):
            raise RuntimeError(
                f"[Dynamic] ForEach Error: expected a List<Ref<Species>> value, got {list_val!r}"
            )
        target_name = args[1]
        if not isinstance(target_name, str) or isinstance(target_name, LiteralStr):
            raise RuntimeError(
                f"[Dynamic] ForEach Error: second argument must be a mapping name, got {target_name!r}"
            )
        snapshot = list(list_val)
        extra_vals = [self._evaluate_arg(a, depth=depth) for a in args[2:]]
        ind = "  " * (depth + 1)
        print(f"{ind}  [ForEach] {target_name} ({len(snapshot)} instance(s))")
        for ref_val in snapshot:
            if not isinstance(ref_val, InstanceRef):
                raise RuntimeError(
                    f"[Dynamic] ForEach Error: list element is not an instance reference: {ref_val!r}"
                )
            parent = self.dynamic_shape_parents.get(ref_val.species_qname)
            if parent != self.current_space:
                raise RuntimeError(
                    f"[Dynamic] Access Error: only parent container '{parent}' can iterate over '{ref_val.species_qname}'"
                )
            if '.' in target_name:
                if target_name.startswith(f"{ref_val.species_qname}.") and '.' not in target_name[len(ref_val.species_qname) + 1:]:
                    method_name = target_name[len(ref_val.species_qname) + 1:]
                    live_list = self.live_instances.get(ref_val.species_qname, [])
                    if ref_val.qname in self.despawned_instances or ref_val.qname not in live_list:
                        raise RuntimeError(
                            f"[Dynamic] Dead Reference Error: cannot call mapping '{method_name}' on despawned instance '{ref_val.qname}'"
                        )
                    self.execute_MappingDef(
                        target_name, extra_vals, depth + 1, instance_qname=ref_val.qname
                    )
                elif target_name in self.mappings:
                    self.execute_MappingDef(target_name, [ref_val] + extra_vals, depth + 1)
                else:
                    raise RuntimeError(
                        f"[Dynamic] ForEach Error: unknown mapping '{target_name}'"
                    )
            else:
                sp_target = f"{ref_val.species_qname}.{target_name}"
                p_target = self._resolve_mapping_qname(target_name)
                sp_exists = sp_target in self.mappings
                p_exists = p_target is not None
                if sp_exists and p_exists:
                    raise RuntimeError(
                        f"[Dynamic] ForEach Error: ambiguous mapping '{target_name}' (use qualified name)"
                    )
                if sp_exists:
                    live_list = self.live_instances.get(ref_val.species_qname, [])
                    if ref_val.qname in self.despawned_instances or ref_val.qname not in live_list:
                        raise RuntimeError(
                            f"[Dynamic] Dead Reference Error: cannot call mapping '{target_name}' on despawned instance '{ref_val.qname}'"
                        )
                    self.execute_MappingDef(
                        sp_target, extra_vals, depth + 1, instance_qname=ref_val.qname
                    )
                elif p_exists:
                    self.execute_MappingDef(p_target, [ref_val] + extra_vals, depth + 1)
                else:
                    raise RuntimeError(
                        f"[Dynamic] ForEach Error: dynamic shape '{ref_val.species_qname}' has no mapping '{target_name}'"
                    )

    def _try_resolve_ref_call(self, call_name: str) -> Optional[Tuple[str, str]]:
        """If call_name is `<recv>.<method>` where `<recv>` is a known variable/property slot, return (recv, method)."""
        if '.' not in call_name or call_name in self.mappings:
            return None
        recv_name, method_name = call_name.rsplit('.', 1)
        if recv_name in self.current_locals:
            return (recv_name, method_name)
        if self.current_space is not None:
            props = self.runtime_state.get(self.current_space, {}).get('properties', {})
            if '.' not in recv_name and recv_name in props:
                return (recv_name, method_name)
            prefixes = [f"{self.current_space}."]
            if self.current_species is not None:
                prefixes.append(f"{self.current_species}.")
            for prefix in prefixes:
                if recv_name.startswith(prefix):
                    local_p = recv_name[len(prefix):]
                    if '.' not in local_p and local_p in props:
                        return (recv_name, method_name)
        return None

    def _invoke_ref_method(
        self, recv_name: str, method_name: str, call_args: List[Any], depth: int
    ) -> Any:
        ref_val = self._resolve_var(recv_name)
        if ref_val is None:
            raise RuntimeError(
                f"[Dynamic] Null Reference Error: cannot call mapping '{method_name}' on unset reference '{recv_name}'"
            )
        if not isinstance(ref_val, InstanceRef):
            raise RuntimeError(
                f"[Dynamic] Reference Error: cannot call mapping '{method_name}' on non-reference value {ref_val!r}"
            )
        live_list = self.live_instances.get(ref_val.species_qname, [])
        if ref_val.qname in self.despawned_instances or ref_val.qname not in live_list:
            if ref_val.seq == 0:
                raise RuntimeError(
                    f"[Dynamic] Dead Reference Error: cannot call mapping '{method_name}' on absent reference '{ref_val.qname}'"
                )
            raise RuntimeError(
                f"[Dynamic] Dead Reference Error: cannot call mapping '{method_name}' on despawned instance '{ref_val.qname}'"
            )
        target_qname = f"{ref_val.species_qname}.{method_name}"
        if target_qname not in self.mappings:
            raise RuntimeError(
                f"[Dynamic] Mapping Error: dynamic shape '{ref_val.species_qname}' has no mapping '{method_name}'"
            )
        return self.execute_MappingDef(
            target_qname, call_args, depth + 1, instance_qname=ref_val.qname
        )

    def _eval_num_operand(
        self, expr: Any, op: str, line: int, col: int, depth: int = 0
    ) -> float:
        val = self._evaluate_arg(expr, depth=depth, in_arith=True)
        num = self._try_float(val)
        if num is None or math.isnan(num):
            raise RuntimeError(
                f"[Numeric] Evaluation Error: non-numeric operand {_format_value(val)!r} "
                f"for '{op}' at {line}:{col}"
            )
        return num

    def _eval_comparison(self, expr: ComparisonExpr, depth: int = 0) -> bool:
        lv = self._evaluate_arg(expr.left, depth=depth, in_arith=True)
        rv = self._evaluate_arg(expr.right, depth=depth, in_arith=True)
        lf = self._try_float(lv)
        rf = self._try_float(rv)
        if expr.op in ('<', '>', '<=', '>='):
            if lf is None or rf is None or math.isnan(lf) or math.isnan(rf):
                raise RuntimeError(
                    f"[Comparison] Evaluation Error: non-numeric operand for '{expr.op}' "
                    f"at {expr.line}:{expr.column}"
                )
            if expr.op == '<':
                return lf < rf
            if expr.op == '>':
                return lf > rf
            if expr.op == '<=':
                return lf <= rf
            return lf >= rf
        if expr.op in ('=', '!='):
            if lf is not None and rf is not None:
                eq = (lf == rf)
            elif isinstance(lv, bool) != isinstance(rv, bool):
                eq = False
            else:
                lv_cmp = str(lv) if isinstance(lv, QuantumState) else lv
                rv_cmp = str(rv) if isinstance(rv, QuantumState) else rv
                eq = (lv_cmp == rv_cmp)
            return eq if expr.op == '=' else not eq
        raise RuntimeError(
            f"[Comparison] Unknown operator '{expr.op}' at {expr.line}:{expr.column}"
        )

    def _evaluate_arg(self, arg: Any, depth: int = 0, in_arith: bool = False) -> Any:
        if isinstance(arg, ComparisonExpr):
            return self._eval_comparison(arg, depth=depth)
        if isinstance(arg, BinaryExpr):
            lf = self._eval_num_operand(arg.left, arg.op, arg.line, arg.column, depth=depth)
            rf = self._eval_num_operand(arg.right, arg.op, arg.line, arg.column, depth=depth)
            if arg.op == '+':
                res = lf + rf
            elif arg.op == '-':
                res = lf - rf
            elif arg.op == '*':
                res = lf * rf
            elif arg.op == '/':
                if rf == 0.0:
                    raise RuntimeError(
                        f"[Numeric] Division by zero at {arg.line}:{arg.column}"
                    )
                res = lf / rf
            else:
                raise RuntimeError(
                    f"[Numeric] Unknown operator '{arg.op}' at {arg.line}:{arg.column}"
                )
            if not math.isfinite(res):
                raise RuntimeError(
                    f"[Numeric] Arithmetic overflow (non-finite result) at {arg.line}:{arg.column}"
                )
            return _normalize_number(res)
        if isinstance(arg, UnaryExpr):
            vf = self._eval_num_operand(arg.operand, arg.op, arg.line, arg.column, depth=depth)
            res = -vf
            if not math.isfinite(res):
                raise RuntimeError(
                    f"[Numeric] Arithmetic overflow (non-finite result) at {arg.line}:{arg.column}"
                )
            return _normalize_number(res)
        if isinstance(arg, MappingCall):
            if arg.name == 'spawn':
                return self._spawn_instance(
                    arg.args[0] if arg.args else None,
                    arg.args[1:] if len(arg.args) > 1 else None,
                    depth=depth,
                )
            if arg.name == 'despawn':
                ref_val = self._evaluate_arg(arg.args[0], depth=depth) if arg.args else None
                self._despawn_instance(ref_val, depth=depth)
                return None
            if arg.name == 'count_of':
                return self._count_instances(
                    arg.args[0] if arg.args else None,
                    arg.args[1] if len(arg.args) >= 2 else None,
                    depth=depth,
                )
            if arg.name == 'select_one':
                return self._select_one_instance(
                    arg.args[0] if arg.args else None,
                    arg.args[1] if len(arg.args) >= 2 else None,
                    depth=depth,
                )
            if arg.name == 'instances_of':
                return self._list_instances(arg.args[0] if arg.args else None)
            if arg.name == 'for_each':
                self._for_each_instances(arg.args, depth=depth)
                return None
            if arg.name == 'pair':
                v1 = self._evaluate_arg(arg.args[0], depth=depth, in_arith=in_arith)
                v2 = self._evaluate_arg(arg.args[1], depth=depth, in_arith=in_arith)
                return Pair(v1, v2)
            if arg.name == 'fst':
                v = self._evaluate_arg(arg.args[0], depth=depth, in_arith=in_arith)
                return v.left if isinstance(v, Pair) else v
            if arg.name == 'snd':
                v = self._evaluate_arg(arg.args[0], depth=depth, in_arith=in_arith)
                return v.right if isinstance(v, Pair) else v
            if arg.name in self.stdlib_symbols:
                call_args = [self._evaluate_arg(a, depth=depth, in_arith=in_arith) for a in arg.args]
                if arg.name == 'token':
                    if len(call_args) == 2:
                        return f"TOKEN({_format_value(call_args[0])}: {_format_value(call_args[1])})"
                    return f"TOKEN({_format_value(call_args[0])})"
                if arg.name == 'init_pos':
                    if len(call_args) >= 3:
                        return {'line': call_args[0], 'column': call_args[1], 'offset': call_args[2]}
                    return {'line': 1, 'column': 0, 'offset': 0}
                if arg.name == 'read_char':
                    s = _format_value(call_args[0])
                    if s:
                        return Pair(s[1:], s[0])
                    return Pair("", "")
                if arg.name == 'advance_pos':
                    pos_pair = call_args[0]
                    if isinstance(pos_pair, Pair):
                        pos = pos_pair.left
                        char = _format_value(pos_pair.right).strip('"')
                        if isinstance(pos, dict):
                            new_pos = pos.copy()
                            new_pos['offset'] = _normalize_number(float(new_pos.get('offset', 0)) + 1)
                            if char == '\\n' or char == '\n':
                                new_pos['line'] = _normalize_number(float(new_pos.get('line', 1)) + 1)
                                new_pos['column'] = 0
                            else:
                                new_pos['column'] = _normalize_number(float(new_pos.get('column', 0)) + 1)
                            return new_pos
                        try:
                            return _normalize_number(float(pos) + 1)
                        except Exception:
                            pass
                    return 0
                return call_args[0] if call_args else arg.name
            ref_call = self._try_resolve_ref_call(arg.name)
            if ref_call is not None:
                recv_name, method_name = ref_call
                eval_args = [self._evaluate_arg(a, depth=depth, in_arith=in_arith) for a in arg.args]
                return self._invoke_ref_method(recv_name, method_name, eval_args, depth)
            target_qname = self._resolve_mapping_qname(arg.name)
            if target_qname is not None:
                call_depth = (depth + 1) if in_arith else 0
                return self.execute_MappingDef(
                    target_qname,
                    [self._evaluate_arg(a, depth=depth, in_arith=in_arith) for a in arg.args],
                    depth=call_depth,
                )
            return arg.name
        if isinstance(arg, NumberLitStr):
            return _normalize_number(float(arg))
        if isinstance(arg, LiteralStr):
            return str(arg)
        if isinstance(arg, str):
            res = self._resolve_var(arg)
            if res is not None:
                return res
            if arg == 'true':
                return True
            if arg == 'false':
                return False
            return arg
        return arg

    def _execute_container(self, node: ASTNode, label: str):
        qname = node.qualified_name or node.name
        print(f"[Run] Entering {label}: {node.name}")
        prev_space = self.current_space
        prev_species = self.current_species
        prev_mapping = self.current_mapping
        prev_locals = self.current_locals
        self.current_space = qname
        self.current_species = None
        self.current_mapping = None
        self.current_locals = {}
        try:
            self.runtime_state[qname] = {'properties': {}, 'prop_types': {}, 'invariants': []}
            for prop in node.properties:
                self.runtime_state[qname]['properties'][prop.name] = self.execute(prop)
                self.runtime_state[qname]['prop_types'][prop.name] = prop.type.name
            self.runtime_state[qname]['invariants'] = list(node.invariants)
            self._check_invariants(node.invariants)
            for member in node.members:
                if isinstance(member, ShapeDef) and not member.is_dynamic:
                    self.execute_ShapeDef(member)
        finally:
            self.current_space = prev_space
            self.current_species = prev_species
            self.current_mapping = prev_mapping
            self.current_locals = prev_locals

    def execute_SpaceDef(self, node: SpaceDef):
        self._execute_container(node, "Space")

    def execute_ShapeDef(self, node: ShapeDef):
        self._execute_container(node, "Shape")

    @staticmethod
    def _coerce_property_value(type_name: str, val: Any) -> Any:
        if type_name == 'Qubit':
            if val in ('"0"', '0'):
                return QuantumState(1.0, 0.0)
            if val in ('"1"', '1'):
                return QuantumState(0.0, 1.0)
            return QuantumState(complex(1 / math.sqrt(2)), complex(1 / math.sqrt(2)))
        if type_name == 'Number':
            if not isinstance(val, bool):
                try:
                    return _normalize_number(float(val))
                except Exception:
                    pass
            return val
        if type_name == 'Boolean':
            if isinstance(val, bool):
                return val
            return val == 'true'
        if type_name == 'String':
            return _format_value(val).strip('"')
        return val

    def _update_own_property(self, target: str, val: Any) -> Optional[Tuple[str, str, Any, Any]]:
        """Update a property strictly owned by self.current_space; returns None if not owned."""
        if self.current_space is None or self.current_space not in self.runtime_state:
            return None
        state = self.runtime_state[self.current_space]
        props = state['properties']
        prop_types = state.get('prop_types', {})
        if '.' in target:
            local_prop = None
            prefixes = [f"{self.current_space}."]
            if self.current_species is not None:
                prefixes.append(f"{self.current_species}.")
            for prefix in prefixes:
                if target.startswith(prefix):
                    cand = target[len(prefix):]
                    if '.' not in cand and cand in props:
                        local_prop = cand
                        break
            if local_prop is None:
                return None
        else:
            if target not in props:
                return None
            local_prop = target
        old_val = props[local_prop]
        coerced = self._coerce_property_value(prop_types.get(local_prop, ''), val)
        props[local_prop] = coerced
        return (f"{self.current_space}.{local_prop}", local_prop, old_val, coerced)

    def execute_PropertyDef(self, node: PropertyDef, depth: int = 0):
        val = node.default
        if isinstance(val, (MappingCall, BinaryExpr, ComparisonExpr, UnaryExpr, NumberLitStr)):
            val = self._evaluate_arg(val, depth=depth)
        elif isinstance(val, str) and not isinstance(val, LiteralStr):
            resolved = self._resolve_var(val)
            if resolved is not None:
                val = resolved

        val = self._coerce_property_value(node.type.name, val)
        print(f"  [Init] Property '{node.name}' set to: {_format_value(val)}")
        return val

    def execute_MappingDef(
        self,
        target: Any,
        args: List[Any] = None,
        depth: int = 0,
        instance_qname: Optional[str] = None,
    ):
        if isinstance(target, str):
            qname = target
            node = self.mappings[qname]
            owner = self.mapping_owners[qname]
        else:
            node = target
            qname = node.qualified_name or node.name
            owner = self.mapping_owners.get(qname, self.current_space)

        if depth == 0 and self.current_mapping is None and self.current_space is None:
            self._check_entry_point_allowed(qname)

        if instance_qname is None and owner in self.dynamic_shapes:
            if self.current_species == owner and self.current_space in self.instance_species:
                instance_qname = self.current_space
            else:
                raise RuntimeError(
                    f"[Dynamic] Species Error: cannot call mapping '{qname}' directly without an instance reference"
                )

        if depth > self.max_depth:
            raise RuntimeError(f"Recursion depth exceeded: {depth}")
        print(f"{'  ' * (depth + 1)}[Exec] Mapping '{node.name}' (Depth {depth}):")

        prev_space = self.current_space
        prev_species = self.current_species
        prev_mapping = self.current_mapping
        prev_locals = self.current_locals
        prev_pred = self._predicate_props
        exec_space = instance_qname if instance_qname is not None else owner
        self.current_space = exec_space
        self.current_species = owner if instance_qname is not None else None
        self.current_mapping = qname
        self.current_locals = {}
        self._predicate_props = None
        try:
            if args and node.params:
                for i, p in enumerate(node.params):
                    if i < len(args):
                        self.current_locals[p.name] = args[i]
            for prop in node.properties:
                self.current_locals[prop.name] = self.execute_PropertyDef(prop, depth=depth)
            self._check_invariants(node.invariants)
            res = self.execute_path(node.path, depth, args[0] if args else None)
            local_names = {p.name for p in node.params} | {prop.name for prop in node.properties}
            self._check_invariants(node.invariants, skip_local_monotonic=local_names)
            # Clear local frame before checking owning container's invariants
            self.current_locals = {}
            if exec_space is not None and exec_space in self.runtime_state:
                self._check_invariants(self.runtime_state[exec_space].get('invariants', ()))
            return res
        finally:
            self.current_space = prev_space
            self.current_species = prev_species
            self.current_mapping = prev_mapping
            self.current_locals = prev_locals
            self._predicate_props = prev_pred

    def execute_path(self, path: List[Any], depth: int, cv: Any = None):
        ind = "  " * (depth + 1)
        for step in path:
            if isinstance(step, PropertyUpdate):
                new_val = self._evaluate_arg(step.value, depth=depth)
                updated = self._update_own_property(step.target, new_val)
                if updated is not None:
                    prop_qname, local_prop, old_val, coerced_val = updated
                    print(f"{ind}  [Update] {prop_qname}: {_format_value(old_val)} -> {_format_value(coerced_val)}")
                    print(f"{ind}  -> Step: {local_prop} := {_format_value(coerced_val)} (out: {_format_value(cv)})")
                else:
                    display_target = _display_local_name(step.target)
                    print(f"{ind}  -> Step: {display_target} := {_format_value(new_val)} (out: {_format_value(cv)})")
            elif isinstance(step, (BinaryExpr, ComparisonExpr, UnaryExpr)):
                cv = self._evaluate_arg(step, depth=depth, in_arith=True)
                display_sn = _format_value_or_call(step)
                print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
            elif isinstance(step, NumberLitStr):
                cv = _normalize_number(float(step))
                print(f"{ind}  -> Step: {str(step)} (out: {_format_value(cv)})")
            elif isinstance(step, LambdaMapping):
                prev_locals = self.current_locals
                self.current_locals = {}
                try:
                    cv = self.execute_path(step.path, depth + 1, cv)
                finally:
                    self.current_locals = prev_locals
            elif isinstance(step, MatchExpr):
                if isinstance(step.target, ComparisonExpr):
                    val = self._eval_comparison(step.target, depth=depth)
                else:
                    val = self._resolve_var(step.target)
                    if val is None:
                        if step.target == 'fst' and isinstance(cv, Pair):
                            val = cv.left
                        elif step.target == 'snd' and isinstance(cv, Pair):
                            val = cv.right

                if isinstance(val, bool):
                    tv = "true" if val else "false"
                else:
                    tv = _format_value(val).strip('"')
                for case in step.cases:
                    cv_str = str(case.value).strip('"')
                    if tv == cv_str or cv_str == '_':
                        print(f"{ind}    [Match] Case '{cv_str}' matched!")
                        cv = self.execute_path(case.path, depth + 1, cv)
                        break
            else:
                is_call = isinstance(step, MappingCall)
                sn = step.name if is_call else step
                display_sn = _display_local_name(sn)

                if is_call and sn == 'spawn':
                    cv = self._spawn_instance(
                        step.args[0] if step.args else None,
                        step.args[1:] if len(step.args) > 1 else None,
                        depth=depth,
                    )
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue
                if is_call and sn == 'despawn':
                    ref_val = self._evaluate_arg(step.args[0], depth=depth) if step.args else None
                    self._despawn_instance(ref_val, depth=depth)
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue
                if is_call and sn == 'count_of':
                    cv = self._count_instances(
                        step.args[0] if step.args else None,
                        step.args[1] if len(step.args) >= 2 else None,
                        depth=depth,
                    )
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue
                if is_call and sn == 'select_one':
                    cv = self._select_one_instance(
                        step.args[0] if step.args else None,
                        step.args[1] if len(step.args) >= 2 else None,
                        depth=depth,
                    )
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue
                if is_call and sn == 'instances_of':
                    cv = self._list_instances(step.args[0] if step.args else None)
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue
                if is_call and sn == 'for_each':
                    self._for_each_instances(step.args, depth=depth)
                    print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
                    continue

                resolved_var = None if is_call else self._resolve_var(sn)
                if resolved_var is not None:
                    cv = resolved_var
                elif sn == 'fst':
                    if isinstance(cv, Pair):
                        cv = cv.left
                    else:
                        print(f"{ind}  [Error] fst on non-pair: {_format_value(cv)}")
                elif sn == 'snd':
                    if isinstance(cv, Pair):
                        cv = cv.right
                    else:
                        print(f"{ind}  [Error] snd on non-pair: {_format_value(cv)}")
                elif sn == 'pair':
                    cv = Pair(
                        self._evaluate_arg(step.args[0], depth=depth),
                        self._evaluate_arg(step.args[1], depth=depth),
                    )
                elif sn == 'Measurement':
                    if isinstance(cv, QuantumState):
                        cv = cv.measure()
                    elif self.current_space is not None:
                        sd = self.runtime_state.get(self.current_space, {})
                        for pv in sd.get('properties', {}).values():
                            if isinstance(pv, QuantumState):
                                pv.measure()
                else:
                    ref_call = self._try_resolve_ref_call(sn)
                    if ref_call is not None:
                        recv_name, method_name = ref_call
                        ca = (
                            [self._evaluate_arg(a, depth=depth) for a in step.args]
                            if is_call
                            else ([cv] if cv is not None else [])
                        )
                        cv = self._invoke_ref_method(recv_name, method_name, ca, depth)
                    else:
                        target_qname = self._resolve_mapping_qname(sn)
                        if target_qname is not None:
                            ca = (
                                [self._evaluate_arg(a, depth=depth) for a in step.args]
                                if is_call
                                else ([cv] if cv is not None else [])
                            )
                            cv = self.execute_MappingDef(target_qname, ca, depth + 1)
                        elif self._is_declared_unknown(sn):
                            if is_call and step.args:
                                for a in step.args:
                                    self._evaluate_arg(a, depth=depth)
                            # Axiom 8: declared unknown passes cv through unchanged
                        elif sn in self.stdlib_symbols:
                            call_node = step if is_call else MappingCall(sn, [cv] if cv is not None else [])
                            cv = self._evaluate_arg(call_node, depth=depth)

                print(f"{ind}  -> Step: {display_sn} (out: {_format_value(cv)})")
        return cv
