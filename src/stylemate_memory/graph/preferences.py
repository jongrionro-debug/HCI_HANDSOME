"""Evidence-based preference state for the study L1/L2 core (ADR 0030, docs/specs/study-systems.md).

The state replaces the Beta score table on the research paths. It keeps what the user said, what the system
only supposes and what was merely observed apart, each with its quote, evidence and scope:

    required_constraints      the user said or confirmed this must hold        -> candidates are limited by it
    confirmed_preferences     the user said or confirmed a (dis)like / feeling -> candidates are ordered by it
    hypotheses                the system's unconfirmed PI reading              -> explored and asked, never a filter
    observations              picks, exposures, answers, skips (facts only)    -> evidence, never a preference by itself
    rejected_interpretations  readings the user turned down                    -> the same link is not proposed again

No numbers accumulate here: there is no gain, decay, sampling or miss streak. Items change state only through
the transitions below (say, suppose, observe, confirm, reject, correct, extend, release), which keep the earlier item (status superseded / rejected) as history. Product PI
(catalog facts) is never written from user input.

The state is plain JSON so it can live in the LangGraph checkpoint next to the legacy intent fields.
"""

from __future__ import annotations

import copy
from typing import Any, Iterable, Literal, TypedDict

CONTRACT_VERSION = "study-contract-2"

BUCKETS = ("required_constraints", "confirmed_preferences", "hypotheses", "observations", "rejected_interpretations")
KINDS = ("pi", "price", "feeling", "visual")  # feeling = an abstract wish kept as said; visual = an out-of-PI look
POLARITIES = ("prefer", "avoid")
ORIGINS = ("user", "system")
SOURCES = ("text", "common_pi", "answer", "reason", "siglip_style", "siglip_feeling")  # what proposed a hypothesis
STATUSES = ("active", "superseded", "rejected")
OBSERVATION_KINDS = ("selection", "exposure", "answer", "skip", "dislike", "similar_ref", "other_direction", "more")
PRICE_OPS = ("lte", "lt", "gte", "gt", "range")


class Item(TypedDict, total=False):
    id: str
    kind: Literal["pi", "price", "feeling", "visual"]
    target_id: str | None
    scope: dict[str, str]            # e.g. {"occasion": "소개팅"}; {} = the whole request
    axis: str | None                 # PI axis (kind pi)
    values: list[str]                # PI values (kind pi)
    polarity: Literal["prefer", "avoid"]
    price: dict[str, Any] | None     # {"op", "min_krw", "max_krw"} (kind price)
    text: str | None                 # the feeling / look in the user's words
    en: str | None                   # its English visual description (L2 image search), None when not visual
    quote: str                       # the user's words this item rests on ("" for a pure system reading)
    evidence_refs: list[str]         # input / observation / question ids
    origin: Literal["user", "system"]
    source: str | None               # hypotheses: what proposed it (SOURCES)
    fea_ref: str | None              # hypotheses: the feeling / FEA item it reads
    status: Literal["active", "superseded", "rejected"]
    replaced_by: str | None
    turn: int


class Observation(TypedDict, total=False):
    id: str
    kind: str                        # OBSERVATION_KINDS
    target_id: str | None
    product_ids: list[str]           # picked / referenced products
    shown_ids: list[str]             # what was on screen at that moment
    question_id: str | None
    axis: str | None
    values: list[str]
    quote: str
    turn: int


class StateError(ValueError):
    """A proposed transition that the contract does not allow (the caller logs it and keeps the state)."""


def new_state() -> dict[str, Any]:
    return {"version": CONTRACT_VERSION, "seq": 0, **{b: [] for b in BUCKETS}}


def ensure(intent: dict[str, Any]) -> dict[str, Any]:
    """The request's state inside the intent checkpoint; an older checkpoint starts empty."""
    state = intent.get("preferences")
    if not isinstance(state, dict) or state.get("version") != CONTRACT_VERSION:
        state = intent["preferences"] = new_state()
    return state


# --- reading -----------------------------------------------------------------------------------------------------

def applies(item: dict[str, Any], target_id: str | None, scope: dict[str, str] | None = None) -> bool:
    """An item applies to a target when it names it (or no target) and its scope is part of the current one."""
    if item.get("target_id") not in (None, target_id) and target_id is not None:
        return False
    current = scope or {}
    return all(current.get(k) == v for k, v in (item.get("scope") or {}).items())


def active(state: dict[str, Any], bucket: str, target_id: str | None = None,
           scope: dict[str, str] | None = None, kind: str | None = None) -> list[dict[str, Any]]:
    if bucket not in BUCKETS:
        raise StateError(f"unknown bucket {bucket}")
    return [i for i in state[bucket] if i.get("status", "active") == "active" and (kind is None or i.get("kind") == kind)
            and applies(i, target_id, scope)]


def find(state: dict[str, Any], item_id: str) -> tuple[str, dict[str, Any]] | None:
    for bucket in BUCKETS:
        for item in state[bucket]:
            if item["id"] == item_id:
                return bucket, item
    return None


def fixed_axes(state: dict[str, Any], target_id: str | None, scope: dict[str, str] | None = None) -> set[str]:
    """PI axes the user settled (required or confirmed): no hypothesis may fill them."""
    return {i["axis"] for b in ("required_constraints", "confirmed_preferences")
            for i in active(state, b, target_id, scope, kind="pi")}


def known_axes(state: dict[str, Any], target_id: str | None, scope: dict[str, str] | None = None) -> set[str]:
    """Axes with any active reading (settled or supposed)."""
    return fixed_axes(state, target_id, scope) | {i["axis"] for i in active(state, "hypotheses", target_id, scope, kind="pi")}


def was_rejected(state: dict[str, Any], target_id: str | None, axis: str | None, values: Iterable[str],
                 fea_ref: str | None) -> bool:
    """The same link (feeling -> axis/values) was turned down before. The value itself stays allowed elsewhere."""
    wanted = set(values)
    return any(r.get("target_id") == target_id and r.get("axis") == axis and set(r.get("values") or []) == wanted
               and r.get("fea_ref") == fea_ref for r in state["rejected_interpretations"])


# --- transitions -------------------------------------------------------------------------------------------------

def _next_id(state: dict[str, Any], prefix: str) -> str:
    state["seq"] += 1
    return f"{prefix}-{state['seq']}"


def _base(state: dict[str, Any], prefix: str, *, target_id: str | None, scope: dict[str, str] | None, quote: str,
          evidence: Iterable[str], origin: str, turn: int) -> dict[str, Any]:
    if origin not in ORIGINS:
        raise StateError(f"unknown origin {origin}")
    refs = [str(e) for e in evidence if e]
    if origin == "user" and not (quote.strip() or refs):
        raise StateError("a user item needs the user's words or an answer reference")
    return {"id": _next_id(state, prefix), "target_id": target_id, "scope": dict(scope or {}), "quote": quote,
            "evidence_refs": refs, "origin": origin, "status": "active", "replaced_by": None, "turn": turn}


def _pi(axis: str | None, values: Iterable[str], polarity: str) -> dict[str, Any]:
    vals = sorted({str(v) for v in values if str(v).strip()})
    if not axis or not vals:
        raise StateError("a PI item needs an axis and at least one value")
    if polarity not in POLARITIES:
        raise StateError(f"unknown polarity {polarity}")
    return {"kind": "pi", "axis": axis, "values": vals, "polarity": polarity}


def say(state: dict[str, Any], *, target_id: str | None, axis: str, values: Iterable[str], polarity: str = "prefer",
        quote: str, evidence: Iterable[str] = (), scope: dict[str, str] | None = None, required: bool = False,
        turn: int = 0) -> str:
    """A directly said attribute ("베이지 니트", "단추는 없었으면"). Required only when the user says it must hold;
    naming a value does not make it required. A hypothesis on the same axis is replaced by the user's words."""
    item = _base(state, "req" if required else "pref", target_id=target_id, scope=scope, quote=quote, evidence=evidence,
                 origin="user", turn=turn) | _pi(axis, values, polarity)
    for old in active(state, "hypotheses", target_id, scope, kind="pi"):
        if old["axis"] == axis and old["target_id"] == target_id:
            old["status"], old["replaced_by"] = "superseded", item["id"]
    state["required_constraints" if required else "confirmed_preferences"].append(item)
    return item["id"]


def say_price(state: dict[str, Any], *, target_id: str | None, op: str, min_krw: int | None, max_krw: int | None,
              quote: str, evidence: Iterable[str] = (), scope: dict[str, str] | None = None, required: bool = True,
              turn: int = 0) -> str:
    """A numeric budget. It replaces the earlier active budget of the same target and scope."""
    if op not in PRICE_OPS:
        raise StateError(f"unknown price op {op}")
    if (op in ("lte", "lt", "range") and max_krw is None) or (op in ("gte", "gt", "range") and min_krw is None):
        raise StateError("the price bound for this op is missing")
    item = _base(state, "req" if required else "pref", target_id=target_id, scope=scope, quote=quote, evidence=evidence,
                 origin="user", turn=turn) | {"kind": "price", "polarity": "prefer",
                                              "price": {"op": op, "min_krw": min_krw, "max_krw": max_krw}}
    for bucket in ("required_constraints", "confirmed_preferences"):
        for old in active(state, bucket, target_id, scope, kind="price"):
            if old["target_id"] == target_id and old.get("scope") == item["scope"]:
                old["status"], old["replaced_by"] = "superseded", item["id"]
    state["required_constraints" if required else "confirmed_preferences"].append(item)
    return item["id"]


def say_feeling(state: dict[str, Any], *, target_id: str | None, text: str, quote: str, evidence: Iterable[str] = (),
                scope: dict[str, str] | None = None, visual: bool = False, required: bool = False,
                polarity: str = "prefer", en: str | None = None, turn: int = 0) -> str:
    """An abstract wish ("단정하지만 딱딱하지 않게") or an out-of-PI look ("작은 로고"), kept in the user's words even
    when no PI value fits. L1 records and asks about it; only L2 may rank by it (visual complement).
    en = the model's short English description of how it looks (the L2 image search starts from it); None when
    the wish is not visual."""
    if not text.strip():
        raise StateError("a feeling needs its text")
    if polarity not in POLARITIES:
        raise StateError(f"unknown polarity {polarity}")
    kind = "visual" if visual else "feeling"
    item = _base(state, "req" if required else "pref", target_id=target_id, scope=scope, quote=quote, evidence=evidence,
                 origin="user", turn=turn) | {"kind": kind, "text": text, "polarity": polarity,
                                              "en": en.strip()[:120] if isinstance(en, str) and en.strip() else None}
    state["required_constraints" if required else "confirmed_preferences"].append(item)
    return item["id"]


def suppose(state: dict[str, Any], *, target_id: str | None, axis: str, values: Iterable[str], source: str,
            evidence: Iterable[str] = (), fea_ref: str | None = None, quote: str = "",
            scope: dict[str, str] | None = None, polarity: str = "prefer", turn: int = 0) -> str | None:
    """A system reading (from a feeling, picks with a shared value, or a photo centroid in L2).

    Returns None, without a change, when the axis is already settled by the user, the same link was rejected,
    or the same reading is already active.
    """
    if source not in SOURCES:
        raise StateError(f"unknown hypothesis source {source}")
    if fea_ref is not None and find(state, fea_ref) is None:
        raise StateError(f"unknown feeling {fea_ref}")
    pi = _pi(axis, values, polarity)
    if axis in fixed_axes(state, target_id, scope) or was_rejected(state, target_id, axis, pi["values"], fea_ref):
        return None
    for old in active(state, "hypotheses", target_id, scope, kind="pi"):
        if (old["target_id"], old["axis"], old["values"], old["polarity"], old.get("fea_ref")) == (
                target_id, axis, pi["values"], polarity, fea_ref):
            return None
    item = _base(state, "hyp", target_id=target_id, scope=scope, quote=quote, evidence=evidence, origin="system",
                 turn=turn) | pi | {"source": source, "fea_ref": fea_ref}
    state["hypotheses"].append(item)
    return item["id"]


def observe(state: dict[str, Any], kind: str, *, target_id: str | None = None, product_ids: Iterable[str] = (),
            shown_ids: Iterable[str] = (), question_id: str | None = None, axis: str | None = None,
            values: Iterable[str] = (), quote: str = "", turn: int = 0) -> str:
    """A fact about what happened. It never becomes a preference by itself (picks, passes, skips, dislikes)."""
    if kind not in OBSERVATION_KINDS:
        raise StateError(f"unknown observation {kind}")
    item = {"id": _next_id(state, "obs"), "kind": kind, "target_id": target_id, "product_ids": list(product_ids),
            "shown_ids": list(shown_ids), "question_id": question_id, "axis": axis, "values": list(values),
            "quote": quote, "turn": turn, "status": "active"}
    state["observations"].append(item)
    return item["id"]


def confirm(state: dict[str, Any], hypothesis_id: str, *, quote: str, evidence: Iterable[str] = (),
            required: bool = False, turn: int = 0) -> str:
    """The user confirmed what a hypothesis meant (a reason, a "네, 이 느낌" answer). Only that axis is confirmed."""
    found = find(state, hypothesis_id)
    if not found or found[0] != "hypotheses" or found[1]["status"] != "active":
        raise StateError(f"no active hypothesis {hypothesis_id}")
    hyp = found[1]
    item = _base(state, "req" if required else "pref", target_id=hyp["target_id"], scope=hyp["scope"], quote=quote,
                 evidence=[*evidence, hyp["id"]], origin="user", turn=turn) | _pi(hyp["axis"], hyp["values"], hyp["polarity"])
    item["fea_ref"] = hyp.get("fea_ref")
    hyp["status"], hyp["replaced_by"] = "superseded", item["id"]
    state["required_constraints" if required else "confirmed_preferences"].append(item)
    return item["id"]


def reject(state: dict[str, Any], item_id: str, *, quote: str, evidence: Iterable[str] = (), turn: int = 0) -> str:
    """The user turned down a reading ("정장 같은 느낌이란 뜻은 아니야"). Only that link is blocked; the value and
    the products stay possible in other readings and situations."""
    found = find(state, item_id)
    if not found or found[0] in ("observations", "rejected_interpretations") or found[1]["status"] != "active":
        raise StateError(f"no active reading {item_id}")
    old = found[1]
    entry = {"id": _next_id(state, "rej"), "target_id": old.get("target_id"), "scope": dict(old.get("scope") or {}),
             "kind": old.get("kind"), "axis": old.get("axis"), "values": list(old.get("values") or []),
             "fea_ref": old.get("fea_ref"), "source": old.get("source"), "replaced_id": old["id"], "quote": quote,
             "evidence_refs": [str(e) for e in evidence if e], "origin": "user", "status": "active", "turn": turn}
    old["status"], old["replaced_by"] = "rejected", entry["id"]
    state["rejected_interpretations"].append(entry)
    return entry["id"]


def correct(state: dict[str, Any], *, target_id: str | None, axis: str, values: Iterable[str], polarity: str = "prefer",
            quote: str, evidence: Iterable[str] = (), scope: dict[str, str] | None = None,
            required: bool | None = None, turn: int = 0) -> str:
    """An explicit correction ("오버핏은 말고 적당히 여유 있게"): only the same target/axis/scope is replaced.
    Budget, situation and other axes stay. The earlier items are kept as superseded history."""
    old_items = [i for b in ("required_constraints", "confirmed_preferences", "hypotheses")
                 for i in active(state, b, target_id, scope, kind="pi")
                 if i["axis"] == axis and i["target_id"] == target_id and i.get("scope") == dict(scope or {})]
    was_required = any(i["id"].startswith("req-") for i in old_items)
    new_id = say(state, target_id=target_id, axis=axis, values=values, polarity=polarity, quote=quote, evidence=evidence,
                 scope=scope, required=was_required if required is None else required, turn=turn)
    for old in old_items:
        if old["status"] == "active":
            old["status"], old["replaced_by"] = "superseded", new_id
    return new_id


def extend(state: dict[str, Any], item_id: str, values: Iterable[str], *, quote: str, evidence: Iterable[str] = (),
           required: bool | None = None, turn: int = 0) -> str:
    """"네이비도 좋아요": more values on a PI item the user already settled (an addition, not a correction).
    The item with the wider value list replaces the old one, which stays as history. Nothing new -> the old id."""
    found = find(state, item_id)
    if (not found or found[0] not in ("required_constraints", "confirmed_preferences") or found[1]["status"] != "active"
            or found[1].get("kind") != "pi"):
        raise StateError(f"no active settled PI item {item_id}")
    bucket, old = found
    must = bucket == "required_constraints" if required is None else required
    merged = sorted(set(old["values"]) | {str(v) for v in values if str(v).strip()})
    if merged == old["values"] and must == (bucket == "required_constraints"):
        return old["id"]
    item = _base(state, "req" if must else "pref", target_id=old["target_id"], scope=old["scope"], quote=quote,
                 evidence=[*evidence, old["id"]], origin="user", turn=turn) | _pi(old["axis"], merged, old["polarity"])
    old["status"], old["replaced_by"] = "superseded", item["id"]
    state["required_constraints" if must else "confirmed_preferences"].append(item)
    return item["id"]


def release(state: dict[str, Any], item_id: str, *, quote: str, evidence: Iterable[str] = (), turn: int = 0) -> str:
    """"꼭은 아니에요": a required item becomes a confirmed preference (the user's words stay)."""
    found = find(state, item_id)
    if not found or found[0] != "required_constraints" or found[1]["status"] != "active":
        raise StateError(f"no active required item {item_id}")
    old = found[1]
    item = copy.deepcopy(old) | {"id": _next_id(state, "pref"), "quote": quote or old["quote"],
                                 "evidence_refs": [*old["evidence_refs"], *[str(e) for e in evidence if e]], "turn": turn,
                                 "replaced_by": None, "status": "active"}
    old["status"], old["replaced_by"] = "superseded", item["id"]
    state["confirmed_preferences"].append(item)
    return item["id"]


# --- checks ------------------------------------------------------------------------------------------------------

def validate(state: dict[str, Any]) -> list[str]:
    """Structural problems (fixtures, migrations, logs). An empty list means the state follows the contract."""
    problems: list[str] = []
    if state.get("version") != CONTRACT_VERSION:
        problems.append(f"version {state.get('version')!r}")
    ids: set[str] = set()
    for bucket in BUCKETS:
        for item in state.get(bucket, []):
            if item.get("id") in ids:
                problems.append(f"duplicate id {item.get('id')}")
            ids.add(item.get("id"))
            if item.get("status") not in STATUSES:
                problems.append(f"{item.get('id')}: status {item.get('status')!r}")
            if bucket == "observations":
                if item.get("kind") not in OBSERVATION_KINDS:
                    problems.append(f"{item['id']}: observation kind {item.get('kind')!r}")
                continue
            if bucket == "rejected_interpretations":
                continue
            if item.get("kind") not in KINDS:
                problems.append(f"{item['id']}: kind {item.get('kind')!r}")
            if item.get("kind") == "pi" and not (item.get("axis") and item.get("values")):
                problems.append(f"{item['id']}: PI without axis/values")
            if bucket == "hypotheses" and (item.get("origin") != "system" or item.get("source") not in SOURCES):
                problems.append(f"{item['id']}: a hypothesis is a system reading with a source")
            if bucket != "hypotheses" and item.get("origin") != "user":
                problems.append(f"{item['id']}: only the user settles {bucket}")
    for bucket in BUCKETS:
        for item in state.get(bucket, []):
            for ref in [item.get("replaced_by"), item.get("fea_ref"), item.get("replaced_id")]:
                if ref and ref not in ids:
                    problems.append(f"{item['id']}: dangling reference {ref}")
    return problems
