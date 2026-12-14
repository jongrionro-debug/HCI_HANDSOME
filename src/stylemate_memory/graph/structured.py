"""L1/L2 structured core (ADR 0030): engine events -> evidence state -> PI candidates and one question.

The engine keeps flow control, the model call and publishing. This module turns what happened in a turn into
transitions of the evidence state (preferences.py), builds the recommendation screen straight from that state
(grid.plan_from_state, no preference score) and plans at most one question (questions.study_*).

L1 and L2 run the same code here. Both conditions pass visual hooks (vision.py) into plan(); nothing in this module
loads or calls SigLIP. The normal LUMI path (no condition) still runs the earlier score loop until the final
LUMI profile is moved onto this core.

    text    -> absorb_wishes / absorb_hypotheses / absorb_visual / reject_reading   (the agent's checked tools)
    picks   -> note_feedback: an observation; values two or more picks share become hypotheses (reason chips)
    answers -> answer: questions.study_answer transitions
    screen  -> plan: required -> confirmed -> one hypothesis test card (grid.plan_from_state)
    ask     -> plan_question: code offers, the model (or the default order) picks, code validates
"""

from __future__ import annotations

from typing import Any, Callable
import hashlib
import json
import re

from . import dialogue
from . import grid as grid_plan
from . import intent as it
from . import preferences as prefs
from . import questions
from .hypotheses import NON_HYPOTHESIS_AXES
from .labels import value_label
from .situations import matchable

CONDITIONS = ("L1", "L2")
SETTLED = ("required_constraints", "confirmed_preferences")
OPEN_KINDS = ("open", "combo")  # proactive questions: capped per request (questions.PROACTIVE_LIMIT)
NOT_READY = "이 조건에 필요한 사진 임베딩이 준비되지 않았어요. 진행자에게 알려 주세요."
DONE_NOTICE = "후보함에 3벌이 모였어요. 더 둘러봐도 되고, 위의 마치기를 눌러 끝내도 돼요."


def on(intent: dict[str, Any]) -> bool:
    return it.condition(intent) in CONDITIONS


def scope(intent: dict[str, Any]) -> dict[str, str]:
    """The request's current situation as the scope items are read in."""
    return {s["key"]: s["value"] for s in intent["situations"] if matchable(s)}


def _state(intent: dict[str, Any]) -> dict[str, Any]:
    return prefs.ensure(intent)


def _log(intent: dict[str, Any], event: str, **entry: Any) -> None:
    questions.log(intent, {"turn": intent["turn"], "event": event, **entry})


# --- text: the agent's (or parse_turn's) checked proposals -------------------------------------------------------

def _same_axis(state: dict[str, Any], target_id: str | None, axis: str, sc: dict[str, str]) -> list[dict[str, Any]]:
    return [i for bucket in SETTLED for i in prefs.active(state, bucket, target_id, sc, kind="pi")
            if i["axis"] == axis and i["target_id"] == target_id and (i.get("scope") or {}) == sc]


def _say_pi(state: dict[str, Any], target_id: str | None, axis: str, values: list[str], polarity: str, quote: str,
            evidence: list[str], sc: dict[str, str], required: bool, replaces: bool, turn: int) -> str:
    same = _same_axis(state, target_id, axis, sc)
    clash = any(i["polarity"] != polarity and set(i["values"]) & set(values) for i in same)
    if replaces or clash:  # "오버핏 말고 적당히", or a later word against an earlier one: that axis is replaced
        return prefs.correct(state, target_id=target_id, axis=axis, values=values, polarity=polarity, quote=quote,
                             evidence=evidence, scope=sc, required=True if required else None, turn=turn)
    old = next((i for i in same if i["polarity"] == polarity), None)
    if old is not None and not any(m['axis']==axis for m in dialogue.relative_moves(quote)):
        old.pop('relative',None)  # an explicit absolute correction releases the earlier comparison boundary
    if old is not None:  # "네이비도 좋아요": an addition widens the item instead of standing against it
        return prefs.extend(state, old["id"], values, quote=quote, evidence=evidence,
                            required=True if required else None, turn=turn)
    return prefs.say(state, target_id=target_id, axis=axis, values=values, polarity=polarity, quote=quote,
                     evidence=evidence, scope=sc, required=required, turn=turn)


def absorb_wishes(intent: dict[str, Any], wishes: list[dict[str, Any]], replaces: set[str] | frozenset[str] = frozenset(),
                  english: dict[str, str] | None = None) -> None:
    """This turn's validated wishes (parse / agent) as state transitions. Each wish is absorbed once.

    replaces: wish keys the model marked as a correction. english: wish key -> visual description of a feeling.
    A named value is a confirmed preference; it is required only with must/never wording. A budget is required.
    """
    state, turn = _state(intent), intent["turn"]
    links = intent.setdefault("pref_links", {})
    for wish in wishes:
        key = wish["key"]
        if key in links:
            continue
        target_id = wish["target_id"]
        sc = scope(intent) if (wish.get("applies") or {}).get("mode") == "situation" else {}
        quote = wish.get("quote") or wish.get("content") or ""
        evidence = [str(e) for e in wish.get("evidence_ids") or []] or [key]
        required = wish.get("strength") == "hard"
        ids: list[str] = []
        try:
            if wish["polarity"] == "indifferent":  # "색은 상관없어요": nothing to match, and that axis is not asked
                for binding in wish["pi"]:
                    prefs.observe(state, "skip", target_id=target_id, axis=binding["feature"], quote=quote, turn=turn)
            else:
                for binding in wish["pi"]:
                    if binding["feature"] == "Style":
                        # An abstract adjective must not become confirmed merely because the model chose update_pi.
                        named = [v for v in binding["values"] if v.lower() in quote.lower()
                                 or value_label("Style", v).lower() in quote.lower()]
                        references = (intent.get("refinement") or {}).get("product_ids", [])
                        invariant = bool(references and any(w in quote for w in ("그대로", "유지")))
                        if not named and not invariant and prefs.points_only(quote):
                            _log(intent, "interpretation_dropped", axis="Style", quote=quote)
                            continue  # "이런 스타일로 더": the picked photos carry the style, not a guessed word
                        if not named and not invariant:
                            hid = prefs.suppose(state, target_id=target_id, axis="Style", values=list(binding["values"]),
                                                source="text", quote=quote, evidence=evidence, scope=sc,
                                                polarity=wish["polarity"], turn=turn)  # "슬랙스 말고" is no wish FOR 포멀
                            if hid:
                                ids.append(hid)
                            _log(intent, "interpretation_demoted", axis="Style", quote=quote)
                            continue
                        if named:
                            binding = binding | {"values": named}
                    ids.append(_say_pi(state, target_id, binding["feature"], list(binding["values"]), wish["polarity"],
                                       quote, evidence, sc, required, key in replaces, turn))
                if wish.get("price") is not None:
                    price = wish["price"]
                    ids.append(prefs.say_price(state, target_id=target_id, op=price["op"], min_krw=price["min_krw"],
                                               max_krw=price["max_krw"], quote=quote, evidence=evidence, scope=sc,
                                               required=True, turn=turn))
                if wish.get("fea") and wish["polarity"] == "prefer" and not (prefs.points_only(quote) or prefs.points_only(wish.get("content"))):
                    ids.append(prefs.say_feeling(state, target_id=target_id, text=wish.get("content") or quote,
                                                 quote=quote, evidence=evidence, scope=sc, required=required,
                                                 en=(english or {}).get(key), turn=turn))
        except prefs.StateError as error:
            _log(intent, "state_rejected", wish=key, reason=str(error))
        links[key] = ids


def apply_focus(intent: dict[str, Any], focus: list[dict[str, Any]]) -> None:
    """focus_item (P01 fix ②): a named garment kind either moves what is shown (switch / mix) or only describes what
    the wanted item goes with (reference, nothing changes). A switch pauses the earlier kind's conditions."""
    state, turn = _state(intent), intent["turn"]
    for f in focus:
        if f["role"] == "reference":
            _log(intent, "focus_reference", term=f["term"], types=f["types"], model_role=f["model_role"])
            continue
        try:
            result = prefs.switch_focus(state, target_id=f["target_id"], types=f["types"], quote=f["quote"],
                                        evidence=f.get("source_ids") or [], mix=f["role"] == "mix", turn=turn)
        except prefs.StateError as error:
            _log(intent, "state_rejected", focus=f["term"], reason=str(error))
            continue
        if result["type_id"] is None:
            continue
        for wish in intent.get("wishes", []):  # the legacy wish list must not keep the earlier kind either
            if wish["target_id"] in (f["target_id"], None) and any(b["feature"] == "Type" for b in wish["pi"]):
                wish["pi"] = [b for b in wish["pi"] if b["feature"] != "Type"]
        intent["wishes"] = [w for w in intent.get("wishes", []) if w["pi"] or w["fea"] or w["price"] is not None]
        intent["focus_note"] = {"term": f["term"], "role": f["role"], **result,
                                "paused_labels": _labels(state, result["paused"]),
                                "restored_labels": _labels(state, result["restored"])}
        _log(intent, "focus_switch", term=f["term"], role=f["role"], model_role=f["model_role"],
             **{k: result[k] for k in ("from", "to", "paused", "restored")})


def _labels(state: dict[str, Any], ids: list[str]) -> list[str]:
    out = []
    for item_id in ids:
        found = prefs.find(state, item_id)
        item = found[1] if found else {}
        if item.get("kind") == "pi" and item.get("axis") != "Type":
            out += [value_label(item["axis"], v) for v in item["values"]]
    return list(dict.fromkeys(out))


def focus_sentence(note: dict[str, Any], cards: int, size: int) -> str:
    """The code-written line for a kind switch (the agent never writes screen sentences)."""
    new = "·".join(value_label("Type", v) for v in note["to"]) or note["term"]
    old = "·".join(value_label("Type", v) for v in note["from"] if v not in note["to"])
    text = f"이번엔 {new}{'도 함께' if note['role'] == 'mix' else ''} 볼게요."
    if note["paused_labels"] and old:
        text += f" {old}를 보면서 정한 {', '.join(note['paused_labels'])} 조건은 잠시 빼 두었어요. 다시 {old}를 보면 되살려요."
    if note["restored_labels"]:
        text += f" 전에 {new}에서 정한 {', '.join(note['restored_labels'])} 조건은 다시 적용했어요."
    if cards < size:
        text += f" 조건에 맞는 {new}가 {cards}벌뿐이라 다른 종류로 채우지 않았어요." if cards else ""
    return text


def _feeling_ref(intent: dict[str, Any], fea_keys: list[str]) -> str | None:
    state = _state(intent)
    for key in fea_keys:
        for item_id in intent.get("pref_links", {}).get(key, []):
            found = prefs.find(state, item_id)
            if found and found[1].get("kind") == "feeling":
                return item_id
    return None


def absorb_hypotheses(intent: dict[str, Any], hypotheses: list[dict[str, Any]], source: str = "text") -> list[str]:
    """Dictionary-checked FEA -> PI readings as unconfirmed hypotheses (never a filter). Returns the new ids."""
    state, new = _state(intent), []
    for hyp in hypotheses:
        if hyp.get("axis") in NON_HYPOTHESIS_AXES or not hyp.get("values"):
            continue
        fea_ref = _feeling_ref(intent, list(hyp.get("fea_keys") or []))
        feeling = prefs.find(state, fea_ref)[1] if fea_ref else {}
        allowed = dialogue.reading_axes(intent, feeling.get('quote') or hyp.get('quote') or '')
        if allowed is not None and hyp['axis'] not in allowed:
            _log(intent, 'reading_rejected', axis=hyp['axis'], reason='attribute_outside_request')
            continue
        try:  # a reading lives in the scope of the words it reads
            item_id = prefs.suppose(state, target_id=hyp["target_id"], axis=hyp["axis"], values=hyp["values"],
                                    source=source, evidence=list(hyp.get("fea_keys") or []), fea_ref=fea_ref,
                                    quote=feeling.get("quote") or "", scope=feeling.get("scope") or {},
                                    turn=intent["turn"])
        except prefs.StateError as error:
            _log(intent, "state_rejected", hypothesis=hyp.get("axis"), reason=str(error))
            continue
        if item_id:
            new.append(item_id)
    return new


def absorb_visual(intent: dict[str, Any], conditions: list[dict[str, Any]]) -> None:
    """An out-of-PI look ("큰 로고 없는") kept in the user's words. Both structured study conditions check it as an estimate."""
    state = _state(intent)
    for condition in conditions:
        if prefs.points_only(condition["target"]) or prefs.points_only(condition["quote"]):
            continue  # "이런 느낌" is what the picked photos already carry
        polarity = "avoid" if condition["direction"] == "absent" else "prefer"
        known = [i for bucket in SETTLED for i in prefs.active(state, bucket, condition["target_id"], None, kind="visual")
                 if i["text"] == condition["target"] and i["target_id"] == condition["target_id"]]
        if any(i["polarity"] == polarity for i in known):
            continue
        for old in known:  # the same thing said the other way round replaces the earlier wording
            prefs.reject(state, old["id"], quote=condition["quote"], turn=intent["turn"])
        prefs.say_feeling(state, target_id=condition["target_id"], text=condition["target"], quote=condition["quote"],
                          visual=True, required=condition["strength"] == "must", polarity=polarity,
                          en=condition.get("en"), turn=intent["turn"])


def readings(intent: dict[str, Any]) -> list[dict[str, Any]]:
    """The system's unconfirmed readings the user's text may turn down (the agent's reject_reading)."""
    state = _state(intent)
    out = []
    for hyp in prefs.active(state, "hypotheses", None, scope(intent), kind="pi"):
        feeling = prefs.find(state, hyp["fea_ref"])[1] if hyp.get("fea_ref") else None
        out.append({"id": hyp["id"], "target_id": hyp["target_id"], "axis": hyp["axis"], "values": list(hyp["values"]),
                    "from": feeling["quote"] if feeling else hyp.get("source")})
    return out


def reject_readings(intent: dict[str, Any], rejections: list[dict[str, Any]]) -> list[dict[str, str]]:
    """"정장 같은 느낌이란 뜻은 아니야": only that reading is turned down. Returns the calls that did not apply."""
    state, failed = _state(intent), []
    for rejection in rejections:
        try:
            prefs.reject(state, rejection["reading_id"], quote=rejection["quote"], turn=intent["turn"])
        except prefs.StateError:
            failed.append({"tool": "reject_reading", "reason": "reading_not_active"})
    return failed


def critique(intent: dict[str, Any], view: dict[str, Any], note: dict[str, Any], scales: dict[str, Any]) -> str | None:
    """"이것보다 조금 더 여유 있게": the ordinal values just past the base product replace that axis' reading.
    Returns a rejection reason, or None when applied."""
    axis = note["axis"]
    base = questions.v3_score(view, axis)
    if base is None:
        return "no_base_score"
    table = questions.value_scores(axis, questions.v3_group(view, axis), scales)
    target, values = questions.relative_values(axis, base, note["direction"], note["step"], table)
    comparison = note.get('group_comparison')
    if not values and comparison and axis=='Tone' and table:
        # Tone has actual L* values within each label, so a darker Dark item can still exist.
        values = [min(table,key=lambda value:abs(table[value]-target))]
    if not values:
        return "no_move"
    try:
        item_id = prefs.correct(_state(intent), target_id=view["target_id"], axis=axis, values=values, quote=note.get("quote") or "",
                      evidence=[f"product:{pid}" for pid in (intent.get("refinement") or {}).get("product_ids", [view["product_id"]])], scope={}, turn=intent["turn"])
    except prefs.StateError:
        return "no_move"
    if comparison:
        prefs.find(_state(intent),item_id)[1]['relative'] = dict(comparison)
    return None


# --- picks ---------------------------------------------------------------------------------------------------------

def note_feedback(intent: dict[str, Any], cards: list[dict[str, Any]], fresh: list[dict[str, Any]], all_bad: bool,
                  disliked: list[str], liked: dict[str, list[str]]) -> None:
    """A submitted recommendation screen. Picks are observations; nothing a picked product has becomes a
    preference by being picked. Values that two or more picks of one item share (and that not every shown card
    has) become hypotheses the reason chips can ask about. "별로" hides that product only."""
    state, turn, sc = _state(intent), intent["turn"], scope(intent)
    intent.pop("study_reason", None)
    if all_bad:
        prefs.observe(state, "other_direction", shown_ids=[c["product_id"] for c in cards], turn=turn)
    if disliked:
        prefs.observe(state, "dislike", product_ids=disliked, turn=turn)
        intent["hidden"] = list(dict.fromkeys(intent["hidden"] + disliked))
    by_id = {c["candidate_id"]: c for c in cards}
    for target_id in dict.fromkeys(c["target_id"] for c in fresh):
        picks = [c for c in fresh if c["target_id"] == target_id]
        shown = [c for c in cards if c["target_id"] == target_id]
        obs = prefs.observe(state, "selection", target_id=target_id, product_ids=[c["product_id"] for c in picks],
                            shown_ids=[c["product_id"] for c in shown], turn=turn)
        for candidate_id, axes in sorted(liked.items()):  # "이 상품의 이 점이 좋았어요": that axis of that card only
            card = by_id.get(candidate_id)
            for axis in axes if card and card["target_id"] == target_id else []:
                if card["facts"].get(axis) and axis not in NON_HYPOTHESIS_AXES:
                    _say_pi(state, target_id, axis, list(card["facts"][axis]), "prefer", "", [obs], {}, False, False, turn)
        if len(picks) < 2 or all_bad:
            continue
        fixed = prefs.fixed_axes(state, target_id, sc)
        ids = []
        for axis in sorted(set().union(*[set(c["facts"]) for c in picks]) - set(NON_HYPOTHESIS_AXES) - fixed):
            shared = set.intersection(*[set(c["facts"].get(axis) or []) for c in picks])
            shared -= set.intersection(*[set(c["facts"].get(axis) or []) for c in shown])  # no contrast, no reason
            if not shared:
                continue
            values = sorted(shared)
            item_id = prefs.suppose(state, target_id=target_id, axis=axis, values=values, source="common_pi",
                                    evidence=[obs], scope={}, turn=turn)  # a pick reading holds for the whole request
            item_id = item_id or next((h["id"] for h in prefs.active(state, "hypotheses", target_id, sc, kind="pi")
                                       if h["axis"] == axis and h["values"] == values and h["target_id"] == target_id), None)
            if item_id:
                ids.append(item_id)
        if ids:
            intent["study_reason"] = {"target_id": target_id, "ids": ids, "products": [c["product_id"] for c in picks]}


# --- screen --------------------------------------------------------------------------------------------------------

def pool(intent: dict[str, Any], products: list[dict[str, Any]], target_id: str) -> list[dict[str, Any]]:
    """Products of the request's item that can be shown at all (photo, gender, not hidden)."""
    gender, hidden = intent.get("gender"), set(intent["hidden"])
    return [p for p in products if p["target_id"] == target_id and p["image_id"] and p["product_id"] not in hidden
            and (not gender or p.get("gender") in (gender, "unisex"))]


def eligible(intent: dict[str, Any], products: list[dict[str, Any]], target_id: str,
             visual: Callable[..., str] | None = None) -> list[dict[str, Any]]:
    return [p for p in grid_plan.passes_required(pool(intent, products, target_id), _state(intent), target_id, scope(intent), visual)
            if dialogue.catalog_allowed(intent, p) and dialogue.relative_allowed(intent, p)]


def plan(intent: dict[str, Any], products: list[dict[str, Any]], turn: int, seed: str,
         hooks: dict[str, Any] | None = None) -> dict[str, Any]:
    """This turn's recommendation screen from the evidence state. hooks (L1/L2 shared): visual, within, similar."""
    hooks = hooks or {}
    state, sc = _state(intent), scope(intent)
    targets = intent["targets"]
    size = grid_plan.grid_size()  # Earlier picks live in the tray/comparison, not a new recommendation screen.
    quotas = {t["target_id"]: size // len(targets) for t in targets}
    for t in targets[:size % len(targets)]:
        quotas[t["target_id"]] += 1
    anchor = intent.get("anchor")
    cards: list[dict[str, Any]] = []
    exposures: dict[str, list[dict[str, str]]] = {}
    pool_sizes: dict[str, int] = {}
    logged = []
    continuation_queues = {}
    for target in targets:
        tid = target["target_id"]
        members = (anchor.get("group") or [anchor]) if anchor and anchor["target_id"] == tid else []
        member_ids = {m["product_id"] for m in members}
        passing = [p for p in eligible(intent, products, tid, hooks.get("visual"))
                   if p["product_id"] not in member_ids]
        pool_sizes[tid] = len(passing)
        if not passing or quotas[tid] <= 0:
            continue
        candidates = grid_plan.fresh_products(passing, intent)
        reference = dict(members[0]) if members else None
        similar = hooks.get("similar") or (lambda p, _ref: max(grid_plan.pi_overlap(p, m) for m in members))
        result = grid_plan.plan_from_state(candidates, state, tid, sc, seed=f"{seed}:{tid}", turn=turn, size=quotas[tid],
                                           spread_style=wants_variety(intent),
                                           requirement_priority=lambda p: dialogue.requirement_priority(intent, p),
                                           different_from=intent.get("previous_grid_facts", []) if intent.get("explore_direction") else None,
                                           focus_axes=[c["axis"] for c in intent.get("turn_changes", []) if c.get("axis")],
                                           explore_hypotheses=not intent.get('browse_more') and not dialogue.results_first(intent), visual=hooks.get("visual"), affinity=None if hooks.get("reference") else dialogue.affinity(intent, products, tid), within=hooks.get("within"),
                                           reference=reference, similar=similar if reference else None)
        continuation_queues[tid] = result['continuation_ids']
        tested = prefs.find(state, result["hypothesis"])[1] if result["hypothesis"] else None
        exposures[tid] = [{"axis": tested["axis"], "value": v} for v in tested["values"]] if tested else []
        for card in result["cards"]:
            judged = card.pop("judged")
            cards.append(card)
            logged.append({"product_id": card["product_id"], "slot": card["slot"],
                           **{f"{bucket.split('_')[0]}_{verdict}": len(ids) for bucket, verdicts in judged.items()
                              for verdict, ids in verdicts.items() if ids}})
        _log(intent, "study_plan", target_id=tid, pool=len(passing), dropped=result["dropped"],
             hypothesis=result["hypothesis"], similar=sorted(member_ids), cards=logged[-len(result["cards"]):])
    return {"status": "results" if cards else "no_results", "cards": cards, "exposures": exposures,
            "pool_sizes": pool_sizes, "shortage": len(cards) < grid_plan.grid_size(),
            "continuation_queues": continuation_queues}


VARIETY_WORDS = re.compile(r"다양|여러\s*(?:가지|스타일|느낌|종류)|이것저것|아무거나|잘\s*모르|골고루")


def wants_variety(intent: dict[str, Any]) -> bool:
    """"다양하게 보여줘", "아무거나", "잘 모르겠어", or an explore request: styles may differ across the cards."""
    return bool(intent.get("explore_direction") or VARIETY_WORDS.search(intent.get("turn_text") or ""))


def search_key(intent: dict[str, Any]) -> str:
    """Silent panel edits invalidate the queue; viewing/saving products does not express a preference."""
    data = {k: intent.get(k) for k in ('situations', 'targets', 'gender', 'hidden')}
    state = intent.get('preferences') or {}
    data['preferences'] = {k: state.get(k) for k in ('required_constraints', 'confirmed_preferences', 'hypotheses')}
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def remember_search(intent: dict[str, Any], plan: dict[str, Any]) -> None:
    intent['browse_search'] = {'key': search_key(intent), 'queues': plan.get('continuation_queues', {})}


def continue_search(intent: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any] | None:
    saved = intent.get('browse_search')
    if not saved or saved.get('key') != search_key(intent):
        return None
    targets, size = intent['targets'], grid_plan.grid_size()
    fresh = {p['product_id']: p for p in grid_plan.fresh_products(products, intent)}
    cards, pools = [], {}
    for n, target in enumerate(targets):
        tid = target['target_id']
        pool = [fresh[pid] for pid in saved['queues'].get(tid, []) if pid in fresh and fresh[pid]['target_id'] == tid]
        pools[tid] = len(pool)
        quota = size // len(targets) + (n < size % len(targets))
        cards.extend(dict(p, slot='main') for p in pool[:quota])
    return {'status': 'results' if cards else 'no_results', 'cards': cards, 'exposures': {},
            'pool_sizes': pools, 'shortage': len(cards) < size}


def why(intent: dict[str, Any], card: dict[str, Any], similar: bool) -> str | None:
    """Short evidence-aware explanation: one stated/confirmed preference and one tentative interpretation."""
    state, tid, sc = _state(intent), card["target_id"], scope(intent)
    facts = card.get("facts") or {}
    def hit(item):
        if item.get("kind") != "pi" or item.get("polarity") != "prefer":
            return None
        return next((v for v in item["values"] if v in (facts.get(item["axis"]) or [])), None)
    stated = []
    items = [p for b in SETTLED for p in prefs.active(state, b, tid, sc)]
    for item in sorted(items, key=lambda p: -p["turn"]):
        value = hit(item)
        if value:
            answered = any(ref.startswith(("obs-", "hyp-")) for ref in item["evidence_refs"])
            relative = any(ref.startswith("product:") for ref in item["evidence_refs"])
            label = value_label(item['axis'], value)
            from_panel = any(ref.startswith('panel:') for ref in item['evidence_refs'])
            stated.append(f"고르신 {label}" if from_panel else f"원하신 {label}" if relative else f"{'고르신' if answered else '말씀하신'} {label}")
    tentative = []
    moods = prefs.active(state, "confirmed_preferences", tid, sc, kind="feeling")
    latest_mood_turn = max((m["turn"] for m in moods), default=0)
    for hyp in sorted(prefs.active(state, "hypotheses", tid, sc, kind="pi"), key=lambda h: -h["turn"]):
        if hyp["turn"] < latest_mood_turn:
            continue
        value = hit(hyp)
        if not value:
            continue
        feeling = prefs.find(state, hyp["fea_ref"])[1] if hyp.get("fea_ref") else None
        quote = feeling.get("quote") if feeling else hyp.get("quote")
        allowed = dialogue.reading_axes(intent, quote or '')
        if allowed is not None and hyp['axis'] not in allowed:
            continue
        # Name an attribute this card actually has, without asserting the user confirmed the hypothesis.
        label = value_label(hyp['axis'], value)
        noun = {'Color':'색감','Style':'디자인','Texture':'표면감','Fabric':'소재','Detail':'디테일'}.get(hyp['axis'])
        tentative.append(label + (' ' + noun if noun and noun not in label else ''))
    parts = stated[:1] + tentative[:1]
    if not tentative and len(stated) > 1:
        parts += stated[1:2]
    return " / ".join(dict.fromkeys(parts)) or None


# --- question ------------------------------------------------------------------------------------------------------

def candidates(intent: dict[str, Any], products: list[dict[str, Any]],
               visual: Callable[..., str] | None = None) -> list[dict[str, Any]]:
    """Questions that could be asked now, in the default order, without the ones already asked in this request."""
    state, sc = _state(intent), scope(intent)
    asked = set(intent.get("study_asked", []))
    proactive = sum(1 for cid in asked if cid.split(":", 1)[0] in OPEN_KINDS)
    reason = intent.get("study_reason") or {}
    out = []
    for target in intent["targets"]:
        tid = target["target_id"]
        found = questions.study_candidates(state, eligible(intent, products, tid, visual), tid, sc,
                                           reason_ids=reason.get("ids", []) if reason.get("target_id") == tid else ())
        checked_feelings = set()
        for hyp in state["hypotheses"]:
            if hyp.get("fea_ref") and f"check:{tid}:{hyp['id']}" in asked:
                checked_feelings.add(hyp["fea_ref"])
        for candidate in found:
            hyp = prefs.find(state, candidate["hypothesis_id"])[1] if candidate.get("hypothesis_id") else None
            if candidate["id"] in asked or (hyp and hyp.get("fea_ref") in checked_feelings):
                continue
            out.append(candidate)
    if proactive >= questions.PROACTIVE_LIMIT or intent.get("show_hint"):
        out = [c for c in out if c["kind"] not in OPEN_KINDS]  # "그냥 보여 주세요", or enough open questions already
    if intent.get("all_bad"):  # "다른 방향": an open axis first, so the next screen can move somewhere new
        out.sort(key=lambda c: c["kind"] not in OPEN_KINDS)
    return out


def option_view(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the model sees of the candidates: id, kind, axes and allowed modes (no state internals)."""
    return [{"id": c["id"], "kind": c["kind"], "axis": c["axes"][0] if len(c["axes"]) == 1 else None, "axes": list(c["axes"]),
             "allowed": list(c["modes"])} for c in found]


def default_mode(intent: dict[str, Any], candidate: dict[str, Any]) -> str:
    modes = candidate["modes"]
    if "text_options" in modes and (intent.get("mode_hint") == "text" or candidate["axes"][0] in questions.NAME_AXES):
        return "text_options"  # the user asked for words, or the name already shows the look (colour)
    if candidate['kind'] in ('check', 'reason') and 'text_options' in modes:
        return 'text_options'  # a proposed named interpretation is confirmed in words, not another image grid
    return modes[0]


def _image(view: dict[str, Any]) -> dict[str, Any]:
    return {"product_id": view["product_id"], "image_id": view["image_id"], "image_version": view["image_version"]}


def build_question(intent: dict[str, Any], candidate: dict[str, Any], mode: str, views: dict[str, dict[str, Any]],
                   labels: dict[str, str]) -> dict[str, Any] | None:
    """The question in the shape the chat screens already render (reason_chips / text_options / photo_chips /
    explain_images). views: product_id -> product view of the candidate's target."""
    state = _state(intent)
    kind, axes = candidate["kind"], candidate["axes"]
    options, strengths, term = [], [], None
    if kind == "reason":
        for hyp_id in candidate["values"]:
            hyp = prefs.find(state, hyp_id)[1]
            name = ", ".join(value_label(hyp["axis"], v) for v in hyp["values"])
            options.append({"id": f"o{len(options)}", "label": questions.axis_value_label(labels.get(hyp["axis"], hyp["axis"]), name),
                            "value": hyp_id, "axis": hyp["axis"]})
        prompt, strengths = "고르신 옷들의 공통점이에요. 어떤 게 좋았어요?", list(questions.REASON_STRENGTHS)
    else:
        for value in candidate["values"]:
            if kind == "combo":
                a, b = value.split("|")
                label = f"{value_label(axes[0], a)} · {value_label(axes[1], b)}"
            else:
                label = value_label(axes[0], value)
            option = {"id": f"o{len(options)}", "label": label, "value": value}
            if mode != "text_options":
                view = views.get(candidate["image_options"].get(value) or "")
                if view is None:
                    return None  # every photo option needs its real product
                option |= _image(view)
            options.append(option)
        name = labels.get(axes[0], axes[0])
        hyp = prefs.find(state, candidate["hypothesis_id"])[1] if candidate.get("hypothesis_id") else None
        feeling = prefs.find(state, hyp["fea_ref"])[1] if hyp and hyp.get("fea_ref") else None
        if kind == "combo":
            prompt = "이 중에서는 어느 쪽이 더 끌려요? 여러 개 골라도 돼요."
        elif feeling and feeling.get("quote"):
            term = feeling["quote"]
            prompt = f"‘{term}’라는 느낌을 {name}에서는 어느 쪽으로 볼까요? 여러 개 골라도 돼요."
        elif mode == "photo_chips":
            prompt = f"{name}{questions.josa(name)} 어떤 쪽이 좋으세요? 사진을 보고 마음에 드는 걸 모두 골라 주세요."
        else:
            prompt = f"{name}{questions.josa(name)} 어떤 쪽이 좋으세요? 여러 개 골라도 돼요."
    if len(options) < 2:
        return None
    return {"question_id": f"q{intent['turn']}-{candidate['id']}", "mode": mode, "kind": kind,
            "target_id": candidate["target_id"], "axis": axes[0] if len(axes) == 1 and kind != "reason" else None,
            "layout": None, "prompt": prompt, "multi": True, "options": options, "allow": ["unsure", "skip"],
            "strengths": strengths, "switch_to": [m for m in candidate["modes"] if m != mode], "term": term,
            "study": {k: candidate[k] for k in ("id", "kind", "target_id", "axes", "hypothesis_id", "values", "modes",
                                                "image_options")}}


def rephrase_unknown(intent: dict[str, Any], products: list[dict[str, Any]], labels: dict[str, str],
                     visual: Callable[..., str] | None = None) -> dict[str, Any] | None:
    """A user-requested clarification of the SAME axis, without confirming/skipping a preference or consuming
    fresh recommendation cards. Rebuild photos from currently eligible real products, not old image mappings.
    User-requested clarification is an exception to automatic question pacing, not a new proactive question.
    """
    previous = intent.pop('study_requeue', None)
    if not previous or not previous.get('study') or not previous.get('axis'):
        return None
    candidate = dict(previous['study'])
    axis, tid = previous['axis'], previous['target_id']
    state, sc = _state(intent), scope(intent)
    if axis in prefs.fixed_axes(state, tid, sc):
        return None  # a mixed text reply also settled this axis; do not ask it again
    if candidate.get('hypothesis_id'):
        found = prefs.find(state, candidate['hypothesis_id'])
        if not found or found[1]['status'] != 'active':
            return None
    pool = eligible(intent, products, tid, visual)
    modes, images = questions._modes(axis, candidate['values'], pool)
    if not pool or len(candidate['values']) < 2:
        return None
    candidate |= {'modes': modes, 'image_options': images}
    mode = 'photo_chips' if 'photo_chips' in modes else 'text_options'
    question = build_question(intent, candidate, mode, {p['product_id']: p for p in pool}, labels)
    if question is None:
        return None
    explanation = {'Fit': '핏은 옷이 몸에 맞는 여유 정도예요.', 'Length': '기장은 옷의 길이예요.',
                   'Tone': '톤은 색의 밝고 어두운 정도예요.', 'Type': '종류는 옷의 형태를 뜻해요.',
                   'Fabric': '소재는 옷을 만든 재료예요.'}.get(axis, '')
    if mode == 'photo_chips':
        prompt = explanation + ' 용어 대신 사진으로 볼게요. 마음에 드는 쪽을 골라 주세요.'
    else:
        prompt = explanation + ' 사진만으로 구분하기 어려워 상품 표기를 기준으로 볼게요. 선택하거나 건너뛰어도 돼요.'
    question['prompt'] = prompt.strip()
    intent['study_term_seq'] = intent.get('study_term_seq', 0) + 1
    question['question_id'] += f"-term{intent['study_term_seq']}"
    _log(intent, 'question_rephrased', previous_question_id=previous['question_id'],
         question_id=question['question_id'], axis=axis, mode=mode)
    _log(intent, 'ask', question_id=question['question_id'], mode=mode,
         candidate={k: candidate[k] for k in ('id', 'kind', 'target_id', 'axes', 'hypothesis_id')},
         decision={'decided_by': 'rule', 'reason': 'term_unknown'})
    return question


def plan_question(intent: dict[str, Any], products: list[dict[str, Any]], labels: dict[str, str],
                  preset: dict[str, Any] | None = None, visual: Callable[..., str] | None = None,
                  *, focus_current: bool = False) -> dict[str, Any] | None:
    """At most one question for this screen. The model's pick (preset, from the turn's single call) is used only
    when it names an offered candidate and one of its modes; without a pick the default order decides."""
    pace = questions.study_pace(intent.get("study_turns", []))
    found = candidates(intent, products, visual)
    if focus_current:
        # Results answer a correction first. Only its unresolved interpretation may prompt a follow-up.
        text=(intent.get('chat_in') or {}).get('text','')
        state=_state(intent)
        def current(candidate):
            pair=prefs.find(state,candidate.get('hypothesis_id')) if candidate.get('hypothesis_id') else None
            item=pair[1] if pair else {}
            source=prefs.find(state,item.get('fea_ref')) if item.get('fea_ref') else None
            quote=item.get('quote') or (source[1].get('quote') if source else '')
            return bool(quote and quote in text and item.get('turn')==intent['turn'])
        found=[c for c in found if current(c)]
    ranking = [{"id": c["id"], "kind": c["kind"]} for c in found[:5]]
    decision: dict[str, Any] = {"decided_by": "rule", "allowed": [c["id"] for c in found[:5]]}
    picked = None
    if preset is not None and preset.get("candidate_id") is None:
        decision |= {"decided_by": "llm", "reason": "llm_no_question"}
    elif not pace["ask"] or not found:
        decision |= {"reason": "paced" if found else "no_candidate"}
    else:
        picked = questions.study_choose(found, preset, pace, with_cards=True) if preset else None
        if picked is not None:
            decision |= {"decided_by": "llm", "reason": str(preset.get("reason") or "")[:200]}
        else:
            picked = found[0] | {"mode": default_mode(intent, found[0])}
            decision |= {"reason": "default_order" if preset is None else "default_order;rejected_llm"}
    question = None
    if picked is not None:
        views = {p["product_id"]: p for p in products if p["target_id"] == picked["target_id"]}
        question = build_question(intent, picked, picked["mode"], views, labels)
        wording = (preset or {}).get("prompt")
        if (question and decision["decided_by"] == "llm" and isinstance(wording, str) and wording.strip()
                and len(wording) <= questions.PROMPT_LIMIT and not question.get("term")):
            question["prompt"] = wording.strip()
    if question is None:
        _log(intent, "no_question", decision=decision, ranking=ranking)
        return None
    intent["study_asked"] = (intent.get("study_asked", []) + [picked["id"]])[-200:]
    intent.setdefault("asked", []).append({"target_id": picked["target_id"], "axis": question["axis"], "turn": intent["turn"],
                                           "kind": picked["kind"]})
    _log(intent, "ask", candidate={k: picked[k] for k in ("id", "kind", "target_id", "axes", "hypothesis_id")},
         decision=decision | {"candidate_id": picked["id"], "mode": picked["mode"]}, ranking=ranking,
         question_id=question["question_id"], positions=[o["id"] for o in question["options"]])
    return question


def answer(intent: dict[str, Any], question: dict[str, Any], reply: dict[str, Any], products: list[dict[str, Any]],
           labels: dict[str, str]) -> bool:
    """Apply an answer to the open question. Returns whether the state changed (a new screen is due)."""
    if question.get('kind')=='degree':
        from . import degree
        changed=degree.answer(intent,question,reply)
        questions.log(intent,{'event':'answer','turn':intent['turn'],'question_id':question['question_id'],
                             'mode':question['mode'],'kind':'degree','choice':reply.get('choice'),'changed':[changed] if changed else []})
        return changed
    candidate = question["study"]
    if reply["choice"] == "switch":
        views = {p["product_id"]: p for p in products if p["target_id"] == candidate["target_id"]}
        rebuilt = build_question(intent, candidate, reply["switch_to"], views, labels)
        if rebuilt:
            intent["ask"] = rebuilt | {"question_id": question["question_id"]}
            _log(intent, "switch", question_id=question["question_id"], mode=reply["switch_to"])
        return False
    chosen = [o for o in question["options"] if o["id"] in (reply.get("option_ids") or [])]
    strengths = {o["value"]: (reply.get("strengths") or {}).get(o["id"], "more") for o in chosen}
    changed = questions.study_answer(
        _state(intent), candidate, {"choice": "options" if reply["choice"] == "options" else "skip",
                                    "values": [o["value"] for o in chosen], "strengths": strengths,
                                    "quote": ", ".join(o["label"] for o in chosen)},
        scope={}, turn=intent["turn"])  # an answer holds for the whole request, not only the situation it was asked in
    _log(intent, "answer", question_id=question["question_id"], mode=question["mode"], kind=candidate["kind"],
         choice=reply["choice"], changed=changed)
    intent["ask"] = None
    return bool(changed)


def note_screen(intent: dict[str, Any], cards: int) -> None:
    """Pace record: one line per published screen (questions.study_pace reads the last one)."""
    turns = intent.get("study_turns", []) + [{"question": bool(intent.get("ask")), "cards": cards}]
    intent["study_turns"] = turns[-20:]
