"""LUMI natural replies (2026-12-11, final LUMI only).

After a recommendation turn, one model call writes the sentence above the shown products in a stylist's voice, about
the clothes actually shown and what the user just said (or answers a question such as "내 취향이 뭔 것 같아?").
Code checks the text before it is shown: every colour/fit/style word it uses must appear in the shown products'
facts, the shortlist or the user's own words, and no system wording may appear. A failed check keeps the template
reply. The study conditions keep their template replies (LUMI_NATURAL_REPLY is off unless set to "on").
"""
from __future__ import annotations

import os
import re
from typing import Any

from .labels import value_label

INSTRUCTIONS = """You are LUMI, a warm Korean fashion stylist inside a shopping chat. Write the short reply that sits
right above the products just recommended.
Rules:
- Korean 해요체, 1-2 short natural sentences, at most 110 Korean characters in total. No lists, no emoji, no quotes.
- Talk about the clothes: what the shown products have in common, or one product that stands out, tied to what the
  user just asked for. Refer to a product by its brand or a short description, never by number or ID.
- Mention only colours, fits, lengths, materials, patterns and styles that appear in `products[].facts`,
  `shortlist[].facts` or `user_said`. Never invent details that are not in those facts.
- `unverified_requirements` are requests, not product facts. Do not claim the products meet those needs or
  reassure the user about them. Describe another supported detail instead; no disclaimer is needed.
- If `user_said` is a question (about their taste, a comparison, a recommendation), answer it first in one sentence
  using `shortlist` and `products`, then say one thing about the new picks.
- Do not ask the user anything; end with a statement (a separate card asks when needed).
- Never talk about the system, data, matching, attributes, interpretation, estimation, verification or models.
  Do not start with "말씀하신" or "요청하신". Sound like a person, not a report.
Return JSON: {"message": string}."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["message"],
          "properties": {"message": {"type": "string", "maxLength": 220}}}

FACT_AXES = ("Type", "Style", "Color", "Tone", "Fit", "Length", "Fabric", "Texture", "Pattern", "Detail", "Weight")
BANNED = re.compile(r"\bPI\b|속성|추정|반영|등록|해석|확인하지\s*못|데이터|시스템|알고리즘|모델|매칭|일치|후보\s*\d|\d+\s*번째|ID")
MAX_CHARS = 140


def enabled() -> bool:
    return (os.environ.get("LUMI_NATURAL_REPLY", "off").strip().casefold() == "on"
            or os.environ.get("LUMI_APP", "off").strip().casefold() == "on")  # the final LUMI app writes them too


REWRITE = ("Your previous reply was not usable: it named a colour, fit, material or style that is not in the facts, "
           "asked a question, or sounded like a system. Write it again, simpler, using only words from the facts.")


def app() -> bool:
    return os.environ.get("LUMI_APP", "off").strip().casefold() == "on"


def fallback(user: dict[str, Any] | None) -> str:
    """A plain stylist line that claims nothing about the products, for when no checked sentence could be written."""
    if (user or {}).get("all_bad"):
        return "이번엔 분위기를 바꿔서 다시 골라봤어요."
    if (user or {}).get("similar"):
        return "고른 옷과 비슷한 느낌으로 더 찾아봤어요."
    return "말해 준 내용에 맞춰 골라봤어요. 마음에 드는 옷이 있으면 담아 주세요."


def _facts(view: dict[str, Any] | None) -> dict[str, list[str]]:
    facts = (view or {}).get("facts") or {}
    return {a: [value_label(a, v) for v in facts.get(a) or []] for a in FACT_AXES if facts.get(a)}


def _what_user_did(user: dict[str, Any] | None) -> str:
    if not user:
        return ""
    if user.get("text"):
        return str(user["text"])[:400]
    if user.get("similar"):
        return f"고른 {len(user['similar'])}벌과 비슷한 옷을 보여 달라고 했어요"
    if user.get("all_bad"):
        return "이번 옷들은 별로라서 다른 스타일을 보고 싶어 했어요"
    if user.get("picks"):
        return f"{len(user['picks'])}벌을 담고 더 보고 싶어 했어요"
    if user.get("answer"):
        return f"질문에 '{user['answer']}'라고 답했어요"
    return "같은 방향으로 더 보고 싶어 했어요"


def latest_cards_entry(intent: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The newest LUMI entry with cards, and the user's entry just before it."""
    chat = intent.get("chat") or []
    for i in range(len(chat) - 1, -1, -1):
        entry = chat[i]
        if entry.get("role") == "lumi" and entry.get("cards") and entry.get("kind") != "compare":
            user = next((chat[j] for j in range(i - 1, -1, -1) if chat[j].get("role") == "user"), None)
            return entry, user
    return None, None


def payload(intent: dict[str, Any], entry: dict[str, Any], user: dict[str, Any] | None,
            views: dict[tuple[str, str], dict[str, Any]], titles: dict[str, tuple[str, str | None]],
            preferences: list[str]) -> dict[str, Any]:
    def product(product_id: str, target_id: str) -> dict[str, Any]:
        title, brand = titles.get(product_id, ("", None))
        return {"brand": brand, "title": title[:80], "facts": _facts(views.get((product_id, target_id)))}
    shortlist = [product(s["product_id"], s["target_id"]) for s in (intent.get("shortlist") or [])[-6:]]
    from .dialogue import active_requirements
    unverified = [{k:r.get(k) for k in ('summary','quote','terms')}
                  for r in active_requirements(intent) if r.get('verification')=='physical']
    return {"user_said": _what_user_did(user), "preferences": preferences[:12],
            "products": [product(c["product_id"], c["target_id"]) for c in entry["cards"]],
            "shortlist": shortlist, "unverified_requirements": unverified}


def vocabulary(registry: Any) -> set[str]:
    """Every Korean value label of the dictionary: the words a reply could wrongly claim."""
    pi = registry.describe()["product_information"]
    words = set()
    for axis in FACT_AXES:
        for value in (pi.get(axis) or {}).get("values", []):
            label = value_label(axis, value)
            if len(label) >= 2:
                words.add(label)
    return words


def check(message: Any, data: dict[str, Any], words: set[str]) -> str | None:
    """The shown text, or None when it says something the products and the user's words do not support."""
    if not isinstance(message, str):
        return None
    text = re.sub(r"\s+", " ", message).strip().strip('"“”')
    if not text or len(text) > MAX_CHARS or BANNED.search(text) or not re.search(r"[가-힣]", text):
        return None
    if re.match(r"(말씀하신|요청하신)", text):
        return None
    # LUMI asks at most one thing per answer, and that is the question card under the clothes
    kept = [t for t in re.split(r"(?<=[.!?])\s+", text) if t and not t.rstrip().endswith("?")]
    text = " ".join(kept).strip()
    if not text:
        return None
    for requirement in data.get('unverified_requirements', []):
        terms = [requirement.get('summary') or '', *(requirement.get('terms') or [])]
        if any(len(term.strip()) >= 2 and term.strip().casefold() in text.casefold() for term in terms):
            return None  # an unverified physical request must not become product reassurance
    allowed = " ".join([data.get("user_said", ""), *data.get("preferences", [])]
                       + [v for p in data.get("products", []) + data.get("shortlist", [])
                          for vals in p["facts"].values() for v in vals]
                       + [p.get("brand") or "" for p in data.get("products", []) + data.get("shortlist", [])])
    for word in words:
        if word in text and word not in allowed:
            return None  # a colour, fit or style no shown product (or the user) has
    if not named_ok(text, data.get("products", []) + data.get("shortlist", []), words):
        return None
    return text


def named_ok(text: str, products: list[dict[str, Any]], words: set[str]) -> bool:
    """A product named by its brand may only be given its own facts: "르바의 차콜 코트" fails when that 르바 coat
    is cream, even if another shown product is charcoal. The claim runs from the brand to the next brand, comma or
    sentence end."""
    own: dict[str, str] = {}
    for p in products:
        brand = (p.get("brand") or "").strip()
        if len(brand) >= 2:
            facts = " ".join(v for vals in (p.get("facts") or {}).values() for v in vals)
            own[brand] = " ".join(filter(None, [own.get(brand), facts, p.get("title") or ""]))
    if not own:
        return True
    hits = sorted((m.start(), m.end(), b) for b in own for m in re.finditer(re.escape(b), text))
    for i, (start, end, brand) in enumerate(hits):
        stop = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        cut = re.search(r"[.!?,]", text[end:stop])
        claim = text[end:end + cut.start()] if cut else text[end:stop]
        if any(w in claim and w not in own[brand] for w in words):
            return False
    return True
