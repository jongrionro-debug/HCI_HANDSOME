"""Vibe layer (proposed ADR 0027): a feeling words cannot pin down is learned from photos, never mapped to PI.

"간지나는", "멋있다" are usually a combination of attributes, or something no PI axis records (silhouette balance,
how the fabric falls, the photo's mood). FEA->PI hypotheses split such a feeling into values; this layer keeps it
whole in the SigLIP2 space of ADR 0026 and adds one vibe score next to the PI score:

    fit(d)  = tanh(zscore_over_pool(cos(v, d)) / 2)                 # text and image on one scale (no modality gap)
    vibe(v) = (k * fit(said) + n * fit(picked)) / (k + n) - gamma * max(0, fit(passed))

  said    the English visual description the agent gave for a feeling the user said (add_impression.en)
  picked  the centroid of the last 4 shortlist photos (ADR 0026), n = all photos picked in this request
  passed  the centroid of the cards shown when the user asked for another direction ([다른 방향으로 보기]).
          Only look-alikes of those cards lose (max(0, .)): the opposite of a passed centroid is not "another
          direction" but the catalog's odd outliers. Cards merely left unpicked next to a pick teach nothing: they are
          often close to what the user wants (2026-12-01 simulation, below).

The said feeling counts as k picks, so it leads the first screen and gives way as photos are picked
(k / (k + n): 100% -> 50% -> 25% ...). The planner adds WEIGHT * vibe in place of ADR 0026's picks term and
keeps near-copies (one shirt in another colour, cosine >= DUP_COS) from filling the converge slots.

2026-12-01 simulation (9,202 products, real SigLIP2 vectors, 60 hidden-look users who pick look-alikes or ask for
another direction; picture path only, no said feeling). Mean card percentile against the hidden look, screens 2-6:
  ADR 0026 0.770 | everything on (general MMR, passes from unpicked cards) 0.516 | near-copy spread + passes only on
  "다른 방향" 0.636 | near-copy spread, no passes 0.776 | neither 0.797
Learning from passed cards hurt even when limited to "다른 방향" (look-alikes of the shown cards include the way to
the hidden look), so gamma is 0 by default and STYLEMATE_VIBE_NEG turns it on for a pilot. The picture path alone
is level with ADR 0026; what the layer adds is the said feeling (not simulated: it needs the text tower), the panel
and the near-copy spread. The panel explains it with mood words and the
picked photos closest to it; the user can drop a said feeling or clear the whole feeling.

ADR 0025: the study conditions B / L1 / L2 keep the shared base unchanged, so the layer runs only without a
condition (the normal LUMI). STYLEMATE_VIBE=off turns it off there too (ADR 0026 behaviour). The request intent
keeps product IDs and the user's words only, never vectors. All numbers are pilot assumptions (가정).
"""

from __future__ import annotations

import os
from typing import Any

from . import intent as it

WEIGHT = 2.0          # lambda: the vibe score's weight next to the PI score (= ADR 0026 PICKS_IMAGE)
TEXT_K = 1.0          # a said feeling counts as one pick (Rocchio: the query weighs about one example)
NEG = 0.0             # gamma: passed photos' look-alikes lose this much; 0 by default (simulation), STYLEMATE_VIBE_NEG
Z = 2.0               # fit = tanh(z / 2)
DIVERSITY = 0.35      # share of the weight a near-copy of a card already chosen this turn loses
DUP_COS = 0.9         # "near-copy": cosine at or above this (same garment in another colour, 가정)
MMR_POOL = 80
RECENT = 4            # picked centroid = the last four shortlist photos (ADR 0026)
MAX_NEG, MAX_TEXTS = 12, 5
MOOD_MIN_PICKS, MOOD_MIN_Z, MOOD_TOP = 2, 0.4, 3
TOP_WHY = 8           # cards among the best this many by vibe say so in their reason line

# Mood words: a Korean label for the panel, an English prompt for the SigLIP2 text tower. Feelings and styles,
# not PI values; they explain the vibe and never filter or score.
MOODS = (
    ("minimal", "미니멀", "a minimal, clean and simple outfit"),
    ("street", "스트릿", "a streetwear outfit"),
    ("gorpcore", "고프코어", "a gorpcore outdoor technical outfit"),
    ("workwear", "워크웨어", "a rugged workwear utility outfit"),
    ("amekaji", "아메카지", "an american casual vintage workwear outfit"),
    ("vintage", "빈티지", "a vintage retro outfit"),
    ("classic", "클래식", "a classic tailored outfit"),
    ("dandy", "댄디", "a neat dandy smart casual outfit"),
    ("formal", "포멀", "a formal dressy outfit for the office"),
    ("casual", "캐주얼", "a relaxed casual everyday outfit"),
    ("sporty", "스포티", "a sporty athletic outfit"),
    ("techwear", "테크웨어", "a futuristic techwear outfit"),
    ("grunge", "그런지", "an edgy grunge outfit"),
    ("preppy", "프레피", "a preppy collegiate outfit"),
    ("y2k", "Y2K", "a trendy y2k early 2000s outfit"),
    ("normcore", "놈코어", "a plain understated normcore outfit"),
    ("feminine", "페미닌", "a feminine romantic outfit"),
    ("lovely", "러블리", "a cute lovely outfit"),
    ("chic", "시크", "a chic sleek outfit"),
    ("modern", "모던", "a modern contemporary designer outfit"),
    ("cozy", "포근한", "a cozy, warm and soft outfit"),
    ("breezy", "시원한", "a light breezy summer outfit"),
    ("bold", "화려한", "a bold eye-catching outfit with strong graphics"),
    ("calm", "차분한", "a calm muted understated outfit"),
    ("luxe", "고급스러운", "a luxurious premium high-end outfit"),
    ("neat", "단정한", "a neat tidy proper outfit"),
    ("effortless", "꾸안꾸", "an effortlessly stylish casual outfit"),
    ("cool", "멋스러운", "a cool, stylish, fashionable outfit"),
    ("military", "밀리터리", "a military style outfit"),
    ("artsy", "아티스틱", "an artistic, unique avant-garde outfit"),
)


def neg() -> float:
    try:
        return max(0.0, float(os.environ.get("STYLEMATE_VIBE_NEG", NEG)))
    except ValueError:
        return NEG


def prompt(english: str) -> str:
    return f"a photo of {english}"


def enabled(intent: dict[str, Any]) -> bool:
    if os.environ.get("STYLEMATE_VIBE", "on").strip().lower() in ("off", "0", "false", "no"):
        return False
    return it.condition(intent) is None  # ADR 0025: B / L1 / L2 keep the shared base unchanged


def _state(intent: dict[str, Any]) -> dict[str, Any]:
    state = intent.setdefault("vibe", {})
    state.setdefault("text", [])
    state.setdefault("neg", [])
    return state


# --- what the user said and did (product IDs and words only) --------------------------------------------------

def note_text(intent: dict[str, Any], target_id: str | None, english: Any, quote: str) -> bool:
    """A feeling the user said, with the agent's English visual description."""
    if not isinstance(english, str) or not english.strip():
        return False
    state = _state(intent)
    if any(t["quote"] == quote and t["target_id"] == target_id for t in state["text"]):
        return False
    serial = max((int(t["id"][1:]) for t in state["text"]), default=0) + 1
    state["text"] = (state["text"] + [{"id": f"t{serial}", "target_id": target_id, "quote": quote,
                                       "en": english.strip()[:120]}])[-MAX_TEXTS:]
    return True


def note_passes(intent: dict[str, Any], cards: list[dict[str, Any]], selected: set[str], all_bad: bool) -> None:
    """Every card shown when the user asked for another direction (unpicked neighbours of a pick teach nothing)."""
    passed = [c for c in cards if c.get("slot") != "kept"] if all_bad else []
    if passed:
        state = _state(intent)
        state["neg"] = (state["neg"] + [[c["target_id"], c["product_id"]] for c in passed])[-MAX_NEG:]


def drop_text(intent: dict[str, Any], text_id: str | None) -> None:
    state = _state(intent)
    state["text"] = [t for t in state["text"] if t["id"] != text_id]
    state.pop("summary", None)


def reset(intent: dict[str, Any]) -> None:
    """[느낌 지우기]: the said feelings and the passed photos go; the shortlist (the user's picks) stays."""
    intent["vibe"] = {"text": [], "neg": []}


def texts(intent: dict[str, Any], target_id: str) -> list[dict[str, Any]]:
    return [t for t in (intent.get("vibe") or {}).get("text", []) if t["target_id"] in (None, target_id)]


# --- ranking ----------------------------------------------------------------------------------------------------

def _fit(np: Any, matrix: Any, direction: Any) -> Any:
    raw = matrix @ direction
    return np.tanh((raw - raw.mean()) / (raw.std() + 1e-6) / Z)


def _text_vector(vision: Any, phrases: list[str]) -> Any | None:
    vectors = vision.text([prompt(p) for p in phrases]) if phrases else None
    if not vectors:
        return None
    mean = vision.np.mean(vectors, axis=0)
    norm = vision.np.linalg.norm(mean)
    return mean / norm if norm else None


def blend(vision: Any, pool: list[dict[str, Any]], english: list[str],
          picks: list[dict[str, Any]]) -> tuple[dict[str, float], dict[str, Any]]:
    """ADR 0030 L2: the same standardized blend for one item's products, from plain inputs (no intent state, no
    passed-photo term: a product the user did not pick is never counted against its look-alikes).

    Returns ({product_id: fit}, parts) with parts = {"text": bool, "photo": bool, "lead": "text" | "photo" | None}:
    which of the two really went into the fit, and which one weighs at least half.
    """
    np = vision.np
    keep = [(p, v) for p in pool if (v := vision.vector(p)) is not None]
    nothing = {"text": False, "photo": False, "lead": None}
    if len(keep) < 2:
        return {}, nothing
    matrix = np.stack([v for _, v in keep]).astype(np.float32)
    c_pos = vision.centroid(picks[-RECENT:]) if picks else None
    n = len(picks) if c_pos is not None else 0
    t_vec = _text_vector(vision, english)
    k = TEXT_K if t_vec is not None else 0.0
    if not (k or n):
        return {}, nothing
    score = np.zeros(len(keep), dtype=np.float32)
    if k:
        score += k * _fit(np, matrix, t_vec)
    if n:
        score += n * _fit(np, matrix, c_pos)
    score /= k + n
    return ({p["product_id"]: float(s) for (p, _), s in zip(keep, score)},
            {"text": bool(k), "photo": bool(n), "lead": "text" if k and k / (k + n) >= 0.5 else "photo"})


def rank(vision: Any, intent: dict[str, Any], products: list[dict[str, Any]]) -> tuple[dict[tuple[str, str], float], dict[str, Any]]:
    """Vibe score per (product_id, target_id) and the panel summary (mood words, example photos, top cards)."""
    np = vision.np
    state = intent.get("vibe") or {}
    by_key = {(p["product_id"], p["target_id"]): p for p in products}
    out: dict[tuple[str, str], float] = {}
    summary: dict[str, Any] = {}
    focus = next((s["target_id"] for s in reversed(intent.get("shortlist", []))), None)
    for tid in sorted({p["target_id"] for p in products}):
        keep = [(p, v) for p in products if p["target_id"] == tid and (v := vision.vector(p)) is not None]
        if len(keep) < 2:
            continue
        matrix = np.stack([v for _, v in keep]).astype(np.float32)
        picks = [by_key[(s["product_id"], tid)] for s in intent.get("shortlist", [])
                 if s["target_id"] == tid and (s["product_id"], tid) in by_key]
        c_pos = vision.centroid(picks[-RECENT:]) if picks else None
        n = len(picks) if c_pos is not None else 0
        gamma = neg()
        passed = [by_key[(p, tid)] for t, p in state.get("neg", []) if t == tid and (p, tid) in by_key] if gamma else []
        c_neg = vision.centroid(passed) if passed else None
        said = texts(intent, tid)
        t_vec = _text_vector(vision, [t["en"] for t in said])
        k = TEXT_K if t_vec is not None else 0.0
        if not (k or n or c_neg is not None):
            continue
        score = np.zeros(len(keep), dtype=np.float32)
        if k + n:
            if k:
                score += k * _fit(np, matrix, t_vec)
            if n:
                score += n * _fit(np, matrix, c_pos)
            score /= k + n
        if c_neg is not None:
            score -= gamma * np.maximum(0.0, _fit(np, matrix, c_neg))  # demote look-alikes, never promote opposites
        out.update({(p["product_id"], tid): float(s) for (p, _), s in zip(keep, score)})
        if tid == (focus or tid) and not summary:
            order = np.argsort(-score)
            summary = {"target_id": tid, "top": [keep[i][0]["product_id"] for i in order[:TOP_WHY]],
                       "lead": "text" if k and k / (k + n) >= 0.5 else "photo",
                       "quote": said[-1]["quote"] if said else None,
                       "words": _moods(vision, matrix, [i for i, (p, _) in enumerate(keep) if p in picks]),
                       "examples": _examples(vision, picks, c_pos)}
    return out, summary


def _moods(vision: Any, matrix: Any, pick_rows: list[int]) -> list[dict[str, str]]:
    if len(pick_rows) < MOOD_MIN_PICKS:
        return []
    vectors = vision.text([prompt(m[2]) for m in MOODS])
    if not vectors:
        return []
    np = vision.np
    raw = matrix @ np.stack(vectors).T                       # products x moods
    z = (raw - raw.mean(axis=0)) / (raw.std(axis=0) + 1e-6)   # a word every garment scores high on does not win
    mean = z[pick_rows].mean(axis=0)
    best = [i for i in np.argsort(-mean)[:MOOD_TOP] if mean[i] >= MOOD_MIN_Z]
    return [{"id": MOODS[i][0], "ko": MOODS[i][1]} for i in best]


def _examples(vision: Any, picks: list[dict[str, Any]], direction: Any) -> list[str]:
    if direction is None:
        return []
    unique = list({p["product_id"]: p for p in picks}.values())
    unique.sort(key=lambda p: -(vision.cosine(p, direction) or -1.0))
    return [p["product_id"] for p in unique[:3]]


def diverse_order(vision: Any, ranked: list[dict[str, Any]], totals: dict[str, float], need: int) -> list[dict[str, Any]]:
    """Greedy over the best MMR_POOL: a near-copy (cosine >= DUP_COS) of a card already chosen this turn loses."""
    head, tail = list(ranked[:MMR_POOL]), ranked[MMR_POOL:]
    chosen: list[dict[str, Any]] = []
    vectors: list[Any] = []
    penalty = DIVERSITY * WEIGHT
    while head and len(chosen) < need:
        def adjusted(p: dict[str, Any]) -> float:
            v = vision.vector(p)
            close = max((float(v @ c) for c in vectors), default=0.0) if v is not None else 0.0
            return totals.get(p["product_id"], 0.0) - (penalty if close >= DUP_COS else 0.0)
        best = max(head, key=adjusted)
        head.remove(best)
        chosen.append(best)
        if (v := vision.vector(best)) is not None:
            vectors.append(v)
    return chosen + head + tail


# --- panel ------------------------------------------------------------------------------------------------------

def view(vision: Any, intent: dict[str, Any], shortlist: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The panel's "느낌" block: said feelings (×), how much still comes from words, mood words, example photos."""
    if vision is None or not enabled(intent) or not it.panel(intent):
        return None
    state = intent.get("vibe") or {}
    summary = state.get("summary") or {}
    tid = summary.get("target_id") or next((s["target_id"] for s in reversed(intent.get("shortlist", []))), None)
    picks = sum(1 for s in intent.get("shortlist", []) if tid is None or s["target_id"] == tid)
    said = state.get("text", [])
    share = TEXT_K / (TEXT_K + picks) if said and vision._encode is not None else None
    by_id = {s["product_id"]: s for s in shortlist if s.get("image_url")}
    return {"texts": [{"id": t["id"], "quote": t["quote"], "en": t["en"]} for t in said],
            "text_share": round(share, 2) if share is not None else None,
            "picks": picks, "words": summary.get("words", []),
            "examples": [{"product_id": p, "image_url": by_id[p]["image_url"], "title": by_id[p].get("title", "")}
                         for p in summary.get("examples", []) if p in by_id]}
