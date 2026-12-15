"""Private Xvfb displays so headful Chromium instances stay isolated per worker."""
from __future__ import annotations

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
        if self._display is None:
            self._display = self._pick()
        num = self._display.lstrip(":")
        self.proc = subprocess.Popen(
            ["Xvfb", self._display, "-screen", "0", f"{self.width}x{self.height}x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        sock = Path(f"/tmp/.X11-unix/X{num}")
        for _ in range(100):
            if sock.exists():
                return self
            if self.proc.poll() is not None:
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
