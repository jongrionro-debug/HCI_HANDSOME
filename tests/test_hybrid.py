"""ADR 0030 L2: the same structured core as L1 plus the SigLIP visual complement, with fake vectors and a fake
text encoder (no model, no network). Checks docs/specs/study-systems.md "L2 경계": the core state is the same as
L1's, each visual path really runs and is logged, required constraints hold, and a missing vector or encoder
stops the task instead of running it like L1.
"""
import importlib.util
import json
import re
import unittest

from stylemate_memory.graph import preferences as prefs, structured
from tests.test_agent import graph_available, tool
from tests.test_structured import StructuredHarness, feeling, named, turn
from tests import test_structured as structured_tests

NUMPY = importlib.util.find_spec("numpy") is not None
LOGO, HALF_LOGO = ("t01", "t02"), ("t03",)


def unit(*xs):
    import numpy as np
    v = np.array(xs, dtype=float)
    return v / np.linalg.norm(v)


def vector_of(product):
    """navy / beige / logo / a little of the product's own number (near numbers look alike)."""
    index = int(product["product_id"][1:])
    navy = "Navy" in product["facts"].get("Color", [])
    logo = 1.0 if product["product_id"] in LOGO else 0.45 if product["product_id"] in HALF_LOGO else 0.0
    return unit(1.0 if navy else 0.0, 0.0 if navy else 1.0, logo, 0.02 * index)


def encode(phrases):
    def one(phrase):
        if "without" in phrase:
            return unit(0, 0, 0, 1)
        if "logo" in phrase:
            return unit(0, 0, 1, 0)
        if "soft" in phrase or "casual" in phrase:
            return unit(0, 1, 0, 0)  # the beige side
        if "sharp" in phrase or "minimal" in phrase:
            return unit(1, 0, 0, 0)  # the navy side
        return unit(1, 1, 1, 1)
    return [one(p) for p in phrases]


def fake_vision(missing=(), encoder=encode):
    from stylemate_memory.graph.vision import Vision
    import numpy as np

    class FakeVision(Vision):
        def vector(self, product):
            if not product or not product.get("image_id") or product["product_id"] in missing:
                return None
            return np.asarray(vector_of(product), dtype=np.float32)

    return FakeVision([], np.zeros((0, 4)), "fake-siglip2", encoder, scale=10.0)


@unittest.skipUnless(NUMPY and graph_available(), "numpy or the optional graph dependency is missing")
class HybridHarness(StructuredHarness):
    condition = "L2"

    def make_vision(self):
        return fake_vision()

    def siglip(self):
        return [e for e in self.intent()["question_log"] if e["event"] == "siglip"]

    def colours(self):
        return [c["facts"]["Color"][0] for c in self.cards()]


class ReadinessTests(HybridHarness):
    def test_full_coverage_starts_and_a_missing_vector_or_encoder_stops(self):
        self.begin()
        self.assertEqual(self.intent()["not_ready"], [])
        self.assertEqual(self.graph()["outcome"], "grid")
        for vision, word in ((fake_vision(missing=("t05",)), "no embedding"), (fake_vision(encoder=None), "text encoder"),
                             (None, "no embedding")):
            self.make_vision = lambda vision=vision: vision
            self.begin()
            graph, intent = self.graph(), self.intent()
            self.assertEqual((graph["outcome"], graph["question"]), ("question", structured.NOT_READY))
            self.assertEqual(self.svc.state()["cards"], [])  # C10: never an L1-like screen recorded as L2
            self.assertTrue(any(word in p for p in intent["not_ready"]), intent["not_ready"])
            self.assertIn("not_ready", [e["event"] for e in intent["study_log"]])
            self.assertEqual(intent.get("siglip_paths", {}), {})


class SameCoreTests(HybridHarness):
    script = (turn(named("Type", ["Sweater"], "니트"), feeling("단정한", [{"axis": "Style", "values": ["Minimal"]}])),
              turn(named("Fit", ["Regular"], "레귤러", replaces=True)))

    def run_script(self, condition):
        self.condition = condition
        self.begin("단정한 니트", *self.script)
        self.clear_question()
        self.say("핏은 레귤러로요")
        self.clear_question()
        state = json.dumps(self.state(), ensure_ascii=False, sort_keys=True)
        # stored input ids differ per run
        # Compare retrieval under the same exposure history as well as the same evidence and seed.
        return self.intent() | {"seen_products": [], "browse_seen": [], "last_grid": None}, re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "source", state)

    def test_l1_and_l2_build_the_same_state_and_the_same_screen_from_the_same_inputs(self):
        from stylemate_memory.graph import vision as vision_mod
        intent_l2, state_l2 = self.run_script("L2")
        self.assertEqual(self.siglip(), [])  # nothing visual was said or picked: no SigLIP path ran
        products = self.svc._graph._products(intent_l2)
        hooks = vision_mod.complement(fake_vision(), intent_l2, products)
        screen_l2 = [c["product_id"] for c in structured.plan(intent_l2, products, 9, "one-seed", hooks)["cards"]]
        self.make_vision = fake_vision
        intent_l1, state_l1 = self.run_script("L1")
        self.assertEqual(state_l1, state_l2)
        # with the same seed and no visual signal, L2 recommends exactly what L1 does
        hooks_l1 = vision_mod.complement(fake_vision(), intent_l1, products)
        screen_l1 = [c["product_id"] for c in structured.plan(intent_l1, products, 9, "one-seed", hooks_l1)["cards"]]
        self.assertEqual(screen_l1, screen_l2)
        self.assertEqual(len(screen_l1), 4)

    def test_visual_feeling_has_the_same_state_and_ranking_with_or_without_the_panel(self):
        from stylemate_memory.graph import vision as vision_mod
        self.script = (turn(named('Type',['Sweater'],'니트'), feeling('단정한',[],en='a soft casual knit')),
                       turn(named('Fit',['Regular'],'레귤러',replaces=True)))
        i1,s1=self.run_script('L1')
        products=self.svc._graph._products(i1)
        self.assertTrue(self.siglip())
        h1=vision_mod.complement(fake_vision(),i1,products)
        first=[c['product_id'] for c in structured.plan(i1,products,9,'shared-visual-seed',h1)['cards']]
        i2,s2=self.run_script('L2')
        h2=vision_mod.complement(fake_vision(),i2,products)
        second=[c['product_id'] for c in structured.plan(i2,products,9,'shared-visual-seed',h2)['cards']]
        self.assertEqual(s1,s2)
        self.assertEqual(first,second)
        self.assertTrue(self.graph()['panel'])


class SharedBrowsingAndTermHelpTests(HybridHarness):
    # Exercise the actual L2 graph with the same user actions, not just the shared pure helper.
    start_fit_question = structured_tests.FreshBrowseAndTerminologyTests.start_fit_question
    test_exhaustion_and_comparison = structured_tests.FreshBrowseAndTerminologyTests.test_exhaustion_does_not_refill_or_leave_stale_cards_and_the_tray_can_still_be_compared
    test_term_help = structured_tests.FreshBrowseAndTerminologyTests.test_term_help_reasks_the_same_axis_as_photos_without_spending_products_or_changing_preferences

    def test_term_help_keeps_logging_the_visual_complement_used_for_the_question(self):
        def choose(payload):
            cand = next(c for c in payload["question_candidates"] if c["axes"] == ["Fit"])
            return turn(feeling("포근한", [], en="soft cozy"),
                        tool("ask_question", candidate_id=cand["id"], mode="text_options", signals=[], prompt=""))
        self.begin("포근한 상의", choose)
        count = len(self.siglip())
        self.say("핏이 뭐야?")
        self.assertGreater(len(self.siglip()), count)
        self.assertIn("feeling", self.siglip()[-1]["paths"])


class VisualPathTests(HybridHarness):
    def test_similar_orders_by_photo_closeness_inside_the_required_tier(self):
        self.begin("5만 8천 원 이하", turn(named("Price", [], "5만 8천 원 이하",
                                              price={"op": "lte", "min_krw": None, "max_krw": 58000})))
        self.clear_question()
        ref = None
        for _ in range(4):
            ref = next((c for c in self.cards() if c["facts"]["Color"] == ["Navy"] and c["product_id"] not in LOGO), None)
            if ref:
                break
            self.feedback()
            self.clear_question()
        self.feedback(similar=ref["candidate_id"])
        cards = self.cards()
        self.assertEqual({c["slot"] for c in cards}, {"similar"})
        self.assertTrue(all(int(c["product_id"][1:]) <= 8 for c in cards))  # the required budget still holds
        navy = [c["facts"]["Color"] == ["Navy"] and c["product_id"] not in LOGO for c in cards]
        self.assertEqual(navy, sorted(navy, reverse=True))  # the photos closest to the reference come first
        self.assertTrue(navy[0])
        self.assertEqual(self.siglip()[-1]["paths"], ["similar"])
        self.assertEqual(self.intent()["siglip_paths"], {"similar": 1})
        self.assertEqual(self.graph()["shortlist"], [])  # a reference is not a pick

    def test_a_said_feeling_orders_inside_a_tier_and_never_over_a_confirmed_preference(self):
        self.begin("포근한 느낌", turn(feeling("포근한", [], en="a soft fluffy knit")),
                   turn(named("Color", ["Navy"], "네이비")))
        # nothing is settled yet, so the feeling's look orders the screen; the last card tests its PI reading
        self.assertEqual(self.colours()[:3], ["Beige"] * 3)
        self.assertEqual([c["slot"] for c in self.cards()], ["main", "main", "main", "contrast"])
        self.assertIn("feeling", self.siglip()[-1]["paths"])
        why = [c["why"] for e in self.graph()["chat"] if e.get("cards") for c in e["cards"]]
        reasons = [n['text'] for e in self.graph()['chat'] for n in e.get('notices', []) if n.get('kind') == 'rationale']
        self.assertEqual(sum("베이지 색감" in (text or "") for text in reasons + why), 1)
        self.assertFalse(any('추정' in (text or '') or '참고했어요' in (text or '') for text in reasons + why))
        self.clear_question()
        self.say("네이비로 보여 주세요")
        colours = self.colours()
        self.assertEqual(colours, sorted(colours, reverse=True))  # Navy (the user's word) before Beige (the look)
        self.assertEqual(colours[0], "Navy")

    def test_a_feeling_is_read_into_unconfirmed_pi_hypotheses_the_user_can_be_asked_about(self):
        self.begin("포근한 느낌", turn(feeling("포근한", [], en="a soft fluffy knit")))
        hyps = {h["axis"]: h for h in self.active("hypotheses")}
        self.assertEqual({a: (h["values"], h["source"]) for a, h in hyps.items()},
                         {"Color": (["Beige"], "siglip_feeling"), "Type": (["Cardigan"], "siglip_feeling")})
        item = next(i for i in self.active("confirmed_preferences") if i["kind"] == "feeling")
        self.assertTrue(all(h["fea_ref"] == item["id"] and h["origin"] == "system" for h in hyps.values()))
        self.assertEqual([i for i in self.active("confirmed_preferences") if i["kind"] == "pi"], [])  # not confirmed
        read = next(e for e in self.siglip() if e.get("readings"))
        self.assertEqual({r["axis"] for r in read["readings"]}, {"Color", "Type"})
        ask = self.graph()["ask"]
        self.assertEqual((ask["kind"], ask["term"]), ("check", "포근한"))  # the reading goes back to the user
        option = next(o for o in ask["options"] if o["label"] != ask["options"][0]["label"])
        self.reply(ids=[option["id"]])  # "no, the other one": that reading is replaced by the answer
        self.assertEqual(len(self.state()["rejected_interpretations"]), 1)
        self.feedback()
        self.assertEqual(len([e for e in self.siglip() if e.get("readings")]), 1)  # a feeling is read once

    def test_picks_without_a_shared_value_get_a_tentative_style_from_their_photos(self):
        self.begin()
        self.clear_question()
        pair = None
        for _ in range(6):
            cards = self.cards()
            pair = next(((a, b) for a in cards for b in cards if a["product_id"] < b["product_id"]
                         and not any(a["facts"][x] == b["facts"][x] for x in a["facts"])
                         and a["facts"]["Color"] == b["facts"]["Color"] == ["Beige"]), None) or next(
                ((a, b) for a in cards for b in cards if a["product_id"] < b["product_id"]
                 and not any(a["facts"][x] == b["facts"][x] for x in a["facts"])), None)
            if pair:
                break
            self.feedback()
            self.clear_question()
        self.assertIsNotNone(pair, "no pair without a shared value came up")
        self.pick(*pair)
        guessed = [h for h in self.active("hypotheses") if h["source"] == "siglip_style"]
        event = next((e for e in self.siglip() if e["paths"] == ["no_common_pi"]), None)
        if guessed:  # a clear winner among the Style words
            self.assertEqual((guessed[0]["axis"], guessed[0]["origin"]), ("Style", "system"))
            self.assertEqual(event["hypothesis"], guessed[0]["id"])
            self.assertTrue(guessed[0]["evidence_refs"][0].startswith("obs-"))
        self.assertEqual([i for i in self.active("confirmed_preferences")], [])  # never the reason, never confirmed
        self.assertEqual({s["product_id"] for s in self.graph()["shortlist"]}, {c["product_id"] for c in pair})

    def test_an_out_of_pi_look_is_judged_and_unsure_is_not_a_pass(self):
        self.begin("큰 로고 없는 옷", turn(tool("add_visual_condition", target_id="top", target="큰 로고", direction="absent",
                                           strength="must", quote="큰 로고 없는", en="a large logo")))
        shown = []
        for _ in range(3):
            shown += [c["product_id"] for c in self.cards()]
            self.clear_question()
            self.feedback()
        self.assertFalse(set(shown) & set(LOGO))  # the photos that clearly show it are out (required)
        plan = [e for e in self.intent()["question_log"] if e["event"] == "study_plan"]
        self.assertEqual(plan[0]["dropped"], 0)
        self.assertEqual(plan[0]["pool"], 10)  # 12 tops - 2 clear logos
        first = plan[0]["cards"]
        self.assertTrue(all(c.get("required_match") == 1 for c in first))  # known passes first
        late = [c for e in plan for c in e["cards"] if c["product_id"] in HALF_LOGO]
        self.assertTrue(all(c.get("required_unknown") == 1 for c in late))  # unsure stays unknown, after the passes
        self.assertIn("visual_condition", self.siglip()[0]["paths"])
        self.assertEqual(prefs.validate(self.state()), [])


if __name__ == "__main__":
    unittest.main()
