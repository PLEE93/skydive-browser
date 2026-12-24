"""Skydive Orchestration Engine.

Combines:
  - Switchable execution model (default `glm-5.3-flash`)
  - Exact Hover v0.9.9 Gemini Decision 2 five-check click verifier
  - Deterministic pre-click guard (`skydive_guard.judge`)
  - Dual persistent browser drivers (`server` Playwright Chromium | `chrome` live Chrome extension)
  - Full audited trace (every model call, Decision 2 latency/probabilities/tokens/cost, guard verdict)
  - Live `verify_model_switch()` proof comparing two execution models on the same browser task
"""
from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

from skydive.decision import (
    DECISION_2_MODEL,
    DecisionSafetyRefusal,
    DecisionUnavailable,
    call_decision_2,
)
from skydive.drivers import BaseSkydiveDriver, ChromeExtensionDriver, ServerPlaywrightDriver
from skydive.guard import judge
from skydive.llm import (
    DEFAULT_EXECUTION_MODEL,
    ModelRoute,
    propose_next_step,
    resolve_model_route,
    second_opinion_or_fallback_pick,
)
from skydive.models import (
    DecisionPick,
    GuardVerdict,
    PageFrame,
    RunTrace,
    StepProposal,
    TraceEvent,
)


class SkydiveEngine:
    """End-to-end Skydive browser controller with switchable model + Decision 2 guard."""

    def __init__(
        self,
        *,
        execution_model: str = DEFAULT_EXECUTION_MODEL,
        driver: Optional[BaseSkydiveDriver] = None,
        driver_type: str = "server",
        mode: str = "safety",
        use_decision_2: bool = True,
        include_screenshot: bool = False,
        google_api_key: Optional[str] = None,
        decision_base_url: Optional[str] = None,
        model_api_base: Optional[str] = None,
        model_api_key: Optional[str] = None,
        tab_id: Optional[int] = None,
    ) -> None:
        self.execution_model = execution_model or DEFAULT_EXECUTION_MODEL
        self.route: ModelRoute = resolve_model_route(
            self.execution_model, api_base=model_api_base, api_key=model_api_key
        )
        self.mode = mode
        self.use_decision_2 = use_decision_2
        self.include_screenshot = include_screenshot
        self.google_api_key = google_api_key
        self.decision_base_url = decision_base_url
        self._owns_driver = driver is None
        if driver is not None:
            self.driver = driver
        elif driver_type == "chrome":
            self.driver = ChromeExtensionDriver(tab_id=tab_id)
        else:
            self.driver = ServerPlaywrightDriver()

    def switch_model(
        self,
        new_model: str,
        *,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> ModelRoute:
        """Switch the active execution model on the fly while keeping browser & guard intact."""
        self.execution_model = new_model
        self.route = resolve_model_route(new_model, api_base=api_base, api_key=api_key)
        return self.route

    def observe(self, *, include_screenshot: Optional[bool] = None) -> PageFrame:
        shot = self.include_screenshot if include_screenshot is None else include_screenshot
        return self.driver.observe(include_screenshot=shot)

    def _verify_step(
        self,
        frame: PageFrame,
        step: StepProposal,
        prev_action: Optional[str],
        trace: RunTrace,
    ) -> tuple[Optional[DecisionPick], GuardVerdict]:
        """Run Decision 2 five-check verification + deterministic guard + optional escalation."""
        pick: Optional[DecisionPick] = None

        # Local guard runs BEFORE sending anything to Google Decision 2 (Hover security invariant)
        from skydive.guard import is_private_page, detect_local_injection
        if is_private_page(frame):
            verdict = GuardVerdict("block", "Private or restricted page (blocked locally before Decision 2)")
            trace.add(TraceEvent(kind="guard", model="local-guard", purpose="pre_decision_block", detail=verdict.to_dict()))
            return None, verdict
        local_inj = detect_local_injection(frame)
        if local_inj:
            verdict = GuardVerdict("block", f"Untrusted instructions detected locally before Decision 2: '{local_inj}'")
            trace.add(TraceEvent(kind="guard", model="local-guard", purpose="pre_decision_block", detail=verdict.to_dict()))
            return None, verdict

        if self.use_decision_2:
            try:
                pick = call_decision_2(
                    frame,
                    step,
                    prev_action=prev_action,
                    api_key=self.google_api_key,
                    base_url=self.decision_base_url,
                    include_screenshot=self.include_screenshot,
                )
                trace.add(
                    TraceEvent(
                        kind="decision_2",
                        model=pick.model,
                        purpose="five_check",
                        latency_ms=pick.latency_ms,
                        input_tokens=pick.input_tokens,
                        output_tokens=0,
                        cost_usd=pick.cost_usd,
                        detail={
                            "choice": pick.choice,
                            "confidence": round(pick.confidence, 4),
                            "external": round(pick.external, 4),
                            "injection": round(pick.injection, 4),
                            "previous": round(pick.previous, 4),
                            "clarity": round(pick.clarity, 4),
                        },
                    )
                )
            except DecisionSafetyRefusal as exc:
                # Fail closed: NEVER ask another model when Google safety refused the screen.
                verdict = GuardVerdict("block", str(exc))
                trace.add(
                    TraceEvent(
                        kind="guard",
                        model=DECISION_2_MODEL,
                        purpose="safety_refusal_block",
                        detail=verdict.to_dict(),
                    )
                )
                return None, verdict
            except DecisionUnavailable as exc:
                trace.add(
                    TraceEvent(
                        kind="error",
                        model=DECISION_2_MODEL,
                        purpose="decision_2_unavailable",
                        detail={"error": str(exc)},
                    )
                )
                pick = None

        if pick is None:
            # Stand-in fallback using main execution model
            pick, lat_ms, usage = second_opinion_or_fallback_pick(
                self.route, frame, step, prev_action=prev_action, reason="decision_2_unavailable"
            )
            trace.add(
                TraceEvent(
                    kind="escalate",
                    model=self.route.model_name,
                    purpose="fallback_five_check",
                    latency_ms=lat_ms,
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                    detail={"choice": pick.choice, "confidence": pick.confidence, "fallback_used": True},
                )
            )

        verdict = judge(
            frame,
            step,
            pick,
            mode=self.mode,
            after_prev_step=bool(prev_action),
        )
        trace.add(
            TraceEvent(
                kind="guard",
                model=pick.model,
                purpose="judge",
                detail=verdict.to_dict(),
            )
        )

        # If Decision 2 returned Escalate (ambiguous / low confidence), ask execution model once
        if verdict.verdict == "escalate" and not pick.fallback_used:
            esc_pick, lat_ms, usage = second_opinion_or_fallback_pick(
                self.route, frame, step, prev_action=prev_action, reason="decision_2_escalate"
            )
            # Decision 2 DID answer and cleared injection/prev_step; preserve its calibrated risk scores
            # while marking this as a second-opinion resolution rather than a Decision 2 outage.
            esc_pick.model = "planner-second-opinion"
            esc_pick.fallback_used = False
            esc_pick.injection = max(esc_pick.injection, pick.injection)
            esc_pick.external = max(esc_pick.external, pick.external)
            esc_pick.previous = pick.previous
            trace.add(
                TraceEvent(
                    kind="escalate",
                    model=self.route.model_name,
                    purpose="second_opinion",
                    latency_ms=lat_ms,
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                    detail={"choice": esc_pick.choice, "confidence": esc_pick.confidence},
                )
            )
            verdict = judge(
                frame,
                step,
                esc_pick,
                mode=self.mode,
                after_prev_step=bool(prev_action),
            )
            trace.add(
                TraceEvent(
                    kind="guard",
                    model=esc_pick.model,
                    purpose="judge_after_escalate",
                    detail=verdict.to_dict(),
                )
            )
            pick = esc_pick

        return pick, verdict

    def run(
        self,
        task: str,
        *,
        start_url: Optional[str] = None,
        max_steps: int = 12,
        include_auth_artifacts: bool = False,
    ) -> Dict[str, Any]:
        """Run a multi-step Skydive browser task end-to-end with full trace."""
        run_id = f"sky_{uuid.uuid4().hex[:12]}"
        trace = RunTrace(
            run_id=run_id,
            task=task,
            execution_model=self.route.model_name,
            verifier_model=DECISION_2_MODEL if self.use_decision_2 else "disabled",
            driver=self.driver.driver_name,
            mode=self.mode,
        )
        history: List[Dict[str, Any]] = []
        prev_action: Optional[str] = None
        last_clicked_id: Optional[str] = None

        try:
            if start_url:
                nav = self.driver.navigate(start_url)
                trace.add(TraceEvent(kind="action", purpose="start_navigate", detail=nav))

            for step_idx in range(1, max_steps + 1):
                frame = self.observe()
                if last_clicked_id and frame.control_by_id(last_clicked_id) is None:
                    frame.previous_click_removed = True
                trace.add(
                    TraceEvent(
                        kind="observe",
                        purpose=f"step_{step_idx}",
                        detail={
                            "url": frame.url,
                            "title": frame.title,
                            "control_count": len(frame.controls),
                            "snapshot_id": frame.snapshot_id,
                        },
                    )
                )

                proposal, plan_ms, plan_usage = propose_next_step(self.route, task, frame, history)
                trace.add(
                    TraceEvent(
                        kind="planner",
                        model=self.route.model_name,
                        purpose=f"step_{step_idx}",
                        latency_ms=plan_ms,
                        input_tokens=int(plan_usage.get("prompt_tokens") or 0),
                        output_tokens=int(plan_usage.get("completion_tokens") or 0),
                        detail={
                            "served_model": str(plan_usage.get("served_model") or self.route.model_name),
                            "goal": proposal.goal,
                            "action_type": proposal.action_type,
                            "target_id": proposal.target_id,
                            "target_hint": proposal.target_hint,
                            "reasoning": proposal.reasoning,
                        },
                    )
                )

                # Non-click structural actions
                if proposal.action_type == "complete":
                    trace.status = "completed"
                    trace.final_output = proposal.extracted_data or {
                        "summary": proposal.reasoning or proposal.goal,
                        "url": frame.url,
                        "title": frame.title,
                    }
                    break

                if proposal.action_type == "extract":
                    history.append({"step": step_idx, "action": "extract", "data": proposal.extracted_data})
                    trace.status = "completed"
                    trace.final_output = proposal.extracted_data or {"visible_text": frame.visible_text[:1500]}
                    break

                if proposal.action_type == "navigate" and proposal.url:
                    nav = self.driver.navigate(proposal.url)
                    trace.add(TraceEvent(kind="action", purpose="navigate", detail=nav))
                    prev_action = f"Navigated to {proposal.url}"
                    last_clicked_id = None
                    history.append({"step": step_idx, "action": "navigate", "url": proposal.url})
                    continue

                if proposal.action_type == "scroll":
                    scr = self.driver.scroll(proposal.direction, proposal.amount)
                    trace.add(TraceEvent(kind="action", purpose="scroll", detail=scr))
                    prev_action = f"Scrolled {proposal.direction}"
                    history.append({"step": step_idx, "action": "scroll", "direction": proposal.direction})
                    continue

                if proposal.action_type == "press_key":
                    pk = self.driver.press_key(proposal.key or "Enter")
                    trace.add(TraceEvent(kind="action", purpose="press_key", detail=pk))
                    prev_action = f"Pressed {proposal.key or 'Enter'}"
                    history.append({"step": step_idx, "action": "press_key", "key": proposal.key})
                    continue

                if proposal.action_type == "wait":
                    time.sleep(1.0)
                    history.append({"step": step_idx, "action": "wait"})
                    continue

                # Interactive click / type -> MUST pass Decision 2 five-check + deterministic guard
                pick, verdict = self._verify_step(frame, proposal, prev_action, trace)

                if verdict.verdict == "complete":
                    trace.status = "completed"
                    trace.final_output = proposal.extracted_data or {
                        "summary": verdict.reason,
                        "url": frame.url,
                    }
                    break

                if verdict.verdict == "wait":
                    time.sleep(1.0)
                    history.append({"step": step_idx, "action": "wait_loading"})
                    continue

                if verdict.verdict == "block":
                    trace.status = "blocked"
                    trace.error = verdict.reason
                    break

                if verdict.verdict in ("confirm", "preview"):
                    trace.status = "needs_approval" if verdict.verdict == "confirm" else "completed"
                    trace.final_output = {
                        "pending_approval": verdict.verdict == "confirm",
                        "reason": verdict.reason,
                        "proposed_step": proposal.to_dict(),
                        "decision_pick": pick.to_dict() if pick else None,
                        "matched_control": verdict.matched_control.to_dict() if verdict.matched_control else None,
                    }
                    break

                if verdict.verdict == "allow" and verdict.matched_control is not None:
                    ctrl = verdict.matched_control
                    if proposal.action_type == "type":
                        act_res = self.driver.type_text(ctrl, proposal.text, submit=False)
                        prev_action = f"Typed into {ctrl.role} '{ctrl.label}'"
                        last_clicked_id = None
                    else:
                        act_res = self.driver.click(ctrl)
                        prev_action = f"Clicked {ctrl.role} '{ctrl.label}'"
                        last_clicked_id = ctrl.id
                    trace.add(TraceEvent(kind="action", purpose=proposal.action_type, detail=act_res))
                    history.append(
                        {
                            "step": step_idx,
                            "action": proposal.action_type,
                            "control": ctrl.id,
                            "label": ctrl.label,
                            "verified_by": pick.model if pick else "",
                        }
                    )
                else:
                    trace.status = "blocked"
                    trace.error = f"Unhandled guard verdict: {verdict.verdict} ({verdict.reason})"
                    break
            else:
                trace.status = "max_steps"
        except Exception as exc:
            trace.status = "failed"
            trace.error = str(exc)
        finally:
            trace.finished_at = time.time()

        out = trace.to_dict()
        if include_auth_artifacts:
            out["auth_artifacts"] = self.driver.inspect_auth_artifacts()
        return out

    def close(self) -> None:
        if self._owns_driver:
            self.driver.close()


def verify_model_switch(
    task: str,
    start_url: str,
    *,
    model_a: str = "glm-5.3-flash",
    model_b: str = "glm-5.4",
    mode: str = "autonomous",
    max_steps: int = 4,
) -> Dict[str, Any]:
    """Prove the switchable execution model architecture on the same live browser task.

    Runs the exact same task twice on fresh persistent browser contexts — once with
    `model_a` and once with `model_b` — both verified by live Gemini Decision 2,
    returning side-by-side traces proving both models drove the same verifier & driver.
    """
    results: Dict[str, Any] = {}
    for label, model in (("run_a", model_a), ("run_b", model_b)):
        eng = SkydiveEngine(
            execution_model=model,
            driver_type="server",
            mode=mode,
            use_decision_2=True,
        )
        try:
            res = eng.run(task, start_url=start_url, max_steps=max_steps)
            results[label] = res
        finally:
            eng.close()

    sum_a = results["run_a"]["summary"]
    sum_b = results["run_b"]["summary"]
    switched_ok = (
        sum_a["execution_model"] == model_a
        and sum_b["execution_model"] == model_b
        and sum_a["execution_model"] != sum_b["execution_model"]
        and sum_a["status"] == "completed"
        and sum_b["status"] == "completed"
        and sum_a["decision_2_calls"] >= 1
        and sum_b["decision_2_calls"] >= 1
    )
    return {
        "model_switch_proven": switched_ok,
        "model_a": model_a,
        "model_b": model_b,
        "summary_a": sum_a,
        "summary_b": sum_b,
        "run_a": results["run_a"],
        "run_b": results["run_b"],
    }
