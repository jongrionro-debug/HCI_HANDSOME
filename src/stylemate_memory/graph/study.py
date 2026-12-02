"""ADR 0025 study log: what each study request did, for scripts/extract_study_metrics.py.

In a study condition (B / L1 / L2) each user input and panel edit is logged with its time in the request's checkpoint.
It is not memory (memory is off in every condition) and is erased with the request. The normal LUMI logs nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from . import intent as it
from . import conditions

LOG_LIMIT = 1000


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def log(intent: dict[str, Any], entry: dict[str, Any]) -> None:
    if not it.condition(intent):
        return
    intent["study_log"] = (intent.get("study_log", []) + [{"at": now(), "turn": intent["turn"]} | entry])[-LOG_LIMIT:]


def note_input(intent: dict[str, Any], event: dict[str, Any]) -> None:
    """One line per user input (dedupe by command): what kind, which panel edit, whether there was text."""
    if not it.condition(intent) or not event.get("command_id"):
        return
    if any(e.get("command_id") == event["command_id"] for e in intent.get("study_log", [])[-5:]):
        return
    entry = {"event": "input", "command_id": event["command_id"], "type": event.get("type"), "action": event.get("action"),
             "key": event.get("key") if event.get("type") == "adjust" else None,
             "text": isinstance(event.get("chat_text"), str) and bool(event["chat_text"].strip()),
             "start": bool(event.get("start")),
             "panel_operation": (event.get("edit") or {}).get("operation")}
    log(intent, entry)


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(), 3)


def _final_facts(intent: dict[str, Any], final: dict[str, Any] | None) -> tuple[str | None, dict[str, list[str]]]:
    if not final:
        return None, {}
    cards = (intent.get("last_grid") or {}).get("cards", [])
    card = next((c for c in cards if final.get("product_id") in (None, c["product_id"])
                 and final.get("candidate_id") in (None, c["candidate_id"])), None)
    if card is None:
        return final.get("product_id"), {}
    return card["product_id"], {a: list(v) for a, v in (card.get("facts") or {}).items()}


def _fit(facts: dict[str, list[str]], wanted: dict[str, list[str]] | None) -> float | None:
    """Share of intent-card PI items (axis -> accepted values) the final product satisfies."""
    items = [(axis, values) for axis, values in (wanted or {}).items() if values]
    if not items or not facts:
        return None
    return round(sum(bool(set(facts.get(axis) or []) & set(values)) for axis, values in items) / len(items), 3)


def summarize(intent: dict[str, Any], final: dict[str, Any] | None = None,
              card: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """One row of RQ metrics for a study request (scripts/extract_study_metrics.py). None outside a study condition.

    final: the request's final_selection from the memory store. card: the participant's intent card as
    {"must": {axis: [values]}, "want": {axis: [values]}} in registry values, kept outside the repository.
    """
    condition = it.condition(intent)
    if not condition:
        return None
    log_ = intent.get("study_log", [])
    inputs = [e for e in log_ if e["event"] == "input"]
    panel_attempts = [e for e in inputs if e["type"] == "adjust" and e["action"] in PANEL_EDITS]
    panel = panel_attempts if conditions.profile(condition).panel and intent.get("study_design") == conditions.DESIGN_VERSION else []
    qlog = intent.get("question_log", [])
    answers = [e for e in qlog if e.get("event") == "answer"]
    product_id, facts = _final_facts(intent, final)
    edits: dict[str, int] = {}
    for e in panel:
        edits[e["action"]] = edits.get(e["action"], 0) + 1
    applied: dict[str, int] = {}
    for entry in log_:
        if entry['event'] in ('panel_applied','panel_saved'):
            for change in entry.get('changes', []):
                op = change['edit']['operation']
                applied[op] = applied.get(op, 0) + 1
    prof = conditions.profile(condition) if intent.get('study_design') == conditions.DESIGN_VERSION else None
    return {
        'visual_enabled': prof.vision if prof else None, 'panel_enabled': prof.panel if prof else None,
        'panel_applied_operations': applied,
        "request_id": intent["request_id"], "condition": condition, "study_design": intent.get("study_design"),
        "started_at": log_[0]["at"] if log_ else None, "ended_at": log_[-1]["at"] if log_ else None,
        "duration_s": _seconds(log_[0]["at"], log_[-1]["at"]) if log_ else None,
        "result_sets": intent["turn"], "inputs": len(inputs), "text_inputs": sum(e["text"] for e in inputs),
        "picks_inputs": sum(e["type"] == "feedback" and not e["text"] and not e["start"] for e in inputs),
        "converged": bool(intent.get("converged")), "shortlist": len(intent.get("shortlist", [])),
        # RQ1 support: questions asked and how they were answered (decision log)
        "questions_asked": sum(e.get("event") in ("ask", "baseline_question") for e in qlog),
        "questions_answered": sum(e["choice"] not in ("skip", "unsure") for e in answers),
        "questions_skipped": sum(e["choice"] in ("skip", "unsure") for e in answers),
        "hypotheses_confirmed": edits.get("confirm", 0) + applied.get("confirm",0), "hypotheses_dropped": edits.get("hyp_drop", 0),
        # RQ2: the panel edits (L2 only has a panel)
        "panel_attempts": len(panel_attempts), "panel_edits": len(panel), "panel_edits_by_action": edits,
        "panel_first_edit_turn": panel[0]["turn"] if panel else None,
        "panel_apply_count": edits.get("panel_apply", 0),
        "panel_save_count": sum(e["event"]=="panel_saved" for e in log_),
        "panel_interaction": intent.get("panel_interaction"),
        "panel_cancel_count": edits.get("panel_cancel", 0),
        # RQ1 main: the final product against the intent card
        "final_product_id": product_id,
        "must_fit": _fit(facts, (card or {}).get("must")), "want_fit": _fit(facts, (card or {}).get("want")),
    }


PANEL_EDITS = ("pin", "unpin", "remove", "said_remove", "said_hard", "said_soft", "visual_remove", "confirm", "hyp_drop", "panel_edit", "panel_apply", "panel_cancel")
