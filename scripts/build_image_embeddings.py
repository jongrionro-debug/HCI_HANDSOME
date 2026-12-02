#!/usr/bin/env python3
"""Phase 4 (ADR 0026): SigLIP2 image embeddings for every catalog product's first local image.

Run (graph venv with torch + transformers; downloads the model once into the Hugging Face cache):
  PYTHONPATH=src ~/.venvs/lumi-graph/bin/python scripts/build_image_embeddings.py \
      --catalog-db "$STYLEMATE_CATALOG_DB" --image-root "$STYLEMATE_IMAGE_ROOT" --out /outside/repo/siglip2.npz

Output: one .npz with `keys` ("image_id@version"), unit `vectors` (float16), `model` and `logit_scale`.
Point STYLEMATE_IMAGE_EMBEDDINGS at it. Re-running reuses vectors with the same model and verified image SHA-256 (--reuse).
The file is derived data: keep it outside the repository like the run DBs.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
import sqlite3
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
            if not path.is_relative_to(root) or not path.is_file() or image['image_id'] not in versions:
                raise ValueError(f"catalog image missing or outside root: {image['image_id']}")
            out.append((f"{image['image_id']}@{versions[image['image_id']]}", path))
        return out
    finally:
        catalog.close()


def reusable_vectors(paths, digests, model, legacy_catalog=None):
    """Exact image bytes and model identify a vector; a reset image version does not.

    Legacy caches lack digests. Only an explicit original catalog can supply their hash/version provenance.
    Never infer provenance from the new catalog, whose version numbers may restart at 1.
    """
    import numpy as np
    legacy = {}
    if legacy_catalog:
        with closing(sqlite3.connect(Path(legacy_catalog).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            for image_id, version, raw in db.execute('SELECT image_id,version,source_json FROM catalog_images WHERE active=1'):
                legacy[f'{image_id}@{version}'] = json.loads(raw).get('sha256')
    by_hash = {}
    for path in paths:
        if not Path(path).is_file():
            continue
        with np.load(path, allow_pickle=False) as prev:
            if str(prev['model']) != model:
                continue
            keys, vectors = prev['keys'], prev['vectors']
            hashes = prev['image_sha256'] if 'image_sha256' in prev else [legacy.get(str(k)) for k in keys]
            if len(keys) != len(vectors) or len(hashes) != len(keys):
                raise ValueError('embedding cache arrays have different lengths')
            for digest, vector in zip(hashes, vectors):
                if digest and np.asarray(vector).ndim == 1 and np.isfinite(vector).all() and np.linalg.norm(vector) > 0:
                    by_hash[str(digest)] = vector
    return {key: by_hash[digest] for key, digest in digests.items() if digest in by_hash}


def save_vectors(path, items, old, new, digests, model, scale):
    """Atomic checkpoints keep an interrupted run resumable without presenting partial coverage as complete."""
    import numpy as np
    merged = {k: new[k] if k in new else old[k] for k, _ in items if k in new or k in old}
    keys = list(merged)
    vectors = np.stack([merged[k] for k in keys]).astype(np.float16) if keys else np.zeros((0, 1), np.float16)
    target = Path(path); target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.tmp')
    try:
        with temporary.open('wb') as output:
            np.savez(output, keys=np.array(keys), vectors=vectors, model=np.array(model), logit_scale=np.array(scale),
                     image_sha256=np.array([digests[k] for k in keys]))
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
    return vectors.shape


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--catalog-db", required=True)
    ap.add_argument("--image-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--registry", default="lumi-pi-v5.1")
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--reuse", action="store_true", help="reuse verified image hashes from an existing --out")
    ap.add_argument("--reuse-from", help="another cache to reuse by image hash; source file is never modified")
    ap.add_argument("--reuse-catalog-db", help="original catalog for a legacy cache without image hashes")
    ap.add_argument("--checkpoint-batches", type=int, default=20, help="save progress after this many batches")
    ap.add_argument("--limit", type=int, default=0, help="first N images only (a quick check)")
    args = ap.parse_args(argv)

    if args.batch < 1 or args.checkpoint_batches < 1:
        ap.error('--batch and --checkpoint-batches must be positive')
    if args.reuse_from and Path(args.reuse_from).resolve() == Path(args.out).resolve():
        ap.error('use --reuse instead of --reuse-from for the output file itself')
    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoModel, AutoProcessor

    items = catalog_images(args.catalog_db, args.image_root, args.registry)
    if args.limit:
        items = items[:args.limit]
    if not items:
        ap.error('no local catalog images to embed')
    digests = {}
    for key, path in items:
        with path.open('rb') as source:
            digests[key] = hashlib.file_digest(source, 'sha256').hexdigest()
    sources = ([args.reuse_from] if args.reuse_from else []) + ([args.out] if args.reuse else [])
    old = reusable_vectors(sources, digests, args.model, args.reuse_catalog_db)
    todo = [(k, p) for k, p in items if k not in old]
    print(f"{len(items)} images, {len(items) - len(todo)} reused, {len(todo)} to embed with {args.model}", flush=True)

    if not todo:
        scale = 10.0
        for path in reversed(sources):
            if Path(path).is_file():
                with np.load(path, allow_pickle=False) as prev:
                    if str(prev['model']) == args.model and 'logit_scale' in prev:
                        scale = float(prev['logit_scale'])
                        break
        shape = save_vectors(args.out, items, old, {}, digests, args.model, scale)
        print(f'wrote {shape[0]} verified reused vectors to {args.out}', flush=True)
        return 0
    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device != "cpu" else torch.float32
    model = AutoModel.from_pretrained(args.model, torch_dtype=dtype).to(device).eval()
    proc = AutoProcessor.from_pretrained(args.model)
    new: dict[str, np.ndarray] = {}
    started = time.time()
    scale = float(model.logit_scale.exp().item()) if hasattr(model, "logit_scale") else 10.0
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
        if ((start // args.batch + 1) % args.checkpoint_batches == 0):
            save_vectors(args.out, items, old, new, digests, args.model, scale)
        done = start + len(chunk)
        if done % (args.batch * 20) < args.batch or done == len(todo):
            rate = done / max(time.time() - started, 1e-6)
            print(f"{done}/{len(todo)} ({rate:.1f} img/s)", flush=True)
    shape = save_vectors(args.out, items, old, new, digests, args.model, scale)
    print(f"wrote {shape[0]} vectors ({shape[1]}-d) to {args.out}", flush=True)
    if shape[0] != len(items):
        print('incomplete image coverage; do not start L1/L2', file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
