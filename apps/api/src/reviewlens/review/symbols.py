from __future__ import annotations

import ast
import logging
from dataclasses import dataclass
from typing import Any, Literal

from reviewlens.review.diffparse import detect_language

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    start_line: int
    end_line: int

    def qualified_name(self) -> str:
        return f"{self.kind}:{self.name}"


def _python_ast_symbols(content: str) -> list[Symbol]:
    tree = ast.parse(content)
    symbols: list[Symbol] = []

    def visit(node: ast.AST, prefix: str = "") -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f"{prefix}{node.name}"
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            end = getattr(node, "end_lineno", node.lineno)
            symbols.append(Symbol(name=name, kind=kind, start_line=node.lineno, end_line=int(end or node.lineno)))
            child_prefix = f"{name}."
            for child in ast.iter_child_nodes(node):
                visit(child, child_prefix)
        else:
            for child in ast.iter_child_nodes(node):
                visit(child, prefix)

    visit(tree)
    return symbols


def _ts_node_name(node: Any, source: bytes) -> str:
    node_type = getattr(node, "type", "")
    if node_type in {"arrow_function", "function_expression"}:
        parent = getattr(node, "parent", None)
        if parent is not None and getattr(parent, "type", "") in {"variable_declarator", "pair"}:
            name_node = parent.child_by_field_name("name") or parent.child_by_field_name("key")
            if name_node is not None:
                return str(name_node.text.decode("utf-8", "replace"))
        return "(anonymous)"
    name_node = node.child_by_field_name("name") if hasattr(node, "child_by_field_name") else None
    if name_node is not None:
        return str(name_node.text.decode("utf-8", "replace"))
    for child in getattr(node, "children", []):
        if getattr(child, "type", "") in {"identifier", "property_identifier", "type_identifier"}:
            return str(child.text.decode("utf-8", "replace"))
    return "(anonymous)"


def _tree_sitter_symbols(content: str, language: str) -> tuple[list[Symbol], list[str]]:
    diagnostics: list[str] = []
    try:
        from tree_sitter_language_pack import get_parser
    except ImportError:
        return [], ["tree_sitter_unavailable"]
    grammar_map: dict[str, Literal["python", "javascript", "typescript", "tsx"]] = {
        "python": "python",
        "javascript": "javascript",
        "typescript": "typescript",
        "tsx": "tsx",
    }
    grammar = grammar_map.get(language)
    if grammar is None:
        return [], []
    parser = get_parser(grammar)
    source = content.encode("utf-8")
    tree = parser.parse(source)
    if tree.root_node.has_error:
        diagnostics.append("tree_sitter_parse_error")
    symbols: list[Symbol] = []

    python_types = {"function_definition", "class_definition"}
    js_types = {
        "function_declaration",
        "class_declaration",
        "method_definition",
        "arrow_function",
        "function_expression",
    }
    wanted = python_types if language == "python" else js_types

    def visit(node: Any, prefix: str = "") -> None:
        node_type = str(node.type)
        child_prefix = prefix
        if node_type in wanted:
            name = _ts_node_name(node, source)
            qualified = f"{prefix}{name}"
            kind = "class" if "class" in node_type else "function"
            start = int(node.start_point[0]) + 1
            end = int(node.end_point[0]) + 1
            symbols.append(Symbol(name=qualified, kind=kind, start_line=start, end_line=end))
            child_prefix = f"{qualified}."
        for child in node.children:
            visit(child, child_prefix)

    visit(tree.root_node)
    return symbols, diagnostics


def extract_symbols(content: str, path: str) -> tuple[list[Symbol], list[str]]:
    language = detect_language(path)
    if language == "other":
        return [], []
    if language == "python":
        try:
            symbols = _python_ast_symbols(content)
            return symbols, []
        except SyntaxError:
            symbols, diagnostics = _tree_sitter_symbols(content, language)
            return symbols, [*diagnostics, "python_ast_parse_error"]
    return _tree_sitter_symbols(content, language)


def symbol_at(symbols: list[Symbol], line: int) -> str:
    candidates = [s for s in symbols if s.start_line <= line <= s.end_line]
    if not candidates:
        return ""
    best = min(candidates, key=lambda s: (s.end_line - s.start_line, -s.start_line))
    return best.qualified_name()
