#!/usr/bin/env python3
"""ADR 0030 L2: check the real SigLIP2 inputs before a pilot, in one command, and print one JSON report.

  PYTHONPATH=src ~/.venvs/lumi-graph/bin/python scripts/check_study_vision.py \
      --catalog-db "$STYLEMATE_CATALOG_DB" --embeddings "$STYLEMATE_IMAGE_EMBEDDINGS" \
      [--garment Top --gender women] [--feeling "a soft fluffy knit"] [--look "a large logo"]

What it reports (the same functions the L2 engine runs; nothing is written anywhere):
- readiness: per garment, catalog photos (image id @ version) with and without a vector, and whether the text
  tower loads and encodes. Exit code 1 when L2 would refuse to start (conditions.readiness).
- similar: for a few random reference products, how many PI values the 4 nearest photos share with the
  reference, next to 4 random products (image closeness should follow the catalog PI at least a little).
- no_common_pi: the Style word the photos of two random products without a shared value lead to (or none).
- feeling: the 8 photos nearest to --feeling and the PI readings L2 would propose from them.
- visual_condition: yes / no / unsure counts for --look, with a few "yes" products to eyeball.

The text tower (torch + transformers, extra "vision") downloads google/siglip2-so400m-patch16-256 on first use.
Paste the JSON into the L2 PR or Issue #82. Product IDs only; no participant data is involved.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable


def _shared(a: dict[str, Any], b: dict[str, Any]) -> int:
    return sum(len(set(a["facts"].get(x) or []) & set(v or [])) for x, v in b["facts"].items())


def views(catalog_db: Path, garments: list[str] | None, gender: str | None) -> dict[str, list[dict[str, Any]]]:
    """Product views per garment, exactly as the graph engine builds them (PI facts, image id and version)."""
    from stylemate_memory.app import ConsumerService
    from stylemate_memory.model_io import FakeModelGateway
    from stylemate_memory.registry import load_registry
    with tempfile.TemporaryDirectory(prefix="lumi-vision-check-") as temp:
        service = ConsumerService(Path(temp) / "memory.sqlite3", catalog_db, FakeModelGateway(), engine="graph",
                                  registry=load_registry("lumi-pi-v5.1"))
        try:
            kinds = garments or [g["value"] for g in service._garment_options()]
            bridge = service._graph_bridge
            bridge._targets = [{"target_id": g, "garment_type": g} for g in kinds]
            out: dict[str, list[dict[str, Any]]] = {g: [] for g in kinds}
            for view in bridge.products():
                if view["image_id"] and (not gender or view.get("gender") in (gender, "unisex")):
                    out[view["target_id"]].append(view)
            return out
        finally:
            service.close()


def check(products: dict[str, list[dict[str, Any]]], vision: Any, *, feeling: str, look: str, samples: int,
          seed: int) -> dict[str, Any]:
    from stylemate_memory.graph import conditions, questions
    from stylemate_memory.graph import vision as vision_mod
    from stylemate_memory.graph.hypotheses import NON_HYPOTHESIS_AXES
    rng = random.Random(seed)
    report: dict[str, Any] = {"model": vision.model if vision else None, "vectors": len(vision.index) if vision else 0,
                              "visual_policy": conditions.VISUAL["version"], "garments": {}}
    started = time.monotonic()
    encoder_ok = bool(vision) and vision_mod.coverage(vision, [])[2]
    report["text_encoder"] = {"ok": encoder_ok, "ms": int((time.monotonic() - started) * 1000),
                              "failures": list(vision.failures) if vision else []}
    ready = True
    for garment, pool in products.items():
        catalog, embedded, _ = vision_mod.coverage(vision, pool)
        missing = sorted(set(catalog) - set(embedded))
        problems = conditions.readiness("L2", catalog=catalog, embedded=embedded, text_encoder=encoder_ok)
        ready = ready and not problems
        entry: dict[str, Any] = {"catalog": len(catalog), "embedded": len(embedded), "missing": len(missing),
                                 "missing_sample": [f"{i}@{v}" for i, v in missing[:5]], "problems": problems}
        usable = [p for p in pool if vision is not None and vision.vector(p) is not None]
        if len(usable) >= 8:
            entry["similar"] = []
            for ref in rng.sample(usable, min(samples, len(usable))):
                centre = vision.centroid([ref])
                near = sorted((p for p in usable if p["product_id"] != ref["product_id"]),
                              key=lambda p: (-(vision.cosine(p, centre) or 0.0), p["product_id"]))[:4]
                other = rng.sample([p for p in usable if p["product_id"] != ref["product_id"]], 4)
                entry["similar"].append({"reference": ref["product_id"], "nearest": [p["product_id"] for p in near],
                                         "shared_pi_nearest": [_shared(p, ref) for p in near],
                                         "shared_pi_random": [_shared(p, ref) for p in other]})
            styles = sorted({v for p in usable for v in p["facts"].get("Style") or []})
            entry["no_common_pi"] = []
            pairs = [(a, b) for a in rng.sample(usable, min(40, len(usable))) for b in rng.sample(usable, min(40, len(usable)))
                     if a["product_id"] < b["product_id"] and not any(set(a["facts"].get(x) or []) & set(v or [])
                                                                      for x, v in b["facts"].items())]
            for a, b in pairs[:samples]:
                entry["no_common_pi"].append({"picks": [a["product_id"], b["product_id"]],
                                              "style": vision_mod.style_guess(vision, [a, b], styles)})
            if encoder_ok and feeling:
                skip = set(NON_HYPOTHESIS_AXES) | set(questions.TEXT_ONLY_AXES)
                vecs = vision.text([f"a photo of {feeling}"])
                top = sorted(usable, key=lambda p: (-(vision.cosine(p, vecs[0]) or 0.0), p["product_id"]))[:8] if vecs else []
                entry["feeling"] = {"en": feeling, "nearest": [p["product_id"] for p in top],
                                    "readings": vision_mod.feeling_readings(vision, usable, feeling, skip, conditions.VISUAL)}
            if encoder_ok and look:
                present, absent = vision_mod.visual_prompts({"en": look})
                verdicts = vision.verdicts(usable, present, absent) or {}
                counts = {k: sum(1 for v in verdicts.values() if v == k) for k in (vision_mod.YES, vision_mod.NO, vision_mod.UNSURE)}
                entry["visual_condition"] = {"en": look, **counts,
                                             "yes_sample": sorted(p for p, v in verdicts.items() if v == vision_mod.YES)[:8]}
        report["garments"][garment] = entry
    report["ready"] = ready and bool(products)
    report["text_encoder"]["failures"] = list(vision.failures) if vision else []
    return report


def main(argv: list[str] | None = None, text_encoder: Callable[[list[str]], Any] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalog-db", required=True, type=Path, help="catalog SQLite (STYLEMATE_CATALOG_DB)")
    parser.add_argument("--embeddings", required=True, type=Path, help="SigLIP2 vectors .npz (STYLEMATE_IMAGE_EMBEDDINGS)")
    parser.add_argument("--garment", action="append", help="garment type to check (repeat; default: every supported one)")
    parser.add_argument("--gender", choices=("men", "women"), help="only this gender's products (and unisex)")
    parser.add_argument("--feeling", default="a soft fluffy warm-looking knit", help="English visual description of a feeling")
    parser.add_argument("--look", default="a large logo on the chest", help="an out-of-PI look, as a short English phrase")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args(argv)
    for path in (args.catalog_db, args.embeddings):
        if not path.is_file():
            parser.error(f"not found: {path}")
    from stylemate_memory.graph import vision as vision_mod
    vision = vision_mod.load(args.embeddings, text_encoder=text_encoder)
    if vision is None:
        print(json.dumps({"ready": False, "error": "the embeddings file could not be read (numpy installed?)"}))
        return 1
    report = check(views(args.catalog_db, args.garment, args.gender), vision, feeling=args.feeling, look=args.look,
                   samples=args.samples, seed=args.seed)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
