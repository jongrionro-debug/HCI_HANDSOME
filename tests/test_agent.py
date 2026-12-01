"""ADR 0022: the single agent call for a turn with text, its tool checks, retry and call log.

A fake gateway opted in with ``agent = True`` returns fixed agent answers; no network. Synthetic lumi-pi-v5.1
tops with v3 scores so critique and the question loop run over the real graph engine.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from stylemate_memory import contracts as c
from stylemate_memory.graph import agent as ag, grid
from stylemate_memory.graph.engine import graph_available
from stylemate_memory.model_io import FakeModelGateway
from stylemate_memory.registry import load_registry
from tests.test_graph_engine import PNG

FITS = ["Slim", "Regular", "Relaxed", "Oversized"]
TONES = [(20.0, "Dark"), (50.0, "Medium"), (78.0, "Light")]


def top(index):
    pid = f"t{index:02}"
    fit = FITS[index % 4]
    tone_score, tone = TONES[index % 3]
    kind = "Cardigan" if index % 2 else "Sweater"
    return {"format_version": c.CATALOG_FORMAT_VERSION, "product_id": pid,
            "source": {"source_id": "synthetic-agent", "url": f"https://example.invalid/{pid}",
                       "collected_at": "2026-11-28T09:00:00+09:00"},
            "title": f"합성 상의 {pid}", "description": "판매 상품이 아닌 에이전트 검증 fixture", "garment_type": "Top",
            "raw_metadata": {"group": "top", "gender": "women", "pi_schema": "lumi-pi-v5.1",
                             "type": [kind], "fit": [fit], "tone": [tone], "color": ["Beige" if index % 2 else "Navy"],
                             "style": ["Casual" if index % 3 else "Minimal"],
                             "pi_v3": {"price_krw": 50000 + index * 1000,
                                       "axes": {"Fit": {"score": float(FITS.index(fit) + 1)}, "Tone": {"score": tone_score},
                                                "Length": {"score": 2.0, "scale": "top"}}}},
            "labels": [], "images": [{"image_id": f"image-{pid}", "kind": "local", "location": f"{pid}.png",
                                      "source_revision": "synthetic-v1", "sha256": None, "regions": []}]}


class AgentGateway(FakeModelGateway):
    """Fixed agent answers in order. A callable answer receives the payload; an exception is raised."""

    model = "scripted-agent"
    agent = True

    def __init__(self, answers=()):
        super().__init__()
        self.answers = list(answers)
        self.calls = []
        self.payloads = []

    def complete(self, instructions, payload, schema):
        if instructions == ag.AGENT_INSTRUCTIONS:
            self.calls.append("agent")
            self.payloads.append(payload)
            answer = self.answers.pop(0) if self.answers else {"situations": [], "tools": []}
            if isinstance(answer, Exception):
                raise answer
            return answer(payload) if callable(answer) else answer
        if "candidate_id" in schema.get("properties", {}):
            self.calls.append("choose")
            first = payload["candidates"][0]
            return {"candidate_id": first["id"], "mode": first["allowed"][0], "signals": [], "reason": "first"}
        self.calls.append("other")
        return super().complete(instructions, payload, schema)


def user_text(payload):
    return next(s for s in payload["sources"] if s["kind"] == "user_text")


def tool(name, **args):
    return {"name": name, "args": args}


REQUEST = {"mode": "request", "situation_ids": []}


class AgentHarness(unittest.TestCase):
    """Service over synthetic tops with an opted-in agent gateway; no test methods of its own.
    The agent mechanics run on the v1 question pacing (grid); ChatViewTests switch to the chat pacing."""

    ui = "grid"

    def setUp(self):
        previous = os.environ.get("STYLEMATE_UI")
        os.environ["STYLEMATE_UI"] = self.ui
        self.addCleanup(lambda: os.environ.pop("STYLEMATE_UI", None) if previous is None else os.environ.__setitem__("STYLEMATE_UI", previous))
        from stylemate_memory.app import ConsumerService
        self.temp = tempfile.TemporaryDirectory(prefix="lumi-agent-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        images = root / "images"
        images.mkdir()
        records = [top(i) for i in range(12)]
        for record in records:
            (images / record["images"][0]["location"]).write_bytes(PNG)
        (root / "catalog.json").write_text(json.dumps(records), encoding="utf-8")
        self.root, self.images = root, images
        self.serial = 0

    def service(self, gateway):
        from stylemate_memory.app import ConsumerService
        service = ConsumerService(self.root / f"memory-{id(gateway)}.sqlite3", self.root / f"catalog-{id(gateway)}.sqlite3",
                                  gateway, user_id="synthetic-user", image_root=self.images, engine="graph",
                                  registry=load_registry("lumi-pi-v5.1"))
        self.addCleanup(service.close)
        service.import_catalog(self.root / "catalog.json")
        service.build_catalog_maps()
        self.svc = service
        return service

    def send(self, action, ok=True):
        s = self.svc.state()
        self.serial += 1
        start = action["op"] == "start_request"
        command = {"contract_version": c.CONTRACT_VERSION, "command_id": f"a-{self.serial}",
                   "request_id": None if start else s["request"]["id"], "expected": None if start else s["expected"],
                   "action": action}
        result = self.svc.command(command)
        if ok:
            self.assertNotEqual(result["outcome"], "rejected", result)
        self.svc.wait_idle()
        return result

    def start(self, text):
        return self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                          "targets": [{"target_id": "top", "garment_type": "Top"}], "text": text, "gender": "women",
                          "situation": None})

    def say(self, text):
        return self.send({"op": "submit_feedback", "round_id": None, "candidate_set_id": None, "reaction": "text_only",
                          "selections": [], "text": text, "question_id": None})

    def intent(self):
        return self.svc._graph.intent(self.svc.state()["request"]["id"])

    def log(self, event):
        return [e for e in self.intent()["question_log"] if e.get("event") == event]



@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class AgentEngineTests(AgentHarness):
    # ---- tools -------------------------------------------------------------------------------------------
    def test_update_pi_with_quote_fixes_the_value_and_one_call_per_text_turn(self):
        def answer(payload):
            text = user_text(payload)
            self.assertIn("question_candidates", payload)
            self.assertIn("screen_products", payload)
            return {"situations": [], "tools": [
                tool("update_pi", target_id="top", axis="Type", values=["Cardigan"], polarity="prefer", strength="soft",
                     quote="카디건", content="카디건을 찾는다.", applies=REQUEST, price=None)]}
        gateway = AgentGateway([answer])
        self.service(gateway)
        self.start("카디건 보여 주세요")
        intent = self.intent()
        self.assertEqual([h["values"] for h in intent["hard"] if h["feature"] == "Type"], [["Cardigan"]])
        cards = self.svc.state()["cards"]
        self.assertTrue(cards)
        self.assertEqual(gateway.calls.count("agent"), 1)
        self.assertNotIn("choose", gateway.calls)  # the text turn used its one call
        calls = self.log("llm_call")
        self.assertEqual([e["kind"] for e in calls], ["agent"])
        self.assertTrue(calls[0]["ok"])
        self.assertIsInstance(calls[0]["ms"], int)

    def test_update_pi_without_quote_or_outside_dictionary_is_rejected_alone(self):
        gateway = AgentGateway([{"situations": [], "tools": [
            tool("update_pi", target_id="top", axis="Fit", values=["Slim"], polarity="prefer", strength="soft",
                 quote="슬림핏", content="슬림핏", applies=REQUEST, price=None),  # not in the text
            tool("update_pi", target_id="top", axis="Fit", values=["Skinny"], polarity="prefer", strength="soft",
                 quote="니트", content="니트", applies=REQUEST, price=None),  # not a Top value
            tool("update_pi", target_id="top", axis="Type", values=["Sweater"], polarity="prefer", strength="soft",
                 quote="니트", content="니트를 찾는다.", applies=REQUEST, price=None)]}])
        self.service(gateway)
        self.start("니트 찾아요")
        agent = self.log("agent")[-1]
        self.assertEqual(agent["accepted"], ["update_pi"])
        self.assertEqual(sorted(r["reason"] for r in agent["rejected"]), ["quote_not_in_text", "value_not_in_dictionary"])
        self.assertEqual([h["values"] for h in self.intent()["hard"]], [["Sweater"]])

    def test_replacement_drops_the_earlier_named_value(self):
        gateway = AgentGateway([
            {"situations": [], "tools": [tool("update_pi", target_id="top", axis="Type", values=["Sweater"], polarity="prefer",
                                              strength="soft", quote="니트", content="니트", applies=REQUEST, price=None)]},
            {"situations": [], "tools": [tool("update_pi", target_id="top", axis="Type", values=["Cardigan"], polarity="prefer",
                                              strength="soft", quote="카디건으로", content="카디건으로 바꾼다.", applies=REQUEST,
                                              price=None)]}])
        self.service(gateway)
        self.start("니트 찾아요")
        self.say("카디건으로 바꿀래요")
        types = [h["values"] for h in self.intent()["hard"] if h["feature"] == "Type"]
        self.assertEqual(types, [["Cardigan"]])
        self.assertIsNone(self.svc.state()["graph"]["question"])  # no hard-conflict question
        self.assertEqual(len(self.log("replaced")), 1)

    def test_impression_hypotheses_come_from_the_agent_and_feed_the_word_question(self):
        gateway = AgentGateway([{"situations": [], "tools": [
            tool("add_impression", target_id="top", quote="깔끔한", content="출근용으로 깔끔한 옷을 원한다.",
                 fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                 hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft", applies=REQUEST)]}])
        self.service(gateway)
        self.start("깔끔한 상의")
        intent = self.intent()
        self.assertEqual(len(intent["fea_needs"]), 1)
        self.assertEqual([(h["axis"], h["values"]) for h in intent["hypotheses"]], [("Style", ["Minimal", "Casual"])])
        self.assertNotIn("other", gateway.calls)  # no separate hypothesis call
        ask = self.svc.state()["graph"]["ask"]
        self.assertIsNotNone(ask)
        self.assertEqual((ask["mode"], ask["term"]), ("explain_images", "깔끔한"))
        notices = self.svc.state()["graph"]["notices"]
        self.assertEqual(notices[0]["text"], "'깔끔한' 느낌으로 골라 봤어요.")

    def test_condition_b_maps_words_to_pi_directly(self):
        """ADR 0025 revision: B offers update_pi only; no FEA need, no hypothesis, no question from "깔끔한"."""
        seen = {}

        class Baseline(AgentGateway):
            def complete(self, instructions, payload, schema):
                if instructions == ag.BASELINE_INSTRUCTIONS:
                    seen["tools"] = [a["properties"]["name"]["enum"][0]
                                     for a in schema["properties"]["tools"]["items"]["anyOf"]]
                    instructions = ag.AGENT_INSTRUCTIONS
                return super().complete(instructions, payload, schema)

        gateway = Baseline([{"situations": [], "tools": [
            tool("update_pi", target_id="top", axis="Style", values=["Minimal"], polarity="prefer", strength="soft",
                 quote="깔끔한", content="깔끔한 옷을 원한다.", applies=REQUEST, price=None),
            tool("add_impression", target_id="top", quote="깔끔한", content="깔끔한 옷을 원한다.",
                 fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                 hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft", applies=REQUEST)]}])
        self.service(gateway)
        self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul",
                   "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "깔끔한 상의", "gender": "women",
                   "situation": None, "condition": "B"})
        intent = self.intent()
        self.assertEqual(seen["tools"], ["update_pi"])
        self.assertEqual(intent["fea_needs"], [])
        self.assertEqual(intent["hypotheses"], [])
        self.assertIn(["Minimal"], [w["values"] for w in intent["soft"] if w["feature"] == "Style"])
        self.assertIn({"tool": "add_impression", "reason": "not_in_condition"}, self.log("agent")[-1]["rejected"])
        self.assertIsNone(self.svc.state()["graph"]["ask"])
        self.assertNotIn("other", gateway.calls)  # no separate hypothesis call either

    def test_missing_target_means_the_only_item(self):
        gateway = AgentGateway([{"situations": [], "tools": [
            tool("add_impression", target_id=None, quote="깔끔한", content="깔끔한 옷을 원한다.",
                 fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                 hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft", applies=REQUEST)]}])
        self.service(gateway)
        self.start("깔끔한 상의")
        self.assertEqual([n["target_id"] for n in self.intent()["fea_needs"]], ["top"])
        self.assertEqual(self.svc.state()["graph"]["ask"]["mode"], "explain_images")

    def test_visual_condition_on_a_dictionary_value_becomes_an_exclusion(self):
        gateway = AgentGateway([{"situations": [], "tools": [
            tool("add_visual_condition", target_id="top", target="단추", direction="absent", strength="want",
                 quote="단추 없었으면 좋겠어")]}])
        self.service(gateway)
        self.start("상의요. 단추 없었으면 좋겠어")
        hard = [(h["feature"], h["values"], h["polarity"]) for h in self.intent()["hard"]]
        self.assertIn(("Detail", ["Buttons"], "avoid"), hard)  # explicit avoid of a named value: excluded this request
        self.assertEqual(self.svc.state()["graph"]["visual_conditions"], [])
        self.assertIn({"tool": "add_visual_condition", "reason": "named_value:Detail=Buttons"}, self.log("agent")[-1]["rejected"])

    def test_visual_condition_is_a_chip_not_a_filter(self):
        gateway = AgentGateway([{"situations": [], "tools": [
            tool("add_visual_condition", target_id="top", target="큰 로고", direction="absent", strength="must",
                 quote="큰 로고는 싫어요")]}])
        self.service(gateway)
        self.start("상의요. 큰 로고는 싫어요")
        graph = self.svc.state()["graph"]
        self.assertEqual([(v["target"], v["direction"], v["status"]) for v in graph["visual_conditions"]],
                         [("큰 로고", "absent", "unchecked")])
        self.assertEqual(len(self.svc.state()["cards"]), grid.grid_size())  # nothing filtered before the VLM check
        self.assertIn("큰 로고 여부는 아직 사진으로 확인하지 못했어요.", [n["text"] for n in graph["notices"]])
        self.assertEqual(self.log("visual_condition")[-1]["status"], "unchecked")
        vid = graph["visual_conditions"][0]["id"]
        self.send({"op": "adjust_intent", "action": "visual_remove", "key": vid, "feature": None})
        self.assertEqual(self.svc.state()["graph"]["visual_conditions"], [])

    def test_critique_moves_from_a_screen_product_and_says_what_it_found(self):
        state = {}

        def critique(payload):
            screen = payload["screen_products"]
            base = next(p for p in screen if p["facts"].get("Tone") == ["Dark"])
            state["base"] = base["product_id"]
            return {"situations": [], "tools": [tool("critique", base_product_id=base["product_id"], axis="Tone",
                                                     direction="up", step="large", quote="훨씬 밝게")]}
        gateway = AgentGateway([{"situations": [], "tools": []}, critique])
        self.service(gateway)
        self.start("상의 보여 주세요")
        self.say("이것보다 훨씬 밝게")
        intent = self.intent()
        self.assertEqual([t["axis"] for t in intent.get("v3_targets", [])], ["Tone"])
        notice = next(n for n in self.svc.state()["graph"]["notices"] if n["kind"] == "critique")
        self.assertTrue(notice["text"].startswith("톤만 더 밝은"), notice)
        # the card line names the words that moved it, never "자주 고르신" (no product was picked)
        whys = [c.get("why") for c in next(e for e in reversed(self.svc.state()["graph"]["chat"]) if e.get("cards"))["cards"]]
        self.assertIn("‘훨씬 밝게’ 반영", whys)
        self.assertFalse(any(w and "고르신" in w for w in whys), whys)

    def test_critique_on_a_product_not_on_screen_is_rejected(self):
        gateway = AgentGateway([{"situations": [], "tools": []},
                                {"situations": [], "tools": [tool("critique", base_product_id="t99", axis="Fit", direction="up",
                                                                  step="small", quote="이것보다")]}])
        self.service(gateway)
        self.start("상의 보여 주세요")
        self.say("이것보다 여유 있게")
        self.assertIn({"tool": "critique", "reason": "base_not_on_screen"}, self.log("agent")[-1]["rejected"])
        self.assertFalse(self.intent().get("v3_targets"))

    def test_critique_sentence_when_nothing_moves(self):
        self.assertEqual(ag.critique_sentence("Tone", 1, False, "카디건"), "그 방향으로는 더 없어요.")
        self.assertEqual(ag.critique_sentence("Fit", 1, True, "카디건"), "핏만 더 여유 있는 카디건을 찾았어요.")
        self.assertEqual(ag.critique_sentence("Length", -1, True, "셔츠"), "기장만 더 짧은 셔츠를 찾았어요.")

    # ---- ask_question --------------------------------------------------------------------------------------
    def _ask_after(self, pick):
        gateway = AgentGateway([{"situations": [], "tools": []}, pick])
        self.service(gateway)
        self.start("상의")
        before = self.svc.state()["graph"]["ask"]
        self.send({"op": "answer_question", "question_id": before["question_id"], "choice": "skip", "option_ids": [],
                   "switch_to": None})
        self.say("음 글쎄요 아무거나 괜찮아요")
        return self.log("ask")[-1]["decision"], gateway

    def test_ask_question_from_the_agent_is_used_when_still_listed(self):
        def pick(payload):
            second = payload["question_candidates"][1]  # not the rule's first: needs a true signal
            return {"situations": [], "tools": [tool("ask_question", candidate_id=second["id"], mode=second["allowed"][0],
                                                     signals=["split"], prompt="어떤 핏이 편하세요?")]}
        decision, gateway = self._ask_after(pick)
        self.assertEqual(decision["decided_by"], "llm")
        self.assertEqual(decision["shadow"]["decided_by"], "rule")
        self.assertFalse(decision["agree"])
        self.assertEqual(self.svc.state()["graph"]["ask"]["prompt"], "어떤 핏이 편하세요?")
        # Both text turns used their one agent call; the skip keeps the screen, so no mode-choice call either.
        self.assertEqual(gateway.calls, ["agent", "agent"])

    def test_ask_question_without_a_true_signal_falls_back_to_the_rule(self):
        def pick(payload):
            second = payload["question_candidates"][1]
            return {"situations": [], "tools": [tool("ask_question", candidate_id=second["id"], mode=second["allowed"][0],
                                                     signals=["unsure_repeat"], prompt="어떤 핏이 편하세요?")]}
        decision, _ = self._ask_after(pick)
        self.assertEqual(decision["decided_by"], "rule")
        self.assertIn("rejected_llm", decision["reason"])
        self.assertNotEqual(self.svc.state()["graph"]["ask"]["prompt"], "어떤 핏이 편하세요?")

    def test_stale_candidate_after_the_text_changes_the_list(self):
        def answer(payload):
            return {"situations": [], "tools": [
                tool("update_pi", target_id="top", axis="Type", values=["Cardigan"], polarity="prefer", strength="soft",
                     quote="카디건", content="카디건", applies=REQUEST, price=None),
                tool("ask_question", candidate_id="top:Type", mode="photo_chips", signals=["user_mentioned_axis"], prompt="")]}
        gateway = AgentGateway([answer])
        self.service(gateway)
        self.start("카디건")
        payload = gateway.payloads[0]
        if "top:Type" not in {c["id"] for c in payload["question_candidates"]}:
            self.skipTest("Type was not a candidate before the text")
        decision = self.log("ask")[-1]["decision"]
        self.assertEqual(decision["decided_by"], "rule")
        self.assertIn("stale_candidate", decision["reason"])
        self.assertEqual(decision["shadow"]["decided_by"], "rule")

    def test_turn_without_text_uses_the_mode_choice_model_only(self):
        gateway = AgentGateway([{"situations": [], "tools": []}])
        self.service(gateway)
        self.start("상의")
        gateway.calls.clear()
        ask = self.svc.state()["graph"]["ask"]
        if ask is None:
            self.skipTest("no question on the first grid")
        self.send({"op": "answer_question", "question_id": ask["question_id"], "choice": "skip", "option_ids": [],
                   "switch_to": None})
        self.assertNotIn("agent", gateway.calls)
        self.assertLessEqual(gateway.calls.count("choose"), 1)

    # ---- retry and failure ---------------------------------------------------------------------------------
    def test_malformed_answer_is_retried_once_then_succeeds(self):
        good = {"situations": [], "tools": [tool("update_pi", target_id="top", axis="Type", values=["Sweater"],
                                                 polarity="prefer", strength="soft", quote="니트", content="니트",
                                                 applies=REQUEST, price=None)]}
        gateway = AgentGateway([{"tools": "nope"}, good])
        self.service(gateway)
        self.start("니트")
        self.assertEqual(gateway.calls.count("agent"), 2)
        self.assertEqual([e["kind"] for e in self.log("llm_call")], ["agent", "agent_retry"])
        self.assertEqual([h["values"] for h in self.intent()["hard"]], [["Sweater"]])
        self.assertIsNone(self.svc.state()["error"])

    def test_two_malformed_answers_leave_the_turn_pending_with_the_rule(self):
        gateway = AgentGateway([{"tools": []}, {"tools": []}])
        self.service(gateway)
        self.start("니트")
        self.assertEqual(gateway.calls.count("agent"), 2)
        self.assertEqual(self.svc.state()["operation"], "interpretation_pending")
        self.assertFalse(self.log("agent")[-1]["ok"])

    def test_forged_situation_quote_fails_the_answer_as_a_whole(self):
        forged = {"situations": [{"id": "s1", "key": "occasion", "value": "출근", "raw": "출근", "quote": "출근할 때",
                                  "source_ids": ["e001"]}], "tools": []}
        gateway = AgentGateway([forged, forged])
        self.service(gateway)
        self.start("니트 찾아요")
        self.assertEqual(gateway.calls.count("agent"), 2)
        self.assertEqual(self.intent()["situations"], [])

    def test_provider_error_is_not_retried(self):
        from stylemate_memory.errors import StyleMateError
        gateway = AgentGateway([StyleMateError("provider_timeout")])
        self.service(gateway)
        self.start("니트")
        self.assertEqual(gateway.calls.count("agent"), 1)
        call = self.log("llm_call")[-1]
        self.assertEqual((call["ok"], call["error"]), (False, "provider_timeout"))

    def test_fake_gateway_keeps_parse_turn_and_rule_choice(self):
        gateway = FakeModelGateway()
        self.service(gateway)
        self.start("니트")
        self.assertEqual([e["kind"] for e in self.log("llm_call")], ["parse"])
        self.assertTrue(all(e["decision"]["decided_by"] == "rule" for e in self.log("ask")))


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class ChatViewTests(AgentHarness):
    """Phase 3 (ADR 0023): the chat transcript, four published cards and the chip actions."""

    ui = "chat"

    def named(self):
        return {"situations": [], "tools": [tool("update_pi", target_id="top", axis="Type", values=["Sweater"], polarity="prefer",
                                                 strength="soft", quote="니트", content="니트를 찾는다.", applies=REQUEST, price=None)]}

    def test_transcript_four_cards_and_released_value(self):
        self.service(AgentGateway([self.named()]))
        self.start("니트 찾아요")
        graph = self.svc.state()["graph"]
        self.assertEqual(graph["ui"], "chat")
        self.assertEqual(len(self.svc.state()["cards"]), 4)  # the server publishes what the chat shows
        self.assertEqual(graph["chat"][0], {"id": graph["chat"][0]["id"], "role": "user", "text": "니트 찾아요", "answer": None,
                                            "all_bad": False, "rewind": False})
        cards = next(e for e in graph["chat"] if e.get("cards"))
        self.assertEqual(len(cards["cards"]), 4)
        self.assertTrue(all(c["image_url"] and c["title"] for c in cards["cards"]))
        said = graph["said"]
        self.assertEqual([(s["feature"], s["values_ko"]) for s in said][0][0], "Type")
        self.send({"op": "adjust_intent", "action": "said_remove", "key": said[0]["key"], "feature": None})
        self.assertEqual(self.intent()["hard"], [])
        self.assertEqual(self.svc.state()["graph"]["said"], [])

    def impression(self):
        return {"situations": [], "tools": [
            tool("add_impression", target_id="top", quote="깔끔한", content="깔끔한 옷을 원한다.",
                 fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                 hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft", applies=REQUEST)]}

    def test_answered_question_stays_in_the_thread(self):
        self.service(AgentGateway([self.impression()]))
        self.start("깔끔한 상의")
        ask = self.svc.state()["graph"]["ask"]  # a question about the user's own word (reactive)
        self.send({"op": "answer_question", "question_id": ask["question_id"], "choice": "skip", "option_ids": [], "switch_to": None})
        chat = self.svc.state()["graph"]["chat"]
        entry = next(e for e in chat if e.get("question_id") == ask["question_id"])
        self.assertEqual(entry["answer"]["choice"], "skip")
        # The answer comes right after its question, and the cards that waited under it come after the answer.
        user = max(i for i, e in enumerate(chat) if e["role"] == "user")
        self.assertEqual(chat[user]["answer"], "건너뛸게요")
        self.assertGreater(user, chat.index(entry))
        live = next(i for i, e in enumerate(chat) if e.get("set_id") == self.svc.state()["graph"]["set_id"])
        self.assertGreater(live, user)
        self.assertFalse(chat[live]["hidden_by_ask"])

    def grid(self, **kw):
        s = self.svc.state()
        snapshot = self.svc.inspect_request(s["request"]["id"])["snapshot"]
        active = next(r for r in snapshot["rounds"] if r["status"] == "active")
        return {"op": "grid_feedback", "round_id": active["id"], "candidate_set_id": s["graph"]["set_id"],
                "selections": [], "dislikes": [], "similar": None, "all_bad": False, "text": None, "question_id": None} | kw

    def test_picks_in_chat_ask_no_reason_question_and_cards_say_why(self):
        gateway = AgentGateway([self.named()])
        self.service(gateway)
        self.start("니트 찾아요")
        cards = self.svc.state()["graph"]["chat"][-1]["cards"]
        knits = [c for c in cards if c["facts"].get("Type") == ["Sweater"]]
        self.assertTrue(knits and all(c["why"] == "말씀하신 스웨터·니트" for c in knits))  # tied to the user's words
        card = self.svc.state()["cards"][0]
        calls = len(gateway.calls)
        self.send(self.grid(selections=[{"target_id": "top", "candidate_id": card["candidate_id"], "part_ref": None}]))
        graph = self.svc.state()["graph"]
        self.assertIsNone(graph["reason_prompt"])  # no "어떤 점이 좋았어요?" (and no model call for it)
        self.assertNotIn("other", gateway.calls[calls:])  # the F4 clarify call is gone (a question-mode choice may run)
        self.assertFalse(any(e.get("kind") == "reason" for e in graph["chat"]))

    def test_a_question_is_always_followed_by_a_recommendation_screen(self):
        from stylemate_memory.graph import questions as q
        intent = {"turn": 5, "asked": [{"target_id": "top", "axis": "Style", "turn": 4, "kind": "reactive", "term": "깔끔한"}]}
        self.assertTrue(q.just_asked(intent))  # reactive questions too
        self.assertFalse(q.just_asked(intent | {"turn": 6}))
        self.service(AgentGateway([self.impression(), ChatViewTests.impression(self)]))
        self.start("깔끔한 상의")
        ask = self.svc.state()["graph"]["ask"]
        self.send({"op": "answer_question", "question_id": ask["question_id"], "choice": "options",
                   "option_ids": [ask["options"][0]["id"]], "switch_to": None})
        graph = self.svc.state()["graph"]
        self.assertIsNone(graph["ask"])  # the answer brings cards, not the next question
        self.assertEqual(graph["chat"][-1]["set_id"], graph["set_id"])
        self.say("깔끔한 느낌이면 좋겠어요")  # the same word again: its reading is not asked twice
        self.say("더 보여 줘")
        terms = [a for a in self.intent()["asked"] if a.get("term")]
        self.assertEqual(len(terms), 1)

    def test_the_tray_compares_the_latest_picks_or_the_one_to_decide(self):
        from stylemate_memory.graph import grid
        products = [{"product_id": f"p{i}", "target_id": "top", "image_id": f"i{i}", "facts": {}} for i in range(6)]
        intent = {"shortlist": [{"product_id": f"p{i}", "target_id": "top"} for i in range(6)]}
        self.assertEqual([c["product_id"] for c in grid.shortlist_grid(products, intent)["cards"]], ["p2", "p3", "p4", "p5"])
        cards = grid.shortlist_grid(products, intent | {"compare_focus": "p0"})["cards"]
        self.assertIn("p0", [c["product_id"] for c in cards])
        self.assertEqual(len(cards), 4)

    def test_similar_card_brings_its_look_alikes(self):
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.start("출근할 때 입을 옷이에요")
        card = self.svc.state()["cards"][1]
        self.send(self.grid(similar=[card["candidate_id"]]))  # "담지 않고 비슷한 옷 보기" with one card checked
        graph = self.svc.state()["graph"]
        user = graph["chat"][-2]
        self.assertEqual([s["product_id"] for s in user["similar"]], [card["product_id"]])
        self.assertTrue(user["similar"][0]["image_url"])
        self.assertEqual(graph["shortlist"], [])  # not put in the tray, not learned as a pick
        self.assertEqual(user["picks"] if "picks" in user else [], [])
        self.assertIn("비슷한 옷", graph["chat"][-1]["notices"][0]["text"])
        self.assertIsNone(graph["ask"])
        anchor = top(int(card["product_id"][1:]))["raw_metadata"]
        shown = [top(int(c["product_id"][1:]))["raw_metadata"] for c in self.svc.state()["cards"]]
        # the strong anchor ranks the whole screen: every new card shares at least two of the anchor's values
        axes = ("type", "fit", "tone", "color", "style")
        self.assertTrue(all(sum(m[a] == anchor[a] for a in axes) >= 2 for m in shown), (anchor, shown))

    def test_every_chat_question_takes_several_answers(self):
        from stylemate_memory.graph import questions as q
        from stylemate_memory.graph import intent as it
        pool = [{"product_id": f"p{i}", "target_id": "top", "image_id": f"i{i}", "image_version": 1,
                 "facts": {"Fit": [v], "Style": [s]}} for i, (v, s) in enumerate([("Slim", "Minimal"), ("Regular", "Formal"),
                                                                                 ("Oversized", "Casual")])]
        photo = q.MODES["photo_chips"]["build"]({"kind": "gap", "axis": "Fit", "target_id": "top",
                                                 "values": ["Slim", "Regular", "Oversized"]}, pool, {"Fit": "핏"})
        term = q.MODES["explain_images"]["build"]({"trigger": "ambiguous_term", "axis": "Style", "term": "깔끔한",
                                                   "values": ["Minimal", "Formal"]}, pool, {"Style": "스타일"})
        self.assertTrue(photo["multi"] and term["multi"])
        # 기준 상품 조정: several axes at once, never two steps on one axis
        question = {"question_id": "q1", "mode": "relative_adjust", "multi": True, "allow": ["skip"], "strengths": [],
                    "switch_to": [], "options": [{"id": "o0", "axis": "Fit", "label": "조금 더 여유롭게"},
                                                 {"id": "o1", "axis": "Fit", "label": "훨씬 여유롭게"},
                                                 {"id": "o2", "axis": "Tone", "label": "조금 더 밝게"}]}
        answer = {"question_id": "q1", "choice": "options", "switch_to": None}
        self.assertTrue(q.valid_answer(question, answer | {"option_ids": ["o0", "o2"]}))
        self.assertFalse(q.valid_answer(question, answer | {"option_ids": ["o0", "o1"]}))
        # photo chips are a looser answer: one or two picks are each liked (L3), never a filter
        built = photo | {"question_id": "q2", "mode": "photo_chips", "kind": "gap", "target_id": "top", "axis": "Fit",
                         "switch_to": []}
        one = it.new_intent("r", [{"target_id": "top", "garment_type": "Top"}])
        q.interpret(one, built, {"question_id": "q2", "choice": "options", "option_ids": ["o0"], "switch_to": None}, "request")
        self.assertEqual((one["pinned"], len(one["confirmed"])), ([], 1))
        two = it.new_intent("r", [{"target_id": "top", "garment_type": "Top"}])
        q.interpret(two, built, {"question_id": "q2", "choice": "options", "option_ids": ["o0", "o1"], "switch_to": None}, "request")
        self.assertEqual((two["pinned"], len(two["confirmed"])), ([], 2))

    def test_several_checked_cards_as_the_similar_anchor(self):
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.start("출근할 때 입을 옷이에요")
        cards = self.svc.state()["cards"][:2]
        scores = dict(self.intent()["scores"])
        self.send(self.grid(similar=[c["candidate_id"] for c in cards]))
        graph = self.svc.state()["graph"]
        self.assertEqual([s["product_id"] for s in graph["chat"][-2]["similar"]], [c["product_id"] for c in cards])
        self.assertEqual(self.intent()["scores"], scores)  # anchors teach nothing about the values
        self.assertTrue(all(c["why"] for c in graph["chat"][-1]["cards"]))
        self.send(self.grid(similar=[cards[0]["candidate_id"]] * 2), ok=False)  # duplicates are refused
        self.send(self.grid(similar=["nope"]), ok=False)

    def test_colour_chips_take_several_answers(self):
        from stylemate_memory.graph import questions as q
        built = q.MODES["text_options"]["build"]({"kind": "gap", "axis": "Color", "target_id": "top", "values": ["Navy", "Beige", "Black"]},
                                                 [], {"Color": "색상"})
        self.assertTrue(built["multi"])
        fit = q.MODES["text_options"]["build"]({"kind": "gap", "axis": "Fit", "target_id": "top", "values": ["Slim", "Regular"]},
                                               [], {"Fit": "핏"})
        self.assertTrue(fit["multi"])  # chat (2026-12-01): every chip question is multi, ordinal axes too
        question = built | {"question_id": "q1", "mode": "text_options", "kind": "gap", "target_id": "top", "axis": "Color",
                            "switch_to": []}
        from stylemate_memory.graph import intent as it
        intent = it.new_intent("r", [{"target_id": "top", "garment_type": "Top"}])
        answer = {"question_id": "q1", "choice": "options", "option_ids": ["o0", "o1"], "switch_to": None}
        self.assertTrue(q.valid_answer(question, answer))
        q.interpret(intent, question, answer, "request")
        self.assertEqual(intent["pinned"], [])  # two colours are both fine: no AND filter
        self.assertEqual(len(intent["confirmed"]), 2)
        one = it.new_intent("r", [{"target_id": "top", "garment_type": "Top"}])
        q.interpret(one, question, answer | {"option_ids": ["o0"]}, "request")
        self.assertEqual(len(one["pinned"]), 1)  # one named colour is still fixed

    def test_hypothesis_chip_confirm_and_drop(self):
        self.service(AgentGateway([{"situations": [], "tools": [
            tool("add_impression", target_id="top", quote="깔끔한", content="깔끔한 옷을 원한다.",
                 fea=[{"category": "Expressive", "subcategory": "Role", "tag": "Working professional"}],
                 hypotheses=[{"axis": "Style", "values": ["Minimal", "Casual"]}], strength="soft", applies=REQUEST)]}]))
        self.start("깔끔한 상의")
        items = self.svc.state()["graph"]["hypotheses"][0]["items"]
        self.send({"op": "adjust_intent", "action": "confirm", "key": items[0]["key"], "feature": None})
        self.assertIn(items[0]["key"], self.intent()["confirmed"])
        self.send({"op": "adjust_intent", "action": "hyp_drop", "key": items[1]["key"], "feature": None})
        self.assertEqual(self.intent()["hypotheses"][0]["values"], ["Minimal"])
        self.assertNotIn(items[1]["key"], self.intent()["excluded"])  # dropped from the reading only (L0), not excluded

    def test_panel_moves_wait_for_the_search_button(self):
        self.service(AgentGateway([self.named()]))
        self.start("니트 찾아요")
        graph = self.svc.state()["graph"]
        said = graph["said"][0]
        # 2026-12-01: naming a Type is a strong preference, not a filter (only must/never wording is 꼭)
        self.assertFalse(said["hard"])
        self.assertEqual(self.intent()["hard"], [])
        self.assertEqual(self.intent()["soft"][0]["weight"], 2.0)
        self.send({"op": "adjust_intent", "action": "said_hard", "key": said["key"], "feature": None})
        graph2 = self.svc.state()["graph"]
        self.assertTrue(graph2["said"][0]["hard"])  # moved to 꼭: now a filter
        self.assertEqual([h["feature"] for h in self.intent()["hard"]], ["Type"])
        self.assertEqual(graph2["set_id"], graph["set_id"])  # the cards wait for [바뀐 조건으로 보기]
        self.assertTrue(graph2["panel_dirty"])
        self.send({"op": "adjust_intent", "action": "said_soft", "key": said["key"], "feature": None})
        self.assertEqual(self.intent()["hard"], [])
        self.send({"op": "explore"})  # "바뀐 조건으로 보기"
        graph3 = self.svc.state()["graph"]
        self.assertNotEqual(graph3["set_id"], graph["set_id"])
        self.assertFalse(graph3["panel_dirty"])

    def test_rewind_drops_what_came_after_and_shows_that_screen_again(self):
        self.service(AgentGateway([self.named(), {"situations": [], "tools": []}, {"situations": [], "tools": []}]))
        self.start("니트 찾아요")
        before = self.svc.state()["graph"]
        products = sorted(c["product_id"] for c in before["chat"][-1]["cards"]) if before["chat"][-1].get("cards") else None
        self.say("조금 더 밝게")
        bubble = next(e for e in reversed(self.svc.state()["graph"]["chat"]) if e["role"] == "user")
        self.assertTrue(bubble["rewind"])
        self.assertFalse(self.svc.state()["graph"]["chat"][0]["rewind"])  # the occasion that started the request
        self.say("그냥 보여 줘")
        turn = self.intent()["turn"]
        self.send({"op": "adjust_intent", "action": "rewind", "key": bubble["id"], "feature": None})
        after = self.svc.state()["graph"]
        self.assertEqual([e["id"] for e in after["chat"]], [e["id"] for e in before["chat"]])  # later bubbles are gone
        self.assertNotEqual(after["set_id"], before["set_id"])  # the same screen, published again as the current set
        live = next(e for e in after["chat"] if e.get("set_id") == after["set_id"])
        if products:
            self.assertEqual(sorted(c["product_id"] for c in live["cards"]), products)
        self.assertEqual(self.intent()["turn"], turn + 1)  # round numbers keep growing
        self.assertTrue(any(e.get("event") == "rewind" for e in self.intent()["question_log"]))
        self.say("조금 더 어둡게")  # and the conversation goes on from there
        self.assertEqual(self.svc.state()["graph"]["chat"][len(before["chat"])]["text"], "조금 더 어둡게")

    def test_each_chat_stands_alone_without_long_term_memory(self):
        self.service(AgentGateway([self.named(), {"situations": [], "tools": []}]))
        remembered = [{"memory_id": "m1", "content": "네이비를 좋아한다.", "conditions": {}, "garment_type": "Top",
                       "polarity": "prefer", "bindings": [{"feature": "Color", "values": ["Navy"], "polarity": "prefer"}],
                       "created_at": "2026-11-01T00:00:00Z"}]
        self.svc._graph_bridge.long_term_memories = lambda request_id: remembered  # a saved taste exists
        self.start("니트 찾아요")
        intent = self.intent()
        self.assertEqual((intent["lt_memories"], intent["priors"], intent["memory_chips"]), ([], [], []))
        self.assertFalse(any(c["slot"] == "novel" for c in intent["last_grid"]["cards"]))
        self.say("평소랑 다르게 볼래요")
        self.assertNotEqual(self.intent().get("novelty_prompt"), "ask")
        self.send({"op": "end_request"})  # [마치기]: closes, saves nothing
        state = self.svc.state()
        self.assertNotEqual(state["request"]["status"], "open")
        self.assertFalse([m for m in state["memories"] if m["scope"] == "long_term"])

    def test_no_comparison_offer_in_chat(self):
        from stylemate_memory.graph import questions as q
        self.assertTrue(q._chat())
        intent = {"shortlist": [{"product_id": "a"}, {"product_id": "b"}], "turn": 9}
        self.assertTrue(q.enough(intent, []))  # the rule would offer it; the chat screen leaves the shortlist to the user

    def test_more_browsing_after_the_compare_offer_brings_new_cards(self):
        from stylemate_memory.graph import questions as q
        compare = {"question_id": "q1", "mode": "propose_compare", "kind": "flow", "target_id": "top", "axis": None,
                   "options": [{"id": "compare", "label": "c", "value": "compare"}, {"id": "continue", "label": "d", "value": "continue"}]}
        intent = {"scores": {}, "pinned": [], "excluded": [], "turn": 3, "question_log": []}
        answer = {"question_id": "q1", "choice": "options", "option_ids": ["continue"], "switch_to": None}
        self.assertEqual(q.interpret(intent, compare, answer, "request"), ["continue"])  # chat: not a "hold"


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class ChatPacingTests(AgentHarness):
    """2026-11-30: questions only when needed, one at a time, never as a run of proactive questions."""

    ui = "chat"

    def test_first_screen_recommends_before_any_proactive_question(self):
        self.service(AgentGateway([{"situations": [], "tools": []}]))
        self.start("출근할 때 입을 옷이에요")
        graph = self.svc.state()["graph"]
        self.assertIsNone(graph["ask"])
        self.assertEqual(len(self.svc.state()["cards"]), 4)

    def test_reactive_question_from_the_users_words_still_comes_first(self):
        self.service(AgentGateway([ChatViewTests.impression(self)]))
        self.start("깔끔한 상의")
        self.assertEqual(self.svc.state()["graph"]["ask"]["mode"], "explain_images")

    def test_no_two_proactive_questions_in_a_row(self):
        from stylemate_memory.graph import questions as q
        intent = {"turn": 3, "asked": [{"target_id": "t", "axis": "Fit", "turn": 3, "kind": "gap"}]}
        self.assertFalse(q.proactive_open(intent))   # the very next screen recommends
        intent["turn"] = 4
        self.assertFalse(q.proactive_open(intent))   # one recommendation screen in between
        intent["turn"] = 5
        self.assertTrue(q.proactive_open(intent))
        self.assertFalse(q.proactive_open({"turn": 1, "asked": []}))  # first screen after the occasion

    def test_low_scoring_axes_are_not_asked(self):
        from stylemate_memory.graph import intent as it, questions as q
        intent = it.new_intent("r", [{"target_id": "t", "garment_type": "Top"}])
        intent["turn"] = 5
        pool = [{"product_id": f"p{i}", "target_id": "t", "facts": {"Pattern": ["Solid" if i else "Stripe"]}} for i in range(20)]
        listed = q.candidates(intent, {"t": pool}, {"t": []}, pool)
        self.assertEqual([c for c in listed if c["kind"] == "gap"], [])  # an axis almost everyone shares does not split


class ConvertTests(unittest.TestCase):
    def payload(self):
        from stylemate_memory.graph.agent import build_agent_payload
        sources = [{"source_id": "e001", "kind": "user_text", "content": "네이비 셔츠, 큰 로고는 싫어요",
                    "selector": {"garment_type": None, "slot_id": None}}]
        return build_agent_payload(sources, [{"target_id": "top", "garment_type": "Top"}], load_registry("lumi-pi-v5.1"),
                                   [], None, [{"id": "top:Fit", "kind": "gap", "axis": "Fit", "trigger": None, "term": None,
                                               "allowed": ["photo_chips"]}], {"split": True},
                                   [{"product_id": "p1", "target_id": "top", "facts": {"Tone": ["Dark"]}}])

    def test_whole_answer_shape_and_forbidden_keys_fail(self):
        payload, registry = self.payload()
        for bad in ({"tools": []}, {"situations": [], "tools": [], "x": 1}, {"situations": [], "tools": [], "confirmed": True},
                    {"situations": [], "tools": {}}, []):
            with self.assertRaises(Exception):
                ag.convert(bad, payload, registry)

    def test_each_tool_is_checked_on_its_own(self):
        payload, registry = self.payload()
        out = ag.convert({"situations": [], "tools": [
            tool("update_pi", target_id="top", axis="Color", values=["Navy"], polarity="prefer", strength="soft",
                 quote="네이비", content="네이비", applies=REQUEST, price=None),
            tool("update_pi", target_id="nope", axis="Color", values=["Navy"], polarity="prefer", strength="soft",
                 quote="네이비", content="네이비", applies=REQUEST, price=None),
            tool("add_visual_condition", target_id=None, target="큰 로고", direction="absent", strength="must", quote="큰 로고"),
            tool("ask_question", candidate_id="top:Color", mode="text_options", signals=[], prompt=""),
            tool("ask_question", candidate_id="top:Fit", mode="photo_chips", signals=[], prompt=""),
            tool("ask_question", candidate_id="top:Fit", mode="photo_chips", signals=[], prompt=""),
            tool("critique", base_product_id="p1", axis="Color", direction="up", step="small", quote="셔츠"),
            tool("critique", base_product_id="p1", axis="Tone", direction="up", step="small", quote="셔츠"),
            {"name": "save_memory", "args": {}}]}, payload, registry)
        self.assertEqual(out["accepted"], ["update_pi", "add_visual_condition", "ask_question", "critique"])
        self.assertEqual(sorted(r["reason"] for r in out["rejected"]),
                         sorted(["unknown_target", "not_in_candidates", "second_question", "not_ordinal", "tool_shape"]))
        self.assertEqual(out["parse"]["wishes"][0]["source_ids"], ["e001"])
        self.assertEqual(out["critiques"][0]["step"], "step_small")

    def test_request_scope_with_stray_situation_ids_is_repaired(self):
        payload, registry = self.payload()
        out = ag.convert({"situations": [], "tools": [{"name": "update_pi", "id": "call-1", "args": dict(
            target_id="top", axis="Color", values=["Navy"], polarity="prefer", strength="soft", quote="네이비", content="네이비",
            applies={"mode": "request", "situation_ids": ["s1"]}, price=None)}]}, payload, registry)
        self.assertEqual(out["accepted"], ["update_pi"])  # an extra wrapper key does not drop the call
        self.assertEqual(out["parse"]["wishes"][0]["applies"], {"mode": "request", "situation_ids": []})

    def test_schema_lists_every_tool(self):
        schema = ag.agent_schema()
        names = [item["properties"]["name"]["enum"][0] for item in schema["properties"]["tools"]["items"]["anyOf"]]
        self.assertEqual(names, list(ag.TOOL_NAMES))


if __name__ == "__main__":
    unittest.main()
