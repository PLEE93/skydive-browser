import skydive.server as srv


def test_disable_cancels_active_run_and_clears_approval():
    with srv._LOCK:
        srv._STATE["enabled"] = True
        srv._STATE["revision"] = 10
        srv._RUN_STATE.update({"active": True, "cancel_requested": False, "status": "running"})
        srv._PENDING_APPROVAL = {"action_type": "click", "target_label": "Delete", "reason": "risky"}

    code, st = srv.set_mode(False, expected_revision=10)
    assert code == 200
    assert st["enabled"] is False
    assert st["revision"] == 11
    assert st["run_state"]["active"] is False
    assert st["run_state"]["cancel_requested"] is True
    assert st["run_state"]["status"] == "cancelled"
    assert st["pending_approval"] is None
