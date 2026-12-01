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
        return self.intent() | {"seen_products": []}, re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "source", state)

    def test_l1_and_l2_build_the_same_state_and_the_same_screen_from_the_same_inputs(self):
        from stylemate_memory.graph import vision as vision_mod
        intent_l2, state_l2 = self.run_script("L2")
        self.assertEqual(self.siglip(), [])  # nothing visual was said or picked: no SigLIP path ran
        products = self.svc._graph._products(intent_l2)
        hooks = vision_mod.complement(fake_vision(), intent_l2, products)
        screen_l2 = [c["product_id"] for c in structured.plan(intent_l2, products, 9, "one-seed", hooks)["cards"]]
        self.make_vision = lambda: __import__("tests.test_structured", fromlist=["Bomb"]).Bomb()
        intent_l1, state_l1 = self.run_script("L1")
        self.assertEqual(state_l1, state_l2)
        # with the same seed and no visual signal, L2 recommends exactly what L1 does
        screen_l1 = [c["product_id"] for c in structured.plan(intent_l1, products, 9, "one-seed")["cards"]]
        self.assertEqual(screen_l1, screen_l2)
        self.assertEqual(len(screen_l1), 4)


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
        self.assertIn("‘포근한’ → 베이지", why)  # the reason line names the reading being tried, not a score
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


class FailureTests(HybridHarness):
    """#82: a missing or broken visual input shows up as an explicit failure and is tried again, never as a silent
    L1-like turn or as a pass."""

    def test_a_photo_that_changed_after_the_embeddings_counts_as_missing(self):
        from stylemate_memory.graph.vision import Vision

        def versioned():  # the real index: vectors keyed by image id AND version
            bridge = self.svc._graph_bridge
            bridge._targets = [{"target_id": "top", "garment_type": "Top"}]
            views = bridge.products()
            keys = [f"{p['image_id']}@{p['image_version']}" + ("-old" if p["product_id"] == "t04" else "") for p in views]
            return Vision(keys, [vector_of(p) for p in views], "fake-siglip2", encode)
        self.make_vision = versioned
        self.begin()
        problems = self.intent()["not_ready"]
        self.assertEqual(len(problems), 1)
        self.assertIn("1 catalog images have no embedding (image-t04@", problems[0])
        self.assertEqual(self.svc.state()["cards"], [])

    def test_a_text_encoder_that_fails_at_start_is_not_ready(self):
        def broken(phrases):
            raise RuntimeError("tower")
        self.make_vision = lambda: fake_vision(encoder=broken)
        self.begin()
        self.assertTrue(any("text encoder" in p for p in self.intent()["not_ready"]))

    def test_the_not_ready_message_is_said_once(self):
        self.make_vision = lambda: None
        self.begin("니트", turn(named("Type", ["Sweater"], "니트")), turn())
        self.say("아무거나 보여 주세요")
        said = [e for e in self.graph()["chat"] if e.get("text") == structured.NOT_READY]
        self.assertEqual(len(said), 1)
        self.assertEqual(self.graph()["question"], structured.NOT_READY)  # still not running

    def test_a_failure_during_the_task_is_logged_kept_unknown_and_tried_again(self):
        broken = {"on": True}

        def flaky(phrases):
            if broken["on"] and any("logo" in p for p in phrases):
                raise TimeoutError("tower")
            return encode(phrases)
        self.make_vision = lambda: fake_vision(encoder=flaky)
        self.begin("큰 로고 없는 옷", turn(tool("add_visual_condition", target_id="top", target="큰 로고", direction="absent",
                                           strength="must", quote="큰 로고 없는", en="a large logo")))
        intent = self.intent()
        turn_log = [e for e in intent["question_log"] if e["event"] == "siglip_turn"]
        self.assertEqual(turn_log[-1]["failed"], ["TimeoutError"])
        self.assertEqual(intent["siglip_errors"], 1)
        self.assertIn("siglip_error", [e["event"] for e in intent["study_log"]])
        self.assertNotIn("visual_condition", intent.get("siglip_paths", {}))
        plan = [e for e in intent["question_log"] if e["event"] == "study_plan"][-1]
        self.assertTrue(all(c.get("required_unknown") == 1 for c in plan["cards"]))  # unknown, not a pass
        broken["on"] = False
        self.clear_question()
        self.feedback()  # the next turn tries again
        intent = self.intent()
        self.assertEqual(intent["siglip_paths"].get("visual_condition"), 1)
        checked = [e for e in intent["question_log"] if e["event"] == "siglip" and e.get("checked")][-1]["checked"][0]
        self.assertEqual((checked["target"], checked["yes"] >= 2), ("큰 로고", True))
        self.assertFalse(set(LOGO) & {c["product_id"] for c in self.cards()})
        cost = [e for e in intent["question_log"] if e["event"] == "siglip_turn"][-1]
        self.assertGreaterEqual(cost["encoded"], 1)
        self.assertNotIn("failed", cost)

    def test_a_feeling_whose_reading_failed_is_read_on_a_later_turn(self):
        broken = {"on": True}

        def flaky(phrases):
            if broken["on"] and any("soft" in p for p in phrases):
                raise TimeoutError("tower")
            return encode(phrases)
        self.make_vision = lambda: fake_vision(encoder=flaky)
        self.begin("포근한 느낌", turn(feeling("포근한", [], en="a soft fluffy knit")))
        self.assertEqual(self.active("hypotheses"), [])
        broken["on"] = False
        self.clear_question()
        self.feedback()
        self.assertEqual({h["source"] for h in self.active("hypotheses")}, {"siglip_feeling"})


class CounterExampleTests(HybridHarness):
    def test_one_pick_never_gets_a_photo_style(self):
        self.begin()
        self.clear_question()
        self.pick(self.cards()[0])
        self.assertEqual([h for h in self.active("hypotheses") if h["source"] == "siglip_style"], [])
        self.assertNotIn("no_common_pi", self.intent().get("siglip_paths", {}))

    def test_a_vague_or_split_feeling_proposes_nothing(self):
        from stylemate_memory.graph import conditions, vision as vision_mod
        vision = fake_vision()
        pool = [{"product_id": f"p{i}", "target_id": "top", "image_id": f"i{i}", "image_version": 1,
                 "facts": {"Color": ["Navy" if i % 2 else "Beige"], "Fabric": ["Wool"] if i < 20 else ["Cotton"]}}
                for i in range(40)]
        # every photo is as close to "a plain top" as any other: the nearest ones split on every axis
        self.assertEqual(vision_mod.feeling_readings(vision, pool, "a plain top", {"Fabric"}, conditions.VISUAL), [])

    def test_fabric_and_other_text_only_axes_are_never_read_from_photos(self):
        from stylemate_memory.graph import conditions, vision as vision_mod
        pool = [{"product_id": f"t{i:02}", "target_id": "top", "image_id": f"i{i}", "image_version": 1,
                 "facts": {"Color": ["Beige" if i < 20 else "Navy"], "Fabric": ["Wool" if i < 20 else "Cotton"]}}
                for i in range(40)]
        readings = vision_mod.feeling_readings(fake_vision(), pool, "a soft knit", {"Fabric", "Weight"}, conditions.VISUAL)
        self.assertEqual([(r["axis"], r["value"]) for r in readings], [("Color", "Beige")])  # Fabric skipped

    def test_a_multicolour_product_is_judged_by_its_pi_not_by_its_photo(self):
        from stylemate_memory.graph import grid
        state = prefs.new_state()
        prefs.say(state, target_id="top", axis="Color", values=["Beige"], quote="꼭 베이지", required=True)
        pool = [{"product_id": "two", "target_id": "top", "image_id": "a", "facts": {"Color": ["Navy", "Beige"]}},
                {"product_id": "navy", "target_id": "top", "image_id": "b", "facts": {"Color": ["Navy"]}}]
        cards = grid.plan_from_state(pool, state, "top", {}, seed="s", turn=0, size=4,
                                     within=lambda p: 1.0 if p["product_id"] == "navy" else 0.0)["cards"]
        self.assertEqual([c["product_id"] for c in cards], ["two"])  # the photo looks navy; the listing has beige


@unittest.skipUnless(NUMPY and graph_available(), "numpy or the optional graph dependency is missing")
class CheckScriptTests(StructuredHarness):
    """scripts/check_study_vision.py over a real catalog SQLite and a real .npz file (fake text tower)."""

    def run_script(self, skip=()):
        import contextlib
        import importlib.util
        import io
        from pathlib import Path
        import numpy as np
        self.service(__import__("tests.test_agent", fromlist=["AgentGateway"]).AgentGateway())
        bridge = self.svc._graph_bridge
        bridge._targets = [{"target_id": "Top", "garment_type": "Top"}]
        views = [v for v in bridge.products() if v["product_id"] not in skip]
        npz = self.root / "vectors.npz"
        np.savez(npz, keys=np.array([f"{v['image_id']}@{v['image_version']}" for v in views]),
                 vectors=np.stack([vector_of(v) for v in views]).astype(np.float16), model=np.array("fake-siglip2"))
        catalog = next(Path(self.root).glob("catalog-*.sqlite3"))
        spec = importlib.util.spec_from_file_location("check_study_vision",
                                                      Path(__file__).resolve().parents[1] / "scripts" / "check_study_vision.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = script.main(["--catalog-db", str(catalog), "--embeddings", str(npz), "--garment", "Top",
                                "--feeling", "a soft fluffy knit", "--look", "a large logo", "--samples", "2"],
                               text_encoder=encode)
        return code, json.loads(out.getvalue())

    def test_a_full_index_is_ready_and_every_path_reports(self):
        code, report = self.run_script()
        self.assertEqual((code, report["ready"], report["text_encoder"]["ok"]), (0, True, True))
        top = report["garments"]["Top"]
        self.assertEqual((top["catalog"], top["embedded"], top["missing"], top["problems"]), (12, 12, 0, []))
        self.assertEqual(len(top["similar"]), 2)
        self.assertTrue(all(len(s["nearest"]) == 4 for s in top["similar"]))
        self.assertTrue(all(sum(s["shared_pi_nearest"]) >= sum(s["shared_pi_random"]) for s in top["similar"]))
        self.assertEqual(top["feeling"]["nearest"][:1] and top["feeling"]["readings"][0]["value"], "Beige")
        self.assertGreaterEqual(top["visual_condition"]["yes"], 2)
        self.assertTrue(set(top["visual_condition"]["yes_sample"]) >= set(LOGO))
        self.assertIn("no_common_pi", top)

    def test_a_missing_photo_vector_fails_the_check(self):
        code, report = self.run_script(skip=("t07",))
        self.assertEqual((code, report["ready"]), (1, False))
        top = report["garments"]["Top"]
        self.assertEqual((top["missing"], top["missing_sample"][0].startswith("image-t07@")), (1, True))
