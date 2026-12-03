"""ADR 0030 evidence-based preference state: the transition table of docs/specs/study-systems.md."""
import json
import unittest

from stylemate_memory.graph import preferences as prefs


def ids(state, bucket, status="active"):
    return [i["id"] for i in state[bucket] if i["status"] == status]


class PreferenceStateTests(unittest.TestCase):
    def setUp(self):
        self.s = prefs.new_state()
        self.scope = {"occasion": "소개팅"}

    def test_new_state_is_plain_json_with_five_buckets(self):
        self.assertEqual(json.loads(json.dumps(self.s)), self.s)
        self.assertEqual(tuple(k for k in self.s if k in prefs.BUCKETS), prefs.BUCKETS)
        self.assertEqual(prefs.validate(self.s), [])

    def test_older_checkpoint_starts_an_empty_state(self):
        intent = {"preferences": {"version": "old", "scores": {"x": 1}}}
        self.assertEqual(prefs.ensure(intent), prefs.new_state())
        intent = {}
        state = prefs.ensure(intent)
        self.assertIs(prefs.ensure(intent), state)

    def test_naming_a_value_is_a_confirmed_preference_not_required(self):
        pid = prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지 니트", evidence=["in-1"])
        self.assertEqual(ids(self.s, "confirmed_preferences"), [pid])
        self.assertEqual(self.s["required_constraints"], [])
        rid = prefs.say(self.s, target_id="t", axis="Detail", values=["Buttons"], polarity="avoid",
                        quote="단추는 절대 없었으면", required=True)
        self.assertEqual(ids(self.s, "required_constraints"), [rid])
        self.assertEqual(prefs.validate(self.s), [])

    def test_a_user_item_needs_words_or_an_answer_reference(self):
        with self.assertRaises(prefs.StateError):
            prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="  ")
        prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="", evidence=["obs-9"])

    def test_a_feeling_keeps_its_words_without_any_pi_match(self):
        fid = prefs.say_feeling(self.s, target_id="t", text="뭔가 더 부드러운 느낌", quote="뭔가 더 부드러운 느낌")
        item = prefs.find(self.s, fid)[1]
        self.assertEqual((item["kind"], item["text"], item.get("axis")), ("feeling", "뭔가 더 부드러운 느낌", None))
        hid = prefs.suppose(self.s, target_id="t", axis="Texture", values=["Soft"], source="text", fea_ref=fid)
        self.assertEqual(prefs.find(self.s, hid)[0], "hypotheses")
        self.assertEqual(prefs.find(self.s, fid)[1]["status"], "active")  # the words stay after the reading

    def test_a_hypothesis_never_fills_a_settled_axis_or_repeats(self):
        prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="여유 있는 핏")
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Fit", values=["Regular"], source="text"))
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="common_pi")
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="common_pi"))
        self.assertEqual(ids(self.s, "hypotheses"), [hid])

    def test_saying_the_axis_replaces_the_systems_reading(self):
        hid = prefs.suppose(self.s, target_id="t", axis="Fit", values=["Regular"], source="text")
        pid = prefs.say(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="여유 있는 핏이 좋아")
        hyp = prefs.find(self.s, hid)[1]
        self.assertEqual((hyp["status"], hyp["replaced_by"]), ("superseded", pid))

    def test_observations_never_become_preferences(self):
        prefs.observe(self.s, "selection", target_id="t", product_ids=["A", "B"], shown_ids=["A", "B", "C", "D"])
        for _ in range(5):
            prefs.observe(self.s, "exposure", target_id="t", product_ids=["C"])
        prefs.observe(self.s, "dislike", target_id="t", product_ids=["D"], quote="별로")
        self.assertEqual(self.s["confirmed_preferences"] + self.s["required_constraints"] + self.s["hypotheses"], [])
        self.assertEqual(self.s["rejected_interpretations"], [])

    def test_confirm_moves_only_that_axis(self):
        h1 = prefs.suppose(self.s, target_id="t", axis="Fit", values=["Relaxed"], source="common_pi")
        h2 = prefs.suppose(self.s, target_id="t", axis="Color", values=["Beige"], source="common_pi")
        pid = prefs.confirm(self.s, h1, quote="핏이 좋아서 골랐어", evidence=["in-3"])
        self.assertEqual(prefs.find(self.s, pid)[1]["evidence_refs"], ["in-3", h1])
        self.assertEqual(prefs.find(self.s, h2)[1]["status"], "active")
        with self.assertRaises(prefs.StateError):
            prefs.confirm(self.s, h1, quote="again")

    def test_rejecting_a_link_blocks_only_that_link(self):
        fid = prefs.say_feeling(self.s, target_id="t", text="단정한", quote="단정한")
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="text", fea_ref=fid)
        prefs.reject(self.s, hid, quote="정장 같은 느낌이란 뜻은 아니야")
        self.assertEqual(prefs.find(self.s, hid)[1]["status"], "rejected")
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="text", fea_ref=fid))
        # the value itself is not disliked everywhere: another reading (or the user) may still use it
        self.assertIsNotNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="common_pi"))
        prefs.say(self.s, target_id="t", axis="Style", values=["Formal"], quote="출근용은 정장 느낌", scope={"occasion": "출근"})
        self.assertEqual(prefs.validate(self.s), [])

    def test_correction_replaces_the_same_scope_only(self):
        budget = prefs.say_price(self.s, target_id="t", op="lte", min_krw=None, max_krw=100000, quote="10만 원 이하로",
                                 scope=self.scope)
        color = prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지", scope=self.scope)
        fit = prefs.say(self.s, target_id="t", axis="Fit", values=["Oversized"], quote="오버핏", scope=self.scope)
        work = prefs.say(self.s, target_id="t", axis="Fit", values=["Slim"], quote="출근은 슬림", scope={"occasion": "출근"})
        new = prefs.correct(self.s, target_id="t", axis="Fit", values=["Relaxed"], quote="오버핏은 말고 적당히 여유 있게",
                            scope=self.scope)
        self.assertEqual(prefs.find(self.s, fit)[1]["status"], "superseded")
        self.assertEqual(prefs.find(self.s, fit)[1]["replaced_by"], new)
        for kept in (budget, color, work):
            self.assertEqual(prefs.find(self.s, kept)[1]["status"], "active")
        self.assertEqual(prefs.find(self.s, new)[0], "confirmed_preferences")

    def test_correcting_a_required_item_keeps_it_required(self):
        old = prefs.say(self.s, target_id="t", axis="Type", values=["Knit"], quote="꼭 니트", required=True)
        new = prefs.correct(self.s, target_id="t", axis="Type", values=["Cardigan"], quote="아니 가디건으로")
        self.assertEqual(prefs.find(self.s, new)[0], "required_constraints")
        self.assertEqual(prefs.find(self.s, old)[1]["status"], "superseded")

    def test_an_addition_widens_the_item_and_keeps_the_old_one_as_history(self):
        avoid = prefs.say(self.s, target_id="t", axis="Color", values=["Black"], polarity="avoid", quote="검정은 빼고")
        old = prefs.say(self.s, target_id="t", axis="Color", values=["Beige"], quote="베이지")
        new = prefs.extend(self.s, old, ["Navy"], quote="네이비도 좋아요", evidence=["in-4"])
        item = prefs.find(self.s, new)[1]
        self.assertEqual((item["values"], item["polarity"], item["evidence_refs"]), (["Beige", "Navy"], "prefer", ["in-4", old]))
        self.assertEqual(prefs.find(self.s, old)[1]["replaced_by"], new)
        self.assertEqual(prefs.find(self.s, avoid)[1]["status"], "active")  # an addition is not a correction
        self.assertEqual(prefs.extend(self.s, new, ["Navy"], quote="네이비"), new)  # nothing new
        must = prefs.extend(self.s, new, [], quote="꼭 그 색으로", required=True)
        self.assertEqual(prefs.find(self.s, must)[0], "required_constraints")
        with self.assertRaises(prefs.StateError):
            prefs.extend(self.s, old, ["Gray"], quote="회색도")  # superseded
        self.assertEqual(prefs.validate(self.s), [])

    def test_release_turns_a_must_into_a_preference(self):
        rid = prefs.say(self.s, target_id="t", axis="Type", values=["Knit"], quote="꼭 니트", required=True)
        pid = prefs.release(self.s, rid, quote="꼭은 아니에요")
        self.assertEqual(prefs.find(self.s, pid)[0], "confirmed_preferences")
        self.assertEqual(prefs.find(self.s, rid)[1]["status"], "superseded")

    def test_a_new_budget_replaces_the_old_one(self):
        a = prefs.say_price(self.s, target_id="t", op="lte", min_krw=None, max_krw=100000, quote="10만 원 이하")
        b = prefs.say_price(self.s, target_id="t", op="lte", min_krw=None, max_krw=80000, quote="8만 원으로")
        self.assertEqual(ids(self.s, "required_constraints"), [b])
        self.assertEqual(prefs.find(self.s, a)[1]["replaced_by"], b)
        with self.assertRaises(prefs.StateError):
            prefs.say_price(self.s, target_id="t", op="range", min_krw=1, max_krw=None, quote="x")

    def test_scope_applies_to_the_current_situation(self):
        prefs.say(self.s, target_id="t", axis="Fit", values=["Slim"], quote="출근은 슬림", scope={"occasion": "출근"})
        prefs.say(self.s, target_id=None, axis="Color", values=["Black"], polarity="avoid", quote="검정은 싫어")
        here = prefs.active(self.s, "confirmed_preferences", "t", self.scope)
        self.assertEqual([i["axis"] for i in here], ["Color"])

    def test_validate_reports_broken_states(self):
        self.s["hypotheses"].append({"id": "hyp-x", "kind": "pi", "axis": "Fit", "values": ["Slim"], "origin": "user",
                                     "status": "active", "source": "text", "replaced_by": "nope"})
        problems = prefs.validate(self.s)
        self.assertTrue(any("system reading" in p for p in problems))
        self.assertTrue(any("dangling" in p for p in problems))


if __name__ == "__main__":
    unittest.main()


class UserOverSystemTests(unittest.TestCase):
    """P01 fix ①: 사용자 지정 > 시스템 추론, and a deleted condition is not brought back by the system."""

    def setUp(self):
        self.s = prefs.new_state()

    def test_a_deleted_value_is_not_proposed_again_by_a_system_reading(self):
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="text")
        prefs.reject(self.s, hid, quote="패널에서 삭제", evidence=["panel:" + hid], deleted=True)
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal", "Minimal"],
                                        source="common_pi"))
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="answer"))
        # another value of that axis is still possible
        self.assertIsNotNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Minimal"], source="text"))
        # the user's own words still bring it back
        pid = prefs.say(self.s, target_id="t", axis="Style", values=["Formal"], quote="포멀하게")
        self.assertEqual(prefs.find(self.s, pid)[0], "confirmed_preferences")
        self.assertEqual(prefs.validate(self.s), [])

    def test_turning_down_one_reading_is_not_a_deletion(self):
        hid = prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal"], source="text")
        prefs.reject(self.s, hid, quote="그런 뜻은 아니야")
        # only that exact link is blocked; the value can come back in another reading
        self.assertIsNotNone(prefs.suppose(self.s, target_id="t", axis="Style", values=["Formal", "Minimal"],
                                           source="common_pi"))

    def test_a_system_reading_never_replaces_a_user_item(self):
        prefs.say(self.s, target_id="t", axis="Color", values=["Navy"], quote="네이비")
        self.assertIsNone(prefs.suppose(self.s, target_id="t", axis="Color", values=["Ivory"], source="common_pi"))
        self.assertEqual([i["values"] for i in prefs.active(self.s, "confirmed_preferences", "t")], [["Navy"]])

    def test_an_unscoped_reading_survives_a_changed_situation(self):
        prefs.suppose(self.s, target_id="t", axis="Tone", values=["Dark"], source="common_pi", scope={})
        for situation in ({"occasion": "면접"}, {"occasion": "면접 준비"}, {}):
            self.assertEqual(len(prefs.active(self.s, "hypotheses", "t", situation)), 1)

    def test_origin_labels(self):
        self.assertEqual(prefs.ORIGIN_LABELS, {"user": "사용자 지정", "system": "시스템 추론"})
