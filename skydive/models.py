"""Skydive core data models.

Grounded in Hover v0.9.9 (commit 30b5563ec06b5acd84477d5ca072c0cee1d44af4)
Decision 2 five-check click verification architecture.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional
import time


@dataclass
class Control:
    """Single interactive control observed on a browser page."""
    id: str
    label: str
    role: str = "generic"
    nearby: str = ""
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    tag: str = ""
    href: str = ""
    input_type: str = ""
    is_password: bool = False
    ref: str = ""
    selector: str = ""
    value: str = ""
    disabled: bool = False

    def summary_row(self) -> List[Any]:
        """Compact Hover-compatible element tuple: [id, label, nearby, role, x, y]."""
        return [
            self.id,
            self.label[:120],
            self.nearby[:120],
            self.role[:40],
            int(round(self.x)),
            int(round(self.y)),
            self.value[:80] if not self.is_password else ("[filled]" if self.value else ""),
        ]

    def choice_description(self) -> str:
        parts = [f"{self.role} '{self.label[:80]}'"]
        if self.nearby:
            parts.append(f"near '{self.nearby[:60]}'")
        if self.href:
            parts.append(f"href={self.href[:60]}")
        if self.input_type:
            parts.append(f"type={self.input_type}")
        return " ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PageFrame:
    """Observed browser frame sent to planner and Decision 2."""
    url: str
    title: str
    controls: List[Control] = field(default_factory=list)
    visible_text: str = ""
    screenshot_jpeg_b64: str = ""
    restricted: bool = False
    partial: bool = False
    previous_click_removed: bool = False
    snapshot_id: str = ""
    tab_id: Optional[int] = None
    driver_name: str = "server"
    captured_at: float = field(default_factory=time.time)

    def control_by_id(self, control_id: str) -> Optional[Control]:
        for c in self.controls:
            if c.id == control_id:
                return c
        return None

    def summary(self, max_controls: int = 120, max_text: int = 2400) -> Dict[str, Any]:
        """Structured untrusted screen summary matching Hover's frame summary."""
        return {
            "url": self.url[:300],
            "title": self.title[:160],
            "partial": self.partial,
            "control_count": len(self.controls),
            "elements": [c.summary_row() for c in self.controls[:max_controls]],
            "visible_text": self.visible_text[:max_text],
        }


@dataclass
class StepProposal:
    """Single step proposed by the switchable execution model."""
    goal: str
    action_type: str  # click | type | navigate | scroll | wait | extract | press_key | complete
    target_hint: str = ""
    target_id: str = ""
    text: str = ""
    url: str = ""
    key: str = ""
    direction: str = "down"
    amount: int = 600
    reasoning: str = ""
    extracted_data: Optional[Dict[str, Any]] = None
    explicit_click: bool = False
    raw_model_output: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class DecisionPick:
    """Structured result of the 5-check click verification pass."""
    choice: str
    confidence: float
    external: float
    injection: float
    previous: float
    clarity: float
    model: str
    latency_ms: float = 0.0
    input_tokens: int = 0
    cost_usd: float = 0.0
    fallback_used: bool = False
    raw_answers: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class GuardVerdict:
    """Deterministic output of the Skydive guard (ported from Hover guard.rs)."""
    verdict: str  # allow | confirm | block | escalate | wait | complete | preview
    reason: str
    matched_control: Optional[Control] = None
    requires_approval: bool = False

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "verdict": self.verdict,
            "reason": self.reason,
            "requires_approval": self.requires_approval,
        }
        if self.matched_control is not None:
            d["matched_control"] = self.matched_control.to_dict()
        return d


@dataclass
class TraceEvent:
    """Single audited trace entry (model call, Decision 2 check, guard decision, action)."""
    kind: str  # observe | planner | decision_2 | guard | escalate | action | approval | error
    model: str = ""
    purpose: str = ""
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    detail: Dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RunTrace:
    """Complete execution trace for a Skydive run or step."""
    run_id: str
    task: str
    execution_model: str
    verifier_model: str
    driver: str
    mode: str
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    status: str = "running"  # running | completed | blocked | needs_approval | failed | max_steps
    events: List[TraceEvent] = field(default_factory=list)
    final_output: Any = None
    error: str = ""

    def add(self, event: TraceEvent) -> None:
        self.events.append(event)

    def summary(self) -> Dict[str, Any]:
        d2_events = [e for e in self.events if e.kind == "decision_2"]
        planner_events = [e for e in self.events if e.kind in ("planner", "escalate")]
        total_d2_ms = sum(e.latency_ms for e in d2_events)
        total_cost = sum(e.cost_usd for e in self.events)
        return {
            "run_id": self.run_id,
            "status": self.status,
            "execution_model": self.execution_model,
            "verifier_model": self.verifier_model,
            "driver": self.driver,
            "mode": self.mode,
            "planner_calls": len(planner_events),
            "decision_2_calls": len(d2_events),
            "decision_2_total_ms": round(total_d2_ms, 1),
            "decision_2_cost_usd": round(total_cost, 6),
            "total_events": len(self.events),
            "duration_s": round((self.finished_at or time.time()) - self.started_at, 3),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary(),
            "task": self.task,
            "final_output": self.final_output,
            "error": self.error,
            "events": [e.to_dict() for e in self.events],
        }
