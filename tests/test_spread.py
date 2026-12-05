"""P01 fix ④: cards differ on free axes only; style varies only when asked and open; the queue is spread once."""
import unittest

from stylemate_memory.graph import grid, preferences as prefs, structured


def product(i, **facts):
    return {"product_id": f"p{i:02}", "target_id": "b", "facts": facts}


POOL = [product(i, Type=["Trousers"], Color=["Black"], Fit=[["Slim", "Regular", "Wide"][i % 3]],
                Style=[["Minimal", "Casual", "Street", "Formal"][i % 4]]) for i in range(24)]


class SpreadTests(unittest.TestCase):
    def plan(self, state, **kw):
        return grid.plan_from_state(POOL, state, "b", {}, seed="s", turn=1, size=4, explore_hypotheses=False, **kw)

    def test_user_axes_stay_fixed_and_free_axes_differ(self):
        s = prefs.new_state()
        prefs.say(s, target_id="b", axis="Color", values=["Black"], quote="검정", required=True)
        prefs.say(s, target_id="b", axis="Style", values=["Minimal"], quote="미니멀", required=True)
        cards = self.plan(s)["cards"]
        self.assertTrue(all(c["facts"]["Style"] == ["Minimal"] for c in cards))
        fits = [c["facts"]["Fit"][0] for c in cards]
        self.assertEqual(len(set(fits[:3])), 3)

    def test_style_varies_only_when_asked_and_open(self):
        s = prefs.new_state()
        self.assertEqual(grid.spread_axes(s, "b", {}, False).get("Style"), None)
        self.assertEqual(grid.spread_axes(s, "b", {}, True)["Style"], grid.STYLE_SPREAD_WEIGHT)
        cards = self.plan(s, spread_style=True)["cards"]
        self.assertEqual(len({c["facts"]["Style"][0] for c in cards}), 4)
        prefs.suppose(s, target_id="b", axis="Style", values=["Formal"], source="situation")
        self.assertNotIn("Style", grid.spread_axes(s, "b", {}, True))  # the situation wants a style

    def test_reference_turns_spreading_off(self):
        s = prefs.new_state()
        ref = dict(POOL[0])
        out = grid.plan_from_state(POOL, s, "b", {}, seed="s", turn=1, size=4, explore_hypotheses=False,
                                   spread_style=True, reference=ref)
        self.assertEqual(len(out["cards"]), 4)

    def test_queue_is_spread_once_and_starts_with_the_screen(self):
        s = prefs.new_state()
        out = self.plan(s, spread_style=True)
        shown = [c["product_id"] for c in out["cards"]]
        self.assertEqual(out["continuation_ids"][:4], shown)
        again = self.plan(s, spread_style=True)
        self.assertEqual(again["continuation_ids"], out["continuation_ids"])
        nxt = [p for p in POOL if p["product_id"] in out["continuation_ids"][4:8]]
        self.assertEqual(len({p["facts"]["Style"][0] for p in nxt}), 4)

    def test_variety_words(self):
        self.assertTrue(structured.wants_variety({"turn_text": "다양한 스타일 추천해줘"}))
        self.assertTrue(structured.wants_variety({"turn_text": "잘 모르겠어요", "explore_direction": False}))
        self.assertFalse(structured.wants_variety({"turn_text": "검정 슬랙스"}))


if __name__ == "__main__":
    unittest.main()
