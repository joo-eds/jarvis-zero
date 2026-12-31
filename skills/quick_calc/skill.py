"""Quick Calc & Unit Converter drop-in skill (pure AST math, zero eval())."""

from __future__ import annotations

import ast
import math
import operator
from typing import Any

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_CONSTANTS = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}

_FUNCS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "floor": math.floor,
    "ceil": math.ceil,
}

_LINEAR_UNITS: dict[str, tuple[str, float]] = {
    # Length -> meters
    "m": ("length", 1.0),
    "km": ("length", 1000.0),
    "cm": ("length", 0.01),
    "mm": ("length", 0.001),
    "mi": ("length", 1609.344),
    "ft": ("length", 0.3048),
    "in": ("length", 0.0254),
    # Mass -> kg
    "kg": ("mass", 1.0),
    "g": ("mass", 0.001),
    "mg": ("mass", 1e-6),
    "lb": ("mass", 0.45359237),
    "oz": ("mass", 0.028349523125),
    # Data -> bytes
    "b": ("data", 1.0),
    "kb": ("data", 1024.0),
    "mb": ("data", 1024.0 ** 2),
    "gb": ("data", 1024.0 ** 3),
    "tb": ("data", 1024.0 ** 4),
    # Time -> seconds
    "s": ("time", 1.0),
    "min": ("time", 60.0),
    "h": ("time", 3600.0),
    "d": ("time", 86400.0),
}


def _eval_ast_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        val = float(node.value)
        if not math.isfinite(val):
            raise ValueError("Non-finite numeric constant")
        return val
    if isinstance(node, ast.Name):
        key = node.id.lower()
        if key in _CONSTANTS:
            return float(_CONSTANTS[key])
        raise ValueError(f"Unknown symbol '{node.id}'")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        val = _UNARY_OPS[type(node.op)](_eval_ast_node(node.operand))
        res = float(val)
        if not math.isfinite(res):
            raise ValueError("Result is not finite")
        return res
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent out of safe bounds")
        try:
            raw = _BIN_OPS[type(node.op)](left, right)
        except (ZeroDivisionError, OverflowError, ArithmeticError, ValueError, TypeError) as exc:
            raise ValueError(f"Math error: {exc}") from exc
        if isinstance(raw, complex):
            raise ValueError("Complex result is not supported")
        try:
            res = float(raw)
        except OverflowError as exc:
            raise ValueError(f"Math overflow: {exc}") from exc
        if not math.isfinite(res):
            raise ValueError("Result is not finite")
        return res
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn_name = node.func.id.lower()
        if fn_name not in _FUNCS:
            raise ValueError(f"Function '{node.func.id}' is not allowed")
        if node.keywords:
            raise ValueError("Keyword arguments not allowed")
        args = [_eval_ast_node(a) for a in node.args]
        try:
            if fn_name == "round":
                if len(args) == 1:
                    raw = round(args[0])
                elif len(args) == 2:
                    raw = round(args[0], int(args[1]))
                else:
                    raise ValueError("round() expects 1 or 2 arguments")
            else:
                raw = _FUNCS[fn_name](*args)
        except (ValueError, TypeError, OverflowError, ZeroDivisionError, ArithmeticError) as exc:
            raise ValueError(f"Function '{fn_name}' error: {exc}") from exc
        if isinstance(raw, complex):
            raise ValueError("Complex result is not supported")
        res = float(raw)
        if not math.isfinite(res):
            raise ValueError("Result is not finite")
        return res
    raise ValueError(f"Disallowed AST expression node: {type(node).__name__}")


def safe_calculate(expression: str) -> float:
    expr = expression.strip().replace("^", "**")
    if not expr or len(expr) > 256:
        raise ValueError("Invalid or overly long expression")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid expression syntax: {exc}") from exc
    val = _eval_ast_node(tree)
    if not math.isfinite(val):
        raise ValueError("Result is not finite")
    return round(val, 10)


def convert_units(value: float, from_unit: str, to_unit: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
        raise ValueError("Input value must be a finite number")
    val = float(value)
    u_from = from_unit.strip().lower()
    u_to = to_unit.strip().lower()

    if u_from in {"c", "f", "k"} and u_to in {"c", "f", "k"}:
        if u_from == "c":
            kelvin = val + 273.15
        elif u_from == "f":
            kelvin = (val - 32.0) * 5.0 / 9.0 + 273.15
        else:
            kelvin = val

        if u_to == "c":
            out = round(kelvin - 273.15, 6)
        elif u_to == "f":
            out = round((kelvin - 273.15) * 9.0 / 5.0 + 32.0, 6)
        else:
            out = round(kelvin, 6)
        if not math.isfinite(out):
            raise ValueError("Converted result is not finite")
        return out

    if u_from not in _LINEAR_UNITS or u_to not in _LINEAR_UNITS:
        raise ValueError(f"Unsupported unit conversion: {from_unit} -> {to_unit}")

    cat_a, factor_a = _LINEAR_UNITS[u_from]
    cat_b, factor_b = _LINEAR_UNITS[u_to]
    if cat_a != cat_b:
        raise ValueError(f"Incompatible unit categories: {cat_a} vs {cat_b}")
    out = round((val * factor_a) / factor_b, 8)
    if not math.isfinite(out):
        raise ValueError("Converted result is not finite")
    return out


def handle(intent: str, params: dict[str, Any], _ctx: Any) -> dict[str, Any]:
    if intent == "calc.eval":
        expr = str(params.get("expression") or params.get("expr") or "")
        value = safe_calculate(expr)
        return {"expression": expr, "value": value}
    if intent == "calc.convert":
        try:
            val = float(params.get("value", 0.0))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid numeric value: {exc}") from exc
        u_from = str(params.get("from_unit", ""))
        u_to = str(params.get("to_unit", ""))
        converted = convert_units(val, u_from, u_to)
        return {"value": val, "from_unit": u_from, "to_unit": u_to, "converted": converted}
    raise ValueError(f"Unsupported intent '{intent}' for quick_calc")
