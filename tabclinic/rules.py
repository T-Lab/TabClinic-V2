"""Restricted Python checks for LLM-generated rule nodes.

This is a deliberately small data-check language, not a general Python sandbox.
Unsupported generated rules fail the job; they never silently route to clean.
"""
import ast
import builtins
import math
import re
from .typo import typo_check

SAFE_BUILTINS = {name: getattr(builtins, name) for name in (
    "str", "int", "float", "bool", "len", "any", "all", "isinstance", "list",
    "dict", "set", "tuple", "enumerate", "range", "sum", "min", "max", "round",
    "abs", "ord", "zip", "sorted", "map", "filter", "Exception", "ValueError", "TypeError",
    "KeyError", "IndexError", "ZeroDivisionError", "OverflowError")}
SAFE_ATTRIBUTES = {
    "get", "strip", "lstrip", "rstrip", "lower", "upper", "casefold", "split", "rsplit", "join",
    "replace", "startswith", "endswith", "isdigit", "isnumeric", "isalnum", "isspace", "isalpha",
    "count", "find", "index", "items", "values", "keys", "match", "fullmatch", "search", "sub",
    "findall", "compile", "escape", "group", "groups", "IGNORECASE", "I", "MULTILINE", "M",
    "isfinite", "isnan", "isinf", "floor", "ceil", "sqrt", "log", "fabs", "inf", "nan", "append", "add"
}


def _import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name not in {"re", "math"}:
        raise ValueError("Generated rules may import only re or math")
    if any(member not in SAFE_ATTRIBUTES for member in (fromlist or ())):
        raise ValueError("Unsupported imported member in generated rule")
    return {"re": re, "math": math}[name]


def compile_rule(code):
    if not isinstance(code, str) or len(code) > 30_000:
        raise ValueError("Generated rule is missing or too large")
    tree = ast.parse(code, mode="exec")
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.AsyncFunctionDef, ast.Global, ast.Nonlocal, ast.With, ast.AsyncWith, ast.While)):
            raise ValueError("Unsupported statement in generated rule")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise ValueError("Private runtime access is not allowed in generated rules")
        if isinstance(node, ast.Attribute) and node.attr not in SAFE_ATTRIBUTES:
            raise ValueError(f"Unsupported generated rule attribute: {node.attr}")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
            if any(name not in {"re", "math"} for name in names) or getattr(node, "level", 0):
                raise ValueError("Generated rules may import only re or math")
            if any(alias.asname and alias.asname.startswith("__") for alias in node.names):
                raise ValueError("Private import aliases are not allowed")
            if isinstance(node, ast.ImportFrom) and any(alias.name not in SAFE_ATTRIBUTES for alias in node.names):
                raise ValueError("Unsupported imported member in generated rule")
        if isinstance(node, ast.FunctionDef) and (node.decorator_list or node.name.startswith("__")):
            raise ValueError("Generated rules may not use decorators or private functions")
    # Top-level execution is limited to imports and function definitions.
    if any(not isinstance(n, (ast.Import, ast.ImportFrom, ast.FunctionDef)) for n in tree.body):
        raise ValueError("Generated checks must define rule_fn without top-level execution")
    environment = {"__builtins__": {**SAFE_BUILTINS, "__import__": _import}, "re": re, "math": math,
                   "typo_check": typo_check}
    exec(compile(tree, "<generated-data-check>", "exec"), environment, environment)
    function = environment.get("rule_fn")
    if not callable(function):
        raise ValueError("Generated rule must define rule_fn(row, col)")
    return function
