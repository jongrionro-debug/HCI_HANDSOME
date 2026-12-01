"""ADR 0030 L1: the structured FEA·PI core over the real graph engine, SQLite and chat screen contract.

Scripted agent answers (no network), synthetic tops. The checks follow docs/specs/study-systems.md "검증과 완료
기준": evidence state transitions, no score table, no SigLIP load or call, no panel, three shortlist items.
"""
import json
import os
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
        return Bomb()  # L1 must not touch it; the L2 tests (tests/test_hybrid.py) return fake vectors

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
        self.assertIn("‘단정한’ → 미니멀", why)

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
        self.assertEqual([bool(w and w.startswith("확인하신")) for w in why], match)

    def test_a_screen_of_picks_alone_makes_no_model_call(self):
        self.begin("니트 찾아요", turn(named("Type", ["Sweater"], "니트")))
        self.clear_question()
        gateway = self.svc._graph.bridge.s.gateway
        before = gateway.calls.count("agent")
        self.pick(*self.cards()[:2])
        self.clear_question()
        self.feedback()
        self.assertEqual(gateway.calls.count("agent"), before)  # one model call per turn with text (agent-pipeline)
        self.assertIn("selection", [o["kind"] for o in self.state()["observations"]])

    def test_picks_are_observations_and_shared_values_become_reason_chips(self):
        self.begin()
        self.clear_question()
        cards = self.cards()
        pair = next((a, b) for a in cards for b in cards if a["product_id"] < b["product_id"]
                    and sum(a["facts"][x] == b["facts"][x] for x in ("Type", "Color", "Fit", "Style", "Tone")) >= 2)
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
            self.feedback()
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

    def test_similar_uses_pi_overlap_and_keeps_the_reference_out_of_the_shortlist(self):
        self.begin()
        self.clear_question()
        ref = self.cards()[0]
        self.feedback(similar=ref["candidate_id"])
        cards = self.cards()
        self.assertEqual({c["slot"] for c in cards}, {"similar"})
        self.assertNotIn(ref["product_id"], [c["product_id"] for c in cards])
        overlap = [sum(c["facts"][a] == ref["facts"][a] for a in ref["facts"]) for c in cards]
        self.assertEqual(overlap, sorted(overlap, reverse=True))
        self.assertGreaterEqual(overlap[0], 3)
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


class BoundaryTests(StructuredHarness):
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

    def test_l1_never_loads_or_calls_siglip_even_with_embeddings_configured(self):
        with tempfile.NamedTemporaryFile(suffix=".npz") as handle, \
                mock.patch.dict(os.environ, {"STYLEMATE_IMAGE_EMBEDDINGS": handle.name}), \
                mock.patch.object(vision_mod, "load", side_effect=AssertionError("SigLIP loaded")), \
                mock.patch.object(vision_mod, "siglip_text_encoder", side_effect=AssertionError("text encoder loaded")):
            self.walk()  # the Bomb vision fails on any attribute access
            self.assertIsNone(self.svc._graph.vision_for(self.intent()))
            self.assertIsNone(self.graph()["vibe"])
        events = {e["event"] for e in self.intent()["question_log"]}
        self.assertFalse(events & {"visual_check", "describe_selection", "siglip"})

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
        self.svc._graph.vision = Bomb()
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul", "condition": "L1",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "출근할 때 입을 옷이에요", "gender": "women",
                   "situation": None})
        self.assertEqual(self.graph()["outcome"], "grid")
        self.assertEqual(prefs.validate(self.state()), [])
        self.no_scores()


if __name__ == "__main__":
    unittest.main()


class ScenarioTests(StructuredHarness):
    """docs/specs/agent-scenario.md for L1, through the real engine, SQLite and chat contract (scripted agent).

    T1-T8 run as one conversation below. The counter-examples map to tests by ID:
    C01 no shared PI, C04 every card picked / all bad, C07 vague feeling, C11 model failure and retry, C13 duplicate
    command and stale answer: in this class. C02 one pick, C03 repeated passes: PicksAndQuestionsTests. C05 rejected
    reading: StateFromTextTests. C06 unknown price: tests/test_study_contract.py (the synthetic tops all have a price).
    C09 SigLIP never touched, C12 panel command: BoundaryTests. C08 is B (tests/test_baseline.py); C10 and C14 are L2
    (tests/test_hybrid.py).
    """

    def test_t1_to_t8_one_conversation(self):
        budget = {"op": "lte", "min_krw": None, "max_krw": 60000}
        t1 = turn(named("Type", ["Cardigan"], "가디건"), named("Color", ["Beige"], "베이지"),
                  named("Price", [], "6만 원 이하로", price=budget),
                  feeling("단정하지만 딱딱하지 않게", [{"axis": "Style", "values": ["Minimal"]}, {"axis": "Fit", "values": ["Regular"]}]))
        t3 = turn(named("Fit", ["Oversized"], "여유 있는 핏이 좋아"))
        t4 = turn(named("Fit", ["Relaxed"], "적당히 여유 있는 쪽", replaces=True))
        self.begin("소개팅에 입을 베이지 가디건. 6만 원 이하로, 단정하지만 딱딱하지 않게", t1, t3, t4)
        # T1: named values, a required budget, the feeling in its own words and two unconfirmed readings
        said = {i.get("axis") or i["kind"]: i for i in self.active("confirmed_preferences")}
        self.assertEqual(set(said), {"Type", "Color", "feeling"})
        self.assertEqual(said["feeling"]["quote"], "단정하지만 딱딱하지 않게")
        self.assertEqual([i["kind"] for i in self.active("required_constraints")], ["price"])
        readings = {h["axis"]: h for h in self.active("hypotheses")}
        self.assertEqual({a: h["values"] for a, h in readings.items()}, {"Style": ["Minimal"], "Fit": ["Regular"]})
        self.assertTrue(all(h["fea_ref"] == said["feeling"]["id"] for h in readings.values()))
        self.clear_question()
        self.assertTrue(all(50000 + int(c["product_id"][1:]) * 1000 <= 60000 for c in self.cards()))

        # T2: two picks are an observation; nothing the products have is confirmed by the pick
        before = {i["id"] for i in self.active("confirmed_preferences")}
        self.pick(*self.cards()[:2])
        self.assertEqual({i["id"] for i in self.active("confirmed_preferences")}, before)
        self.assertEqual(self.state()["observations"][-1]["kind"], "selection")
        self.clear_question()

        # T3: the user's words on Fit replace the system's Fit reading; Color is not newly confirmed by the pick
        self.say("색보다 핏이 좋아서 골랐어. 여유 있는 핏이 좋아")
        fit = [i for i in self.active("confirmed_preferences") if i.get("axis") == "Fit"]
        self.assertEqual([i["values"] for i in fit], [["Oversized"]])
        self.assertEqual(prefs.find(self.state(), readings["Fit"]["id"])[1]["status"], "superseded")
        self.assertEqual(prefs.find(self.state(), readings["Style"]["id"])[1]["status"], "active")
        self.assertEqual([i["id"] for i in self.active("confirmed_preferences") if i.get("axis") == "Color"],
                         [said["Color"]["id"]])
        self.clear_question()

        # T4: a correction replaces that Fit only; budget and the rest stay
        self.say("오버핏은 말고, 적당히 여유 있는 쪽")
        self.assertEqual([i["values"] for i in self.active("confirmed_preferences") if i.get("axis") == "Fit"], [["Relaxed"]])
        self.assertEqual(prefs.find(self.state(), fit[0]["id"])[1]["status"], "superseded")
        self.assertEqual(len(self.active("required_constraints", kind="price")), 1)

        # T5: a skipped question keeps everything unconfirmed and does not come back
        if not self.graph()["ask"]:
            self.feedback()
        ask = self.graph()["ask"]
        settled = json.dumps(self.active("confirmed_preferences") + self.active("required_constraints"), sort_keys=True)
        if ask:
            self.reply("skip")
            self.assertEqual(json.dumps(self.active("confirmed_preferences") + self.active("required_constraints"),
                                        sort_keys=True), settled)
            self.assertIn(ask["question_id"].split("-", 1)[1], self.intent()["study_asked"])

        # T6: "비슷한 옷" without picking: a reference, not a pick and not a preference
        shortlist = list(self.graph()["shortlist"])
        ref = self.cards()[0]
        self.feedback(similar=ref["candidate_id"])
        self.assertEqual(self.graph()["shortlist"], shortlist)
        self.assertEqual({c["slot"] for c in self.cards()}, {"similar"})
        self.assertEqual(self.state()["observations"][-1]["kind"], "similar_ref")

        # T7: three different products complete the task (no final single pick needed)
        self.clear_question()
        while len({s["product_id"] for s in self.graph()["shortlist"]}) < 3:
            self.pick(self.cards()[0])
            self.clear_question()
        self.assertTrue(self.graph()["study_done"])
        self.assertIn("shortlist_done", [e["event"] for e in self.intent()["study_log"]])
        self.assertEqual(prefs.validate(self.state()), [])
        self.no_scores()

        # T8: a new request starts from nothing
        self.send({"op": "end_request"})
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul", "condition": "L1",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": None, "gender": "women", "situation": None})
        fresh = self.state()
        self.assertEqual([fresh[b] for b in prefs.BUCKETS[:3]], [[], [], []])
        self.assertEqual(self.graph()["shortlist"], [])

    def test_c01_two_picks_without_a_shared_value_settle_and_suppose_nothing(self):
        self.begin()
        self.clear_question()
        pair = None
        for _ in range(8):
            cards = self.cards()
            pair = next(((a, b) for a in cards for b in cards if a["product_id"] < b["product_id"]
                         and not any(set(a["facts"][x]) & set(b["facts"].get(x, [])) for x in a["facts"])), None)
            if pair:
                break
            self.feedback()
            self.clear_question()
        self.assertIsNotNone(pair)
        self.pick(*pair)
        self.assertEqual(self.active("hypotheses") + self.active("confirmed_preferences"), [])
        self.assertIsNone((self.graph()["ask"] or {}).get("strengths") or None)  # no reason chips without a shared value

    def test_c04_every_card_picked_or_all_bad_blames_and_credits_nothing(self):
        self.begin()
        self.clear_question()
        self.pick(*self.cards())  # every card: nothing tells the picks apart from the rest
        self.assertEqual(self.active("hypotheses") + self.active("confirmed_preferences"), [])
        self.clear_question()
        self.feedback(all_bad=True)
        self.assertEqual(self.active("hypotheses") + self.active("confirmed_preferences"), [])
        self.assertEqual(self.intent()["hidden"], [])  # "다른 방향" hides nothing; only "별로" on a card does

    def test_c07_a_vague_feeling_is_kept_in_its_words_without_a_reading(self):
        self.begin("뭔가 더 부드러운 느낌", turn(feeling("뭔가 더 부드러운 느낌", [], en=None)))
        item = self.active("confirmed_preferences")[0]
        self.assertEqual((item["kind"], item["text"], item["quote"]), ("feeling", "뭔가 더 부드러운 느낌 옷을 원한다.",
                                                                       "뭔가 더 부드러운 느낌"))
        self.assertEqual(self.active("hypotheses"), [])
        self.assertEqual(len(self.cards()), 4)  # L1 cannot rank by a look; it still recommends
        plan = next(e for e in reversed(self.intent()["question_log"]) if e["event"] == "study_plan")
        self.assertTrue(all(c.get("confirmed_unknown") == 1 for c in plan["cards"]))

    def test_c11_a_model_failure_is_shown_and_the_retry_applies_once(self):
        from stylemate_memory.errors import StyleMateError
        self.begin("니트 찾아요", StyleMateError("provider_timeout"), turn(named("Type", ["Sweater"], "니트")))
        state = self.svc.state()
        self.assertEqual(state["operation"], "interpretation_pending")
        self.assertEqual(self.active("confirmed_preferences"), [])  # nothing half-applied
        snapshot = self.svc.inspect_request(state["request"]["id"])["snapshot"]
        feedback = snapshot["feedback"][-1]
        self.send({"op": "retry_extraction", "feedback_ref": {"type": "feedback", "id": feedback["id"],
                                                               "version": feedback["version"]}})
        self.assertEqual([i["values"] for i in self.active("confirmed_preferences")], [["Sweater"]])
        self.assertEqual(self.graph()["outcome"], "grid")

    def test_c13_a_repeated_command_and_a_stale_answer_change_nothing(self):
        from stylemate_memory import contracts as c
        self.begin()
        ask = self.graph()["ask"]
        s = self.svc.state()
        command = {"contract_version": c.CONTRACT_VERSION, "command_id": "dup-1", "request_id": s["request"]["id"],
                   "expected": s["expected"], "action": {"op": "answer_question", "question_id": ask["question_id"],
                                                         "choice": "options", "option_ids": [ask["options"][0]["id"]],
                                                         "switch_to": None}}
        self.svc.command(command)
        self.svc.wait_idle()
        once = json.dumps(self.state(), sort_keys=True)
        again = self.svc.command(command)  # the same command id again
        self.svc.wait_idle()
        self.assertEqual(json.dumps(self.state(), sort_keys=True), once)
        self.assertNotEqual(again.get("outcome"), "applied")
        stale = self.send({"op": "answer_question", "question_id": ask["question_id"], "choice": "skip", "option_ids": [],
                           "switch_to": None}, ok=False)  # the question is no longer open
        self.assertEqual(stale["outcome"], "rejected")
        self.assertEqual(json.dumps(self.state(), sort_keys=True), once)
