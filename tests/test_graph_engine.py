"""ADR 0013 graph engine end to end with real SQLite, a synthetic catalog and a scripted model.

Skipped when the optional ``graph`` dependency (langgraph) is not installed.
"""

import base64
import os
import json
from pathlib import Path
import tempfile
import unittest

from stylemate_memory import contracts as c
from stylemate_memory.graph import intent as it, scoring
from stylemate_memory.graph.engine import graph_available
from stylemate_memory.model_io import FakeModelGateway


_UI = None


def setUpModule():
    """These tests describe the 8-card grid screen; the chat screen (default) has its own tests."""
    global _UI
    _UI = os.environ.get("STYLEMATE_UI")
    os.environ["STYLEMATE_UI"] = "grid"


def tearDownModule():
    if _UI is None:
        os.environ.pop("STYLEMATE_UI", None)
    else:
        os.environ["STYLEMATE_UI"] = _UI

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aPioAAAAASUVORK5CYII=")
FITS = ["Wide"] * 4 + ["Straight"] * 4 + ["Skinny"] * 3 + ["Slim"] * 2


def product(index, fit):
    pid = f"g{index:02}"
    return {"format_version": c.CATALOG_FORMAT_VERSION, "product_id": pid,
            "source": {"source_id": "synthetic-graph", "url": f"https://example.invalid/{pid}", "collected_at": "2026-11-01T09:00:00+09:00"},
            "title": f"합성 바지 {pid}", "description": "판매 상품이 아닌 그래프 검증 fixture", "garment_type": "Pants",
            "raw_metadata": {"supplier_type": "Slacks", "supplier_color": "Black" if index % 2 else "Navy", "supplier_fit": fit},
            "labels": [], "images": [{"image_id": f"image-{pid}", "kind": "local", "location": f"{pid}.png",
                                      "source_revision": "synthetic-v1", "sha256": None, "regions": []}]}


class ScriptedGateway(FakeModelGateway):
    """parse_turn v2 answers built from the user's own words; one Fit hypothesis."""

    model = "scripted-graph"

    def __init__(self):
        super().__init__()
        self.calls = []

    def complete(self, instructions, payload, schema):
        properties = schema.get("properties", {})
        self.calls.append("parse" if "situations" in properties else "hypotheses" if "hypotheses" in properties else "other")
        if "hypotheses" in properties:
            key = payload["fea_needs"][0]["key"]
            return {"hypotheses": [{"id": "h1", "target_id": "pants", "fea_keys": [key], "axis": "Fit",
                                    "values": ["Wide", "Straight"], "reason": "편한 착용감은 여유 있는 핏일 수 있다."}]}
        if "situations" not in properties:
            return super().complete(instructions, payload, schema)
        text = next((s for s in payload["sources"] if s["kind"] == "user_text"), None)
        if text is None or "편한" not in text["content"]:
            return {"situations": [], "wishes": [], "questions": []}
        return {"situations": [{"id": "s1", "key": "occasion", "value": "출근", "raw": "출근", "quote": "출근",
                                "source_ids": [text["source_id"]]}],
                "wishes": [{"key": "w1", "content": "출근 때 편한 바지를 원한다.", "target_id": "pants",
                            "source_ids": [text["source_id"]], "quote": "편한 바지", "origin": "explicit",
                            "polarity": "prefer", "strength": "soft", "applies": {"mode": "request", "situation_ids": []},
                            "pi": [], "fea": [{"category": "Functional", "subcategory": "Donning", "tag": "Ease"}], "price": None}],
                "questions": []}


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class GraphEngineTests(unittest.TestCase):
    def setUp(self):
        from stylemate_memory.app import ConsumerService
        self.temp = tempfile.TemporaryDirectory(prefix="lumi-graph-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        images = root / "images"
        images.mkdir()
        records = [product(i, fit) for i, fit in enumerate(FITS)]
        for record in records:
            (images / record["images"][0]["location"]).write_bytes(PNG)
        (root / "catalog.json").write_text(json.dumps(records), encoding="utf-8")
        self.gateway = ScriptedGateway()
        self.root = root
        self.service = ConsumerService(root / "memory.sqlite3", root / "catalog.sqlite3", self.gateway,
                                       user_id="synthetic-user", image_root=images, engine="graph")
        self.addCleanup(self.service.close)
        self.service.import_catalog(root / "catalog.json")
        self.service.build_catalog_maps()
        self.serial = 0

    def send(self, action, ok=True):
        s = self.service.state()
        self.serial += 1
        start = action["op"] == "start_request"
        command = {"contract_version": c.CONTRACT_VERSION, "command_id": f"g-{self.serial}",
                   "request_id": None if start else s["request"]["id"], "expected": None if start else s["expected"],
                   "action": action}
        result = self.service.command(command)
        if ok:
            self.assertNotEqual(result["outcome"], "rejected", result)
        self.service.wait_idle()
        return result, command

    def grid(self, **kw):
        s = self.service.state()
        snapshot = self.service.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        return {"op": "grid_feedback", "round_id": active["id"], "candidate_set_id": s["graph"]["set_id"],
                "selections": [], "dislikes": [], "similar": None, "all_bad": False, "text": None, "question_id": None} | kw

    def test_turn_loop_grid_feedback_adjust_final_and_checkpoint(self):
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": "출근할 때 입을 편한 바지"})
        s = self.service.state()
        graph = s["graph"]
        self.assertEqual(s["operation"], "idle", s["error"])
        self.assertEqual(graph["outcome"], "grid")
        self.assertEqual(len(s["cards"]), 8)
        self.assertEqual(graph["hypotheses"][0]["values"], ["Wide", "Straight"])
        self.assertEqual(graph["situations"], [{"key": "occasion", "value": "출근", "raw": "출근"}])
        self.assertIsNone(s["comparison"])
        memories = len(s["memories"])
        self.assertEqual(memories, 2)  # situation + FEA wish, both pending confirmation

        cards = {c["candidate_id"]: c for c in self.service._graph.intent(s["request"]["id"])["last_grid"]["cards"]}
        wide = [cid for cid, c in cards.items() if c["facts"].get("Fit") == ["Wide"]]
        other = next(cid for cid, c in cards.items() if c["facts"].get("Fit") not in (["Wide"], None))
        self.send(self.grid(selections=[{"target_id": "pants", "candidate_id": w, "part_ref": None} for w in wide], dislikes=[other]))
        s = self.service.state()
        self.assertEqual(s["operation"], "idle", s["error"])
        self.assertEqual(s["graph"]["turn"], 2)
        self.assertEqual(len(s["memories"]), memories)  # an image pick or "별로" never becomes memory by itself
        intent = self.service._graph.intent(s["request"]["id"])
        wide_key = scoring.score_key("pants", it.scope_of(intent), "Fit", "Wide")
        self.assertGreater(intent["scores"][wide_key]["a"], 1.0)
        self.assertEqual(s["graph"]["chips"], [])  # a chip needs repeated evidence
        self.assertEqual(len(intent["dislikes"]), 1)

        # Replaying the same command is idempotent: no extra turn.
        _, last = self.send(self.grid(all_bad=True))
        turn = self.service.state()["graph"]["turn"]
        self.service.command(last)
        self.service.wait_idle()
        self.assertEqual(self.service.state()["graph"]["turn"], turn)

        self.send({"op": "adjust_intent", "action": "pin", "key": wide_key, "feature": None})
        s = self.service.state()
        self.assertTrue(next(ch for ch in s["graph"]["chips"] if ch["key"] == wide_key)["pinned"])
        self.assertTrue(all(c["facts"].get("Fit") == ["Wide"]
                            for c in self.service._graph.intent(s["request"]["id"])["last_grid"]["cards"]))

        self.send({"op": "adjust_intent", "action": "bogus", "key": None, "feature": None}, ok=False)
        snapshot = self.service.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        shortlisted = {i["product_id"] for i in s["graph"]["shortlist"]}  # F8: the final comes from the shortlist
        final = next(c for c in s["cards"] if c["product_id"] in shortlisted)
        self.send({"op": "select_final", "candidate_set_ref": active["candidate_set_ref"], "candidate_id": final["candidate_id"]})
        self.send({"op": "end_request"})
        self.assertEqual(self.service.state()["request"]["status"], "closed")

        # Request deletion erases the graph checkpoints too.
        request_id = s["request"]["id"]
        self.assertIsNotNone(self.service._graph.intent(request_id))
        self.service._graph.forget(request_id)
        self.assertIsNone(self.service._graph.intent(request_id))

    def test_shortlist_collects_every_pick_and_final_comes_from_its_comparison(self):
        """F8/F9: picks of every turn stay in the shortlist; the final product is decided on the shortlist grid."""
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": None})
        picked = []
        for _ in range(3):
            cards = self.service._graph.intent(self.service.state()["request"]["id"])["last_grid"]["cards"]
            # An earlier pick may come back in a non-kept slot two turns later; pick a product not picked yet.
            fresh = next(c for c in cards if c["slot"] != "kept" and c["product_id"] not in picked)
            picked.append(fresh["product_id"])
            self.send(self.grid(selections=[{"target_id": "pants", "candidate_id": fresh["candidate_id"], "part_ref": None}]))
        s = self.service.state()
        shortlist = s["graph"]["shortlist"]
        self.assertEqual([i["product_id"] for i in shortlist], picked)
        self.assertEqual([i["turn"] for i in shortlist], [1, 2, 3])
        self.assertTrue(all(i["title"] and i["image_url"] for i in shortlist))
        self.assertEqual(s["graph"]["progress"]["shortlist_count"], 3)
        self.assertEqual(len(s["memories"]), 0)  # collecting picks stores no memory

        # A card that was never picked cannot become the final product.
        intent = self.service._graph.intent(s["request"]["id"])
        stranger = next(c for c in intent["last_grid"]["cards"] if c["product_id"] not in picked)
        snapshot = self.service.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        self.send({"op": "select_final", "candidate_set_ref": active["candidate_set_ref"],
                   "candidate_id": stranger["candidate_id"]}, ok=False)

        self.send({"op": "adjust_intent", "action": "shortlist_remove", "key": picked[0], "feature": None})
        self.assertEqual([i["product_id"] for i in self.service.state()["graph"]["shortlist"]], picked[1:])
        before = dict(self.service._graph.intent(s["request"]["id"])["scores"])
        self.send({"op": "adjust_intent", "action": "shortlist_compare", "key": None, "feature": None})
        s = self.service.state()
        self.assertTrue(s["graph"]["compare"])
        self.assertEqual(sorted(c["product_id"] for c in s["cards"]), sorted(picked[1:]))
        self.assertEqual(self.service._graph.intent(s["request"]["id"])["scores"], before)  # comparing is not a probe
        snapshot = self.service.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        self.send({"op": "select_final", "candidate_set_ref": active["candidate_set_ref"], "candidate_id": s["cards"][0]["candidate_id"]})
        self.assertEqual(self.service.state()["request"]["final_selection"]["product_id"], s["cards"][0]["product_id"])
        self.send({"op": "explore"})  # "계속 보기" returns to a normal probe grid
        self.assertFalse(self.service.state()["graph"]["compare"])

    def test_picks_stay_first_and_liked_axis_is_credited_per_image(self):
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": None})
        s = self.service.state()
        request_id = s["request"]["id"]
        cards = self.service._graph.intent(request_id)["last_grid"]["cards"]
        picked = cards[2]
        pick = {"target_id": "pants", "candidate_id": picked["candidate_id"], "part_ref": None}
        # A liked axis must exist on that selected card.
        self.send(self.grid(selections=[pick], liked={picked["candidate_id"]: ["Brand"]}), ok=False)
        self.send(self.grid(selections=[], liked={picked["candidate_id"]: ["Fit"]}), ok=False)
        self.send(self.grid(selections=[pick], liked={picked["candidate_id"]: ["Fit"]}))
        intent = self.service._graph.intent(request_id)
        key = scoring.score_key("pants", it.scope_of(intent), "Fit", picked["facts"]["Fit"][0])
        self.assertGreaterEqual(intent["scores"][key]["a"], 1.0 + scoring.REASON_GAIN)
        self.assertIsNone(intent["reason_prompt"])
        grid = intent["last_grid"]["cards"]
        self.assertEqual(len(grid), 8)
        self.assertEqual((grid[0]["slot"], grid[0]["product_id"]), ("kept", picked["product_id"]))
        self.assertEqual(sum(c["product_id"] == picked["product_id"] for c in grid), 1)
        feedback = len(self.service.inspect_request(request_id)["snapshot"]["feedback"])

        # Keeping only the earlier pick records no new evidence; "다 별로" may keep it too.
        kept = {"target_id": "pants", "candidate_id": grid[0]["candidate_id"], "part_ref": None}
        self.send(self.grid(selections=[kept], all_bad=True))
        self.assertEqual(len(self.service.inspect_request(request_id)["snapshot"]["feedback"]), feedback + 1)
        grid = self.service._graph.intent(request_id)["last_grid"]["cards"]
        self.assertEqual(grid[0]["product_id"], picked["product_id"])
        fresh = next(c for c in grid if c["slot"] != "kept")
        self.send(self.grid(selections=[{"target_id": "pants", "candidate_id": fresh["candidate_id"], "part_ref": None}],
                            all_bad=True), ok=False)
        # Deselecting the kept card drops it from the next grid.
        self.send(self.grid(selections=[{"target_id": "pants", "candidate_id": fresh["candidate_id"], "part_ref": None}]))
        grid = self.service._graph.intent(request_id)["last_grid"]["cards"]
        self.assertEqual([c["product_id"] for c in grid if c["slot"] == "kept"], [fresh["product_id"]])

    def test_legacy_ops_rejected_and_no_text_start(self):
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "pants", "garment_type": "Pants"}], "text": None})
        s = self.service.state()
        self.assertEqual(s["graph"]["outcome"], "grid")
        self.assertEqual(self.gateway.calls, [])  # no text, no FEA: no model call
        result, _ = self.send({"op": "respond_comparison", "comparison_ref": {"kind": "comparison", "id": "x"},
                               "decision": "accept"}, ok=False)
        self.assertEqual(result["outcome"], "rejected")


# ---- ADR 0015: tops, gender, consented-memory warm start, end summary, free situations -------------
TOPS = [("men", "Navy", "Regular", "T-shirt"), ("men", "Navy", "Oversized", "Shirt"), ("men", "Black", "Regular", "Shirt"),
        ("men", "Black", "Oversized", "T-shirt"), ("men", "White", "Regular", "T-shirt"), ("men", "White", "Oversized", "Shirt"),
        ("men", "Beige", "Regular", "Shirt"), ("men", "Beige", "Oversized", "T-shirt"), ("men", "Navy", "Slim", "Shirt"),
        ("men", "Grey", "Regular", "T-shirt"), ("men", "Grey", "Oversized", "Shirt"), ("men", "Navy", "Relaxed", "T-shirt"),
        ("women", "Navy", "Regular", "Blouse"), ("women", "Pink", "Oversized", "T-shirt"), ("women", "White", "Slim", "Blouse"),
        ("women", "Black", "Regular", "Shirt"), ("women", "Beige", "Relaxed", "T-shirt"), ("women", "Pink", "Regular", "Blouse"),
        ("women", "Grey", "Oversized", "Shirt"), ("women", "Navy", "Slim", "T-shirt")]


def top(index, gender, color, fit, kind):
    pid = f"t{index:02}"
    return {"format_version": c.CATALOG_FORMAT_VERSION, "product_id": pid,
            "source": {"source_id": "synthetic-top", "url": f"https://example.invalid/{pid}", "collected_at": "2026-11-19T09:00:00+09:00"},
            "title": f"합성 상의 {pid}", "description": None, "garment_type": "Top",
            "raw_metadata": {"gender": gender, "type": [kind], "color": [color], "fit": [fit]}, "labels": [],
            "images": [{"image_id": f"image-{pid}", "kind": "local", "location": f"{pid}.png",
                        "source_revision": "synthetic-v1", "sha256": None, "regions": []}]}


class MemoryGateway(FakeModelGateway):
    """Scripted parse (two fixed sentences), situation link and profile rewrite."""

    model = "scripted-memory"

    def __init__(self):
        super().__init__()
        self.calls = []

    @staticmethod
    def wish(key, content, text_id, quote, applies, pi):
        return {"key": key, "content": content, "target_id": "top", "source_ids": [text_id], "quote": quote,
                "origin": "explicit", "polarity": "prefer", "strength": "soft", "applies": applies,
                "pi": pi, "fea": [], "price": None}

    def complete(self, instructions, payload, schema):
        properties = schema.get("properties", {})
        if "match" in properties:
            self.calls.append(("link", payload["current_situation"], tuple(payload["past_situations"])))
            return {"match": next((p for p in payload["past_situations"] if "회식" in p and "회식" in payload["current_situation"]), None)}
        if "lines" in properties:
            self.calls.append(("profile", len(payload["memories"])))
            return {"lines": [{"memory_id": m["memory_id"], "text": m["text"].replace("좋아해요", "좋아요")} for m in payload["memories"]]}
        if "situations" not in properties:
            return super().complete(instructions, payload, schema)
        self.calls.append(("parse",))
        text = next((s for s in payload["sources"] if s["kind"] == "user_text"), None)
        wishes = []
        if text and "네이비" in text["content"]:
            wishes.append(self.wish("w1", "평소 네이비 레귤러 핏을 좋아해요.", text["source_id"], "네이비",
                                    {"mode": "baseline", "situation_ids": []},
                                    [{"feature": "Color", "values": ["Navy"], "match": "any"},
                                     {"feature": "Fit", "values": ["Regular"], "match": "any"}]))
        if text and "오버사이즈" in text["content"]:
            wishes.append(self.wish("w2", "회식 때는 오버사이즈 핏을 좋아해요.", text["source_id"], "오버사이즈",
                                    {"mode": "request", "situation_ids": []},
                                    [{"feature": "Fit", "values": ["Oversized"], "match": "any"}]))
        return {"situations": [], "wishes": wishes, "questions": []}


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class TopMemoryTests(unittest.TestCase):
    """ADR 0015 end to end: request 1 saves consented memory, request 2 starts from it."""

    def setUp(self):
        from stylemate_memory.app import ConsumerService
        from stylemate_memory.registry import load_registry
        self.temp = tempfile.TemporaryDirectory(prefix="lumi-top-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        images = root / "images"
        images.mkdir()
        records = [top(i, *row) for i, row in enumerate(TOPS)]
        for record in records:
            (images / record["images"][0]["location"]).write_bytes(PNG)
        (root / "catalog.json").write_text(json.dumps(records), encoding="utf-8")
        self.gateway = MemoryGateway()
        self.service = ConsumerService(root / "memory.sqlite3", root / "catalog.sqlite3", self.gateway,
                                       user_id="synthetic-user", image_root=images, engine="graph",
                                       registry=load_registry(c.LUMI_PI_V3_REGISTRY_VERSION))
        self.addCleanup(self.service.close)
        self.service.import_catalog(root / "catalog.json")
        self.service.build_catalog_maps()
        self.serial = 0
        self.gender = {r["product_id"]: r["raw_metadata"]["gender"] for r in records}

    send = GraphEngineTests.send
    grid = GraphEngineTests.grid

    def start(self, text=None, situation=None, gender="men"):
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": text,
                   "gender": gender, "situation": situation})
        s = self.service.state()
        self.assertEqual(s["operation"], "idle", s["error"])
        return s

    def intent(self):
        return self.service._graph.intent(self.service.state()["request"]["id"])

    def summary(self, step, choices=()):
        self.send({"op": "graph_summary", "step": step, "choices": list(choices)})
        return self.service.state()["graph"]["summary"]

    def first_request(self, text, situation, choices):
        self.start(text, situation)
        summary = self.summary("prepare")
        self.assertEqual(summary["status"], "draft")
        by_text = {p["text"]: p["id"] for p in summary["proposals"]}
        saved = self.summary("save", [{"id": by_text[t], "choice": ch} for t, ch in choices])
        self.assertEqual(self.service.state()["request"]["status"], "closed")
        return saved

    def long_term(self):
        rid = self.service.state()["request"]["id"]
        return self.service._run(self.service._graph_bridge.long_term_now, rid)

    def test_gender_filter_warm_start_novelty_and_profile_consent(self):
        s = self.start("평소 네이비 상의 좋아해요", {"kind": "chip", "value": "출근"})
        self.assertEqual(len(s["cards"]), 8)
        self.assertTrue(all(self.gender[c["product_id"]] == "men" for c in s["cards"]))
        self.assertEqual(s["graph"]["situations"], [{"key": "occasion", "value": "출근", "raw": "출근"}])
        self.assertEqual(s["graph"]["memory"]["chips"], [])  # nothing consented yet: cold start, no novelty slot
        self.assertNotIn("novel", s["graph"]["slots"].values())

        summary = self.summary("prepare")
        self.assertEqual([(p["text"], p["suggested"]) for p in summary["proposals"]], [("평소 네이비 레귤러 핏을 좋아해요.", "baseline")])
        self.assertEqual(self.long_term(), [])  # proposing is not saving
        saved = self.summary("save", [{"id": "p1", "choice": "baseline"}])
        self.assertEqual(saved["saved"], ["평소 네이비 레귤러 핏을 좋아해요."])
        self.service.wait_idle()
        memories = self.long_term()
        self.assertEqual([(m["content"], m["conditions"]) for m in memories], [("평소 네이비 레귤러 핏을 좋아해요.", {})])
        profile = self.service.state()["graph"]["summary"]["profile"]
        self.assertEqual(profile["status"], "ready")
        self.assertEqual(profile["changes"][0]["text"], "평소 네이비 레귤러 핏을 좋아요.")
        self.summary("profile", [{"id": profile["changes"][0]["memory_id"], "choice": "accept"}])
        memories = self.long_term()
        self.assertEqual([m["content"] for m in memories], ["평소 네이비 레귤러 핏을 좋아요."])
        self.assertEqual(sorted((b["feature"], tuple(b["values"])) for b in memories[0]["bindings"]),
                         [("Color", ("Navy",)), ("Fit", ("Regular",))])
        rid = self.service.state()["request"]["id"]
        old = self.service.inspect_request(rid)["snapshot"]
        # The original memory is kept as superseded (evidence preserved), not erased.
        rows = self.service._store.connection.execute(
            "SELECT json_extract(payload_json,'$.scope'),json_extract(payload_json,'$.content') FROM v1_memories "
            "WHERE status='superseded'").fetchall()
        self.assertIn(("long_term", "평소 네이비 레귤러 핏을 좋아해요."), [tuple(r) for r in rows])
        self.assertTrue(old["request"]["status"] == "closed")

        # Request 2, another situation: the usual taste starts the grid as soft priors.
        s = self.start(None, {"kind": "chip", "value": "데이트"})
        memory = s["graph"]["memory"]
        self.assertEqual([(c["text"], c["kind"], c["enabled"]) for c in memory["chips"]], [("평소 네이비 레귤러 핏을 좋아요.", "baseline", True)])
        intent = self.intent()
        self.assertEqual(sorted((p["axis"], p["value"]) for p in intent["priors"]), [("Color", "Navy"), ("Fit", "Regular")])
        self.assertEqual(intent["hard"], [])  # memory never becomes a hard filter
        cards = intent["last_grid"]["cards"]
        novel = [c for c in cards if c["slot"] == "novel"]
        self.assertEqual(len(novel), 2)
        self.assertTrue(all("Navy" not in (c["facts"].get("Color") or []) and "Regular" not in (c["facts"].get("Fit") or [])
                            for c in novel))
        self.assertEqual(self.gateway.calls.count(("parse",)), 1)  # no text in request 2: no parse call

        # x on the memory chip removes its priors; the next grid has no novelty slot.
        self.send({"op": "adjust_intent", "action": "memory_off", "key": memory["chips"][0]["memory_id"], "feature": None})
        s = self.service.state()
        self.assertFalse(s["graph"]["memory"]["chips"][0]["enabled"])
        self.assertNotIn("novel", s["graph"]["slots"].values())
        self.send({"op": "adjust_intent", "action": "memory_off", "key": "unknown", "feature": None}, ok=False)

    def test_study_condition_reads_no_memory_and_proposes_nothing(self):
        """ADR 0025: a study condition starts cold even with consented memory, and the end summary keeps nothing."""
        self.first_request("평소 네이비 상의 좋아해요", None, [("평소 네이비 레귤러 핏을 좋아해요.", "baseline")])
        self.assertEqual(len(self.long_term()), 1)
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "평소 네이비 상의 좋아해요",
                   "gender": "men", "situation": None, "condition": "L2"})
        s = self.service.state()
        self.assertEqual(s["graph"]["memory"]["chips"], [])
        self.assertEqual((self.intent()["lt_memories"], self.intent()["priors"]), ([], []))
        self.assertNotIn("novel", s["graph"]["slots"].values())
        self.assertEqual(self.summary("prepare")["proposals"], [])

    def test_free_situation_link_situation_priority_and_novelty_prompt(self):
        self.first_request("평소 네이비 좋아하고 회식엔 오버사이즈", {"kind": "free", "text": "팀 회식"},
                           [("평소 네이비 레귤러 핏을 좋아해요.", "baseline"), ("회식 때는 오버사이즈 핏을 좋아해요.", "situation")])
        memories = self.long_term()
        self.assertEqual(sorted(m["conditions"].get("occasion", "") for m in memories), ["", "팀 회식"])

        # A new free situation: the model links it to the saved raw situation; situation wins on Fit.
        s = self.start(None, {"kind": "free", "text": "회사 회식 자리"})
        self.assertIn(("link", "회사 회식 자리", ("팀 회식",)), self.gateway.calls)
        memory = s["graph"]["memory"]
        self.assertEqual(memory["links"], [{"raw": "회사 회식 자리", "past": "팀 회식", "enabled": True}])
        self.assertEqual([c["kind"] for c in memory["chips"]], ["situation", "baseline"])
        priors = sorted((p["kind"], p["axis"], p["value"]) for p in self.intent()["priors"])
        self.assertEqual(priors, [("baseline", "Color", "Navy"), ("situation", "Fit", "Oversized")])

        # Turning the link off drops the situation memory; the usual taste applies in full again.
        self.send({"op": "adjust_intent", "action": "link_off", "key": None, "feature": None})
        priors = sorted((p["kind"], p["axis"], p["value"]) for p in self.intent()["priors"])
        self.assertEqual(priors, [("baseline", "Color", "Navy"), ("baseline", "Fit", "Regular")])

        # "평소랑 다르게" asks once; yes dims memory and keeps one novelty slot.
        self.send(self.grid(text="이번엔 평소랑 다르게 보고 싶어요"))
        self.assertTrue(self.service.state()["graph"]["memory"]["novelty_prompt"])
        self.send({"op": "adjust_intent", "action": "novelty_yes", "key": None, "feature": None})
        s = self.service.state()
        self.assertEqual(s["graph"]["memory"]["mode"], "dim")
        self.assertFalse(s["graph"]["memory"]["novelty_prompt"])
        self.assertEqual(list(s["graph"]["slots"].values()).count("novel"), 1)

    def test_converged_images_and_final_product_become_situation_memory(self):
        self.first_request("평소 네이비 상의 좋아해요", None, [("평소 네이비 레귤러 핏을 좋아해요.", "baseline")])
        self.start(None, {"kind": "chip", "value": "데이트"})
        for _ in range(3):
            cards = self.intent()["last_grid"]["cards"]
            navy = [c["candidate_id"] for c in cards if "Navy" in (c["facts"].get("Color") or [])]
            self.send(self.grid(selections=[{"target_id": "top", "candidate_id": n, "part_ref": None} for n in navy]))
        s = self.service.state()
        self.assertIn(("Color", "Navy"), [(ch["feature"], ch["value"]) for ch in s["graph"]["chips"]])
        snapshot = self.service.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        final = next(c for c in self.intent()["last_grid"]["cards"] if "Navy" in (c["facts"].get("Color") or []))
        self.send({"op": "select_final", "candidate_set_ref": active["candidate_set_ref"], "candidate_id": final["candidate_id"]})
        summary = self.summary("prepare")
        texts = [p["text"] for p in summary["proposals"]]
        self.assertIn("네이비 쪽이 좋아요.", texts)
        self.assertEqual(summary["situation_label"], "데이트")
        self.assertTrue(all(p["suggested"] == "situation" for p in summary["proposals"]))
        choices = [{"id": p["id"], "choice": "situation" if p["text"] == "네이비 쪽이 좋아요." else "skip"} for p in summary["proposals"]]
        saved = self.summary("save", choices)
        self.assertEqual(saved["saved"], ["네이비 쪽이 좋아요."])
        self.service.wait_idle()
        situational = [m for m in self.long_term() if m["conditions"]]
        self.assertEqual([(m["content"], m["conditions"]) for m in situational], [("네이비 쪽이 좋아요.", {"occasion": "데이트"})])

    def test_skip_saves_nothing_and_women_filter(self):
        s = self.start("평소 네이비 상의 좋아해요", None, gender="women")
        self.assertTrue(all(self.gender[c["product_id"]] == "women" for c in s["cards"]))
        self.assertEqual(len(s["cards"]), 8)
        self.summary("prepare")
        summary = self.summary("save", [{"id": "p1", "choice": "skip"}])
        self.assertEqual(summary["saved"], [])
        self.assertEqual(self.service.state()["request"]["status"], "closed")
        self.assertEqual(self.long_term(), [])
        # "이 상황만" needs a situation; none was given.
        self.start("평소 네이비 상의 좋아해요", None)
        self.summary("prepare")
        result, _ = self.send({"op": "graph_summary", "step": "save", "choices": [{"id": "p1", "choice": "situation"}]}, ok=False)
        self.assertEqual(result["outcome"], "rejected")


def v3_product(index, garment, kind, fit, weight):
    pid = f"v{index:02}"
    return {"format_version": c.CATALOG_FORMAT_VERSION, "product_id": pid,
            "source": {"source_id": "synthetic-v3", "url": f"https://example.invalid/{pid}", "collected_at": "2026-11-25T09:00:00+09:00"},
            "title": f"합성 v3 {pid}", "description": None, "garment_type": garment,
            "raw_metadata": {"gender": "men", "type": [kind], "color": ["Navy" if index % 2 else "Black"], "fit": [fit],
                             "weight": [weight], "pi_v3": {"price_krw": 50000 + index, "axes": {"Fit": {"score": 2.0}}}},
            "labels": [], "images": [{"image_id": f"image-{pid}", "kind": "local", "location": f"{pid}.png",
                                      "source_revision": "synthetic-v1", "sha256": None, "regions": []}]}


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class PIV3RuntimeTests(unittest.TestCase):
    """lumi-pi-v3 (ADR 0016): one runtime dictionary serves top and bottom requests; Weight is a mapped axis."""

    def setUp(self):
        from stylemate_memory.app import ConsumerService
        from stylemate_memory.registry import load_registry
        self.temp = tempfile.TemporaryDirectory(prefix="lumi-v3-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        images = root / "images"
        images.mkdir()
        fits = ["Slim", "Regular", "Relaxed", "Oversized"]
        records = ([v3_product(i, "Top", "T-shirt" if i % 2 else "Shirt", fits[i % 4], "Light") for i in range(10)]
                   + [v3_product(i, "Bottom", "Trousers" if i % 2 else "Jeans", fits[i % 4], "Heavy") for i in range(10, 20)])
        for record in records:
            (images / record["images"][0]["location"]).write_bytes(PNG)
        (root / "catalog.json").write_text(json.dumps(records), encoding="utf-8")
        self.service = ConsumerService(root / "memory.sqlite3", root / "catalog.sqlite3", FakeModelGateway(),
                                       user_id="synthetic-user", image_root=images, engine="graph",
                                       registry=load_registry(c.LUMI_PI_V3_REGISTRY_VERSION))
        self.addCleanup(self.service.close)
        self.service.import_catalog(root / "catalog.json")
        self.service.build_catalog_maps()
        self.serial = 0
        self.garment = {r["product_id"]: r["garment_type"] for r in records}

    send = GraphEngineTests.send

    def test_top_and_bottom_requests_use_their_own_products(self):
        garments = [g["value"] for g in self.service.state()["garment_types"]]
        self.assertEqual(garments, ["Top", "Bottom"])
        for garment in ("Bottom", "Top"):
            self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                       "targets": [{"target_id": "t", "garment_type": garment}], "text": None, "gender": "men",
                       "situation": None})
            s = self.service.state()
            self.assertEqual(s["operation"], "idle", s["error"])
            self.assertEqual(len(s["cards"]), 8)
            self.assertTrue(all(self.garment[card["product_id"]] == garment for card in s["cards"]))
            facts = self.service._graph.intent(s["request"]["id"])["last_grid"]["cards"][0]["facts"]
            self.assertEqual(facts.get("Weight"), ["Heavy" if garment == "Bottom" else "Light"])
            self.send({"op": "end_request"})

    grid = GraphEngineTests.grid

    def ask(self):
        return self.service.state()["graph"]["ask"]

    def answer(self, ask, choice="options", ids=(), strengths=None, switch_to=None, ok=True):
        action = {"op": "answer_question", "question_id": ask["question_id"], "choice": choice, "option_ids": list(ids),
                  "switch_to": switch_to}
        if strengths:
            action["strengths"] = strengths
        return self.send(action, ok=ok)

    def intent(self):
        return self.service._graph.intent(self.service.state()["request"]["id"])

    def start_top(self):
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "t", "garment_type": "Top"}], "text": None, "gender": "men", "situation": None})

    def test_question_loop_v1_modes_answers_and_comparison(self):
        """ADR 0020 scenario: photo chips -> skip -> shared-value chips -> relative adjust -> comparison offer."""
        self.start_top()
        s = self.service.state()
        self.assertTrue(s["graph"]["question_loop"])  # default on
        ask = s["graph"]["ask"]
        # T1: Type is not settled, so it is asked with photo options (multi-select), each with its image.
        self.assertEqual((ask["mode"], ask["axis"], ask["multi"]), ("photo_chips", "Type", True))
        self.assertTrue(all(o["image_url"].startswith("/api/images/") for o in ask["options"]))
        self.assertNotIn("value", ask["options"][0])
        self.answer({"question_id": "q-unknown"}, choice="skip", ok=False)
        set_id = s["graph"]["set_id"]
        shirt = next(o for o in ask["options"] if o["label"] in ("셔츠", "Shirt"))
        self.answer(ask, ids=[shirt["id"]])
        s = self.service.state()
        intent = self.intent()
        self.assertNotEqual(s["graph"]["set_id"], set_id)  # a confirmed value redraws the grid
        self.assertEqual(intent["pinned"], [])  # multi photo answer = L3, not "이 값들만"
        self.assertTrue(any(c["feature"] == "Type" and c["confirmed"] for c in s["graph"]["chips"]))
        # T2: the next gap (Color by name, or Fit with photos while types are mixed); skipping changes nothing.
        ask = s["graph"]["ask"]
        self.assertIn((ask["mode"], ask["axis"]), [("text_options", "Color"), ("photo_chips", "Fit")])
        set_id = s["graph"]["set_id"]
        before = (dict(self.intent()["scores"]), list(self.intent()["pinned"]))
        self.answer(ask, choice="skip")
        s = self.service.state()
        self.assertIsNone(s["graph"]["ask"])
        self.assertEqual(s["graph"]["set_id"], set_id)  # skip keeps the grid and changes no value
        self.assertEqual((self.intent()["scores"], self.intent()["pinned"]), before)
        self.assertEqual(self.intent()["skipped_axes"], [["t", ask["axis"]]])
        # T3: two fresh picks sharing Type and Color raise the shared-value chips (reactive, no ASK_GAP).
        cards = self.intent()["last_grid"]["cards"]
        pair = next((a, b) for a in cards for b in cards if a["candidate_id"] < b["candidate_id"]
                    and a["facts"].get("Type") == b["facts"].get("Type") and a["facts"].get("Color") == b["facts"].get("Color"))
        self.send(self.grid(selections=[{"target_id": "t", "candidate_id": c["candidate_id"], "part_ref": None} for c in pair]))
        s = self.service.state()
        ask = s["graph"]["ask"]
        self.assertEqual(ask["mode"], "reason_chips")
        self.assertIsNone(s["graph"]["reason_prompt"])  # one question per screen
        by_axis = {o["axis"]: o for o in ask["options"]}
        self.assertTrue({"Type", "Color"} <= set(by_axis))
        self.answer(ask, ids=[by_axis["Type"]["id"], by_axis["Color"]["id"]],
                    strengths={by_axis["Type"]["id"]: "only", by_axis["Color"]["id"]: "more"})
        intent = self.intent()
        self.assertEqual([p["key"].split("|")[2] for p in intent["pinned"]], ["Type"])  # 꼭 있어야 해요 = L4
        # T4: "있으면 좋아요" asks the relative adjustment around the first picked product.
        ask = self.ask()
        self.assertEqual(ask["mode"], "relative_adjust")
        self.assertIn(ask["base"]["product_id"], [c["product_id"] for c in pair])
        self.assertTrue(ask["base"]["image_url"])
        looser = next(o for o in ask["options"] if o["label"] == "조금 더 여유롭게")
        self.answer(ask, ids=[looser["id"]])
        intent = self.intent()
        self.assertEqual(intent["v3_targets"], [{"target_id": "t", "axis": "Fit", "score": 2.5, "base": 2.0, "direction": 1,
                                                 "said": "조금 더 여유롭게"}])
        # T5: enough turns and two shortlisted picks -> offer the comparison; "비교해 볼게요" opens the shortlist grid.
        ask = self.ask()
        self.assertEqual(ask["mode"], "propose_compare")
        self.answer(ask, ids=["compare"])
        s = self.service.state()
        self.assertTrue(s["graph"]["compare"])
        log = self.intent()["question_log"]
        self.assertEqual([e["event"] for e in log if e["event"] == "ask"], ["ask"] * 5)
        self.assertTrue(all(e["decision"]["decided_by"] == "rule" for e in log if e["event"] == "ask"))
        self.assertEqual(s["memories"], [])  # answers never create memory (ADR 0007, 0013 decision 9)

    def test_text_reply_closes_the_question_and_an_unknown_term_asks_with_photos(self):
        self.start_top()
        ask = self.ask()
        self.answer(ask, choice="switch", switch_to="text_options")
        ask = self.ask()
        self.assertEqual((ask["mode"], ask["axis"]), ("text_options", "Type"))
        self.send(self.grid(text="그게 뭐예요?"))
        intent = self.intent()
        self.assertIn("text_answer", [e["event"] for e in intent["question_log"]])
        self.assertEqual(intent["term_unknown"], ["Type"])
        self.assertEqual(intent["mode_pref"], {"t:Type": "text_options"})
        ask = self.ask()
        self.assertEqual((ask["mode"], ask["axis"]), ("photo_chips", "Type"))  # 3-mapping 7절 낯선 용어

    def test_loop_off_keeps_the_grid_only_flow(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"STYLEMATE_QUESTION_LOOP": "off"}):
            self.start_top()
            s = self.service.state()
            self.assertFalse(s["graph"]["question_loop"])
            self.assertIsNone(s["graph"]["ask"])
            self.assertEqual(len(s["cards"]), 8)

@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class StudyConditionTests(unittest.TestCase):
    """ADR 0025: B (no questions, no contrast credit, no panel), L1 (+ questions), L2 (+ panel); all without memory."""

    setUp = PIV3RuntimeTests.setUp
    send = GraphEngineTests.send
    grid = GraphEngineTests.grid
    intent = PIV3RuntimeTests.intent

    def start(self, condition, ok=True):
        action = {"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                  "targets": [{"target_id": "t", "garment_type": "Top"}], "text": None, "gender": "men", "situation": None}
        if condition is not None:
            action["condition"] = condition
        return self.send(action, ok=ok)

    def pick_pair(self):
        cards = self.intent()["last_grid"]["cards"]
        pair = next((a, b) for a in cards for b in cards if a["candidate_id"] < b["candidate_id"]
                    and a["facts"].get("Type") == b["facts"].get("Type") and a["facts"].get("Color") == b["facts"].get("Color"))
        self.send(self.grid(selections=[{"target_id": "t", "candidate_id": c["candidate_id"], "part_ref": None} for c in pair]))
        return pair

    def pin(self):
        from stylemate_memory.graph import intent as it
        from stylemate_memory.graph import scoring
        key = scoring.score_key("t", it.scope_of(self.intent()), "Type", "Shirt")
        set_id = self.service.state()["graph"]["set_id"]
        self.send({"op": "adjust_intent", "action": "pin", "key": key, "feature": None})
        return key, set_id

    def test_b_has_no_questions_no_contrast_credit_and_no_panel(self):
        self.start("B")
        g = self.service.state()["graph"]
        self.assertEqual((g["condition"], g["panel"]), ("B", False))
        self.assertIsNone(g["ask"])
        self.assertEqual(len(self.service.state()["cards"]), 8)
        pair = self.pick_pair()
        g, intent = self.service.state()["graph"], self.intent()
        self.assertIsNone(g["ask"])  # L1/L2 would ask the shared-value chips here
        self.assertIsNone(g["reason_prompt"])
        self.assertEqual(intent["exposures"], {})  # no image-contrast pass at all
        self.assertEqual({s["product_id"] for s in g["shortlist"]}, {c["product_id"] for c in pair})  # picks still fill the shortlist
        key, set_id = self.pin()
        self.assertEqual(self.intent()["pinned"], [])  # no panel to edit
        self.assertEqual(self.service.state()["graph"]["set_id"], set_id)
        self.assertFalse(any(e["event"] == "ask" for e in self.intent()["question_log"]))

    def test_hard_fea_blocks_the_final_pick_only_where_it_can_be_asked(self):
        """ADR 0025 B: FEA hypotheses count as "원함" without a question, so a hard FEA need cannot block the pick."""
        from unittest import mock
        for condition, ok in (("B", True), ("L2", False)):
            self.start(condition)
            if condition == "L2":
                self.answer_skip()
            pair = self.pick_pair()
            snapshot = self.service.inspect_request(self.service.state()["request"]["id"])["snapshot"]
            active = next(r for r in snapshot["rounds"] if r["status"] == "active")
            final = next(c for c in self.intent()["last_grid"]["cards"] if c["product_id"] == pair[0]["product_id"])
            real = self.service._graph.intent
            with mock.patch.object(self.service._graph, "intent", lambda rid: (real(rid) or {}) | {"unresolved_hard_fea": True}):
                result, _ = self.send({"op": "select_final", "candidate_set_ref": active["candidate_set_ref"],
                                       "candidate_id": final["candidate_id"]}, ok=ok)
            if not ok:
                self.assertEqual(result["outcome"], "rejected")
            self.send({"op": "end_request"})

    def test_l1_asks_but_has_no_panel(self):
        self.start("L1")
        g = self.service.state()["graph"]
        self.assertEqual((g["condition"], g["panel"]), ("L1", False))
        self.assertEqual(g["ask"]["mode"], "photo_chips")
        self.answer_skip()
        self.pick_pair()
        self.assertEqual(self.service.state()["graph"]["ask"]["mode"], "reason_chips")
        self.pin()
        self.assertEqual(self.intent()["pinned"], [])

    def test_l2_asks_and_the_panel_edits(self):
        self.start("L2")
        g = self.service.state()["graph"]
        self.assertEqual((g["condition"], g["panel"]), ("L2", True))
        self.assertIsNotNone(g["ask"])
        key, _ = self.pin()
        self.assertEqual(self.intent()["pinned"], [{"key": key}])

    def test_normal_lumi_env_default_and_invalid_condition(self):
        import os
        from unittest import mock
        self.start(None)
        g = self.service.state()["graph"]
        self.assertNotIn("condition", g)  # the normal LUMI view keeps its fields
        self.assertNotIn("panel", g)
        self.send({"op": "end_request"})
        with mock.patch.dict(os.environ, {"LUMI_STUDY_CONDITION": "b"}):
            self.start(None)
            self.assertEqual(self.service.state()["graph"]["condition"], "B")
            self.send({"op": "end_request"})
            self.start("L1")  # the page's condition wins over the server default
            self.assertEqual(self.service.state()["graph"]["condition"], "L1")
            self.send({"op": "end_request"})
        result, _ = self.start("L3", ok=False)
        self.assertEqual(result["outcome"], "rejected")

    def answer_skip(self):
        ask = self.service.state()["graph"]["ask"]
        self.send({"op": "answer_question", "question_id": ask["question_id"], "choice": "skip", "option_ids": [], "switch_to": None})

    def seeded(self, condition):
        self.start(condition)
        while self.service.state()["graph"]["ask"]:
            self.answer_skip()
        self.send(self.grid())  # turn 2
        self.send(self.grid())  # the third set carries the seed
        return self.intent()

    def test_seed_enters_after_the_second_set_in_every_condition(self):
        """ADR 0025 decision 5: the same seeded 꼭 value at the same point in B, L1 and L2; a sentence names it."""
        for condition in ("B", "L1", "L2"):
            intent = self.seeded(condition)
            seed = intent["study_seed"]
            self.assertEqual((seed["status"], seed["turn"], seed["axis"]), ("active", 3, "Color"), condition)
            self.assertTrue(any(h["feature"] == "Color" and h["values"] == [seed["value"]] for h in intent["hard"]))
            cards = [c for c in intent["last_grid"]["cards"] if c["slot"] != "kept"]
            self.assertTrue(cards and all(seed["value"] in c["facts"].get("Color", []) for c in cards), condition)
            g = self.service.state()["graph"]
            self.assertTrue(any("꼭 원하시는 걸로" in n["text"] for n in g["notices"]), condition)
            said = [s for s in g["said"] if s["key"] == seed["key"]]
            self.assertEqual(len(said), 1)  # L2 shows it in the panel; B/L1 hide the panel on the page
            self.assertNotIn("seed", json.dumps(g, ensure_ascii=False))  # nothing on the page names the manipulation
            events = [e["event"] for e in intent["study_log"]]
            self.assertIn("seed", events)
            self.assertGreaterEqual(events.count("input"), 3)
            self.send({"op": "end_request"})

    def test_seed_correction_in_the_panel_and_in_words(self):
        intent = self.seeded("L2")
        key = intent["study_seed"]["key"]
        self.send({"op": "adjust_intent", "action": "said_remove", "key": key, "feature": None})
        seed = self.intent()["study_seed"]
        self.assertEqual((seed["status"], seed["how"]), ("corrected", "panel_remove"))
        self.assertFalse(any(h.get("feature") == "Color" for h in self.intent()["hard"]))
        self.send({"op": "end_request"})
        intent = self.seeded("B")
        self.send({"op": "adjust_intent", "action": "said_remove", "key": intent["study_seed"]["key"], "feature": None})
        self.assertEqual(self.intent()["study_seed"]["status"], "active")  # B has no panel to edit
        # In words: a later wish on the same axis replaces the seeded value (any condition)
        intent = self.intent()
        intent["wishes"].append({"key": "t9-w1", "target_id": "t", "content": "색", "quote": "아무 색", "origin": "explicit",
                                 "polarity": "indifferent", "strength": "soft", "applies": {"mode": "request", "situation_ids": []},
                                 "pi": [{"feature": "Color", "values": ["Black"], "match": "any"}], "fea": [], "price": None,
                                 "source_ids": [], "evidence_ids": []})
        from stylemate_memory.graph import study
        study.track(intent)
        self.assertEqual((intent["study_seed"]["status"], intent["study_seed"]["how"]), ("corrected", "text"))
        self.assertFalse(any(w["key"] == intent["study_seed"]["key"] for w in intent["wishes"]))
        self.send({"op": "end_request"})

    def test_metrics_script_reads_the_study_requests(self):
        import io
        import importlib.util
        from contextlib import redirect_stdout
        intent = self.seeded("L2")
        self.send({"op": "adjust_intent", "action": "said_remove", "key": intent["study_seed"]["key"], "feature": None})
        rid = self.service.state()["request"]["id"]
        self.send({"op": "end_request"})
        self.start(None)  # the normal LUMI is not a study row
        self.send({"op": "end_request"})
        spec = importlib.util.spec_from_file_location("extract_study_metrics",
                                                      Path(__file__).resolve().parents[1] / "scripts" / "extract_study_metrics.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        root = Path(self.temp.name)
        cards = root / "cards.json"
        cards.write_text(json.dumps({rid: {"must": {"Type": ["Shirt", "T-shirt"]}, "want": {"Fit": ["Slim"]}}}), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(script.main(["--db", str(root / "memory.sqlite3"), "--cards", str(cards), "--format", "jsonl"]), 0)
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r["request_id"] for r in rows], [rid])
        row = rows[0]
        self.assertEqual((row["condition"], row["seed_status"], row["seed_how"], row["seed_turns_to_fix"]),
                         ("L2", "corrected", "panel_remove", 0))
        self.assertEqual(row["panel_edits_by_action"], {"said_remove": 1})
        self.assertGreaterEqual(row["questions_asked"], 1)
        self.assertIsNone(row["final_product_id"])  # ended without a final pick
        from stylemate_memory.graph import study
        last = self.service._graph.intent(rid)
        card = last["last_grid"]["cards"][0]
        done = study.summarize(last, {"candidate_id": card["candidate_id"]}, {"must": {"Type": ["Shirt", "T-shirt"]}})
        self.assertEqual((done["final_product_id"], done["must_fit"]), (card["product_id"], 1.0))

    def test_seed_off_and_normal_lumi(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"LUMI_STUDY_SEED_TURN": "0"}):
            self.assertNotIn("study_seed", self.seeded("L2"))
            self.send({"op": "end_request"})
        self.start(None)
        while self.service.state()["graph"]["ask"]:
            self.answer_skip()
        self.send(self.grid())
        self.send(self.grid())
        self.assertNotIn("study_seed", self.intent())
        self.assertEqual(self.intent().get("study_log", []), [])


if __name__ == "__main__":
    unittest.main()
