"""Safe AST-whitelist Programmatic Tool Calling (PTC) interpreter.

Eliminates `exec()` / `eval()` completely, enforces strict value-size memory caps against
exponential string/list amplification DoS, supports keyword arguments on `desk.*` calls,
and polls `should_interrupt()` before every desktop call for <200ms full-duplex abort.
"""
from __future__ import annotations

import ast
import operator
import time
from typing import Any, Callable


class SecurityError(PermissionError):
    """Raised when planner-generated PTC code violates the AST sandbox or resource limits."""


class InterruptedActionError(RuntimeError):
    """Raised when the 120ms spindle interrupts an active multi-step `run_code` sequence."""


ALLOWED_DESK_METHODS = frozenset({
    "click", "click_box",
    "double_click", "double_click_box",
    "right_click", "right_click_box",
    "hover", "hover_box",
    "drag", "drag_box_to_box",
    "move", "type_text", "clear_focused_input", "press",
    "scroll", "wait", "wait_change", "size",
    "clipboard", "read_clipboard", "write_clipboard",
})
_ALLOWED_DESK_METHODS = ALLOWED_DESK_METHODS

_SAFE_FUNCS: dict[str, Callable[..., Any]] = {
    "len": len, "min": min, "max": max, "int": int, "str": str,
    "float": float, "bool": bool, "abs": abs, "round": round,
    "sum": sum, "list": list, "dict": dict, "tuple": tuple,
}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}

_CMP_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}

MAX_LOOP_ITERS = 40
MAX_OPS = 250
MAX_STR_LEN = 16384
MAX_COLLECTION_LEN = 256
MAX_NESTING_DEPTH = 3
MAX_INT_BITS = 128


def _enforce_value_bounds(val: Any, _depth: int = 0) -> Any:
    """Hard memory guard preventing `s = s + s`, `'a' * 10**9`, or deep reference-tree OOM attacks."""
    if _depth > MAX_NESTING_DEPTH:
        raise SecurityError(f"container nesting depth exceeds sandbox limit {MAX_NESTING_DEPTH}")
    if isinstance(val, (str, bytes)):
        if len(val) > MAX_STR_LEN:
            raise SecurityError(f"string length {len(val)} exceeds sandbox limit {MAX_STR_LEN}")
    elif isinstance(val, int) and not isinstance(val, bool):
        if val.bit_length() > MAX_INT_BITS:
            raise SecurityError(f"integer bit-length exceeds sandbox limit {MAX_INT_BITS}")
    elif isinstance(val, (list, tuple, set)):
        if len(val) > MAX_COLLECTION_LEN:
            raise SecurityError(f"collection size {len(val)} exceeds sandbox limit {MAX_COLLECTION_LEN}")
        for item in val:
            _enforce_value_bounds(item, _depth + 1)
    elif isinstance(val, dict):
        if len(val) > MAX_COLLECTION_LEN:
            raise SecurityError(f"collection size {len(val)} exceeds sandbox limit {MAX_COLLECTION_LEN}")
        for k, v in val.items():
            _enforce_value_bounds(k, _depth + 1)
            _enforce_value_bounds(v, _depth + 1)
    return val


def _safe_apply_binop(op_type: type[ast.operator], left: Any, right: Any) -> Any:
    fn = _BIN_OPS.get(op_type)
    if fn is None:
        raise SecurityError(f"unsupported binary op: {op_type.__name__}")
    # Pre-check sequence repetition BEFORE allocating memory!
    if op_type is ast.Mult:
        if isinstance(left, (str, bytes, list, tuple)) and isinstance(right, int):
            limit = MAX_STR_LEN if isinstance(left, (str, bytes)) else MAX_COLLECTION_LEN
            if right > 0 and len(left) * right > limit:
                raise SecurityError("sequence multiplication exceeds sandbox memory limit")
        elif isinstance(right, (str, bytes, list, tuple)) and isinstance(left, int):
            limit = MAX_STR_LEN if isinstance(right, (str, bytes)) else MAX_COLLECTION_LEN
            if left > 0 and len(right) * left > limit:
                raise SecurityError("sequence multiplication exceeds sandbox memory limit")
    elif op_type is ast.Add:
        if isinstance(left, (str, bytes)) and isinstance(right, (str, bytes)):
            if len(left) + len(right) > MAX_STR_LEN:
                raise SecurityError("string concatenation exceeds sandbox memory limit")
        elif isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
            if len(left) + len(right) > MAX_COLLECTION_LEN:
                raise SecurityError("collection concatenation exceeds sandbox memory limit")
    return _enforce_value_bounds(fn(left, right))


def _arg(args: list[Any], kwargs: dict[str, Any], pos: int, *names: str, default: Any = ...) -> Any:
    if pos < len(args):
        return args[pos]
    for nm in names:
        if nm in kwargs:
            return kwargs[nm]
    if default is not ...:
        return default
    label = "/".join(names) if names else f"arg[{pos}]"
    raise TypeError(f"missing required argument: {label}")


class _DeskProxy:
    """Opaque capability handle; stores desktop in a closure, zero attributes exposed on `self`."""

    __slots__ = ("_call",)

    def __init__(self, desk: Any, should_interrupt: Callable[[], bool] | None = None):
        def _dispatch(method: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
            if method not in _ALLOWED_DESK_METHODS:
                raise SecurityError(f"desk.{method} is not permitted")
            if should_interrupt is not None and should_interrupt():
                raise InterruptedActionError("spindle interrupted run_code sequence")
            if method == "click":
                x = float(_arg(args, kwargs, 0, "x"))
                y = float(_arg(args, kwargs, 1, "y"))
                raw_btn = _arg(args, kwargs, 2, "button", default=1)
                btn = 3 if str(raw_btn).lower() == "right" else (2 if str(raw_btn).lower() == "middle" else int(raw_btn))
                clicks = int(_arg(args, kwargs, 3, "clicks", default=1))
                try:
                    return desk.click(x, y, button=btn, clicks=clicks)
                except TypeError:
                    return desk.click(x, y, button=btn)
            if method == "double_click":
                x = float(_arg(args, kwargs, 0, "x"))
                y = float(_arg(args, kwargs, 1, "y"))
                return desk.double_click(x, y)
            if method == "double_click_box":
                b = _arg(args, kwargs, 0, "box", "box_01")
                if hasattr(desk, "double_click_box"):
                    return desk.double_click_box(b)
                cx = (float(b["left"]) + float(b["right"])) * 0.5 * desk.width
                cy = (float(b["top"]) + float(b["bottom"])) * 0.5 * desk.height
                return desk.double_click(cx, cy)
            if method == "right_click":
                x = float(_arg(args, kwargs, 0, "x"))
                y = float(_arg(args, kwargs, 1, "y"))
                if hasattr(desk, "right_click"):
                    return desk.right_click(x, y)
                return desk.click(x, y, button=3)
            if method == "right_click_box":
                b = _arg(args, kwargs, 0, "box", "box_01")
                if hasattr(desk, "right_click_box"):
                    return desk.right_click_box(b)
                cx = (float(b["left"]) + float(b["right"])) * 0.5 * desk.width
                cy = (float(b["top"]) + float(b["bottom"])) * 0.5 * desk.height
                return desk.right_click(cx, cy) if hasattr(desk, "right_click") else desk.click(cx, cy, button=3)
            if method == "hover":
                x = float(_arg(args, kwargs, 0, "x"))
                y = float(_arg(args, kwargs, 1, "y"))
                if hasattr(desk, "hover"):
                    return desk.hover(x, y)
                fn_m = getattr(desk, "move_to", None) or getattr(desk, "move")
                return fn_m(x, y)
            if method == "hover_box":
                b = _arg(args, kwargs, 0, "box", "box_01")
                if hasattr(desk, "hover_box"):
                    return desk.hover_box(b)
                cx = (float(b["left"]) + float(b["right"])) * 0.5 * desk.width
                cy = (float(b["top"]) + float(b["bottom"])) * 0.5 * desk.height
                return desk.hover(cx, cy) if hasattr(desk, "hover") else desk.move_to(cx, cy)
            if method == "drag":
                x1 = float(_arg(args, kwargs, 0, "x1"))
                y1 = float(_arg(args, kwargs, 1, "y1"))
                x2 = float(_arg(args, kwargs, 2, "x2"))
                y2 = float(_arg(args, kwargs, 3, "y2"))
                dur = _arg(args, kwargs, 4, "duration", default=None)
                dur_f = float(dur) if dur is not None else None
                return desk.drag(x1, y1, x2, y2, duration=dur_f)
            if method == "drag_box_to_box":
                fb = _arg(args, kwargs, 0, "from_box")
                tb = _arg(args, kwargs, 1, "to_box")
                dur = _arg(args, kwargs, 2, "duration", default=None)
                dur_f = float(dur) if dur is not None else None
                return desk.drag_box_to_box(fb, tb, duration=dur_f)
            if method == "click_box":
                b = _arg(args, kwargs, 0, "box", "box_01")
                raw_btn = _arg(args, kwargs, 1, "button", default=1)
                btn = 3 if str(raw_btn).lower() == "right" else (2 if str(raw_btn).lower() == "middle" else int(raw_btn))
                clicks = int(_arg(args, kwargs, 2, "clicks", default=1))
                if hasattr(desk, "click_box"):
                    try:
                        return desk.click_box(b, button=btn, clicks=clicks)
                    except TypeError:
                        return desk.click_box(b)
                cx = (float(b["left"]) + float(b["right"])) * 0.5 * desk.width
                cy = (float(b["top"]) + float(b["bottom"])) * 0.5 * desk.height
                return desk.click(cx, cy, button=btn)
            if method == "move":
                x = float(_arg(args, kwargs, 0, "x"))
                y = float(_arg(args, kwargs, 1, "y"))
                fn = getattr(desk, "move_to", None) or getattr(desk, "move")
                return fn(x, y)
            if method == "clear_focused_input":
                if hasattr(desk, "clear_focused_input"):
                    return desk.clear_focused_input()
                desk.press("ctrl+a")
                return desk.press("BackSpace")
            if method == "type_text":
                txt = _enforce_value_bounds(str(_arg(args, kwargs, 0, "text")))
                clear_first = bool(_arg(args, kwargs, 1, "clear_first", default=False))
                if clear_first:
                    if hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    else:
                        desk.press("ctrl+a")
                        desk.press("BackSpace")
                return desk.type_text(txt)
            if method == "press":
                key = str(_arg(args, kwargs, 0, "key"))
                return desk.press(key)
            if method == "scroll":
                default_dy = 0.0 if ("dx" in kwargs) else 400.0
                dy = float(_arg(args, kwargs, 0, "dy", "amount", default=default_dy))
                dx = float(_arg(args, kwargs, 1, "dx", default=0.0))
                sx_raw = _arg(args, kwargs, 2, "x", default=None)
                sy_raw = _arg(args, kwargs, 3, "y", default=None)
                sx = float(sx_raw) if sx_raw is not None else None
                sy = float(sy_raw) if sy_raw is not None else None
                try:
                    return desk.scroll(dy, dx=dx, x=sx, y=sy)
                except TypeError:
                    return desk.scroll(dy)
            if method == "wait":
                ms = max(0.0, min(5000.0, float(_arg(args, kwargs, 0, "ms", "milliseconds", default=250.0))))
                end = time.time() + ms / 1000.0
                while time.time() < end:
                    if should_interrupt is not None and should_interrupt():
                        raise InterruptedActionError("spindle interrupted wait")
                    time.sleep(min(0.05, max(0.0, end - time.time())))
                return None
            if method == "wait_change":
                to = float(_arg(args, kwargs, 0, "timeout", default=4.0))
                res = desk.wait_for_change(timeout=max(0.1, min(10.0, to)))
                return bool(res[1])
            if method == "size":
                return (int(desk.width), int(desk.height))
            if method == "clipboard":
                if args or "text" in kwargs:
                    val = _enforce_value_bounds(str(_arg(args, kwargs, 0, "text")))
                    return desk.write_clipboard(val) if hasattr(desk, "write_clipboard") else None
                return _enforce_value_bounds(desk.read_clipboard() if hasattr(desk, "read_clipboard") else "")
            if method == "read_clipboard":
                return _enforce_value_bounds(desk.read_clipboard() if hasattr(desk, "read_clipboard") else "")
            if method == "write_clipboard":
                val = _enforce_value_bounds(str(_arg(args, kwargs, 0, "text")))
                return desk.write_clipboard(val) if hasattr(desk, "write_clipboard") else None
            raise SecurityError(f"unhandled method: {method}")

        object.__setattr__(self, "_call", _dispatch)

    def invoke(self, method: str, args: list[Any], kwargs: dict[str, Any]) -> Any:
        return object.__getattribute__(self, "_call")(method, args, kwargs)


def validate_ast(tree: ast.AST) -> None:
    """Static AST security audit before executing a single instruction."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef, ast.Lambda, ast.Global, ast.Nonlocal, ast.Delete,
                             ast.Try, ast.With, ast.AsyncWith, ast.Raise, ast.Yield, ast.YieldFrom,
                             ast.Await, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            raise SecurityError(f"disallowed syntax construct: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise SecurityError(f"private identifier access blocked: {node.id!r}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise SecurityError(f"private attribute access blocked: {node.attr!r}")
        if isinstance(node, ast.Constant):
            _enforce_value_bounds(node.value)


class _SafeInterpreter:
    def __init__(self, desk_proxy: _DeskProxy, deadline: float,
                 should_interrupt: Callable[[], bool] | None = None):
        self.desk_proxy = desk_proxy
        self.deadline = deadline
        self.should_interrupt = should_interrupt
        self.env: dict[str, Any] = {"result": None}
        self.ops = 0
        self.actions_executed = 0
        self.committed_trace: list[str] = []

    def _tick(self) -> None:
        self.ops += 1
        if self.ops > MAX_OPS:
            raise RuntimeError(f"run_code exceeded {MAX_OPS} AST operations")
        if time.time() > self.deadline:
            raise TimeoutError("run_code wall-clock timeout exceeded")
        if self.should_interrupt is not None and self.should_interrupt():
            raise InterruptedActionError("spindle interrupted run_code")

    def exec_block(self, stmts: list[ast.stmt]) -> str | None:
        for st in stmts:
            sig = self.exec_stmt(st)
            if sig in ("break", "continue"):
                return sig
        return None

    def exec_stmt(self, node: ast.stmt) -> str | None:
        self._tick()
        if isinstance(node, ast.Expr):
            self.eval_expr(node.value)
            return None
        if isinstance(node, ast.Pass):
            return None
        if isinstance(node, ast.Break):
            return "break"
        if isinstance(node, ast.Continue):
            return "continue"
        if isinstance(node, ast.Assign):
            val = _enforce_value_bounds(self.eval_expr(node.value))
            for tgt in node.targets:
                self._assign(tgt, val)
            return None
        if isinstance(node, ast.AugAssign):
            if not isinstance(node.target, ast.Name) or node.target.id == "desk":
                raise SecurityError("invalid augmented assignment target")
            cur = self.env.get(node.target.id, 0)
            rhs = self.eval_expr(node.value)
            self.env[node.target.id] = _safe_apply_binop(type(node.op), cur, rhs)
            return None
        if isinstance(node, ast.If):
            branch = node.body if self.eval_expr(node.test) else node.orelse
            return self.exec_block(branch)
        if isinstance(node, ast.For):
            iterable = self.eval_expr(node.iter)
            items = list(iterable)
            if len(items) > MAX_LOOP_ITERS:
                raise RuntimeError(f"for-loop exceeds {MAX_LOOP_ITERS} iterations")
            for it in items:
                self._assign(node.target, it)
                sig = self.exec_block(node.body)
                if sig == "break":
                    break
            return None
        if isinstance(node, ast.While):
            iters = 0
            while self.eval_expr(node.test):
                iters += 1
                if iters > MAX_LOOP_ITERS:
                    raise RuntimeError(f"while-loop exceeds {MAX_LOOP_ITERS} iterations")
                sig = self.exec_block(node.body)
                if sig == "break":
                    break
            return None
        raise SecurityError(f"unsupported statement: {type(node).__name__}")

    def _assign(self, target: ast.expr, val: Any) -> None:
        _enforce_value_bounds(val)
        if isinstance(target, ast.Name):
            if target.id == "desk" or target.id.startswith("_"):
                raise SecurityError(f"cannot assign to {target.id!r}")
            self.env[target.id] = val
            return
        if isinstance(target, (ast.Tuple, ast.List)):
            seq = list(val)
            if len(seq) != len(target.elts):
                raise ValueError("unpacking length mismatch")
            for t, v in zip(target.elts, seq):
                self._assign(t, v)
            return
        if isinstance(target, ast.Subscript):
            container = self.eval_expr(target.value)
            key = self.eval_expr(target.slice)
            if not isinstance(container, (list, dict)):
                raise SecurityError("subscript assignment only allowed on list/dict")
            if isinstance(container, dict) and key not in container and len(container) >= MAX_COLLECTION_LEN:
                raise SecurityError("dict size limit exceeded")
            container[key] = val
            return
        raise SecurityError("unsupported assignment target")

    def eval_expr(self, node: ast.expr) -> Any:
        self._tick()
        if isinstance(node, ast.Constant):
            return _enforce_value_bounds(node.value)
        if isinstance(node, ast.Name):
            if node.id == "desk":
                return self.desk_proxy
            if node.id in self.env:
                return self.env[node.id]
            raise NameError(f"undefined variable: {node.id!r}")
        if isinstance(node, ast.List):
            if len(node.elts) > MAX_COLLECTION_LEN:
                raise SecurityError("list literal exceeds limit")
            return [self.eval_expr(e) for e in node.elts]
        if isinstance(node, ast.Tuple):
            if len(node.elts) > MAX_COLLECTION_LEN:
                raise SecurityError("tuple literal exceeds limit")
            return tuple(self.eval_expr(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            if len(node.keys) > MAX_COLLECTION_LEN:
                raise SecurityError("dict literal exceeds limit")
            return {self.eval_expr(k): self.eval_expr(v)
                    for k, v in zip(node.keys, node.values) if k is not None}
        if isinstance(node, ast.UnaryOp):
            fn = _UNARY_OPS.get(type(node.op))
            if fn is None:
                raise SecurityError(f"unsupported unary op: {type(node.op).__name__}")
            return _enforce_value_bounds(fn(self.eval_expr(node.operand)))
        if isinstance(node, ast.BinOp):
            return _safe_apply_binop(type(node.op), self.eval_expr(node.left), self.eval_expr(node.right))
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                res: Any = True
                for v in node.values:
                    res = self.eval_expr(v)
                    if not res:
                        return res
                return res
            if isinstance(node.op, ast.Or):
                res = False
                for v in node.values:
                    res = self.eval_expr(v)
                    if res:
                        return res
                return res
        if isinstance(node, ast.Compare):
            left = self.eval_expr(node.left)
            for op, comp in zip(node.ops, node.comparators):
                fn = _CMP_OPS.get(type(op))
                if fn is None:
                    raise SecurityError(f"unsupported comparison: {type(op).__name__}")
                right = self.eval_expr(comp)
                if not fn(left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return self.eval_expr(node.body) if self.eval_expr(node.test) else self.eval_expr(node.orelse)
        if isinstance(node, ast.Subscript):
            container = self.eval_expr(node.value)
            if isinstance(node.slice, ast.Slice):
                lo = self.eval_expr(node.slice.lower) if node.slice.lower else None
                hi = self.eval_expr(node.slice.upper) if node.slice.upper else None
                st = self.eval_expr(node.slice.step) if node.slice.step else None
                return _enforce_value_bounds(container[slice(lo, hi, st)])
            key = self.eval_expr(node.slice)
            return _enforce_value_bounds(container[key])
        if isinstance(node, ast.Call):
            return self._eval_call(node)
        raise SecurityError(f"disallowed expression: {type(node).__name__}")

    def _eval_call(self, node: ast.Call) -> Any:
        if any(kw.arg is None for kw in node.keywords):
            raise SecurityError("**kwargs unpacking is disallowed")
        args = [self.eval_expr(a) for a in node.args]
        kwargs = {kw.arg: self.eval_expr(kw.value) for kw in node.keywords if kw.arg}
        if isinstance(node.func, ast.Name):
            fname = node.func.id
            if fname == "range":
                r = range(*[int(x) for x in args])
                if len(r) > MAX_LOOP_ITERS:
                    raise RuntimeError(f"range() size {len(r)} exceeds limit {MAX_LOOP_ITERS}")
                return r
            if fname == "enumerate":
                seq = list(args[0])
                if len(seq) > MAX_LOOP_ITERS:
                    raise RuntimeError("enumerate() exceeds loop limit")
                return list(enumerate(seq))
            if fname == "zip":
                return list(zip(*args))[:MAX_LOOP_ITERS]
            fn = _SAFE_FUNCS.get(fname)
            if fn is None:
                raise SecurityError(f"call to {fname}() is blocked")
            return _enforce_value_bounds(fn(*args, **kwargs))
        if isinstance(node.func, ast.Attribute):
            owner = self.eval_expr(node.func.value)
            attr = node.func.attr
            if attr.startswith("_"):
                raise SecurityError(f"private method call blocked: {attr!r}")
            if isinstance(owner, _DeskProxy):
                res_call = owner.invoke(attr, args, kwargs)
                self.actions_executed += 1
                if len(self.committed_trace) < 16:
                    arg_hint = ""
                    if attr == "press" and args:
                        arg_hint = f"({str(args[0])[:20]})"
                    elif attr in ("click", "double_click", "right_click", "hover", "move") and len(args) >= 2:
                        try:
                            arg_hint = f"({int(round(float(args[0])))},{int(round(float(args[1])))})"
                        except (TypeError, ValueError):
                            arg_hint = ""
                    self.committed_trace.append(f"{attr}{arg_hint}")
                return res_call
            if isinstance(owner, str) and attr in ("strip", "lower", "upper", "startswith", "endswith", "find", "replace", "split"):
                return _enforce_value_bounds(getattr(owner, attr)(*args, **kwargs))
            if isinstance(owner, dict) and attr in ("get", "keys", "values", "items"):
                res = getattr(owner, attr)(*args, **kwargs)
                if attr in ("keys", "values", "items"):
                    res = list(res)
                return _enforce_value_bounds(res)
            if isinstance(owner, list) and attr in ("append",):
                if len(owner) >= MAX_COLLECTION_LEN:
                    raise SecurityError("list size limit exceeded")
                return owner.append(*args)
            raise SecurityError(f"method {attr}() on {type(owner).__name__} is blocked")
        raise SecurityError("arbitrary callable invocation blocked")


def run_code(desk: Any, code: str, timeout: float = 20.0,
             should_interrupt: Callable[[], bool] | None = None) -> dict:
    """Execute a planner-written snippet inside the zero-exec AST whitelist sandbox."""
    t0 = time.time()
    interp: _SafeInterpreter | None = None
    try:
        if len(code) > MAX_STR_LEN:
            raise SecurityError("run_code script source exceeds size limit")
        tree = ast.parse(code, filename="<ptc>", mode="exec")
        validate_ast(tree)
        proxy = _DeskProxy(desk, should_interrupt=should_interrupt)
        interp = _SafeInterpreter(proxy, deadline=t0 + max(0.5, float(timeout)),
                                  should_interrupt=should_interrupt)
        interp.exec_block(tree.body)
        return {
            "ok": True,
            "result": interp.env.get("result"),
            "actions": interp.actions_executed,
            "committed_actions": list(interp.committed_trace),
            "interrupted": False,
            "error": None,
            "elapsed_s": round(time.time() - t0, 3),
        }
    except InterruptedActionError as exc:
        return {
            "ok": False,
            "result": None,
            "actions": interp.actions_executed if interp is not None else 0,
            "committed_actions": list(interp.committed_trace) if interp is not None else [],
            "interrupted": True,
            "error": f"InterruptedActionError: {exc}",
            "elapsed_s": round(time.time() - t0, 3),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "result": None,
            "interrupted": False,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_s": round(time.time() - t0, 3),
        }
