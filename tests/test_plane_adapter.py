"""Tests for the Plane tracker adapter (switchyard/adapters/plane.py), without network.

The live check against a Plane project is recorded in docs/research/agent-orchestrators.md (P0).
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import unittest

ADAPTERS = os.path.join(os.path.dirname(__file__), "..", "switchyard", "adapters")
sys.path.insert(0, ADAPTERS)

import plane  # noqa: E402

CTX = {
    "base": "https://plane.example", "workspace": "ws", "project": "p1", "identifier": "EX",
    "states": {"s-todo": {"name": "Todo", "group": "unstarted"},
               "s-prog": {"name": "In Progress", "group": "started"},
               "s-rev": {"name": "Blocked/In Review", "group": "started"},
               "s-done": {"name": "Done", "group": "completed"}},
    "labels": {"l-ready": "agent-ready", "l-inv": "kind:investigate", "l-bug": "bug"},
}
DESC = ("<h2>Brief</h2><p>Add a hello file.</p><h2>Acceptance criteria</h2>"
        "<ol><li>AC1 hello.txt exists.</li><li>AC2 It contains &quot;hello&quot;.</li></ol>")


def item(seq, state, labels, desc=DESC):
    return {"id": f"id-{seq}", "sequence_id": seq, "name": f"Task {seq}", "state": state,
            "labels": labels, "description_html": desc}


class SplitDescription(unittest.TestCase):
    def test_criteria_under_heading_brief_elsewhere(self):
        brief, criteria = plane.split_description(DESC)
        self.assertEqual(criteria, ("AC1 hello.txt exists.", 'AC2 It contains "hello".'))
        self.assertEqual(brief, "Brief\nAdd a hello file.")

    def test_no_heading_means_no_criteria(self):
        self.assertEqual(plane.split_description("<p>Just text</p><ul><li>a</li></ul>"), ("Just text\na", ()))

    def test_empty(self):
        self.assertEqual(plane.split_description(None), ("", ()))

    def test_inline_formatting_stays_on_one_line(self):
        brief, _ = plane.split_description("<p>Run <strong>make test</strong> before <code>merge</code>.</p>")
        self.assertEqual(brief, "Run make test before merge.")

    def test_nested_list_item_is_one_criterion(self):
        _, criteria = plane.split_description(
            "<h2>Acceptance criteria</h2><ul><li>AC1 API returns 200<ul><li>for GET</li></ul></li><li>AC2 x</li></ul>")
        self.assertEqual(criteria, ("AC1 API returns 200 for GET", "AC2 x"))

    def test_heading_variants_and_paragraph_criteria(self):
        for heading in ("Acceptance criteria:", "ACCEPTANCE CRITERIA", "Acceptance criteria (v2)"):
            _, criteria = plane.split_description(f"<h3>{heading}</h3><p>AC1 one</p><p>AC2 two</p>")
            self.assertEqual(criteria, ("AC1 one", "AC2 two"), heading)

    def test_text_after_criteria_heading_switches_back(self):
        brief, criteria = plane.split_description(
            "<h2>Acceptance criteria</h2><ol><li>AC1</li></ol><h2>Notes</h2><p>later</p>")
        self.assertEqual((brief, criteria), ("Notes\nlater", ("AC1",)))


class ToTask(unittest.TestCase):
    def test_fields(self):
        task = plane.to_task(item(7, "s-todo", ["l-ready", "l-inv"]), CTX)
        self.assertEqual((task["ref"], task["key"], task["state"], task["kind"], task["plan_approved"]),
                         ("id-7", "EX-7", "Todo", "investigate", True))
        self.assertEqual(task["url"], "")

    def test_two_kind_labels_name_no_pipeline(self):
        ctx = dict(CTX, labels=dict(CTX["labels"], **{"l-res": "kind:research"}))
        task = plane.to_task(item(9, "s-todo", ["l-ready", "l-inv", "l-res"]), ctx)
        self.assertEqual(task["kind"], "investigate,research")

    def test_no_label_not_approved_no_kind(self):
        task = plane.to_task(item(8, "s-todo", ["l-bug"]), CTX)
        self.assertEqual((task["kind"], task["plan_approved"]), (None, False))


class Select(unittest.TestCase):
    ITEMS = [item(1, "s-todo", ["l-ready"]), item(2, "s-todo", []), item(3, "s-prog", ["l-ready"]),
             item(4, "s-rev", ["l-ready"]), item(5, "s-done", ["l-ready"])]

    def keys(self, state):
        return [t["key"] for t in plane.select(self.ITEMS, state, CTX)]

    def test_ready_needs_label_and_open_unstarted_state(self):
        self.assertEqual(self.keys("ready"), ["EX-1"])

    def test_in_progress_and_in_review_by_name(self):
        self.assertEqual(self.keys("in_progress"), ["EX-3"])
        self.assertEqual(self.keys("in_review"), ["EX-4"])


class Refusals(unittest.TestCase):
    def run_adapter(self, req):
        env = {"PATH": os.environ["PATH"]}       # no Plane credentials: refusals must not reach the network
        return subprocess.run([sys.executable, "-I", os.path.join(ADAPTERS, "plane.py")],
                              input=json.dumps(req), capture_output=True, text=True, env=env)

    def test_set_state_done_refused(self):
        for state in ("done", "Done", "closed", "ready", None):
            proc = self.run_adapter({"op": "set_state", "project": "p1", "ref": "id-1", "state": state})
            self.assertEqual(proc.returncode, 2, state)
            self.assertIn("refused", proc.stderr)

    def test_unknown_op_refused(self):
        self.assertEqual(self.run_adapter({"op": "delete", "project": "p1"}).returncode, 2)

    def test_malformed_requests_refused(self):
        project = "acf81054-f4ef-42a4-a5f8-4cb9cda8362b"
        cases = [
            ["not", "an", "object"],
            {"op": "list", "project": project, "state": "ready"},
            {"op": "list", "project": project, "states": []},
            {"op": "list", "project": project, "states": ["ready", "done"]},
            {"op": "list", "project": project, "states": "ready"},
            {"op": "fetch", "project": "../members", "ref": project},
            {"op": "set_state", "project": project, "ref": "../../members/x", "state": "in_progress"},
            {"op": "comment", "project": project, "ref": project, "body": None},
        ]
        for req in cases:
            proc = self.run_adapter(req)
            self.assertEqual(proc.returncode, 2, req)
            self.assertNotIn("Traceback", proc.stderr)

    def test_unreachable_host_fails_cleanly(self):
        env = {"PATH": os.environ["PATH"], "PLANE_API_KEY": "secret-test-key",
               "PLANE_BASE_URL": "http://127.0.0.1:9", "PLANE_WORKSPACE_SLUG": "ws"}
        req = {"op": "fetch", "project": "acf81054-f4ef-42a4-a5f8-4cb9cda8362b",
               "ref": "303ffb0e-10a8-46e4-95ea-889467fc1b77"}
        proc = subprocess.run([sys.executable, "-I", os.path.join(ADAPTERS, "plane.py")],
                              input=json.dumps(req), capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("plane adapter: failed", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotIn("secret-test-key", proc.stdout + proc.stderr)


class Comment(unittest.TestCase):
    def test_text_escaped_into_paragraphs(self):
        self.assertEqual(plane.text_to_html("a <b>\nline2\n\nnext"), "<p>a &lt;b&gt;<br>line2</p><p>next</p>")


if __name__ == "__main__":
    unittest.main()
