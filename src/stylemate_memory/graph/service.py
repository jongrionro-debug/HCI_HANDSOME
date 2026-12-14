"""ConsumerService glue for the graph engine (STYLEMATE_ENGINE=graph).

The bridge runs every store/catalog access on the service's single DB thread
and reuses the existing write contracts (submit_feedback, record_extraction,
publish_candidates, select_final, end_request). Only shopping requests use the
graph; onboarding keeps the legacy flow.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from typing import Any
from urllib.parse import quote

from .. import contracts as c
from ..errors import V1_ERROR_CODES, StyleMateError
from . import conditions
from . import conversation
from . import grid as grid_plan
from . import intent as it
from . import memory as mem
from . import vibe
from . import questions
from . import scoring
from . import structured
from . import panel as understanding
from . import reply as natural_reply
from . import talk as free_talk
from .labels import VALUE_LABELS_KO, value_label
from .summary_text import POLISH_INSTRUCTIONS, polish_payload, polish_schema, validate_polish

READY_SHORTLIST = 3  # F9: "이제 후보함에서 골라도 돼요" after 3 picks + 2 chips, or convergence
READY_CHIPS = 2


def profile_rewrite_enabled() -> bool:
    """F3: STYLEMATE_PROFILE_REWRITE=off skips the profile rewrite step (default on, ADR 0015 decision 6)."""
    return os.environ.get("STYLEMATE_PROFILE_REWRITE", "on").strip().lower() not in ("off", "0", "false", "no")



# Final LUMI (2026-12-13): reading every product map took 3-5 s on the first turn of each garment, per phone (--lan
# opens one service per device). The per-product facts depend only on the catalog file and its version, so they are
# read once per process and shared; views per request target stay per bridge.
_BASE_CACHE: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
_BASE_LOCK = threading.Lock()


def _catalog_base(catalog: Any, version: Any, raw: bool, garments: set[str]) -> list[dict[str, Any]]:
    """Per-product facts of the given garments, read once per catalog file/version/garment and shared."""
    where = getattr(catalog, "db_path", None)
    with _BASE_LOCK:
        if where is not None:
            for old in [k for k in _BASE_CACHE if k[0] == where and k[1] != version]:
                del _BASE_CACHE[old]  # a new catalog version replaces the old one
        missing = {g for g in garments if where is None or (where, version, raw, g) not in _BASE_CACHE}
        fresh = _read_base(catalog, raw, missing) if missing else {}
        if where is None:  # an in-memory catalog has no stable identity to share by
            return [b for g in sorted(garments) for b in fresh.get(g, [])]
        for g in missing:
            _BASE_CACHE[(where, version, raw, g)] = fresh.get(g, [])
        return [b for g in sorted(garments) for b in _BASE_CACHE[(where, version, raw, g)]]


def warm_catalog(catalog: Any) -> None:
    """Read every garment's facts once at server start, so no phone's first search pays for it."""
    version = catalog.current_versions([], [])["catalog_version"]
    for garment in sorted({r["garment_type"] for r in catalog.export_records()}):
        _catalog_base(catalog, version, False, {garment})  # one garment at a time: a live turn can take the lock


def _read_base(catalog: Any, raw: bool, garments: set[str]) -> dict[str, list[dict[str, Any]]]:
    from ..registry import product_fact_statuses
    records = [r for r in catalog.export_records() if r["garment_type"] in garments]
    ids = [r["product_id"] for r in records]
    images = [i["image_id"] for r in records for i in r["images"][:1] if i["kind"] == "local"]
    # current_versions accepts at most 256 IDs per call; real catalogs are larger (ADR 0014).
    maps, image_versions = {}, {}
    for start in range(0, max(len(ids), len(images)), 256):
        versions = catalog.current_versions(ids[start:start + 256], images[start:start + 256])
        maps.update({p["product_id"]: p["map_version"] for p in versions["products"]})
        image_versions.update({i["image_id"]: i["version"] for i in versions["images"]})
    bases: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        facts: dict[str, list[str]] = {}
        if not raw:
            try:
                product_map = catalog.get_product_map(record["product_id"])
            except Exception:
                continue
            statuses = product_fact_statuses(product_map["registry_version"])
            for assertion in product_map["assertions"]:
                obs = assertion["observation"]
                if obs["domain"] == "PI" and obs["values"] and assertion["status"] in statuses:
                    facts[obs["feature"]] = sorted(obs["values"])
        image = next((i for i in record["images"][:1] if i["kind"] == "local"), None)
        bases.setdefault(record["garment_type"], []).append(
            {"record": record, "facts": facts, "image": image, "map_version": maps.get(record["product_id"]),
             "image_version": image_versions.get(image["image_id"]) if image else None})
    return bases

class GraphBridge:
    def __init__(self, service: Any) -> None:
        self.s = service
        self.registry = service.registry
        self._cache: dict[str, Any] = {}
        self._targets: list[dict[str, Any]] = []

    # model thread -------------------------------------------------------
    def complete(self, instructions: str, payload: dict[str, Any], schema: dict[str, Any],
                 images: list[dict[str, str]] | None = None, deterministic: bool = False) -> Any:
        if deterministic and not images:
            method = getattr(self.s.gateway, 'complete_deterministic', None)
            if method is not None:
                return method(instructions, payload, schema)
        if images:
            method = getattr(self.s.gateway, 'complete_with_images', None)
            if method is None:
                raise StyleMateError('context_blocked', '상품 사진을 읽을 수 있는 모델 연결이 필요해요.')
            return method(instructions, payload, schema, images)
        return self.s.gateway.complete(instructions, payload, schema)

    def product_photo(self, product: dict[str, Any]) -> bytes:
        return self.s.image(product['image_id'], product['image_version'])[0]

    # DB thread helpers ---------------------------------------------------
    def _db(self, function: Any, *args: Any) -> Any:
        return self.s._run(function, *args)

    def _check_live(self, request_id: str) -> dict[str, Any]:
        # Resume ordering: a closed/deleted/inactive request never gets late results.
        if not self.s._exists(request_id):
            raise StyleMateError("not_found")
        snapshot = self.s._snapshot(request_id)
        if snapshot["request"]["status"] != "open" or self.s._journal.active() != request_id:
            raise StyleMateError("stale_context")
        return snapshot

    def sources(self, request_id: str, feedback_ref: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
        def run() -> tuple[list[dict[str, Any]], dict[str, str]]:
            from ..consumer_state import canonical
            snapshot = self._check_live(request_id)
            feedback = next(f for f in snapshot["feedback"] if f["id"] == feedback_ref["id"])
            if feedback["reaction"] == "question_skipped":
                return [], {}
            refs = {r["id"] for r in feedback["evidence_refs"]}
            sources, aliases = [], {}
            for evidence in snapshot["evidence"]:
                if evidence["id"] not in refs or evidence["kind"] not in ("user_text", "image_selection"):
                    continue
                alias = f"e{len(sources) + 1:03}"
                aliases[alias] = evidence["id"]
                content = evidence["quote"]
                if evidence["selection"]:
                    selection = evidence["selection"]
                    product = self.s._catalog.get_product_map(selection["product_id"])
                    content = canonical({"target_id": selection["target_id"], "product_assertions": product["assertions"],
                                         "part_ref": selection["part_ref"], "reason": None})
                sources.append({"source_id": alias, "kind": evidence["kind"], "content": content, "selector": evidence["selector"]})
            return sources, aliases
        return self._db(run)

    def record_extraction(self, request_id: str, command_id: str, feedback_ref: dict[str, Any],
                          result: Any, error: StyleMateError | None) -> None:
        def run() -> None:
            from ..app import _error
            self._check_live(request_id)
            key = hashlib.sha256(f"graph-parse-v2:{feedback_ref['id']}:{type(self.s.gateway).__name__}:"
                                 f"{getattr(self.s.gateway, 'model', 'injected')}".encode()).hexdigest()
            if error is None:
                self.s._apply(request_id, self.s._step(command_id, "graph-extraction"), [{"op": "record_extraction",
                    "feedback_ref": feedback_ref, "extraction_key": key, "result": result, "error": None}])
                return
            public = _error(error)
            if public["code"] not in V1_ERROR_CODES:
                public = _error(StyleMateError("provider_error"))
            self.s._apply(request_id, self.s._step(command_id, "graph-extraction-failed"), [{"op": "record_extraction",
                "feedback_ref": feedback_ref, "extraction_key": key, "result": None, "error": public}])
        self._db(run)

    def long_term_memories(self, request_id: str) -> list[dict[str, Any]]:
        return self._db(self.long_term_now, request_id)

    def long_term_now(self, request_id: str) -> list[dict[str, Any]]:
        """Consented, confirmed, active long-term memories with their PI bindings (ADR 0015 decision 4)."""
        snapshot = self.s._snapshot(request_id)
        consented = {c["memory_id"] for c in snapshot["consents"] if c["status"] == "active"}
        result = []
        for m in snapshot["memories"]:
            if (m["scope"] != "long_term" or m["status"] != "active" or not m["confirmed"]
                    or m["consent_ref"] is None or m["id"] not in consented or m["kind"] == "situation"):
                continue
            bindings = [{"feature": b["feature"], "values": list(b["values"] or []), "polarity": b["polarity"]}
                        for b in snapshot["bindings"] if b["memory_id"] == m["id"] and b["domain"] == "PI"
                        and b["status"] in ("candidate", "active") and b["polarity"] in ("prefer", "avoid")]
            result.append({"memory_id": m["id"], "content": m["content"], "conditions": dict(m["conditions"]),
                           "garment_type": m["selector"]["garment_type"], "polarity": m["polarity"],
                           "bindings": bindings, "created_at": m["created_at"]})
        return result

    def products(self, *, raw: bool = False) -> list[dict[str, Any]]:
        return self._db(self.products_now, raw)

    def products_now(self, raw: bool = False) -> list[dict[str, Any]]:
        """Product views per request target (garment match), cached per catalog version."""
        def run() -> list[dict[str, Any]]:
            catalog = self.s._catalog
            version = catalog.current_versions([], [])["catalog_version"]
            key = f"{raw}:{version}:{sorted((t['target_id'], t['garment_type']) for t in self._targets)}"
            if key in self._cache:
                return self._cache[key]
            garments = {t['garment_type'] for t in self._targets}
            views = []
            for base in _catalog_base(catalog, version, raw, garments):
                record = base["record"]
                image, price = base["image"], record["raw_metadata"].get("price_amount")
                for target in self._targets:
                    if target["garment_type"] != record["garment_type"]:
                        continue
                    views.append({"product_id": record["product_id"], "target_id": target["target_id"],
                                  # B uses only the opaque version for shared candidate freshness checks, not PI content.
                                  "product_map_version": base["map_version"],
                                  "image_id": image["image_id"] if image else None,
                                  "image_version": base["image_version"],
                                  "facts": {a: list(v) for a, v in base["facts"].items()}, "absent_facts": record["raw_metadata"].get("absent_facts", {}), "price": price if type(price) is int else None,
                                  "gender": record["raw_metadata"].get("gender"),
                                  # PI v3 shapes (ordinal scores, colour Lab, price_krw) for answer reflection; None before v3.
                                  "v3": None if raw else record["raw_metadata"].get("pi_v3"),
                                  "title": record["title"], "description": record.get("description"),
                                      "brand": record["raw_metadata"].get("brand") or record["raw_metadata"].get("brand_text"),
                                      "url": record["source"].get("url"),
                                  **({"price": _raw_price(record["raw_metadata"])} if raw else {})})
            self._cache = {key: views}
            return views
        return run()

    def publish(self, request_id: str, command_id: str, turn: int, plan: dict[str, Any]) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            from ..consumer_state import canonical
            snapshot = self._check_live(request_id)
            cards, meta = [], []
            for position, card in enumerate(plan["cards"], 1):
                digest = hashlib.sha256(canonical({"request": request_id, "turn": turn, "target": card["target_id"],
                                                   "product": card["product_id"]}).encode()).hexdigest()
                candidate_id = "candidate-" + digest[:32]
                cards.append({"candidate_id": candidate_id, "target_id": card["target_id"], "product_id": card["product_id"],
                              "product_map_version": card["product_map_version"], "image_id": card["image_id"],
                              "image_version": card["image_version"], "position": position})
                meta.append({"candidate_id": candidate_id, "target_id": card["target_id"], "product_id": card["product_id"],
                             "slot": card["slot"], "facts": card["facts"]})
            catalog = self.s._catalog.current_versions(sorted({c["product_id"] for c in cards}),
                                                       sorted({c["image_id"] for c in cards if c["image_id"]}))
            axes = sorted({e["axis"] for focus in plan["exposures"].values() for e in focus})
            basis = self.s._basis(snapshot, refs=[]) | {"catalog": catalog}
            round_obj = self.s._store.publish_candidates(
                self.s.user_id, request_id, batch_id=self.s._step(command_id, f"graph-grid-{turn}"),
                plan={"cards": cards, "compared_features": [{"domain": "PI", "feature": a} for a in axes],
                      "questions": [], "basis": basis}, catalog_freshness=self.s._catalog)
            return {"set_id": round_obj["candidate_set_ref"]["id"], "round_id": round_obj["id"], "cards": meta}
        return self._db(run)


SHOW_HINT = re.compile(r"(그냥|이제|일단)\s*(보여|추천해)|보여\s*(줘|주세요)")
IMAGE_HINT = re.compile(r"사진으로|이미지로|사진\s*보여")
TEXT_HINT = re.compile(r"(말|글)로\s*(할게|하겠|답할)")
UNKNOWN_TERM = re.compile(r"뭐예요|뭐에요|뭔가요|뭐야|뭐지|무슨\s*뜻|어떤\s*뜻|그게\s*뭐|모르겠")


def text_hints(text: Any) -> dict[str, Any]:
    """Code-detected user-state facts for the question mode choice (3-mapping 7·8절). The text is not kept here."""
    if not isinstance(text, str) or not text.strip():
        return {}
    return {"text_len": len(text.strip()), "show": bool(SHOW_HINT.search(text)), "unknown_term": bool(UNKNOWN_TERM.search(text)),
            "mode_hint": "image" if IMAGE_HINT.search(text) else "text" if TEXT_HINT.search(text) else None}


def _ask_view(question: dict[str, Any] | None) -> dict[str, Any] | None:
    """Public question with image URLs for its photo options and base product."""
    view = questions.public(question)
    if not view:
        return None
    def url(item: dict[str, Any]) -> str | None:
        if not item.get("image_id"):
            return None
        return f"/api/images/{quote(item['image_id'], safe='')}?version={item['image_version']}"
    view["options"] = [o | ({"image_url": url(o)} if o.get("image_id") else {}) for o in view["options"]]
    if view.get("base"):
        view["base"] = view["base"] | {"image_url": url(view["base"])}
    view["base_choices"] = [c | {"image_url": url(c)} for c in view.get("base_choices", [])]
    return view


def _labels(service: Any) -> dict[str, str]:
    labels = {k: v["label_ko"] for k, v in service.registry.describe()["product_information"].items()}
    if grid_plan.ui_mode() == "chat":  # "핏(여유)" reads as "핏" on chips and answers (the gloss is for the dictionary)
        labels = {k: re.sub(r"\s*\(.*?\)", "", v) for k, v in labels.items()}
    return labels


def graph_view(service: Any, request_id: str) -> dict[str, Any] | None:
    intent = service._graph.intent(request_id)
    if intent is None:
        return None
    scope = it.scope_of(intent)
    labels = _labels(service)
    question = intent.get("route_question") or (intent["questions"][0]["text"] if intent["questions"] else None)
    last = intent["last_grid"] or {"set_id": None, "cards": []}
    if (it.condition(intent) in conditions.RESEARCH and intent.get("outcome") in ("question", "no_results")
            and not intent.get("pending_error")):
        last = {"set_id": None, "cards": []}  # Earlier cards remain history, not the active recommendation.
    prompt = intent["reason_prompt"]
    # Research L1/L2 never read score chips; L2 receives a separate canonical-state panel below.
    chips = [] if structured.on(intent) else [
        chip | {"value_label_ko": value_label(chip["feature"], chip["value"]), "evidence": _chip_evidence(intent, chip)}
        for chip in scoring.chips(intent, scope, labels)]
    shortlist = _shortlist_view(service, intent, last)
    clarify = intent.get("clarify") if prompt else None
    return {
        "outcome": intent["outcome"], "set_id": last["set_id"],
        **({'continued_from': intent['continued_from']} if intent.get('continued_from') else {}),
        "slots": {c["candidate_id"]: c["slot"] for c in last["cards"]},
        "chips": chips,
        "question": question,
        "reason_prompt": ({"axes": [{"feature": a, "label_ko": labels.get(a, a)} for a in _prompt_axes(intent, prompt)],
                           "question": clarify["question"] if clarify else None,
                           "options": [dict(o) for o in clarify["options"]] if clarify else None} if prompt else None),
        "hypotheses": [{"target_id": h["target_id"], "feature": h["axis"], "label_ko": labels.get(h["axis"], h["axis"]),
                        "values": h["values"], "reason": h["reason"],
                        # Phase 3: per-value keys for the dashed chip (tap = confirm L3, x = drop from this hypothesis)
                        "items": [{"value": v, "value_label_ko": value_label(h["axis"], v),
                                   "key": scoring.score_key(h["target_id"], scope, h["axis"], v)} for v in h["values"]]}
                       for h in intent["hypotheses"]],
        # Values the user named (update_pi / parse PI): shown as fixed chips, x releases them
        "said": [{"key": w["key"], "feature": b["feature"], "label_ko": labels.get(b["feature"], b["feature"]),
                  "values_ko": [value_label(b["feature"], v) for v in b["values"]], "polarity": w["polarity"],
                  "strength": w["strength"], "hard": it.wish_hard(w)}
                 for w in intent["wishes"] for b in w["pi"] if w["polarity"] in ("prefer", "avoid")]
                + [{"key": w["key"], "feature": "Price", "label_ko": labels.get("Price", "가격"), "values_ko": [_price_label(w["price"])],
                    "polarity": "prefer", "strength": "hard", "hard": True, "fixed": True} for w in intent["wishes"] if w.get("price")],
        "panel_dirty": bool(intent.get("panel_dirty")),
        "study_ui": it.condition(intent) in conditions.RESEARCH,
        "study_design": intent.get('study_design'),
        **({'understanding': understanding.view(intent, service.registry)} if structured.on(intent) and it.panel(intent) else {}),
        "situations": [{"key": s["key"], "value": s["value"], "raw": s["raw"]} for s in intent["situations"]],
        "converged": intent["converged"], "shortage": intent.get("shortage", False),
        "hidden_count": len(intent["hidden"]), "unresolved_hard_fea": intent["unresolved_hard_fea"],
        "turn": intent["turn"],
        # ADR 0015
        "gender": intent.get("gender"),
        "memory": {"chips": [dict(c) for c in intent.get("memory_chips", [])], "mode": intent.get("memory_mode", "normal"),
                   "links": [dict(l) for l in intent.get("links", [])],
                   "novelty_prompt": intent.get("novelty_prompt") == "ask",
                   "taste_prompt": dict(intent["taste_prompt"]) if intent.get("taste_prompt") else None},
        "summary": public_summary(service._graph.summary(request_id)),
        # jaehyun_work
        "value_labels": VALUE_LABELS_KO,
        "compare": bool(last.get("compare")),
        "shortlist": shortlist,
        "progress": {"turn": intent["turn"], "shortlist_count": len(shortlist), "converged": intent["converged"],
                     "ready": bool(intent["converged"] or (len(shortlist) >= READY_SHORTLIST and len(chips) >= READY_CHIPS))},
        "memory_notice": _memory_notice(intent),
        "musts": [{"quote": n["quote"], "content": n["content"]} for n in intent["fea_needs"] if n["strength"] == "hard"],
        "profile_rewrite": profile_rewrite_enabled(),
        "taste": _taste(service, request_id),
        # Question loop seam (graph/questions.py)
        "ask": _ask_view(intent.get("ask")),
        "question_loop": questions.loop_enabled(),
        # ADR 0022: this turn's result sentences (code templates) and PI-outside visual conditions (unchecked until VLM)
        "notices": [{"kind": n["kind"], "text": n["text"]} for n in intent.get("notices", [])],
        "visual_conditions": [{k: v.get(k) for k in ("id", "target_id", "target", "direction", "strength", "quote", "status")}
                              for v in intent.get("visual_conditions", [])],
        # ADR 0025 study condition: the screen hides the understanding panel in B and L1 (absent for the normal LUMI)
        **({"condition": it.condition(intent), "panel": it.panel(intent),
            # ADR 0030: three different shortlist products complete a research task (the user may go on)
            "study_done": conditions.study_done(intent.get("shortlist", []))} if it.condition(intent) else {}),
        # Phase 3 chat screen (STYLEMATE_UI=chat|grid): the request's conversation, newest last
        "ui": grid_plan.ui_mode(),
        "chat": _chat_view(service, intent),
        "final": _final_view(service, intent),
        # Proposed ADR 0027: said feelings and the feeling learned from photos (None off / in study conditions)
        "vibe": vibe.view(service._graph.vision_for(intent), intent, shortlist),
    }


def _final_view(service: Any, intent: dict[str, Any]) -> dict[str, Any] | None:
    """The decided product for the closing bubble: title, brand, price, link, image and confirmed facts."""
    try:
        snapshot = service._snapshot(intent["request_id"])
    except Exception:
        return None
    final = snapshot["request"].get("final_selection")
    if not final:
        return None
    product_id = final.get("product_id")
    if not product_id:
        card = next((c for c in (intent.get("last_grid") or {}).get("cards", []) if c["candidate_id"] == final.get("candidate_id")), None)
        product_id = card["product_id"] if card else None
    if not product_id:
        return None
    try:
        record = service._catalog.get_record(product_id)
    except Exception:
        return None
    meta = record["raw_metadata"]
    image = next((i for i in record["images"] if i["kind"] == "local"), None)
    # graph_view already runs on the DB thread: products_now() reads inline (products() would wait on itself)
    plain = it.condition(intent) == "B"
    view = next((v for v in service._graph_bridge.products_now(raw=plain) if v["product_id"] == product_id), None)
    facts = {a: [value_label(a, v) for v in vals] for a, vals in ((view or {}).get("facts") or {}).items()
             if a in ("Type", "Fit", "Color", "Tone", "Length", "Fabric", "Style")}
    return {"product_id": product_id, "title": record["title"], "brand": meta.get("brand") or meta.get("brand_text"),
            "price_krw": _raw_price(meta) if plain else (meta.get("pi_v3") or {}).get("price_krw") or meta.get("price_amount"),
            "url": record["source"].get("url"), "facts": facts,
            "image_url": f"/api/images/{quote(image['image_id'], safe='')}?version={(view or {}).get('image_version') or 1}" if image else None}


def _raw_price(meta: dict[str, Any]) -> int | float | None:
    value = meta.get("price_amount")
    if value is None and meta.get("currency") == "KRW":
        value = meta.get("price_text")
    return value if type(value) in (int, float) else None


def _price_label(price: dict[str, Any]) -> str:
    won = lambda v: f"{v // 10000}만원" if v % 10000 == 0 else f"{v:,}원"  # noqa: E731
    if price["op"] in ("lte", "lt"):
        return f"{won(price['max_krw'])} 이하"
    if price["op"] in ("gte", "gt"):
        return f"{won(price['min_krw'])} 이상"
    return f"{won(price['min_krw'])}~{won(price['max_krw'])}"


def _chat_view(service: Any, intent: dict[str, Any]) -> list[dict[str, Any]]:
    """Transcript bubbles with image URLs and titles. Cards keep their candidate IDs so the latest set stays clickable."""
    try:
        natural = service._graph.replies(intent["request_id"]) if natural_reply.enabled() else {}
    except Exception:
        natural = {}
    titles: dict[str, str] = {}
    brands: dict[str, str | None] = {}

    def title(product_id: str) -> str:
        if product_id not in titles:
            try:
                record = service._catalog.get_record(product_id)
                meta = record.get("raw_metadata") or {}
                titles[product_id] = record["title"]
                brands[product_id] = meta.get("brand") or meta.get("brand_text")
            except Exception:
                titles[product_id] = ""
        return titles[product_id]

    def url(item: dict[str, Any]) -> str | None:
        if not item.get("image_id"):
            return None
        return f"/api/images/{quote(item['image_id'], safe='')}?version={item['image_version']}"

    shortlist = {s["product_id"]: s for s in intent.get("shortlist", [])}
    try:
        rewindable = service._graph.snapshot_ids(intent["request_id"])
    except Exception:
        rewindable = set()
    result = []
    for entry in intent.get("chat", []):
        view = {k: v for k, v in entry.items() if k not in ("cards", "ask", "picks", "similar", "references")}
        if entry.get("references"):
            view["references"] = [{"product_id": s["product_id"], "title": title(s["product_id"]), "image_url": url(s)} for s in entry["references"]]
        if entry.get("similar"):  # "비슷한 옷 보기": the cards the user pointed at (not picked)
            items = entry["similar"] if isinstance(entry["similar"], list) else [entry["similar"]]
            view["similar"] = [{"product_id": s["product_id"], "title": title(s["product_id"]), "image_url": url(s)} for s in items]
        if entry.get("role") == "user":
            view["rewind"] = entry["id"] in rewindable  # "여기로 돌아가기" / "고치기" on this bubble
        if entry.get("cards"):
            view["cards"] = [{k: c.get(k) for k in ("candidate_id", "product_id", "target_id", "slot", "facts", "why")}
                             | {"title": title(c["product_id"]), "brand": brands.get(c["product_id"]), "image_url": url(c)}
                             for c in entry["cards"]]
        if entry.get("ask"):
            view["ask"] = _ask_view(entry["ask"])
        if entry.get("picks"):
            view["picks"] = [{"product_id": p, "title": title(p), "image_url": url(shortlist[p]) if p in shortlist else None}
                             for p in entry["picks"]]
        reply = natural.get(entry.get("id"))
        if reply and reply["status"] == "pending":
            view["natural"] = {"pending": True}
        elif reply and reply["status"] in ("ok", "fallback") and reply["text"]:
            view["natural"] = {"text": reply["text"]}
        result.append(view)
    if free_talk.enabled() and it.condition(intent) in (None, "L2"):
        try:
            result = free_talk.interleave(result, service._graph.talks(intent["request_id"]))
        except Exception:
            pass
    return result


def _taste(service: Any, request_id: str) -> list[dict[str, Any]]:
    """U5-a: consented long-term sentences with their situation, for the grouped 평소 취향 page."""
    try:
        memories = service._graph_bridge.long_term_now(request_id)
    except Exception:
        return []
    return [{"memory_id": m["memory_id"], "text": m["content"], "situation": " · ".join(m["conditions"].values()) or None}
            for m in reversed(memories)]


MAX_PROMPT_AXES = 3  # U2: the fallback question stays one line


def _prompt_axes(intent: dict[str, Any], prompt: dict[str, Any]) -> list[str]:
    """Fallback chips for reason_prompt: axes where every pick shares a value first, Fabric last, max 3."""
    cards = [c for c in (intent["last_grid"] or {}).get("cards", []) if c["candidate_id"] in set(prompt["selected"])]

    def shared(axis: str) -> bool:
        sets = [set(c["facts"].get(axis) or []) for c in cards]
        return bool(sets) and bool(set.intersection(*sets))
    ranked = sorted(prompt["axes"], key=lambda a: (not shared(a), a in scoring.IMAGE_BLIND_AXES, prompt["axes"].index(a)))
    return ranked[:MAX_PROMPT_AXES]


def _chip_evidence(intent: dict[str, Any], chip: dict[str, Any]) -> dict[str, int] | None:
    """F11: "고르신 6장 중 5장이 여유 핏" from the request's pick history; None without history."""
    picks = [p for p in intent.get("pick_history", []) if p["target_id"] == chip["target_id"] and p["facts"].get(chip["feature"])]
    if not picks:
        return None
    return {"with": sum(chip["value"] in p["facts"][chip["feature"]] for p in picks), "of": len(picks)}


def _shortlist_view(service: Any, intent: dict[str, Any], last: dict[str, Any]) -> list[dict[str, Any]]:
    """F8: every pick of the request with its image, title and the candidate ID when it is on screen."""
    on_screen = {(c["product_id"], c["target_id"]): c["candidate_id"] for c in last["cards"]}
    result = []
    for item in intent.get("shortlist", []):
        try:
            record = service._catalog.get_record(item["product_id"])
        except Exception:
            continue
        image_url = None
        if item["image_id"] and any(i["image_id"] == item["image_id"] and i["kind"] == "local" for i in record["images"]):
            image_url = f"/api/images/{quote(item['image_id'], safe='')}?version={item['image_version']}"
        meta = record["raw_metadata"]
        result.append({"product_id": item["product_id"], "target_id": item["target_id"], "title": record["title"],
                       "turn": item["turn"], "image_url": image_url,
                       "candidate_id": on_screen.get((item["product_id"], item["target_id"])),
                       # Phase 3 detail sheet: brand, price, link
                       "brand": meta.get("brand") or meta.get("brand_text"),
                       "price_krw": _raw_price(meta) if it.condition(intent) == "B" else
                           (meta.get("pi_v3") or {}).get("price_krw") or meta.get("price_amount"),
                       "url": record["source"].get("url")})
    return result


def _memory_notice(intent: dict[str, Any]) -> dict[str, Any] | None:
    """F10: on the first memory-applied grid, which consented memories shaped it and where they came from."""
    chips = [c for c in intent.get("memory_chips", []) if c["enabled"]]
    if not chips or intent["turn"] > 1:
        return None
    by_id = {m["memory_id"]: m for m in intent.get("lt_memories", [])}
    sources = []
    for chip in chips:
        conditions = (by_id.get(chip["memory_id"]) or {}).get("conditions") or {}
        label = " · ".join(conditions.values()) if chip["kind"] == "situation" and conditions else None
        if label not in sources:
            sources.append(label)
    return {"lines": [c["text"] for c in chips][:3], "situations": [s for s in sources if s],
            "baseline": None in sources, "mode": intent.get("memory_mode", "normal")}


def public_summary(summary: dict[str, Any] | None) -> dict[str, Any] | None:
    if summary is None:
        return None
    return {"status": summary["status"], "situation_label": summary.get("situation_label"),
            "proposals": [{"id": p["id"], "text": p["text"], "suggested": "baseline" if p["baseline"] else
                           ("situation" if summary.get("conditions") else "baseline"), "source": p["source"]}
                          for p in summary.get("proposals", [])],
            "saved": summary.get("saved", []), "profile": summary.get("profile"),
            "profile_view": summary.get("profile_view")}


def _valid_liked(liked: dict[str, Any], cards: dict[str, dict[str, Any]], selected: set[str]) -> bool:
    """Liked axes per selected card: each must be a known PI axis on that card."""
    from .hypotheses import NON_HYPOTHESIS_AXES
    for candidate_id, axes in liked.items():
        if candidate_id not in selected or not isinstance(axes, list) or len(axes) > 8:
            return False
        if len(set(map(str, axes))) != len(axes) or not all(isinstance(a, str) for a in axes):
            return False
        facts = cards[candidate_id]["facts"]
        if any(a not in facts or a in NON_HYPOTHESIS_AXES for a in axes):
            return False
    return True


def run_turn(service: Any, request_id: str, command_id: str, event: dict[str, Any]) -> None:
    """Start one graph turn on the model executor; the UI polls state."""
    snapshot = service._snapshot(request_id)
    targets = snapshot["request"]["targets"]
    service._graph_bridge._targets = targets
    event = event | {"command_id": command_id}

    def calculate() -> dict[str, Any]:
        return service._graph.run_turn(request_id, targets, event)

    def apply_result(future: Any) -> None:
        intent = future.result()
        outcome = intent["outcome"]
        if intent["pending_error"]:
            service._journal.set_operation(request_id, "interpretation_pending", intent["pending_error"])
        elif outcome in ("no_results", "hidden_empty"):
            service._journal.set_operation(request_id, "no_results")
        elif outcome == "stale":
            service._journal.set_operation(request_id, "stale", "stale_context")
        elif outcome == "error":
            service._journal.set_operation(request_id, "error", "storage_failed")
        else:
            service._journal.set_operation(request_id, "idle")
            if outcome == "grid" and natural_reply.enabled():
                entry, _ = natural_reply.latest_cards_entry(intent)
                if entry and entry["id"] not in service._graph.replies(request_id):
                    service._graph.put_reply(request_id, entry["id"], "pending")
                    service._models.submit(write_reply, service, request_id, entry["id"])

    service._submit_model(request_id, calculate, apply_result)


def write_reply(service: Any, request_id: str, entry_id: str) -> None:
    """Final LUMI: the sentence above the products just shown (graph/reply.py). Runs after the turn on the model
    thread; the screen shows the cards first and polls until this is done. Any failure keeps the template reply."""
    try:
        intent = service._graph.intent(request_id)
        entry, user = natural_reply.latest_cards_entry(intent or {})
        if not intent or not entry or entry["id"] != entry_id:
            service._graph.put_reply(request_id, entry_id, "skipped")
            return

        def gather() -> tuple[dict, dict, list[str], set[str]]:
            views = {(v["product_id"], v["target_id"]): v for v in service._graph_bridge.products_now()}
            ids = {c["product_id"] for c in entry["cards"]} | {s["product_id"] for s in intent.get("shortlist") or []}
            titles = {}
            for pid in ids:
                try:
                    record = service._catalog.get_record(pid)
                    meta = record.get("raw_metadata") or {}
                    titles[pid] = (record["title"], meta.get("brand") or meta.get("brand_text"))
                except Exception:
                    titles[pid] = ("", None)
            try:
                prefs = [i.get("chip_label") or i.get("label") for i in understanding.view(intent, service.registry)["items"]]
            except Exception:
                prefs = []
            return views, titles, [p for p in prefs if p], natural_reply.vocabulary(service.registry)
        views, titles, prefs, words = service._graph_bridge._db(gather)
        data = natural_reply.payload(intent, entry, user, views, titles, prefs)
        raw = service._graph.bridge.complete(natural_reply.INSTRUCTIONS, data, natural_reply.SCHEMA)
        text = natural_reply.check((raw or {}).get("message"), data, words)
        if not text:  # one more try, told what went wrong; the final app never leaves the products without a word
            raw = service._graph.bridge.complete(natural_reply.INSTRUCTIONS, {**data, "rewrite": natural_reply.REWRITE},
                                                 natural_reply.SCHEMA)
            text = natural_reply.check((raw or {}).get("message"), data, words)
        status = "ok" if text else "rejected"
        if not text and natural_reply.app():
            text, status = natural_reply.fallback(user), "fallback"
        service._graph.put_reply(request_id, entry_id, status, text)
    except Exception:
        try:
            service._graph.put_reply(request_id, entry_id, "failed")
        except Exception:
            pass


# ---- ADR 0015 end summary ------------------------------------------------------------
def _evidence_for(service: Any, snapshot: dict[str, Any], proposal: dict[str, Any],
                  facts: dict[str, dict[str, list[str]]]) -> list[dict[str, Any]]:
    """Evidence refs that back one proposal. Image evidence comes from ONE candidate set
    (the latest where the user picked a product with these values), so the closed-session
    review can show its comparison basis."""
    from ..app import _ref
    by_id = {e["id"]: e for e in snapshot["evidence"]}
    if proposal["evidence_ids"]:
        return [_ref("evidence", by_id[i]) for i in proposal["evidence_ids"] if i in by_id][:64]
    picks = [e for e in snapshot["evidence"] if e["kind"] == "image_selection" and e["selection"]]

    def matches(e: dict[str, Any]) -> bool:
        product = e["selection"]["product_id"]
        if proposal["source"] == "final":
            return product == proposal.get("product_id")
        return all(set(values) & set(facts.get(product, {}).get(axis) or []) for axis, values in proposal["pi"])

    hits = [e for e in picks if matches(e)]
    if not hits:
        return []
    latest = hits[-1]["selection"]["candidate_set_ref"]["id"]
    return [_ref("evidence", e) for e in hits if e["selection"]["candidate_set_ref"]["id"] == latest][:64]


def _prepare(service: Any, snapshot: dict[str, Any]) -> dict[str, Any]:
    request_id = snapshot["request"]["id"]
    if snapshot["request"]["status"] != "open":
        raise StyleMateError("request_closed")
    intent = service._graph.intent(request_id)
    if intent is None:
        raise StyleMateError("stale_context")
    service._graph_bridge._targets = snapshot["request"]["targets"]
    views = service._graph_bridge.products_now()
    facts = {v["product_id"]: v["facts"] for v in views}
    final = None
    chosen = snapshot["request"]["final_selection"]
    if chosen:
        view = next((v for v in views if v["product_id"] == chosen["product_id"] and v["target_id"] == chosen["target_id"]), None)
        if view:
            final = {"product_id": view["product_id"], "target_id": view["target_id"], "facts": view["facts"]}
    items = []
    for proposal in ([] if it.condition(intent) else mem.proposals(intent, final, _labels(service))):
        refs = _evidence_for(service, snapshot, proposal, facts)
        if refs:
            items.append(proposal | {"source_refs": refs})
    for index, item in enumerate(items, 1):
        item["id"] = f"p{index}"
    conditions = mem.situation_conditions(intent)
    summary = {"status": "polishing" if items else "draft", "proposals": items, "conditions": conditions,
               "situation_label": mem.situation_label(intent), "saved": [], "profile": None, "profile_view": None}
    service._graph.put_summary(request_id, summary)
    if items:
        _polish(service, request_id, items, summary["situation_label"])
    return summary


def _polish(service: Any, request_id: str, items: list[dict[str, Any]], situation: str | None) -> None:
    """F2: the model rewrites each code-built sentence from its materials. Saving waits for this;
    a failure or a sentence that drops a value keeps the rule sentence (fake provider: always)."""
    labels = _labels(service)

    def calculate() -> dict[str, str]:
        payload = polish_payload(items, situation, labels)
        raw = service.gateway.complete(POLISH_INSTRUCTIONS, payload, polish_schema())
        return validate_polish(raw, items)

    def apply_result(future: Any) -> None:
        summary = service._graph.summary(request_id)
        if summary is None or summary["status"] != "polishing":
            return
        try:
            texts = future.result()
        except Exception:
            texts = {}
        for proposal in summary["proposals"]:
            if proposal["id"] in texts:
                proposal["text"] = texts[proposal["id"]]
        summary["status"] = "draft"
        service._graph.put_summary(request_id, summary)
        service._journal.set_operation(request_id, "idle")

    service._submit_model(request_id, calculate, apply_result)


def _accept(service: Any, request_id: str, command_id: str, purpose: str, memory_ref: dict[str, Any],
            step: str) -> dict[str, Any]:
    """Issue the server display for a memory and record the user's accept on it (existing contract)."""
    snapshot = service._snapshot(request_id)
    display_id = service._prepare_review(snapshot, {"purpose": purpose, "subject_refs": [memory_ref], "proposed_text": None},
                                         service._step(command_id, step + "-display"))
    display_ref = {"type": "display", "id": display_id, "version": 1}
    return service._store.record_user_event(service.user_id, request_id, command_id=service._step(command_id, step + "-event"),
                                            display_ref=display_ref, purpose=purpose, expected=service._expected(snapshot))


def _current(service: Any, request_id: str, memory_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from ..app import _ref
    snapshot = service._snapshot(request_id)
    memory = next(m for m in snapshot["memories"] if m["id"] == memory_id)
    bindings = [b for b in snapshot["bindings"] if b["memory_id"] == memory_id and b["status"] in ("candidate", "active")]
    return _ref("memory", memory), [_ref("binding", b) for b in bindings]


def _save(service: Any, snapshot: dict[str, Any], choices: list[dict[str, Any]], command_id: str) -> None:
    """Chosen sentences -> short-term memory -> end -> content confirmation -> future-reuse consent.

    One end-summary button is the user's confirmation AND consent for that exact
    sentence (ADR 0015 decision 6); every step still goes through the store's
    display/event proofs, so the storage contract is unchanged.
    """
    request_id = snapshot["request"]["id"]
    summary = service._graph.summary(request_id)
    if snapshot["request"]["status"] != "open" or not summary or summary["status"] != "draft":
        raise StyleMateError("stale_context")
    by_id = {p["id"]: p for p in summary["proposals"]}
    picked = []
    for choice in choices:
        if (not isinstance(choice, dict) or set(choice) != {"id", "choice"} or choice["id"] not in by_id
                or choice["choice"] not in ("baseline", "situation", "skip")
                or (choice["choice"] == "situation" and not summary["conditions"])):
            raise StyleMateError("invalid_input")
        if choice["choice"] != "skip":
            picked.append((by_id[choice["id"]], choice["choice"]))
    targets = {t["target_id"]: t for t in snapshot["request"]["targets"]}
    actions = []
    for proposal, scope in picked:
        garment = targets[proposal["target_id"]]["garment_type"] if proposal["target_id"] in targets else None
        content = {"kind": "preference", "content": proposal["text"], "fact": None,
                   "selector": {"garment_type": garment, "slot_id": None},
                   "conditions": dict(summary["conditions"]) if scope == "situation" else {},
                   "polarity": proposal["polarity"], "strength": "soft", "valid_from": None, "valid_until": None}
        specs = [{"domain": "PI", "feature": axis, "values": list(values), "match": "any",
                  "polarity": proposal["polarity"], "strength": "soft"} for axis, values in proposal["pi"]]
        actions.append({"op": "create", "memory": content, "source_refs": proposal["source_refs"], "bindings": specs,
                        "confirmation_event_ref": None, "consent_event_ref": None})
    created = []
    if actions:
        receipt = service._apply(request_id, service._step(command_id, "summary-create"), actions)
        created = [r["id"] for r in receipt["changed_refs"] if r["type"] == "memory"]
    service._apply(request_id, service._step(command_id, "summary-end"), [{"op": "end_request"}])
    service._jobs.pop(request_id, None)
    service._journal.clear_operation(request_id)
    saved = []
    for index, memory_id in enumerate(created):
        tag = f"summary-{index}"
        memory_ref, _ = _current(service, request_id, memory_id)
        event = _accept(service, request_id, command_id, "confirm_content", memory_ref, tag + "-confirm")
        service._apply(request_id, service._step(command_id, tag + "-confirm"), [{"op": "confirm", "memory_id": memory_id,
            "expected_version": memory_ref["version"], "confirmation_event_ref": event, "binding_confirmations": []}])
        memory_ref, binding_refs = _current(service, request_id, memory_id)
        if binding_refs:
            event = _accept(service, request_id, command_id, "confirm_bindings", memory_ref, tag + "-bindings")
            service._apply(request_id, service._step(command_id, tag + "-bindings"), [{"op": "confirm_bindings",
                "memory_id": memory_id, "expected_version": memory_ref["version"], "confirmation_event_ref": event,
                "binding_confirmations": binding_refs}])
            memory_ref, _ = _current(service, request_id, memory_id)
        event = _accept(service, request_id, command_id, "future_reuse", memory_ref, tag + "-consent")
        service._apply(request_id, service._step(command_id, tag + "-consent"), [{"op": "promote", "memory_id": memory_id,
            "expected_version": memory_ref["version"], "consent_event_ref": event}])
        saved.append(picked[index][0]["text"])
    memories = service._graph_bridge.long_term_now(request_id)
    rewrite = bool(saved) and profile_rewrite_enabled()
    summary |= {"status": "saved", "saved": saved, "profile_view": mem.profile_view(memories),
                "profile": {"status": "running" if rewrite else "skipped", "changes": []}}
    service._graph.put_summary(request_id, summary)
    if rewrite:
        _rewrite_profile(service, request_id, memories)


def _rewrite_profile(service: Any, request_id: str, memories: list[dict[str, Any]]) -> None:
    """LLM rewrites the consented memories into a short profile; only changed lines are re-asked."""
    def calculate() -> list[dict[str, Any]]:
        raw = service.gateway.complete(mem.PROFILE_INSTRUCTIONS, mem.profile_payload(memories), mem.profile_schema())
        return mem.validate_profile(raw, memories)

    def apply_result(future: Any) -> None:
        summary = service._graph.summary(request_id)
        if summary is None:
            return
        try:
            changes = future.result()
            summary["profile"] = {"status": "ready" if changes else "unchanged", "changes": changes}
        except Exception:
            summary["profile"] = {"status": "unavailable", "changes": []}
        service._graph.put_summary(request_id, summary)
        service._journal.set_operation(request_id, "idle")

    service._submit_model(request_id, calculate, apply_result)


def _profile(service: Any, snapshot: dict[str, Any], choices: list[dict[str, Any]], command_id: str) -> None:
    """Accepted profile lines replace their long-term memory; the original is kept as superseded."""
    from ..app import _ref
    request_id = snapshot["request"]["id"]
    summary = service._graph.summary(request_id)
    profile = (summary or {}).get("profile") or {}
    if profile.get("status") != "ready":
        raise StyleMateError("stale_context")
    changes = {c["memory_id"]: c for c in profile["changes"]}
    for choice in choices:
        if (not isinstance(choice, dict) or set(choice) != {"id", "choice"} or choice["id"] not in changes
                or choice["choice"] not in ("accept", "keep")):
            raise StyleMateError("invalid_input")
    for index, choice in enumerate(c for c in choices if c["choice"] == "accept"):
        change = changes[choice["id"]]
        snap = service._snapshot(request_id)
        memory = next((m for m in snap["memories"] if m["id"] == change["memory_id"] and m["status"] == "active"), None)
        if memory is None:
            raise StyleMateError("stale_context")
        content = {k: memory[k] for k in c.MemoryContent.__required_keys__} | {"content": change["text"]}
        specs = [{k: b[k] for k in c.PIBindingSpec.__required_keys__} if b["domain"] == "PI"
                 else {k: b[k] for k in c.FEABindingSpec.__required_keys__}
                 for b in snap["bindings"] if b["memory_id"] == memory["id"] and b["status"] in ("candidate", "active")]
        memory_ref = _ref("memory", memory)
        subjects = [memory_ref] + list(memory["source_refs"])
        meaning = content | {"scope": "long_term"}
        events = []
        for purpose, refs in (("replace", subjects), ("future_reuse", [memory_ref])):
            display = service._store.issue_display(service.user_id, request_id, purpose=purpose,
                snapshot={"meaning": meaning, "bindings": specs, "subject_refs": refs}, basis=service._basis(snap, refs=refs))
            events.append(service._store.record_user_event(service.user_id, request_id,
                command_id=service._step(command_id, f"profile-{index}-{purpose}"), display_ref=_ref("display", display),
                purpose=purpose, expected=service._expected(snap)))
        service._apply(request_id, service._step(command_id, f"profile-{index}"), [{"op": "replace", "memory_id": memory["id"],
            "expected_version": memory["version"], "memory": content, "bindings": specs, "source_refs": list(memory["source_refs"]),
            "confirmation_event_ref": events[0], "consent_event_ref": events[1]}])
    memories = service._graph_bridge.long_term_now(request_id)
    summary["profile"] = {"status": "done", "changes": []}
    summary["profile_view"] = mem.profile_view(memories)
    service._graph.put_summary(request_id, summary)


def summary_command(service: Any, snapshot: dict[str, Any], command: dict[str, Any], command_id: str) -> None:
    action = command["action"]
    if action["step"] not in ("prepare", "save", "profile") or not isinstance(action["choices"], list) or len(action["choices"]) > 40:
        raise StyleMateError("invalid_input")
    if action["step"] == "prepare":
        if action["choices"]:
            raise StyleMateError("invalid_input")
        _prepare(service, snapshot)
    elif action["step"] == "save":
        _save(service, snapshot, action["choices"], command_id)
    else:
        _profile(service, snapshot, action["choices"], command_id)


ADJUST_ACTIONS = ("pin", "unpin", "remove", "unhide", "reason", "memory_off", "memory_on", "differ", "memory_full",
                  "novelty_yes", "novelty_no", "taste_yes", "taste_no", "link_off", "link_on",
                  "reason_skip", "shortlist_remove", "shortlist_compare", "visual_remove", "set_base", "confirm", "hyp_drop",
                  "said_remove", "said_hard", "said_soft", "rewind", "vibe_reset", "vibe_text_off") + understanding.ACTIONS


def handle_command(service: Any, snapshot: dict[str, Any], command: dict[str, Any], command_id: str) -> bool:
    """Run a graph-mode command for an open shopping request. Return False to fall back to legacy."""
    action = command["action"]
    op = action["op"]
    request_id = snapshot["request"]["id"]
    if snapshot["request"]["mode"] != "shopping":
        return False
    if op in ("product_action", "submit_feedback", "grid_feedback", "explore", "adjust_intent", "retry_extraction", "graph_summary",
              "answer_question") and request_id in service._jobs:
        raise StyleMateError("context_blocked")
    if op == "product_action":
        intent = service._graph.intent(request_id)
        ids, operation, text = action['product_ids'], action['operation'], action['text']
        if (not intent or not isinstance(ids,list) or not ids or len(ids)>8
                or not all(isinstance(pid,str) and pid in conversation.seen(intent) for pid in ids)
                or len(set(ids))!=len(ids) or operation not in ('save','unsave','request')
                or (operation=='request' and (not isinstance(text,str) or not text.strip() or len(text)>4000))
                or (operation!='request' and text is not None)):
            raise StyleMateError('invalid_input')
        if operation!='request':
            run_turn(service,request_id,command_id,{'type':'save','product_ids':ids,'remove':operation=='unsave'})
        else:
            if service._latest_pending(snapshot):raise StyleMateError('context_blocked')
            receipt=service._apply(request_id,service._step(command_id,'intake'),[{
                'op':'submit_feedback','round_id':None,'candidate_set_id':None,'reaction':'text_only',
                'selections':[],'text':text,'question_id':None}],command['expected'])
            run_turn(service,request_id,command_id,{'type':'feedback','feedback_ref':service._feedback_ref(receipt),
                'grid':None,'chat_text':text,'product_references':ids,'hints':text_hints(text)})
        return True
    if op == "submit_feedback":
        if service._latest_pending(snapshot):
            raise StyleMateError("context_blocked")
        receipt = service._apply(request_id, service._step(command_id, "intake"), [action], command["expected"])
        run_turn(service, request_id, command_id, {"type": "feedback", "feedback_ref": service._feedback_ref(receipt),
                                                   "grid": None, "answers_question": action["question_id"] is not None,
                                                   "chat_text": action["text"] if isinstance(action["text"], str) else None,
                                                   "novel_hint": bool(action["text"] and mem.NOVEL_HINT.search(action["text"])),
                                                   "hints": text_hints(action["text"])})
        return True
    if op == "grid_feedback":
        intent = service._graph.intent(request_id)
        last = intent["last_grid"] if intent else None
        if not last or last["set_id"] != action["candidate_set_id"]:
            raise StyleMateError("stale_context")
        by_id = {c["candidate_id"]: c for c in last["cards"]}
        shown = set(by_id)
        if (not isinstance(action["selections"], list) or any(not isinstance(s, dict)
                or set(s) != {"candidate_id", "target_id", "part_ref"}
                or not isinstance(s["candidate_id"], str) or not isinstance(s["target_id"], str)
                for s in action["selections"])):
            raise StyleMateError("invalid_input")
        selected = [s["candidate_id"] for s in action["selections"]]
        liked = action.get("liked", {})
        raw = action["similar"]  # one candidate (grid screen) or the checked cards (chat "담지 않고 비슷한 옷 보기")
        similar = [] if raw is None else [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else None
        if (similar is None or len(similar) > 8 or len(set(map(str, similar))) != len(similar)
                or not all(isinstance(c, str) and c in shown for c in similar)):
            raise StyleMateError("invalid_input")
        if (not isinstance(action["dislikes"], list) or not set(action["dislikes"]) <= shown or not set(selected) <= shown
                or not isinstance(action["all_bad"], bool)
                or len(action["selections"]) > 8 or not isinstance(liked, dict) or not _valid_liked(liked, by_id, set(selected))):
            raise StyleMateError("invalid_input")
        mode, references = action.get("mode", "browse"), action.get("references", [])
        if (mode not in ("browse", "request", "save") or not isinstance(references, list)
                or not all(isinstance(cid, str) and cid in shown for cid in references)
                or len(references) > 8 or len(set(references)) != len(references)):
            raise StyleMateError("invalid_input")
        if mode == "request" and (not references or selected or similar or action["all_bad"] or action["dislikes"]
                                   or not isinstance(action["text"], str) or not action["text"].strip()):
            raise StyleMateError("invalid_input")
        if references and mode != "request":
            raise StyleMateError("invalid_input")
        if mode == "save":
            if not selected or action["text"] or references or similar or action["all_bad"] or action["dislikes"] or liked or any(s["part_ref"] is not None for s in action["selections"]):
                raise StyleMateError("invalid_input")
            if len(set(selected)) != len(selected) or any(s["target_id"] != by_id[s["candidate_id"]]["target_id"] for s in action["selections"]):
                raise StyleMateError("invalid_input")
            run_turn(service, request_id, command_id, {"type": "save", "candidate_ids": selected})
            return True
        # Earlier picks shown again (slot "kept") are carried, not re-recorded as new evidence.
        fresh = [s for s in action["selections"] if by_id[s["candidate_id"]].get("slot") != "kept"]
        if action["all_bad"] and fresh:
            raise StyleMateError("invalid_input")
        text = action["text"] if isinstance(action["text"], str) and action["text"].strip() else None
        # "이건 별로야 다른 스타일로" with nothing picked rejects the screen: the same turn as the 다 별로 button
        all_bad = action["all_bad"] or bool(text and not fresh and not selected and not references and not similar
                                            and not action["dislikes"] and conversation.rejects_shown(text))
        feedback_ref = None
        if fresh or text or action["all_bad"]:
            if service._latest_pending(snapshot):
                raise StyleMateError("context_blocked")
            reaction = "selected" if fresh else "none" if action["all_bad"] else "text_only"
            receipt = service._apply(request_id, service._step(command_id, "intake"), [{
                "op": "submit_feedback", "round_id": action["round_id"], "candidate_set_id": action["candidate_set_id"],
                "reaction": reaction, "selections": fresh, "text": text, "question_id": action["question_id"]}],
                command["expected"])
            feedback_ref = service._feedback_ref(receipt)
        run_turn(service, request_id, command_id, {"type": "feedback", "feedback_ref": feedback_ref,
            "answers_question": bool(text), "chat_text": text, "novel_hint": bool(text and mem.NOVEL_HINT.search(text)), "hints": text_hints(text),
            "grid": {"set_id": action["candidate_set_id"], "selected": selected,
            "dislikes": list(action["dislikes"]), "similar": similar, "all_bad": all_bad,
            "liked": {cid: list(axes) for cid, axes in liked.items() if axes}, "references": references}})
        return True
    if op == "graph_summary":
        summary_command(service, snapshot, command, command_id)
        return True
    if op == "adjust_intent":
        if action["action"] in understanding.ACTIONS:
            understanding.validate_command(service._graph.intent(request_id) or {}, action, service.registry)
        elif it.condition(service._graph.intent(request_id) or {}) == 'L2' and action['action'] in (
                'pin','unpin','remove','said_remove','said_hard','said_soft','visual_remove','confirm','hyp_drop','vibe_reset','vibe_text_off'):
            raise StyleMateError('invalid_input', '현재 패널의 수정 기능을 사용해 주세요.')
        elif 'edit' in action:
            raise StyleMateError('invalid_input')
        if action["action"] not in ADJUST_ACTIONS:
            raise StyleMateError("invalid_input")
        if action["action"] in ("memory_off", "memory_on"):
            intent = service._graph.intent(request_id)
            if not intent or not any(c["memory_id"] == action["key"] for c in intent["memory_chips"]):
                raise StyleMateError("invalid_input")
        if action["action"] == "rewind":
            if snapshot["request"].get("final_selection") or grid_plan.ui_mode() != "chat":
                raise StyleMateError("invalid_input")
            if action["key"] not in service._graph.snapshot_ids(request_id):
                raise StyleMateError("invalid_input")
        if action["action"] in ("shortlist_remove", "shortlist_compare"):
            intent = service._graph.intent(request_id)
            shortlist = (intent or {}).get("shortlist", [])
            if not shortlist or ((action["action"] == "shortlist_remove" or action["key"] is not None)
                                 and not any(s["product_id"] == action["key"] for s in shortlist)):
                raise StyleMateError("invalid_input")
        run_turn(service, request_id, command_id, {"type": "adjust", "action": action["action"], "key": action["key"],
                                                   "feature": action["feature"], **({"edit": action["edit"]} if "edit" in action else {})})
        return True
    if op == "answer_question":
        intent = service._graph.intent(request_id)
        answer = {k: action[k] for k in ("question_id", "choice", "option_ids", "switch_to")}
        if "strengths" in action:
            answer["strengths"] = action["strengths"]
        if not intent or not questions.valid_answer(intent.get("ask"), answer):
            raise StyleMateError("invalid_input")
        run_turn(service, request_id, command_id, {"type": "answer", "answer": answer})
        return True
    if op == "explore":
        run_turn(service, request_id, command_id, {"type": "explore"})
        return True
    if op == "retry_extraction":
        run_turn(service, request_id, command_id, {"type": "feedback", "feedback_ref": action["feedback_ref"], "grid": None})
        return True
    if op == "respond_comparison":
        raise StyleMateError("invalid_input")
    if op == "select_final":
        intent = service._graph.intent(request_id)
        # ADR 0025 B: no hypothesis questions, so FEA hypotheses already count as "원함" and cannot block the pick.
        # ADR 0030 L1/L2: an unconfirmed reading never gates the end of a task (three shortlist items complete it).
        if intent and intent["unresolved_hard_fea"] and it.asks(intent) and not structured.on(intent):
            raise StyleMateError("context_blocked", "필수 기능 요구의 상품 근거를 먼저 확인하거나 조건을 조정해 주세요.")
        # F8: the final product comes from the shortlist (a displayed candidate of the current set).
        card = next((c for c in (intent or {}).get("last_grid", {}).get("cards", []) if c["candidate_id"] == action["candidate_id"]), None) if intent and intent.get("last_grid") else None
        in_shortlist = card is not None and any(s["product_id"] == card["product_id"] for s in intent.get("shortlist", []))
        if card is None or not (in_shortlist or grid_plan.ui_mode() == "chat"):  # chat: "이걸로 결정할게요" on a shown card
            raise StyleMateError("invalid_input")
        service._apply(request_id, service._step(command_id, "apply"), [action], command["expected"])
        service._jobs.pop(request_id, None)
        service._journal.clear_operation(request_id)
        return True
    return False


def start_info(action: dict[str, Any]) -> dict[str, Any]:
    """Validate ADR 0015 start options: gender filter and situation chip / free text."""
    gender = action.get("gender")
    if gender is not None and gender not in mem.GENDERS:
        raise StyleMateError("invalid_input")
    text = action["text"] if isinstance(action.get("text"), str) else ""
    condition = action.get("condition", study_condition())
    if condition is not None and condition not in it.CONDITIONS:
        raise StyleMateError("invalid_input")
    return {"gender": gender, "situation": mem.start_situation(action.get("situation")),
            "novel_hint": bool(mem.NOVEL_HINT.search(text)), "text": text.strip() or None, "condition": condition}


def study_condition() -> str | None:
    """Explicit server condition, or L2 for the final app; otherwise keep the legacy default."""
    value = os.environ.get("LUMI_STUDY_CONDITION", "").strip().upper()
    return value if value in it.CONDITIONS else 'L2' if free_talk.enabled() else None


def start(service: Any, request_id: str, command_id: str, feedback_ref: dict[str, Any] | None,
          info: dict[str, Any] | None = None) -> None:
    event = {"type": "feedback", "feedback_ref": feedback_ref, "grid": None} if feedback_ref else {"type": "explore"}
    info = info or {"gender": None, "situation": None, "novel_hint": False}
    event |= {"start": {"gender": info["gender"], "situation": info["situation"], "condition": info.get("condition")},
              "novel_hint": info["novel_hint"],
              "chat_text": info.get("text")}
    if info.get('continuation'):
        event['start']['continuation'] = info['continuation']
    run_turn(service, request_id, command_id, event)


__all__ = ["GraphBridge", "graph_view", "handle_command", "run_turn", "start", "start_info", "c"]
