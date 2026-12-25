"use strict";
const BRIDGE = "http://127.0.0.1:8765";
const toggleBtn = document.getElementById("skydive-toggle");
const modelSel = document.getElementById("model-select");
const taskInput = document.getElementById("task-input");
const sendBtn = document.getElementById("send-btn");
const micBtn = document.getElementById("mic-btn");
const logEl = document.getElementById("log");
const liveBar = document.getElementById("live-bar");
const liveDot = document.getElementById("live-dot");
const liveStatus = document.getElementById("live-status");
const stopBtn = document.getElementById("stop-btn");
const approvalCard = document.getElementById("approval-card");
const approvalText = document.getElementById("approval-text");
const approveBtn = document.getElementById("approve-btn");
const denyBtn = document.getElementById("deny-btn");

let rev = null;
let enabled = false;
let stateEpoch = 0;
let pollTimer = null;

function ensurePolling() {
  if (enabled && !pollTimer) {
    pollTimer = setInterval(sync, 2500);
  } else if (!enabled && pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

function applySnapshot(d, reqEpoch) {
  if (!d || typeof d !== "object") return;
  if (typeof reqEpoch === "number" && reqEpoch < stateEpoch) return;
  if (typeof d.revision === "number" && typeof rev === "number" && d.revision < rev) return;
  if (typeof d.revision === "number") rev = d.revision;
  paint(d);
  ensurePolling();
}

function appendLog(text) {
  const pre = document.createElement("pre");
  pre.textContent = text;
  logEl.appendChild(pre);
  logEl.scrollTop = logEl.scrollHeight;
}

function paint(state) {
  enabled = !!(state && state.enabled);
  toggleBtn.setAttribute("data-active", enabled ? "1" : "0");
  toggleBtn.textContent = enabled ? "SKYDIVE ON" : "SKYDIVE";
  liveBar.classList.toggle("visible", enabled);
  if (!enabled) return;

  const rs = (state && state.run_state) || {};
  const appr = (state && state.pending_approval) || null;
  stopBtn.style.display = rs.active ? "inline-block" : "none";
  liveDot.classList.toggle("paused", !!appr);
  if (appr) {
    liveStatus.textContent = "Paused: approval required";
    approvalText.textContent = `${appr.action_type || "click"} "${appr.target_label || "target"}" — ${appr.reason || "risky action"}`;
    approvalCard.classList.add("visible");
  } else {
    approvalCard.classList.remove("visible");
    liveStatus.textContent = rs.active ? `Working: ${rs.task || "running"}` : "Ready on active tab";
  }
}

async function sync() {
  const reqEpoch = stateEpoch;
  try {
    const r = await fetch(`${BRIDGE}/api/skydive`);
    if (r.ok) { applySnapshot(await r.json(), reqEpoch); }
  } catch (_) {}
}

toggleBtn.addEventListener("click", async () => {
  const reqEpoch = ++stateEpoch;
  const r = await fetch(`${BRIDGE}/api/skydive`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: !enabled, revision: rev })
  });
  if (r.ok) { applySnapshot(await r.json(), reqEpoch); }
  else if (r.status === 409) { sync(); }
});

stopBtn.addEventListener("click", async () => {
  const reqEpoch = ++stateEpoch;
  await fetch(`${BRIDGE}/api/stop`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  appendLog("[STOP requested]");
  if (reqEpoch === stateEpoch) sync();
});

async function sendApproval(decision) {
  const reqEpoch = ++stateEpoch;
  const r = await fetch(`${BRIDGE}/api/approve`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision })
  });
  const d = await r.json();
  appendLog(`[${decision.toUpperCase()}] ${JSON.stringify(d)}`);
  if (reqEpoch === stateEpoch) sync();
}

approveBtn.addEventListener("click", () => sendApproval("approve"));
denyBtn.addEventListener("click", () => sendApproval("deny"));

async function runTask() {
  const task = taskInput.value.trim();
  if (!task) return;
  taskInput.value = "";
  appendLog(`> [${modelSel.value}] ${task}`);
  const r = await fetch(`${BRIDGE}/api/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task, model: modelSel.value, driver: "chrome", mode: "safety" })
  });
  const d = await r.json();
  appendLog(JSON.stringify(d.summary || d, null, 2));
  sync();
}

sendBtn.addEventListener("click", runTask);
taskInput.addEventListener("keydown", (e) => { if (e.key === "Enter") runTask(); });

// Trigger-word dictation (Web Speech API, no realtime TTS/STT; say "send" to submit)
let rec = null;
micBtn.addEventListener("click", () => {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { appendLog("SpeechRecognition not supported in this browser."); return; }
  if (rec) { rec.stop(); rec = null; micBtn.textContent = "MIC"; return; }
  rec = new SR();
  rec.continuous = true;
  rec.interimResults = false;
  rec.onresult = (ev) => {
    const phrase = ev.results[ev.results.length - 1][0].transcript.trim();
    if (/\bsend\b$/i.test(phrase)) {
      const cleaned = phrase.replace(/\bsend\b$/i, "").trim();
      if (cleaned) taskInput.value = (taskInput.value + " " + cleaned).trim();
      runTask();
    } else {
      taskInput.value = (taskInput.value + " " + phrase).trim();
    }
  };
  rec.start();
  micBtn.textContent = "STOP";
});

sync();
