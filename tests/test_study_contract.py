"""ADR 0030 common contract: condition table, readiness, state -> candidates (no score), questions and the
shared scenario fixture (docs/specs/agent-scenario.md T1-T7). No model, SigLIP or database is used."""
import json
import unittest
from pathlib import Path
from unittest import mock

from stylemate_memory.graph import conditions, grid, preferences as prefs, questions, scoring
from stylemate_memory.graph import intent as it

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "study" / "scenario.json").read_text(encoding="utf-8"))
SCOPE = FIXTURE["scope"]


def products():
    return [dict(p, facts={k: list(v) for k, v in p["facts"].items()}) for p in FIXTURE["products"]]


def no_scoring():
    """Every public scoring.py function fails: the research core must not read the Beta table."""
    names = [n for n in dir(scoring) if callable(getattr(scoring, n)) and not n.startswith("_")
             and getattr(getattr(scoring, n), "__module__", "") == scoring.__name__]
    return mock.patch.multiple(scoring, **{n: mock.Mock(side_effect=AssertionError(f"scoring.{n} called"))
                                           for n in names})


def plan(state, **kw):
    kw.setdefault("seed", "s")
    kw.setdefault("turn", 0)
    return grid.plan_from_state(products(), state, "t", SCOPE, **kw)


class ConditionTableTests(unittest.TestCase):
    def test_product_cache_reads_maps_only_for_requested_garments(self):
        from types import SimpleNamespace
        from stylemate_memory.graph.service import GraphBridge
        catalog=mock.Mock()
        catalog.current_versions.return_value={'catalog_version':'v1','products':[],'images':[]}
        catalog.export_records.return_value=[{'product_id':g,'garment_type':g,'images':[],
            'raw_metadata':{},'title':g,'source':{},'description':None} for g in ('Top','Outer','Bottom')]
        catalog.get_product_map.return_value={'registry_version':'lumi-pi-v5.1','assertions':[]}
        bridge=GraphBridge(SimpleNamespace(_catalog=catalog,registry=None))
        bridge._targets=[{'target_id':'top','garment_type':'Top'}]
        self.assertEqual([p['product_id'] for p in bridge.products_now()],['Top'])
        catalog.get_product_map.assert_called_once_with('Top')
        bridge.products_now()
        catalog.get_product_map.assert_called_once_with('Top')  # subsequent state polls reuse the cache

    def test_profiles_follow_adr_0030(self):
        rows = {n: (p.structured, p.vision, p.panel, p.memory) for n, p in conditions.PROFILES.items()}
        self.assertEqual(rows, {"B": (False, False, False, False), "L1": (True, True, False, False),
                                "L2": (True, True, True, False), "LUMI": (True, True, True, False)})
        self.assertEqual(it.CONDITIONS, ("B", "L1", "L2"))
        self.assertIs(conditions.profile(None), conditions.PROFILES["LUMI"])
        with self.assertRaises(ValueError):
            conditions.profile("L3")

    def test_only_l2_research_condition_has_the_panel(self):
        for name in conditions.RESEARCH:
            self.assertEqual(it.panel({"condition": name}), name == "L2", name)
        self.assertTrue(it.panel({"condition": None}))

    def test_vision_readiness_fails_loudly(self):
        catalog = [("A", "v1"), ("B", "v1"), ("C", "v2")]
        self.assertTrue(conditions.readiness("L1", catalog=catalog))
        self.assertEqual(conditions.readiness("L1", catalog=catalog, embedded=catalog, text_encoder=True), [])
        self.assertEqual(conditions.readiness("B", catalog=catalog), [])
        problems = conditions.readiness("L2", catalog=catalog, embedded=[("A", "v1"), ("C", "v1")], text_encoder=False)
        self.assertEqual(len(problems), 2)
        self.assertIn("2 catalog images have no embedding", problems[0])
        self.assertEqual(conditions.readiness("L2", catalog=catalog, embedded=catalog, text_encoder=True), [])

    def test_three_different_products_end_the_task(self):
        self.assertFalse(conditions.study_done([{"product_id": "A"}, {"product_id": "A"}, {"product_id": "B"}]))
        self.assertTrue(conditions.study_done([{"product_id": p} for p in "ABC"]))


class CandidateOrderTests(unittest.TestCase):
    def setUp(self):
        self.s = prefs.new_state()

    def test_required_violations_drop_and_an_unknown_price_is_not_a_pass(self):
        prefs.say_price(self.s, target_id="t", op="lte", min_krw=None, max_krw=100000, quote="10만 원 이하", scope=SCOPE)
        prefs.say(self.s, target_id="t", axis="Type", values=["Knit"], quote="꼭 니트", required=True, scope=SCOPE)
        result = plan(self.s, size=10)
        self.assertEqual(sorted(c["product_id"] for c in result["cards"]), ["A", "B", "E", "F", "G"])
        self.assertEqual(result["dropped"], 2)  # C over budget, D unknown price (and a cardigan)

    def test_unknown_required_pi_stays_after_known_matches(self):
        prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="꼭 여유 있게", required=True)
        order = [c["product_id"] for c in plan(self.s, size=10)["cards"]]
        self.assertEqual(order[-1], "G")  # Fit unknown in the catalog: kept, last
        self.assertNotIn("B", order)
        self.assertNotIn("C", order)

    def test_confirmed_preferences_order_by_violations_then_matches(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        prefs.say(self.s, target_id="t", axis="Style", values=["Minimal"], quote="미니멀")
        prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="여유 있게")
        order = [c["product_id"] for c in plan(self.s, size=7)["cards"]]
        self.assertEqual(set(order[:2]), {"A", "D"})  # three matches, no violation
        self.assertEqual(order[2], "G")  # two matches, Fit unknown (not a violation)
        self.assertEqual(order[-1], "C")  # three violations

    def test_a_hypothesis_is_never_a_filter_and_gets_one_test_card(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="text")
        result = plan(self.s, size=4)
        cards = result["cards"]
        self.assertEqual(len(cards), 4)
        self.assertIsNotNone(result["hypothesis"])
        slots = [c["slot"] for c in cards]
        self.assertEqual(slots.count("main"), 3)
        tester = next(c for c in cards if c["slot"] != "main")
        main_minimal = [c["facts"]["Style"] == ["Minimal"] for c in cards if c["slot"] == "main"]
        if all(main_minimal):
            self.assertEqual(tester["slot"], "contrast")
            self.assertNotIn("Minimal", tester["facts"]["Style"])
        else:
            self.assertIn(tester["slot"], ("explore", "main"))
        self.assertTrue(any("Minimal" not in c["facts"]["Style"] for c in cards))

    def test_same_tier_spread_is_reproducible_and_avoids_twins(self):
        a = [c["product_id"] for c in plan(self.s, seed="x")["cards"]]
        b = [c["product_id"] for c in plan(self.s, seed="x")["cards"]]
        self.assertEqual(a, b)
        self.assertEqual(len(set(a)), 4)

    def test_l2_orders_only_inside_a_tier(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        closeness = {"E": 9.0, "C": 8.0, "F": 1.0}
        order = [c["product_id"] for c in plan(self.s, size=7, within=lambda p: closeness.get(p["product_id"], 0.0))["cards"]]
        self.assertEqual(order[0], "F")  # the closest Beige product leads the Beige tier
        self.assertLess(order.index("D"), order.index("E"))  # SigLIP never lifts a violation above a match

    def test_diversity_never_promotes_a_violation_over_repeated_matching_signatures(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        base = products()[0]
        pool = [dict(base, product_id=f"match{i}") for i in range(6)]
        pool += [dict(p, product_id=f"other{i}") for i, p in enumerate(products()) if p["facts"]["Color"] != ["Beige"]]
        for within in (None, lambda p: 100.0 if p["product_id"].startswith("other") else 0.0):
            cards = grid.plan_from_state(pool, self.s, "t", SCOPE, seed="diversity", turn=0, size=4, within=within)["cards"]
            self.assertEqual(len(cards), 4)
            self.assertTrue(all(c["product_id"].startswith("match") for c in cards))

    def test_same_tier_still_avoids_repeating_a_signature_when_an_alternative_exists(self):
        base, other = products()[:2]
        pool = [dict(base, product_id=f"twin{i}") for i in range(6)] + [dict(other, product_id="different")]
        cards = grid.plan_from_state(pool, self.s, "t", SCOPE, seed="spread", turn=0, size=4)["cards"]
        self.assertIn("different", [c["product_id"] for c in cards[:2]])

    def test_feelings_are_unknown_in_l1_and_judged_by_the_l2_hook(self):
        prefs.say_feeling(self.s, target_id="t", text="작은 로고", quote="작은 로고 있는", visual=True)
        l1 = plan(self.s, size=7)["cards"]
        self.assertTrue(all(len(c["judged"]["confirmed_preferences"]["unknown"]) == 1 for c in l1))
        l2 = plan(self.s, size=7, visual=lambda p, item: "match" if p["product_id"] == "C" else "unknown")["cards"]
        self.assertEqual(l2[0]["product_id"], "C")

    def test_similar_uses_pi_overlap_inside_the_required_tier(self):
        prefs.say_price(self.s, target_id="t", op="lte", min_krw=None, max_krw=100000, quote="10만 원 이하")
        ref = next(p for p in products() if p["product_id"] == "A")
        cards = plan(self.s, reference=ref)["cards"]
        self.assertNotIn("A", [c["product_id"] for c in cards])
        self.assertEqual(cards[0]["product_id"], "G")  # Knit, Beige, Minimal: the most shared values within budget
        self.assertEqual({c["slot"] for c in cards}, {"similar"})

    def test_latest_edit_precedes_older_soft_preferences_but_never_required_constraints(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        prefs.say(self.s, target_id="t", axis="Style", values=["Minimal"], quote="미니멀")
        prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="여유 있게")
        cards = plan(self.s, size=7, focus_axes=["Fit"])["cards"]
        self.assertTrue(all("Relaxed" in c["facts"].get("Fit", []) for c in cards[:3]))
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지는 꼭", required=True)
        cards = plan(self.s, size=7, focus_axes=["Fit"])["cards"]
        self.assertTrue(all(c["facts"].get("Color") == ["Beige"] for c in cards))

    def test_the_research_core_never_calls_scoring(self):
        with no_scoring():
            prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
            hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="text")
            result = plan(self.s)
            cands = questions.study_candidates(self.s, products(), "t", SCOPE)
            q = questions.study_choose(cands, {"candidate_id": cands[0]["id"], "mode": "photo_chips"},
                                       questions.study_pace([]), with_cards=True)
            questions.study_answer(self.s, q, {"choice": "options", "values": ["Minimal"]}, scope=SCOPE, turn=1)
        self.assertEqual(len(result["cards"]), 4)
        self.assertEqual(prefs.find(self.s, hid)[1]["status"], "superseded")


class FreshBrowsingTests(unittest.TestCase):
    def test_each_source_of_prior_exposure_is_excluded_without_refilling(self):
        pool = [{"product_id": str(i)} for i in range(12)]
        for condition in conditions.RESEARCH:
            intent = {"condition": condition, "browse_seen": ["0"], "seen_products": ["1"],
                      "baseline": {"shown_ids": ["2"]}, "last_grid": {"cards": [{"product_id": "3"}]},
                      "shortlist": [{"product_id": "4"}], "hidden": ["5"],
                      "chat_in": {"picks": ["6"], "similar": ["7"]}}
            before = json.dumps(intent)
            fresh = grid.fresh_products(pool, intent, exclude_ids=["8"])
            self.assertEqual([p["product_id"] for p in fresh], ["9", "10", "11"], condition)
            self.assertEqual(json.dumps(intent), before)  # exposure filtering never infers a preference
            self.assertEqual(grid.fresh_products(pool, intent, exclude_ids=[str(i) for i in range(8, 12)]), [])

    def test_full_history_still_blocks_items_evicted_from_the_legacy_600_item_window(self):
        intent = {"browse_seen": [str(i) for i in range(604)], "seen_products": [str(i) for i in range(4, 604)]}
        self.assertEqual(grid.fresh_products([{"product_id": "0"}, {"product_id": "604"}], intent), [{"product_id": "604"}])


class QuestionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.s = prefs.new_state()

    def test_hypothesis_checks_come_first_and_only_when_the_pool_splits(self):
        prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="text")
        prefs.suppose(self.s, target_id="t", axis="Pattern", values=["Stripe"], source="text")  # no product shows it
        cands = questions.study_candidates(self.s, products(), "t", SCOPE)
        self.assertEqual(cands[0]["kind"], "check")
        self.assertEqual([c["axes"] for c in cands if c["kind"] == "check"], [["Style"]])
        self.assertEqual(cands[0]["modes"], ["photo_chips", "text_options"])
        self.assertEqual(cands[0]["values"][0], "Minimal")

    def test_sparse_state_asks_one_open_axis_and_combos_wait(self):
        cands = questions.study_candidates(self.s, products(), "t", SCOPE)
        self.assertTrue(cands)
        self.assertEqual({c["kind"] for c in cands}, {"open"})
        prefs.say(self.s, target_id="t", axis="Type", values=["Knit"], quote="니트")
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        kinds = [c["kind"] for c in questions.study_candidates(self.s, products(), "t", SCOPE)]
        self.assertEqual(kinds[0], "combo")
        combo = questions.study_candidates(self.s, products(), "t", SCOPE)[0]
        self.assertEqual(combo["modes"], ["explain_images"])
        self.assertEqual(len(set(combo["image_options"].values())), len(combo["values"]))

    def test_text_only_axes_have_no_image_mode(self):
        pool = [dict(p, facts=p["facts"] | {"Fabric": ["Wool" if i % 2 else "Cotton"]}) for i, p in enumerate(products())]
        for axis in ("Type", "Color", "Fit"):  # settled axes are not asked; Fabric is among the open ones left
            prefs.say(self.s, target_id="t", axis=axis, values=["x"], quote="정했어요")
        cand = next(c for c in questions.study_candidates(self.s, pool, "t", SCOPE) if c["axes"] == ["Fabric"])
        self.assertEqual(cand["modes"], ["text_options"])

    def test_pace_one_question_then_results(self):
        self.assertEqual(questions.study_pace([]), {"ask": True, "ask_only": True})
        self.assertEqual(questions.study_pace([{"question": True, "cards": 0}]), {"ask": False, "ask_only": False})
        self.assertEqual(questions.study_pace([{"question": False, "cards": 4}]), {"ask": True, "ask_only": True})
        self.assertEqual(questions.study_pace([{"question": False, "cards": 0}]), {"ask": True, "ask_only": False})

    def test_choose_drops_anything_outside_the_offer(self):
        cands = questions.study_candidates(self.s, products(), "t", SCOPE)
        pace = questions.study_pace([])
        self.assertIsNone(questions.study_choose(cands, {"candidate_id": "made-up", "mode": "text_options"}, pace, True))
        self.assertIsNone(questions.study_choose(cands, {"candidate_id": cands[0]["id"], "mode": "reason_chips"}, pace, True))
        self.assertIsNone(questions.study_choose(cands, None, pace, True))
        self.assertIsNone(questions.study_choose(cands, {"candidate_id": cands[0]["id"], "mode": "text_options"},
                                                 {"ask": False, "ask_only": False}, True))
        ok = questions.study_choose(cands, {"candidate_id": cands[0]["id"], "mode": "text_options"}, pace, True)
        self.assertEqual(ok["mode"], "text_options")

    def test_answers_change_only_what_was_asked(self):
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="text")
        check = next(c for c in questions.study_candidates(self.s, products(), "t", SCOPE) if c["kind"] == "check")
        changed = questions.study_answer(self.s, check, {"choice": "options", "values": ["Classic"], "quote": "클래식"},
                                         scope=SCOPE, turn=2)
        self.assertEqual(prefs.find(self.s, hid)[1]["status"], "rejected")
        self.assertEqual(prefs.find(self.s, changed[1])[1]["values"], ["Classic"])
        open_q = next(c for c in questions.study_candidates(self.s, products(), "t", SCOPE) if c["kind"] == "open")
        before = json.dumps(self.s["confirmed_preferences"])
        questions.study_answer(self.s, open_q, {"choice": "skip"}, scope=SCOPE, turn=3)
        self.assertEqual(json.dumps(self.s["confirmed_preferences"]), before)  # skip is not a dislike
        again = [c["axes"] for c in questions.study_candidates(self.s, products(), "t", SCOPE)]
        self.assertNotIn(open_q["axes"], again)  # a skipped axis is not asked again in this scope

    def test_shared_values_of_the_picks_are_asked_as_reason_chips(self):
        a = prefs.suppose(self.s, target_id="t", axis="Type", values=["Knit"], source="common_pi")
        b = prefs.suppose(self.s, target_id="t", axis="Color", values=["Beige"], source="common_pi")
        c = prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="common_pi")
        self.assertNotIn("reason", [x["kind"] for x in questions.study_candidates(self.s, products(), "t", SCOPE,
                                                                                    reason_ids=[a])])  # one value: a check
        reason = questions.study_candidates(self.s, products(), "t", SCOPE, reason_ids=[a, b, c])[0]
        self.assertEqual((reason["kind"], reason["modes"], reason["values"]), ("reason", ["reason_chips"], [a, b, c]))
        changed = questions.study_answer(self.s, reason, {"choice": "options", "values": [a, b], "strengths": {a: "only"}},
                                         scope=SCOPE, turn=2)
        self.assertEqual([prefs.find(self.s, i)[0] for i in changed], ["required_constraints", "confirmed_preferences"])
        self.assertEqual(prefs.find(self.s, c)[1]["status"], "active")  # not picked is not a dislike

    def test_narrowing_a_reading_keeps_only_the_picked_value(self):
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal", "Classic"], source="text")
        check = next(c for c in questions.study_candidates(self.s, products(), "t", SCOPE) if c["kind"] == "check")
        changed = questions.study_answer(self.s, check, {"choice": "options", "values": ["Minimal"]}, scope=SCOPE, turn=2)
        self.assertEqual(prefs.find(self.s, changed[0])[1]["values"], ["Minimal"])
        self.assertEqual(prefs.find(self.s, hid)[1]["status"], "superseded")
        self.assertEqual(self.s["rejected_interpretations"], [])

    def test_a_combo_pick_only_proposes_hypotheses(self):
        prefs.say(self.s, target_id="t", axis="Type", values=["Knit"], quote="니트")
        prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        combo = questions.study_candidates(self.s, products(), "t", SCOPE)[0]
        changed = questions.study_answer(self.s, combo, {"choice": "options", "values": [combo["values"][0]]},
                                         scope=SCOPE, turn=4)
        self.assertEqual(len(changed), 2)
        self.assertTrue(all(prefs.find(self.s, i)[0] == "hypotheses" for i in changed))


class ScenarioTests(unittest.TestCase):
    """The shared T1-T7 walk-through, for L1 (no visual hooks)."""

    def test_t1_to_t7(self):
        s, t, turns = prefs.new_state(), FIXTURE["target_id"], FIXTURE["turns"]
        t1 = turns["T1"]
        for said in t1["say"]:
            prefs.say(s, target_id=t, axis=said["axis"], values=said["values"], quote=t1["text"], scope=SCOPE, turn=1)
        price = t1["price"]
        budget = prefs.say_price(s, target_id=t, op=price["op"], min_krw=price["min_krw"], max_krw=price["max_krw"],
                                 quote=t1["text"], required=price["required"], scope=SCOPE, turn=1)
        feeling = prefs.say_feeling(s, target_id=t, text=t1["feeling"], quote=t1["text"], scope=SCOPE, turn=1)
        hyps = [prefs.suppose(s, target_id=t, axis=h["axis"], values=h["values"], source="text", fea_ref=feeling,
                              scope=SCOPE, turn=1) for h in t1["suppose"]]
        self.assertEqual(len(prefs.active(s, "hypotheses", t, SCOPE)), 2)
        self.assertEqual([c["product_id"] for c in plan(s, size=10)["cards"] if c["product_id"] in "CD"], [])

        t2 = turns["T2"]
        prefs.observe(s, "selection", target_id=t, product_ids=t2["picked"], shown_ids=t2["shown"], turn=2)
        settled = prefs.active(s, "confirmed_preferences", t, SCOPE)
        self.assertEqual(len(settled), 3)  # Type, Color, feeling: picking A and B confirmed nothing new

        t3 = turns["T3"]
        fit = prefs.say(s, target_id=t, axis=t3["say"]["axis"], values=t3["say"]["values"], quote=t3["text"],
                        scope=SCOPE, turn=3)
        self.assertEqual(prefs.find(s, hyps[1])[1]["status"], "superseded")  # Fit reading replaced by the user's words
        self.assertEqual(prefs.find(s, hyps[0])[1]["status"], "active")  # Style stays unconfirmed

        t4 = turns["T4"]
        new_fit = prefs.correct(s, target_id=t, axis=t4["correct"]["axis"], values=t4["correct"]["values"],
                                quote=t4["text"], scope=SCOPE, turn=4)
        self.assertEqual(prefs.find(s, fit)[1]["status"], "superseded")
        self.assertEqual(prefs.find(s, budget)[1]["status"], "active")

        check = next(c for c in questions.study_candidates(s, products(), t, SCOPE) if c["kind"] == "check")
        questions.study_answer(s, check, {"choice": turns["T5"]["answer"]}, scope=SCOPE, turn=5)
        self.assertEqual(prefs.find(s, hyps[0])[1]["status"], "active")  # skip keeps it unconfirmed

        ref = next(p for p in products() if p["product_id"] == turns["T6"]["reference"])
        similar = plan(s, reference=ref, turn=6)["cards"]
        self.assertNotIn("A", [c["product_id"] for c in similar])
        self.assertFalse(any(i["kind"] == "similar_ref" for i in s["observations"]))  # the caller logs it; no pref

        self.assertTrue(conditions.study_done([{"product_id": p} for p in turns["T7"]["shortlist"]]))
        self.assertEqual(prefs.validate(s), [])
        self.assertEqual(prefs.find(s, new_fit)[1]["values"], ["Relaxed"])


if __name__ == "__main__":
    unittest.main()
