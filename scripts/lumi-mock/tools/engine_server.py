"""Recording backend: the real LUMI engine and catalog, with the model replaced by a scenario script.

No API key and no network. The scenario file says, for each step, what the "model" understands (tools),
which products are shown and what LUMI replies. tools/record.py drives the real page against this server
and saves every exchange as a tape that mock_server.py replays.

  python engine_server.py <scenario.json> <catalog.sqlite3> <image_root> <port> [workdir]
"""
import hashlib, json, os, sys, tempfile, threading
from pathlib import Path

scenario_path, catalog_path, image_root, port = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
work = Path(sys.argv[5]) if len(sys.argv) > 5 else Path(tempfile.mkdtemp(prefix="lumi-mock-"))
work.mkdir(parents=True, exist_ok=True)
SC = json.loads(Path(scenario_path).read_text(encoding="utf-8"))

os.environ.update(STYLEMATE_UI="chat", LUMI_APP="on", STYLEMATE_REGISTRY="lumi-pi-v5.1")
os.environ.pop("LUMI_STUDY_CONDITION", None)
if not SC.get("questions", False):
    os.environ["STYLEMATE_QUESTION_LOOP"] = "off"

import numpy as np
from stylemate_memory.app import ConsumerService
from stylemate_memory.consumer import make_server
from stylemate_memory.model_io import FakeModelGateway
from stylemate_memory.registry import load_registry
from stylemate_memory.graph import agent as ag, reply as natural_reply, situation_reading, structured, talk
from stylemate_memory.graph.vision import Vision

LOG = open(work / "engine_calls.jsonl", "w", encoding="utf-8")
LOCK = threading.Lock()
STEPS = SC["steps"]
SCREENS = [s for s in STEPS if s.get("products")]
count = {"plan": 0, "reply": 0}
REQUEST = {"mode": "request", "situation_ids": []}


def note(kind, **data):
    with LOCK:
        LOG.write(json.dumps({"kind": kind, **data}, ensure_ascii=False, default=str) + "\n"); LOG.flush()


def hvec(text, dim=16):
    v = np.frombuffer(hashlib.sha256(text.encode()).digest()[:dim], dtype=np.uint8).astype(np.float32) - 127.5
    return v / np.linalg.norm(v)


class HashVision(Vision):  # stands in for SigLIP: every photo "has" a vector, so the L2 start check passes
    def vector(self, product):
        return hvec(product["image_id"]) if product and product.get("image_id") else None


def evidence_for(payload, quote):
    spans = payload.get("current_evidence") or []
    best = [s for s in spans if quote and quote in s.get("text", "")]
    best.sort(key=lambda s: len(s["text"]))
    return best[0]["id"] if best else (spans[0]["id"] if spans else None)


def fill(tool_spec, payload):
    name, args = tool_spec["name"], dict(tool_spec["args"])
    args.setdefault("target_id", None)
    if name != "ask_question":
        args.setdefault("evidence_id", evidence_for(payload, args.get("quote", "")))
    if name == "update_pi":
        args.setdefault("applies", REQUEST); args.setdefault("price", None); args.setdefault("replaces", False)
    if name == "add_impression":
        args.setdefault("applies", REQUEST); args.setdefault("en", None); args.setdefault("hypotheses", [])
    return {"name": name, "args": args}


class ScenarioGateway(FakeModelGateway):
    model = "scenario-script"
    agent = True

    def complete(self, instructions, payload, schema, *a, **k):
        props = schema.get("properties", {})
        if instructions in (ag.AGENT_INSTRUCTIONS, ag.STUDY_INSTRUCTIONS):
            text = " ".join(s["content"] for s in payload["sources"] if s["kind"] == "user_text")
            step = next((s for s in STEPS if s.get("say") and s["say"].strip() == text.strip()), None)
            out = {"situations": [], "tools": []}
            if step:
                source = next(s["source_id"] for s in payload["sources"] if s["kind"] == "user_text")
                out["situations"] = [{"id": f"s{i + 1}", "key": s["key"], "value": s["value"], "raw": s.get("raw", s["quote"]),
                                      "quote": s["quote"], "source_ids": [source]} for i, s in enumerate(step.get("situations", []))]
                out["tools"] = [fill(t, payload) for t in step.get("tools", [])]
            out["tools"].append({"name": "ask_question", "args": {"candidate_id": None, "mode": None, "signals": [], "prompt": ""}})
            note("agent", text=text, matched=bool(step), out=out)
            return out
        if instructions == natural_reply.INSTRUCTIONS:
            i = max(count["plan"] - 1, 0)  # the reply belongs to the screen planned last
            message = SCREENS[i]["reply"] if i < len(SCREENS) else "조건에 맞춰 다시 골라 봤어요."
            note("reply", index=i, message=message, user_said=payload.get("user_said"))
            return {"message": message}
        if instructions == situation_reading.INSTRUCTIONS:
            reading = SC.get("situation_reading") or {}
            out = {"want": {a: reading.get("want", {}).get(a, []) for a in situation_reading.AXES},
                   "avoid": {a: reading.get("avoid", {}).get(a, []) for a in situation_reading.AXES},
                   "scene": reading.get("scene", "an outing")}
            note("situation_reading", out=out)
            return out
        if instructions == talk.INSTRUCTIONS:
            said = str(payload.get("user_said") or "")
            step = next((s for s in STEPS if s.get("kind") == "talk" and s.get("say", "").strip() == said.strip()), None)
            out = ({"route": "talk", "message": step["reply"], "suggest": step.get("suggest", ""), "garment": None, "gender": None}
                   if step else {"route": "search", "message": "", "suggest": "", "garment": None, "gender": None})
            note("talk", said=said, out=out)
            return out
        try:
            out = super().complete(instructions, payload, schema)
            note("other", head=instructions[:80], schema=sorted(props), out=out)
            return out
        except Exception as error:
            note("other_failed", head=instructions[:80], schema=sorted(props), error=repr(error))
            raise


def pinned_plan(intent, products, turn, seed, hooks=None):
    """The screen is the scenario's product list, in order, instead of a ranking."""
    i = count["plan"]; count["plan"] += 1
    ids = SCREENS[i]["products"] if i < len(SCREENS) else SCREENS[-1]["products"]
    cards, pools = [], {}
    for target in intent["targets"]:
        tid = target["target_id"]
        views = {p["product_id"]: p for p in products if p["target_id"] == tid and p.get("image_id")}
        pools[tid] = len(views)
        missing = [p for p in ids if p not in views]
        if missing:
            note("plan_missing", index=i, missing=missing)
        cards += [dict(views[p], slot="main") for p in ids if p in views]
    note("plan", index=i, turn=turn, cards=[c["product_id"] for c in cards])
    return {"status": "results" if cards else "no_results", "cards": cards,
            "exposures": {t["target_id"]: [] for t in intent["targets"]}, "pool_sizes": pools,
            "shortage": False,
            # "이 조건으로 다시 찾기" takes its screen from this queue (a browse turn), so the same list goes there.
            "continuation_queues": {t["target_id"]: (list(ids) if intent.get("browse_more") else []) for t in intent["targets"]}}


structured.plan = pinned_plan


def main():
    for stale in work.glob("memory.sqlite3*"):
        stale.unlink()
    service = ConsumerService(work / "memory.sqlite3", Path(catalog_path), ScenarioGateway(), user_id="mock-user",
                              image_root=Path(image_root), engine="graph", registry=load_registry("lumi-pi-v5.1"))
    service._graph.vision = HashVision([], np.zeros((0, 16)), "mock-vision", lambda phrases: [hvec(p) for p in phrases], scale=10.0)
    server = make_server(service, port)
    print(f"READY http://127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close(); service.close()


main()
