#!/usr/bin/env python3
"""Phase 4 (ADR 0026): SigLIP2 image embeddings for every catalog product's first local image.

Run (graph venv with torch + transformers; downloads the model once into the Hugging Face cache):
  PYTHONPATH=src ~/.venvs/lumi-graph/bin/python scripts/build_image_embeddings.py \
      --catalog-db "$STYLEMATE_CATALOG_DB" --image-root "$STYLEMATE_IMAGE_ROOT" --out /outside/repo/siglip2.npz

Output: one .npz with `keys` ("image_id@version"), unit `vectors` (float16), `model` and `logit_scale`.
Point STYLEMATE_IMAGE_EMBEDDINGS at it. Re-running reuses vectors whose key is unchanged (--reuse).
The file is derived data: keep it outside the repository like the run DBs.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

DEFAULT_MODEL = "google/siglip2-so400m-patch16-256"


def catalog_images(catalog_db: str, image_root: str, registry: str) -> list[tuple[str, Path]]:
    from stylemate_memory.catalog import Catalog
    from stylemate_memory.registry import load_registry
    catalog = Catalog(catalog_db, image_root=image_root, registry=load_registry(registry))
    try:
        records = catalog.export_records()
        firsts = [(r["product_id"], i) for r in records for i in r["images"][:1] if i["kind"] == "local"]
        versions: dict[str, int] = {}
        ids = [i["image_id"] for _, i in firsts]
        for start in range(0, len(ids), 256):  # current_versions takes at most 256 IDs per call
            got = catalog.current_versions([], ids[start:start + 256])
            versions.update({v["image_id"]: v["version"] for v in got["images"]})
        root = Path(image_root).resolve()
        out = []
        for _, image in firsts:
            path = (root / image["location"]).resolve()
            if path.is_relative_to(root) and path.is_file() and image["image_id"] in versions:
                out.append((f"{image['image_id']}@{versions[image['image_id']]}", path))
        return out
    finally:
        catalog.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog-db", required=True)
    ap.add_argument("--image-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--registry", default="lumi-pi-v5.1")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--reuse", action="store_true", help="keep vectors of unchanged images from an existing --out")
    ap.add_argument("--limit", type=int, default=0, help="first N images only (a quick check)")
    args = ap.parse_args(argv)

    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoModel, AutoProcessor

    items = catalog_images(args.catalog_db, args.image_root, args.registry)
    if args.limit:
        items = items[:args.limit]
    old: dict[str, np.ndarray] = {}
    if args.reuse and Path(args.out).is_file():
        prev = np.load(args.out, allow_pickle=False)
        if str(prev["model"]) == args.model:
            old = {str(k): v for k, v in zip(prev["keys"], prev["vectors"])}
    todo = [(k, p) for k, p in items if k not in old]
    print(f"{len(items)} images, {len(items) - len(todo)} reused, {len(todo)} to embed with {args.model}", flush=True)

    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device != "cpu" else torch.float32
    model = AutoModel.from_pretrained(args.model, torch_dtype=dtype).to(device).eval()
    proc = AutoProcessor.from_pretrained(args.model)
    new: dict[str, np.ndarray] = {}
    started = time.time()
    for start in range(0, len(todo), args.batch):
        chunk = todo[start:start + args.batch]
        images, keys = [], []
        for key, path in chunk:
            try:
                with Image.open(path) as im:
                    images.append(im.convert("RGB"))
                keys.append(key)
            except Exception as error:  # an unreadable file is skipped, never guessed
                print(f"skip {path.name}: {error}", file=sys.stderr)
        if not images:
            continue
        with torch.no_grad():
            batch = proc(images=images, return_tensors="pt").to(device)
            batch = {k: (v.to(dtype) if v.is_floating_point() else v) for k, v in batch.items()}
            feats = model.get_image_features(**batch)
            feats = getattr(feats, "pooler_output", feats).float()
            feats = torch.nn.functional.normalize(feats, dim=-1).cpu().numpy()
        new.update(zip(keys, feats))
        done = start + len(chunk)
        if done % (args.batch * 20) < args.batch or done == len(todo):
            rate = done / max(time.time() - started, 1e-6)
            print(f"{done}/{len(todo)} ({rate:.1f} img/s)", flush=True)
    merged = {k: old.get(k, new.get(k)) for k, _ in items if k in old or k in new}
    keys = list(merged)
    vectors = np.stack([merged[k] for k in keys]).astype(np.float16) if keys else np.zeros((0, 1), np.float16)
    scale = float(model.logit_scale.exp().item()) if hasattr(model, "logit_scale") else 10.0
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    np.savez(args.out, keys=np.array(keys), vectors=vectors, model=np.array(args.model), logit_scale=np.array(scale))
    print(f"wrote {len(keys)} vectors ({vectors.shape[1] if keys else 0}-d) to {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
