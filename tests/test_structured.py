"""ADR 0030 L1: the structured FEA·PI core over the real graph engine, SQLite and chat screen contract.

Scripted agent answers (no network), synthetic tops. The checks follow docs/specs/study-systems.md "검증과 완료
기준": evidence state transitions, no score table, neutral visual fixtures, no panel in L1, three shortlist items.
"""
import os
from copy import deepcopy
import tempfile
import unittest
from unittest import mock

from stylemate_memory.graph import agent as ag, preferences as prefs, questions, scoring, structured
from stylemate_memory.graph import vision as vision_mod
from stylemate_memory.model_io import FakeModelGateway
from tests.test_agent import REQUEST, AgentGateway, AgentHarness, graph_available, tool

FEA = [{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}]
BETA = ("get", "mean", "sample", "active_values", "attribute_grid", "apply_reason_axis", "apply_dislikes", "chips")


def named(axis, values, quote, *, strength="soft", polarity="prefer", replaces=False, price=None):
    return tool("update_pi", target_id="top", axis=axis, values=values, polarity=polarity, strength=strength, quote=quote,
                content=f"{quote}.", applies=REQUEST, price=price, replaces=replaces)


def feeling(quote, hypotheses, en=None):
    return tool("add_impression", target_id="top", quote=quote, content=f"{quote} 옷을 원한다.", fea=FEA,
                hypotheses=hypotheses, strength="soft", applies=REQUEST, en=en)


def turn(*tools):
    return {"situations": [], "tools": list(tools)}


class StudyGateway(AgentGateway):
    """The scripted agent, answering the study core's instructions (same tools + replaces / reject_reading)."""

    def complete(self, instructions, payload, schema):
        if instructions == ag.STUDY_INSTRUCTIONS:
            self.study_calls = getattr(self, "study_calls", 0) + 1
            instructions = ag.AGENT_INSTRUCTIONS
        return super().complete(instructions, payload, schema)


class Bomb:
    """Stands in for SigLIP vectors: any use fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"SigLIP touched: {name}")


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class StructuredHarness(AgentHarness):
    ui = "chat"
    condition = "L1"

    def make_vision(self):
        # Neutral vectors isolate the shared state tests while honoring both profiles' vision readiness.
        import numpy as np
        class NeutralVision(vision_mod.Vision):
            def vector(self, product):
                return np.array([1.0]) if product.get('image_id') else None
        return NeutralVision([], np.zeros((0,1)), 'neutral-test-siglip', lambda phrases: [np.array([1.0]) for _ in phrases])

    def begin(self, text=None, *answers):
        self.service(StudyGateway(list(answers)))
        self.svc._graph.vision = self.make_vision()
        return self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul", "condition": self.condition,
                          "targets": [{"target_id": "top", "garment_type": "Top"}], "text": text, "gender": "women",
                          "situation": None})

    def graph(self):
        return self.svc.state()["graph"]

    def state(self):
        return self.intent()["preferences"]

    def active(self, bucket, **kw):
        return prefs.active(self.state(), bucket, "top", structured.scope(self.intent()), **kw)

    def feedback(self, **kw):
        s = self.svc.state()
        snapshot = self.svc.inspect_request(s["request"]["id"])["snapshot"]
        live = next(r for r in snapshot["rounds"] if r["status"] == "active")
        return self.send({"op": "grid_feedback", "round_id": live["id"], "candidate_set_id": s["graph"]["set_id"],
                          "selections": [], "dislikes": [], "similar": None, "all_bad": False, "text": None,
                          "question_id": None} | kw)

    def cards(self):
        return self.intent()["last_grid"]["cards"]

    def pick(self, *cards):
        return self.feedback(selections=[{"target_id": "top", "candidate_id": c["candidate_id"], "part_ref": None} for c in cards])

    def reply(self, choice="options", ids=(), strengths=None, switch_to=None):
        ask = self.graph()["ask"]
        action = {"op": "answer_question", "question_id": ask["question_id"], "choice": choice, "option_ids": list(ids),
                  "switch_to": switch_to}
        if strengths:
            action["strengths"] = strengths
        return self.send(action)

    def clear_question(self):
        while self.graph()["ask"]:
            self.reply("skip")

    def no_scores(self):
        intent = self.intent()
        self.assertEqual((intent["scores"], intent["exposures"], intent["miss_streak"], intent["excluded"], intent["pinned"]),
                         ({}, {}, {}, [], []))


class StateFromTextTests(StructuredHarness):
    def test_named_values_budget_and_feeling_keep_their_own_state(self):
        self.begin("단정한 베이지 니트, 6만 원 이하로", turn(
            named("Type", ["Sweater"], "니트"), named("Color", ["Beige"], "베이지"),
            named("Price", [], "6만 원 이하", price={"op": "lte", "min_krw": None, "max_krw": 60000}),
            feeling("단정한", [{"axis": "Style", "values": ["Minimal"]}, {"axis": "Color", "values": ["Navy"]}])))
        confirmed = {(i["kind"], i.get("axis")): i for i in self.active("confirmed_preferences")}
        self.assertEqual(set(confirmed), {("pi", "Type"), ("pi", "Color"), ("feeling", None)})
        self.assertEqual(confirmed[("pi", "Color")]["quote"], "베이지")  # the user's words stay on the item
        self.assertEqual([i["kind"] for i in self.active("required_constraints")], ["price"])  # naming a value is not a must
        hyps = self.active("hypotheses")
        self.assertEqual([(h["axis"], h["values"], h["source"]) for h in hyps], [("Style", ["Minimal"], "text")])  # Color is the user's
        self.assertEqual(hyps[0]["fea_ref"], confirmed[("feeling", None)]["id"])
        self.assertEqual(prefs.validate(self.state()), [])
        prices = {c["product_id"]: 50000 + int(c["product_id"][1:]) * 1000 for c in self.cards()}
        self.assertTrue(all(p <= 60000 for p in prices.values()))  # the required budget limits the screen
        self.assertEqual(len(self.cards()), 4)
        self.no_scores()

    def test_a_hypothesis_is_not_a_filter_and_one_card_tests_it(self):
        self.begin("단정한 옷", turn(feeling("단정한", [{"axis": "Style", "values": ["Minimal"]}])))
        styles = [c["facts"]["Style"] for c in self.cards()]
        self.assertIn(["Minimal"], styles)
        self.assertIn(["Casual"], styles)  # still shown: an unconfirmed reading never removes products
        plan = next(e for e in reversed(self.intent()["question_log"]) if e["event"] == "study_plan")
        self.assertEqual(plan["hypothesis"], self.active("hypotheses")[0]["id"])
        why = [c["why"] for e in self.graph()["chat"] if e.get("cards") for c in e["cards"]]
        reasons = [n['text'] for e in self.graph()['chat'] for n in e.get('notices', []) if n.get('kind') == 'rationale']
        self.assertEqual(sum("미니멀 디자인" in (text or "") for text in reasons + why), 1)
        self.assertFalse(any('추정' in (text or '') for text in reasons + why))

    def test_correction_replaces_only_that_axis_and_addition_widens_it(self):
        self.begin("여유 있는 핏 베이지, 7만 원 이하",
                   turn(named("Fit", ["Oversized"], "여유 있는 핏"), named("Color", ["Beige"], "베이지"),
                        named("Price", [], "7만 원 이하", price={"op": "lte", "min_krw": None, "max_krw": 70000})),
                   turn(named("Fit", ["Relaxed"], "적당히 여유 있는 쪽", replaces=True)),
                   turn(named("Color", ["Navy"], "네이비도", replaces=False)))
        first_fit = next(i for i in self.active("confirmed_preferences") if i.get("axis") == "Fit")
        self.say("오버핏은 말고, 적당히 여유 있는 쪽")
        fit = [i for i in self.active("confirmed_preferences") if i.get("axis") == "Fit"]
        self.assertEqual([i["values"] for i in fit], [["Relaxed"]])
        old = prefs.find(self.state(), first_fit["id"])[1]
        self.assertEqual((old["status"], old["replaced_by"]), ("superseded", fit[0]["id"]))
        self.assertEqual(len(self.active("required_constraints", kind="price")), 1)  # the budget stays
        self.say("네이비도 좋아요")
        color = [i for i in self.active("confirmed_preferences") if i.get("axis") == "Color"]
        self.assertEqual([i["values"] for i in color], [["Beige", "Navy"]])
        self.assertEqual(prefs.validate(self.state()), [])

    def test_a_must_word_is_required_and_a_later_opposite_word_wins(self):
        self.begin("꼭 가디건으로", turn(named("Type", ["Cardigan"], "꼭 가디건", strength="hard")),
                   turn(named("Type", ["Cardigan"], "가디건은 빼고", polarity="avoid", strength="hard")))
        self.assertEqual({c["facts"]["Type"][0] for c in self.cards()}, {"Cardigan"})
        self.say("가디건은 빼고 보여 주세요")
        required = self.active("required_constraints", kind="pi")
        self.assertEqual([(i["axis"], i["polarity"]) for i in required], [("Type", "avoid")])
        self.assertEqual({c["facts"]["Type"][0] for c in self.cards()}, {"Sweater"})

    def test_rejecting_a_reading_blocks_that_link_only(self):
        def reject(payload):
            reading = payload["readings"][0]
            self.assertEqual((reading["axis"], reading["from"]), ("Style", "단정한"))
            return turn(tool("reject_reading", reading_id=reading["id"], quote="미니멀한 느낌은 아니에요"))
        again = turn(feeling("단정한", [{"axis": "Style", "values": ["Minimal"]}]))
        self.begin("단정한 옷", again, reject, turn(named("Style", ["Minimal"], "미니멀")))
        hyp = self.active("hypotheses")[0]
        self.say("미니멀한 느낌은 아니에요")
        self.assertEqual(self.active("hypotheses"), [])
        self.assertEqual(prefs.find(self.state(), hyp["id"])[1]["status"], "rejected")
        self.assertEqual(len(self.state()["rejected_interpretations"]), 1)
        self.assertTrue(prefs.was_rejected(self.state(), "top", "Style", ["Minimal"], hyp["fea_ref"]))
        self.assertIn(["Minimal"], [p["facts"]["Style"] for p in self.svc._graph._products(self.intent())])  # not hidden
        self.say("미니멀 좋아요")  # the value itself is not disliked: the user may still ask for it
        self.assertEqual([i["values"] for i in self.active("confirmed_preferences") if i.get("axis") == "Style"], [["Minimal"]])

    def test_out_of_pi_look_is_kept_and_unknown_without_vision(self):
        self.begin("큰 로고 없는 옷", turn(tool("add_visual_condition", target_id="top", target="큰 로고", direction="absent",
                                           strength="must", quote="큰 로고 없는", en="a large logo")))
        item = self.active("required_constraints", kind="visual")[0]
        self.assertEqual((item["text"], item["polarity"], item["en"]), ("큰 로고", "avoid", "a large logo"))
        self.assertEqual(len(self.cards()), 4)  # L1 cannot see it: unknown is not a violation, and not a pass either
        plan = next(e for e in reversed(self.intent()["question_log"]) if e["event"] == "study_plan")
        self.assertTrue(all(c.get("required_unknown") == 1 for c in plan["cards"]))


class PicksAndQuestionsTests(StructuredHarness):
    catalog_size = 32  # AgentHarness creates this catalog in setUp, before a test method runs.
    def test_first_screen_asks_one_open_axis_then_shows_cards(self):
        self.begin()
        ask = self.graph()["ask"]
        self.assertEqual((ask["kind"], ask["mode"]), ("open", "photo_chips"))
        self.assertTrue(all(o["image_url"] for o in ask["options"]))
        self.reply("skip")
        self.assertIsNone(self.graph()["ask"])
        self.assertEqual(self.state()["observations"][-1]["kind"], "skip")
        self.assertEqual(self.active("confirmed_preferences"), [])  # a skip is not a dislike
        self.feedback()  # 더 보기
        again = self.graph()["ask"]
        self.assertTrue(again is None or again["axis"] != ask["axis"])  # a skipped axis is not asked again

    def test_an_open_answer_confirms_that_axis_and_the_next_screen_has_no_question(self):
        self.begin()
        self.assertEqual(len(self.svc._graph._products(self.intent())),32)
        ask = self.graph()["ask"]
        option = ask["options"][0]
        self.reply(ids=[option["id"]])
        item = self.active("confirmed_preferences")[0]
        self.assertEqual((item["axis"], item["origin"]), (ask["axis"], "user"))
        self.assertIsNone(self.graph()["ask"])  # one question, then a recommendation screen
        match = [item["values"][0] in c["facts"][item["axis"]] for c in self.cards()]
        self.assertEqual(match, sorted(match, reverse=True))  # matching products first; the rest are not removed
        self.assertTrue(match[0])
        why = [c["why"] for e in self.graph()["chat"] if e.get("cards") for c in e["cards"]][-4:]
        raw_why = [structured.why(self.intent(), c, False) for c in self.cards()]
        self.assertEqual([bool(w and w.startswith("고르신")) for w in raw_why], match)
        entry = next(e for e in reversed(self.graph()['chat']) if e.get('cards'))
        rendered = [n['text'] for n in entry.get('notices', [])] + [w for w in why if w]
        self.assertEqual(sum('고르신' in text for text in rendered), 1)

    def test_picks_are_observations_and_shared_values_become_reason_chips(self):
        self.begin()
        self.clear_question()
        cards = self.cards()
        pair = next((a, b) for a in cards for b in cards if a["product_id"] < b["product_id"]
                    and sum(a["facts"][x] == b["facts"][x] for x in ("Type", "Color", "Fit", "Style", "Tone")) >= 2
                    and any(a["facts"][x] == b["facts"][x] and any(c["facts"][x] != a["facts"][x] for c in cards)
                            for x in ("Type", "Color", "Fit", "Style", "Tone")))
        self.pick(*pair)
        self.assertEqual(self.active("confirmed_preferences") + self.active("required_constraints"), [])
        selection = next(o for o in self.state()["observations"] if o["kind"] == "selection")
        self.assertEqual(sorted(selection["product_ids"]), sorted(c["product_id"] for c in pair))
        self.assertEqual(len(selection["shown_ids"]), 4)
        hyps = self.active("hypotheses")
        self.assertTrue(hyps and all(h["source"] == "common_pi" for h in hyps))
        self.assertEqual({s["product_id"] for s in self.graph()["shortlist"]}, {c["product_id"] for c in pair})
        ask = self.graph()["ask"]
        if len(hyps) >= 2:
            self.assertEqual((ask["mode"], ask["strengths"]), ("reason_chips", ["only", "more"]))
            first, second = ask["options"][0], ask["options"][1]
            self.reply(ids=[first["id"], second["id"]], strengths={first["id"]: "only", second["id"]: "more"})
            self.assertEqual(len(self.active("required_constraints")), 1)  # 꼭 있어야 해요
            self.assertEqual(len(self.active("confirmed_preferences")), 1)  # 있으면 좋아요
            self.assertEqual(len(self.active("hypotheses")), len(hyps) - 2)  # the unpicked chips stay unconfirmed
        self.no_scores()

    def test_one_pick_proposes_nothing_and_repeated_passes_exclude_nothing(self):
        self.begin("단정한 옷", turn(feeling("단정한", [{"axis": "Style", "values": ["Minimal"]}])))
        self.clear_question()
        self.pick(self.cards()[0])
        self.assertEqual([h["source"] for h in self.active("hypotheses")], ["text"])  # C02: one pick has no shared value
        for _ in range(5):  # C03: shown again and again without a pick
            self.clear_question()
            if self.graph()["set_id"]:
                self.feedback()
            else:
                self.say("더 보고 싶어요")  # exhausted: no stale candidate set can be submitted
        self.assertEqual([h["source"] for h in self.active("hypotheses")], ["text"])
        self.no_scores()

    def test_other_direction_and_dislike_blame_no_attribute(self):
        self.begin()
        self.clear_question()
        disliked = self.cards()[0]
        self.feedback(all_bad=True, dislikes=[disliked["candidate_id"]])
        kinds = [o["kind"] for o in self.state()["observations"]]
        self.assertIn("other_direction", kinds)
        self.assertIn("dislike", kinds)
        self.assertEqual(self.active("confirmed_preferences") + self.active("hypotheses"), [])  # C04
        self.assertIn(disliked["product_id"], self.intent()["hidden"])  # that product only
        self.assertNotIn(disliked["product_id"], [c["product_id"] for c in self.cards()])

    def test_similar_uses_visual_core_and_keeps_the_reference_out_of_the_shortlist(self):
        from tests.test_hybrid import fake_vision
        self.make_vision = fake_vision
        self.begin()
        self.clear_question()
        ref = self.cards()[0]
        self.feedback(similar=ref["candidate_id"])
        cards = self.cards()
        self.assertEqual({c["slot"] for c in cards}, {"similar"})
        self.assertNotIn(ref["product_id"], [c["product_id"] for c in cards])
        vision=self.svc._graph.vision_for(self.intent())
        by_id={p["product_id"]:p for p in self.svc._graph._products(self.intent())}
        reference=vision.vector(by_id[ref["product_id"]])
        similarities=[vision.cosine(by_id[c["product_id"]],reference) for c in cards]
        self.assertTrue(any(e["event"] == "siglip" and "similar" in e["paths"] for e in self.intent()["question_log"]))
        self.assertEqual(similarities, sorted(similarities, reverse=True))
        self.assertEqual(self.graph()["shortlist"], [])
        self.assertEqual(self.active("confirmed_preferences") + self.active("hypotheses"), [])
        self.assertEqual(self.state()["observations"][-1]["kind"], "similar_ref")
        self.assertIsNone(self.graph()["ask"])  # the look-alikes are shown, not hidden under a question

    def test_the_agent_picks_only_from_the_offer(self):
        def choose(payload):
            kinds = {c["kind"] for c in payload["question_candidates"]}
            self.assertTrue(kinds <= {"reason", "check", "combo", "open"})
            check = next(c for c in payload["question_candidates"] if c["kind"] == "open")
            return turn(named("Type", ["Sweater"], "니트"),
                        tool("ask_question", candidate_id=check["id"], mode="text_options", signals=[], prompt=""))
        self.begin("니트 찾아요", choose, turn(tool("ask_question", candidate_id=None, mode=None, signals=[], prompt="")))
        ask = self.graph()["ask"]
        self.assertEqual((ask["kind"], ask["mode"]), ("open", "text_options"))
        log = next(e for e in reversed(self.intent()["question_log"]) if e["event"] == "ask")
        self.assertEqual(log["decision"]["decided_by"], "llm")
        self.reply("skip")
        self.say("그냥 보여 주세요")
        self.assertIsNone(self.graph()["ask"])  # the model chose to ask nothing

    def test_three_shortlist_items_complete_the_task_without_a_final_pick(self):
        self.begin()
        self.clear_question()
        self.assertFalse(self.graph()["study_done"])
        self.pick(*self.cards()[:3])
        graph = self.graph()
        self.assertTrue(graph["study_done"])
        said = [n["text"] for e in graph["chat"] for n in e.get("notices", [])]
        self.assertEqual(said.count(structured.DONE_NOTICE), 1)
        self.clear_question()
        self.feedback()
        said = [n["text"] for e in self.graph()["chat"] for n in e.get("notices", [])]
        self.assertEqual(said.count(structured.DONE_NOTICE), 1)  # said once; the user may go on


class FreshBrowseAndTerminologyTests(StructuredHarness):
    def test_rewind_can_revisit_but_new_browsing_keeps_the_full_exposure_history(self):
        self.begin("상의 보여 주세요", turn(tool("ask_question", candidate_id=None, mode=None, signals=[], prompt="")))
        first = {c["product_id"] for c in self.cards()}
        self.say("다른 상의도 보여 주세요")
        self.clear_question()
        seen = set(self.intent()["browse_seen"])
        key = next(e["id"] for e in self.intent()["chat"] if e.get("text") == "다른 상의도 보여 주세요")
        self.send({"op": "adjust_intent", "action": "rewind", "key": key, "feature": None})
        self.assertEqual({c["product_id"] for c in self.cards()}, first)  # explicitly requested revisit
        self.assertEqual(set(self.intent()["browse_seen"]), seen)
        self.feedback()
        self.clear_question()
        self.assertFalse({c["product_id"] for c in self.cards()} & seen)

    def test_exhaustion_does_not_refill_or_leave_stale_cards_and_the_tray_can_still_be_compared(self):
        no_ask = turn(tool("ask_question", candidate_id=None, mode=None, signals=[], prompt=""))
        self.begin("상의 보여 주세요", no_ask)
        first = self.cards()[0]
        shown = {c["product_id"] for c in self.cards()}
        self.pick(first)
        for _ in range(5):
            self.clear_question()
            if self.graph()["outcome"] == "no_results":
                break
            ids = {c["product_id"] for c in self.cards()}
            self.assertFalse(ids & shown)
            shown.update(ids)
            self.feedback()
        graph = self.graph()
        self.assertEqual(graph["outcome"], "no_results")
        self.assertIsNone(graph["set_id"])
        self.assertEqual(self.svc.state()["cards"], [])
        self.assertIsNone(graph["ask"])
        self.assertTrue(graph["shortage"])
        self.assertEqual([s["product_id"] for s in graph["shortlist"]], [first["product_id"]])
        self.assertEqual(set(self.intent()["browse_seen"]), shown)
        self.send({"op": "adjust_intent", "action": "shortlist_compare", "key": None, "feature": None})
        self.assertTrue(self.graph()["compare"])
        self.assertEqual([c["product_id"] for c in self.cards()], [first["product_id"]])

    def start_fit_question(self):
        def choose(payload):
            cand = next(c for c in payload["question_candidates"] if c["axes"] == ["Fit"])
            return turn(tool("ask_question", candidate_id=cand["id"], mode="text_options", signals=[], prompt=""))
        self.begin("상의 찾아요", choose)
        self.assertEqual(self.graph()["ask"]["axis"], "Fit")

    def test_term_help_reasks_the_same_axis_as_photos_without_spending_products_or_changing_preferences(self):
        self.start_fit_question()
        old = self.graph()["ask"]
        state, seen, turn_no = deepcopy(self.state()), list(self.intent()["browse_seen"]), self.intent()["turn"]
        self.say("릴랙스핏이 뭐야?")
        ask = self.graph()["ask"]
        self.assertEqual((ask["axis"], ask["mode"]), ("Fit", "photo_chips"))
        self.assertNotEqual(ask["question_id"], old["question_id"])
        self.assertTrue(all(o.get("image_url") for o in ask["options"]))
        self.assertEqual((self.state(), self.intent()["browse_seen"], self.intent()["turn"]), (state, seen, turn_no))
        self.assertEqual(self.svc.state()["cards"], [])
        self.assertIsNone(self.graph()["set_id"])
        self.assertIn("question_rephrased", [e["event"] for e in self.intent()["question_log"]])
        self.say("그게 무슨 뜻이야?")
        again = self.graph()["ask"]
        self.assertNotEqual(ask["question_id"], again["question_id"])
        self.assertEqual(self.state(), state)
        self.reply(ids=[again["options"][0]["id"]])
        self.assertEqual([p["axis"] for p in self.active("confirmed_preferences")], ["Fit"])

    def test_a_term_help_reply_that_explicitly_settles_the_axis_does_not_ask_it_again(self):
        self.start_fit_question()
        self.svc.gateway.answers.append(turn(named("Fit", ["Regular"], "레귤러")))
        self.say("릴랙스핏이 뭐야? 나는 레귤러로 할게")
        self.assertEqual([p["values"] for p in self.active("confirmed_preferences")], [["Regular"]])
        self.assertNotEqual((self.graph()["ask"] or {}).get("axis"), "Fit")

    def test_unsure_after_term_help_reveals_the_waiting_cards_without_new_recommendations(self):
        self.start_fit_question()
        seen = list(self.intent()["browse_seen"])
        self.say("핏이 뭐야?")
        self.reply("unsure")
        self.assertIsNone(self.graph()["ask"])
        self.assertEqual(self.graph()["outcome"], "grid")
        self.assertEqual(len(self.svc.state()["cards"]), 4)
        self.assertEqual(self.intent()["browse_seen"], seen)
        self.assertEqual(self.active("confirmed_preferences"), [])
        self.assertTrue(any(e.get("cards") and not e.get("hidden_by_ask") for e in self.graph()["chat"]))

    def test_material_term_help_stays_text_only_and_is_not_a_skip_or_a_preference(self):
        from stylemate_memory.graph import questions as q
        self.begin()
        intent = self.intent()
        pool = self.svc._graph._products(intent)
        pool = [p | {"facts": p["facts"] | {"Fabric": ["Wool" if i % 2 else "Cotton"]}} for i, p in enumerate(pool)]
        modes, images = q._modes("Fabric", ["Wool", "Cotton"], pool)
        candidate = {"id": "open:top:Fabric", "kind": "open", "target_id": "top", "axes": ["Fabric"],
                     "values": ["Wool", "Cotton"], "modes": modes, "image_options": images, "hypothesis_id": None}
        old = structured.build_question(intent, candidate, "text_options", {p["product_id"]: p for p in pool}, {})
        intent["study_requeue"] = old
        state = deepcopy(intent["preferences"])
        question = structured.rephrase_unknown(intent, pool, {})
        self.assertEqual(question["mode"], "text_options")
        self.assertTrue(all(not o.get("image_id") for o in question["options"]))
        self.assertEqual(intent["preferences"], state)


class BoundaryTests(StructuredHarness):
    catalog_size = 64  # enough distinct products for this long, multi-path boundary walk

    def walk(self):
        self.begin("단정한 니트", turn(named("Type", ["Sweater"], "니트"),
                                  feeling("단정한", [{"axis": "Style", "values": ["Minimal", "Casual"]}], en="a neat plain knit")),
                   turn(named("Fit", ["Regular"], "레귤러", replaces=True)))
        self.clear_question()
        self.pick(*self.cards()[:2])
        if self.graph()["ask"]:
            ask = self.graph()["ask"]
            self.reply(ids=[ask["options"][0]["id"]])
        self.say("핏은 레귤러로요")
        self.clear_question()
        self.feedback(similar=self.cards()[0]["candidate_id"])
        self.feedback(all_bad=True)
        self.send({"op": "adjust_intent", "action": "pin", "key": scoring.score_key("top", "request", "Type", "Sweater"),
                   "feature": None})

    def test_l1_uses_the_same_visual_core_as_l2(self):
        self.walk()
        self.assertIsNotNone(self.svc._graph.vision_for(self.intent()))
        self.assertIsNone(self.graph()['vibe'])  # no legacy additive vibe score layer
        self.assertTrue(any(e['event']=='siglip' for e in self.intent()['question_log']))
        self.assertFalse(self.graph()['panel'])

    def test_the_core_never_reads_the_score_table(self):
        with mock.patch.multiple(scoring, **{n: mock.Mock(side_effect=AssertionError(f"scoring.{n} called")) for n in BETA}), \
                mock.patch.object(questions, "_gain", side_effect=AssertionError("gain")), \
                mock.patch.object(questions, "_confirm", side_effect=AssertionError("confirm")):
            self.walk()
            self.svc.state()
        self.no_scores()
        self.assertEqual(prefs.validate(self.state()), [])

    def test_no_panel_and_a_panel_command_changes_nothing(self):
        self.walk()
        graph = self.graph()
        self.assertEqual((graph["condition"], graph["panel"], graph["chips"]), ("L1", False, []))
        self.assertEqual(self.intent()["pinned"], [])

    def test_text_path_without_the_agent_fills_the_same_state(self):
        """parse_turn (fake gateway) goes through the same transitions; nothing needs the agent call."""
        self.service(FakeModelGateway())
        self.svc._graph.vision = self.make_vision()
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul", "condition": "L1",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "출근할 때 입을 옷이에요", "gender": "women",
                   "situation": None})
        self.assertEqual(self.graph()["outcome"], "grid")
        self.assertEqual(prefs.validate(self.state()), [])
        self.no_scores()


if __name__ == "__main__":
    unittest.main()
