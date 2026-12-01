"""B shopping-agent tools over real SQLite/checkpoints and original photo bytes, without API or SigLIP."""
import json
import unittest
from unittest.mock import patch

from stylemate_memory.errors import StyleMateError
from stylemate_memory.graph import baseline
from stylemate_memory.model_io import FakeModelGateway
from tests.test_agent import AgentGateway, AgentHarness, graph_available


def action(kind, **kwargs):
    return {'action': kind, 'summary': '현재 대화의 요구를 유지한다.', 'query': None,
            'min_price': None, 'max_price': None, 'offset': 0, 'product_ids': [],
            'recommendations': [], 'message': None, 'question': None} | kwargs


class ShoppingGateway(AgentGateway):
    def __init__(self, answers=()):
        super().__init__(answers)
        self.photos = []

    def complete_with_images(self, instructions, payload, schema, images):
        self.photos.append(images)
        return self.complete(instructions, payload, schema)

    def complete(self, instructions, payload, schema):
        if instructions == baseline.INSTRUCTIONS:
            self.calls.append('baseline')
            self.payloads.append(payload)
            if self.answers:
                v = self.answers.pop(0)
                if isinstance(v, Exception):
                    raise v
                return v(payload) if callable(v) else v
            v = FakeModelGateway.complete(self, instructions, payload, schema)
            if v['action'] == 'finish' and v['recommendations']:
                # A deliberate model choice: reverse order, unrelated to lexical scores.
                v['recommendations'].reverse()
                for r in v['recommendations']:
                    r['reason'] = '대화에 맞춰 비교한 ' + r['product_id']
            return v
        return super().complete(instructions, payload, schema)


@unittest.skipUnless(graph_available(), 'graph optional dependencies')
class BaselineTests(AgentHarness):
    ui = 'chat'

    def setup_search(self, answers=()):
        path = self.root / 'catalog.json'
        records = json.loads(path.read_text())
        for i, r in enumerate(records):
            r['title'] = ('Navy knit ' if i % 2 == 0 else 'Beige shirt ') + r['product_id']
            r['raw_metadata'].update(price_amount=50000 + 1000 * i, currency='KRW')
        path.write_text(json.dumps(records))
        gateway = ShoppingGateway(answers)
        self.service(gateway)
        self.svc._graph.vision = None
        return gateway

    def begin(self, text='출근할 때 입을 네이비 상의'):
        return self.send({'op': 'start_request', 'mode': 'shopping', 'timezone': 'Asia/Seoul',
                          'targets': [{'target_id': 'top', 'garment_type': 'Top'}], 'text': text,
                          'gender': 'women', 'situation': None, 'condition': 'B'})

    def feedback(self, selected=(), similar=None, all_bad=False):
        state = self.svc.state()
        active = next(r for r in self.svc.inspect_request(state['request']['id'])['snapshot']['rounds'] if r['status'] == 'active')
        return self.send({'op': 'grid_feedback', 'round_id': active['id'], 'candidate_set_id': state['graph']['set_id'],
                          'selections': [{'candidate_id': c['candidate_id'], 'target_id': 'top', 'part_ref': None} for c in selected],
                          'similar': similar, 'all_bad': all_bad, 'dislikes': [], 'text': None, 'question_id': None})

    def test_model_searches_inspects_and_selects_order_without_pi_or_siglip(self):
        gateway = self.setup_search()
        with patch.object(self.svc._catalog, 'get_product_map', side_effect=AssertionError('B read PI')):
            self.begin()
            state = self.svc.state()
        self.assertEqual(len(gateway.calls), 3)
        self.assertEqual(len(state['cards']), 4)
        chosen = list(reversed(gateway.payloads[-1]['inspected_ids'][:4]))
        self.assertEqual([c['product_id'] for c in state['cards']], chosen)
        self.assertTrue(all(c['facts'] == {} for c in state['cards']))
        self.assertTrue(gateway.photos[0][0]['data_url'].startswith('data:image/jpeg;base64,'))
        self.assertNotIn('data:image', json.dumps(self.intent()))  # no checkpoint photo persistence
        data = json.dumps(gateway.payloads)
        for key in ('registry_values', 'product_assertions', 'pi_v3', 'raw_metadata', 'fea_needs'):
            self.assertNotIn(key, data)
        self.assertTrue(all(not self.intent()[k] for k in ('scores', 'hard', 'soft', 'fea_needs', 'hypotheses', 'wishes')))
        self.assertTrue(all(c['why'].startswith('대화에 맞춰 비교한') for c in state['graph']['chat'][-1]['cards']))

    def test_lexical_search_and_price_filter_use_raw_metadata_and_unknown_is_excluded(self):
        self.setup_search()
        self.begin()
        views = self.svc._graph_bridge.products(raw=True)
        result = baseline.search(views, action('search', query='NAVY', max_price=54000))
        self.assertEqual(result['total'], 3)
        self.assertTrue(all('Navy' in p['title'] and p['price_krw'] <= 54000 for p in result['products']))
        self.assertEqual(baseline.search(views, action('search', query='no-such-word'))['total'], 0)
        self.assertEqual(baseline.search([dict(views[0], price=None)], action('search', query='', max_price=54000))['total'], 0)

    def test_correction_picks_more_and_similar_all_reach_agent(self):
        gateway = self.setup_search()
        self.begin()
        self.say('네이비 말고 베이지로 바꿔줘')
        self.assertIn('네이비 말고', gateway.payloads[-1]['text'])
        self.assertTrue(gateway.payloads[-1]['previous_summary'])
        self.assertIn('네이비 상의', gateway.payloads[-1]['history'][0]['text'])
        self.feedback(self.svc.state()['cards'][:1])
        self.assertEqual(len(gateway.payloads[-1]['picked_ids']), 1)
        before = len(gateway.calls)
        self.send({'op': 'explore'})
        self.assertGreater(len(gateway.calls), before)
        card = self.svc.state()['cards'][0]
        self.feedback(similar=[card['candidate_id']])
        self.assertEqual(gateway.payloads[-1]['similar_ids'], [card['product_id']])
        self.feedback(all_bad=True)
        self.assertTrue(gateway.payloads[-1]['another_direction'])
        self.assertFalse(self.intent()['scores'])

    def test_compare_final_and_rewind_do_not_call_agent_or_read_pi(self):
        gateway = self.setup_search()
        self.begin()
        self.say('베이지로 바꿔줘')
        key = next(e['id'] for e in self.intent()['chat'] if e.get('text') == '베이지로 바꿔줘')
        before = len(gateway.calls)
        self.send({'op': 'adjust_intent', 'action': 'rewind', 'key': key, 'feature': None})
        self.assertEqual(len(gateway.calls), before)
        self.feedback(self.svc.state()['cards'][:1])
        before = len(gateway.calls)
        self.send({'op': 'adjust_intent', 'action': 'shortlist_compare', 'key': None, 'feature': None})
        self.assertEqual(len(gateway.calls), before)
        state = self.svc.state()
        active = next(r for r in self.svc.inspect_request(state['request']['id'])['snapshot']['rounds'] if r['status'] == 'active')
        with patch.object(self.svc._catalog, 'get_product_map', side_effect=AssertionError('B read PI')):
            self.send({'op': 'select_final', 'candidate_set_ref': active['candidate_set_ref'], 'candidate_id': state['cards'][0]['candidate_id']})
            self.assertEqual(self.svc.state()['graph']['final']['facts'], {})
        self.send({'op': 'end_request'})
        self.assertFalse(self.svc.state()['memories'])

    def test_clarification_can_precede_products_then_answer_is_in_context(self):
        gateway = self.setup_search([action('finish', question='예산은 어느 정도 생각하세요?')])
        self.begin('소개팅 옷을 찾고 있어')
        self.assertFalse(self.svc.state()['cards'])
        self.assertIn('예산', str(self.svc.state()['graph']['notices']))
        self.assertEqual(len(self.log('baseline_question')), 1)
        self.say('10만 원 이하로')
        self.assertEqual(len(self.svc.state()['cards']), 4)
        self.assertIn('예산', json.dumps(gateway.payloads[-1]['history'], ensure_ascii=False))

    def test_invalid_json_retry_and_provider_failure_preserve_state_for_retry(self):
        gateway = self.setup_search([{'pi': {'Color': ['Navy']}}])
        self.begin()
        self.assertEqual(len(gateway.calls), 4)
        old = self.intent()['baseline']
        gateway.answers = [StyleMateError('provider_timeout')]
        self.say('바꿔줘')
        self.assertEqual(self.intent()['baseline'], old)
        self.assertEqual(self.svc.state()['operation'], 'interpretation_pending')
        pending = self.svc._run(self.svc._latest_pending, self.svc.inspect_request(self.svc.state()['request']['id'])['snapshot'])
        self.send({'op': 'retry_extraction', 'feedback_ref': pending['feedback_ref']})
        self.assertEqual(self.svc.state()['operation'], 'idle')

    def test_uninspected_or_invented_recommendations_are_rejected_without_fallback(self):
        gateway = self.setup_search([action('finish', recommendations=[{'product_id': 'invented', 'reason': '좋아요'}])] * baseline.MAX_STEPS)
        self.begin()
        self.assertFalse(self.svc.state()['cards'])
        self.assertEqual(self.svc.state()['operation'], 'interpretation_pending')
        self.assertEqual(len(gateway.calls), baseline.MAX_STEPS)

    def test_image_failure_does_not_silently_recommend_from_titles(self):
        self.setup_search()
        with patch.object(self.svc._graph_bridge, 'product_photo', side_effect=StyleMateError('context_blocked')):
            self.begin()
        self.assertFalse(self.svc.state()['cards'])
        self.assertEqual(self.svc.state()['operation'], 'interpretation_pending')

    def test_agent_can_reinspect_and_recommend_an_earlier_reference(self):
        gateway = self.setup_search()
        self.begin()
        pid = self.svc.state()['cards'][0]['product_id']
        gateway.answers = [action('inspect', product_ids=[pid]),
                           action('finish', recommendations=[{'product_id': pid, 'reason': '이전 후보가 여전히 맞아요.'}])]
        self.say('첫 후보를 다시 비교해줘')
        self.assertEqual(self.svc.state()['operation'], 'idle')
        self.assertEqual(self.svc.state()['cards'][0]['product_id'], pid)

    def test_finish_budget_violation_is_rejected_with_valid_candidate_feedback(self):
        gateway = self.setup_search()
        self.begin()
        pid = self.svc.state()['cards'][0]['product_id']
        gateway.answers = [action('inspect', product_ids=[pid]),
                           action('finish', max_price=1, recommendations=[{'product_id': pid, 'reason': '좋아요.'}])]
        self.say('다시 비교해줘')
        self.assertEqual(len(self.log('baseline_tool_rejected')), 1)
        error = gateway.payloads[-1]['tool_results'][-1]
        self.assertIn(pid, error['valid_inspected_ids'])


if __name__ == '__main__':
    unittest.main()
