"""Private Xvfb displays so headful Chromium instances stay isolated per worker."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path


class Xvfb:
    """Context manager: starts an Xvfb display and stops it on exit."""

    def __init__(self, width: int = 1366, height: int = 800, display: str | None = None):
        self.width = width
        self.height = height
        self._display = display
        self.proc: subprocess.Popen | None = None

    @property
    def display(self) -> str:
        assert self._display is not None
        return self._display

    @staticmethod
    def _pick() -> str:
        for n in range(90, 300):
            if not Path(f"/tmp/.X11-unix/X{n}").exists() and not Path(f"/tmp/.X{n}-lock").exists():
                return f":{n}"
        raise RuntimeError("no free X display number")

    def start(self) -> "Xvfb":
        if not shutil.which("Xvfb"):
            raise RuntimeError("Xvfb not found")
        if self._display is not None:
            self._launch([self._display])
            self._wait_socket(self._display.lstrip(":"))
            return self

        # 自动分配:让 Xvfb 自己挑空闲 display 并通过 -displayfd 回报,避免多进程同时抢同一个号
        r, w = os.pipe()
        try:
            self._launch(["-displayfd", str(w)], extra_fds=(w,))
            os.close(w)
            data = b""
            while b"\n" not in data and len(data) < 16:
                chunk = os.read(r, 16)
                if not chunk:
                    break
                data += chunk
            num = data.decode().strip()
            if not num:
                raise RuntimeError("Xvfb did not report a display number")
            self._display = f":{num}"
            self._wait_socket(num)
        finally:
            try:
                os.close(r)
            except OSError:
                pass
        return self

    def _launch(self, extra: list[str], extra_fds: tuple[int, ...] = ()) -> None:
        cmd = ["Xvfb", *extra, "-screen", "0", f"{self.width}x{self.height}x24", "-nolisten", "tcp"]
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, pass_fds=extra_fds,
        )

    def _wait_socket(self, num: str) -> None:
        sock = Path(f"/tmp/.X11-unix/X{num}")
        for _ in range(100):
            if sock.exists():
                return
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"Xvfb exited early (code {self.proc.returncode})")
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("Xvfb did not come up in 5s")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def __enter__(self) -> "Xvfb":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
