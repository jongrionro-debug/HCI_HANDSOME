"""Evidence-based preference state for the study L1/L2 core (ADR 0030, docs/specs/study-systems.md).

The state replaces the Beta score table on the research paths. It keeps what the user said, what the system
only supposes and what was merely observed apart, each with its quote, evidence and scope:

    required_constraints      the user said or confirmed this must hold        -> candidates are limited by it
    confirmed_preferences     the user said or confirmed a (dis)like / feeling -> candidates are ordered by it
    hypotheses                the system's unconfirmed PI reading              -> explored and asked, never a filter
    observations              picks, exposures, answers, skips (facts only)    -> evidence, never a preference by itself
    rejected_interpretations  readings the user turned down                    -> the same link is not proposed again

Every item has one origin: "user" (사용자 지정: said, or touched on the panel) or "system" (시스템 추론: pick
readings, answer readings, situation readings, the model's reading of a feeling). A system reading never replaces a
user item, and a reading the user deleted ("deleted" on its rejected entry) is never proposed again by the system;
only a new user word or panel edit brings it back.

No numbers accumulate here: there is no gain, decay, sampling or miss streak. Items change state only through
the transitions below (say, suppose, observe, confirm, reject, correct, extend, release), which keep the earlier item (status superseded / rejected) as history. Product PI
(catalog facts) is never written from user input.

The state is plain JSON so it can live in the LangGraph checkpoint next to the legacy intent fields.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable, Literal, TypedDict

CONTRACT_VERSION = "study-contract-2"

BUCKETS = ("required_constraints", "confirmed_preferences", "hypotheses", "observations", "rejected_interpretations")
KINDS = ("pi", "price", "feeling", "visual")  # feeling = an abstract wish kept as said; visual = an out-of-PI look
POLARITIES = ("prefer", "avoid")
ORIGINS = ("user", "system")
ORIGIN_LABELS = {"user": "사용자 지정", "system": "시스템 추론"}
SOURCES = ("text", "common_pi", "answer", "reason", "siglip_style", "siglip_feeling", "situation")  # what proposed a hypothesis
STATUSES = ("active", "superseded", "rejected", "paused")  # paused: set aside by a garment-kind switch (switch_focus)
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
    status: Literal["active", "superseded", "rejected", "paused"]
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


def was_deleted(state: dict[str, Any], target_id: str | None, axis: str | None, values: Iterable[str],
                polarity: str = "prefer", text: str | None = None) -> bool:
    """The user deleted this meaning (panel remove). A PI reading is blocked when it would bring back any deleted
    value of that axis and direction; a feeling / look when its text is the deleted one."""
    wanted = set(values)
    for r in state["rejected_interpretations"]:
        if not r.get("deleted") or r.get("target_id") not in (None, target_id) or r.get("polarity", "prefer") != polarity:
            continue
        if axis is not None and r.get("axis") == axis and wanted & set(r.get("values") or []):
            return True
        if text is not None and r.get("text") and r["text"] == text:
            return True
    return False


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
                polarity: str = "prefer", en: str | None = None, turn: int = 0, feature_is_target: bool = False) -> str:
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
    if feature_is_target:item['semantic_explicit_target']=True
    item = normalize_visual(item)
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
    if (axis in fixed_axes(state, target_id, scope) or was_rejected(state, target_id, axis, pi["values"], fea_ref)
            or was_deleted(state, target_id, axis, pi["values"], polarity)):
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


def reject(state: dict[str, Any], item_id: str, *, quote: str, evidence: Iterable[str] = (), turn: int = 0,
           deleted: bool = False) -> str:
    """The user turned down a reading ("정장 같은 느낌이란 뜻은 아니야"). Only that link is blocked; the value and
    the products stay possible in other readings and situations.
    deleted: the user removed the item itself (panel delete). Then no system reading brings that meaning back
    (was_deleted); a new user word or panel edit still can."""
    found = find(state, item_id)
    if not found or found[0] in ("observations", "rejected_interpretations") or found[1]["status"] != "active":
        raise StateError(f"no active reading {item_id}")
    old = found[1]
    entry = {"id": _next_id(state, "rej"), "target_id": old.get("target_id"), "scope": dict(old.get("scope") or {}),
             "kind": old.get("kind"), "axis": old.get("axis"), "values": list(old.get("values") or []),
             "fea_ref": old.get("fea_ref"), "source": old.get("source"), "replaced_id": old["id"], "quote": quote,
             "polarity": old.get("polarity", "prefer"), "text": old.get("text"), "deleted": bool(deleted),
             "evidence_refs": [str(e) for e in evidence if e], "origin": "user", "status": "active", "turn": turn}
    old["status"], old["replaced_by"] = "rejected", entry["id"]
    state["rejected_interpretations"].append(entry)
    return entry["id"]


def correct(state: dict[str, Any], *, target_id: str | None, axis: str, values: Iterable[str], polarity: str = "prefer",
            quote: str, evidence: Iterable[str] = (), scope: dict[str, str] | None = None,
            required: bool | None = None, turn: int = 0) -> str:
    """An explicit correction ("오버핏은 말고 적당히 여유 있게"): only the same target/axis/scope is replaced.
    Budget, situation and other axes stay. The earlier items are kept as superseded history."""
    values = list(values)
    old_items = [i for b in ("required_constraints", "confirmed_preferences", "hypotheses")
                 for i in active(state, b, target_id, scope, kind="pi")
                 if i["axis"] == axis and i["target_id"] == target_id and i.get("scope") == dict(scope or {})
                 and (b == 'hypotheses' or i['polarity'] == polarity or set(i['values']) & set(values))]
    was_required = any(i["id"].startswith("req-") for i in old_items)
    new_id = say(state, target_id=target_id, axis=axis, values=values, polarity=polarity, quote=quote, evidence=evidence,
                 scope=scope, required=was_required if required is None else required, turn=turn)
    for old in old_items:
        if old["status"] == "active":
            old["status"], old["replaced_by"] = "superseded", new_id
            # A positive correction only retracts overlapping exclusions. "Minimal" cannot erase "avoid Outdoor".
            remaining = set(old['values']) - set(values)
            if old['polarity'] != polarity and remaining:
                say(state, target_id=target_id, axis=axis, values=remaining, polarity=old['polarity'],
                    quote=old['quote'], evidence=old.get('evidence_refs', []), scope=scope,
                    required=old['id'].startswith('req-'), turn=old['turn'])
    return new_id


_POINTING = re.compile(r"이런|요런|저런|그런|이거|요거|이것|이\s*(?:옷|느낌|스타일|분위기|디자인)|비슷")
_FILLER = re.compile(r"이런|요런|저런|그런|이거|요거|이것|느낌|스타일|분위기|디자인|옷|거|것|좋아요?|좋은데|좋다|좋네요?|"
                     r"괜찮[가-힣]*|마음에\s*들[가-힣]*|선택한|선택된|고른|골라\s*준|보여\s*준|사진|지금|원한다|원해요?|원함|유지|그대로|비슷[가-힣]*|선호|계속|이|그|저|의|인데|은|는|가|을|를|도|"
                     r"으로|로|요|해요?|하게|한|"
                     r"니트|스웨터|카디건|가디건|셔츠|블라우스|티셔츠|맨투맨|후드티|후디|상의|코트|재킷|자켓|패딩|점퍼|아우터|"
                     r"바지|팬츠|슬랙스|청바지|하의|스커트|치마|[\s.,!?~]")


def points_only(text: str | None) -> bool:
    """"이런 느낌 좋아", "이거랑 비슷한 거", "이런 느낌 유지": words that only point at the picked photos. Their meaning
    is the pick itself (image evidence), so they are not a wish to keep or show in words."""
    text = str(text or "")
    return bool(_POINTING.search(text)) and len(_FILLER.sub("", text)) < 2


def positive_feature(text: str) -> str:
    """Remove an explicit predicate negation, never an arbitrary '안' substring or a degree qualifier."""
    text=re.sub(r'([가-힣]+)하지\s*않(?:은|는)\s*',r'\1한 ',text)
    for before,after in (('많지','많은'),('적지','적은'),('크지','큰'),('작지','작은'),('길지','긴'),('짧지','짧은'),('두껍지','두꺼운'),('얇지','얇은')):
        text=re.sub(before+r'\s*않(?:은|는)',after,text)
    text=re.sub(r'스럽지\s*않(?:은|는)', '스러운',text)
    text=re.sub(r'(튀|띄)지\s*않는\s*',r'\1는 ',text)
    text=re.sub(r'([가-힣])지\s*않는',r'\1는',text)  # "부해 보이지 않는" -> "부해 보이는", "붙지 않는" -> "붙는"
    text=re.sub(r'\s*(?:이|가)?\s*없는\s*(?:디자인|옷|상품|것)?$', '',text)
    text=re.sub(r'\s*(?:이|가)?\s*없음$', '',text)
    text=re.sub(r'\s*(?:기피|회피|배제|제외|지양|싫음|거부)$', '',text)  # "와이드 실루엣 기피": avoid is the direction
    text=re.sub(r'^덜\s+', '',text)  # avoid "덜 부해 보이는 것" means avoid looking puffy
    return text.strip()


def disliked_absence(name: str, quote: str) -> bool:
    """'로고 없는 건 싫어' rejects absence, not the logo itself."""
    return bool(name.strip() and re.search(re.escape(name.strip())+
        r'\s*(?:가|이|은|는)?\s*없(?:는|던|어|으|음|이).{0,14}(?:싫|원하지)',quote,re.I))


def avoidance_issue(label: str, quote: str, en: str | None = None) -> str | None:
    if disliked_absence(label,quote):
        return 'disliked_absence_not_feature_avoidance'
    if re.search(r'(?:않|없|없이).{0,14}(?:싫|피하|제외|말고|부담|원하지)',quote):
        return None  # rejecting an absent property is a legitimate double negative
    if (re.search(r'지\s*않|없(?:는|이|음)',label)
            or re.search(r'\b(?:not|no|without)\b|\bnon[-\s]',en or '',re.I)):
        return 'negated_avoidance_target'
    return None


def normalize_visual(item: dict[str, Any]) -> dict[str, Any]:
    """Repair a duplicated absence operator only when the source does not reject the absent feature itself.

    quote/evidence and an audit copy remain intact. 'I dislike logo-free clothes' must keep its double meaning.
    """
    if item.get('kind')!='visual' or item.get('polarity')!='avoid' or item.get('semantic_explicit_target'):return item
    quote=item.get('quote') or ''
    if re.search(r'(?:않|없|없이).{0,14}(?:싫|피하|제외|말고|부담|원하지)',quote):return item
    if re.search(r'반질|번들|광택|윤기|유광|shiny|gloss',quote,re.I) and re.search(r'덜|줄|적|과하|너무|싫|없|않',quote):
        out=copy.deepcopy(item)
        out.setdefault('semantic_original',{'text':item.get('text'),'en':item.get('en')})
        degree = bool(re.search(r'덜|조금|줄|너무|과하|과한',quote))
        out['text'] = '강한 표면 광택' if degree else '표면 광택'
        out['en'] = 'a garment with a highly glossy shiny surface' if degree else 'a garment with a glossy shiny surface'
        out['semantic_canonical'] = True
        return out
    text=item.get('text') or ''
    en=item.get('en') or ''
    # "너무 붙지 않는 핏" to avoid, described as "a relaxed fit that is not tight": the model negated twice. Avoiding
    # that description would push relaxed fits DOWN; what was said is a wish FOR it.
    inner=re.sub(r'^(?:no|without|not)\s+|^(?:a|an)\s+non[- ]|\bwith\s+no\s+','',en,flags=re.I)
    if re.search(r'[가-힣]지\s*않(?:는|은)',text) and re.search(r'\b(?:not|no|without)\b',inner,re.I):
        out=copy.deepcopy(item)
        out.setdefault('semantic_original',{'text':text,'en':item.get('en'),'polarity':'avoid'})
        out['polarity']='prefer'
        return out
    positive=positive_feature(text)
    clean_en=en
    # A target's English description is affirmative; direction already supplies the absence operator.
    if positive!=text or re.search(r'없|않|말고|피하|싫|보다|제외',quote):
        clean_en=re.sub(r'^(?:no|without|not)\s+','',en,flags=re.I)
        clean_en=re.sub(r'^((?:a|an)\s+)non[- ]',r'\1',clean_en,flags=re.I)
        clean_en=re.sub(r'\bwith\s+no\s+','with ',clean_en,flags=re.I)
    if positive==text and clean_en==en:return item
    out=copy.deepcopy(item)
    out.setdefault('semantic_original',{'text':text,'en':item.get('en')})
    out['text'],out['en']=positive,clean_en or None
    return out


def normalize_feature(item: dict[str, Any]) -> dict[str, Any]:
    if item.get('kind')=='visual':return normalize_visual(item)
    if item.get('polarity')=='avoid' and item.get('summary'):
        # The direction already says to avoid this target. "비침 방지" or
        # "로고 없음 방지" would add another negative operator to the chip.
        target=re.sub(r'\s*(?:방지|기피|회피|배제|제외|지양|싫음|거부)$','',item['summary']).strip()
        if target and target!=item['summary']:
            item=dict(item,summary=target,semantic_original={'summary':item['summary']})
    if item.get('verification')=='physical' and item.get('polarity')=='avoid' and item.get('summary'):
        # Presentation of an unverified physical need still needs a single direction.
        # Do not turn "avoid opacity" into "avoid no transparency".
        if not re.search(r'(?:않|없|없이).{0,14}(?:싫|원하지)',item.get('quote') or ''):
            positive=positive_feature(item['summary'])
            if positive != item['summary']:
                return dict(item,summary=positive,semantic_original={'summary':item['summary']})
    if item.get('summary') and item.get('verification')!='physical':
        proxy=dict(item,kind='visual',text=item['summary'])
        changed=normalize_visual(proxy)
        if changed!=proxy:
            out=copy.deepcopy(item)
            out.setdefault('semantic_original',{'summary':item['summary'],'en':item.get('en')})
            out['summary'],out['en']=changed['text'],changed['en']
            out['polarity']=changed.get('polarity',item.get('polarity'))
            if changed.get('semantic_canonical'):out['semantic_canonical']=True
            if re.search(r'반질|번들|광택|윤기',item.get('quote') or '') and re.search(r'덜|조금|줄|너무|과하',item.get('quote') or ''):
                out['terms']=[]  # A relative amount cannot be excluded by matching a broad title word.
            return out
    return item


def feature_summary(item: dict[str, Any]) -> dict[str, Any] | None:
    """Literal feature families for compact labels and equivalence; no inferred PI or embedding threshold.

    Amount, location, compound wishes and comparison direction stay separate. Unknown prose is left alone.
    """
    item=normalize_feature(item)
    kind=item.get('kind')
    quote=item.get('quote') or ''
    text=item.get('text') or item.get('summary') or quote
    polarity='avoid' if item.get('polarity')=='avoid' else 'prefer'
    def result(key,label,negative=False):
        return {'key':key,'label':label,'polarity':('prefer' if polarity=='avoid' else 'avoid') if negative else polarity}
    if kind=='pi':
        values=item.get('values') or []
        if item.get('axis')=='Length' and len(values)==1 and values[0] in ('Short','Cropped'):
            relative=bool(item.get('relative') or re.search(r'더\s*짧|기장.{0,6}줄',quote))
            return result(('body_length','shorter' if relative else values[0]),'더 짧은 기장' if relative else ('크롭 기장' if values[0]=='Cropped' else '짧은 기장'))
        if item.get('axis')=='Tone' and values==['Light']:return result(('tone','light'),'밝은 톤')
        return None
    if re.fullmatch(r'군더더기\s*없는\s*(?:클린한|깔끔한)?\s*(?:겉면|표면)',text):
        return result(('surface','uncluttered'),'깔끔한 표면')
    # A compound wish is one expression, not a generic 'neat' or 'fuzzy' requirement.
    if re.search(r'단정|깔끔',text) and re.search(r'복실|보송',text) and re.search(r'경계|만나|조화|하면서|하지만',text) and not re.search(r'덜|더|아주|너무|않|없|약간|살짝|조금',text):
        return result(('mood_blend','neat_fuzzy'),'단정한 복실함')
    if re.search(r'털|복실|보송|퍼\s*표면',text):
        # Do not merge a trim/collar with the whole surface, or none/little/excessive fur with one another.
        locations=tuple(w for w in ('소매','목','카라','칼라','밑단','안감') if w in text)
        if re.search(r'과하|과한|과하게|너무\s*(?:많|풍성)|지나치',text):
            return result(('fur_amount','excess',locations),'과한 털감'+(' · '+'·'.join(locations) if locations else ''))
        if re.search(r'없는|없이|없음',text):return result(('fur_amount','none',locations),'털 없는 표면')
        if re.search(r'살짝|약간|조금|가벼운',text):return result(('fur_amount','light',locations),'은은한 털감')
        if re.fullmatch(r'털\s*(?:옷|소재(?:의)?(?:\s*옷)?(?:을\s*원해요)?)',text.strip()):return result(('fur_look','unspecified'),'털감')
    if re.search(r'기장|몸판',text) and re.search(r'짧|줄',text) and not re.search(r'소매|팔|아니|않|말고|없이',text):
        relative=bool(item.get('relative') or re.search(r'더\s*짧|기장.{0,6}줄',text+' '+quote))
        return result(('body_length','shorter' if relative else 'Short'),'더 짧은 기장' if relative else '짧은 기장')
    if re.search(r'화려',text) and not re.search(r'색|컬러|톤|광택|단추|로고|소매',text):
        return result(('ornamentation','flashy'),'화려한 디자인',bool(re.search(r'하지\s*않|않은|않는',text)))
    if (re.fullmatch(r'밝은(?:\s*톤)?',quote.strip()) and '밝' in text and not re.search(r'않|말고|아니',text)) or text.strip()=='밝은 톤':
        return result(('tone','light'),'밝은 톤')
    return None


def semantic_key(item: dict[str, Any]) -> tuple:
    """Conservative equality for retrieval. Evidence rows remain intact for grouped panel edits/history."""
    import json
    import re
    kind = item.get('kind')
    if kind == 'pi':
        meaning = (item['axis'], tuple(sorted(item['values'])))
    elif kind in ('feeling', 'visual'):
        text = item.get('en') or item.get('text') or ''
        compact = re.sub(r'[^\w가-힣]', '', text.casefold())
        # Only single-concept paraphrases; compounds, degrees and polarity are never inferred here.
        for word in ('빈티지', '미니멀', '스트리트', '페미닌', '단정', '깔끔'):
            if re.fullmatch(re.escape(word) + r'(?:한|하게|함|한거로|한걸로|한것|스타일)?', compact):
                compact = word
        summary=feature_summary(item)
        meaning = summary['key'] if summary else (compact,)
    else:
        meaning = (json.dumps(item.get('price'), sort_keys=True),)
    summary=feature_summary(item)
    return (kind, item.get('target_id'), tuple(sorted((item.get('scope') or {}).items())),
            summary['polarity'] if summary else item.get('polarity', 'prefer'), meaning,
            json.dumps(item.get('relative'), sort_keys=True), json.dumps(item.get('degree'), sort_keys=True))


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


# --- garment-kind focus (P01 fix ②) ---------------------------------------------------------------------------

# Axes whose meaning belongs to one garment kind: slim-fit slacks say nothing about jeans. Colour, tone, style,
# fabric, texture, pattern, feelings and budget hold for the whole request and stay through a switch.
KIND_AXES = ("Type", "Length", "Fit", "Silhouette", "Detail")
PICK_SOURCES = ("common_pi", "siglip_style")  # readings of photos picked while looking at the earlier kind


def focus_types(state: dict[str, Any], target_id: str | None) -> list[str]:
    """The garment kinds (Type values) the user is browsing now: their active preferred Type items."""
    return sorted({v for b in ("required_constraints", "confirmed_preferences")
                   for i in active(state, b, target_id, kind="pi")
                   if i["axis"] == "Type" and i["polarity"] == "prefer" and i["target_id"] == target_id for v in i["values"]})


def switch_focus(state: dict[str, Any], *, target_id: str | None, types: Iterable[str], quote: str,
                 evidence: Iterable[str] = (), mix: bool = False, turn: int = 0) -> dict[str, Any]:
    """"이제 청바지도 볼래요": the user moves on to another garment kind in the same request.

    Nothing is deleted. Conditions that only make sense for the earlier kind (its Type, length, fit, silhouette,
    detail) and readings of photos picked while looking at it are paused, and come back when the user returns to
    that kind. Conditions about the whole request (colour, style, avoidances, situation, budget) stay.
    mix ("둘 다 섞어서"): the new kinds join the current ones and nothing is paused.
    Returns {"from", "to", "paused", "restored", "type_id"}; "type_id" is None when nothing changed."""
    wanted = sorted({str(t) for t in types if str(t).strip()})
    if not wanted:
        raise StateError("a focus switch needs at least one Type value")
    before = focus_types(state, target_id)
    to = sorted(set(before) | set(wanted)) if mix else wanted
    result = {"from": before, "to": to, "paused": [], "restored": [], "type_id": None}
    if to == before:
        return result
    if before and not mix:
        for bucket in ("required_constraints", "confirmed_preferences", "hypotheses"):
            for item in active(state, bucket, target_id):
                if item.get("target_id") != target_id:
                    continue
                kind_axis = item.get("kind") == "pi" and item.get("axis") in KIND_AXES
                pick = bucket == "hypotheses" and item.get("source") in PICK_SOURCES
                if kind_axis or pick:
                    item["status"], item["paused_for"] = "paused", before
                    result["paused"].append(item["id"])
        for bucket in ("required_constraints", "confirmed_preferences", "hypotheses"):
            for item in state[bucket]:
                if (item.get("status") == "paused" and item.get("target_id") == target_id and item.get("axis") != "Type"
                        and item["id"] not in result["paused"] and set(item.get("paused_for") or []) & set(to)):
                    item["status"] = "active"
                    item.pop("paused_for", None)
                    result["restored"].append(item["id"])
    else:  # the first kind, or a mix: the earlier Type items give way to the wider one
        for bucket in ("required_constraints", "confirmed_preferences"):
            for item in active(state, bucket, target_id, kind="pi"):
                if item["axis"] == "Type" and item["polarity"] == "prefer" and item["target_id"] == target_id:
                    item["status"] = "superseded"
    for bucket in ("required_constraints", "confirmed_preferences"):  # "청바지 말고" said earlier gives way to "청바지 볼래"
        for item in active(state, bucket, target_id, kind="pi"):
            if item["axis"] == "Type" and item["polarity"] == "avoid" and set(item["values"]) & set(to):
                item["status"], item["paused_for"] = "paused", before
                result["paused"].append(item["id"])
    result["type_id"] = say(state, target_id=target_id, axis="Type", values=to, quote=quote, evidence=evidence,
                            required=True, turn=turn)
    for bucket in ("required_constraints", "confirmed_preferences"):
        for item in state[bucket]:
            if item["id"] in result["paused"] and item.get("axis") == "Type" and item["polarity"] == "prefer":
                item["replaced_by"] = result["type_id"]
    return result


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
