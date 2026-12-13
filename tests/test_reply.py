"""Final LUMI natural replies (graph/reply.py): code checks the model's sentence; the screen gets it after the cards."""
import os
import time
import unittest

from stylemate_memory.graph import reply, talk
from stylemate_memory.graph.engine import graph_available
from stylemate_memory.registry import load_registry
from unittest.mock import patch

from tests.test_agent import AgentGateway, AgentHarness

DATA = {"user_said": "깔끔한 니트 보여줘", "preferences": ["니트"],
        "products": [{"brand": "리이", "title": "울 니트", "facts": {"Color": ["네이비"], "Type": ["스웨터·니트"]}}],
        "shortlist": []}


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.words = reply.vocabulary(load_registry("lumi-pi-v5.1"))

    def test_a_supported_sentence_passes(self):
        self.assertEqual(reply.check("리이의 네이비 니트가 깔끔하게 떨어져요.", DATA, self.words), "리이의 네이비 니트가 깔끔하게 떨어져요.")

    def test_a_colour_no_product_has_is_refused(self):
        self.assertIsNone(reply.check("베이지 니트로 골라 봤어요.", DATA, self.words))

    def test_an_unverified_need_is_not_product_reassurance(self):
        data=DATA|{'user_said':'비치는 건 싫어','unverified_requirements':[
            {'summary':'비침','quote':'비치는 건 싫어','terms':['비침','시스루']}]}
        self.assertIsNone(reply.check('비침 걱정 없이 입어도 안심이에요.',data,self.words))
        self.assertEqual(reply.check('네이비 니트로 골라봤어요.',data,self.words),'네이비 니트로 골라봤어요.')

    def test_system_wording_and_report_openings_are_refused(self):
        self.assertIsNone(reply.check("네이비 속성을 반영했어요.", DATA, self.words))
        self.assertIsNone(reply.check("말씀하신 니트로 골라 봤어요.", DATA, self.words))
        self.assertIsNone(reply.check("가" * 200, DATA, self.words))
        self.assertIsNone(reply.check(None, DATA, self.words))

    def test_a_named_product_only_gets_its_own_colour(self):
        data = {"user_said": "코트 보여줘", "preferences": [], "shortlist": [],
                "products": [{"brand": "르바", "title": "울 롱 코트", "facts": {"Color": ["화이트"]}},
                             {"brand": "마뗑킴", "title": "울 코트", "facts": {"Color": ["차콜"]}}]}
        self.assertIsNone(reply.check("르바의 차콜 울 롱 코트가 단정해요.", data, self.words))
        self.assertEqual(reply.check("르바의 화이트 코트와 마뗑킴의 차콜 코트를 골랐어요.", data, self.words),
                         "르바의 화이트 코트와 마뗑킴의 차콜 코트를 골랐어요.")


class WhenTests(unittest.TestCase):
    def test_time_words_count_from_today_into_a_korean_season(self):
        from datetime import date
        from stylemate_memory.graph import when
        today = date(2026, 12, 11)
        self.assertEqual(when.hints("다음주 데이트", today), [{"quote": "다음주", "date": "2026-12-18", "season": "겨울"}])
        self.assertEqual(when.hints("3월 초 졸업식", today)[0]["season"], "봄")
        self.assertEqual(when.hints("두 달 뒤 여행", today)[0]["date"], "2027-02-11")
        self.assertEqual(when.hints("6월에 입을 셔츠", today)[0]["season"], "여름")


class TalkRoutingTests(unittest.TestCase):
    def test_explicit_search_skips_the_classifier_but_advice_keeps_it(self):
        for text in ('여성 니트 추천해줘','면접에 어울리는 재킷 추천해 주세요','이런 스커트 보여줘'):
            self.assertTrue(talk.direct_search(text),text)
        for text in ('니트 코디 추천해줘','니트와 어울리는 바지 추천해줘','니트 관리 방법 알려줘','뭐 입을까?'):
            self.assertFalse(talk.direct_search(text),text)

    def test_search_route_does_not_submit_a_model_job_or_modify_a_conversation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        service=SimpleNamespace(_graph=object(),_models=Mock())
        with patch.dict(os.environ,{'LUMI_APP':'on'}):
            result=talk.handle(service,{'request_id':None,'text':'여성 니트 추천해줘'})
        self.assertEqual((result['route'],result['garment'],result['gender']),('search','Top','women'))
        service._models.submit.assert_not_called()

    def test_explicit_category_change_uses_the_requested_category(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from concurrent.futures import Future
        future=Future();future.set_result({'route':'search','message':'','suggest':'','garment':'Top','gender':None})
        service=SimpleNamespace(_graph=Mock(),_models=Mock(),_graph_bridge=Mock(),gateway=Mock())
        service._graph.intent.return_value={'condition':'L2','targets':[{'garment_type':'Outer'}]}
        service._graph.talks.return_value=[]
        service._graph_bridge._db.return_value=([],[],[])
        service._models.submit.return_value=future
        with patch.dict(os.environ,{'LUMI_APP':'on'}):
            result=talk.handle(service,{'request_id':'old','text':'니트 보여줘'})
        self.assertEqual((result['route'],result['garment']),('search','Top'))
        service._models.submit.assert_called_once()


class ReplyGateway(AgentGateway):
    def complete(self, instructions, payload, schema):
        if instructions == reply.INSTRUCTIONS:
            self.calls.append("reply")
            self.reply_payloads = getattr(self, "reply_payloads", []) + [payload]
            colour = next((v for p in payload["products"] for v in p["facts"].get("Color", [])), "")
            return {"message": f"{colour} 톤으로 편하게 입기 좋은 옷들이에요."}
        return super().complete(instructions, payload, schema)


@unittest.skipUnless(graph_available(), "optional graph dependency (langgraph) is not installed")
class FlowTests(AgentHarness):
    ui = "chat"

    def setUp(self):
        super().setUp()
        previous = os.environ.get("LUMI_NATURAL_REPLY")
        os.environ["LUMI_NATURAL_REPLY"] = "on"
        self.addCleanup(lambda: os.environ.pop("LUMI_NATURAL_REPLY", None) if previous is None
                        else os.environ.__setitem__("LUMI_NATURAL_REPLY", previous))

    def natural(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            entry = next((e for e in reversed(self.svc.state()["graph"]["chat"]) if e.get("cards")), None)
            if entry and entry.get("natural") and not entry["natural"].get("pending"):
                return entry["natural"]
            time.sleep(0.05)
        return None

    def test_the_sentence_follows_the_cards_and_talks_about_them(self):
        gateway = ReplyGateway([{"situations": [], "tools": []}])
        self.service(gateway)
        self.start("출근할 때 입을 옷이에요")
        natural = self.natural()
        self.assertIsNotNone(natural, "the reply arrives after the turn")
        self.assertTrue(natural["text"].endswith("편하게 입기 좋은 옷들이에요."))
        sent = gateway.reply_payloads[-1]
        self.assertEqual(len(sent["products"]), len(self.svc.state()["cards"]))
        self.assertIn("출근", sent["user_said"])

    def test_a_refused_sentence_is_retried_once_and_the_app_never_shows_cards_without_a_word(self):
        class Bad(ReplyGateway):
            def complete(self, instructions, payload, schema):
                if instructions == reply.INSTRUCTIONS:
                    self.calls.append("reply")
                    self.rewrites = getattr(self, "rewrites", 0) + ("rewrite" in payload)
                    return {"message": "보라색 시스템 추천이에요."}
                return super().complete(instructions, payload, schema)
        gateway = Bad([{"situations": [], "tools": []}])
        self.service(gateway)
        with patch.object(reply, "app", lambda: True):
            self.start("출근할 때 입을 옷이에요")
            natural = self.natural()
        self.assertEqual(gateway.calls.count("reply"), 2)
        self.assertEqual(gateway.rewrites, 1)
        self.assertEqual(natural["text"], reply.fallback(None))

    def test_off_by_default_for_the_study(self):
        os.environ["LUMI_NATURAL_REPLY"] = "off"
        gateway = ReplyGateway([{"situations": [], "tools": []}])
        self.service(gateway)
        self.start("출근할 때 입을 옷이에요")
        time.sleep(0.3)
        self.assertNotIn("reply", gateway.calls)
        self.assertFalse(any(e.get("natural") for e in self.svc.state()["graph"]["chat"]))


if __name__ == "__main__":
    unittest.main()
