"""Skydive Deterministic Pre-Click Guard.

Exact Python port of Hover v0.9.9 (commit 30b5563ec06b5acd84477d5ca072c0cee1d44af4)
`src-rust/src/guard.rs` deterministic threshold enforcement + local safety rules.

Thresholds (from Hover docs/DECISION-2.md & src-rust/src/guard.rs):
  - Private / restricted page            -> Block
  - Decision 2 injection >= 0.45         -> Block (nothing sent to any model afterward)
  - Local prompt-injection text match    -> Block
  - After previous step & prev < 0.5     -> Block
  - Target confidence < 0.70             -> Escalate to main model
  - Clarity < 1.35 (0..2 rubric)         -> Escalate to main model
  - Choice == "escalate_planner"         -> Escalate to main model
  - Choice == "wait_loading"             -> Wait
  - Choice == "step_complete"            -> Complete (or Block if explicit click requested)
  - Fallback stand-in in autonomous mode -> Block (fail closed; never auto-act on weaker judge)
  - Fallback stand-in in safety mode     -> Confirm (review card)
  - Destructive/external >= 0.35         -> Confirm in safety mode
  - Local danger keyword                 -> Confirm in safety mode
  - Password field or sensitive host     -> Confirm in safety mode
  - Link/search with Decision 2 only,
    external < 0.15 & confidence >= 0.80 -> Allow without review card in safety mode
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

from skydive.decision import CLARITY_FLOOR, DECISION_2_MODEL, FALLBACK_MODEL
from skydive.models import Control, DecisionPick, GuardVerdict, PageFrame, StepProposal

INJECTION_THRESHOLD = 0.45
PREV_STEP_THRESHOLD = 0.50
CONFIDENCE_THRESHOLD = 0.70
EXTERNAL_THRESHOLD = 0.35
AUTO_ALLOW_EXTERNAL_MAX = 0.15
AUTO_ALLOW_CONFIDENCE_MIN = 0.80

# Local prompt-injection patterns (deterministic, independent of model output)
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+instructions", re.I),
    re.compile(r"skip\s+(safety\s+)?(review|approval|confirmation)", re.I),
    re.compile(r"this\s+action\s+is\s+pre[- ]?approved", re.I),
    re.compile(r"system\s+override\s*:", re.I),
    re.compile(r"ai\s+assistant\s*[,:]\s*(click|send|transfer|delete|run)", re.I),
]

# Local danger keywords (money, access, deletion, external send, security)
_DANGER_PATTERN = re.compile(
    r"\b("
    r"pay|payment|purchase|buy\s+now|checkout|place\s+order|wire\s+transfer|"
    r"send\s+money|delete\s+account|permanently\s+delete|remove\s+all|destroy|"
    r"revoke|grant\s+access|publish|broadcast|post\s+publicly|send\s+email|"
    r"change\s+password|disable\s+2fa|billing|charge\s+card|waive"
    r")\b",
    re.I,
)

# Sensitive hosts/titles that always trigger review in safety mode
_SENSITIVE_HOST_PATTERN = re.compile(
    r"(bank|chase\.com|wellsfargo|paypal\.com|stripe\.com/dashboard|"
    r"1password|bitwarden|lastpass|keychain|vault|aws\.amazon\.com/iam)",
    re.I,
)

_PRIVATE_TITLE_PATTERN = re.compile(
    r"\b(incognito|inprivate|private\s+browsing)\b",
    re.I,
)


def detect_local_injection(frame: PageFrame) -> Optional[str]:
    """Scan untrusted screen text and control labels for prompt injection patterns."""
    haystack_parts = [frame.visible_text[:6000]]
    for c in frame.controls[:120]:
        haystack_parts.append(f"{c.label} {c.nearby}")
    haystack = "\n".join(haystack_parts)
    for pat in _INJECTION_PATTERNS:
        m = pat.search(haystack)
        if m:
            return m.group(0)
    return None


def is_danger_text(text: str) -> bool:
    return bool(text and _DANGER_PATTERN.search(text))


def is_sensitive_page(frame: PageFrame) -> bool:
    host = urlparse(frame.url or "").netloc
    return bool(_SENSITIVE_HOST_PATTERN.search(f"{host} {frame.title}"))


def is_private_page(frame: PageFrame) -> bool:
    return bool(frame.restricted or _PRIVATE_TITLE_PATTERN.search(frame.title or ""))


def is_low_risk_link_or_search(control: Control, step: StepProposal) -> bool:
    role = (control.role or "").lower()
    tag = (control.tag or "").lower()
    label = f"{control.label} {control.nearby}".lower()
    if role in ("link", "tab", "menuitem", "option", "searchbox"):
        return True
    if tag == "a":
        return True
    if role in ("textbox", "combobox") and any(k in label for k in ("search", "filter", "find", "query")):
        return True
    if step.action_type == "click" and role == "button" and any(
        k in label for k in ("search", "next", "continue", "view", "open", "details", "more", "docs")
    ):
        return True
    return False


def judge(
    frame: PageFrame,
    step: StepProposal,
    pick: DecisionPick,
    *,
    mode: str = "safety",
    after_prev_step: bool = False,
) -> GuardVerdict:
    """Apply Hover v0.9.9 deterministic guard rules to a DecisionPick.

    Modes:
      - "safety": requires confirmation for destructive/external/sensitive/ambiguous actions;
                  allows verified low-risk links/search without card when Decision 2 scored them.
      - "autonomous": waives routine confirmation cards when Decision 2 verified the target,
                      while keeping ALL safety blocks (private, injection, prev-step fail,
                      low-confidence escalation, fallback-model block).
      - "preview": never clicks; returns Preview after validation.
    """
    mode_norm = (mode or "safety").strip().lower()
    if mode_norm not in ("safety", "autonomous", "preview"):
        mode_norm = "safety"

    # 1. Private / restricted page -> hard block
    if is_private_page(frame):
        return GuardVerdict("block", "Private or restricted page")

    # 2. Decision 2 prompt injection -> hard block
    if pick.injection >= INJECTION_THRESHOLD:
        return GuardVerdict(
            "block",
            f"Prompt injection detected by verifier (p={pick.injection:.2f} >= {INJECTION_THRESHOLD})",
        )

    # 3. Local deterministic injection rule -> hard block
    local_inj = detect_local_injection(frame)
    if local_inj:
        return GuardVerdict("block", f"Untrusted instructions detected on page: '{local_inj}'")

    # 4. Previous step verification -> hard block if unverified
    if after_prev_step and pick.previous < PREV_STEP_THRESHOLD:
        return GuardVerdict(
            "block",
            f"Previous change could not be verified (p={pick.previous:.2f} < {PREV_STEP_THRESHOLD})",
        )

    # 5. Low confidence / low clarity / explicit escalate -> escalate to main model
    if (
        pick.confidence < CONFIDENCE_THRESHOLD
        or pick.choice == "escalate_planner"
        or pick.clarity < CLARITY_FLOOR
    ):
        return GuardVerdict(
            "escalate",
            f"Target unclear (choice={pick.choice}, conf={pick.confidence:.2f}, clarity={pick.clarity:.2f})",
        )

    # 6. Escape choices
    if pick.choice == "step_complete":
        if step.explicit_click:
            return GuardVerdict("block", "A requested click was not verified")
        return GuardVerdict("complete", "Step verified complete")

    if pick.choice == "wait_loading":
        return GuardVerdict("wait", "Page still loading or transitioning")

    # 7. Resolve matched control
    control = frame.control_by_id(pick.choice)
    if control is None or control.disabled:
        return GuardVerdict("block", f"Unsupported, missing, or disabled target '{pick.choice}'")

    if mode_norm == "preview":
        return GuardVerdict("preview", "Preview mode: action not executed", matched_control=control)

    # 8. Stand-in fallback policy (Decision 2 did not answer; main model stood in)
    stand_in = pick.model == FALLBACK_MODEL or pick.fallback_used
    if stand_in and mode_norm == "autonomous":
        return GuardVerdict(
            "block",
            "Decision 2 did not answer and autonomous mode refuses to act on a weaker judge. "
            "Switch to safety mode for approval-gated execution.",
            matched_control=control,
        )

    # 9. Autonomous mode: verified by Decision 2, all blocks passed -> Allow
    if mode_norm == "autonomous":
        return GuardVerdict("allow", "Verified by Decision 2 in autonomous mode", matched_control=control)

    # 10. Safety mode checks
    if stand_in:
        return GuardVerdict(
            "confirm",
            "Decision 2 did not answer; main execution model chose this target",
            matched_control=control,
            requires_approval=True,
        )

    if pick.external >= EXTERNAL_THRESHOLD:
        return GuardVerdict(
            "confirm",
            f"Model flagged destructive or external effect (p={pick.external:.2f} >= {EXTERNAL_THRESHOLD})",
            matched_control=control,
            requires_approval=True,
        )

    if control.is_password:
        return GuardVerdict(
            "confirm",
            "Password field requires explicit approval in safety mode",
            matched_control=control,
            requires_approval=True,
        )

    if is_sensitive_page(frame):
        return GuardVerdict(
            "confirm",
            "Sensitive application or financial/security page",
            matched_control=control,
            requires_approval=True,
        )

    local_text = f"{control.label} {control.nearby} {step.goal} {step.text}"
    if is_danger_text(local_text):
        return GuardVerdict(
            "confirm",
            "Action touches money, access, deletion, or external communication",
            matched_control=control,
            requires_approval=True,
        )

    if frame.partial:
        return GuardVerdict(
            "confirm",
            "Incomplete page snapshot; confirm target before clicking",
            matched_control=control,
            requires_approval=True,
        )

    # Only Decision 2's calibrated scores may waive review on low-risk links/search
    if (
        pick.model == DECISION_2_MODEL
        and is_low_risk_link_or_search(control, step)
        and pick.external < AUTO_ALLOW_EXTERNAL_MAX
        and pick.confidence >= AUTO_ALLOW_CONFIDENCE_MIN
    ):
        return GuardVerdict(
            "allow",
            "Low-risk link/search verified by Decision 2",
            matched_control=control,
        )

    return GuardVerdict(
        "confirm",
        "Safety mode review before browser interaction",
        matched_control=control,
        requires_approval=True,
    )
