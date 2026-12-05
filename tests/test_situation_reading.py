"""P01 fix ③: the situation is read at run time into checked PI readings below every user condition."""
import unittest

from stylemate_memory.graph import preferences as prefs, situation_reading as sr
from tests.test_structured import StructuredHarness, StudyGateway, named, turn

PERMITTED = {"Style": ["Formal", "Minimal", "Casual", "Sporty"], "Tone": ["Dark", "Medium", "Light"]}


class ValidateTests(unittest.TestCase):
    def test_only_allowed_values_and_no_value_in_both_lists(self):
        reading, dropped = sr.validate({"want": {"Style": ["Formal", "Grunge"], "Tone": ["Dark"], "Neckline": ["V"]},
                                        "avoid": {"Style": ["Sporty", "Formal"]}, "scene": "a job interview"}, PERMITTED)
        self.assertEqual(reading["want"], {"Tone": ["Dark"]})
        self.assertEqual(reading["avoid"], {"Style": ["Sporty"]})
        reasons = sorted(d["reason"] for d in dropped)
        self.assertEqual(reasons, ["axis_not_allowed", "value_not_allowed", "want_and_avoid"])

    def test_image_query_is_rebuilt_from_values_in_effect(self):
        self.assertEqual(sr.image_query("a job interview", {"Style": ["Formal"]}, {}),
                         "an outfit for a job interview with formal style")
        self.assertNotIn("formal", sr.image_query("a job interview", {"Tone": ["Dark"]}, {}))

    def test_user_condition_and_deletion_win(self):
        intent = {"turn": 1, "situations": [{"key": "occasion", "value": "면접", "raw": "면접"}],
                  "targets": [{"target_id": "b", "garment_type": "Bottom"}]}
        state = prefs.ensure(intent)
        prefs.say(state, target_id="b", axis="Style", values=["Casual"], quote="캐주얼하게")
        new = sr.apply(intent, "b", {"want": {"Style": ["Formal"], "Tone": ["Dark"]}, "avoid": {}}, "situation:x")
        self.assertEqual([prefs.find(state, h)[1]["axis"] for h in new], ["Tone"])  # Style is the user's
        hid = new[0]
        prefs.reject(state, hid, quote="패널에서 삭제", evidence=["panel:" + hid], deleted=True)
        sr.retire(intent)
        self.assertEqual(sr.apply(intent, "b", {"want": {"Tone": ["Dark"]}, "avoid": {}}, "situation:y"), [])
        self.assertEqual(sr.active_values(state, "b"), {"want": {}, "avoid": {}})


class SituationGateway(StudyGateway):
    reading = {"want": {"Style": ["Minimal"], "Tone": ["Dark"]}, "avoid": {"Style": ["Casual"]}, "scene": "a job interview"}

    def complete(self, instructions, payload, schema):
        if instructions == sr.INSTRUCTIONS:
            self.situation_calls = getattr(self, "situation_calls", 0) + 1
            return dict(self.reading)
        return super().complete(instructions, payload, schema)


class SituationFlowTests(StructuredHarness):
    def begin_with(self, *answers):
        self.service(SituationGateway(list(answers)))
        self.svc._graph.vision = self.make_vision()
        return self.send({"op": "start_request", "mode": "shopping", "timezone": "Asia/Seoul", "condition": self.condition,
                          "targets": [{"target_id": "top", "garment_type": "Top"}], "text": "면접에 입을 상의",
                          "gender": "women", "situation": None})

    def interview(self):
        return {"situations": [{"id": "s1", "key": "occasion", "value": "면접", "raw": "면접", "quote": "면접",
                                "source_ids": ["u1"]}], "tools": []}

    def test_reading_is_stored_as_system_readings_and_logged(self):
        def first(payload):
            answer = self.interview()
            answer["situations"][0]["source_ids"] = [s["source_id"] for s in payload["sources"] if s["kind"] == "user_text"]
            return answer
        self.begin_with(first, turn(named("Style", ["Casual"], "캐주얼")))
        hyps = [h for h in self.active("hypotheses") if h.get("source") == "situation"]
        self.assertEqual(sorted((h["axis"], h["values"][0], h["polarity"]) for h in hyps),
                         [("Style", "Casual", "avoid"), ("Style", "Minimal", "prefer"), ("Tone", "Dark", "prefer")])
        self.assertTrue(all(h["origin"] == "system" for h in hyps))
        self.assertEqual(self.svc._graph.bridge.s.gateway.situation_calls, 1)
        log = [e for e in self.intent()["question_log"] if e.get("event") == "situation_reading"]
        self.assertEqual(log[-1]["prompt_version"], sr.PROMPT_VERSION)
        # the user's own words on Style win over the situation reading; no second reading for the same situation
        self.clear_question()
        self.say("캐주얼하게 볼래요")
        self.assertEqual(self.svc._graph.bridge.s.gateway.situation_calls, 1)
        styles = [h for h in self.active("hypotheses") if h.get("source") == "situation" and h["axis"] == "Style"]
        self.assertEqual(styles, [])


if __name__ == "__main__":
    unittest.main()
