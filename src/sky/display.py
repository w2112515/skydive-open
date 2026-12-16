"""Private Xvfb display lifecycle with process-group reaping and stale lock cleanup."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path


class Xvfb:
    """Context manager: starts an isolated Xvfb display and reaps its entire process group on exit."""

    def __init__(self, width: int = 1366, height: int = 768, display: str | None = None,
                 *, socket_dir: str | Path = "/tmp/.X11-unix"):
        self.width = int(width)
        self.height = int(height)
        self._display = display
        self.socket_dir = Path(socket_dir)
        self.proc: subprocess.Popen | None = None

    @property
    def display(self) -> str:
        assert self._display is not None
        return self._display

    @staticmethod
    def _clean_stale_lock(num: str) -> None:
        lock = Path(f"/tmp/.X{num}-lock")
        sock = Path(f"/tmp/.X11-unix/X{num}")
        if lock.exists():
            try:
                pid_txt = lock.read_text(encoding="utf-8", errors="ignore").strip()
                pid = int(pid_txt) if pid_txt.isdigit() else -1
                alive = False
                if pid > 0:
                    try:
                        os.kill(pid, 0)
                        alive = True
                    except ProcessLookupError:
                        alive = False
                    except PermissionError:
                        alive = True
                if not alive:
                    lock.unlink(missing_ok=True)
                    sock.unlink(missing_ok=True)
            except OSError:
                pass

    def start(self) -> "Xvfb":
        if not shutil.which("Xvfb"):
            raise RuntimeError("Xvfb not found")
        if self._display is not None:
            num = self._display.lstrip(":").split(".")[0]
            self._clean_stale_lock(num)
            self._launch([self._display])
            self._wait_socket(num)
            return self

        r, w = os.pipe()
        try:
            self._launch(["-displayfd", str(w)], extra_fds=(w,))
            os.close(w)
            w = -1
            data = b""
            while b"\n" not in data and len(data) < 16:
                chunk = os.read(r, 16)
                if not chunk:
                    break
                data += chunk
            num = data.decode().strip()
            if not num:
                self.stop()
                raise RuntimeError("Xvfb did not report a display number")
            self._display = f":{num}"
            self._wait_socket(num)
        finally:
            if w >= 0:
                try:
                    os.close(w)
                except OSError:
                    pass
            try:
                os.close(r)
            except OSError:
                pass
        return self

    def _launch(self, extra: list[str], extra_fds: tuple[int, ...] = ()) -> None:
        cmd = [
            "Xvfb", *extra,
            "-screen", "0", f"{self.width}x{self.height}x24",
            "-nolisten", "tcp",
            "-ac",
        ]
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            pass_fds=extra_fds,
            start_new_session=True,
        )

    def _wait_socket(self, num: str) -> None:
        sock = self.socket_dir / f"X{num}"
        for _ in range(100):
            if sock.exists():
                return
            if self.proc is not None and self.proc.poll() is not None:
                raise RuntimeError(f"Xvfb exited early (code {self.proc.returncode})")
            time.sleep(0.03)
        self.stop()
        raise RuntimeError("Xvfb did not come up in 3s")

    def stop(self) -> None:
        num = self._display.lstrip(":").split(".")[0] if self._display else None
        if self.proc is not None:
            if self.proc.poll() is None:
                try:
                    os.killpg(self.proc.pid, signal.SIGTERM)
                except OSError:
                    self.proc.terminate()
                try:
                    self.proc.wait(timeout=2.5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(self.proc.pid, signal.SIGKILL)
                    except OSError:
                        self.proc.kill()
                    try:
                        self.proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass
            self.proc = None
        if num is not None:
            self._clean_stale_lock(num)

    def __enter__(self) -> "Xvfb":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
