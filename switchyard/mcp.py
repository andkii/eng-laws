"""Switchyard's MCP server: `python3 -m switchyard mcp`, stdio, standard library only. Design section 9.5.

A thin client of the running `switchyard serve`: every tool is one GET to its HTTP API, with the URL and token
from SWITCHYARD_URL and SWITCHYARD_TOKEN, or, when both are unset, from the endpoint file in the config's
state_dir (section 9.6), read again on each call. Messages are newline-delimited JSON-RPC on stdin and stdout; logs go
to stderr only (MCP specification 2026-07-28, transports/stdio). Claude Code 2.1.347 first sends
`server/discover`; the -32601 answer makes it fall back to `initialize` (research R§7.4).
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Literal

from . import config as config_module
from . import endpoint

SERVER_INFO = {"name": "switchyard", "version": "0.1"}
SHIPPED_PHASES = {"P1.6"}
TIMEOUT_S = 60                     # longer than `claude logs` (30 s) and a tracker fetch
config_path = config_module.DEFAULT_PATH       # set by main(); locates the endpoint file


class ApiError(RuntimeError):
    pass


# --- views over GET /api/state: the API keeps one state endpoint and the MCP server narrows it ---------------

def live(s):                       # Claude Code gives `status` only while the session's process exists (R§7.3)
    return s.get("status") is not None


def needs_you(s):
    return live(s) and (s.get("state") == "blocked" or s.get("status") == "waiting")


def by_project(mapping, args):
    project = args.get("project")
    return {p: v for p, v in mapping.items() if not project or p == project}


def view_overview(state, args):
    sessions = state["hand_sessions"]
    per_project = {}
    for p in state["projects"]:
        tasks, prs = state["tasks"].get(p["id"]), state["prs"].get(p["id"])
        per_project[p["id"]] = {
            "tasks": {k: len(v) for k, v in tasks.items()} if isinstance(tasks, dict) and "error" not in tasks else tasks,
            "open_prs": len(prs) if isinstance(prs, list) else prs,
            "failing_prs": [pr["number"] for pr in prs if pr["checks"] == "failing"] if isinstance(prs, list) else [],
        }
    return {"projects": per_project,
            "needs_you": [s for s in sessions if needs_you(s)],
            "busy_sessions": sum(1 for s in sessions if s.get("status") == "busy"),
            "not_running_sessions": sum(1 for s in sessions if not live(s) and s.get("state") not in ("done", "stopped", "failed")),
            "usage": state["usage"], "usage_limits": state["usage_limits"], "errors": state["errors"]}


def view_sessions(state, args):
    project = args.get("project")
    return [s for s in state["hand_sessions"] if not project or (s.get("project") or "other") == project]


def view_tasks(state, args):
    wanted = args.get("state")
    out = {}
    for p, tasks in by_project(state["tasks"], args).items():
        if isinstance(tasks, dict) and "error" not in tasks:
            tasks = {k: [{f: t[f] for f in ("ref", "key", "title", "url", "kind")} for t in v]
                     for k, v in tasks.items() if not wanted or k == wanted}
        out[p] = tasks
    return out


def view_prs(state, args):
    return by_project(state["prs"], args)


def view_usage(state, args):
    return {"usage": state["usage"], "usage_limits": state["usage_limits"]}


@dataclass(frozen=True)
class McpTool:
    name: str             # MCP tool name
    description: str      # shown to the model: what it returns, when to use it
    input_schema: dict    # JSON Schema of the arguments
    method: Literal["GET", "POST"]
    path: str             # API path template; arguments fill {placeholders} (URL-quoted)
    action: bool          # True: changes state; the API answers with a pending action (P2)
    phase: str            # phase that ships it
    view: Callable[[dict, dict], object] | None = None    # narrows the API's answer with the arguments


def schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


PROJECT = {"type": "string", "description": "project id from get_overview; omit for all projects"}
TOOLS = (
    McpTool("get_overview", "Start here. Per project: task counts by state, open PRs and the numbers of those with "
            "failing checks. Also the sessions that need the owner, busy and not-running session counts, plan usage "
            "against its ceilings, and source errors.", schema(), "GET", "/api/state", False, "P1.6", view_overview),
    McpTool("list_sessions", "Claude Code sessions the owner started by hand: name, project, state, status (present "
            "only while the process runs), waiting_for, started_at (unix ms) and id (background sessions only).",
            schema({"project": PROJECT}), "GET", "/api/state", False, "P1.6", view_sessions),
    McpTool("get_session_logs", "Recent terminal output of a running background session, by the id list_sessions "
            "gives. Fails for a session whose process is gone.", schema({"id": {"type": "string"}}, ["id"]),
            "GET", "/api/sessions/{id}/logs", False, "P1.6"),
    McpTool("list_tasks", "Tracker tasks per project in the states ready, in_progress and in_review: ref, key, title, "
            "url, kind. Use get_task for the brief and acceptance criteria.",
            schema({"project": PROJECT, "state": {"type": "string", "enum": ["ready", "in_progress", "in_review"]}}),
            "GET", "/api/state", False, "P1.6", view_tasks),
    McpTool("get_task", "One task with its brief, acceptance criteria, state and plan approval. `ref` is the ref "
            "list_tasks gives, not the key.", schema({"project": {"type": "string"}, "ref": {"type": "string"}},
                                                     ["project", "ref"]),
            "GET", "/api/tasks/{project}/{ref}", False, "P1.6"),
    McpTool("list_prs", "Open pull requests per project: number, title, url, branch, draft, checks (passing, "
            "failing, pending, none), review decision, updated_at.", schema({"project": PROJECT}),
            "GET", "/api/state", False, "P1.6", view_prs),
    McpTool("get_usage", "Plan usage per agent and window (five_hour, seven_day): used_pct, resets_at (unix s), "
            "source, observed_at; and the ceilings and maximum reading age Switchyard enforces.", schema(),
            "GET", "/api/state", False, "P1.6", view_usage),
)


def shipped():
    return [t for t in TOOLS if t.phase in SHIPPED_PHASES]


def locate():
    """URL and token of the running serve: the environment (the Ask box sets it), else the endpoint file."""
    url, token = os.environ.get("SWITCHYARD_URL"), os.environ.get("SWITCHYARD_TOKEN")
    if url and token:
        return url, token
    if url or token:
        raise ApiError("set both SWITCHYARD_URL and SWITCHYARD_TOKEN, or neither to use the endpoint file")
    try:
        state_dir = config_module.load(config_path).server.state_dir
    except config_module.ConfigError as err:
        raise ApiError(f"cannot find switchyard serve: invalid config: {err}") from None
    kept = endpoint.read(state_dir)
    if not kept:
        raise ApiError(f"no endpoint file at {endpoint.path(state_dir)}: start switchyard serve")
    return kept["url"], kept["token"]


def api_get(path):
    url, token = locate()
    req = urllib.request.Request(url.rstrip("/") + path, headers={"X-Switchyard-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
            return json.load(res)
    except urllib.error.HTTPError as err:
        with err:                    # the error is also the response; close its socket
            try:
                message = json.load(err).get("error")
            except (ValueError, AttributeError):
                message = None
        raise ApiError(f"HTTP {err.code}: {message or err.reason}") from None
    except (OSError, ValueError) as err:
        if isinstance(getattr(err, "reason", err), ConnectionRefusedError):
            raise ApiError(f"switchyard serve is not running at {url}") from None
        raise ApiError(f"switchyard serve did not answer at {url}: {err}") from None


def call_tool(tool, args):
    """Result of tools/call: one text block with JSON, or isError with the reason."""
    try:
        missing = [k for k in tool.input_schema["required"] if not isinstance(args.get(k), str) or not args[k]]
        unknown = sorted(set(args) - set(tool.input_schema["properties"]))
        if missing or unknown:
            raise ApiError(f"missing argument(s) {missing}" if missing else f"unknown argument(s) {unknown}")
        for key, value in args.items():
            spec = tool.input_schema["properties"][key]
            if not isinstance(value, str) or ("enum" in spec and value not in spec["enum"]):
                raise ApiError(f"argument {key} must be " + (f"one of {spec['enum']}" if "enum" in spec else "a string"))
        path = tool.path.format(**{k: urllib.parse.quote(v, safe="") for k, v in args.items()})
        body = api_get(path)
        value = tool.view(body, args) if tool.view else body
        return {"content": [{"type": "text", "text": json.dumps(value)}], "isError": False}
    except ApiError as err:
        return {"content": [{"type": "text", "text": str(err)}], "isError": True}


def handle(msg):
    """Response to one JSON-RPC message, or None for a notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "invalid request"}}
    if "id" not in msg:
        return None
    method, params = msg["method"], msg.get("params") or {}
    if not isinstance(params, dict) or (method == "tools/call" and not isinstance(params.get("arguments") or {}, dict)):
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "params and arguments must be objects"}}
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion"), "capabilities": {"tools": {}},
                  "serverInfo": SERVER_INFO}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.input_schema,
                             "annotations": {"readOnlyHint": not t.action}} for t in shipped()]}
    elif method == "tools/call":
        tool = next((t for t in shipped() if t.name == params.get("name")), None)
        if tool is None:
            return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": f"unknown tool {params.get('name')!r}"}}
        result = call_tool(tool, params.get("arguments") or {})
    else:
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def main(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            try:
                out = handle(msg)
            except Exception as err:         # one bad message must not end the session's only tool server
                print(f"switchyard mcp: {type(err).__name__}: {err}", file=sys.stderr)
                out = {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                       "error": {"code": -32603, "message": f"internal error: {type(err).__name__}"}}
        if out is not None:
            stdout.write(json.dumps(out) + "\n")
            stdout.flush()
    print("switchyard mcp: stdin closed", file=sys.stderr)
