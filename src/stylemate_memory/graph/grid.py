"""8-image grid planner (ADR 0013 decisions 6 and 8): converge · explore · control.

Pure function over product views and request graph state. It never runs a
model, writes storage, or treats an unknown PI as a negative case.
"""

from __future__ import annotations

import os
import random
from typing import Any, Callable

from . import memory, scoring

GRID_SIZE = 8
MAX_FOCUS_AXES = 2
MAX_KEPT = 4  # previously picked products shown first; the rest of the 8 stay new
CHAT_SIZE = 4  # chat screen: 3-4 recommendations with one novelty card (3-mapping 9절, Phase 3)


def ui_mode() -> str:
    """STYLEMATE_UI=chat (default) | grid. The server publishes exactly what the screen shows, because grid
    attribution treats every published, unpicked card as seen-and-passed (L-1 and the auto-exclusion streak)."""
    return "grid" if os.environ.get("STYLEMATE_UI", "chat").strip().lower() == "grid" else "chat"


def grid_size() -> int:
    return CHAT_SIZE if ui_mode() == "chat" else GRID_SIZE


def max_kept() -> int:
    """Chat keeps earlier picks in the shortlist panel instead of showing them again."""
    return 0 if ui_mode() == "chat" else MAX_KEPT
MAX_SHORTLIST = 24  # F8: every pick of the request; the comparison grid shows the latest GRID_SIZE
MAX_PICK_HISTORY = 80  # F11: picked cards' facts for chip evidence
MUST_PRIOR = 2.0  # F5: extra Beta pseudo count for values hypothesized from a "꼭" FEA need (pilot assumption)


def _has(product: dict[str, Any], axis: str, value: str) -> bool:
    return value in (product["facts"].get(axis) or [])


def price_ok(product: dict[str, Any], price: dict[str, Any]) -> bool:
    # PI v3 price_krw first (ADR 0016); the raw price_amount only for catalogs built before v3.
    v3 = product.get("v3") or {}
    amount = v3.get("price_krw") if "price_krw" in v3 else product.get("price")
    if type(amount) is not int and type(amount) is not float:
        amount = None
    if amount is None:
        return False  # a hard numeric limit needs a known price
    op, low, high = price["op"], price["min_krw"], price["max_krw"]
    return {"lte": lambda: amount <= high, "lt": lambda: amount < high, "gte": lambda: amount >= low,
            "gt": lambda: amount > low, "range": lambda: low <= amount <= high}[op]()


def eligible(products: list[dict[str, Any]], target_id: str, intent: dict[str, Any], scope: str) -> tuple[list[dict[str, Any]], int]:
    """Hard filters: direct hard PI, pinned chips, numeric price. Returns (pool, hidden_count)."""
    hard = [h for h in intent["hard"] if h["target_id"] in (None, target_id)]
    pins = [scoring.split_key(p["key"]) for p in intent["pinned"]]
    pool, hidden = [], 0
    gender = intent.get("gender")
    for product in products:
        if product["target_id"] != target_id or not product["image_id"]:
            continue
        if gender and product.get("gender") not in (gender, "unisex"):
            continue  # ADR 0015: an unknown gender only shows under "전체"; unisex shows under both
        ok = True
        for h in hard:
            if h["kind"] == "price":
                ok = ok and price_ok(product, h["price"])
                continue
            values = set(product["facts"].get(h["feature"]) or [])
            if h["polarity"] == "avoid":
                ok = ok and not (values & set(h["values"]))
            elif h["match"] == "all":
                ok = ok and set(h["values"]) <= values
            else:
                ok = ok and bool(values & set(h["values"]))
        for t, _, axis, value in pins:
            if t == target_id:
                ok = ok and _has(product, axis, value)
        if not ok:
            continue
        if product["product_id"] in intent["hidden"]:
            hidden += 1
            continue
        pool.append(product)
    return pool, hidden


def _soft(product: dict[str, Any], intent: dict[str, Any], target_id: str) -> float:
    total = 0.0
    for s in intent["soft"]:
        if s["target_id"] not in (None, target_id):
            continue
        hit = bool(set(product["facts"].get(s["feature"]) or []) & set(s["values"]))
        weight = s.get("weight", 1.0)
        total += (weight if s["polarity"] == "prefer" else -weight) if hit else 0.0
    return total


def _main_lab(product: dict[str, Any]) -> list[float] | None:
    colors = ((((product.get("v3") or {}).get("axes") or {}).get("Color") or {}).get("colors")) or []
    lab = colors[0].get("lab") if colors and isinstance(colors[0], dict) else None
    return lab if isinstance(lab, list) and len(lab) == 3 else None


def _similar(product: dict[str, Any], anchor: dict[str, Any] | None) -> float:
    if anchor and anchor.get("group"):  # several checked cards: as close as to the nearest of them
        return max(_similar(product, a) for a in anchor["group"])
    if not anchor or anchor["product_id"] == product["product_id"]:
        return 0.0
    shared = sum(len(set(product["facts"].get(a) or []) & set(anchor["facts"].get(a) or [])) for a in anchor["facts"])
    a, b = _main_lab(product), _main_lab(anchor)
    if a and b:  # CIEDE2000 closeness of the main colours (ADR 0016); 0 at 20 or more
        shared += max(0.0, 1.0 - scoring.delta_e2000(a, b) / 20.0)
    return shared


def _v3_target(product: dict[str, Any], intent: dict[str, Any], target_id: str) -> float:
    """Relative answers ("조금 더 여유롭게") move a v3 score target; closer products rank higher (soft only)."""
    total = 0.0
    for t in intent.get("v3_targets", []):
        if t["target_id"] != target_id:
            continue
        entry = (((product.get("v3") or {}).get("axes") or {}).get(t["axis"]) or {})
        score = entry.get("score")
        if isinstance(score, (int, float)) and not isinstance(score, bool):
            scale = 30.0 if t["axis"] == "Tone" else 1.0
            total -= abs(score - t["score"]) / scale
    return total


def plan_target(pool: list[dict[str, Any]], target_id: str, intent: dict[str, Any], scope: str, size: int,
                turn: int, rng: random.Random, anchor: dict[str, Any] | None,
                image_score: Callable[[dict[str, Any]], float] | None = None) -> tuple[list[tuple[str, dict[str, Any]]], list[dict[str, str]]]:
    """Return [(slot, product)] and the focused (axis, value) exposures of this turn."""
    space = scoring.active_values(intent["hypotheses"], intent["excluded"], scope).get(target_id, {})
    # ADR 0015: consented-memory values join the exploration space as Beta priors.
    for axis, values in memory.prior_values(intent, target_id).items():
        kept = {v for v in values if scoring.score_key(target_id, scope, axis, v) not in intent["excluded"]}
        if kept:
            space = {**space, axis: set(space.get(axis, set())) | kept}
    novel_n = min(memory.novel_slots(intent, target_id), max(0, size - 1))
    if size <= CHAT_SIZE:
        novel_n = min(novel_n, 1)  # 추천 3~4장(새로움 1) (agent-pipeline ⑦)
    main_size = size - novel_n
    converge_n = min(6, 2 * max(1, turn))
    if intent.get("all_bad"):
        converge_n = max(0, converge_n - 4)
    if not space:
        converge_n = main_size
    strong = bool(anchor and anchor.get("strong"))
    if strong:  # "비슷한 옷 보기": every card follows the chosen one (still inside the hard filters)
        novel_n, main_size, converge_n = 0, size, size
    samples, plain = {}, {}
    musts = must_values(intent)
    for axis, values in sorted(space.items()):
        for value in sorted(values):
            key = scoring.score_key(target_id, scope, axis, value)
            entry = memory.effective(intent, key)
            if (target_id, axis, value) in musts:
                entry = entry | {"a": entry["a"] + MUST_PRIOR}
            samples[(axis, value)] = scoring.sample(entry, rng)
            plain[(axis, value)] = scoring.sample(scoring.get(intent["scores"], key), rng)

    totals: dict[str, float] = {}

    def converge_score(product: dict[str, Any]) -> float:
        total = (_soft(product, intent, target_id) + (3.0 if strong else 0.5) * _similar(product, anchor)
                 + _v3_target(product, intent, target_id) + (image_score(product) if image_score else 0.0))
        for (axis, value), drawn in samples.items():
            if _has(product, axis, value):
                total += drawn
        totals[product["product_id"]] = total
        return total + rng.random() * 1e-6

    def novel_score(product: dict[str, Any]) -> float:
        # Memory-free ranking; products without a memory-preferred value come first.
        total = _soft(product, intent, target_id) - (10.0 if memory.preferred_by_memory(intent, product) else 0.0)
        for (axis, value), drawn in plain.items():
            if _has(product, axis, value):
                total += drawn
        return total + rng.random() * 1e-6

    chosen: list[tuple[str, dict[str, Any]]] = []
    used: set[str] = set()

    def take(slot: str, product: dict[str, Any]) -> None:
        chosen.append((slot, product))
        used.add(product["product_id"])

    ranked = sorted(pool, key=converge_score, reverse=True)
    diversity = getattr(image_score, "diversity", None)
    if diversity is not None and not strong:  # proposed ADR 0027 (vibe layer): spread the converge slots
        ranked = diversity(ranked, totals, min(converge_n, main_size))
    for product in ranked:
        if len(chosen) >= min(converge_n, main_size):
            break
        take("converge", product)
    # Focus at most MAX_FOCUS_AXES axes this turn: the most uncertain ones.
    def uncertainty(axis: str) -> float:
        return sum(1.0 / (1 + intent["exposures"].get(scoring.score_key(target_id, scope, axis, v), 0)) for v in space[axis])
    focus = sorted(space, key=lambda a: (-uncertainty(a), a))[:MAX_FOCUS_AXES]
    focus_values = [(a, v) for a in focus for v in sorted(space[a])]
    control_needed = bool(focus_values) and len(chosen) < main_size
    explore_budget = main_size - len(chosen) - (1 if control_needed else 0)
    by_exposure = sorted(focus_values, key=lambda av: (intent["exposures"].get(scoring.score_key(target_id, scope, *av), 0), av))
    progress = True
    while explore_budget > 0 and progress:
        progress = False
        for axis, value in by_exposure:
            if explore_budget <= 0:
                break
            options = [p for p in pool if p["product_id"] not in used and _has(p, axis, value)]
            if options:
                take("explore", max(options, key=converge_score))
                explore_budget -= 1
                progress = True
    if control_needed:
        # Control = this turn's focused values confirmed absent (known axis value).
        controls = [p for p in pool if p["product_id"] not in used
                    and all(p["facts"].get(axis) for axis in focus)
                    and not any(_has(p, axis, value) for axis, value in focus_values)]
        if controls:
            take("control", max(controls, key=converge_score))
    # Novelty slots: picked without memory priors (ADR 0015 decision 5).
    for product in sorted((p for p in pool if p["product_id"] not in used), key=novel_score, reverse=True)[:novel_n]:
        take("novel", product)
    # Any remaining room: best remaining eligible products (still distinct).
    for product in sorted(pool, key=converge_score, reverse=True):
        if len(chosen) >= size:
            break
        if product["product_id"] not in used:
            take("explore" if space else "converge", product)
    exposures = [{"axis": a, "value": v} for a, v in focus_values]
    return chosen, exposures


def must_values(intent: dict[str, Any]) -> set[tuple[str, str, str]]:
    """F5: (target, axis, value) hypothesized from a hard FEA need. Soft boost only, never a filter."""
    hard = {n["key"] for n in intent["fea_needs"] if n["strength"] == "hard"}
    return {(h["target_id"], h["axis"], v) for h in intent["hypotheses"] if set(h["fea_keys"]) & hard for v in h["values"]}


def shortlist_grid(products: list[dict[str, Any]], intent: dict[str, Any]) -> dict[str, Any]:
    """F8: the latest shortlist picks side by side, published as a normal candidate set so the
    existing select_final contract (final = a displayed candidate) applies unchanged."""
    by_key = {(p["product_id"], p["target_id"]): p for p in products if p["image_id"]}
    found = [by_key.get((s["product_id"], s["target_id"])) for s in intent.get("shortlist", [])]
    found = [p for p in found if p]
    cards = [{"slot": "shortlist", **p} for p in found][-grid_size():]  # chat: the 4 latest, as the tray shows them
    focus = next((p for p in found if p["product_id"] == intent.get("compare_focus")), None)
    if focus and all(c["product_id"] != focus["product_id"] for c in cards):
        cards = [{"slot": "shortlist", **focus}] + cards[1:]  # an older pick the user wants to decide on joins the comparison
    return {"status": "results" if cards else "no_results", "cards": cards, "exposures": {},
            "pool_sizes": {}, "shortage": False, "compare": True}


def kept_products(products: list[dict[str, Any]], intent: dict[str, Any]) -> list[dict[str, Any]]:
    """Products the user kept selected, in pick order (still in the catalog view)."""
    by_key = {(p["product_id"], p["target_id"]): p for p in products if p["image_id"]}
    found = [by_key.get((k["product_id"], k["target_id"])) for k in intent.get("kept", [])]
    return [p for p in found if p][:max_kept()]


def fresh_products(pool: list[dict[str, Any]], intent: dict[str, Any], *,
                   exclude_ids: list[str] | set[str] | tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Shared B/L1/L2 NEW-browsing boundary. Never refill a short screen with previously shown products.

    Earlier comparison and rewind screens use their explicit routes instead. Legacy seen_products is capped;
    browse_seen keeps the full request history, including across a rewind. B's earlier checkpoints also carry
    their own shown_ids. References may inform inference without being recommended again.
    """
    blocked = set(intent.get('browse_seen') or []) | set(intent.get('seen_products') or []) | set(exclude_ids)
    blocked.update((intent.get('baseline') or {}).get('shown_ids') or [])
    blocked.update(c['product_id'] for c in (intent.get('last_grid') or {}).get('cards', []))
    blocked.update(s['product_id'] for s in intent.get('shortlist', []))
    blocked.update((intent.get("refinement") or {}).get("product_ids", []))
    blocked.update(intent.get('hidden') or [])
    blocked.update((intent.get('chat_in') or {}).get('picks') or [])
    blocked.update((intent.get('chat_in') or {}).get('similar') or [])
    return [p for p in pool if p['product_id'] not in blocked]


def _unseen_first(pool: list[dict[str, Any]], intent: dict[str, Any], need: int) -> list[dict[str, Any]]:
    """Products not shown yet in this request (and not in the shortlist). When too few remain, the ones seen
    longest ago come back first, so a small pool still fills the screen."""
    seen = intent.get("seen_products", [])
    if not seen or ui_mode() != "chat":  # the grid screen keeps its own kept/explore rotation
        return pool
    order = {pid: i for i, pid in enumerate(seen)}
    shortlisted = {s["product_id"] for s in intent.get("shortlist", [])}
    fresh = [p for p in pool if p["product_id"] not in order and p["product_id"] not in shortlisted]
    if len(fresh) >= need:
        return fresh
    old = sorted((p for p in pool if p["product_id"] in order and p["product_id"] not in shortlisted),
                 key=lambda p: order[p["product_id"]])
    return fresh + old[:need - len(fresh)]


def plan_grid(products: list[dict[str, Any]], targets: list[dict[str, Any]], intent: dict[str, Any], scope: str,
              turn: int, seed: str, anchor: dict[str, Any] | None = None,
              kept: list[dict[str, Any]] | None = None,
              image_score: Callable[[dict[str, Any]], float] | None = None) -> dict[str, Any]:
    """Return {status, cards, exposures, pool_sizes, shortage}.

    Kept products (earlier picks) come first with slot "kept" and fill part of
    the 8; the remaining slots are planned as new candidates.
    status: results | no_results (conditions) | hidden_empty (hiding emptied the pool).
    """
    rng = random.Random(seed)
    kept_cards = [{"slot": "kept", **p} for p in (kept or [])[:max_kept()]]
    kept_ids = {p["product_id"] for p in kept_cards}
    room = grid_size() - len(kept_cards)
    quotas = {t["target_id"]: room // len(targets) for t in targets}
    for t in targets[:room % len(targets)]:
        quotas[t["target_id"]] += 1
    cards, exposures, pool_sizes, status = [], {}, {}, "results"
    hidden_only = True
    for target in targets:
        tid = target["target_id"]
        pool, hidden = eligible(products, tid, intent, scope)
        pool = [p for p in pool if p["product_id"] not in kept_ids]
        pool = _unseen_first(pool, intent, quotas[tid])
        pool_sizes[tid] = len(pool)
        if not pool:
            if not hidden:
                hidden_only = False
            continue
        hidden_only = False
        if quotas[tid] <= 0:
            continue
        picked, focus = plan_target(pool, tid, intent, scope, quotas[tid], turn, rng,
                                    anchor if anchor and anchor["target_id"] == tid else None, image_score)
        exposures[tid] = focus
        for slot, product in picked:
            cards.append({"slot": slot, **product})
    if not cards and not kept_cards:
        status = "hidden_empty" if hidden_only and any(eligible(products, t["target_id"], intent, scope)[1] for t in targets) else "no_results"
    shortage = any(size < quotas[tid] for tid, size in pool_sizes.items())
    return {"status": status, "cards": kept_cards + cards, "exposures": exposures,
            "pool_sizes": pool_sizes, "shortage": shortage}


def converged(history: list[list[str]], shortage: bool) -> bool:
    """Top products identical for 2 consecutive turns, and not merely a short pool."""
    if shortage or len(history) < 3:
        return False
    return set(history[-1]) == set(history[-2]) == set(history[-3]) and bool(history[-1])


# --- ADR 0030 study core: candidates straight from the evidence state (3 -> 4, no preference score) ----------------
# Shared by L1 and L2. Nothing here reads scoring.py, the Beta table, exposures or miss streaks. The order is a
# tier comparison, not a weighted sum:
#   1. required constraints: a violation drops the product; a PI value the catalog does not know stays, after the
#      known matches (a required budget with an unknown price is not satisfied and drops the product)
#   2. confirmed preferences: fewer violations, then more matches, then fewer unknowns
#   3. one card of the screen tests an unconfirmed hypothesis (a matching card, or a contrasting one when the
#      other cards all match), so a pick becomes evidence; a hypothesis is never a filter
#   4. inside one tier: L1 keeps a seeded, reproducible spread; L2 may order by SigLIP closeness (`within`)
#   5. "비슷한 옷": closeness to the reference comes right after the required tier (L1 PI overlap, L2 SigLIP)

STUDY_EXPLORE_SLOTS = 1
JUDGMENTS = ("match", "violate", "unknown")


def _amount(product: dict[str, Any]) -> float | None:
    v3 = product.get("v3") or {}
    amount = v3.get("price_krw") if "price_krw" in v3 else product.get("price")
    return amount if type(amount) in (int, float) else None


def judge(product: dict[str, Any], item: dict[str, Any],
          visual: Callable[[dict[str, Any], dict[str, Any]], str] | None = None) -> str:
    """Whether a product meets one state item: match | violate | unknown. Unknown is never turned into a match."""
    kind = item.get("kind")
    if kind == "price":
        if _amount(product) is None:
            return "unknown"
        return "match" if price_ok(product, item["price"]) else "violate"
    if kind in ("feeling", "visual"):
        verdict = visual(product, item) if visual else "unknown"  # L1 has no way to see a look
        return verdict if verdict in JUDGMENTS else "unknown"
    values = set(product["facts"].get(item["axis"]) or [])
    if not values:
        return "unknown"
    hit = bool(values & set(item["values"]))
    if (item.get('polarity')=='avoid' and not hit and item['axis'] in ('Detail','Texture')
            and not set(item['values']) <= set((product.get('absent_facts') or {}).get(item['axis'],[]))):
        return 'unknown'  # positive-only tags cannot certify absence of a small detail
    if item.get("polarity") == "avoid":
        return "violate" if hit else "match"
    return "match" if hit else "violate"


def state_items(state: dict[str, Any], target_id: str, scope: dict[str, str] | None) -> dict[str, list[dict[str, Any]]]:
    """The active items a product of this target is judged against, per bucket (fetched once per plan)."""
    from . import preferences as prefs
    out, seen = {}, set()
    for bucket in ("required_constraints", "confirmed_preferences", "hypotheses"):
        out[bucket] = []
        for item in prefs.active(state, bucket, target_id, scope):
            key = prefs.semantic_key(item)
            if key not in seen:
                out[bucket].append(prefs.normalize_visual(item))
                seen.add(key)
    return out


def state_judgments(product: dict[str, Any], state: dict[str, Any], target_id: str, scope: dict[str, str] | None,
                    visual: Callable[[dict[str, Any], dict[str, Any]], str] | None = None,
                    items: dict[str, list[dict[str, Any]]] | None = None) -> dict[str, dict[str, list[str]]]:
    """Per bucket, the item ids the product matches / violates / leaves unknown (also the card's log line)."""
    out: dict[str, dict[str, list[str]]] = {}
    for bucket, listed in (items or state_items(state, target_id, scope)).items():
        verdicts: dict[str, list[str]] = {j: [] for j in JUDGMENTS}
        for item in listed:
            verdicts[judge(product, item, visual)].append(item["id"])
        out[bucket] = verdicts
    return out


def _required_out(judged: dict[str, dict[str, list[str]]], items: dict[str, list[dict[str, Any]]]) -> bool:
    if judged["required_constraints"]["violate"]:
        return True
    prices = {i["id"] for i in items["required_constraints"] if i.get("kind") == "price"}
    return bool(prices & set(judged["required_constraints"]["unknown"]))  # a required budget needs a known price


def passes_required(pool: list[dict[str, Any]], state: dict[str, Any], target_id: str, scope: dict[str, str] | None,
                    visual: Callable[[dict[str, Any], dict[str, Any]], str] | None = None) -> list[dict[str, Any]]:
    """Products of the target that no required constraint rules out (the pool questions and "more" draw from)."""
    items = state_items(state, target_id, scope)
    required = {"required_constraints": items["required_constraints"]}
    return [p for p in pool if p["target_id"] == target_id
            and not _required_out(state_judgments(p, state, target_id, scope, visual, required), items)]


def pi_overlap(product: dict[str, Any], reference: dict[str, Any]) -> float:
    """L1 "비슷한 옷": shared catalog PI values with the reference (no image similarity)."""
    if product["product_id"] == reference["product_id"]:
        return 0.0
    return float(sum(len(set(product["facts"].get(a) or []) & set(v or [])) for a, v in reference["facts"].items()))


def _spread(seed: str, product: dict[str, Any]) -> str:
    import hashlib
    return hashlib.sha256(f"{seed}:{product['product_id']}".encode()).hexdigest()


def _signature(product: dict[str, Any]) -> tuple:
    return tuple(sorted((a, tuple(sorted(v or []))) for a, v in product["facts"].items()))


# P01 fix ④: within the best-fitting tier, cards differ on the axes nobody settled. Style joins only when the user
# asked for variety and no one (user, panel or situation) said anything about style.
SPREAD_AXES = ("Fit", "Silhouette", "Length", "Detail", "Color", "Tone", "Pattern", "Texture", "Fabric")
STYLE_SPREAD_WEIGHT = 3
QUEUE_SPREAD_LIMIT = 200  # the continuation queue is spread once, over its first products


def spread_axes(state: dict[str, Any], target_id: str, scope: dict[str, str] | None, spread_style: bool) -> dict[str, int]:
    """Free axes and their weight: not settled by the user (incl. the focused kind) nor wanted by the situation."""
    from . import preferences as prefs
    fixed = set(prefs.fixed_axes(state, target_id, scope)) | {"Type"}
    fixed |= {h["axis"] for h in prefs.active(state, "hypotheses", target_id, scope, kind="pi")
              if h.get("source") == "situation" and h["polarity"] == "prefer"}
    axes = {a: 1 for a in SPREAD_AXES if a not in fixed}
    if spread_style and "Style" not in fixed:
        axes["Style"] = STYLE_SPREAD_WEIGHT
    return axes


def _shared(product: dict[str, Any], others: list[dict[str, Any]], axes: dict[str, int]) -> int:
    return sum(w for other in others for a, w in axes.items()
               if set(product["facts"].get(a) or []) & set(other["facts"].get(a) or []))


def spread_order(products: list[dict[str, Any]], axes: dict[str, int], start: list[dict[str, Any]] = (),
                 limit: int = QUEUE_SPREAD_LIMIT) -> list[dict[str, Any]]:
    """Greedy order: each next product shares the fewest free-axis values with those before it (ties keep the
    given order). Used once when a queue is built, so "같은 방향으로 더 보기" pages through a fixed order."""
    if not axes:
        return list(products)
    head, rest = list(products[:limit]), list(products[limit:])
    placed, out = list(start), []
    while head:
        best = min(range(len(head)), key=lambda i: (_shared(head[i], placed, axes), i))
        out.append(head.pop(best))
        placed.append(out[-1])
    return out + rest


def plan_from_state(pool: list[dict[str, Any]], state: dict[str, Any], target_id: str, scope: dict[str, str] | None,
                    *, seed: str, turn: int, size: int = CHAT_SIZE, spread_style: bool = False,
                    visual: Callable[[dict[str, Any], dict[str, Any]], str] | None = None,
                    requirement_priority: Callable[[dict[str, Any]], tuple] | None = None,
                    different_from: list[dict[str, Any]] | None = None,
                    focus_axes: tuple[str, ...] | list[str] = (),
                    explore_hypotheses: bool = True,
                    affinity: Callable[[dict[str, Any]], float] | None = None,
                    within: Callable[[dict[str, Any]], float] | None = None,
                    reference: dict[str, Any] | None = None,
                    similar: Callable[[dict[str, Any], dict[str, Any]], float] | None = None) -> dict[str, Any]:
    """Return {cards, dropped, hypothesis}. Each card = product + slot + its judgments (for the reason line and logs).

    visual judges out-of-PI looks; within orders semantically relevant products after explicit constraints.
    Both structured conditions use the same hooks. Similarity never overrides an explicit exclusion.
    """
    from . import preferences as prefs
    items = state_items(state, target_id, scope)
    judged_by: dict[str, dict[str, dict[str, list[str]]]] = {}
    kept, dropped = [], 0
    for product in pool:
        if product["target_id"] != target_id or (reference and product["product_id"] == reference["product_id"]):
            continue
        judged = state_judgments(product, state, target_id, scope, visual, items)
        explicit_avoid={i['id'] for i in items['confirmed_preferences'] if i.get('kind')=='pi'
                        and i.get('polarity')=='avoid' and i.get('origin')=='user'}
        if _required_out(judged, items) or explicit_avoid & set(judged['confirmed_preferences']['violate']):
            dropped += 1
            continue
        judged_by[product["product_id"]] = judged
        kept.append(product)
    near = (similar or pi_overlap) if reference else None
    situation_ids = {i["id"] for i in items["hypotheses"] if i.get("source") == "situation"}
    free_axes = {} if reference else spread_axes(state, target_id, scope, spread_style)

    def key(product: dict[str, Any]) -> tuple:
        j = judged_by[product["product_id"]]
        conf = j["confirmed_preferences"]
        closeness = -near(product, reference) if near else 0.0
        focus = {i["id"] for i in items["confirmed_preferences"] if i.get("axis") in focus_axes or i.get("degree")}
        semantic = -(within(product) if within else 0.0) + closeness
        # Situation readings (system, lowest layer): want up, avoid down; below every user condition.
        situation = sum(1 if verdict == "violate" else -1 if verdict == "match" else 0
                        for verdict, ids in j["hypotheses"].items() for i in ids if i in situation_ids)
        return (len(j["required_constraints"]["unknown"]),
                requirement_priority(product) if requirement_priority else (),
                len(focus & set(conf["violate"])), -len(focus & set(conf["match"])), len(focus & set(conf["unknown"])),
                len(conf["violate"]), semantic, -len(conf["match"]), len(conf["unknown"]),
                situation, -(affinity(product) if affinity else 0.0), _spread(seed,product))


    rank_keys = {p['product_id']: key(p) for p in kept}
    ordered = sorted(kept, key=lambda p: rank_keys[p['product_id']])
    chosen: list[dict[str, Any]] = []
    signatures: set[tuple] = set()

    def take(product: dict[str, Any], slot: str) -> None:
        chosen.append({"slot": slot, **product, "judged": judged_by[product["product_id"]]})
        signatures.add(_signature(product))

    def free(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
        used = {c["product_id"] for c in chosen}
        rest = [p for p in products if p["product_id"] not in used]
        if not rest:
            return []
        tier_key=lambda p:rank_keys[p['product_id']][:6] if within or near else rank_keys[p['product_id']][:9]
        best = min(tier_key(p) for p in rest)
        tier = [p for p in rest if tier_key(p)==best]
        if different_from:
            def overlap(facts, other):
                axes = ('Type', 'Style', 'Fit', 'Length', 'Texture')
                return sum(bool(set(facts.get(a) or []) & set(other.get(a) or [])) for a in axes)
            tier.sort(key=lambda p: (max((overlap(p['facts'], c['facts']) for c in chosen), default=0),
                                     max((overlap(p['facts'], f) for f in different_from), default=0),
                                     rank_keys[p['product_id']]))
        # Spread only among candidates with comparable visual relevance.
        best_semantic=min(rank_keys[p['product_id']][6] for p in tier)
        tier=[p for p in tier if rank_keys[p['product_id']][6]<=best_semantic+0.12]
        fresh = [p for p in tier if _signature(p) not in signatures]
        tier = fresh or tier  # diversity cannot promote a worse preference/required tier
        if free_axes and not different_from:  # "비슷한 거" (reference) keeps closeness first: free_axes is empty
            # Main cards agree on the axis under test, so its one labelled test card stays a clear contrast.
            lead = judge(chosen[0], hyp) if hyp and chosen else None
            tier = sorted(tier, key=lambda p: (bool(lead) and judge(p, hyp) != lead,
                                               _shared(p, chosen, free_axes), rank_keys[p['product_id']]))
        return tier

    hyps = [h for h in prefs.active(state, "hypotheses", target_id, scope, kind="pi")
            if explore_hypotheses and h["axis"] not in prefs.fixed_axes(state, target_id, scope)
            and h.get("source") != "situation"  # a situation reading orders cards; it is not tested on one
            and any(p["facts"].get(h["axis"]) for p in kept)]
    hyp = sorted(hyps, key=lambda h: (h["turn"], h["id"]))[turn % len(hyps)] if hyps and not reference else None
    main_n = size - (STUDY_EXPLORE_SLOTS if hyp else 0)
    while len(chosen) < main_n and free(ordered):
        take(free(ordered)[0], "similar" if reference else "main")
    if hyp and len(chosen) < size:
        verdicts = [judge(c, hyp) for c in chosen]
        want = "violate" if verdicts and all(v == "match" for v in verdicts) else (
            "match" if "match" not in verdicts else None)
        # One explicitly labelled hypothesis-test slot may contrast; it is separate from main-card diversity.
        used = {c['product_id'] for c in chosen}
        options = [p for p in ordered if p['product_id'] not in used and want and judge(p, hyp) == want]
        if options:
            take(free(options)[0], "contrast" if want == "violate" else "explore")
    while len(chosen) < size and free(ordered):
        take(free(ordered)[0], "similar" if reference else "main")
    # Continuation is a page of this search, not another seed or a hypothesis experiment.
    # Freeze equally suitable candidates in their existing order; do not refill from a worse tier.
    continuation_ids = []
    if ordered:
        first = rank_keys[ordered[0]['product_id']]
        quality = lambda k: k[:6] + k[7:9]
        queue = [p for p in ordered if quality(rank_keys[p['product_id']]) == quality(first)
                 and rank_keys[p['product_id']][6] <= first[6] + 0.12]
        chosen_ids = {c['product_id'] for c in chosen}
        in_queue = {p['product_id'] for p in queue}
        queue = [c for c in chosen if c['product_id'] in in_queue] + spread_order(
            [p for p in queue if p['product_id'] not in chosen_ids], free_axes, chosen)
        continuation_ids = [p['product_id'] for p in queue]
    return {"cards": chosen, "dropped": dropped, "hypothesis": hyp["id"] if hyp else None,
            "continuation_ids": continuation_ids}
