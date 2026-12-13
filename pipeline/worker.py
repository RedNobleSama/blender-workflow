"""Read progress from the isolated inference tools, and stop only our own children."""

from __future__ import annotations

import os
import signal
import subprocess
import time

from .prepare import ROOT
from .progress import measure


class StopRequested(Exception):
    """Cooperative cancellation, including detaching from a remote job."""


def _terminate(process):
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run(args, stage, log_path, timeout, update, check):
    """Tail a regular file, so a stalled or chatty child can't deadlock the worker."""
    check()
    deadline = time.monotonic() + timeout
    with log_path.open("ab") as log, log_path.open("rb") as reader:
        reader.seek(0, 2)
        pending = b""
        process = subprocess.Popen(
            args,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUNBUFFERED": "1"},
        )
        try:
            while True:
                check()
                try:
                    code = process.wait(timeout=0.16)
                except subprocess.TimeoutExpired:
                    code = None
                if code is None and time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(args, timeout)
                data = pending + reader.read()
                parts = data.replace(b"\r", b"\n").split(b"\n")
                pending = parts.pop()[-8192:] if code is None else b""
                latest = None
                for line in parts:
                    event = measure(stage, line.decode("utf-8", "replace").strip())
                    if event:
                        latest = event
                if latest:
                    update(latest)
                if code is not None:
                    break
        finally:
            _terminate(process)
    if code:
        lines = log_path.read_text(errors="replace").strip().splitlines()
        detail = next(
            (s for s in reversed(lines) if "Error:" in s), lines[-1] if lines else f"退出码 {code}"
        )
        raise RuntimeError(f"{detail[:320]}（详见 run.log）")
