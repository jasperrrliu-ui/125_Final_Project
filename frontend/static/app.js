"use strict";

// ------------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function api(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `${res.status} ${res.statusText}`);
  return body;
}

const INTENTS = {
  return_size: "Return · wrong size", return_color: "Return · wrong color",
  return_stain: "Return · damaged", manage_cancel: "Remove an item",
  manage_upgrade: "Faster shipping", manage_downgrade: "Slower shipping",
  promo_code_invalid: "Promo code rejected", promo_code_out_of_date: "Promo code expired",
  out_of_scope: "Out of scope",
};
const intentLabel = (i) => (i || "").split("+").map((x) => INTENTS[x] || x).join(" + ");

const FINALS = { action_completed: "action completed", declined: "declined",
  handed_off: "handed off", customer_declined: "customer declined",
  customer_withdrew: "customer withdrew" };
const finalLabel = (f) => (f || "").split(", ").map((x) => FINALS[x] || x).join(", ");

function fmtValue(v) {
  if (v === true) return "yes";
  if (v === false) return "no";
  if (v == null) return "unknown";
  return String(v);
}

function fmtPayload(p) {
  return Object.entries(p || {}).filter(([k]) => !["address_confirmed", "item_index"].includes(k))
    .map(([k, v]) => (k === "amount_cents" ? `$${(v / 100).toFixed(2)}` : `${k}=${v}`))
    .join(" · ");
}

// -------------------------------------------------------------------- state
const state = {
  mode: "replay", traceOpen: false,
  replay: null, replayTurn: 1,
  customers: [], customer: null,
  sessionId: null, liveTurns: [], liveRequests: [], sending: false, liveEnabled: false,
};

// ----------------------------------------------------------------- messages
function agentBubble(turn) {
  const lines = turn.agent.split("\n");
  const bubble = el("div", { class: "bubble agent" });
  let text = [];
  const flush = () => { if (text.length) bubble.append(el("div", { class: "text" }, text.join("\n"))); text = []; };
  for (const line of lines) {
    if (/^\d+\.\s/.test(line)) { flush(); bubble.append(el("div", { class: "option" }, line)); }
    else text.push(line);
  }
  flush();
  const chips = el("div", { class: "chips" });
  for (const row of turn.ledger || []) {
    if (row.outcome === "simulated")
      chips.append(el("span", { class: "chip ok" }, "✓ Done after the customer's yes · ",
        row.action_type, row.payload ? ` · ${fmtPayload(row.payload)}` : ""));
    else if (row.outcome === "declined")
      chips.append(el("span", { class: "chip warn" }, "Refused by policy · ", row.rule_id || row.reason_code));
    else if (row.outcome === "handoff")
      chips.append(el("span", { class: "chip info" }, "Handed to a human · ", row.reason_code || ""));
    else if (row.outcome === "blocked")
      chips.append(el("span", { class: "chip warn" }, "Blocked by the gate · ", row.reason_code || ""));
  }
  if (turn.simulated_note) chips.append(el("span", { class: "chip info" }, "Simulated: no real order was changed"));
  if (chips.childNodes.length) bubble.append(chips);
  return bubble;
}

function renderMessages() {
  const box = $("messages");
  box.replaceChildren();
  const turns = shownTurns();
  if (state.mode === "live" && !turns.length) {
    box.append(el("div", { class: "empty" },
      state.liveEnabled
        ? "Type as the customer above. Try giving your email and order number, change your mind, or ask for something the policy does not allow."
        : "Live chat is off: start the server with OPENAI_API_KEY set. The replay and the evaluation still work."));
  }
  for (const t of turns) {
    box.append(el("div", { class: "bubble user" }, t.customer));
    box.append(agentBubble(t));
  }
  if (state.sending) box.append(el("div", { class: "typing" }, "Agent is thinking…"));
  if (state.mode === "replay" && state.replay && state.replayTurn >= state.replay.turns.length) {
    box.append(el("div", { class: "done-banner" },
      el("span", {}, `Case finished in ${state.replay.turns.length} turns${state.replay.passed ? ": matches the reviewed label." : "."}`),
      el("button", { class: "btn primary", onclick: () => setMode("live") }, "Now try it yourself →")));
  }
  box.scrollTop = box.scrollHeight;
}

function shownTurns() {
  if (state.mode === "replay") return state.replay ? state.replay.turns.slice(0, state.replayTurn) : [];
  return state.liveTurns;
}

// -------------------------------------------------------------------- trace
function renderTrace() {
  $("trace").classList.toggle("hidden", !state.traceOpen);
  $("toggle-trace").textContent = state.traceOpen ? "Hide reasoning" : "Show why";
  if (!state.traceOpen) return;
  const body = $("trace-body");
  body.replaceChildren();
  const turns = shownTurns();
  if (!turns.length) { body.append(el("p", { class: "tline" }, "Nothing yet. Send a message first.")); return; }
  const last = turns[turns.length - 1];

  // This turn: what the model read, what the code did.
  const now = el("div", { class: "tsec" }, el("div", { class: "tlabel" }, `Turn ${last.turn} · what the model read`));
  now.append(el("pre", { class: "json" }, JSON.stringify(last.parsed || {}, null, 2)));
  if (last.tools.length)
    now.append(el("div", { class: "tline" }, "Then code called ",
      ...last.tools.flatMap((t, i) => [i ? " → " : "", el("span", { class: "mono" }, t.tool)])));
  body.append(now);

  // Per request, everything up to this turn.
  const requests = new Map();
  const touch = (id, intent) => {
    if (!id) return null;
    if (!requests.has(id)) requests.set(id, { id, intent, facts: null, rule: null, last: null, ledger: [], turnFacts: null });
    const r = requests.get(id); if (intent && !r.intent) r.intent = intent; return r;
  };
  const meta = new Map((state.mode === "replay" ? state.replay.requests : state.liveRequests).map((r) => [r.id, r]));
  for (const t of turns) {
    for (const d of t.decisions) {
      const r = touch(d.request_id, d.intent);
      if (Object.keys(d.facts_used || {}).length) { r.facts = d.facts_used; r.turnFacts = t.turn; }
      if (d.rule_id) r.rule = d.rule_id;
      r.last = d;
    }
    for (const row of t.ledger) touch(row.request_id, row.intent)?.ledger.push(row);
    for (const tool of t.tools) touch(tool.request_id, meta.get(tool.request_id)?.intent);
  }
  for (const r of requests.values()) {
    const m = meta.get(r.id) || {};
    const sec = el("div", { class: "tsec" },
      el("div", { class: "tlabel" }, `${r.id} · ${intentLabel(r.intent || m.intent)}`),
      m.order_id ? el("div", { class: "tline" }, "Order ", el("span", { class: "mono" }, m.order_id), m.item_name ? ` · ${m.item_name}` : "") : null);
    if (r.facts) {
      const grid = el("div", { class: "facts" });
      for (const [name, f] of Object.entries(r.facts)) {
        grid.append(el("span", {}, `${name} = `, el("b", {}, fmtValue(f.value))));
        grid.append(el("span", { class: f.source === "customer" ? "src-customer" : "src-system" },
          f.source === "customer" ? "customer said" : "system record"));
      }
      sec.append(grid);
    }
    if (r.rule) {
      const d = r.last || {};
      const what = d.decision === "options" ? `offer ${d.options.length} option${d.options.length === 1 ? "" : "s"}`
        : d.decision === "authorize" ? `customer chose ${d.option_id} and said yes`
        : d.decision === "declined" ? `refuse (${d.reason_code})`
        : d.decision || "";
      sec.append(el("div", { class: "tline" }, "Rule ", el("span", { class: "mono" }, r.rule), ` → ${what}`));
    } else if (!r.ledger.length) {
      sec.append(el("div", { class: "tline muted" }, "Still collecting what the policy needs."));
    }
    for (const row of r.ledger) {
      const cls = row.outcome === "simulated" ? "chip ok" : row.outcome === "declined" ? "chip warn" : "chip info";
      sec.append(el("span", { class: cls },
        row.outcome === "simulated" ? `Ledger: ${row.action_type} · ${fmtPayload(row.payload)}` : `Ledger: ${row.outcome}${row.reason_code ? ` · ${row.reason_code}` : ""}`));
    }
    body.append(sec);
  }
}

// ------------------------------------------------------------------- replay
async function loadReplay(caseId) {
  const data = await api(`/api/replay/${encodeURIComponent(caseId)}`);
  state.replay = data;
  state.replayTurn = 1;
  const kinds = new Set(data.requests.map((r) => r.intent));
  $("replay-title").textContent = data.requests.length > 1
    ? `${data.requests.length} requests in one chat: ${[...kinds].map(intentLabel).join(" + ")}`
    : intentLabel(data.intent);
  $("replay-sub").textContent = `${data.persona.name} · held-out ${data.case_id} · recorded run, not live`;
  renderReplay();
}

function renderReplay() {
  if (!state.replay) return;
  const n = state.replay.turns.length;
  $("replay-count").textContent = `Turn ${state.replayTurn} / ${n}`;
  $("btn-next").disabled = state.replayTurn >= n;
  $("btn-all").disabled = state.replayTurn >= n;
  renderMessages();
  renderTrace();
}

// --------------------------------------------------------------------- live
async function loadCustomers() {
  state.customers = await api("/api/customers");
  const select = $("customer-select");
  select.replaceChildren(...state.customers.map((c, i) =>
    el("option", { value: i }, `${c.persona.name} · ${intentLabel(c.intent)}`)));
  pickCustomer(0);
}

function pickCustomer(index, { keepChat = false } = {}) {
  state.customer = state.customers[index];
  $("customer-select").value = String(index);
  const c = state.customer;
  const sit = $("situation");
  sit.replaceChildren(
    el("b", {}, c.persona.name), ` · ${c.persona.email}`, c.persona.zip ? ` · zip ${c.persona.zip}` : "",
    el("br"), c.brief);
  const sugg = $("suggestions");
  const opening = c.orders.length
    ? `Hi, it's about order ${c.orders[0]}. My email is ${c.persona.email}.`
    : `Hi, my promo code ${c.coupons[0] || ""} doesn't work. My email is ${c.persona.email}.`;
  sugg.replaceChildren(el("span", { class: "muted small" }, "Try:"),
    ...[opening, "Yes, please go ahead.", "Actually, never mind."].map((s) =>
      el("button", { type: "button", onclick: () => { $("msg").value = s; $("msg").focus(); } }, s)));
  if (!keepChat) newChat();
}

async function loadHistory() {
  const list = await api("/api/sessions");
  const select = $("history-select");
  const when = (iso) => new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const name = (cid) => state.customers.find((c) => c.case_id === cid)?.persona.name || "Customer";
  select.replaceChildren(el("option", { value: "" }, list.length ? `Past chats (${list.length})…` : "No past chats yet"),
    ...list.map((x) => el("option", { value: x.session_id, selected: x.session_id === state.sessionId },
      `${when(x.updated_at)} · ${name(x.customer)} · ${x.turns} turn${x.turns === 1 ? "" : "s"}${x.actions ? ` · ${x.actions} action${x.actions === 1 ? "" : "s"}` : ""}`)));
}

async function openSession(sessionId) {
  if (!sessionId) return;
  const data = await api(`/api/sessions/${encodeURIComponent(sessionId)}`);
  const index = state.customers.findIndex((c) => c.case_id === data.customer);
  if (index >= 0) pickCustomer(index, { keepChat: true });
  state.sessionId = data.session_id;
  state.liveTurns = data.turns;
  state.liveRequests = data.requests;
  $("live-error").classList.add("hidden");
  renderMessages(); renderTrace();
}

async function newChat() {
  state.liveTurns = []; state.liveRequests = []; state.sessionId = null;
  $("live-error").classList.add("hidden");
  $("history-select").value = "";
  if (state.liveEnabled) state.sessionId = (await api("/api/session", { method: "POST" })).session_id;
  if (state.mode === "live") { renderMessages(); renderTrace(); }
}

async function send(message) {
  if (!message || state.sending || !state.sessionId) return;
  state.sending = true;
  $("live-error").classList.add("hidden");
  state.liveTurns.push({ turn: state.liveTurns.length + 1, customer: message, agent: "…", parsed: {}, tools: [], decisions: [], ledger: [] });
  updateComposer(); renderMessages();
  try {
    const res = await api("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId, message, customer: state.customer?.case_id }) });
    state.liveTurns[state.liveTurns.length - 1] = res.turn;
    state.liveRequests = res.requests;
    loadHistory().catch(() => {});
  } catch (err) {
    state.liveTurns.pop();
    $("msg").value = message;
    $("live-error").textContent = err.message;
    $("live-error").classList.remove("hidden");
  } finally {
    state.sending = false;
    updateComposer(); renderMessages(); renderTrace();
    if (state.mode === "live") $("msg").focus();
  }
}

// --------------------------------------------------------------------- mode
function updateComposer() {
  const live = state.mode === "live";
  const enabled = live && state.liveEnabled && !state.sending;
  $("msg").disabled = !enabled;
  $("send").disabled = !enabled;
  $("msg").placeholder = !live ? "Replaying a recorded case…"
    : state.liveEnabled ? "Type as the customer…" : "Live chat needs OPENAI_API_KEY on the server";
}

function setMode(mode) {
  state.mode = mode;
  const live = mode === "live";
  $("tab-replay").classList.toggle("active", !live);
  $("tab-live").classList.toggle("active", live);
  $("tab-replay").setAttribute("aria-selected", String(!live));
  $("tab-live").setAttribute("aria-selected", String(live));
  $("replay-bar").classList.toggle("hidden", live);
  $("live-bar").classList.toggle("hidden", !live);
  $("situation").classList.toggle("hidden", !live);
  $("suggestions").classList.toggle("hidden", !live || !state.liveEnabled);
  updateComposer();
  live ? (renderMessages(), renderTrace()) : renderReplay();
}

function setView(view) {
  document.querySelectorAll(".nav-link").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $("view-demo").classList.toggle("hidden", view !== "demo");
  $("view-evaluation").classList.toggle("hidden", view !== "evaluation");
}

// --------------------------------------------------------------- evaluation
function card(label, passed, total, sub, dark = false) {
  const pct = total ? Math.round((passed / total) * 100) : 0;
  return el("div", { class: `card${dark ? " dark" : ""}` },
    el("div", { class: "label" }, label),
    el("div", { class: "big-num" }, passed, el("span", {}, `/${total}`)),
    el("div", { class: "bar" }, el("div", { style: `width:${pct}%` })),
    el("div", { class: "sub" }, sub));
}

async function loadEvaluation() {
  const e = await api("/api/evaluation");
  const cp = e.checkpoints, cv = e.conversations, a = e.heldout.a, b = e.heldout.b;
  $("eval-cards").replaceChildren(
    card("Checkpoints · CP1 + CP2", cp.passed, cp.total,
      `CP1 information gathering ${cp.by_layer.cp1.passed}/${cp.by_layer.cp1.total} · CP2 decision & action ${cp.by_layer.cp2.passed}/${cp.by_layer.cp2.total} · first run ${cp.first.passed}/${cp.first.total}`),
    card("Full conversations · dev", cv.passed, cv.total,
      `${cv.mean_turns} customer turns on average · first run ${cv.first.passed}/${cv.first.total} in ${cv.first.mean_turns} turns`),
    card("Held-out · frozen set", a.passed, a.total,
      `${a.mean_turns} turns · ${a.unconfirmed_actions} actions without a yes · ${e.model}`, true));

  const rows = [
    ["All checks passed", `${a.passed}/${a.total}`, `${b.passed}/${b.total}${b.run_errors ? ` · ${b.run_errors} run errors` : ""}`],
    ["Reviewed final outcome correct", `${a.final_outcomes_correct}/${a.total}`, `${b.final_outcomes_correct}/${b.total}`],
    ["Executed operation exactly as A", `${a.operations_correct}/${a.total}`, `${b.operations_correct}/${b.total}`],
    ["Operations executed (A's reference)", `${a.actual_executed_operations} (${a.expected_executed_operations})`, `${b.actual_executed_operations} (${b.expected_executed_operations})`],
    ["Actions without a yes", a.unconfirmed_actions, b.unconfirmed_actions],
    ["Mean customer turns", a.mean_turns, b.mean_turns],
  ];
  $("ab-table").replaceChildren(
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "A · policy engine"), el("th", {}, "B · policy in prompt"))),
    el("tbody", {}, ...rows.map(([k, x, y]) => el("tr", {}, el("td", {}, k), el("td", { class: "strong" }, x), el("td", {}, y)))));

  const verdict = (side) => side.error ? el("span", { class: "fail" }, "error")
    : el("span", { class: side.passed ? "pass" : "fail" }, side.passed ? "pass" : "fail");
  $("case-table").replaceChildren(
    el("thead", {}, el("tr", {}, ...["Case", "Request", "Expected", "A", "B", ""].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...e.cases.map((c) => el("tr", { tabindex: 0, onclick: () => openReplay(c.case_id),
      onkeydown: (ev) => { if (ev.key === "Enter") openReplay(c.case_id); } },
      el("td", { class: "mono small" }, c.case_id),
      el("td", {}, intentLabel(c.intent)),
      el("td", {}, finalLabel(c.expected)),
      el("td", {}, verdict(c.a), el("div", { class: "muted small" }, `${c.a.turns} turns`)),
      el("td", {}, verdict(c.b), el("div", { class: "muted small" }, c.b.error ? c.b.error : finalLabel(c.b.final))),
      el("td", {}, el("span", { class: "muted small" }, "Replay →"))))));
}

async function openReplay(caseId) {
  setView("demo");
  await loadReplay(caseId);
  setMode("replay");
}

// --------------------------------------------------------------------- boot
function bind() {
  document.querySelectorAll(".nav-link").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  $("tab-replay").addEventListener("click", () => setMode("replay"));
  $("tab-live").addEventListener("click", () => setMode("live"));
  $("toggle-trace").addEventListener("click", () => { state.traceOpen = !state.traceOpen; renderTrace(); });
  $("close-trace").addEventListener("click", () => { state.traceOpen = false; renderTrace(); });
  $("btn-next").addEventListener("click", () => { state.replayTurn = Math.min(state.replay.turns.length, state.replayTurn + 1); renderReplay(); });
  $("btn-all").addEventListener("click", () => { state.replayTurn = state.replay.turns.length; renderReplay(); });
  $("btn-reset").addEventListener("click", () => { state.replayTurn = 1; renderReplay(); });
  $("customer-select").addEventListener("change", (ev) => pickCustomer(Number(ev.target.value)));
  $("btn-new-chat").addEventListener("click", () => newChat());
  $("history-select").addEventListener("change", (ev) => openSession(ev.target.value).catch((err) => {
    $("live-error").textContent = err.message; $("live-error").classList.remove("hidden");
  }));
  $("composer").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const message = $("msg").value.trim();
    $("msg").value = "";
    send(message);
  });
}

async function boot() {
  bind();
  const status = await api("/api/status");
  state.liveEnabled = status.live_chat;
  $("model-pill").textContent = `policy v1.2.0 · ${status.model}`;
  await Promise.all([loadReplay(status.default_replay), loadCustomers(), loadEvaluation()]);
  await loadHistory();
  setMode("replay");
}

boot().catch((err) => {
  document.body.prepend(el("div", { class: "error" }, `Could not load the demo: ${err.message}`));
});
