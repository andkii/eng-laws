"""The Ask box: one `claude -p` session whose only tools are Switchyard's MCP tools. Design section 9.5.

Flags and stream-json shapes observed on Claude Code 2.1.347 (research R§7.4): inline --mcp-config with
--strict-mcp-config works under -p; --tools "" removes every built-in tool and keeps MCP tools; --allowedTools
lets the MCP tools run without a prompt; the MCP server inherits this process's environment; the prompt is
read from stdin, so question text is never parsed as a flag. Never --bare: it authenticates with an API key
only (`claude --help`), and Switchyard runs on the owner's subscription (C1).
"""
import collections
import json
import os
import signal
import subprocess
import sys
import threading
import uuid

PROMPT_FILE = os.path.join(os.path.dirname(__file__), "prompts", "ask.md")
PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MCP_PREFIX = "mcp__switchyard__"


def mcp_config():
    return json.dumps({"mcpServers": {"switchyard": {"command": sys.executable, "args": ["-m", "switchyard", "mcp"]}}})


def build_argv(claude_command, ask_config, system_prompt, conversation):
    argv = [claude_command, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--strict-mcp-config", "--mcp-config", mcp_config(),
            "--tools", "", "--allowedTools", MCP_PREFIX + "*",
            "--append-system-prompt", system_prompt,
            "--model", ask_config.model, "--max-turns", str(ask_config.max_turns)]
    return argv + (["--resume", conversation] if conversation else ["--session-id", str(uuid.uuid4())])


def child_env(url, token):
    env = dict(os.environ, SWITCHYARD_URL=url, SWITCHYARD_TOKEN=token)
    # `python3 -m switchyard mcp` must find this package from the empty Ask directory, installed or not.
    env["PYTHONPATH"] = os.pathsep.join(p for p in (PACKAGE_PARENT, os.environ.get("PYTHONPATH")) if p)
    return env


def events(line):
    """Page events from one stream-json line: text pieces, tool names, and the end of the run."""
    try:
        e = json.loads(line)
    except ValueError:
        return []
    kind = e.get("type")
    if kind == "stream_event":
        ev = e.get("event") or {}
        delta = ev.get("delta") or {}
        if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return [{"type": "text", "text": delta.get("text", "")}]
    elif kind == "assistant":
        return [{"type": "tool", "name": c.get("name", "").removeprefix(MCP_PREFIX)}
                for c in (e.get("message") or {}).get("content", []) if c.get("type") == "tool_use"]
    elif kind == "result":
        denied = [d.get("tool_name") for d in e.get("permission_denials") or []]
        error = None
        if e.get("is_error") or e.get("subtype") != "success":
            error = f"claude ended with {e.get('subtype')}"
        elif denied:                     # a denied tool call does not fail the run by itself (R§7.4)
            error = f"tool calls denied: {', '.join(denied)}"
        return [{"type": "done", "conversation": e.get("session_id"), "error": error}]
    return []


class Asker:
    """Runs an Ask and yields its page events. `lock` allows one at a time: the caller takes it before run()."""

    def __init__(self, claude_command, ask_config, state_dir, url, token):
        self.claude_command, self.config = claude_command, ask_config
        self.cwd = os.path.join(state_dir, "ask")       # empty directory: no project instructions load
        self.url, self.token = url, token
        with open(PROMPT_FILE, encoding="utf-8") as f:
            self.system_prompt = f.read()
        self.lock = threading.Lock()

    def run(self, text, conversation, cancel=None):
        """Page events of one Ask. Setting `cancel` (the page went away) kills claude at once, even while
        it is in a tool call and writes nothing."""
        argv = build_argv(self.claude_command, self.config, self.system_prompt, conversation)
        try:
            os.makedirs(self.cwd, mode=0o700, exist_ok=True)
            proc = subprocess.Popen(argv, cwd=self.cwd, env=child_env(self.url, self.token), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        except OSError as err:
            yield {"type": "done", "conversation": conversation, "error": f"cannot start claude: {err}"}
            return
        timed_out = threading.Event()
        cancel = cancel or threading.Event()
        finished = threading.Event()

        def kill():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:       # it ended on its own just now
                pass

        def on_timeout():
            timed_out.set()
            kill()

        def on_cancel():
            while not finished.is_set():
                if cancel.wait(0.25):
                    kill()
                    return

        timer = threading.Timer(self.config.seconds, on_timeout)
        threading.Thread(target=on_cancel, daemon=True).start()
        stderr_tail = collections.deque(maxlen=20)      # last lines only, however much claude writes

        def drain_stderr():
            for raw in proc.stderr:
                stderr_tail.append(raw.decode("utf-8", "replace").rstrip()[:300])

        drain = threading.Thread(target=drain_stderr, daemon=True)
        ended = False
        try:
            timer.start()
            drain.start()
            try:
                proc.stdin.write(text.encode())
                proc.stdin.close()
            except BrokenPipeError:              # claude exited at start; its exit status is reported below
                pass
            for raw in proc.stdout:
                for event in events(raw.decode("utf-8", "replace")):
                    ended = ended or event["type"] == "done"
                    yield event
        finally:
            timer.cancel()
            finished.set()
            if proc.poll() is None:              # the page went away, or the generator was closed early
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.wait()
            drain.join(5)
            proc.stdout.close()
            proc.stderr.close()
        if not ended:
            reason = (f"no answer within {self.config.seconds} s" if timed_out.is_set()
                      else f"claude exited {proc.returncode}: {' '.join(list(stderr_tail)[-3:])}")
            yield {"type": "done", "conversation": conversation, "error": reason}
