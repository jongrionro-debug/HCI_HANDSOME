#!/usr/bin/env python3
"""Stage-0 PI corrections (docs/specs/pi-revision.md 6.1): fixed title rules only, no model calls, new output folder.

Reads <data>/catalog/lumi-pi-unified.jsonl and writes a corrected copy under <out>/data/catalog/ together with
lumi-pi-unified-stage0-changes.jsonl (one line per changed slot: before, after, rule) and
lumi-pi-unified-stage0-review.jsonl (cases a rule found but did not change). <out>/data/images links to the
existing images, so --export-runtime can write the runtime dictionary and import parts for the new snapshot
without touching the existing catalog, the committed dictionary or a running DB.

Rules (each one is listed in the change log):
  type-jeans      bottom Trousers whose title names jeans/denim pants (not shorts/half/slacks...) -> Jeans
  type-shorts     bottom Trousers/Leggings/Jeans/Sweatpants whose title names shorts/half pants/bermuda -> Shorts
  type-sweatshirt top Polo whose title names a sweatshirt (맨투맨, sweatshirt, MTM) -> Sweatshirt
  type-rule-*     Length/Weight/Texture that were set from the old Type by type_rule are set again from the new Type
  faux-material   Leather/Fur removed from Fabric when the title names only the faux material
  fit-multi       Fit with two or more values keeps its values but loses the averaged score (needs_review)

    python3 scripts/correct_lumi_pi_stage0.py --data data --out ~/Documents/LUMI-data/stage0
    python3 scripts/correct_lumi_pi_stage0.py --data data --out ~/Documents/LUMI-data/stage0 --export-runtime
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_lumi_pi_unified as unified  # noqa: E402
import build_lumi_pi_v2 as v2  # noqa: E402
import build_lumi_pi_v3 as v3  # noqa: E402
import build_lumi_pi_v4 as v4  # noqa: E402

RULE_VERSION = "stage0-1"
NOT_FULL_LENGTH = re.compile(r"하프|쇼츠|반바지|슬랙스|코듀로이|corduroy|\bshorts?\b|버뮤다|bermuda|스커트|skirt|레깅스|숏|[3-7]부|조거|jogger|트레이닝", re.I)
JEANS = re.compile(r"청바지|데님\s?(?:팬츠|바지|진)|\bjeans?\b|denim\s?(?:pants|trousers)|(?:^|\s)진(?:\s|$)", re.I)
SHORTS = re.compile(r"쇼츠|반바지|\bshorts\b|하프\s?(?:팬츠|데님|바지|슬랙스)|버뮤다|bermuda", re.I)
SWEATSHIRT = re.compile(r"맨투맨|스웨트\s?셔츠|스웻\s?셔츠|sweat\s?shirts?|\bmtm\b", re.I)


def type_change(record: dict[str, Any]) -> tuple[str, str] | None:
    entry = record["pi"].get("Type") or {}
    current = (entry.get("values") or [None])[0]
    title = record["title"]
    if record["group"] == "bottom":
        if current in ("Trousers", "Leggings", "Jeans", "Sweatpants") and SHORTS.search(title):
            return "type-shorts", "Shorts"
        if current == "Trousers" and JEANS.search(title) and not NOT_FULL_LENGTH.search(title):
            return "type-jeans", "Jeans"
    if record["group"] == "top" and current == "Polo" and SWEATSHIRT.search(title):
        return "type-sweatshirt", "Sweatshirt"
    return None


def type_rule_slot(axis: str, group: str, type_value: str, current: dict[str, Any]) -> dict[str, Any]:
    """The value build_lumi_pi_v2/v3 give a type_rule slot for this Type; empty when the rule gives none."""
    if axis == "Length":
        value = v2.TYPICAL_LENGTH.get(type_value)
        if not value:
            return {"values": [], "status": "unknown", "method": None, "evidence": []}
        scale = unified.LENGTH_SCALE[group]
        return {"values": [value], "status": "derived", "method": "type_rule", "evidence": [type_value],
                "score": scale.get(value), "scale": group}
    if axis == "Weight":
        value = "Light" if type_value in v3.LIGHT_TYPES else "Mid"
        return {"values": [value], "status": "derived", "method": "type_rule", "evidence": [type_value],
                "score": v3.WEIGHT_SCALE[value]}
    texture = {"Sweater": "Knit", "Cardigan": "Knit", "Jeans": "Denim"}.get(type_value)
    if not texture:
        return {"values": [], "status": "unknown", "method": None, "evidence": []}
    return {"values": [texture], "status": "derived", "method": "type_rule", "evidence": [type_value]}


def mark(slot: dict[str, Any], rule: str, before: dict[str, Any]) -> dict[str, Any]:
    slot = {k: v for k, v in slot.items() if v is not None or k in ("method",)}
    slot["correction"] = {"rule": rule, "version": RULE_VERSION,
                          "previous": {k: v for k, v in before.items() if k != "correction"}}
    return slot


def correct(record: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    record = copy.deepcopy(record)
    pi, group = record["pi"], record["group"]
    changes: list[dict[str, Any]] = []
    review: list[dict[str, Any]] = []

    def change(axis: str, rule: str, new: dict[str, Any]) -> None:
        before = pi[axis]
        if before.get("values") == new.get("values") and before.get("score") == new.get("score"):
            return
        pi[axis] = mark(new, rule, before)
        changes.append({"product_id": record["id"], "title": record["title"], "group": group, "axis": axis,
                        "rule": rule, "before": before.get("values"), "after": new.get("values"),
                        "before_method": before.get("method"), "before_status": before.get("status")})

    found = type_change(record)
    if found:
        rule, new_type = found
        old_type = pi["Type"]["values"][0]
        change("Type", rule, {"values": [new_type], "status": "derived", "method": "title_keyword",
                              "evidence": [record["title"]]})
        for axis in ("Length", "Weight", "Texture"):
            entry = pi.get(axis)
            ruled = entry and entry.get("method") == "type_rule" and entry.get("evidence") == [old_type]
            empty = entry and not entry.get("values")
            if ruled or (empty and type_rule_slot(axis, group, new_type, entry)["values"]):
                change(axis, f"type-rule-{axis.lower()}", type_rule_slot(axis, group, new_type, entry))

    fabric = pi.get("Fabric") or {}
    faux = v4.faux_only(record["title"]) & set(fabric.get("values") or [])
    if faux:
        kept = [v for v in fabric["values"] if v not in faux]
        new = (fabric | {"values": kept, "evidence": fabric.get("evidence", []) + [record["title"]]} if kept
               else {"values": [], "status": "unknown", "method": None, "evidence": [record["title"]]})
        change("Fabric", "faux-material", new)
    elif {"Leather", "Fur"} & set(fabric.get("values") or []) and any(
            rx.search(record["title"]) for rx in v4.FAUX_MATERIAL.values()):
        review.append({"product_id": record["id"], "title": record["title"], "axis": "Fabric",
                       "reason": "faux and real material both named", "values": fabric["values"]})

    fit = pi.get("Fit") or {}
    if len(fit.get("values") or []) > 1:
        new = {k: v for k, v in fit.items() if k != "score"} | {"needs_review": True}
        change("Fit", "fit-multi", new)
        review.append({"product_id": record["id"], "title": record["title"], "axis": "Fit",
                       "reason": "conflicting ordinal values", "values": fit["values"]})
    return record, changes, review


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True, help="new snapshot folder outside the repository")
    parser.add_argument("--export-runtime", action="store_true",
                        help="also write <out>/lumi-pi-v5.1.json and <out>/data/catalog/lumi-pi-v5.1-import-NN.jsonl")
    args = parser.parse_args()
    source = args.data.resolve() / "catalog" / f"{unified.OUT_NAME}.jsonl"
    out_data = args.out.expanduser().resolve() / "data"
    catalog = out_data / "catalog"
    if catalog.exists() and any(catalog.iterdir()):
        parser.error(f"{catalog} is not empty; choose a new folder")
    if out_data.resolve() == args.data.resolve():
        parser.error("--out must not be the source data folder")
    catalog.mkdir(parents=True, exist_ok=True)
    images = out_data / "images"
    if not images.exists():
        images.symlink_to(args.data.resolve() / "images", target_is_directory=True)

    records, changes, review = [], [], []
    for line in source.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record, c, r = correct(json.loads(line))
            records.append(record)
            changes += c
            review += r
    write = lambda name, rows: (catalog / name).write_text(  # noqa: E731
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    write(f"{unified.OUT_NAME}.jsonl", records)
    write(f"{unified.OUT_NAME}-stage0-changes.jsonl", changes)
    write(f"{unified.OUT_NAME}-stage0-review.jsonl", review)
    summary: dict[str, Any] = {
        "source": str(source), "products": len(records),
        "changed_products": len({c["product_id"] for c in changes}),
        "changes_by_rule": dict(Counter(c["rule"] for c in changes)),
        "review_by_reason": dict(Counter(r["reason"] for r in review))}
    if args.export_runtime:
        summary["export"] = unified.export_runtime(records, out_data, args.out.expanduser().resolve() / f"{unified.VERSION}.json")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
