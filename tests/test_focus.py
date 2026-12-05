"""P01 fix ②: a named garment kind switches the browsing focus, is mixed in, or only describes what goes with it."""
import unittest

from stylemate_memory.graph import preferences as prefs, structured
from tests.test_agent import tool
from tests.test_structured import StructuredHarness, named, turn


def focus(term, types, role, quote=None):
    return tool("focus_item", target_id="top", term=term, role=role, types=types, quote=quote or term)


class SwitchFocusStateTests(unittest.TestCase):
    def setUp(self):
        self.s = prefs.new_state()
        prefs.say(self.s, target_id="b", axis="Type", values=["Trousers"], quote="검정 슬랙스")
        self.color = prefs.say(self.s, target_id="b", axis="Color", values=["Black"], quote="검정")
        self.fit = prefs.say(self.s, target_id="b", axis="Fit", values=["Slim"], quote="슬림하게")
        self.pick = prefs.suppose(self.s, target_id="b", axis="Texture", values=["Smooth"], source="common_pi")

    def test_switch_pauses_the_earlier_kind_and_keeps_request_conditions(self):
        out = prefs.switch_focus(self.s, target_id="b", types=["Jeans"], quote="청바지도")
        self.assertEqual(prefs.focus_types(self.s, "b"), ["Jeans"])
        self.assertEqual(prefs.find(self.s, out["type_id"])[0], "required_constraints")
        self.assertEqual(prefs.find(self.s, self.color)[1]["status"], "active")
        self.assertEqual(prefs.find(self.s, self.fit)[1]["status"], "paused")
        self.assertEqual(prefs.find(self.s, self.pick)[1]["status"], "paused")
        self.assertEqual(prefs.validate(self.s), [])
        back = prefs.switch_focus(self.s, target_id="b", types=["Trousers"], quote="다시 슬랙스")
        self.assertIn(self.fit, back["restored"])
        self.assertEqual(prefs.find(self.s, self.fit)[1]["status"], "active")
        self.assertEqual(prefs.focus_types(self.s, "b"), ["Trousers"])

    def test_mix_adds_the_kind_without_pausing(self):
        out = prefs.switch_focus(self.s, target_id="b", types=["Jeans"], quote="둘 다", mix=True)
        self.assertEqual(out["to"], ["Jeans", "Trousers"])
        self.assertEqual(out["paused"], [])
        self.assertEqual(prefs.find(self.s, self.fit)[1]["status"], "active")

    def test_same_kind_is_no_change(self):
        out = prefs.switch_focus(self.s, target_id="b", types=["Trousers"], quote="슬랙스")
        self.assertIsNone(out["type_id"])


class FocusFlowTests(StructuredHarness):
    def test_switch_shows_only_the_new_kind_and_pauses_fit(self):
        self.begin("슬림한 베이지 가디건 보여줘", turn(focus("가디건", ["Cardigan"], "switch"), named("Fit", ["Slim"], "슬림"),
                                       named("Color", ["Beige"], "베이지")),
                   # the model also piles up Type through update_pi: code drops it in favour of focus_item
                   turn(focus("니트", ["Sweater"], "switch", "니트도"), named("Type", ["Sweater", "Cardigan"], "니트도")),
                   turn(focus("가디건", ["Cardigan"], "switch", "다시 가디건")))
        self.clear_question()
        self.say("니트도 볼래요")
        self.clear_question()
        state = self.state()
        self.assertEqual(prefs.focus_types(state, "top"), ["Sweater"])
        fit = next(i for b in ("confirmed_preferences", "required_constraints") for i in state[b] if i.get("axis") == "Fit")
        self.assertEqual(fit["status"], "paused")
        self.assertTrue(any(i.get("axis") == "Color" for i in self.active("confirmed_preferences")))
        cards = self.intent()["last_grid"]["cards"]
        self.assertTrue(cards)
        self.assertTrue(all(c["facts"].get("Type") == ["Sweater"] for c in cards))
        texts = [n["text"] for n in self.intent()["chat"][-1].get("notices", [])]
        self.assertTrue(any("잠시 빼 두었어요" in t for t in texts), texts)
        self.clear_question()
        self.say("다시 가디건 볼게요")
        self.assertEqual(fit["status"], "paused")  # the copy above is stale; read the state again
        fit = next(i for b in ("confirmed_preferences", "required_constraints") for i in self.state()[b]
                   if i.get("axis") == "Fit")
        self.assertEqual(fit["status"], "active")
        self.assertTrue(all(c["facts"].get("Type") == ["Cardigan"] for c in self.intent()["last_grid"]["cards"]))

    def test_reference_wording_does_not_switch(self):
        self.begin("가디건 보여줘", turn(focus("가디건", ["Cardigan"], "switch")),
                   turn(focus("니트", ["Sweater"], "switch", "니트랑 입을")))
        self.clear_question()
        self.say("니트랑 입을 가디건이면 좋겠어요")
        self.assertEqual(prefs.focus_types(self.state(), "top"), ["Cardigan"])
        events = [e["event"] for e in self.intent().get("question_log", []) if isinstance(e, dict)]
        self.assertIn("focus_reference", events)


if __name__ == "__main__":
    unittest.main()
