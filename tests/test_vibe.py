"""Proposed ADR 0027: the vibe layer on ADR 0026's SigLIP2 space, with fake vectors and a fake text encoder (no model).

The twelve synthetic tops sit on a circle (t00 ... t11, 0.5 rad apart); a said feeling "cozy" points at t05.
"""
import math
import os
import unittest
from unittest import mock

from tests.test_agent import REQUEST, AgentGateway, AgentHarness, graph_available, tool
from tests.test_vision import NUMPY, fake_vision, unit

COZY = 5  # the product a said "포근한" (cozy) points at


def on_circle(index):
    return unit(math.cos(index * 0.5), math.sin(index * 0.5), 0.1)


def encoder(phrases):
    """cozy -> t05; minimal -> t00; anything else -> straight up (no product leans there)."""
    return [on_circle(COZY) if "cozy" in p else on_circle(0) if "minimal" in p else unit(0, 0, 1) for p in phrases]


def impression(en="a soft, cozy, warm-looking knit"):
    return AgentGateway([{"situations": [], "tools": [
        tool("add_impression", target_id="top", quote="포근한", content="포근한 상의를 원한다.",
             fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
             hypotheses=[], strength="soft", applies=REQUEST, en=en)]}])


@unittest.skipUnless(NUMPY and graph_available(), "numpy or the optional graph dependency is missing")
class VibeTests(AgentHarness):
    ui = "chat"

    def setUp(self):
        super().setUp()
        previous = os.environ.pop("STYLEMATE_VIBE", None)
        self.addCleanup(lambda: os.environ.pop("STYLEMATE_VIBE", None) if previous is None
                        else os.environ.__setitem__("STYLEMATE_VIBE", previous))

    def vision(self, encode=encoder):
        self.svc._graph.vision = fake_vision(self.svc, lambda p: on_circle(int(p["product_id"][1:])), encode)
        return self.svc._graph.vision

    def cards(self):
        return self.intent()["last_grid"]["cards"]

    def feedback(self, picks=(), all_bad=False):
        s = self.svc.state()
        active = next(r for r in self.svc.inspect_request(s["request"]["id"])["snapshot"]["rounds"] if r["status"] == "active")
        self.send({"op": "grid_feedback", "round_id": active["id"], "candidate_set_id": s["graph"]["set_id"],
                   "selections": [{"target_id": "top", "candidate_id": c["candidate_id"], "part_ref": None} for c in picks],
                   "dislikes": [], "similar": None, "all_bad": all_bad, "text": None, "question_id": None})

    def products(self):
        self.svc._graph_bridge._targets = self.intent()["targets"]
        return self.svc._graph_bridge.products()

    # ---- said feeling ----------------------------------------------------------------------------------------

    def test_said_feeling_leads_the_first_screen(self):
        self.service(impression())
        self.vision()
        self.start("포근한 상의")
        intent = self.intent()
        self.assertEqual([(t["quote"], t["en"]) for t in intent["vibe"]["text"]], [("포근한", "a soft, cozy, warm-looking knit")])
        self.assertIn("t05", [c["product_id"] for c in self.cards()])
        view = self.svc.state()["graph"]["vibe"]
        self.assertEqual((view["texts"][0]["quote"], view["text_share"]), ("포근한", 1.0))
        why = {c["product_id"]: c.get("why") for e in self.svc.state()["graph"]["chat"] if e.get("kind") == "cards" for c in e["cards"]}
        self.assertEqual(why.get("t05"), "‘포근한’ 느낌")
        self.assertTrue(intent["hypotheses"] == [] or all(h["axis"] for h in intent["hypotheses"]))  # FEA->PI still runs alongside

    def test_picks_take_over_from_the_words(self):
        from stylemate_memory.graph import vibe
        self.service(impression())
        vision = self.vision()
        self.start("포근한 상의")
        intent = self.intent() | {"shortlist": [{"product_id": "t00", "target_id": "top"}, {"product_id": "t01", "target_id": "top"}]}
        scores, summary = vibe.rank(vision, intent, self.products())
        # k=1 said + n=2 picked: the picked side (t00, t01 and their neighbour t11) now outranks the said one (t05)
        self.assertGreater(scores[("t11", "top")], scores[("t05", "top")])
        self.assertEqual(summary["lead"], "photo")
        self.assertAlmostEqual(vibe.TEXT_K / (vibe.TEXT_K + 2), 1 / 3)

    def test_without_a_text_tower_the_words_wait(self):
        self.service(impression())
        self.vision(encode=None)
        self.start("포근한 상의")
        view = self.svc.state()["graph"]["vibe"]
        self.assertEqual([t["quote"] for t in view["texts"]], ["포근한"])  # kept; used once a text tower is there
        self.assertIsNone(view["text_share"])

    # ---- passes ----------------------------------------------------------------------------------------------

    def test_another_direction_demotes_look_alikes_only_when_turned_on(self):
        from stylemate_memory.graph import vibe
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        vision = self.vision()
        self.start("출근할 때 입을 옷이에요")
        self.send({"op": "explore"})  # "같은 방향으로 더 보기" without a pick teaches nothing
        self.assertEqual((self.intent().get("vibe") or {}).get("neg", []), [])
        shown = [c["product_id"] for c in self.cards()]
        self.feedback(all_bad=True)
        intent = self.intent() | {"shortlist": []}
        self.assertEqual([p for _, p in intent["vibe"]["neg"]], shown)
        self.assertEqual(vibe.rank(vision, intent, self.products())[0], {})  # gamma 0 by default (simulation)
        with mock.patch.dict(os.environ, {"STYLEMATE_VIBE_NEG": "0.4"}):
            scores, _ = vibe.rank(vision, intent, self.products())
        views = {k[0]: p for p in self.products() for k in [(p["product_id"], "top")]}
        away = vision.centroid([views[p] for p in shown])
        closest = max(views, key=lambda pid: float(vision.vector(views[pid]) @ away))
        self.assertEqual(min(scores, key=scores.get)[0], closest)  # the closest look-alike loses most
        self.assertTrue(all(s <= 0 for s in scores.values()))     # nothing is pushed up for being "opposite"

    def test_unpicked_neighbours_of_a_pick_teach_nothing(self):
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.vision()
        self.start("출근할 때 입을 옷이에요")
        self.feedback(picks=self.cards()[:1])
        self.assertEqual(self.intent()["vibe"]["neg"], [])  # often close to what the user wants (simulation)

    # ---- panel edits -----------------------------------------------------------------------------------------

    def test_drop_a_said_feeling_and_clear_the_feeling(self):
        self.service(impression())
        self.vision()
        self.start("포근한 상의")
        text_id = self.svc.state()["graph"]["vibe"]["texts"][0]["id"]
        self.send({"op": "adjust_intent", "action": "vibe_text_off", "key": text_id, "feature": None})
        self.assertEqual(self.intent()["vibe"]["text"], [])
        cards = self.cards()
        self.feedback(picks=cards[:1])
        self.send({"op": "adjust_intent", "action": "vibe_reset", "key": None, "feature": None})
        intent = self.intent()
        self.assertEqual((intent["vibe"]["text"], intent["vibe"]["neg"]), ([], []))
        self.assertEqual([s["product_id"] for s in intent["shortlist"]], [cards[0]["product_id"]])  # picks stay

    # ---- where it is off -------------------------------------------------------------------------------------

    def test_study_conditions_keep_the_adr_0026_base(self):
        self.service(impression())
        self.vision()
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "포근한 상의", "gender": "women",
                   "situation": None, "condition": "L2"})
        self.assertEqual((self.intent().get("vibe") or {}).get("text", []), [])
        self.assertIsNone(self.svc.state()["graph"]["vibe"])

    def test_off_switch_keeps_the_adr_0026_base(self):
        os.environ["STYLEMATE_VIBE"] = "off"
        self.service(impression())
        self.vision()
        self.start("포근한 상의")
        self.assertEqual((self.intent().get("vibe") or {}).get("text", []), [])
        self.assertIsNone(self.svc.state()["graph"]["vibe"])

    # ---- diversity -------------------------------------------------------------------------------------------

    def test_diversity_lets_a_different_look_past_a_near_copy(self):
        from stylemate_memory.graph import vibe
        from stylemate_memory.graph.vision import Vision
        import numpy as np
        vision = Vision(["a1@1", "a2@1", "a3@1", "b1@1"],
                        np.stack([unit(1, 0, 0), unit(1, 0.05, 0), unit(1, 0.6, 0), unit(0, 1, 0)]), "fake", None)
        products = [{"product_id": p, "image_id": p, "image_version": 1} for p in ("a1", "a2", "a3", "b1")]
        order = vibe.diverse_order(vision, products, {"a1": 3.0, "a2": 2.97, "a3": 2.9, "b1": 2.5}, 3)
        # a2 is a1 in another colour (cosine > 0.9) and waits; a3 is a different but related look and stays
        self.assertEqual([p["product_id"] for p in order[:3]], ["a1", "a3", "b1"])

    def test_similar_turns_skip_diversity(self):
        from stylemate_memory.graph import grid, intent as it
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.vision()
        self.start("출근할 때 입을 옷이에요")
        intent = self.intent()
        spread = mock.Mock(side_effect=lambda ranked, totals, need: ranked)
        score = lambda p: 0.0
        score.diversity = spread
        products = self.products()
        grid.plan_grid(products, intent["targets"], intent, it.scope_of(intent), 2, seed="s", image_score=score)
        self.assertTrue(spread.called)
        spread.reset_mock()
        anchor = {"product_id": "t00", "target_id": "top", "facts": {}, "strong": True}
        grid.plan_grid(products, intent["targets"], intent, it.scope_of(intent), 2, seed="s", anchor=anchor, image_score=score)
        self.assertFalse(spread.called)  # "비슷한 옷 보기": the user asked for look-alikes

    def test_agent_schema_carries_the_english_description(self):
        from stylemate_memory.graph import agent
        schema = agent.agent_schema()
        text = str(schema)
        self.assertIn("'en'", text[text.index("add_impression"):text.index("add_visual_condition")])


if __name__ == "__main__":
    unittest.main()
