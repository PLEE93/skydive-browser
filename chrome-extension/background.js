"use strict";
const BRIDGE = "http://127.0.0.1:8765";
let snapCounter = 0;
const snapStore = new Map();

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

async function getActiveTab(tabId) {
  if (tabId) return await chrome.tabs.get(tabId);
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab;
}

async function runCommand(cmd) {
  const { action, params = {} } = cmd;
  const tab = await getActiveTab(params.tab_id);
  if (!tab) return { ok: false, error: "no_active_tab" };

  if (action === "navigate") {
    await chrome.tabs.update(tab.id, { url: params.url });
    return { ok: true, tab_id: tab.id, url: params.url };
  }

  if (action === "ax_snapshot") {
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        const els = Array.from(document.querySelectorAll("a[href],button,input,textarea,select,[role=button],[role=link],[role=textbox]"));
        const refs = [];
        els.slice(0, 120).forEach((el, i) => {
          const r = el.getBoundingClientRect();
          if (r.width < 2 || r.height < 2) return;
          const ref = "e" + i;
          el.setAttribute("data-skydive-ref", ref);
          refs.push({
            ref,
            role: el.getAttribute("role") || el.tagName.toLowerCase(),
            name: (el.getAttribute("aria-label") || el.innerText || el.placeholder || el.name || "").trim().slice(0, 100),
            x: Math.round(r.left + r.width / 2),
            y: Math.round(r.top + r.height / 2),
            value: el.type === "password" ? (el.value ? "[filled]" : "") : String(el.value || "").slice(0, 80)
          });
        });
        return { url: location.href, title: document.title, tree: (document.body.innerText || "").slice(0, 3500), refs };
      }
    });
    const snapshot_id = "snap_" + (++snapCounter);
    snapStore.set(tab.id, snapshot_id);
    return { ok: true, tab_id: tab.id, snapshot_id, ...result };
  }

  if (action === "click_ref" || action === "type_ref") {
    if (params.snapshot_id && snapStore.get(tab.id) !== params.snapshot_id) {
      return { ok: false, error: "stale_ref" };
    }
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      args: [action, params.ref, params.text || "", !!params.submit],
      func: (act, ref, text, submit) => {
        const el = document.querySelector(`[data-skydive-ref="${ref}"]`);
        if (!el) return { ok: false, error: "ref_not_found" };
        el.focus();
        if (act === "click_ref") {
          el.click();
          return { ok: true, clicked: ref };
        }
        el.value = text;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        if (submit) el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
        return { ok: true, typed: ref };
      }
    });
    return result;
  }

  if (action === "scroll") {
    const delta = params.direction === "up" ? -(params.amount || 600) : (params.amount || 600);
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, args: [delta], func: (d) => window.scrollBy(0, d) });
    return { ok: true };
  }

  if (action === "screenshot") {
    const data_url = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 55 });
    return { ok: true, data_url };
  }

  return { ok: false, error: "unknown_action" };
}

async function pollLoop() {
  while (true) {
    try {
      const r = await fetch(`${BRIDGE}/api/ext/next`);
      if (r.ok) {
        const { command } = await r.json();
        if (command) {
          let result;
          try { result = await runCommand(command); } catch (e) { result = { ok: false, error: String(e) }; }
          await fetch(`${BRIDGE}/api/ext/result`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: command.id, result })
          });
        }
      }
    } catch (_) {
      await new Promise(r => setTimeout(r, 1500));
    }
  }
}
pollLoop();
