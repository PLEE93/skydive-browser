"use strict";
const BRIDGE = "http://127.0.0.1:8765";
const toggleBtn = document.getElementById("skydive-toggle");
const modelSel = document.getElementById("model-select");
const taskInput = document.getElementById("task-input");
const sendBtn = document.getElementById("send-btn");
const micBtn = document.getElementById("mic-btn");
const logEl = document.getElementById("log");

let rev = null;
let enabled = false;

function appendLog(text) {
  const pre = document.createElement("pre");
  pre.textContent = text;
  logEl.appendChild(pre);
  logEl.scrollTop = logEl.scrollHeight;
}

function paint(on) {
  enabled = !!on;
  toggleBtn.setAttribute("data-active", enabled ? "1" : "0");
  toggleBtn.textContent = enabled ? "SKYDIVE ON" : "SKYDIVE";
}

async function sync() {
  try {
    const r = await fetch(`${BRIDGE}/api/skydive`);
    if (r.ok) { const d = await r.json(); rev = d.revision; paint(d.enabled); }
  } catch (_) {}
}

toggleBtn.addEventListener("click", async () => {
  const r = await fetch(`${BRIDGE}/api/skydive`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled: !enabled, revision: rev })
  });
  if (r.ok) { const d = await r.json(); rev = d.revision; paint(d.enabled); }
});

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
    if (/send$/i.test(phrase)) {
      const cleaned = phrase.replace(/send$/i, "").trim();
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
