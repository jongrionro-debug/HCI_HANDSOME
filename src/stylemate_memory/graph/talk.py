"""Final LUMI free talk (2026-12-11, LUMI_APP=on only).

A question such as "주말 카페와 어울리는 코디는 뭐야?" gets a stylist's answer without new cards. One model call
decides whether the words are talk or a change of what to look for ("search": the caller sends them as feedback).
On the opening screen the same call also reads the garment and gender when the user said them; plain words are
read by `scope()` without a model. Talk is kept beside the transcript (engine table lumi_talk), never in the intent,
so it changes no condition, panel or study record. The study conditions never reach this module.
"""
from __future__ import annotations

import os
import re
from typing import Any

from ..errors import StyleMateError
from . import reply as natural_reply
from . import when

GARMENTS = {
    "Outer": r"코트|재킷|자켓|패딩|점퍼|아우터|블레이저|무스탕|트렌치|야상|바람막이|플리스|후리스|베스트|조끼",
    "Top": r"니트|셔츠|블라우스|티셔츠|맨투맨|후드티|후디|스웨터|카디건|가디건|상의|탑|나시|슬리브리스",
    "Bottom": r"바지|팬츠|슬랙스|청바지|데님\s*팬츠|하의|쇼츠|반바지|조거|레깅스",
    "Skirt": r"스커트|치마",
}
WOMEN = re.compile(r"여성|여자(?!\s*친구)|우먼|여성용")
MEN = re.compile(r"남성|남자(?!\s*친구)|맨즈|남성용")
QUESTION = re.compile(r"\?|뭐야|뭘|뭐가|뭐\s*입|무엇|어때|어떨까|어떻게|어울리|추천해|알려\s*줘|무슨|궁금|왜|좋을까|할까|인가요|나요\b|까요\b|고민")

INSTRUCTIONS = """You are LUMI, a warm Korean fashion stylist chatting with a shopper. Read `user_said` with the
recent `conversation`.
Decide `route`:
- An explicit request to find/show/recommend garments takes priority over an advice-like phrase.
  "이 재킷이랑 어울리는 바지 찾아줘" is search, garment Bottom. The jacket is a reference, not the wanted item.
  "니트 재질로 보여줘" while browsing jackets is search, garment Outer: knit is the material here.
- Only tops, outerwear, bottoms and skirts can be searched. If they request an unsupported category such as a
  dress, use talk: briefly explain that it is not available, without claiming to have found it or changing scope.
- "talk": a question, a request for advice or 코디, small talk, or a question about their own taste. Answer it
  directly like a stylist friend would, in Korean 해요체, 1-3 short natural sentences (at most 150 Korean characters).
  When `shown` or `shortlist` products help, you may point to one by its brand and its listed facts only.
- "search": they want to see other or more clothes, or they changed what they want (colour, fit, length, material,
  pattern, style, price, a situation to dress for). Then `message` is "".
`suggest`: a short Korean phrase (at most 30 characters) that turns your advice into clothes to look at, for example
"부드러운 니트 카디건". Use the garment in `scope` when it is known. "" when nothing fits.
`garment` (one of Outer, Top, Bottom, Skirt): the category they NOW want to browse. When they explicitly switch
from coats to knits, return Top even if scope says Outer. A garment worn WITH the wanted item is only a reference
("청바지랑 입을 재킷" -> Outer); never switch to a reference or to a category they reject. When unchanged, null.
`gender` (women, men): only when scope lacks it and the user clearly said it; otherwise null.
Never talk about the system, data, models, matching, attributes or 'PI'. Do not start with "말씀하신" or
"요청하신". No lists, no emoji.
`when`: today in Korea and the dates/seasons the user's time words point to. Advice for a time ("다음주",
"3월") fits THAT season in Korea (warmth, layering, fabric weight); never quote weather numbers.
Return JSON: {"route": string, "message": string, "suggest": string, "garment": string|null, "gender": string|null}."""

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["route", "message", "suggest", "garment", "gender"],
    "properties": {
        "route": {"type": "string", "enum": ["talk", "search"]},
        "message": {"type": "string", "maxLength": 300},
        "suggest": {"type": "string", "maxLength": 60},
        "garment": {"type": ["string", "null"], "enum": ["Outer", "Top", "Bottom", "Skirt", None]},
        "gender": {"type": ["string", "null"], "enum": ["women", "men", None]},
    },
}
MAX_CHARS = 180
GARMENT_KO = {"Outer": "아우터", "Top": "상의", "Bottom": "하의", "Skirt": "스커트"}
GENDER_KO = {"women": "여성", "men": "남성"}


def enabled() -> bool:
    return os.environ.get("LUMI_APP", "off").strip().casefold() == "on"


def scope(text: str) -> dict[str, str | None]:
    """Garment and gender the words name plainly; two garments named ("청바지에 어울리는 니트") stay unknown."""
    found = [g for g, pattern in GARMENTS.items() if re.search(pattern, text)]
    gender = "women" if WOMEN.search(text) and not MEN.search(text) else "men" if MEN.search(text) and not WOMEN.search(text) else None
    return {"garment": found[0] if len(found) == 1 else None, "gender": gender}


def is_question(text: str) -> bool:
    return bool(QUESTION.search(text))


def direct_search(text: str) -> bool:
    """An explicit single-garment search needs no stylist/classifier model round trip."""
    return bool(scope(text)['garment']
                and re.search(r'추천\s*해|보여\s*(?:줘|주세요)|찾아\s*(?:줘|주세요)', text)
                and not re.search(r'코디|스타일링|신발|가방|설명|차이|비교|분석|이유|관리|세탁|수선|방법', text))


def check(message: Any) -> str | None:
    if not isinstance(message, str):
        return None
    text = re.sub(r"\s+", " ", message).strip().strip('"“”')
    if not text or len(text) > MAX_CHARS or natural_reply.BANNED.search(text) or not re.search(r"[가-힣]", text):
        return None
    if re.match(r"(말씀하신|요청하신)", text):
        return None
    return text


def _clean_suggest(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value).strip().strip('"“”.')
    return text if 2 <= len(text) <= 40 and re.search(r"[가-힣]", text) and not natural_reply.BANNED.search(text) else None


def _conversation(intent: dict[str, Any], talks: list[dict[str, Any]]) -> list[dict[str, str]]:
    lines = []
    for entry in (intent.get("chat") or [])[-8:]:
        if entry.get("role") == "user" and (entry.get("text") or entry.get("answer")):
            lines.append({"who": "user", "text": str(entry.get("text") or entry.get("answer"))[:300]})
    lines += [{"who": "user" if t["role"] == "user" else "lumi", "text": t["text"][:300]} for t in talks[-6:]]
    return lines[-10:]


def handle(service: Any, body: Any) -> dict[str, Any]:
    """POST /api/talk {request_id|null, text, garment?, gender?} → {route, message, suggest, garment, gender}."""
    if not enabled() or getattr(service, "_graph", None) is None:
        raise StyleMateError("invalid_input")
    if (not isinstance(body, dict) or set(body) - {"request_id", "text", "garment", "gender", "history"}
            or not isinstance(body.get("text"), str) or not body["text"].strip() or len(body["text"]) > 1000):
        raise StyleMateError("invalid_input")
    request_id = body.get("request_id")
    if request_id is not None and not isinstance(request_id, str):
        raise StyleMateError("invalid_input")
    text = body["text"].strip()
    history = body.get("history") or []
    if (not isinstance(history, list) or len(history) > 8
            or not all(isinstance(h, dict) and h.get("who") in ("user", "lumi") and isinstance(h.get("text"), str) for h in history)):
        raise StyleMateError("invalid_input")
    known = {"garment": body.get("garment") if body.get("garment") in GARMENT_KO else None,
             "gender": body.get("gender") if body.get("gender") in GENDER_KO else None}
    intent: dict[str, Any] = {}
    talks: list[dict[str, Any]] = []
    shown: list[dict[str, Any]] = []
    shortlist: list[dict[str, Any]] = []
    prefs: list[str] = []
    if request_id is not None:
        intent = service._graph.intent(request_id) or {}
        if not intent or intent.get("condition") not in (None, "L2"):
            raise StyleMateError("invalid_input")  # the final LUMI is the L2 core; B and L1 never talk
        targets = intent.get("targets") or []
        known["garment"] = known["garment"] or (targets[0].get("garment_type") if targets else None)
        known["gender"] = known["gender"] or intent.get("gender")
    plain = scope(text)
    if direct_search(text) and (request_id is None or plain['garment'] == known['garment']):
        # Cross-category wording needs the semantic classifier: "니트 재질로"
        # can describe a coat's texture rather than a switch to tops.
        return {"route": "search", "message": "", "suggest": "",
                "garment": plain['garment'] or known['garment'], "gender": known['gender'] or plain['gender']}
    if request_id is not None:
        talks = service._graph.talks(request_id)
        entry, _ = natural_reply.latest_cards_entry(intent)

        def gather() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
            from . import panel as understanding
            views = {(v["product_id"], v["target_id"]): v for v in service._graph_bridge.products_now()}

            def product(item: dict[str, Any]) -> dict[str, Any]:
                try:
                    record = service._catalog.get_record(item["product_id"])
                    meta = record.get("raw_metadata") or {}
                    title, brand = record["title"], meta.get("brand") or meta.get("brand_text")
                except Exception:
                    title, brand = "", None
                return {"brand": brand, "title": title[:80],
                        "facts": natural_reply._facts(views.get((item["product_id"], item["target_id"])))}
            try:
                labels = [i.get("chip_label") or i.get("label") for i in understanding.view(intent, service.registry)["items"]]
            except Exception:
                labels = []
            return ([product(c) for c in (entry or {}).get("cards") or []],
                    [product(s) for s in (intent.get("shortlist") or [])[-6:]], [p for p in labels if p])
        shown, shortlist, prefs = service._graph_bridge._db(gather)
    said_before = _conversation(intent, talks) if request_id is not None else [{"who": h["who"], "text": h["text"][:300]} for h in history]
    data = {"user_said": text[:600], "conversation": said_before,
            "scope": {"garment": GARMENT_KO.get(known["garment"] or ""), "gender": GENDER_KO.get(known["gender"] or "")},
            "preferences": prefs[:12], "shown": shown, "shortlist": shortlist, "when": when.view(text)}
    complete = getattr(service.gateway, 'complete_deterministic', service.gateway.complete)
    future = service._models.submit(complete, INSTRUCTIONS, data, SCHEMA)
    try:
        raw = future.result(timeout=90) or {}
    except Exception as exc:
        raise StyleMateError("provider_unavailable") from exc
    plain = scope(text)
    message = check(raw.get("message"))
    if message and (shown or shortlist) and not natural_reply.named_ok(
            message, shown + shortlist, natural_reply.vocabulary(service.registry)):
        message = None  # it gave a named product a colour or fit that product does not have
    requested = raw.get('garment')
    if requested not in GARMENTS or not re.search(GARMENTS[requested], text):
        requested = None  # a model cannot silently switch to an unmentioned category
    result = {"route": "search" if raw.get("route") == "search" else "talk",
              "message": message, "suggest": _clean_suggest(raw.get("suggest")),
              "garment": (requested if raw.get('route') == 'search' else None) or known["garment"] or plain["garment"],
              "gender": known["gender"] or plain["gender"] or (raw.get("gender") if raw.get("gender") in GENDER_KO else None)}
    if result["route"] == "talk" and not result["message"]:
        result["message"] = "좋은 질문이에요. 마음에 드는 옷을 몇 벌 보면서 같이 정해 볼까요?"
    if result["route"] == "talk" and request_id is not None:
        chat = intent.get("chat") or []
        service._graph.put_talk(request_id, chat[-1]["id"] if chat else None,
                                [("user", text, None), ("lumi", result["message"], result["suggest"])])
    return result


def interleave(chat: list[dict[str, Any]], talks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Talk bubbles after the entry they followed; talk whose entry was taken back (rewind) is not shown."""
    if not talks:
        return chat
    ids = {e.get("id") for e in chat}
    by_anchor: dict[str | None, list[dict[str, Any]]] = {}
    for t in talks:
        if t["after_id"] is None or t["after_id"] in ids:
            by_anchor.setdefault(t["after_id"], []).append(
                {"id": f"t-{t['seq']}", "role": t["role"], "kind": "talk", "text": t["text"],
                 **({"suggest": t["suggest"]} if t["suggest"] else {})})
    result = list(by_anchor.get(None, []))
    for entry in chat:
        result.append(entry)
        result.extend(by_anchor.get(entry.get("id"), []))
    return result
