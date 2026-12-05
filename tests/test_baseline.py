"""B shopping-agent tools over real SQLite/checkpoints and original photo bytes, without API or SigLIP."""
import json
import unittest
from unittest.mock import patch

from stylemate_memory.errors import StyleMateError
from stylemate_memory.graph import baseline
from stylemate_memory.model_io import FakeModelGateway
from tests.test_agent import AgentGateway, AgentHarness, graph_available, top


def action(kind, **kwargs):
    return {'action': kind, 'summary': '현재 대화의 요구를 유지한다.', 'query': None,
            'budget_update': None, 'min_price': None, 'max_price': None, 'offset': 0, 'product_ids': [],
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

    def setup_search(self, answers=(), count=12):
        path = self.root / 'catalog.json'
        records = json.loads(path.read_text())
        for i in range(len(records), count):
            record = top(i)
            (self.images / record['images'][0]['location']).write_bytes((self.images / records[0]['images'][0]['location']).read_bytes())
            records.append(record)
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

    def feedback(self, selected=(), similar=None, all_bad=False, dislikes=()):
        state = self.svc.state()
        active = next(r for r in self.svc.inspect_request(state['request']['id'])['snapshot']['rounds'] if r['status'] == 'active')
        return self.send({'op': 'grid_feedback', 'round_id': active['id'], 'candidate_set_id': state['graph']['set_id'],
                          'selections': [{'candidate_id': c['candidate_id'], 'target_id': 'top', 'part_ref': None} for c in selected],
                          'similar': similar, 'all_bad': all_bad, 'dislikes': list(dislikes), 'text': None, 'question_id': None})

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

    def test_lexical_search_uses_raw_text_and_restored_raw_prices(self):
        self.setup_search()
        self.begin()
        views = self.svc._graph_bridge.products(raw=True)
        result = baseline.search(views, action('search', query='NAVY'))
        self.assertEqual(result['total'], 6)
        self.assertTrue(all('Navy' in p['title'] for p in result['products']))
        self.assertTrue(all('price_krw' in p for p in result['products']))
        self.assertEqual(baseline.search(views, action('search', query='no-such-word'))['total'], 0)
        self.assertEqual(baseline.search([dict(views[0], price=None)], action('search', query=''))['total'], 1)

    def test_correction_picks_more_and_similar_all_reach_agent(self):
        gateway = self.setup_search(count=32)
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
        gateway = self.setup_search([action('finish', question='어떤 상황에 입을 옷인가요?')])
        self.begin('옷을 찾고 있어')
        self.assertFalse(self.svc.state()['cards'])
        self.assertIn('어떤 상황', str(self.svc.state()['graph']['notices']))
        self.assertEqual(len(self.log('baseline_question')), 1)
        self.say('소개팅에 입을 거야')
        self.assertEqual(len(self.svc.state()['cards']), 4)
        self.assertIn('어떤 상황', json.dumps(gateway.payloads[-1]['history'], ensure_ascii=False))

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

    def test_search_only_loop_ends_with_one_forced_finish_over_inspected_hits(self):
        """P01 study: the model re-worded the same search every step; the turn must end, not fail."""
        def finish(payload):
            ids = payload['tool_results'][-1]['valid_inspected_ids'][:2]
            return action('finish', recommendations=[{'product_id': i, 'reason': '사진으로 비교했어요.'} for i in ids])
        gateway = self.setup_search([action('search', query='Navy knit')] * baseline.MAX_STEPS + [finish])
        self.begin()
        self.assertEqual(self.svc.state()['operation'], 'idle')
        self.assertEqual(len(self.svc.state()['cards']), 2)
        self.assertEqual(len(gateway.calls), baseline.MAX_STEPS + 1)
        self.assertEqual(len(self.log('baseline_forced_finish')), 1)
        self.assertTrue(gateway.photos[-1])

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

    def test_budget_question_is_rejected_in_question_and_message(self):
        gateway = self.setup_search([action('finish', question='예산은 어느 정도 생각하세요?'),
            action('finish', message='가격대를 어느 정도로 생각하시나요?'),
            action('finish', question='가격은 어느 정도를 원하시나요?'),
            action('finish', question='어떤 핏을 좋아하세요?')])
        self.begin()
        self.assertEqual(len(self.log('baseline_question_rejected')), 3)
        self.assertIn('어떤 핏', str(self.svc.state()['graph']['notices']))
        self.assertNotIn('예산', str(self.svc.state()['graph']['notices']))
        self.assertFalse(self.svc.state()['cards'])

    def test_new_browsing_never_recycles_and_exhaustion_returns_fewer_or_none(self):
        self.setup_search()
        self.begin()
        seen = set()
        for _ in range(3):
            cards = self.svc.state()['cards']
            ids = {c['product_id'] for c in cards}
            self.assertFalse(seen & ids)
            seen.update(ids)
            self.send({'op': 'explore'})
        self.assertEqual(len(seen), 12)
        self.assertFalse(self.svc.state()['cards'])
        self.assertEqual(self.svc.state()['operation'], 'no_results')
        self.assertIn('후보가 더 없어요', self.intent()['notices'][0]['text'])
        self.assertFalse(self.intent()['scores'])

    def test_continuation_freezes_raw_search_and_summary_and_rejects_new_questions(self):
        def inspect_found(payload):
            found = next(r for r in reversed(payload['tool_results']) if r['tool']=='search')
            return action('inspect', product_ids=[p['product_id'] for p in found['products'][:8]])
        def finish(payload):
            return action('finish', summary='현재 요청을 유지한 요약',
                          recommendations=[{'product_id':pid,'reason':'사진으로 비교한 새 후보'} for pid in payload['inspected_ids'][:4]])
        gateway = self.setup_search([action('search',query='Navy'), inspect_found, finish], count=16)
        self.begin()
        before = dict(self.intent()['baseline'])
        gateway.answers = [action('search',query='shirt'), action('finish',question='어떤 핏을 원하세요?'),
                           action('search',query='Navy'), inspect_found, finish]
        with patch.object(self.svc._catalog, 'get_product_map', side_effect=AssertionError('B read PI')):
            self.send({'op':'explore'})
        after = self.intent()
        self.assertEqual(after['baseline']['summary'], before['summary'])
        self.assertEqual(after['baseline']['searches'], before['searches'])
        self.assertTrue(all('Navy' in c['title'] for c in self.svc.state()['cards']))
        self.assertFalse(set(before['shown_ids']) & {c['product_id'] for c in self.svc.state()['cards']})
        self.assertEqual(after['baseline']['question'], None)
        self.assertEqual(self.log('baseline_question_rejected')[-1]['reason'], 'continuation_only')
        self.assertEqual(self.log('baseline_tool_rejected')[-1]['reason'], 'continuation_query_changed')
        self.assertTrue(gateway.payloads[-1]['continuation'])
        calls = len(gateway.calls)
        self.send({'op':'explore'})
        self.assertEqual(len(gateway.calls), calls, 'exhausted same-query search needs no model')
        self.assertEqual(self.svc.state()['cards'], [])
        self.assertFalse(after.get('preferences'))

    def test_host_rejects_old_reference_during_more_then_accepts_new_items(self):
        gateway = self.setup_search()
        self.begin()
        seen = {c['product_id'] for c in self.svc.state()['cards']}
        pid = next(iter(seen))
        gateway.answers = [action('inspect', product_ids=[pid]),
            action('finish', recommendations=[{'product_id': pid, 'reason': '반복 추천 시도'}]),
            action('search', query=''),
            lambda p: action('inspect', product_ids=[r['product_id'] for r in p['tool_results'][-1]['products'][:2]]),
            lambda p: action('finish', recommendations=[{'product_id': r['product_id'], 'reason': '새 상품'}
                for r in next(r for r in p['tool_results'] if r['tool'] == 'search')['products'][:2]])]
        self.send({'op': 'explore'})
        self.assertEqual(len(self.log('baseline_tool_rejected')), 1)
        self.assertFalse(seen & {c['product_id'] for c in self.svc.state()['cards']})
        self.assertEqual(len(self.svc.state()['cards']), 2)

    def test_current_picks_shortlist_and_similar_references_are_separate(self):
        gateway = self.setup_search()
        self.begin()
        picked = self.svc.state()['cards'][0]
        self.feedback([picked])
        p = gateway.payloads[-1]
        self.assertEqual(p['interaction']['kind'], 'pick_and_more')
        self.assertEqual(p['picked_ids'], [picked['product_id']])
        self.assertEqual(p['shortlisted_ids'], [picked['product_id']])
        self.assertNotIn(picked['product_id'], [c['product_id'] for c in self.svc.state()['cards']])
        anchor = self.svc.state()['cards'][0]
        self.feedback(similar=[anchor['candidate_id']])
        p = gateway.payloads[-1]
        self.assertEqual(p['interaction']['kind'], 'similar')
        self.assertEqual(p['picked_ids'], [])
        self.assertEqual(p['similar_ids'], [anchor['product_id']])
        self.assertEqual(p['shortlisted_ids'], [picked['product_id']])
        self.assertFalse(p['interaction']['revisit_allowed'])
        self.assertNotIn(anchor['product_id'], [c['product_id'] for c in self.svc.state()['cards']])

    def test_unselected_relative_request_supplies_latest_group_without_pi_or_saves(self):
        gateway=self.setup_search()
        self.begin()
        shown=[c['product_id'] for c in self.svc.state()['cards']]
        with patch.object(self.svc._catalog,'get_product_map',side_effect=AssertionError('B read PI')):
            self.say('좀 더 어두운 색감으로')
        payload=gateway.payloads[-1]
        self.assertEqual(set(payload['request_reference_ids']),set(shown))
        self.assertEqual(payload['reference_context']['source'],'latest_grid')
        self.assertEqual(payload['picked_ids'],[])
        self.assertEqual(payload['shortlisted_ids'],[])
        self.assertEqual(self.svc.state()['graph']['shortlist'],[])
        self.assertTrue(any(n['kind']=='basis' for n in self.intent()['notices']))

    def test_explicit_product_rejection_is_recorded_without_attribute_preferences(self):
        gateway = self.setup_search()
        self.begin()
        rejected = self.svc.state()['cards'][0]
        self.feedback(dislikes=[rejected['candidate_id']])
        self.assertIn(rejected['product_id'], self.intent()['baseline']['rejected_ids'])
        self.assertIn(rejected['product_id'], gateway.payloads[-1]['interaction']['rejected_ids'])
        self.assertFalse(self.intent()['scores'])
        self.assertFalse(self.intent()['soft'])

    def test_color_correction_preserves_garment_occasion_and_chronological_request(self):
        gateway = self.setup_search([action('search', query='Navy')])
        original = '소개팅에 입을 네이비 상의, 적당히 여유 있는 핏'
        self.begin(original)
        gateway.answers = [action('search', query='Beige')]
        correction = '네이비 말고 베이지로 바꿔줘'
        self.say(correction)
        p = gateway.payloads[-1]
        self.assertEqual(p['garments'], ['Top'])
        self.assertEqual(p['gender'], 'women')
        self.assertEqual(p['request_texts'], [original, correction])
        cards = self.svc.state()['cards']
        self.assertTrue(cards)
        self.assertTrue(all('Beige' in c['title'] for c in cards))
        self.assertEqual(self.intent()['baseline']['budget'], {'min_price': None, 'max_price': None})
        self.assertEqual(p['active_budget'], {'min_price': None, 'max_price': None})

    def test_price_filters_remain_optional_and_unknown_price_is_excluded_when_used(self):
        for key in ('budget_update', 'min_price', 'max_price'):
            self.assertIn(key, baseline.schema()['properties'])
        self.setup_search()
        self.begin()
        products = self.svc._graph_bridge.products(raw=True)
        result = baseline.search(products, action('search', query='Navy', max_price=54000))
        self.assertEqual(result['total'], 3)
        self.assertTrue(all(p['price_krw'] <= 54000 for p in result['products']))
        self.assertEqual(baseline.search([dict(products[0], price=None)], action('search', query='', max_price=54000))['total'], 0)

    def test_no_budget_means_no_price_filter_and_model_cannot_invent_one(self):
        gateway = self.setup_search([action('search', query='', max_price=1), action('search', query='')])
        self.begin('소개팅에 입을 여유 있는 니트')
        self.assertEqual(len(self.svc.state()['cards']), 4)
        self.assertIn('No user budget', gateway.payloads[-1]['tool_results'][0]['message'])
        self.assertEqual(self.intent()['baseline']['budget'], {'min_price': None, 'max_price': None})
        self.assertTrue(all(e['min_price'] is None and e['max_price'] is None for e in self.log('baseline_tool') if e['tool'] == 'search'))

    def test_optional_budget_survives_color_correction_and_can_be_changed_or_released(self):
        gateway = self.setup_search([action('search', query='Navy')])
        self.begin('소개팅에 입을 네이비 상의, 54000원 이하')
        gateway.answers = [action('search', query='Beige', max_price=999999)]
        self.say('네이비 말고 베이지로 바꿔줘')
        self.assertEqual(self.intent()['baseline']['budget']['max_price'], 54000)
        self.assertTrue(self.svc.state()['cards'])
        self.assertTrue(all('Beige' in c['title'] for c in self.svc.state()['cards']))
        self.assertTrue(all(e['max_price'] == 54000 for e in self.log('baseline_tool') if e['tool'] == 'search'))
        self.say('예산을 60000원 이하로 바꿔줘')
        self.assertEqual(self.intent()['baseline']['budget']['max_price'], 60000)
        self.say('예산 제한 없애줘')
        self.assertEqual(self.intent()['baseline']['budget'], {'min_price': None, 'max_price': None})

    def test_budget_cannot_be_cleared_by_unrelated_text_or_bypassed_on_finish(self):
        gateway = self.setup_search()
        self.begin()
        expensive = max(self.svc.state()['cards'], key=lambda c: int(c['product_id'][1:]))
        limit = 50000 + int(expensive['product_id'][1:]) * 1000 - 1
        gateway.answers = [action('inspect', product_ids=[expensive['product_id']]),
            action('finish', recommendations=[{'product_id': expensive['product_id'], 'reason': '비싼 이전 후보'}]),
            action('finish', question='어떤 핏을 좋아하세요?')]
        self.say(f'아까 후보를 다시 비교해줘. {limit}원 이하')
        self.assertEqual(len(self.log('baseline_tool_rejected')), 1)
        gateway.answers = [action('search', query='', budget_update={'min_price': None, 'max_price': None, 'quote': '베이지로 바꿔줘'}),
                           action('finish', question='어떤 핏을 좋아하세요?')]
        self.say('베이지로 바꿔줘')
        self.assertIn('Budget updates require', gateway.payloads[-1]['tool_results'][0]['message'])
        self.assertEqual(self.intent()['baseline']['budget']['max_price'], limit)

    def test_budget_money_forms_and_corrections(self):
        bounds = {'min_price': 50000, 'max_price': 100000}
        self.assertEqual(baseline._budget_change(bounds, '예산 10만원 말고 8만원으로')[0]['max_price'], 80000)
        self.assertEqual(baseline._budget_change({'min_price': None, 'max_price': None}, '5~10만 원')[0], bounds)
        self.assertEqual(baseline._budget_change(bounds, '적당히 여유 있게'), (bounds, False))
        self.assertEqual(baseline._budget_change(bounds, '예산 제한 없애지 말아줘'), (bounds, False))

    def test_explicit_revisit_can_inspect_an_older_unshortlisted_product(self):
        gateway = self.setup_search()
        self.begin()
        original = self.svc.state()['cards'][0]['product_id']
        self.say('다른 색도 보여줘')
        self.assertNotIn(original, {c['product_id'] for c in self.svc.state()['cards']})
        gateway.answers = [action('inspect', product_ids=[original]),
            action('finish', recommendations=[{'product_id': original, 'reason': '요청하신 첫 후보를 다시 비교했어요.'}])]
        self.say('처음 후보를 다시 비교해줘')
        self.assertEqual(self.svc.state()['operation'], 'idle')
        self.assertEqual([c['product_id'] for c in self.svc.state()['cards']], [original])

    def test_textual_similarity_request_does_not_allow_reference_recommendations(self):
        self.setup_search()
        self.begin()
        intent = self.intent()
        p = baseline.payload(intent, {'type': 'feedback', 'chat_text': '아까 본 것과 비슷한 새 상품을 추천해줘'}, [])
        self.assertFalse(p['interaction']['revisit_allowed'])



if __name__ == '__main__':
    unittest.main()
