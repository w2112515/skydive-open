"""Programmatic tool calling (PTC): let the planner write a short Python snippet that drives
the desktop API in one model turn (multi-step, loops, conditionals)."""
from __future__ import annotations

import signal
import threading
import time

SAFE_BUILTINS = {
    "range": range, "len": len, "min": min, "max": max, "int": int, "str": str, "float": float,
    "bool": bool, "abs": abs, "round": round, "enumerate": enumerate, "zip": zip,
    "list": list, "dict": dict, "tuple": tuple, "sum": sum, "print": print,
}


class DeskApi:
    """The only object `run_code` code can touch."""

    def __init__(self, desk):
        self._d = desk

    def click(self, x, y):
        self._d.click(float(x), float(y))

    def move(self, x, y):
        self._d.move_to(float(x), float(y))

    def type_text(self, text):
        self._d.type_text(str(text))

    def press(self, key):
        self._d.press(str(key))

    def scroll(self, dy):
        self._d.scroll(float(dy))

    def wait(self, ms):
        time.sleep(max(0.0, float(ms) / 1000.0))

    def wait_change(self, timeout: float = 6.0) -> bool:
        return bool(self._d.wait_for_change(timeout=float(timeout))[1])

    def size(self):
        return (self._d.width, self._d.height)


def run_code(desk, code: str, timeout: float = 20.0) -> dict:
    """Execute a planner-written snippet with restricted builtins and a wall-clock timeout."""
    ns = {"desk": DeskApi(desk), "result": None}
    t0 = time.time()
    err = None
    ok = True
    use_alarm = (threading.current_thread() is threading.main_thread()
                 and hasattr(signal, "SIGALRM"))
    old = None
    if use_alarm:
        def _timeout(*a):  # noqa: ANN001
            raise TimeoutError(f"run_code exceeded {timeout}s")
        old = signal.signal(signal.SIGALRM, _timeout)
        signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        exec(compile(code, "<planner-code>", "exec"), {"__builtins__": SAFE_BUILTINS}, ns)
    except Exception as exc:  # noqa: BLE001
        ok = False
        err = f"{type(exc).__name__}: {exc}"
    finally:
        if use_alarm:
            signal.setitimer(signal.ITIMER_REAL, 0)
            if old is not None:
                signal.signal(signal.SIGALRM, old)
    return {"ok": ok, "result": ns.get("result"), "error": err,
            "elapsed_s": round(time.time() - t0, 2)}
