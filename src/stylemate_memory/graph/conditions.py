"""Study condition profiles and readiness (ADR 0030, docs/specs/study-systems.md).

One table says what each condition may use. Engine, service and the L2 adapter read it instead of comparing
condition names, so B / L1 / L2 / the final LUMI cannot drift apart silently.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

RESEARCH = ("B", "L1", "L2")
FINAL = "LUMI"
DESIGN_VERSION = "pipeline-panel-1"

SHORTLIST_DONE = 3     # research end: three different products in the shortlist (#74 / #75)
CARDS_PER_TURN = 4     # at most four recommendations per screen; a question-only turn is allowed


@dataclass(frozen=True)
class Profile:
    name: str
    structured: bool   # FEA·PI interpretation and the evidence-based preference state (preferences.py)
    vision: bool       # SigLIP image/text embeddings at run time (load, encode, similarity)
    panel: bool        # the "지금까지 이해한 것" panel and its edit commands (server side too)
    memory: bool       # long-term memory, warm start, end-of-session proposals
    agent: str         # "baseline" (B tool loop) or "structured" (shared L1/L2 core)


PROFILES = {
    "B": Profile("B", structured=False, vision=False, panel=False, memory=False, agent="baseline"),
    "L1": Profile("L1", structured=True, vision=True, panel=False, memory=False, agent="structured"),
    "L2": Profile("L2", structured=True, vision=True, panel=True, memory=False, agent="structured"),
    FINAL: Profile(FINAL, structured=True, vision=True, panel=True, memory=False, agent="structured"),
}

# Shared L1/L2 visual complement, pilot assumptions fixed here (ADR 0030 decision 4). SigLIP never adds to a preference
# score: it orders candidates only inside one state tier, judges out-of-PI looks with an explicit "unsure"
# (vision.YES_Z / NO_Z, calibrated in ADR 0026), and proposes readings that stay unconfirmed hypotheses.
VISUAL = {
    "version": "visual-pilot-1",
    "paths": ("similar", "no_common_pi", "feeling", "visual_condition"),
    "style_min_picks": 2,       # photo-centroid Style hypothesis only from two or more same-item picks
    "feeling_top": 30,          # a feeling is read from the PI of this many nearest photos (at most a quarter of the pool)
    "feeling_min_share": 0.5,   # ... a value at least half of them have
    "feeling_min_lift": 0.25,   # ... and that is this much more common among them than in the whole pool
    "feeling_max_axes": 2,      # at most this many readings per feeling
}


def profile(condition: str | None) -> Profile:
    """None is the normal LUMI path; its target profile is the final LUMI (L2 core + panel)."""
    if condition is None:
        return PROFILES[FINAL]
    if condition not in PROFILES:
        raise ValueError(f"unknown study condition {condition!r}")
    return PROFILES[condition]


def readiness(condition: str | None, *, catalog: Iterable[tuple[str, str]], embedded: Iterable[tuple[str, str]] = (),
              text_encoder: bool = False) -> list[str]:
    """Problems that must stop a session before it starts. catalog / embedded are (product_id, image_version).

    A vision profile needs an embedding for every catalog image version and a text encoder; a missing one is a
    failure, never a silent L1 run recorded as L2. Non-vision profiles need nothing from SigLIP.
    """
    prof = profile(condition)
    if not prof.vision:
        return []
    problems = []
    missing = set(catalog) - set(embedded)
    if missing:
        sample = ", ".join(f"{p}@{v}" for p, v in sorted(missing)[:3])
        problems.append(f"{prof.name}: {len(missing)} catalog images have no embedding ({sample})")
    if not text_encoder:
        problems.append(f"{prof.name}: the SigLIP text encoder is not loaded")
    return problems


def study_done(shortlist: Iterable[dict[str, Any]]) -> bool:
    """Three different products in the shortlist end a research task. A final single pick is not required."""
    return len({s["product_id"] for s in shortlist if s.get("product_id")}) >= SHORTLIST_DONE
