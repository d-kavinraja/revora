"""Development-only auto-reload supervisor for the Revora FastAPI backend.

Uvicorn's --reload implementation sends CTRL_C_EVENT to the shared Windows
console when a file changes. Windows delivers that event to every process in the
console (including the PowerShell launcher and its output pipeline), so the
reloader can be left without a replacement child and the backend disappears.

This helper keeps the same Uvicorn process but owns restarting it: it watches
the application source with watchfiles, asks Uvicorn to shut down with
CTRL_BREAK_EVENT in an isolated process group, and starts a fresh Uvicorn child.
It is only used by scripts/dev-backend.ps1; production never invokes it.
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from watchfiles import watch

_WATCHED_SUFFIXES = (".py", ".toml", ".ini", ".yaml", ".yml", ".json")


def _watch_filter(_change: object, path: str) -> bool:
    return path.endswith(_WATCHED_SUFFIXES)


class UvicornSupervisor:
    def __init__(
        self,
        *,
        app_dir: Path,
        app: str,
        host: str,
        port: int,
        watch_paths: list[Path],
        shutdown_timeout: float,
    ) -> None:
        self.app_dir = app_dir
        self.app = app
        self.host = host
        self.port = port
        self.watch_paths = watch_paths
        self.shutdown_timeout = shutdown_timeout

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._ignore_exit = False
        self._exit_code: int | None = None
        self._interrupted = False

    def _command(self) -> list[str]:
        return [
            sys.executable,
            "-m",
            "uvicorn",
            self.app,
            "--host",
            self.host,
            "--port",
            str(self.port),
        ]

    def _start(self) -> None:
        creationflags = 0
        extra: dict[str, object] = {}
        if os.name == "nt":
            # Keep Uvicorn out of the launcher's console process group so a
            # graceful Ctrl+Break cannot reach PowerShell or cmd.exe.
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            extra["start_new_session"] = True

        with self._lock:
            self._ignore_exit = False
            self._exit_code = None
            process = subprocess.Popen(
                self._command(),
                cwd=str(self.app_dir),
                creationflags=creationflags,
                **extra,
            )
            self._process = process

        print(f"[dev-reload] Uvicorn started (pid {process.pid})", flush=True)
        threading.Thread(
            target=self._monitor_exit,
            args=(process,),
            name="uvicorn-exit-monitor",
            daemon=True,
        ).start()

    def _monitor_exit(self, process: subprocess.Popen[bytes]) -> None:
        code = process.wait()
        with self._lock:
            if self._ignore_exit or self._process is not process:
                return
            self._exit_code = code
            self._stop_event.set()
        print(
            f"[dev-reload] Uvicorn exited unexpectedly (code {code}); exiting supervisor.",
            file=sys.stderr,
            flush=True,
        )

    def _stop(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._ignore_exit = True

        if process is not None and process.poll() is None:
            if os.name == "nt":
                try:
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                except (OSError, ValueError):
                    process.terminate()
            else:
                process.terminate()

            try:
                process.wait(timeout=self.shutdown_timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def _restart(self) -> None:
        self._stop()
        self._start()

    def run(self) -> int:
        self._start()
        print(
            "[dev-reload] watching " + ", ".join(str(p) for p in self.watch_paths),
            flush=True,
        )
        try:
            for changes in watch(
                *self.watch_paths,
                watch_filter=_watch_filter,
                debounce=250,
                step=50,
                stop_event=self._stop_event,
                raise_interrupt=True,
            ):
                if changes:
                    print(
                        f"[dev-reload] change detected ({len(changes)} path(s)); restarting Uvicorn.",
                        flush=True,
                    )
                    self._restart()
        except KeyboardInterrupt:
            self._interrupted = True
            print("[dev-reload] Ctrl+C received; stopping Uvicorn.", flush=True)
        finally:
            self._stop()

        if self._interrupted:
            return 0
        return self._exit_code or 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app-dir", default=".", help="Directory that contains the app package."
    )
    parser.add_argument(
        "--app", default="app.main:app", help="Uvicorn application import string."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--watch",
        action="append",
        default=None,
        help="Directory or file to watch; repeatable. Defaults to app.",
    )
    parser.add_argument("--shutdown-timeout", type=float, default=10.0)
    args = parser.parse_args()

    app_dir = Path(args.app_dir).resolve()
    if not app_dir.is_dir():
        parser.error(f"app directory does not exist: {app_dir}")

    watch_paths: list[Path] = []
    for raw in args.watch or ["app"]:
        path = Path(raw)
        if not path.is_absolute():
            path = app_dir / path
        if not path.exists():
            parser.error(f"watch path does not exist: {path}")
        watch_paths.append(path.resolve())

    supervisor = UvicornSupervisor(
        app_dir=app_dir,
        app=args.app,
        host=args.host,
        port=args.port,
        watch_paths=watch_paths,
        shutdown_timeout=args.shutdown_timeout,
    )
    return supervisor.run()


if __name__ == "__main__":
    raise SystemExit(main())
