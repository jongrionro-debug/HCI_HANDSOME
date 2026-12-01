"""ADR 0025 / 0030 study log: what each study request did, for scripts/extract_study_metrics.py.

In a study condition (B / L1 / L2) each user input, each product added to the shortlist and the moment the
shortlist reaches three different products are logged with their time in the request's checkpoint. It is not
memory (memory is off in every condition) and is erased with the request. The normal LUMI logs nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from . import intent as it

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
             "start": bool(event.get("start"))}
    log(intent, entry)


def _seconds(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    return round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds(), 3)


def _hypothesis_outcomes(state: dict[str, Any]) -> dict[str, int]:
    """How each system reading ended: confirmed (an answer or reason that cites it), rejected (the user turned it
    down), replaced (the user named that attribute in their own words), or still open."""
    items = {i["id"]: i for bucket in ("required_constraints", "confirmed_preferences") for i in state.get(bucket, [])}
    out = {"confirmed": 0, "rejected": 0, "replaced": 0, "open": 0}
    for hyp in state.get("hypotheses", []):
        if hyp["status"] == "active":
            out["open"] += 1
        elif hyp["status"] == "rejected":
            out["rejected"] += 1
        elif hyp["id"] in (items.get(hyp.get("replaced_by") or "", {}).get("evidence_refs") or []):
            out["confirmed"] += 1
        else:
            out["replaced"] += 1
    return out


def _settled(state: dict[str, Any]) -> dict[str, int]:
    """The user's settled items: said in their words, confirmed through an answer, and how often they changed."""
    settled = [i for bucket in ("required_constraints", "confirmed_preferences") for i in state.get(bucket, [])]
    by_id = {i["id"]: i for i in settled}
    answered = lambda i: any(ref.startswith(("obs-", "hyp-")) for ref in i.get("evidence_refs") or [])  # noqa: E731
    live = [i for i in settled if i["status"] == "active"]
    changed = [i for i in settled if i["status"] == "superseded" and i.get("replaced_by") in by_id]
    widened = [i for i in changed if i["id"] in (by_id[i["replaced_by"]].get("evidence_refs") or [])]
    return {"said": sum(not answered(i) for i in live), "confirmed": sum(answered(i) for i in live),
            "required": sum(i["id"].startswith("req-") for i in live),
            "feelings": sum(i.get("kind") in ("feeling", "visual") for i in live),
            "corrections": len(changed) - len(widened), "additions": len(widened)}


def _count(values: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items()))


def summarize(intent: dict[str, Any]) -> dict[str, Any] | None:
    """One row of RQ metrics for a study request (scripts/extract_study_metrics.py). None outside a study condition.

    Same columns for B, L1 and L2 (ADR 0030; B has no evidence state, so its state columns stay empty). The task
    ends with three different products in the shortlist (#74/#75): the time and turns to that moment are the
    effort measures, the three products are what the participant rates afterwards. No panel or final-pick column.
    """
    from . import preferences as prefs
    condition = it.condition(intent)
    if not condition:
        return None
    log_ = intent.get("study_log", [])
    inputs = [e for e in log_ if e["event"] == "input"]
    done = next((e for e in log_ if e["event"] == "shortlist_done"), None)
    started = log_[0]["at"] if log_ else None
    qlog = intent.get("question_log", [])
    asked = [e for e in qlog if e.get("event") in ("ask", "baseline_question")]
    answers = [e for e in qlog if e.get("event") == "answer"]
    state = intent.get("preferences") if isinstance(intent.get("preferences"), dict) else None
    structured = bool(state) and state.get("version") == prefs.CONTRACT_VERSION
    hypotheses = (state or {}).get("hypotheses", []) if structured else []
    return {
        "request_id": intent["request_id"], "condition": condition, "not_ready": bool(intent.get("not_ready")),
        "started_at": started, "ended_at": log_[-1]["at"] if log_ else None,
        "duration_s": _seconds(started, log_[-1]["at"]) if log_ else None,
        "result_sets": intent["turn"], "inputs": len(inputs), "text_inputs": sum(e["text"] for e in inputs),
        "picks_inputs": sum(e["type"] == "feedback" and not e["text"] and not e["start"] for e in inputs),
        # task end: three different products in the shortlist
        "shortlist_done": done is not None, "seconds_to_three": _seconds(started, done["at"]) if done else None,
        "turns_to_three": done["turn"] if done else None,
        "shortlist_three": list(done["product_ids"]) if done else [],
        "shortlist_final": [s["product_id"] for s in intent.get("shortlist", [])],
        # questions (B: general questions; L1/L2: questions planned from the evidence state)
        "questions_asked": len(asked),
        "questions_by_kind": _count([(e.get("candidate") or {}).get("kind") or "general" for e in asked]),
        "questions_answered": sum(e["choice"] not in ("skip", "unsure") for e in answers),
        "questions_skipped": sum(e["choice"] in ("skip", "unsure") for e in answers),
        # RQ1 support (L1/L2): how the intent was specified, from the evidence state
        **({f"settled_{k}": v for k, v in _settled(state).items()} if structured else
           {f"settled_{k}": None for k in ("said", "confirmed", "required", "feelings", "corrections", "additions")}),
        "hypotheses_by_source": _count([h.get("source") or "" for h in hypotheses]) if structured else {},
        **({f"hypotheses_{k}": v for k, v in _hypothesis_outcomes(state).items()} if structured else
           {f"hypotheses_{k}": None for k in ("confirmed", "rejected", "replaced", "open")}),
        # RQ2 support (L2): turns in which each SigLIP path really ran
        "siglip_paths": dict(sorted((intent.get("siglip_paths") or {}).items())),
    }


JSON_COLUMNS = ("shortlist_three", "shortlist_final", "questions_by_kind", "hypotheses_by_source", "siglip_paths")
