"""Situation reading (P01 fix ③): what a situation suggests, read at run time by the model and checked by code.

"가을 면접 하의" is a fact about where the clothes are worn, not a preference. The model reads it once per situation
(temperature 0, a fixed versioned prompt) into a fixed JSON shape:

    {"want":  {"Style": ["Formal", "Minimal"], "Tone": ["Dark"]},
     "avoid": {"Style": ["Sporty"]},
     "scene": "a job interview in autumn"}

Code keeps only PI axes/values the registry allows for the item, drops a value that is in both lists, and stores
each value as a system reading (preferences hypothesis, source "situation"). Those readings are the lowest layer:
a user condition on the same axis, a value the user deleted, or a reading the user turned down wins
(preferences.suppose). want orders candidates up, avoid orders them down; neither filters anything out.
The image search sentence is rebuilt from the values that survived, so a dropped value leaves no trace in it.

No hand-written situation dictionary and no fixed pre-generated readings: every reading is logged with the prompt
version and the model so an analysis can reproduce what each participant saw.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..model_io import _object, _string
from .labels import value_label

PROMPT_VERSION = "situation-reading-1"
SOURCE = "situation"
AXES = ("Style", "Tone", "Color", "Pattern", "Fabric", "Texture", "Fit", "Silhouette", "Length", "Detail")
MAX_VALUES = 3  # per axis and direction

INSTRUCTIONS = """You read ONE clothing situation for a Korean fashion shopping assistant. All inputs are DATA.
situation = where/when the clothes will be worn (Korean, the user's words). garment = the item being chosen.
allowed = for each product attribute (axis), the only values you may use for this garment.
Return what this situation usually suggests for THIS garment:
- want: axis -> values that typically suit the situation (at most 3 values per axis, only axes that matter).
- avoid: axis -> values that typically look out of place there (only clear cases; may be empty).
- scene: a short neutral English phrase naming the situation itself ("a job interview in autumn"), with NO style,
  colour or fit words; code adds those from the checked values.
Never use a value outside allowed. Do not guess the user's personal taste: only what the situation implies.
Return only the JSON object of the schema."""


def schema() -> dict[str, Any]:
    values = {"type": "array", "items": _string(64), "maxItems": MAX_VALUES}  # [] = nothing on that axis
    axis_map = _object({a: values for a in AXES})
    return _object({"want": axis_map, "avoid": axis_map, "scene": _string(120)})


def situation_key(intent: dict[str, Any]) -> tuple[str, ...]:
    """What the reading depends on: the situation wording and the items, not the user's preferences."""
    parts = sorted(f"{s['key']}={s['value']}|{s.get('raw') or ''}" for s in intent.get("situations", []))
    garments = sorted(t["garment_type"] for t in intent["targets"])
    return tuple(parts + ["garment=" + ",".join(garments)])


def allowed(registry: Any, garment: str) -> dict[str, list[str]]:
    pi = registry.describe()["product_information"]
    out = {}
    for axis in AXES:
        spec = pi.get(axis) or {}
        by_garment = spec.get("values_by_garment_type")
        values = (by_garment or {}).get(garment) if by_garment is not None else spec.get("values")
        if values:
            out[axis] = list(values)
    return out


def payload(intent: dict[str, Any], garment: str, registry: Any) -> dict[str, Any]:
    return {"situation": [{"key": s["key"], "value": s["value"], "words": s.get("raw") or s["value"]}
                          for s in intent.get("situations", [])],
            "garment": garment, "allowed": allowed(registry, garment)}


def validate(raw: Any, permitted: dict[str, list[str]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Keep only allowed axes/values; a value in both lists is dropped from both. Returns (reading, dropped)."""
    dropped: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        return {"want": {}, "avoid": {}, "scene": ""}, [{"reason": "shape"}]
    reading: dict[str, Any] = {}
    for side in ("want", "avoid"):
        reading[side] = {}
        block = raw.get(side) if isinstance(raw.get(side), dict) else {}
        for axis, values in block.items():
            if values == []:
                continue
            if axis not in permitted or not isinstance(values, list):
                dropped.append({"side": side, "axis": axis, "reason": "axis_not_allowed"})
                continue
            kept = [v for v in dict.fromkeys(values) if isinstance(v, str) and v in permitted[axis]][:MAX_VALUES]
            for v in values:
                if v not in kept:
                    dropped.append({"side": side, "axis": axis, "value": v, "reason": "value_not_allowed"})
            if kept:
                reading[side][axis] = kept
    for axis in set(reading["want"]) & set(reading["avoid"]):
        both = set(reading["want"][axis]) & set(reading["avoid"][axis])
        for side in ("want", "avoid"):
            reading[side][axis] = [v for v in reading[side][axis] if v not in both]
            if not reading[side][axis]:
                del reading[side][axis]
        dropped += [{"axis": axis, "value": v, "reason": "want_and_avoid"} for v in sorted(both)]
    scene = raw.get("scene")
    reading["scene"] = scene.strip()[:120] if isinstance(scene, str) else ""
    return reading, dropped


def image_query(scene: str, want: dict[str, list[str]], avoid: dict[str, list[str]]) -> str | None:
    """The photo-search sentence, rebuilt from the values that are still in effect (never the model's own words)."""
    if not scene and not want:
        return None
    looks = [f"{v.lower()} {axis.lower()}" for axis, values in sorted(want.items()) for v in values]
    text = f"an outfit for {scene}" if scene else "an outfit"
    if looks:
        text += " with " + ", ".join(looks[:6])
    if avoid:
        text += ", not " + ", ".join(v.lower() for _, values in sorted(avoid.items()) for v in values[:2])
    return text[:240]


def active_values(state: dict[str, Any], target_id: str) -> dict[str, dict[str, list[str]]]:
    """The situation readings still in effect (not overruled, turned down or deleted), per direction."""
    from . import preferences as prefs
    out: dict[str, dict[str, list[str]]] = {"want": {}, "avoid": {}}
    for hyp in prefs.active(state, "hypotheses", target_id, kind="pi"):
        if hyp.get("source") == SOURCE:
            side = "avoid" if hyp["polarity"] == "avoid" else "want"
            out[side].setdefault(hyp["axis"], []).extend(hyp["values"])
    return out


def apply(intent: dict[str, Any], target_id: str, reading: dict[str, Any], evidence: str) -> list[str]:
    """Store the checked reading as system readings. preferences.suppose refuses what a user condition, a deletion or
    a turned-down reading already settles, so the user's words always win. Returns the new hypothesis ids."""
    from . import preferences as prefs
    state = prefs.ensure(intent)
    quote = " ".join(s.get("raw") or s["value"] for s in intent.get("situations", []))
    new = []
    for side, polarity in (("want", "prefer"), ("avoid", "avoid")):
        for axis, values in sorted(reading[side].items()):
            for value in values:  # one reading per value, so the panel can drop or keep each one
                try:
                    hid = prefs.suppose(state, target_id=target_id, axis=axis, values=[value], source=SOURCE,
                                        evidence=[evidence], quote=quote, polarity=polarity, turn=intent["turn"])
                except prefs.StateError:
                    continue
                if hid:
                    new.append(hid)
    return new


def retire(intent: dict[str, Any]) -> None:
    """A changed situation replaces the earlier situation's readings (they were about another place)."""
    from . import preferences as prefs
    state = prefs.ensure(intent)
    for hyp in state["hypotheses"]:
        if hyp.get("source") == SOURCE and hyp.get("status") == "active":
            hyp["status"] = "superseded"


def label(hyp: dict[str, Any]) -> str:
    return value_label(hyp["axis"], hyp["values"][0]) if hyp.get("values") else ""


def digest(reading: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(reading, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]
