"use strict";

// All data from the chain is untrusted: it's only ever inserted with textContent.
const $ = (id) => document.getElementById(id);
const state = { info: null, settings: null, chains: {} };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let body = null;
  try { body = await response.json(); } catch { /* no body */ }
  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status}).`;
    if (body && typeof body.detail === "string") message = body.detail;
    else if (body && Array.isArray(body.detail)) {
      message = body.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    }
    throw new Error(message);
  }
  return body;
}

const short = (a) => (a && a.length > 16 ? `${a.slice(0, 7)}…${a.slice(-6)}` : a || "");
const fmtDate = (iso) => new Date(iso).toLocaleString(undefined, {
  year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
});

function explorerLink(template, value, text) {
  if (!template || !value || state.lastChain === "demo") return el("span", { class: "mono", text });
  const href = template.replace("{tx}", encodeURIComponent(value)).replace("{address}", encodeURIComponent(value));
  return el("a", { class: "mono", href, target: "_blank", rel: "noopener noreferrer", text });
}

// -- tabs -----------------------------------------------------------------------
for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    for (const t of document.querySelectorAll(".tab")) {
      t.classList.toggle("active", t === tab);
      t.setAttribute("aria-selected", t === tab ? "true" : "false");
    }
    for (const view of document.querySelectorAll(".view")) {
      view.hidden = view.id !== `view-${tab.dataset.view}`;
    }
  });
}

// -- scan -----------------------------------------------------------------------
function setStatus(text, isError = false) {
  const box = $("status");
  box.textContent = text;
  box.classList.toggle("error", isError);
}

function updateHint() {
  const chain = state.chains[$("chain").value];
  if (!chain) return;
  $("chain-hint").textContent = chain.available ? chain.address_hint : chain.reason;
  $("scan-btn").disabled = !chain.available;
  if (chain.id === "demo") $("address").value = chain.address_hint.match(/G[A-Z2-7]{55}/)?.[0] || "";
}

$("chain").addEventListener("change", updateHint);

$("scan-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const chain = $("chain").value;
  const address = $("address").value.trim();
  $("scan-btn").disabled = true;
  setStatus("Scanning… this can take a few seconds for busy wallets.");
  try {
    const result = await api("/api/scan", { method: "POST", body: JSON.stringify({ chain, address }) });
    state.lastChain = chain;
    renderResult(result);
    setStatus("");
    loadHistory();
  } catch (error) {
    $("results").hidden = true;
    setStatus(error.message, true);
  } finally {
    $("scan-btn").disabled = false;
  }
});

const LEVELS = {
  clear: ["No warning signs", "Nothing matched your rules in the activity scanned.", "var(--clear)"],
  low: ["Low risk", "A few minor things worth a glance.", "var(--low)"],
  medium: ["Needs a look", "Some activity matches common fraud patterns.", "var(--medium)"],
  high: ["High risk", "Activity matches serious fraud or takeover patterns. Review it now.", "var(--high)"],
};

function renderResult(r) {
  $("results").hidden = false;
  const [label, text, color] = LEVELS[r.level];
  $("score").textContent = r.score;
  $("gauge").style.setProperty("--pct", r.score);
  $("gauge").style.setProperty("--color", color);
  $("level").textContent = label;
  $("level").style.color = color;
  $("level-text").textContent = text;
  $("balance").textContent = r.balance === null ? "unknown" : `${r.balance} ${r.native_asset}`;
  $("count").textContent = `${r.activity_count}${r.truncated ? "+ (most recent)" : ""}`;
  $("period").textContent = r.period ? `${fmtDate(r.period[0])} – ${fmtDate(r.period[1])}` : "no activity";

  const notes = r.notes.map((n) => el("li", { text: n }));
  if (r.truncated) notes.push(el("li", { text: "Only the most recent activity was scanned. Raise the limit under Rules to scan further back." }));
  $("notes").replaceChildren(...notes);

  const txTemplate = r.chain.explorer_tx_url;
  const findings = $("findings");
  if (!r.findings.length) {
    findings.replaceChildren(el("div", { class: "empty", text: "No findings. That's a good sign, but not a guarantee." }));
  } else {
    findings.replaceChildren(...r.findings.map((f) => el("div", { class: `finding ${f.severity}` },
      el("span", { class: `badge ${f.severity}`, text: f.severity }),
      el("div", { class: "title", text: f.title }),
      el("div", { class: "body", text: f.explanation }),
      f.tx_ids.length ? el("div", { class: "txs" },
        el("span", { class: "muted", text: f.tx_ids.length === 1 ? "Transaction:" : `${f.tx_ids.length} transactions:` }),
        ...f.tx_ids.slice(0, 8).map((tx) => explorerLink(txTemplate, tx, short(tx))),
        f.tx_ids.length > 8 ? el("span", { class: "muted", text: `+${f.tx_ids.length - 8} more` }) : null) : null)));
  }

  const rows = r.activities.map((a) => {
    const worst = ["high", "medium", "low"].find((s) => a.flags.includes(s));
    const classes = [worst ? `flag-${worst}` : "", a.successful ? "" : "failed"].join(" ").trim();
    return el("tr", { class: classes || undefined },
      el("td", { text: fmtDate(a.timestamp) }),
      el("td", {}, el("div", { text: a.description }),
        a.details && a.details.memo ? el("div", { class: "muted small", text: `Memo: ${a.details.memo}` }) : null,
        a.tx_id ? explorerLink(txTemplate, a.tx_id, short(a.tx_id)) : null),
      el("td", {}, ...a.counterparties.slice(0, 3).map((c) => el("div", {}, explorerLink(r.chain.explorer_address_url, c, short(c))))),
      el("td", {}, worst ? el("span", { class: `badge ${worst}`, text: worst }) : ""));
  });
  $("activity").replaceChildren(...rows);
}

async function loadHistory() {
  const items = await api("/api/history").catch(() => []);
  $("history-box").hidden = !items.length;
  $("history").replaceChildren(...items.map((h) => el("li", {},
    el("button", {
      class: "link mono", type: "button", text: `${h.chain_name}: ${short(h.address)}`,
      onclick: () => {
        $("chain").value = h.chain; updateHint(); $("address").value = h.address;
        $("scan-form").requestSubmit();
      },
    }),
    el("span", { class: `badge ${h.level === "clear" ? "low" : h.level}`, text: `${h.score} · ${h.level}` }))));
}

// -- rules ----------------------------------------------------------------------
const NUMBER_FIELDS = ["drain_percent", "outlier_multiplier", "outlier_min_history", "burst_count",
  "burst_window_minutes", "quiet_hours_start", "quiet_hours_end", "baseline_days", "lookalike_chars", "history_limit"];

function assetRows(containerId, values) {
  $(containerId).replaceChildren(...Object.entries(values).map(([asset, value]) =>
    el("label", { class: "asset-row" }, el("span", { text: asset }),
      el("input", { type: "number", step: "any", min: "0", "data-asset": asset, value: String(value) }))));
}

function readAssetRows(containerId) {
  const out = {};
  for (const input of $(containerId).querySelectorAll("input")) {
    if (input.value !== "") out[input.dataset.asset] = Number(input.value);
  }
  return out;
}

function renderSettings(s) {
  state.settings = s;
  $("rule-toggles").replaceChildren(...Object.entries(state.info.rules).map(([id, rule]) =>
    el("label", { class: "toggle" },
      el("input", { type: "checkbox", "data-rule": id, checked: s.enabled[id] !== false }),
      el("span", {}, el("div", { class: "name", text: rule.name }), el("div", { class: "help", text: rule.help })))));
  for (const field of NUMBER_FIELDS) $(field).value = s[field];
  assetRows("large_outflow", s.large_outflow);
  assetRows("dust_threshold", s.dust_threshold);
  $("blocklist").value = s.blocklist.map((e) => (e.note ? `${e.address} # ${e.note}` : e.address)).join("\n");
  $("trusted").value = s.trusted.map((e) => (e.note ? `${e.address} # ${e.note}` : e.address)).join("\n");
}

function parseList(text) {
  return text.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const [address, ...note] = line.split("#");
    return { address: address.trim(), note: note.join("#").trim() };
  }).filter((e) => e.address);
}

async function saveSettings(patch, statusId) {
  const status = $(statusId);
  status.textContent = "Saving…";
  try {
    const saved = await api("/api/settings", { method: "PUT", body: JSON.stringify({ ...state.settings, ...patch }) });
    renderSettings(saved);
    status.textContent = "Saved.";
  } catch (error) {
    status.textContent = error.message;
  }
}

$("rules-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const enabled = {};
  for (const box of document.querySelectorAll("[data-rule]")) enabled[box.dataset.rule] = box.checked;
  const patch = { enabled, large_outflow: readAssetRows("large_outflow"), dust_threshold: readAssetRows("dust_threshold") };
  for (const field of NUMBER_FIELDS) patch[field] = Number($(field).value);
  saveSettings(patch, "rules-status");
});

$("reset-rules").addEventListener("click", async () => {
  renderSettings(await api("/api/settings/reset", { method: "POST" }));
  $("rules-status").textContent = "Defaults restored. Your address lists were kept.";
});

$("lists-form").addEventListener("submit", (event) => {
  event.preventDefault();
  saveSettings({ blocklist: parseList($("blocklist").value), trusted: parseList($("trusted").value) }, "lists-status");
});

// -- start ----------------------------------------------------------------------
(async function start() {
  try {
    state.info = await api("/api/info");
  } catch (error) {
    setStatus(`The app couldn't start: ${error.message}`, true);
    return;
  }
  $("version").textContent = `v${state.info.version}`;
  $("tz-note").textContent = `Times use the ${state.info.timezone} time zone, set in the app's install settings.`;
  for (const chain of state.info.chains) {
    state.chains[chain.id] = chain;
    $("chain").append(el("option", {
      value: chain.id,
      text: chain.available ? chain.name : `${chain.name} (needs setup)`,
    }));
  }
  $("chain").value = state.info.default_chain;
  updateHint();
  renderSettings(await api("/api/settings"));
  loadHistory();
})();
