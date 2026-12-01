"""IntentState: the request-local working state of the graph engine (ADR 0013 decision 3).

It is JSON-serializable and lives in the LangGraph checkpointer. The memory
SQLite store stays the source of truth for memories, consent and deletion.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from .situations import matchable


def new_intent(request_id: str, targets: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "request_id": request_id, "targets": targets, "turn": 0, "situations": [], "wishes": [], "held": [],
        "hard": [], "soft": [], "fea_needs": [], "fea_signature": "", "hypotheses": [], "scores": {},
        "exposures": {}, "miss_streak": {}, "excluded": [], "pinned": [], "hidden": [], "dislikes": {},
        "questions": [], "warnings": [], "processed": [], "last_grid": None, "top_history": [],
        "all_bad": False, "anchor": None, "reason_prompt": None, "outcome": "idle", "converged": False,
        "event": None, "pending_error": None, "unresolved_hard_fea": False, "route_question": None,
        "pool_sizes": {}, "shortage": False,
        # ADR 0015: gender filter, consented-memory warm start, novelty and taste-change prompts.
        "gender": None, "lt_memories": [], "priors": [], "memory_chips": [], "memory_off": [],
        "memory_mode": "normal", "links": [], "novel_turns": [], "novelty_prompt": None,
        "contra": {}, "taste_prompt": None, "taste_asked": [],
        "kept": [],  # earlier picks shown first in the next grid
        # jaehyun_work: shortlist (F8), pick history for chip evidence (F11), hypothesis refresh (F1),
        # shortlist comparison grid, LLM clarify question (F4). Older checkpoints read these with .get().
        "shortlist": [], "pick_history": [], "hyp_turn": 0, "compare_mode": False, "clarify": None,
        # Question loop seam (graph/questions.py): the open question, asked axes and the decision log.
        "ask": None, "asked": [], "question_log": [], "answer_changed": False,
        # ADR 0025 study condition (B / L1 / L2), set once at the start; None = the normal LUMI.
        "condition": None,
    }



# ADR 0025: B = plain conversational recommender (text -> PI directly), L1 = + the FEA layer, its hypotheses and
# questions, L2 = + the understanding panel.
# Every study condition runs without memory (no warm start, no end-summary proposals).
CONDITIONS = ("B", "L1", "L2")


def condition(intent: dict[str, Any]) -> str | None:
    return intent.get("condition")


def asks(intent: dict[str, Any]) -> bool:
    """Hypothesis questions, image-contrast credit and photo-style hypotheses (off in B)."""
    return condition(intent) != "B"


def infers(intent: dict[str, Any]) -> bool:
    """LUMI's FEA layer: impressions kept as FEA needs and FEA->PI hypotheses (off in B, where the model maps
    the words to PI directly; ADR 0025 2026-12-01 revision)."""
    return condition(intent) != "B"


def panel(intent: dict[str, Any]) -> bool:
    """The "지금까지 이해한 것" panel and its edits (L2 and the normal LUMI only)."""
    return condition(intent) not in ("B", "L1")


def scope_of(intent: dict[str, Any]) -> str:
    """Score scope = normalized request situations; a corrected situation starts a new scope."""
    parts = sorted(f"{s['key']}={s['value']}" for s in intent["situations"] if matchable(s))
    return ",".join(parts) or "request"


def merge_parse(intent: dict[str, Any], parsed: dict[str, Any], turn_tag: str) -> None:
    """Add this turn's valid items. A new single situation of a known key replaces it."""
    new = parsed["situations"]
    counts: dict[str, int] = {}
    for s in new:
        counts[s["key"]] = counts.get(s["key"], 0) + 1
    replaced = {k for k, n in counts.items() if n == 1}
    intent["situations"] = [s for s in intent["situations"] if s["key"] not in replaced] + [dict(s) for s in new]
    aliases = parsed.get("aliases", {})
    for wish in parsed["wishes"]:
        evidence = [aliases[s] for s in wish["source_ids"] if s in aliases]
        intent["wishes"].append(dict(wish) | {"key": f"{turn_tag}-{wish['key']}", "evidence_ids": evidence})
    intent["held"] += [dict(w) | {"key": f"{turn_tag}-{w['key']}"} for w in parsed["held"]]
    for q in parsed["questions"]:
        intent["questions"].append({"text": q["text"], "reason": q["reason"], "origin": "model"})
    intent["warnings"] = (intent["warnings"] + parsed["warnings"])[-50:]
    derive(intent)


def derive(intent: dict[str, Any]) -> None:
    """Rebuild hard/soft constraints and FEA needs from the accumulated wishes."""
    hard, soft, needs = [], [], []
    for wish in intent["wishes"]:
        target_id = wish["target_id"]
        for binding in wish["pi"]:
            entry = {"kind": "pi", "target_id": target_id, "feature": binding["feature"], "values": list(binding["values"]),
                     "match": binding["match"], "polarity": wish["polarity"], "source": wish["key"]}
            if wish["polarity"] == "indifferent":
                continue
            # Explicit hard wording, an explicitly named Type, and a value the user explicitly asked to avoid
            # ("단추 없었으면") are hard for this request (decision 5; 2-feedback P3: exclusion only from explicit words).
            # The said-value chip x releases it.
            # Chat panel (ADR 0023): the user moves a value between 꼭 and 좋아하는 것 (forced / relaxed win over the rule).
            # Chat (2026-12-01): a named Type is no longer hard by itself ("니트로 볼래요" keeps cardigans possible);
            # only must/never wording or an avoid is. A named value stays a strong preference (weight 2).
            explicit = wish["origin"] == "explicit" and (wish["strength"] == "hard" or wish["polarity"] == "avoid"
                                                         or (binding["feature"] == "Type" and wish["polarity"] == "prefer"
                                                             and not _chat()))
            if wish.get("forced") or (explicit and not wish.get("relaxed")):
                hard.append(entry)
            else:
                soft.append(entry | {"weight": 2.0 if wish["origin"] == "explicit" and _chat() else 1.0})
        if wish["price"] is not None:
            hard.append({"kind": "price", "target_id": target_id, "price": dict(wish["price"]), "source": wish["key"]})
        if wish["fea"] and wish["polarity"] == "prefer":
            needs.append({"key": wish["key"], "target_id": target_id, "fea": [dict(f) for f in wish["fea"]],
                          "quote": wish["quote"], "content": wish["content"], "strength": wish["strength"]})
    intent["hard"], intent["soft"], intent["fea_needs"] = hard, soft, needs
    intent["unresolved_hard_fea"] = any(n["strength"] == "hard" for n in needs)


def wish_hard(wish: dict[str, Any]) -> bool:
    """Whether a named value is a 꼭 condition (same rule as derive, for the panel)."""
    if wish.get("forced"):
        return True
    if wish.get("relaxed") or wish["origin"] != "explicit":
        return False
    return wish["strength"] == "hard" or wish["polarity"] == "avoid" or (
        wish["polarity"] == "prefer" and any(b["feature"] == "Type" for b in wish["pi"]) and not _chat())


def _chat() -> bool:
    return os.environ.get("STYLEMATE_UI", "chat").strip().lower() != "grid"


def fea_signature(intent: dict[str, Any]) -> str:
    body = sorted(json.dumps({"t": n["target_id"], "f": n["fea"]}, sort_keys=True, ensure_ascii=False) for n in intent["fea_needs"])
    return hashlib.sha256("\n".join(body).encode()).hexdigest()


def fixed_axes(intent: dict[str, Any]) -> dict[str, list[str]]:
    """Axes the user specified directly: no hypothesis may fill them."""
    result: dict[str, list[str]] = {}
    for target in intent["targets"]:
        tid = target["target_id"]
        axes = set()
        for wish in intent["wishes"]:
            if wish["target_id"] in (None, tid) and wish["polarity"] in ("prefer", "indifferent"):
                axes |= {b["feature"] for b in wish["pi"]}
        result[tid] = sorted(axes)
    return result


def hard_conflict(intent: dict[str, Any]) -> str | None:
    """Return a Korean question when hard conditions cannot hold together."""
    by: dict[tuple[Any, str], list[dict[str, Any]]] = {}
    for h in intent["hard"]:
        if h["kind"] == "pi":
            by.setdefault((h["target_id"], h["feature"]), []).append(h)
    for (target_id, feature), items in by.items():
        wanted = [set(h["values"]) for h in items if h["polarity"] == "prefer"]
        avoided = set().union(*[set(h["values"]) for h in items if h["polarity"] == "avoid"]) if items else set()
        if any(w and w <= avoided for w in wanted):
            return f"{feature} 조건이 서로 맞지 않아요. 원하는 쪽을 알려주세요."
        if len(wanted) > 1 and not set.intersection(*wanted):
            return f"{feature}에 꼭 필요한 값이 서로 달라요. 어느 쪽으로 찾을까요?"
    return None


def route(intent: dict[str, Any]) -> str:
    """Code rule (decision 6): hard conflict or no target -> question, else grid."""
    if not intent["targets"]:
        return "ask_clarify"
    if hard_conflict(intent):
        return "ask_clarify"
    return "retrieve"
