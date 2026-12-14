"""Phase 4 (ADR 0026): SigLIP2 image and text embeddings for the chat engine.

Image vectors are computed once, offline (`scripts/build_image_embeddings.py`), and read here from one `.npz`
file (`STYLEMATE_IMAGE_EMBEDDINGS`). Text vectors (visual conditions, style words) need the SigLIP2 text tower at
run time; it loads lazily on first use and its vectors are cached per phrase.

Everything here is optional: without numpy, without the file, or without torch/transformers, `load()` returns None
and the engine ranks with PI facts only (the dependency-free core and `--provider fake` stay unchanged).

Three uses, all soft except an explicit must-condition:
- similarity: "비슷한 옷 보기" anchor and the picked images' centroid (cosine between image vectors);
- visual conditions ("큰 로고 없는"): a yes / no / unsure verdict per product from a pair of text prompts;
- describe_selection: when two or more picks share no PI value, the Style value closest to their centroid
  becomes a guess the user can confirm in the panel (no extra question, 2026-12-01).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable

YES, NO, UNSURE = "yes", "no", "unsure"
# Verdicts are relative to the pool: z = (gap - median) / std of the prompt-pair gap over the products checked.
# Calibrated 2026-12-01 on the 9,202-product catalog against its PI labels (ADR 0026): z >= 1.5 catches 85% of
# Stripe / 70% of Hood with precision 0.47 / 0.65; z <= 0 wrongly calls 1-10% of Stripe/Hood/Logo/Check "no"
# (25% of Zip/Buttons). Small details are weak; the labels themselves are partly model-filled.
YES_Z, NO_Z = 1.5, 0.0


class Vision:
    """Image vectors by image key, plus an optional text encoder (phrase -> unit vector)."""

    def __init__(self, keys: list[str], vectors: Any, model: str, text_encoder: Callable[[list[str]], Any] | None,
                 scale: float = 10.0) -> None:
        import numpy as np
        self.np = np
        self.model = model
        self.index = {k: i for i, k in enumerate(keys)}
        self.vectors = np.asarray(vectors, dtype=np.float32)
        self._encode = text_encoder
        self._text: dict[str, Any] = {}
        self.scale = scale  # SigLIP logit scale: turns a cosine gap into a probability between the two prompts

    @staticmethod
    def key(image_id: str | None, version: Any) -> str | None:
        return f"{image_id}@{version}" if image_id else None

    def vector(self, product: dict[str, Any]) -> Any | None:
        i = self.index.get(self.key(product.get("image_id"), product.get("image_version")) or "")
        return None if i is None else self.vectors[i]

    def centroid(self, products: list[dict[str, Any]]) -> Any | None:
        found = [v for v in (self.vector(p) for p in products) if v is not None]
        if not found:
            return None
        mean = self.np.mean(found, axis=0)
        norm = self.np.linalg.norm(mean)
        return mean / norm if norm else None

    def cosine(self, product: dict[str, Any], target: Any) -> float | None:
        v = self.vector(product)
        return None if v is None or target is None else float(v @ target)

    # ---- text ------------------------------------------------------------------------------------------
    def text(self, phrases: list[str]) -> list[Any] | None:
        if self._encode is None:
            return None
        missing = [p for p in phrases if p not in self._text]
        if missing:
            try:
                for phrase, vec in zip(missing, self._encode(missing)):
                    v = self.np.asarray(vec, dtype=self.np.float32)
                    self._text[phrase] = v / (self.np.linalg.norm(v) or 1.0)
            except Exception:
                return None
        return [self._text[p] for p in phrases]

    def verdicts(self, products: list[dict[str, Any]], present: str, absent: str) -> dict[str, str] | None:
        """product_id -> yes|no|unsure for "the image shows {present}" against "{absent}"."""
        vecs = self.text([present, absent])
        if vecs is None:
            return None
        pos, neg = vecs
        gaps = {}
        for product in products:
            v = self.vector(product)
            if v is not None:
                gaps[product["product_id"]] = float(v @ pos - v @ neg)
        out = {p["product_id"]: UNSURE for p in products}
        if len(gaps) < 2:
            return out
        values = self.np.array(list(gaps.values()))
        median, std = float(self.np.median(values)), float(values.std())
        if std <= 1e-9:
            return out
        for pid, gap in gaps.items():
            z = (gap - median) / std
            out[pid] = YES if z >= YES_Z else NO if z <= NO_Z else UNSURE
        return out

    def closest_word(self, centroid: Any, words: dict[str, str], margin: float = 0.01) -> str | None:
        """The value whose phrase is closest to the centroid, only when it clearly beats the runner-up."""
        if centroid is None or len(words) < 2:
            return None
        values = list(words)
        vecs = self.text([words[v] for v in values])
        if vecs is None:
            return None
        scored = sorted(((float(centroid @ t), v) for v, t in zip(values, vecs)), reverse=True)
        return scored[0][1] if scored[0][0] - scored[1][0] >= margin else None


def visual_prompts(condition: dict[str, Any]) -> tuple[str, str]:
    """English prompts for SigLIP2 (the agent gives `en`; the Korean target is the fallback, SigLIP2 is multilingual)."""
    thing = (condition.get("en") or condition.get("target") or "").strip()
    return f"a photo of clothing with {thing}", f"a photo of clothing without {thing}"


def style_prompt(value: str) -> str:
    return f"a photo of {value.lower()} style clothing"


# --- ADR 0030 L2: the visual complement of the structured core (shared by both structured conditions) ---------------------
# Four paths, each counted when it really contributed to a turn (conditions.VISUAL["paths"]):
#   similar           closeness to the "비슷한 옷" reference photos, or to the photos picked so far
#   feeling           a said feeling's visual description against product photos (ordering, and a PI reading)
#   no_common_pi      two or more picks without a shared PI value: the Style word closest to their photos
#   visual_condition  an out-of-PI look ("큰 로고 없는"): yes / no / unsure per product
# SigLIP never adds to a preference score. It orders products inside one state tier, judges looks with an explicit
# "unsure", and proposes hypotheses that stay unconfirmed until the user answers.

def coverage(vision: "Vision | None", products: list[dict[str, Any]]) -> tuple[list[tuple[str, str]], list[tuple[str, str]], bool]:
    """(catalog image versions, the ones with a vector, text encoder present) for conditions.readiness."""
    catalog = [(p["image_id"], str(p["image_version"])) for p in products if p.get("image_id")]
    if vision is None:
        return catalog, [], False
    embedded = [(p["image_id"], str(p["image_version"])) for p in products if p.get("image_id") and vision.vector(p) is not None]
    return catalog, embedded, vision._encode is not None


def style_guess(vision: "Vision", picks: list[dict[str, Any]], styles: list[str]) -> str | None:
    """no_common_pi: the Style value whose phrase is clearly closest to the picked photos' centroid."""
    return vision.closest_word(vision.centroid(picks), {s: style_prompt(s) for s in styles})


def feeling_readings(vision: "Vision", pool: list[dict[str, Any]], english: str, skip_axes: set[str],
                     policy: dict[str, Any]) -> list[dict[str, Any]]:
    """feeling: which PI value the products that look most like the feeling share far more than the rest do.

    The photos nearest to the description are read through their catalog PI ("깔끔한" -> mostly Regular fit), so
    the reading is a product fact about look-alikes, never a text-to-text guess. Returns [{axis, value, share, base}].
    """
    vecs = vision.text([f"a photo of {english}"])
    scored = [(vision.cosine(p, vecs[0]), p) for p in pool] if vecs else []
    scored = sorted(((c, p["product_id"], p) for c, p in scored if c is not None), reverse=True)
    top_n = max(3, min(policy["feeling_top"], len(scored) // 4))
    if len(scored) < 2 * top_n:
        return []
    top = [p for _, _, p in scored[:top_n]]
    found = []
    for axis in sorted({a for p in top for a in p["facts"]} - skip_axes):
        counts = {}
        for product in top:
            for value in product["facts"].get(axis) or []:
                counts[value] = counts.get(value, 0) + 1
        for value, count in counts.items():
            share = count / top_n
            base = sum(1 for _, _, p in scored if value in (p["facts"].get(axis) or [])) / len(scored)
            if share >= policy["feeling_min_share"] and share - base >= policy["feeling_min_lift"]:
                found.append({"axis": axis, "value": value, "share": round(share, 3), "base": round(base, 3)})
    found.sort(key=lambda f: (-(f["share"] - f["base"]), f["axis"], f["value"]))
    seen: set[str] = set()
    out = []
    for reading in found:  # the strongest value per axis, a few axes at most
        if reading["axis"] not in seen and len(out) < policy["feeling_max_axes"]:
            seen.add(reading["axis"])
            out.append(reading)
    return out


SITUATION_WEIGHT = 0.5  # the situation photo sentence counts half of the user's own feeling words (가정)


def situation_query(intent: dict[str, Any], target_id: str) -> str | None:
    """The situation's photo sentence from the readings that survived user conditions and deletions."""
    from . import preferences as prefs
    from . import situation_reading as sr
    reading = ((intent.get("situation_reading") or {}).get("targets") or {}).get(target_id)
    if not reading:
        return None
    values = sr.active_values(prefs.ensure(intent), target_id)
    return sr.image_query(reading["reading"].get("scene") or "", values["want"], values["avoid"])


def complement(vision: "Vision", intent: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    """The hooks structured.plan passes to grid.plan_from_state for one L2 turn: visual, within, similar, plus
    notes (which cards a feeling or the picked photos put first) and used (the paths that really ran)."""
    from . import preferences as prefs
    from . import structured, vibe
    state, sc = prefs.ensure(intent), structured.scope(intent)
    used: list[str] = []
    notes: dict[str, dict[str, Any]] = {}
    fits: dict[str, dict[str, float]] = {}
    pools: dict[str, list[dict[str, Any]]] = {}
    by_key = {(p["product_id"], p["target_id"]): p for p in products}
    for target in intent["targets"]:
        tid = target["target_id"]
        pools[tid] = structured.pool(intent, products, tid)
        said = [i for bucket in structured.SETTLED for i in prefs.active(state, bucket, tid, sc, kind="feeling") if i.get("en")]
        # Retain compatible prior purposes instead of replacing the whole look with one latest adjective.
        unique={}
        for item in said:
            key=' '.join((item.get('en') or '').casefold().split())
            unique[key]=item
        said=list(unique.values())[-6:]
        # The shortlist is storage, never a preference signal. Explicit requests supply their own references below.
        picks = []
        positive=[i for i in said if i.get('polarity')!='avoid']
        negative=[i for i in said if i.get('polarity')=='avoid']
        fits[tid], parts = vibe.blend(vision, pools[tid], [i["en"] for i in positive], picks)
        if negative:
            avoided, neg_parts = vibe.blend(vision,pools[tid],[i['en'] for i in negative],[])
            fits[tid]={p['product_id']:fits[tid].get(p['product_id'],0.0)-avoided.get(p['product_id'],0.0) for p in pools[tid]}
            used += ['feeling']*neg_parts['text']
        used += ["feeling"] * parts["text"] + ["similar"] * parts["photo"]
        query = situation_query(intent, tid)
        if query:  # P01 fix ③: weaker than the user's own words, rebuilt from the readings still in effect
            sit_fit, sit_parts = vibe.blend(vision, pools[tid], [query], [])
            if sit_parts["text"]:
                weight = SITUATION_WEIGHT if fits[tid] else 1.0
                fits[tid] = {p["product_id"]: fits[tid].get(p["product_id"], 0.0) + weight * sit_fit.get(p["product_id"], 0.0)
                             for p in pools[tid]}
                used.append("situation")
        if parts["lead"]:
            top = sorted(fits[tid], key=lambda pid: (-fits[tid][pid], pid))[:vibe.TOP_WHY]
            notes[tid] = {"top": top, "lead": parts["lead"], "quote": positive[-1]["quote"] if parts["text"] else None}
    verdicts: dict[str, dict[str, str] | None] = {}
    anchor = intent.get("anchor")
    if not anchor and (intent.get("refinement") or {}).get("product_ids"):
        refs = [p for p in products if p["product_id"] in intent["refinement"]["product_ids"]]
        if refs:
            anchor = refs[0] | {"group": refs}
    members = [by_key[(m["product_id"], m["target_id"])] for m in ((anchor.get("group") or [anchor]) if anchor else [])
               if (m["product_id"], m["target_id"]) in by_key]
    centre = vision.centroid(members) if members else None
    if centre is not None:
        used.append("similar")

    def visual(product: dict[str, Any], item: dict[str, Any]) -> str:
        if item.get("kind") != "visual":
            return "unknown"  # an abstract feeling orders candidates (within); it is never a yes/no fact
        interval=item.get('degree')
        if interval and interval.get('prompts'):
            vecs=vision.text(interval['prompts']);v=vision.vector(product)
            if not vecs or v is None:return 'unknown'
            score=float(v@vecs[-1]-v@vecs[0])
            inside=(interval['lower'] is None or score>=interval['lower']) and (interval['upper'] is None or score<=interval['upper'])
            return 'match' if inside != (item.get('polarity')=='avoid') else 'violate'
        if item["id"] not in verdicts:
            present, absent = visual_prompts({"en": item.get("en"), "target": item.get("text")})
            verdicts[item["id"]] = vision.verdicts(pools.get(product["target_id"], []), present, absent)
            if verdicts[item["id"]] is not None:
                used.append("visual_condition")
        verdict = (verdicts[item["id"]] or {}).get(product["product_id"], UNSURE)
        if verdict == UNSURE:
            return "unknown"  # unsure is not a pass
        return "match" if (verdict == YES) == (item.get("polarity") != "avoid") else "violate"

    def within(product: dict[str, Any]) -> float:
        feeling = fits.get(product["target_id"], {}).get(product["product_id"], 0.0)
        # A new verbal correction should not disappear behind reference-photo proximity.
        return feeling + (0.25 * (vision.cosine(product, centre) or 0.0) if centre is not None else 0.0)

    def similar(product: dict[str, Any], _reference: dict[str, Any]) -> float:
        return vision.cosine(product, centre) or 0.0

    return {"visual": visual, "within": within if centre is not None or any(fits.values()) else None,
            "reference": centre is not None,
            "similar": similar if centre is not None else None, "notes": notes, "used": used, "model": vision.model}


_LOADED: dict[tuple[str, int, int], Vision] = {}  # one read-only index per vector file, shared by every engine
_LOAD_LOCK = threading.Lock()


def load(path: str | os.PathLike[str] | None = None, text_encoder: Callable[[list[str]], Any] | None = None) -> Vision | None:
    """Vision from STYLEMATE_IMAGE_EMBEDDINGS, or None when anything needed is missing.

    With the default text encoder the index is loaded once per file (path, size, mtime) and shared, so several
    services in one process (LUMI_MULTI_USER names, or phones on one --lan server) hold one copy of the vectors
    and one SigLIP text tower."""
    path = path or os.environ.get("STYLEMATE_IMAGE_EMBEDDINGS")
    if not path or not Path(path).is_file():
        return None
    if text_encoder is None:
        stat = Path(path).stat()
        key = (str(Path(path).resolve()), stat.st_size, stat.st_mtime_ns)
        with _LOAD_LOCK:
            if key not in _LOADED:
                loaded = _read(path, None)
                if loaded is None:
                    return None
                _LOADED.clear()
                _LOADED[key] = loaded
            return _LOADED[key]
    return _read(path, text_encoder)


def _read(path: str | os.PathLike[str], text_encoder: Callable[[list[str]], Any] | None) -> Vision | None:
    try:
        import numpy as np
        data = np.load(path, allow_pickle=False)
        keys = [str(k) for k in data["keys"]]
        model = str(data["model"])
        scale = float(data["logit_scale"]) if "logit_scale" in data else 10.0
        vectors = data["vectors"]
    except Exception:
        return None
    return Vision(keys, vectors, model, text_encoder if text_encoder is not None else siglip_text_encoder(model), scale)


def siglip_text_encoder(model_name: str) -> Callable[[list[str]], Any] | None:
    """Lazy SigLIP2 text tower (torch + transformers); None when they are not installed."""
    try:
        import importlib.util
        if importlib.util.find_spec("torch") is None or importlib.util.find_spec("transformers") is None:
            return None
    except Exception:
        return None
    state: dict[str, Any] = {}
    lock = threading.Lock()  # one tower may serve several sessions' model threads

    def encode(phrases: list[str]) -> Any:
        with lock:
            return run(phrases)

    def run(phrases: list[str]) -> Any:
        import torch
        from transformers import AutoModel, AutoProcessor
        if "model" not in state:
            device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
            state["device"] = device
            state["model"] = AutoModel.from_pretrained(model_name).to(device).eval()
            state["proc"] = AutoProcessor.from_pretrained(model_name)
        with torch.no_grad():
            batch = state["proc"](text=[p.lower() for p in phrases], padding="max_length", max_length=64,
                                  truncation=True, return_tensors="pt").to(state["device"])
            out = state["model"].get_text_features(**batch)
            out = getattr(out, "pooler_output", out)
            return out.float().cpu().numpy()
    return encode
