"""Phase 4 (ADR 0026): SigLIP2 vectors in the chat engine, with fake vectors and a fake text encoder (no model)."""
import importlib.util
import unittest

from tests.test_agent import AgentGateway, AgentHarness, graph_available, tool, REQUEST

NUMPY = importlib.util.find_spec("numpy") is not None


def fake_vision(svc, vector_of, encoder):
    """Vectors computed from each product view (the real index is keyed by image; the test catalog is tiny)."""
    from stylemate_memory.graph.vision import Vision
    import numpy as np

    class FakeVision(Vision):
        def vector(self, product):
            if not product or not product.get("image_id"):
                return None
            v = np.asarray(vector_of(product), dtype=np.float32)
            return v / np.linalg.norm(v)

    return FakeVision([], np.zeros((0, 3)), "fake-siglip2", encoder, scale=10.0)


def unit(*xs):
    import numpy as np
    v = np.array(xs, dtype=float)
    return v / np.linalg.norm(v)


@unittest.skipUnless(NUMPY, "numpy is not installed")
class VisionUnitTests(unittest.TestCase):
    def test_verdicts_from_a_prompt_pair_and_the_closest_word(self):
        from stylemate_memory.graph.vision import Vision
        texts = {"plain": unit(0, 1, 0), "logo": unit(1, 0, 0), "minimal": unit(0, 1, 0), "casual": unit(0, 0, 1)}
        encode = lambda phrases: [texts[next(k for k in texts if k in p)] for p in phrases]
        # one clear logo, one in between, eight plain: verdicts are relative to the pool (z-score)
        vecs = [unit(1, 0, 0), unit(1, 1.2, 0)] + [unit(0, 1, 0)] * 8
        ids = list("abcdefghij")
        vision = Vision([f"{x}@1" for x in ids], vecs, "fake", encode, scale=10.0)
        products = [{"product_id": x, "image_id": x, "image_version": 1} for x in ids]
        verdicts = vision.verdicts(products, "with logo", "plain without logo")
        self.assertEqual((verdicts["a"], verdicts["b"], verdicts["c"]), ("yes", "unsure", "no"))
        self.assertEqual(vision.closest_word(unit(0.2, 1, 0.1), {"Minimal": "minimal", "Casual": "casual"}), "Minimal")
        self.assertIsNone(Vision(["a@1"], [unit(1, 0, 0)], "fake", None).verdicts(products, "x", "y"))  # no text tower

    def test_load_is_off_without_a_file(self):
        from stylemate_memory.graph import vision
        self.assertIsNone(vision.load("/nonexistent/siglip2.npz"))


@unittest.skipUnless(NUMPY and graph_available(), "numpy or the optional graph dependency is missing")
class VisionEngineTests(AgentHarness):
    ui = "chat"

    def colour_vision(self, encoder=None):
        # Navy products point one way, beige ones another (the synthetic catalog alternates colours)
        return fake_vision(self.svc, lambda p: unit(1, 0.05 * int(p["product_id"][1:]), 0) if "Navy" in p["facts"].get("Color", [])
                           else unit(0, 0.05 * int(p["product_id"][1:]), 1), encoder)

    def test_similar_follows_the_image(self):
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.svc._graph.vision = self.colour_vision()
        self.start("출근할 때 입을 옷이에요")
        s = self.svc.state()
        card = s["cards"][0]
        colour = next(p for p in self.svc._graph_bridge.products() if p["product_id"] == card["product_id"])["facts"]["Color"]
        seen = set(self.intent()["seen_products"])
        views = {p["product_id"]: p for p in self.svc._graph_bridge.products()}
        left = sum(1 for p in views.values() if p["facts"]["Color"] == colour and p["product_id"] not in seen)
        snapshot = self.svc.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        self.send({"op": "grid_feedback", "round_id": active["id"], "candidate_set_id": s["graph"]["set_id"], "selections": [],
                   "dislikes": [], "similar": card["candidate_id"], "all_bad": False, "text": None, "question_id": None})
        shown = [views[c["product_id"]]["facts"]["Color"] for c in self.svc.state()["cards"]]
        # every unseen look-alike comes before anything else (the tiny catalog may have fewer than four left)
        self.assertEqual(sum(c == colour for c in shown), min(4, left), (colour, shown))

    def test_must_visual_condition_drops_what_the_image_contradicts(self):
        texts = {"with": unit(1, 0, 0), "without": unit(0, 0, 1)}
        encode = lambda phrases: [texts["without" if "without" in p else "with"] for p in phrases]
        logo = {"t00", "t04", "t08"}  # three of twelve images show a big logo in this fake space
        self.service(AgentGateway([{"situations": [], "tools": [
            tool("add_visual_condition", target_id="top", target="큰 로고", direction="absent", strength="must",
                 quote="큰 로고 없는", en="a large logo")]}]))
        self.svc._graph.vision = fake_vision(self.svc, lambda p: unit(1, 0, 0.01 * int(p["product_id"][1:])) if p["product_id"] in logo
                                             else unit(0, 0.02 * int(p["product_id"][1:]), 1), encode)
        self.start("큰 로고 없는 상의")
        shown = {c["product_id"] for c in self.svc.state()["cards"]}
        self.assertTrue(shown and not shown & logo, shown)  # what the image says has a logo left the pool
        graph = self.svc.state()["graph"]
        self.assertEqual(graph["visual_conditions"][0]["status"], "checked")
        self.assertTrue(any(e.get("event") == "visual_check" for e in self.intent()["question_log"]))

    def test_picks_without_a_shared_value_become_a_style_guess(self):
        texts = {"minimal": unit(1, 0, 0), "casual": unit(0, 0, 1)}
        encode = lambda phrases: [texts["minimal" if "minimal" in p else "casual"] for p in phrases]
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.svc._graph.vision = fake_vision(self.svc, lambda p: unit(1, 0.01 * int(p["product_id"][1:]), 0), encode)
        self.start("출근할 때 입을 옷이에요")
        pair = None
        for _ in range(6):  # browse until two cards on screen share no value
            s = self.svc.state()
            last = self.intent()["last_grid"]["cards"]
            pair = next(((a, b) for a in last for b in last if a is not b and not
                         {(k, v) for k, vs in a["facts"].items() for v in vs} & {(k, v) for k, vs in b["facts"].items() for v in vs}), None)
            if pair:
                break
            self.send({"op": "explore"})
        if pair is None:
            self.skipTest("no two cards without a shared value in this catalog")
        snapshot = self.svc.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        self.send({"op": "grid_feedback", "round_id": active["id"], "candidate_set_id": s["graph"]["set_id"],
                   "selections": [{"target_id": "top", "candidate_id": c["candidate_id"], "part_ref": None} for c in pair],
                   "dislikes": [], "similar": None, "all_bad": False, "text": None, "question_id": None})
        guess = [h for h in self.intent()["hypotheses"] if h.get("source") == "image"]
        self.assertEqual([(h["axis"], h["values"]) for h in guess], [("Style", ["Minimal"])])


if __name__ == "__main__":
    unittest.main()
