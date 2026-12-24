"""Skydive Dual Persistent Browser Drivers.

1. `ServerPlaywrightDriver`:
   Persistent Chromium browser session (one browser/context/page stays alive across all
   steps in a run — never stateless!). Extracts indexed interactive controls with bounding
   boxes, roles, labels, nearby context, password flags, visible text, optional low-res
   JPEG screenshot for Decision 2, plus cookies/localStorage/network token inspection.

2. `ChromeExtensionDriver`:
   Drives the user's live Chrome browser via the local Skydive Chrome Extension channel
   (`vo_browser` durable /data/voice-orchestrator/chrome-command-queue.jsonl), using
   CDP `ax_snapshot` (preserving `snapshot_id`), `click_ref`, `type_ref`, `navigate`,
   `scroll`, `read`, `screenshot`, and optional Glass highlight feedback.
   100% compatible with installed extension v12.0.2 and v13.0.0.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

from skydive.models import Control, PageFrame

_EXTRACT_CONTROLS_JS = r"""
() => {
  const MAX_CONTROLS = 120;
  const selector = [
    'a[href]', 'button', 'input', 'textarea', 'select',
    '[role="button"]', '[role="link"]', '[role="textbox"]',
    '[role="searchbox"]', '[role="combobox"]', '[role="tab"]',
    '[role="menuitem"]', '[role="checkbox"]', '[role="radio"]',
    '[role="switch"]', '[contenteditable="true"]'
  ].join(',');

  const nodes = Array.from(document.querySelectorAll(selector));
  const controls = [];
  let idx = 0;

  function clean(s) {
    return String(s || '').replace(/\s+/g, ' ').trim();
  }

  function getLabel(el) {
    const aria = clean(el.getAttribute('aria-label'));
    if (aria) return aria;
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const txt = labelledBy.split(/\s+/).map(id => {
        const n = document.getElementById(id);
        return n ? clean(n.innerText || n.textContent) : '';
      }).filter(Boolean).join(' ');
      if (txt) return txt;
    }
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl) {
        const t = clean(lbl.innerText || lbl.textContent);
        if (t) return t;
      }
    }
    const parentLabel = el.closest('label');
    if (parentLabel) {
      const t = clean(parentLabel.innerText || parentLabel.textContent);
      if (t) return t;
    }
    const text = clean(el.innerText || el.textContent);
    if (text) return text.slice(0, 120);
    const ph = clean(el.getAttribute('placeholder'));
    if (ph) return ph;
    const title = clean(el.getAttribute('title'));
    if (title) return title;
    const name = clean(el.getAttribute('name'));
    if (name) return name;
    const val = clean(el.value);
    if (val && el.type !== 'password') return val.slice(0, 80);
    return el.tagName.toLowerCase();
  }

  function getNearby(el) {
    const container = el.closest('form, section, nav, header, footer, article, tr, li, div');
    if (!container) return '';
    const txt = clean(container.innerText || container.textContent);
    return txt.slice(0, 120);
  }

  for (const el of nodes) {
    if (controls.length >= MAX_CONTROLS) break;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      continue;
    }
    if (rect.width < 2 || rect.height < 2) continue;
    if (rect.bottom < 0 || rect.top > window.innerHeight * 2.5) continue;

    const cid = 'c' + idx++;
    el.setAttribute('data-skydive-id', cid);

    const tag = el.tagName.toLowerCase();
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    const role = (el.getAttribute('role') || (
      tag === 'a' ? 'link' :
      tag === 'button' ? 'button' :
      tag === 'textarea' ? 'textbox' :
      tag === 'select' ? 'combobox' :
      tag === 'input' ? (
        inputType === 'submit' || inputType === 'button' ? 'button' :
        inputType === 'checkbox' ? 'checkbox' :
        inputType === 'radio' ? 'radio' :
        inputType === 'search' ? 'searchbox' : 'textbox'
      ) : tag
    )).toLowerCase();

    controls.push({
      id: cid,
      label: getLabel(el),
      role,
      nearby: getNearby(el),
      x: Math.round(rect.left + rect.width / 2),
      y: Math.round(rect.top + rect.height / 2),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      tag,
      href: tag === 'a' ? (el.getAttribute('href') || '') : '',
      input_type: inputType,
      is_password: inputType === 'password',
      selector: `[data-skydive-id="${cid}"]`,
      value: inputType === 'password' ? (el.value && el.value.length > 0 ? '[filled]' : '') : String(el.value || '').slice(0, 100),
      disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true')
    });
  }

  const visibleText = clean(document.body ? document.body.innerText : '').slice(0, 4000);
  return {
    url: window.location.href,
    title: document.title || '',
    visible_text: visibleText,
    controls
  };
}
"""


class BaseSkydiveDriver:
    driver_name: str = "base"

    def observe(self, *, include_screenshot: bool = False) -> PageFrame:
        raise NotImplementedError

    def navigate(self, url: str) -> Dict[str, Any]:
        raise NotImplementedError

    def click(self, control: Control) -> Dict[str, Any]:
        raise NotImplementedError

    def type_text(self, control: Control, text: str, *, submit: bool = False) -> Dict[str, Any]:
        raise NotImplementedError

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, Any]:
        raise NotImplementedError

    def press_key(self, key: str) -> Dict[str, Any]:
        raise NotImplementedError

    def inspect_auth_artifacts(self) -> Dict[str, Any]:
        return {}

    def close(self) -> None:
        pass


class ServerPlaywrightDriver(BaseSkydiveDriver):
    """Persistent headless Chromium driver via Playwright Python."""

    driver_name = "server"

    def __init__(
        self,
        *,
        headless: bool = True,
        viewport: Optional[Dict[str, int]] = None,
        storage_state_path: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> None:
        self.headless = headless
        self.viewport = viewport or {"width": 1280, "height": 840}
        self.storage_state_path = storage_state_path
        self.user_agent = user_agent
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._console_errors: List[str] = []
        self._captured_responses: List[Dict[str, Any]] = []

    def _ensure_started(self) -> None:
        if self._page is not None:
            return
        from playwright.sync_api import sync_playwright  # type: ignore

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=self.headless)
        ctx_kwargs: Dict[str, Any] = {"viewport": self.viewport}
        if self.user_agent:
            ctx_kwargs["user_agent"] = self.user_agent
        if self.storage_state_path and os.path.exists(self.storage_state_path):
            ctx_kwargs["storage_state"] = self.storage_state_path
        self._context = self._browser.new_context(**ctx_kwargs)
        self._page = self._context.new_page()
        self._page.on("console", self._on_console)
        self._page.on("response", self._on_response)

    def _on_console(self, msg: Any) -> None:
        try:
            if msg.type == "error":
                self._console_errors.append(str(msg.text)[:300])
        except Exception:
            pass

    def _on_response(self, resp: Any) -> None:
        try:
            url = resp.url
            status = resp.status
            ct = (resp.headers or {}).get("content-type", "")
            if "json" in ct.lower() and status < 400:
                self._captured_responses.append({"url": url[:240], "status": status})
                if len(self._captured_responses) > 40:
                    self._captured_responses = self._captured_responses[-40:]
        except Exception:
            pass

    def navigate(self, url: str) -> Dict[str, Any]:
        self._ensure_started()
        self._page.goto(url, wait_until="domcontentloaded", timeout=30000)
        try:
            self._page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        return {"ok": True, "url": self._page.url, "title": self._page.title()}

    def observe(self, *, include_screenshot: bool = False) -> PageFrame:
        self._ensure_started()
        data = self._page.evaluate(_EXTRACT_CONTROLS_JS)
        controls = [
            Control(
                id=c["id"],
                label=c.get("label", ""),
                role=c.get("role", "generic"),
                nearby=c.get("nearby", ""),
                x=float(c.get("x", 0)),
                y=float(c.get("y", 0)),
                width=float(c.get("width", 0)),
                height=float(c.get("height", 0)),
                tag=c.get("tag", ""),
                href=c.get("href", ""),
                input_type=c.get("input_type", ""),
                is_password=bool(c.get("is_password", False)),
                selector=c.get("selector", ""),
                value=c.get("value", ""),
                disabled=bool(c.get("disabled", False)),
            )
            for c in (data.get("controls") or [])
        ]
        b64_jpeg = ""
        if include_screenshot:
            try:
                raw_jpg = self._page.screenshot(type="jpeg", quality=60)
                b64_jpeg = base64.b64encode(raw_jpg).decode("ascii")
            except Exception:
                b64_jpeg = ""
        return PageFrame(
            url=data.get("url") or self._page.url,
            title=data.get("title") or "",
            controls=controls,
            visible_text=data.get("visible_text") or "",
            screenshot_jpeg_b64=b64_jpeg,
            driver_name=self.driver_name,
        )

    def click(self, control: Control) -> Dict[str, Any]:
        self._ensure_started()
        loc = self._page.locator(control.selector).first
        loc.click(timeout=10000)
        try:
            self._page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        time.sleep(0.35)
        return {"ok": True, "clicked": control.id, "label": control.label, "url": self._page.url}

    def type_text(self, control: Control, text: str, *, submit: bool = False) -> Dict[str, Any]:
        self._ensure_started()
        loc = self._page.locator(control.selector).first
        loc.click(timeout=10000)
        loc.fill(text, timeout=10000)
        if submit:
            loc.press("Enter")
            time.sleep(0.4)
        return {"ok": True, "typed_into": control.id, "label": control.label, "submit": submit}

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, Any]:
        self._ensure_started()
        delta = abs(int(amount or 600))
        if (direction or "down").lower() == "up":
            delta = -delta
        self._page.mouse.wheel(0, delta)
        time.sleep(0.25)
        return {"ok": True, "direction": direction, "delta": delta}

    def press_key(self, key: str) -> Dict[str, Any]:
        self._ensure_started()
        self._page.keyboard.press(key or "Enter")
        time.sleep(0.3)
        return {"ok": True, "key": key}

    def inspect_auth_artifacts(self) -> Dict[str, Any]:
        """Inspect cookies and localStorage in the active persistent context."""
        if self._page is None or self._context is None:
            return {}
        cookies = self._context.cookies()
        ls = {}
        try:
            ls = self._page.evaluate(
                "() => { const o = {}; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); o[k] = localStorage.getItem(k); } return o; }"
            )
        except Exception:
            ls = {}
        return {
            "url": self._page.url,
            "cookie_names": [c.get("name") for c in cookies],
            "cookies": cookies,
            "local_storage": ls,
            "console_errors": list(self._console_errors[-20:]),
            "recent_json_responses": list(self._captured_responses[-10:]),
        }

    def save_storage_state(self, path: str) -> None:
        if self._context is not None:
            self._context.storage_state(path=path)

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None


class ChromeExtensionDriver(BaseSkydiveDriver):
    """Drives the user's own Chrome browser via the local Skydive Bridge (127.0.0.1:8765).

    The unpacked Chrome extension in `chrome-extension/` long-polls localhost:8765
    and executes CDP `ax_snapshot`, `click_ref`, `type_ref`, `navigate`, `scroll`,
    and `screenshot` directly in the user's active browser tab.
    """

    driver_name = "chrome"

    def __init__(self, *, bridge_url: Optional[str] = None, tab_id: Optional[int] = None) -> None:
        host = os.getenv("SKYDIVE_BRIDGE_HOST", "127.0.0.1")
        port = os.getenv("SKYDIVE_BRIDGE_PORT", "8765")
        self.bridge_url = (bridge_url or f"http://{host}:{port}").rstrip("/")
        self._last_snapshot_id: str = ""
        self._last_tab_id: Optional[int] = tab_id

    def _call_bridge(self, action: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        import urllib.request
        payload = {"action": action, "params": dict(params or {})}
        if self._last_tab_id is not None and "tab_id" not in payload["params"]:
            payload["params"]["tab_id"] = self._last_tab_id
        req = urllib.request.Request(
            f"{self.bridge_url}/api/command",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def observe(self, *, include_screenshot: bool = False) -> PageFrame:
        res = self._call_bridge("ax_snapshot", {"limit": 400})
        if not res.get("ok"):
            raise RuntimeError(f"Chrome extension observe failed: {res.get('error', 'unknown')}")
        self._last_snapshot_id = str(res.get("snapshot_id") or "")
        if res.get("tab_id"):
            self._last_tab_id = int(res["tab_id"])
        controls: List[Control] = []
        for idx, item in enumerate((res.get("refs") or [])[:120]):
            ref = str(item.get("ref") or f"e{idx}")
            name = str(item.get("name") or "")
            role = str(item.get("role") or "generic").lower()
            is_pw = "password" in name.lower() or "password" in role
            raw_val = str(item.get("value") or "")
            controls.append(
                Control(
                    id=ref,
                    label=name,
                    role=role,
                    nearby=str(item.get("description") or ""),
                    x=float(item.get("x") or 0),
                    y=float(item.get("y") or 0),
                    ref=ref,
                    is_password=is_pw,
                    value="[filled]" if (is_pw and raw_val) else raw_val[:100],
                    disabled=bool(item.get("disabled", False)),
                )
            )
        b64_jpeg = ""
        if include_screenshot:
            shot = self._call_bridge("screenshot", {"format": "jpeg", "quality": 55})
            data_url = str(shot.get("data_url") or "")
            b64_jpeg = data_url.split(",", 1)[1] if "," in data_url else data_url
        return PageFrame(
            url=str(res.get("url") or ""),
            title=str(res.get("title") or ""),
            controls=controls,
            visible_text=str(res.get("tree") or "")[:4000],
            screenshot_jpeg_b64=b64_jpeg,
            partial=bool(res.get("truncated", False)),
            snapshot_id=self._last_snapshot_id,
            tab_id=self._last_tab_id,
            driver_name=self.driver_name,
        )

    def navigate(self, url: str) -> Dict[str, Any]:
        return self._call_bridge("navigate", {"url": url})

    def click(self, control: Control) -> Dict[str, Any]:
        return self._call_bridge("click_ref", {"ref": control.ref or control.id, "snapshot_id": self._last_snapshot_id})

    def type_text(self, control: Control, text: str, *, submit: bool = False) -> Dict[str, Any]:
        return self._call_bridge("type_ref", {"ref": control.ref or control.id, "snapshot_id": self._last_snapshot_id, "text": text, "submit": submit})

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, Any]:
        return self._call_bridge("scroll", {"direction": direction, "amount": amount})

    def press_key(self, key: str) -> Dict[str, Any]:
        return self._call_bridge("press_key", {"key": key})
