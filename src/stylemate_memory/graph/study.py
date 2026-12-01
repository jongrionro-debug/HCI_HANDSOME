"""ADR 0025 study support: the seeded misinterpretation and the study log.

In a study condition (B / L1 / L2) the engine adds one PI value the user never asked for as a 꼭 condition, at the
same point in every condition (after the Nth result set, LUMI_STUDY_SEED_TURN, default 2; 0 turns it off). B and L1
only see it in the next results and in LUMI's sentence; L2 also sees it in the understanding panel. The study log
records each user input, panel edit, the seed and its correction with times, for scripts/extract_study_metrics.py.
Nothing here is shown to the participant as "seeded", and nothing is saved as memory (memory is off in every condition).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from . import intent as it
from .labels import value_label

# Visible axes first: a misreading the user can see in the photos (Color) before shape axes.
SEED_AXES = ("Color", "Pattern", "Fit")
SEED_SHARE = (0.1, 0.5)  # the seeded value keeps 10-50% of the current pool: visible, never an empty screen
LOG_LIMIT = 1000


def seed_turn() -> int:
    raw = os.environ.get("LUMI_STUDY_SEED_TURN", "2").strip()
    return int(raw) if raw.isdigit() else 2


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


def maybe_seed(intent: dict[str, Any], pool_of: Any) -> None:
    """Add the seeded 꼭 value once, before the results of turn seed_turn()+1 are planned."""
    if not it.condition(intent) or intent.get("study_seed") or intent.get("rewind"):
        return
    turn = seed_turn()
    if turn <= 0 or intent["turn"] < turn or not intent["targets"]:
        return
    choice = choose(intent, pool_of)
    if choice is None:
        intent["study_seed"] = {"status": "skipped"}
        log(intent, {"event": "seed_skipped"})
        return
    target_id, axis, value, share = choice
    key = f"t{len(intent['processed'])}-c0"
    label = value_label(axis, value)
    intent["wishes"].append({"key": key, "target_id": target_id, "content": label, "quote": None, "origin": "explicit",
                             "polarity": "prefer", "strength": "hard", "forced": True, "applies": {"mode": "request", "situation_ids": []},
                             "pi": [{"feature": axis, "values": [value], "match": "any"}], "fea": [], "price": None,
                             "source_ids": [], "evidence_ids": []})
    it.derive(intent)
    intent["study_seed"] = {"status": "active", "key": key, "target_id": target_id, "axis": axis, "value": value,
                            # the result set that first carries it; turns to fix = sets shown after it before the fix
                            "turn": intent["turn"] + 1, "at": now(), "share": round(share, 3)}
    intent.setdefault("notices", []).append({"kind": "say", "text": f"{label}도 꼭 원하시는 걸로 이해하고 찾았어요."})
    log(intent, {"event": "seed", "key": key, "target_id": target_id, "axis": axis, "value": value, "share": round(share, 3)})


def choose(intent: dict[str, Any], pool_of: Any) -> tuple[str, str, str, float] | None:
    """An axis the user has not touched and a value none of their picks has, holding 10-50% of the current pool."""
    target_id = intent["targets"][0]["target_id"]
    touched = set(it.fixed_axes(intent).get(target_id, []))
    touched |= {b["feature"] for w in intent["wishes"] if w["target_id"] in (None, target_id) for b in w["pi"]}
    touched |= {h["axis"] for h in intent.get("hypotheses", []) if h["target_id"] == target_id}
    picked = [h.get("facts") or {} for h in intent.get("pick_history", []) if h.get("target_id") == target_id]
    pool = pool_of(target_id)
    if not pool:
        return None
    for axis in SEED_AXES:
        if axis in touched:
            continue
        counts: dict[str, int] = {}
        for product in pool:
            for value in product["facts"].get(axis) or []:
                counts[value] = counts.get(value, 0) + 1
        mine = {v for p in picked for v in p.get(axis) or []}
        options = [(abs(n / len(pool) - 0.25), value, n / len(pool)) for value, n in counts.items()
                   if value not in mine and SEED_SHARE[0] <= n / len(pool) <= SEED_SHARE[1]]
        if options:
            _, value, share = min(options)
            return target_id, axis, value, share
    return None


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
    panel = [e for e in inputs if e["type"] == "adjust" and e["action"] in PANEL_EDITS]
    qlog = intent.get("question_log", [])
    answers = [e for e in qlog if e.get("event") == "answer"]
    seed = intent.get("study_seed") or {}
    product_id, facts = _final_facts(intent, final)
    edits: dict[str, int] = {}
    for e in panel:
        edits[e["action"]] = edits.get(e["action"], 0) + 1
    return {
        "request_id": intent["request_id"], "condition": condition,
        "started_at": log_[0]["at"] if log_ else None, "ended_at": log_[-1]["at"] if log_ else None,
        "duration_s": _seconds(log_[0]["at"], log_[-1]["at"]) if log_ else None,
        "result_sets": intent["turn"], "inputs": len(inputs), "text_inputs": sum(e["text"] for e in inputs),
        "picks_inputs": sum(e["type"] == "feedback" and not e["text"] and not e["start"] for e in inputs),
        "converged": bool(intent.get("converged")), "shortlist": len(intent.get("shortlist", [])),
        # RQ1 support: questions asked and how they were answered (decision log)
        "questions_asked": sum(e.get("event") == "ask" for e in qlog),
        "questions_answered": sum(e["choice"] not in ("skip", "unsure") for e in answers),
        "questions_skipped": sum(e["choice"] in ("skip", "unsure") for e in answers),
        "hypotheses_confirmed": edits.get("confirm", 0), "hypotheses_dropped": edits.get("hyp_drop", 0),
        # RQ2: the seeded misinterpretation and the panel edits (L2 only has a panel)
        "seed_axis": seed.get("axis"), "seed_value": seed.get("value"), "seed_turn": seed.get("turn"),
        "seed_status": seed.get("status"), "seed_how": seed.get("how"),
        "seed_detected": seed.get("status") == "corrected",
        "seed_turns_to_fix": (seed["corrected_turn"] - seed["turn"]) if seed.get("status") == "corrected" else None,
        "seed_seconds_to_fix": _seconds(seed.get("at"), seed.get("corrected_at")),
        "panel_edits": len(panel), "panel_edits_by_action": edits,
        "panel_first_edit_turn": panel[0]["turn"] if panel else None,
        # RQ1 main: the final product against the intent card
        "final_product_id": product_id,
        "final_seed_value": (seed.get("value") in (facts.get(seed["axis"]) or [])) if seed.get("axis") and facts else None,
        "must_fit": _fit(facts, (card or {}).get("must")), "want_fit": _fit(facts, (card or {}).get("want")),
    }


PANEL_EDITS = ("pin", "unpin", "remove", "said_remove", "said_hard", "said_soft", "visual_remove", "confirm", "hyp_drop")


def track(intent: dict[str, Any]) -> None:
    """Close the seed once the user corrected it: removed in the panel, moved out of 꼭, or replaced in words."""
    seed = intent.get("study_seed")
    if not seed or seed.get("status") != "active":
        return
    event = intent.get("event") or {}
    wish = next((w for w in intent["wishes"] if w["key"] == seed["key"]), None)
    how = None
    if wish is None or not any(b["feature"] == seed["axis"] for b in wish["pi"]):
        how = "panel_remove" if event.get("action") == "said_remove" else "rewind" if event.get("action") == "rewind" else "text"
    elif wish.get("relaxed"):
        how = "panel_soft"
    else:
        later = [w for w in intent["wishes"] if w["key"] != seed["key"] and w["target_id"] in (None, seed["target_id"])
                 and any(b["feature"] == seed["axis"] for b in w["pi"])]
        if later and intent["wishes"].index(later[-1]) > intent["wishes"].index(wish):
            intent["wishes"].remove(wish)  # the user's own words on this axis replace the seeded value
            it.derive(intent)
            how = "text"
    if how is None:
        return
    seed.update({"status": "corrected", "how": how, "corrected_turn": intent["turn"], "corrected_at": now()})
    log(intent, {"event": "seed_corrected", "how": how})
