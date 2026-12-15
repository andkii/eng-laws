// Switchyard dashboard. State arrives on /api/events, read with fetch so the token header is sent.
// Every value from a tracker, gh or a CLI is inserted as text, never as HTML.
"use strict";

const TOKEN_KEY = "switchyard-token";   // localStorage: the token is stable across restarts (design 9.2)
const FILTER_KEY = "switchyard-project";
const TOKEN_HEADER = "X-Switchyard-Token";
const RETRY_MS = 5000;
const SILENCE_MS = 45000;          // the server sends at least a keepalive every 15 s
const ENDED = new Set(["done", "stopped", "failed"]);
const TASK_STATES = [["ready", "Ready"], ["in_progress", "In progress"], ["in_review", "In review"]];
const WINDOW_LABEL = {five_hour: "5h", seven_day: "7d"};
const OTHER = "other";             // sessions outside every configured project

let token = null;
let last = null;                   // last state received
let clockOffset = 0;               // server time minus local time, seconds
let filter = sessionStorage.getItem(FILTER_KEY) || "";
let drawerLoad = null;             // reloads what the drawer shows
let drawerSeq = 0;                 // only the latest load may fill the drawer
let askAbort = null;               // stops the running Ask when the drawer closes
let askConversation = null;        // session id of the Ask conversation shown in the drawer
const openFolds = new Set();       // folds the owner opened, kept open across re-renders

// --- helpers -------------------------------------------------------------------------------------------

function el(tag, attrs, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null && c !== false) e.append(c instanceof Node ? c : String(c));
  return e;
}

function link(url, text, cls) {
  return /^https?:\/\//.test(url || "") ? el("a", {href: url, target: "_blank", rel: "noopener", class: cls}, text)
                                       : el("span", {class: cls}, text);
}

const lamp = (kind, title) => el("span", {class: "lamp " + kind, title, "aria-label": title});
const now = () => Date.now() / 1000 + clockOffset;

function ago(seconds) {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return s + "s";
  if (s < 5400) return Math.round(s / 60) + "m";
  if (s < 172800) return Math.round(s / 3600) + "h";
  return Math.round(s / 86400) + "d";
}

function row(lampNode, main, side, cls) {
  const items = [side].flat().filter(x => x != null && x !== "").map(x => x instanceof Node ? x : el("span", null, x));
  return el("div", {class: "row" + (cls ? " " + cls : "")}, lampNode || el("span"), el("div", {class: "main"}, main),
            el("div", {class: "side"}, items));
}

const empty = text => el("div", {class: "empty"}, text);

// A folded list that always shows its count. `key` names it across re-renders.
function fold(key, summary, rows) {
  const d = el("details", {open: openFolds.has(key)}, el("summary", null, summary), rows);
  d.addEventListener("toggle", () => { if (d.open) openFolds.add(key); else openFolds.delete(key); });
  return d;
}
const show = project => !filter || project === filter;

// A 401 means the token was rotated; only the printed URL gives the new one. Another tab may already hold it in
// localStorage (shared by every tab of the origin), so remove only the token this tab sent.
function forgetToken() {
  if (localStorage.getItem(TOKEN_KEY) === token) localStorage.removeItem(TOKEN_KEY);
}

async function api(path) {
  const res = await fetch(path, {headers: {[TOKEN_HEADER]: token}, cache: "no-store"});
  const body = await res.json().catch(() => ({}));
  if (res.status === 401) forgetToken();
  if (!res.ok) throw new Error(body.error || "HTTP " + res.status);
  return body;
}

// --- sessions: live means the process exists (status is given only then, per the agent-view docs) --------

const live = s => s.status != null;
const needsYou = s => live(s) && (s.state === "blocked" || s.status === "waiting");
const ended = s => !live(s) && ENDED.has(s.state);
const notRunning = s => !live(s) && !ENDED.has(s.state);   // its last state says blocked or working, but no process

function sessionLamp(s) {
  if (!live(s)) return lamp("stale", "not running");
  if (needsYou(s)) return lamp("red", "needs you");
  if (s.status === "busy") return lamp("green", "busy");
  return lamp("", s.status);
}

// The lamp says live or not; the text says what the session is doing or waiting for.
function sessionState(s) {
  if (needsYou(s)) return s.waiting_for || s.state;
  return live(s) ? s.status : s.state;
}

function copyAttach(button, id) {
  const command = "claude attach " + id;
  navigator.clipboard.writeText(command).then(
    () => { button.textContent = "copied"; setTimeout(() => { button.textContent = id; }, 1200); },
    () => { button.title = command; });
}

function sessionRow(s) {
  const side = [el("span", null, sessionState(s)), ago(now() - s.started_at / 1000)];
  if (s.id) {
    side.push(el("button", {type: "button", title: "Copy claude attach " + s.id,
                            onclick: e => copyAttach(e.currentTarget, s.id)}, el("code", null, s.id)));
    if (live(s)) side.push(el("button", {type: "button", onclick: () => openLogs(s)}, "Logs"));
  }
  return row(sessionLamp(s), [s.name || s.session_id.slice(0, 8), " ", el("span", {class: "tag"}, s.project || OTHER)],
             side);
}

// --- panels ----------------------------------------------------------------------------------------------

function sessionsShown(st) { return st.hand_sessions.filter(s => show(s.project || OTHER)); }

function renderNeeds(st) {
  const sessions = sessionsShown(st);
  const needs = sessions.filter(needsYou);
  const stale = sessions.filter(notRunning);
  document.getElementById("n-needs").textContent = needs.length;
  document.getElementById("needs").replaceChildren(
    ...(needs.length ? needs.map(sessionRow) : [empty("Nothing is waiting for you.")]),
    ...(stale.length ? [fold("not-running", stale.length + " not running", stale.map(sessionRow))] : []));
}

function renderSessions(st) {
  const sessions = sessionsShown(st);
  const active = sessions.filter(s => live(s) && !needsYou(s));
  active.sort((a, b) => b.started_at - a.started_at);
  const endedByProject = [...st.projects.map(p => p.id), OTHER].map(id => [id, sessions.filter(s => ended(s) && (s.project || OTHER) === id)])
    .filter(([, list]) => list.length)
    .map(([id, list]) => fold("ended:" + id, `${list.length} ended in ${id}`, list.map(sessionRow)));
  document.getElementById("n-sessions").textContent = active.length;
  document.getElementById("sessions").replaceChildren(
    ...(active.length ? active.map(sessionRow) : [empty("No running sessions.")]), ...endedByProject);
}

const CHECK_LAMP = {passing: ["green", "checks passing"], failing: ["red", "checks failing"],
                    pending: ["amber", "checks running"], none: ["", "no checks"]};
const REVIEW = {APPROVED: "approved", CHANGES_REQUESTED: "changes", REVIEW_REQUIRED: "review"};

function renderPrs(st) {
  const out = [];
  let total = 0;
  for (const p of st.projects.filter(p => show(p.id))) {
    const prs = st.prs[p.id];
    if (prs === undefined) { out.push(el("h3", null, p.id, el("span", {class: "err"}, "loading"))); continue; }
    if (prs.error) { out.push(el("h3", null, p.id, el("span", {class: "err"}, prs.error))); continue; }
    total += prs.length;
    out.push(el("h3", null, p.id, el("span", null, prs.length)));
    for (const pr of prs) {
      const [kind, title] = CHECK_LAMP[pr.checks];
      out.push(row(lamp(kind, title), [link(pr.url, "#" + pr.number, "key"), pr.title],
                   [REVIEW[pr.review] || "", ago(now() - Date.parse(pr.updated_at) / 1000)], pr.draft ? "draft" : null));
    }
  }
  document.getElementById("n-prs").textContent = total;
  document.getElementById("prs").replaceChildren(...(out.length ? out : [empty("No projects.")]));
}

function renderTasks(st) {
  const out = [];
  let total = 0;
  for (const [state, label] of TASK_STATES) {
    const rows = [];
    for (const p of st.projects.filter(p => show(p.id))) {
      const tasks = st.tasks[p.id];
      if (tasks === undefined) continue;
      if (tasks.error) { if (state === "ready") out.push(el("h3", null, p.id, el("span", {class: "err"}, tasks.error))); continue; }
      for (const t of tasks[state]) {
        rows.push(row(null, [link(t.url, t.key, "key"),
                             el("a", {href: "#", class: "title", onclick: e => { e.preventDefault(); openTask(p.id, t); }}, t.title)],
                      t.kind ? el("span", {class: "tag"}, t.kind) : null));
      }
    }
    total += rows.length;
    out.push(el("h3", null, label, el("span", null, rows.length)), ...(rows.length ? rows : [empty("None.")]));
  }
  if (!st.projects.some(p => show(p.id) && st.tasks[p.id] !== undefined)) out.unshift(empty("Loading tasks."));
  document.getElementById("n-tasks").textContent = total;
  document.getElementById("tasks").replaceChildren(...out);
}

// --- header: filter, usage, track, signals ----------------------------------------------------------------

function renderFilter(st) {
  const ids = st.projects.map(p => p.id);
  if (st.hand_sessions.some(s => !s.project)) ids.push(OTHER);
  if (filter && !ids.includes(filter)) filter = "";
  const chip = (id, text) => el("button", {type: "button", "aria-pressed": String(filter === id),
    onclick: () => { filter = id; sessionStorage.setItem(FILTER_KEY, id); render(); }}, text);
  document.getElementById("filter").replaceChildren(chip("", "All"), ...ids.map(id => chip(id, id)));
}

function renderUsage(st) {
  const lim = st.usage_limits;
  document.getElementById("usage").replaceChildren(...st.usage.map(u => {
    const ceiling = lim.ceiling_pct[u.window];
    const stale = now() - u.observed_at > lim.max_age_s;
    const fill = el("span", {class: "fill"});
    const tick = el("span", {class: "tick"});
    fill.style.width = Math.min(100, u.used_pct) + "%";
    tick.style.left = ceiling + "%";
    const title = `${u.agent} ${WINDOW_LABEL[u.window]}: ${u.used_pct}% used, ceiling ${ceiling}%, resets in ` +
                  `${ago(u.resets_at - now())}, ${u.source} ${ago(now() - u.observed_at)} ago` + (stale ? " (stale)" : "");
    return el("div", {class: "meter" + (u.used_pct >= ceiling ? " over" : "") + (stale ? " stale" : ""), title},
              el("span", null, u.agent + " " + WINDOW_LABEL[u.window]), el("span", {class: "gauge"}, fill, tick),
              el("span", {class: "val"}, Math.round(u.used_pct) + "%"), el("span", {class: "sub"}, ago(u.resets_at - now())));
  }));
}

function renderTrack(st) {
  const count = {ready: 0, in_progress: 0, in_review: 0};
  let prs = 0, failing = 0;
  for (const p of st.projects.filter(p => show(p.id))) {
    const tasks = st.tasks[p.id];
    if (tasks && !tasks.error) for (const s in count) count[s] += tasks[s].length;
    const list = st.prs[p.id];
    if (Array.isArray(list)) { prs += list.length; failing += list.filter(pr => pr.checks === "failing").length; }
  }
  const station = (n, label, extra) => el("li", null, el("span", {class: "count"}, n), el("span", {class: "label"}, label), extra);
  document.getElementById("track").replaceChildren(
    ...TASK_STATES.map(([s, label]) => station(count[s], label)),
    station(prs, "Open PRs", failing ? el("span", {class: "bad"}, failing + " failing") : null));
  const sessions = sessionsShown(st);
  const signal = (kind, n, label) => el("span", null, lamp(kind, label), el("b", null, n), label);
  document.getElementById("signals").replaceChildren(
    signal(sessions.some(needsYou) ? "red" : "", sessions.filter(needsYou).length, "needs you"),
    signal("green", sessions.filter(s => s.status === "busy").length, "busy"),
    signal("stale", sessions.filter(notRunning).length, "not running"));
}

function render() {
  if (!last) return;
  const st = last;
  document.getElementById("errors").replaceChildren(
    ...Object.entries(st.errors).map(([source, msg]) => el("div", null, source + ": " + msg)));
  renderFilter(st); renderUsage(st); renderTrack(st);
  renderNeeds(st); renderSessions(st); renderPrs(st); renderTasks(st);
}

// --- drawer ----------------------------------------------------------------------------------------------

// Shows the drawer with a title and stops whatever filled it before.
function showDrawer(title, reloadable) {
  stopAsk();
  drawerSeq++;
  drawerLoad = null;
  document.getElementById("drawer-title").replaceChildren(title);
  document.getElementById("drawer-reload").hidden = !reloadable;
  document.getElementById("drawer").hidden = false;
}

function openDrawer(title, load) {
  showDrawer(title, true);
  drawerLoad = load;
  document.getElementById("drawer-close").focus();
  reloadDrawer();
}

async function reloadDrawer() {
  const seq = ++drawerSeq;
  const body = document.getElementById("drawer-body");
  body.replaceChildren(empty("Loading."));
  let nodes;
  try {
    nodes = [await drawerLoad()].flat();
  } catch (err) {
    nodes = [el("div", {class: "bad"}, err.message)];
  }
  if (seq === drawerSeq) body.replaceChildren(...nodes);   // a newer load or a close makes this one stale
}

function closeDrawer() {
  document.getElementById("drawer").hidden = true;
  drawerLoad = null;
  drawerSeq++;
  stopAsk();
}

// --- Ask: a claude -p session that reads Switchyard through its MCP tools (design section 9.5) ------------

function stopAsk() {
  if (askAbort) askAbort.abort();      // the server kills claude when the response is closed
  askAbort = null;
}

function askForm(onAsk) {
  const input = el("input", {type: "text", maxlength: "4000", autocomplete: "off", placeholder: "Follow-up question",
                             "aria-label": "Follow-up question"});
  return el("form", {class: "ask follow", onsubmit: e => {
    e.preventDefault();
    if (input.value.trim()) { onAsk(input.value.trim()); input.value = ""; }
  }}, input);
}

async function ask(text, followUp) {
  const stopped = askAbort !== null;     // this question replaces one still running
  const drawer = document.getElementById("drawer");
  const body = document.getElementById("drawer-body");
  if (!followUp || drawer.hidden || !body.querySelector(".ask-log")) {
    showDrawer("Ask", false);
    askConversation = null;
    body.replaceChildren(el("div", {class: "ask-log"}), askForm(q => ask(q, true)));
    body.querySelector(".follow input").focus();
  }
  stopAsk();
  const log = body.querySelector(".ask-log");
  const answer = el("div", {class: "a"});
  const tools = el("div", {class: "tools"});
  log.append(el("div", {class: "q"}, text), tools, answer);
  const abort = new AbortController();
  askAbort = abort;
  const used = [];
  const follow = body.querySelector(".follow input");
  follow.disabled = true;                // one question at a time; the next one needs this one's conversation id
  try {
    const request = () => fetch("/api/ask", {method: "POST", cache: "no-store", signal: abort.signal,
      headers: {[TOKEN_HEADER]: token, "Content-Type": "application/json"},
      body: JSON.stringify({text, conversation: followUp ? askConversation : null})});
    let res = await request();
    // A question this page just stopped holds the server's slot until the server sees the disconnect (< 1 s).
    for (let i = 0; res.status === 409 && stopped && i < 8; i++) {
      await new Promise(r => setTimeout(r, 250));
      res = await request();
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "HTTP " + res.status);
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = "";
    for (;;) {
      const {value, done} = await reader.read();
      if (done) break;
      buf += value;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const event = JSON.parse(buf.slice(0, i));
        buf = buf.slice(i + 1);
        if (event.type === "text") answer.append(event.text);
        else if (event.type === "tool") { used.push(event.name); tools.textContent = "read " + used.join(", "); }
        else if (event.type === "done") {
          if (event.conversation) askConversation = event.conversation;
          if (event.error) answer.append(el("div", {class: "bad"}, event.error));
        }
        body.scrollTop = body.scrollHeight;
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") answer.append(el("div", {class: "bad"}, err.message));
  } finally {
    if (askAbort === abort) askAbort = null;
    follow.disabled = false;
    if (!document.getElementById("drawer").hidden) follow.focus();
  }
}

function openTask(projectId, t) {
  openDrawer(t.key + " " + t.title, async () => {
    const task = await api(`/api/tasks/${encodeURIComponent(projectId)}/${encodeURIComponent(t.ref)}`);
    return [
      el("div", {class: "meta"}, link(task.url, task.key, "key"), task.state, task.kind && "kind " + task.kind,
         el("span", null, lamp(task.plan_approved ? "green" : "", ""), task.plan_approved ? " plan approved" : " not approved")),
      el("h3", null, "Brief"), el("p", {class: "brief"}, task.brief || "No brief."),
      el("h3", null, "Acceptance criteria"),
      task.criteria.length ? el("ol", null, task.criteria.map(c => el("li", null, c))) : empty("No criteria."),
    ];
  });
}

function openLogs(s) {
  openDrawer("Logs: " + (s.name || s.id), async () => {
    const logs = await api(`/api/sessions/${encodeURIComponent(s.id)}/logs`);
    const pre = el("pre", {class: "log"}, logs.text || "No output.");
    requestAnimationFrame(() => { if (pre.isConnected) pre.parentNode.scrollTop = pre.parentNode.scrollHeight; });
    return pre;
  });
}

// --- event stream ----------------------------------------------------------------------------------------

function setStatus(text, cls) {
  const s = document.getElementById("status");
  s.textContent = text;
  s.className = "status " + (cls || "");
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
  setStatus("live " + new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"}), "live");
}

async function stream() {
  for (;;) {
    const abort = new AbortController();
    let heard = Date.now();
    const watchdog = setInterval(() => { if (Date.now() - heard > SILENCE_MS) abort.abort(); }, 5000);
    try {
      const res = await fetch("/api/events", {headers: {[TOKEN_HEADER]: token}, cache: "no-store", signal: abort.signal});
      if (res.status === 401) {
        forgetToken();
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
    localStorage.setItem(TOKEN_KEY, fromHash);
    history.replaceState(null, "", location.pathname);
  }
  token = localStorage.getItem(TOKEN_KEY);
  document.getElementById("drawer-close").addEventListener("click", closeDrawer);
  document.getElementById("drawer-reload").addEventListener("click", reloadDrawer);
  document.getElementById("ask-form").addEventListener("submit", e => {
    e.preventDefault();
    const input = document.getElementById("ask-input");
    if (input.value.trim()) { ask(input.value.trim(), false); input.value = ""; }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeDrawer(); });
  // A rotated token: opening the new URL in the same tab changes only the hash.
  window.addEventListener("hashchange", () => {
    if (location.hash.length > 1) { localStorage.setItem(TOKEN_KEY, location.hash.slice(1)); location.replace(location.pathname); }
  });
  if (!token) {
    setStatus("no token: open the URL that switchyard serve printed", "down");
    return;
  }
  setInterval(render, 15000);      // keep ages current between events
  stream();
}

start();
