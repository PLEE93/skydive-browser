"""Localhost-only Skydive Bridge Server for the Chrome Extension and Side Panel.

Binds strictly to 127.0.0.1 (never exposed to the internet).
Endpoints:
  GET  /api/skydive        -> current {enabled, revision, run_state, pending_approval}
  POST /api/skydive        -> toggle {enabled, revision?} (409 on conflict)
  POST /api/stop           -> request immediate cancel of active run & clear pending approval
  POST /api/approve        -> one-tap {decision: "approve"|"deny"} for Decision-2 paused action
  POST /api/command        -> enqueue browser command for Chrome extension & wait for result
  GET  /api/ext/next       -> Chrome extension long-poll for next queued command
  POST /api/ext/result     -> Chrome extension posts command result
  POST /api/run            -> run SkydiveEngine task (server or chrome driver)
"""
from __future__ import annotations

import http.server
import json
import queue
import threading
import time
import uuid
from typing import Any, Dict, Optional

from skydive.engine import SkydiveEngine

_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {"enabled": False, "revision": 0, "updated_at": 0.0}
_RUN_STATE: Dict[str, Any] = {
    "active": False,
    "run_id": "",
    "task": "",
    "status": "idle",
    "cancel_requested": False,
    "updated_at": 0.0,
}
_PENDING_APPROVAL: Optional[Dict[str, Any]] = None
_CMD_QUEUE: "queue.Queue[Dict[str, Any]]" = queue.Queue()
_RESULTS: Dict[str, Dict[str, Any]] = {}
_WAITERS: Dict[str, threading.Event] = {}


def get_mode() -> Dict[str, Any]:
    with _LOCK:
        return {
            **_STATE,
            "run_state": dict(_RUN_STATE),
            "pending_approval": dict(_PENDING_APPROVAL) if _PENDING_APPROVAL else None,
        }


def set_mode(enabled: bool, expected_revision: Optional[int] = None) -> tuple[int, Dict[str, Any]]:
    global _PENDING_APPROVAL
    with _LOCK:
        if expected_revision is not None:
            if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
                return 400, {"error": "revision must be an integer", **_STATE}
            if expected_revision != _STATE["revision"]:
                return 409, {"error": "revision_conflict", **_STATE}
        _STATE["enabled"] = bool(enabled)
        _STATE["revision"] += 1
        _STATE["updated_at"] = round(time.time(), 3)
        if not _STATE["enabled"] and (_RUN_STATE.get("active") or _PENDING_APPROVAL is not None):
            _RUN_STATE["cancel_requested"] = True
            _RUN_STATE["active"] = False
            _RUN_STATE["status"] = "cancelled"
            _RUN_STATE["updated_at"] = _STATE["updated_at"]
            _PENDING_APPROVAL = None
        return 200, {
            **_STATE,
            "run_state": dict(_RUN_STATE),
            "pending_approval": dict(_PENDING_APPROVAL) if _PENDING_APPROVAL else None,
        }


def request_stop() -> Dict[str, Any]:
    global _PENDING_APPROVAL
    with _LOCK:
        _RUN_STATE["cancel_requested"] = True
        _RUN_STATE["active"] = False
        _RUN_STATE["status"] = "cancelled"
        _RUN_STATE["updated_at"] = round(time.time(), 3)
        _PENDING_APPROVAL = None
        return {"ok": True, "run_state": dict(_RUN_STATE), "pending_approval": None}


def resolve_approval(decision: str) -> tuple[int, Dict[str, Any]]:
    global _PENDING_APPROVAL
    dec = str(decision or "").strip().lower()
    if dec not in ("approve", "deny"):
        return 400, {"error": "decision must be 'approve' or 'deny'"}
    with _LOCK:
        pending = dict(_PENDING_APPROVAL) if _PENDING_APPROVAL else None
        if not pending:
            return 404, {"error": "no_pending_approval"}
        _PENDING_APPROVAL = None
        _RUN_STATE["status"] = "approved" if dec == "approve" else "denied"
        _RUN_STATE["updated_at"] = round(time.time(), 3)
    return 200, {"ok": True, "decision": dec, "resolved": pending, "run_state": dict(_RUN_STATE)}


class BridgeHandler(http.server.BaseHTTPRequestHandler):
    def _send(self, code: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self._send(200, {"ok": True})

    def do_GET(self) -> None:
        if self.path.startswith("/api/skydive"):
            self._send(200, get_mode())
            return
        if self.path.startswith("/api/ext/next"):
            try:
                cmd = _CMD_QUEUE.get(timeout=15)
                self._send(200, {"command": cmd})
            except queue.Empty:
                self._send(200, {"command": None})
            return
        self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:
        global _PENDING_APPROVAL
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send(400, {"error": "invalid_json"})
            return
        if not isinstance(body, dict):
            self._send(400, {"error": "json object required"})
            return

        if self.path.startswith("/api/skydive"):
            if "enabled" not in body or not isinstance(body["enabled"], bool):
                self._send(400, {"error": "enabled boolean required"})
                return
            if "revision" in body and (body["revision"] is None or isinstance(body["revision"], bool) or not isinstance(body["revision"], int)):
                self._send(400, {"error": "revision must be an integer"})
                return
            code, st = set_mode(body["enabled"], body.get("revision"))
            self._send(code, st)
            return

        if self.path.startswith("/api/stop"):
            self._send(200, request_stop())
            return

        if self.path.startswith("/api/approve"):
            code, res = resolve_approval(body.get("decision", ""))
            self._send(code, res)
            return

        if self.path.startswith("/api/ext/result"):
            cid = str(body.get("id") or "")
            if cid:
                _RESULTS[cid] = body.get("result") if isinstance(body.get("result"), dict) else body
                ev = _WAITERS.get(cid)
                if ev:
                    ev.set()
            self._send(200, {"ok": True})
            return

        if self.path.startswith("/api/command"):
            cid = f"cmd_{uuid.uuid4().hex[:10]}"
            ev = threading.Event()
            _WAITERS[cid] = ev
            _CMD_QUEUE.put({"id": cid, "action": body.get("action"), "params": body.get("params") or {}})
            ok = ev.wait(timeout=25)
            _WAITERS.pop(cid, None)
            if not ok:
                self._send(504, {"ok": False, "error": "extension_timeout"})
                return
            res = _RESULTS.pop(cid, {"ok": False, "error": "missing_result"})
            self._send(200, res)
            return

        if self.path.startswith("/api/run"):
            st = get_mode()
            driver_type = str(body.get("driver") or "chrome")
            if driver_type == "chrome" and not st["enabled"]:
                self._send(403, {"status": "refused", "error": "skydive_off", "message": "Toggle SKYDIVE ON first."})
                return
            task = str(body.get("task") or "").strip()
            if not task:
                self._send(400, {"error": "task required"})
                return
            run_id = f"sky_{uuid.uuid4().hex[:10]}"
            with _LOCK:
                _RUN_STATE.update({
                    "active": True,
                    "run_id": run_id,
                    "task": task[:160],
                    "status": "running",
                    "cancel_requested": False,
                    "updated_at": round(time.time(), 3),
                })
                _PENDING_APPROVAL = None
            eng = SkydiveEngine(
                execution_model=str(body.get("model") or "glm-5.3-flash"),
                driver_type=driver_type,
                mode=str(body.get("mode") or ("safety" if driver_type == "chrome" else "autonomous")),
                use_decision_2=bool(body.get("use_decision_2", True)),
            )
            try:
                res = eng.run(task=task, start_url=body.get("url") or None, max_steps=int(body.get("max_steps") or 10))
                summary = res.get("summary") or {}
                final_status = str(summary.get("status") or "completed")
                with _LOCK:
                    _RUN_STATE.update({
                        "active": False,
                        "status": final_status,
                        "updated_at": round(time.time(), 3),
                    })
                    if final_status == "needs_approval":
                        fo = res.get("final_output") or {}
                        ctrl = fo.get("matched_control") or {}
                        prop = fo.get("proposed_step") or {}
                        _PENDING_APPROVAL = {
                            "run_id": run_id,
                            "action_type": prop.get("action_type") or "click",
                            "target_label": ctrl.get("label") or prop.get("target_hint") or "target",
                            "reason": fo.get("reason") or "Decision 2 flagged risky/external action",
                        }
                self._send(200, res)
            finally:
                eng.close()
            return

        self._send(404, {"error": "not_found"})

    def log_message(self, *args) -> None:
        pass


def serve(host: str = "127.0.0.1", port: int = 8765) -> None:
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("Skydive Bridge only binds to 127.0.0.1 / localhost for safety.")
    srv = http.server.ThreadingHTTPServer((host, port), BridgeHandler)
    print(f"Skydive local bridge listening on http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
