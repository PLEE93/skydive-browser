"""Self-contained tests for the open-source Skydive Browser Ecosystem."""
from __future__ import annotations

import http.server
import json
import threading
import pytest

from skydive.decision import (
    DECISION_2_MODEL,
    FALLBACK_MODEL,
    DecisionSafetyRefusal,
    call_decision_2,
    set_loopback_base,
)
from skydive.guard import judge
from skydive.models import Control, DecisionPick, PageFrame, StepProposal
from skydive.server import get_mode, set_mode


def test_hover_v099_guard_thresholds():
    frame = PageFrame(
        url="https://example.com",
        title="Demo",
        controls=[
            Control(id="c0", label="Search docs", role="link", tag="a", href="/docs"),
            Control(id="c1", label="Password", role="textbox", tag="input", input_type="password", is_password=True),
        ],
        visible_text="Welcome to Demo",
    )
    step = StepProposal(goal="Click Search docs", action_type="click", target_hint="Search docs", explicit_click=True)
    ok = DecisionPick(choice="c0", confidence=0.95, external=0.05, injection=0.01, previous=0.99, clarity=1.9, model=DECISION_2_MODEL)

    assert judge(frame, step, ok, mode="safety").verdict == "allow"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "injection": 0.45}), mode="autonomous").verdict == "block"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "previous": 0.49}), mode="autonomous", after_prev_step=True).verdict == "block"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "confidence": 0.69}), mode="safety").verdict == "escalate"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "clarity": 1.34}), mode="safety").verdict == "escalate"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "external": 0.35}), mode="safety").verdict == "confirm"
    assert judge(frame, step, DecisionPick(**{**ok.to_dict(), "choice": "c1"}), mode="safety").verdict == "confirm"

    fb = DecisionPick(**{**ok.to_dict(), "model": FALLBACK_MODEL, "fallback_used": True})
    assert judge(frame, step, fb, mode="autonomous").verdict == "block"
    assert judge(frame, step, fb, mode="safety").verdict == "confirm"


def test_decision2_safety_refusal_is_fail_closed():
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.dumps({"error": {"message": "Blocked by SAFETY filter"}}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args): pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        set_loopback_base(f"http://127.0.0.1:{srv.server_address[1]}")
        frame = PageFrame(url="https://example.com", title="T", controls=[Control(id="c0", label="Go", role="button")])
        step = StepProposal(goal="Click Go", action_type="click")
        with pytest.raises(DecisionSafetyRefusal):
            call_decision_2(frame, step)
    finally:
        set_loopback_base(None)
        srv.shutdown()


def test_local_bridge_skydive_toggle_revision():
    s0 = get_mode()
    c1, s1 = set_mode(True, expected_revision=s0["revision"])
    assert c1 == 200 and s1["enabled"] is True
    c_conflict, _ = set_mode(False, expected_revision=s0["revision"])
    assert c_conflict == 409
    c2, s2 = set_mode(False, expected_revision=s1["revision"])
    assert c2 == 200 and s2["enabled"] is False


def test_bridge_stop_and_approval_flow():
    import skydive.server as srv
    code, st = srv.set_mode(True)
    assert code == 200 and st["enabled"] is True
    srv._PENDING_APPROVAL = {
        "run_id": "sky_test1",
        "action_type": "click",
        "target_label": "Submit Payment",
        "reason": "destructive/external action",
    }
    state = srv.get_mode()
    assert state["pending_approval"]["target_label"] == "Submit Payment"
    code, res = srv.resolve_approval("approve")
    assert code == 200 and res["decision"] == "approve"
    assert srv.get_mode()["pending_approval"] is None
    stop_res = srv.request_stop()
    assert stop_res["ok"] is True and stop_res["run_state"]["status"] == "cancelled"


def test_bridge_strict_revision_validation():
    from skydive import server as srv
    code, st = srv.set_mode(True, expected_revision="not-an-int")
    assert code == 400
    code2, _ = srv.set_mode(True, expected_revision=True)
    assert code2 == 400
