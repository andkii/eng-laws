// Switchyard dashboard (P1, read-only). Data from /api/events, read with fetch so the token header is sent.
// Every value from a tracker, gh or a CLI is inserted as text, never as HTML.
"use strict";

const TOKEN_KEY = "switchyard-token";
const TOKEN_HEADER = "X-Switchyard-Token";
const RETRY_MS = 5000;
const SILENCE_MS = 45000;          // the server sends at least a keepalive every 15 s
const DONE_STATES = new Set(["done", "stopped"]);

let token = null;
let last = null;                   // last state received
let clockOffset = 0;               // server time minus local time, seconds

function el(tag, attrs, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null) continue;
    if (k === "class") e.className = v; else e.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) e.append(c instanceof Node ? c : String(c));
  return e;
}

function link(url, text) {
  return /^https?:\/\//.test(url || "") ? el("a", {href: url, target: "_blank", rel: "noopener"}, text) : text;
}

function now() { return Date.now() / 1000 + clockOffset; }

function ago(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return s + " s";
  if (s < 5400) return Math.round(s / 60) + " min";
  if (s < 172800) return Math.round(s / 3600) + " h";
  return Math.round(s / 86400) + " d";
}

function table(headers, rows) {
  if (!rows.length) return el("div", {class: "empty"}, "none");
  return el("table", null, el("tr", null, headers.map(h => el("th", null, h))),
            rows.map(r => el("tr", null, r.map(c => el("td", null, c)))));
}

function fill(id, ...children) {
  const body = document.querySelector("#" + id + " .body");
  body.replaceChildren(...children.flat());
}

function projectName(id) { return id || "other"; }

function sessionLabel(s) { return s.name || s.session_id.slice(0, 8); }

function sessionState(s) {
  return [s.state, s.status, s.waiting_for && "waiting for " + s.waiting_for].filter(Boolean).join(", ");
}

function sessionCommand(s) {
  return s.id ? el("code", null, "claude attach " + s.id) : el("span", {class: "muted"}, "interactive");
}

function renderNeeds(st) {
  const blocked = st.hand_sessions.filter(s => s.state === "blocked");
  fill("needs", table(["session", "project", "state", "started", "attach"],
    blocked.map(s => [sessionLabel(s), projectName(s.project), sessionState(s), ago(now() - s.started_at / 1000) + " ago",
                      sessionCommand(s)])));
}

function renderUsage(st) {
  const lim = st.usage_limits;
  const rows = st.usage.map(u => {
    const age = now() - u.observed_at;
    const over = u.used_pct >= lim.ceiling_pct[u.window];
    const stale = age > lim.max_age_s;
    return [u.agent, u.window,
            el("span", {class: over ? "bad" : "ok"}, u.used_pct + "%" + (over ? " (at ceiling)" : "")),
            "in " + ago(u.resets_at - now()), u.source,
            el("span", {class: stale ? "warn" : null}, ago(age) + (stale ? " (stale: counts as unknown)" : ""))];
  });
  fill("usage", table(["agent", "window", "used", "resets", "source", "age"], rows));
}

function renderSessions(st) {
  const groups = new Map();
  for (const s of st.hand_sessions) {
    const key = projectName(s.project);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  }
  const out = [];
  for (const [project, list] of [...groups].sort((a, b) => a[0].localeCompare(b[0]))) {
    const active = list.filter(s => !DONE_STATES.has(s.state));
    const ended = list.filter(s => DONE_STATES.has(s.state));
    const row = s => [sessionLabel(s), s.kind, sessionState(s),
                      ago(now() - s.started_at / 1000), sessionCommand(s)];
    out.push(el("h3", null, project), table(["session", "kind", "state", "age", "attach"], active.map(row)));
    if (ended.length) out.push(el("details", null, el("summary", {class: "muted"}, ended.length + " done or stopped"),
                                  table(["session", "kind", "state", "age", "attach"], ended.map(row))));
  }
  fill("sessions", out.length ? out : el("div", {class: "empty"}, "none"));
}

function checksCell(checks) {
  const cls = {passing: "ok", failing: "bad", pending: "warn"}[checks];
  return el("span", {class: cls || "muted"}, checks);
}

function perProject(st, key, render) {
  const out = [];
  for (const p of st.projects) {
    const value = st[key][p.id];
    out.push(el("h3", null, p.id));
    if (value === undefined) out.push(el("div", {class: "empty"}, "not loaded yet"));
    else if (value.error) out.push(el("div", {class: "bad"}, value.error));
    else out.push(render(value));
  }
  return out;
}

function renderPrs(st) {
  fill("prs", perProject(st, "prs", prs => table(["#", "title", "branch", "checks", "review"],
    prs.map(pr => [link(pr.url, "#" + pr.number), pr.title + (pr.draft ? " (draft)" : ""), el("code", null, pr.branch),
                   checksCell(pr.checks), pr.review.toLowerCase().replaceAll("_", " ")]))));
}

function taskList(tasks) {
  if (!tasks.length) return el("div", {class: "empty"}, "none");
  return el("ul", null, tasks.map(t => el("li", null, link(t.url, t.key), " ", t.title,
                                           t.kind ? el("span", {class: "muted"}, " [" + t.kind + "]") : null)));
}

function renderTasks(st) {
  fill("tasks", perProject(st, "tasks", byState => el("div", {class: "cols"},
    ["ready", "in_progress", "in_review"].map(s => el("div", null, el("h3", null, s.replace("_", " ")), taskList(byState[s]))))));
}

function render() {
  if (!last) return;
  const st = last;
  document.getElementById("errors").replaceChildren(
    ...Object.entries(st.errors).map(([source, msg]) => el("div", null, source + ": " + msg)));
  renderNeeds(st); renderUsage(st); renderSessions(st); renderPrs(st); renderTasks(st);
}

function setStatus(text, cls) {
  const s = document.getElementById("status");
  s.textContent = text;
  s.className = cls || "";
}

function handleBlock(block) {
  let event = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (event !== "state" || !data.length) return;
  last = JSON.parse(data.join("\n"));
  clockOffset = last.server_time - Date.now() / 1000;
  render();
  setStatus("live, updated " + new Date().toLocaleTimeString(), "live");
}

async function stream() {
  for (;;) {
    const abort = new AbortController();
    let heard = Date.now();
    const watchdog = setInterval(() => { if (Date.now() - heard > SILENCE_MS) abort.abort(); }, 5000);
    try {
      const res = await fetch("/api/events", {headers: {[TOKEN_HEADER]: token}, cache: "no-store", signal: abort.signal});
      if (res.status === 401) {
        setStatus("token rejected: open the URL that switchyard serve printed", "down");
        return;
      }
      if (!res.ok) throw new Error("HTTP " + res.status);
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buf = "";
      for (;;) {
        const {value, done} = await reader.read();
        if (done) break;
        heard = Date.now();
        buf += value;
        let i;
        while ((i = buf.indexOf("\n\n")) >= 0) {
          handleBlock(buf.slice(0, i));
          buf = buf.slice(i + 2);
        }
      }
      setStatus("disconnected, retrying", "down");
    } catch (err) {
      setStatus("disconnected (" + err.message + "), retrying", "down");
    } finally {
      clearInterval(watchdog);
    }
    await new Promise(r => setTimeout(r, RETRY_MS));
  }
}

function start() {
  const fromHash = location.hash.slice(1);
  if (fromHash) {
    sessionStorage.setItem(TOKEN_KEY, fromHash);
    history.replaceState(null, "", location.pathname);
  }
  token = sessionStorage.getItem(TOKEN_KEY);
  if (!token) {
    setStatus("no token: open the URL that switchyard serve printed", "down");
    return;
  }
  setInterval(render, 15000);      // keep ages current between events
  stream();
}

start();
