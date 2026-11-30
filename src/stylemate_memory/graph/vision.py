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
    return f"a photo of clothing with {thing}", f"a photo of plain clothing without {thing}"


def style_prompt(value: str) -> str:
    return f"a photo of {value.lower()} style clothing"


def load(path: str | os.PathLike[str] | None = None, text_encoder: Callable[[list[str]], Any] | None = None) -> Vision | None:
    """Vision from STYLEMATE_IMAGE_EMBEDDINGS, or None when anything needed is missing."""
    path = path or os.environ.get("STYLEMATE_IMAGE_EMBEDDINGS")
    if not path or not Path(path).is_file():
        return None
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

    def encode(phrases: list[str]) -> Any:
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
