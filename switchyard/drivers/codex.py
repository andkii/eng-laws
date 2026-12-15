"""Codex driver. v1: usage probe only (design D7), through `codex app-server`, which `codex --help`
(0.169) labels experimental. A failed probe is an unknown reading, never zero (design D11).

Protocol: initialize, initialized, account/rateLimits/read. Observed on codex-cli 0.169.0: the result's
rateLimits.primary and .secondary each carry usedPercent, windowDurationMins (300 and 10080) and resetsAt (unix s).
A window is named by its duration, not its position. `codex` on PATH may be a launcher that starts the native
binary as a child (the npm package's bin/codex.js does), so the probe runs in its own process group and kills
the whole group.
"""
import contextlib
import json
import os
import queue
import signal
import subprocess
import threading
import time

from ..model import UsageReading

WINDOW_KEYS = ("primary", "secondary")
WINDOW_BY_MINUTES = {300: "five_hour", 10080: "seven_day"}


class CodexError(RuntimeError):
    pass


def parse_rate_limits(result, observed_at):
    limits = (result or {}).get("rateLimits")
    if not isinstance(limits, dict):
        raise CodexError("app-server: no rateLimits in the response")
    readings = []
    for key in WINDOW_KEYS:
        w = limits.get(key)
        if not w:
            continue
        try:
            window = WINDOW_BY_MINUTES.get(w["windowDurationMins"])
            if window is None:
                raise ValueError(f"{key}: unknown window of {w['windowDurationMins']} minutes")
            readings.append(UsageReading(agent="codex", window=window, used_pct=float(w["usedPercent"]),
                                         resets_at=int(w["resetsAt"]), source="codex_app_server",
                                         observed_at=observed_at))
        except (KeyError, TypeError, ValueError) as err:
            raise CodexError(f"app-server: unexpected rateLimits: {err!r}") from None
    return readings


def probe_usage(command="codex", timeout=20):
    try:
        proc = subprocess.Popen([command, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, start_new_session=True)
    except OSError as err:
        raise CodexError(f"app-server: {err}") from None
    lines = queue.Queue()
    reader = threading.Thread(target=lambda: [lines.put(line) for line in proc.stdout], daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout

    def send(message):
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def wait_for(request_id):
        while (left := deadline - time.monotonic()) > 0:
            try:
                line = lines.get(timeout=left)
            except queue.Empty:
                break
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") == request_id:
                if "error" in message:
                    raise CodexError(f"app-server: request {request_id} failed: {message['error']}")
                return message.get("result")
        raise CodexError(f"app-server: no answer to request {request_id} within {timeout}s")

    try:
        send({"method": "initialize", "id": 1,
              "params": {"clientInfo": {"name": "switchyard", "title": "switchyard", "version": "1"}}})
        wait_for(1)
        send({"method": "initialized", "params": {}})
        send({"method": "account/rateLimits/read", "id": 2})
        return parse_rate_limits(wait_for(2), int(time.time()))
    except (OSError, ValueError) as err:
        raise CodexError(f"app-server: {err}") from None
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)     # the launcher and any binary it started
        proc.wait()
        proc.stdin.close()
        reader.join(timeout=5)     # the pipe reaches EOF once every process holding it is gone
        proc.stdout.close()
