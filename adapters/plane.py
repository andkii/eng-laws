#!/usr/bin/env python3
"""Switchyard tracker adapter for Plane (REST API v1). Design: docs/designs/switchyard.md section 6.3.

Reads one JSON request on stdin, writes one JSON response on stdout. Exit 1 on failure, 2 on a
refused request; the reason goes to stderr. Never prints the API key.

Environment (required): PLANE_API_KEY, PLANE_BASE_URL, PLANE_WORKSPACE_SLUG.
Environment (optional, defaults in brackets): SWYD_PLANE_READY_LABEL [agent-ready],
SWYD_PLANE_KIND_PREFIX [kind:], SWYD_PLANE_STATE_IN_PROGRESS [In Progress],
SWYD_PLANE_STATE_IN_REVIEW [Blocked/In Review], SWYD_PLANE_TASK_URL [unset: url is ""], a template
with {base}, {workspace}, {project}, {id} and {key}.

The request's `project` and `ref` are Plane ids (uuids); anything else is refused. `ready` means:
the ready label is present and the state's group is backlog or unstarted. A task with two or more
kind labels gets `kind` = the names joined by ",", which names no pipeline, so Switchyard refuses it.
"""
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html.parser import HTMLParser

SETTABLE = ("in_progress", "in_review")      # no Done, no closed: Switchyard cannot send them
READY_GROUPS = ("backlog", "unstarted")      # plus the ready label; in_progress/in_review are by name
CRITERIA_HEADING = "acceptance criteria"     # matched case-insensitively at the start of a heading


class Refused(Exception):
    pass


def setting(name, default):
    return os.environ.get(name) or default


def state_names():
    return {"in_progress": setting("SWYD_PLANE_STATE_IN_PROGRESS", "In Progress"),
            "in_review": setting("SWYD_PLANE_STATE_IN_REVIEW", "Blocked/In Review")}


HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
BLOCKS = HEADINGS + ("p", "div", "pre", "blockquote", "tr", "ul", "ol")


def is_criteria_heading(text):
    return text.lower().rstrip(" :").startswith(CRITERIA_HEADING)


class Sections(HTMLParser):
    """Splits a description into brief and criteria, one line per block element.

    Every block after a heading that starts with 'Acceptance criteria' is a criterion; a list item
    with a nested list is one criterion with the nested text appended. Everything else is the brief.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.brief, self.criteria = [], []
        self.in_criteria = False
        self.text = ""
        self.li_depth = 0

    def emit(self):
        line = " ".join(self.text.split())
        self.text = ""
        if line:
            (self.criteria if self.in_criteria else self.brief).append(line)

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            if self.li_depth == 0:
                self.emit()
            else:
                self.text += " "
            self.li_depth += 1
        elif tag == "br":
            self.text += " "
        elif tag in BLOCKS and self.li_depth == 0:
            self.emit()

    def handle_endtag(self, tag):
        if tag == "li" and self.li_depth:
            self.li_depth -= 1
            if self.li_depth == 0:
                self.emit()
        elif tag in HEADINGS and self.li_depth == 0:
            heading = " ".join(self.text.split())
            self.text = ""
            self.in_criteria = is_criteria_heading(heading)
            if heading and not self.in_criteria:
                self.brief.append(heading)
        elif tag in BLOCKS and self.li_depth == 0:
            self.emit()

    def handle_data(self, data):
        self.text += data


def split_description(description_html):
    parser = Sections()
    parser.feed(description_html or "")
    parser.close()
    parser.li_depth = 0
    parser.emit()
    return "\n".join(parser.brief), tuple(parser.criteria)


def to_task(item, ctx):
    labels = [ctx["labels"].get(label_id, "") for label_id in item.get("labels") or []]
    prefix = setting("SWYD_PLANE_KIND_PREFIX", "kind:")
    kinds = sorted(name[len(prefix):] for name in labels if name.startswith(prefix))
    brief, criteria = split_description(item.get("description_html"))
    key = f"{ctx['identifier']}-{item['sequence_id']}"
    template = os.environ.get("SWYD_PLANE_TASK_URL", "")
    return {
        "ref": item["id"],
        "key": key,
        "title": item["name"],
        "url": template.format(base=ctx["base"], workspace=ctx["workspace"], project=ctx["project"],
                               id=item["id"], key=key) if template else "",
        "state": ctx["states"][item["state"]]["name"],
        "kind": ",".join(kinds) or None,      # two or more kinds: a name no pipeline has
        "brief": brief,
        "criteria": list(criteria),
        "plan_approved": setting("SWYD_PLANE_READY_LABEL", "agent-ready") in labels,
    }


def select(items, state, ctx):
    """Tasks in an abstract state: ready, in_progress or in_review."""
    names = state_names()
    out = []
    for item in items:
        task = to_task(item, ctx)
        if state == "ready":
            if task["plan_approved"] and ctx["states"][item["state"]]["group"] in READY_GROUPS:
                out.append(task)
        elif task["state"] == names[state]:
            out.append(task)
    return out


class Plane:
    def __init__(self, project):
        self.base = os.environ["PLANE_BASE_URL"].rstrip("/")
        self.workspace = os.environ["PLANE_WORKSPACE_SLUG"]
        self.key = os.environ["PLANE_API_KEY"]
        self.project = project
        self.root = f"/api/v1/workspaces/{self.workspace}/projects/{project}"

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"X-API-Key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            raise RuntimeError(f"{method} {path}: HTTP {err.code}") from None
        except OSError as err:              # URLError, timeouts, connection errors
            raise RuntimeError(f"{method} {path}: {type(err).__name__}: {err}") from None
        return json.loads(raw) if raw else {}

    def pages(self, path):
        cursor, results = None, []
        while True:
            page = self.call("GET", f"{path}?per_page=100" + (f"&cursor={urllib.parse.quote(cursor, safe='')}" if cursor else ""))
            results.extend(page["results"])
            if not page.get("next_page_results"):
                return results
            cursor = page["next_cursor"]

    def context(self):
        return {
            "base": self.base, "workspace": self.workspace, "project": self.project,
            "identifier": self.call("GET", self.root + "/")["identifier"],
            "states": {s["id"]: {"name": s["name"], "group": s["group"]} for s in self.pages(self.root + "/states/")},
            "labels": {label["id"]: label["name"] for label in self.pages(self.root + "/labels/")},
        }


def text_to_html(body):
    """Plain text to Plane comment HTML: escaped, blank lines split paragraphs, newlines become <br>.
    Markdown is not rendered."""
    paragraphs = [p for p in body.split("\n\n") if p.strip()]
    return "".join("<p>" + html.escape(p).replace("\n", "<br>") + "</p>" for p in paragraphs)


def require_uuid(req, field):
    try:
        uuid.UUID(str(req.get(field)))
    except ValueError:
        raise Refused(f"{field} must be a Plane id (uuid)") from None


def handle(req):
    if not isinstance(req, dict):
        raise Refused("request must be a JSON object")
    op = req.get("op")
    if op == "set_state" and req.get("state") not in SETTABLE:
        raise Refused(f"set_state: state {req.get('state')!r} is not one of {SETTABLE}")
    if op == "list" and (not isinstance(req.get("states"), list) or not req["states"]
                         or any(s not in ("ready",) + SETTABLE for s in req["states"])):
        raise Refused(f"list: states must be a non-empty list of ready, in_progress, in_review, not {req.get('states')!r}")
    if op not in ("list", "fetch", "comment", "set_state"):
        raise Refused(f"unknown op {op!r}")
    require_uuid(req, "project")
    if op != "list":
        require_uuid(req, "ref")
    if op == "comment" and not isinstance(req.get("body"), str):
        raise Refused("comment: body must be a string")
    plane = Plane(req["project"])
    if op == "comment":
        plane.call("POST", f"{plane.root}/work-items/{req['ref']}/comments/", {"comment_html": text_to_html(req["body"])})
        return {}
    ctx = plane.context()
    if op == "list":       # one read of the project for every requested state (design section 6.3)
        items = plane.pages(plane.root + "/work-items/")
        return {"tasks": {state: select(items, state, ctx) for state in req["states"]}}
    if op == "fetch":
        return to_task(plane.call("GET", f"{plane.root}/work-items/{req['ref']}/"), ctx)
    target = state_names()[req["state"]]
    ids = [sid for sid, s in ctx["states"].items() if s["name"] == target]
    if len(ids) != 1:
        raise RuntimeError(f"set_state: expected one Plane state named {target!r}, found {len(ids)}")
    plane.call("PATCH", f"{plane.root}/work-items/{req['ref']}/", {"state": ids[0]})
    return {}


def main():
    try:
        print(json.dumps(handle(json.load(sys.stdin))))
    except Refused as err:
        print(f"plane adapter: refused: {err}", file=sys.stderr)
        return 2
    except (RuntimeError, KeyError, ValueError) as err:
        print(f"plane adapter: failed: {err!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
