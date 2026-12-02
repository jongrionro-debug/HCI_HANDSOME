"""Contextual refinement and storage-only UI operations through real commands/SQLite; no network/model."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from stylemate_memory.graph import preferences as prefs, structured, vision
from tests import test_baseline as btests
from tests import test_hybrid as hybrid
from tests.test_agent import AgentHarness, graph_available, tool
from tests.test_structured import StructuredHarness, named, feeling, turn


def requirement(quote, dimension, summary=None, polarity='prefer', verification='appearance', terms=(), en=None):
    return tool('track_requirement', target_id='top', quote=quote, dimension=dimension,
                summary=summary or quote, polarity=polarity, verification=verification, terms=list(terms), en=en)


class DialogueTests(StructuredHarness):
    catalog_size = 64

    def start_results(self, *answers):
        self.begin('레귤러 핏 상의', turn(named('Fit', ['Regular'], '레귤러')), *answers)
        self.clear_question()

    def reference(self, cards, text):
        return self.feedback(selections=[], references=[c['candidate_id'] for c in cards], mode='request', text=text)

    def save(self, cards):
        return self.feedback(mode='save', selections=[{'candidate_id': c['candidate_id'], 'target_id': c['target_id'], 'part_ref': None} for c in cards])

    def test_save_and_remove_are_storage_only_without_a_new_screen_or_model_call(self):
        self.start_results()
        before = deepcopy(self.intent()); gateway = self.svc.gateway
        calls = len(gateway.calls)
        self.save(self.cards()[:2])
        after = self.intent()
        for field in ('preferences', 'pick_history', 'last_grid', 'turn', 'chat', 'ask', 'seen_products'):
            self.assertEqual(before.get(field), after.get(field), field)
        self.assertEqual(len(gateway.calls), calls)
        self.assertTrue(all(s['storage_only'] for s in after['shortlist']))
        if self.condition == 'L2':
            for item in after['shortlist']:
                item.pop('storage_only', None)
            products = self.svc._graph._products(after)
            hooks = vision.complement(self.make_vision(), after, products)
            self.assertNotIn('similar', hooks['used'])
        self.send({'op': 'adjust_intent', 'action': 'shortlist_remove', 'key': after['shortlist'][0]['product_id'], 'feature': None})
        self.assertEqual(len(self.graph()['shortlist']), 1)
        self.assertEqual(self.state(), before['preferences'])
        self.assertEqual(self.intent()['last_grid'], before['last_grid'])
        self.assertEqual(len(gateway.calls), calls)

    def test_saving_then_requesting_similar_keeps_storage_separate_from_preference(self):
        self.start_results()
        chosen = self.cards()[:2]
        before = deepcopy(self.state())
        self.save(chosen)
        self.feedback(similar=[c['candidate_id'] for c in chosen])
        self.assertEqual(len(self.graph()['shortlist']), 2)
        for bucket in ('confirmed_preferences', 'required_constraints', 'hypotheses'):
            self.assertEqual(self.state()[bucket], before[bucket])
        self.assertEqual({c['slot'] for c in self.cards()}, {'similar'})
        self.assertFalse({c['product_id'] for c in chosen} & {c['product_id'] for c in self.cards()})
        self.assertIsNone(self.graph()['ask'])

    def test_wrong_visible_reference_is_rebound_to_the_explicit_selection(self):
        def model(payload):
            refs = payload['dialogue']['reference_products']
            self.assertEqual([r['product_id'] for r in refs], [chosen['product_id']])
            self.assertTrue(payload['dialogue']['history'])
            wrong = next(p for p in payload['screen_products'] if p['product_id'] != chosen['product_id'])
            return turn(tool('critique', base_product_id=wrong['product_id'], axis='Fit', direction='down', step='small', quote='더 핏하게'))
        self.start_results(model)
        chosen = self.cards()[0]
        self.reference([chosen], '이거 느낌은 좋은데 더 핏하게')
        fit = self.active('confirmed_preferences', kind='pi')
        fit = next(i for i in fit if i['axis'] == 'Fit')
        self.assertEqual(fit['values'], ['Slim'])
        self.assertEqual(fit['evidence_refs'], ['product:' + chosen['product_id']])
        self.assertEqual(self.graph()['shortlist'], [])
        self.assertIsNone(self.graph()['ask'])
        if self.condition == 'L2':
            self.assertIn('similar', [e for e in self.intent()['question_log'] if e['event'] == 'siglip'][-1]['paths'])
        self.assertTrue(all(c['facts']['Fit'] == ['Slim'] for c in self.cards()))
        self.assertNotIn(chosen['product_id'], [c['product_id'] for c in self.cards()])
        message = ' '.join(n['text'] for n in self.intent()['notices'])
        self.assertIn('슬림', message)
        self.assertNotIn('핏만', message)
        self.assertIn('수정 요청을', structured.why(self.intent(), self.cards()[0], False))
        self.assertTrue(self.graph()['chat'][-2].get('references'))

    def test_explicit_relative_request_missed_by_the_model_is_not_silently_ignored(self):
        self.start_results(turn())
        chosen = self.cards()[0]
        self.reference([chosen], '너무 커보여. 좀 더 핏한 느낌 없을까? 깔끔하게')
        self.assertEqual(next(i['values'] for i in self.active('confirmed_preferences') if i.get('axis') == 'Fit'), ['Slim'])
        self.assertTrue(any(e['event'] == 'reference_repair' and e['result'] == 'applied' for e in self.intent()['question_log']))
        self.assertIsNone(self.graph()['ask'])

    def test_multi_reference_style_request_and_followup_keep_context_but_do_not_save(self):
        def model(payload):
            self.assertEqual(set(p['product_id'] for p in payload['dialogue']['reference_products']), set(ids))
            return turn(named('Style', ['Casual'], '캐주얼하게', replaces=True))
        self.start_results(model, turn(named('Color', ['Navy'], '네이비', replaces=True)))
        chosen = self.cards()[:2]; ids = [c['product_id'] for c in chosen]
        self.reference(chosen, '이 옷들에서 좀 더 캐주얼하게')
        self.assertEqual(self.graph()['shortlist'], [])
        self.assertEqual(set(self.intent()['refinement']['product_ids']), set(ids))
        self.assertIsNone(self.graph()['ask'])
        self.assertFalse(set(ids) & {c['product_id'] for c in self.cards()})
        self.say('색은 네이비로 해줘')
        self.assertIsNone(self.intent().get('refinement'))
        self.assertFalse(self.intent()['reference_turn'])
        self.assertFalse(self.intent()['chat'][-2].get('references'))
        self.assertTrue(any(p.get('axis') == 'Style' for p in self.active('confirmed_preferences')))
        self.assertTrue(any(p.get('axis') == 'Color' for p in self.active('confirmed_preferences')))
        self.assertIsNone(self.graph()['ask'])
        self.feedback()
        self.assertIsNone(self.intent().get('refinement'))

    def test_reasons_include_confirmed_and_tentative_evidence_without_promoting_the_guess(self):
        self.begin('깔끔한 레귤러', turn(named('Fit', ['Regular'], '레귤러'), feeling('깔끔한', [{'axis': 'Style', 'values': ['Minimal']}])))
        hyps = deepcopy(self.active('hypotheses'))
        cards = self.cards()
        matched = next(c for c in cards if c['facts'].get('Style') == ['Minimal'])
        reason = structured.why(self.intent(), matched, False)
        self.assertIn('말씀하신', reason)
        self.assertIn('추정', reason)
        self.assertEqual(self.active('hypotheses'), hyps)

    def test_explicit_invariants_stay_required_and_a_missing_match_is_explained(self):
        def model(payload):
            ref = payload['dialogue']['reference_products'][0]
            return turn(named('Color', ref['facts']['Color'], '색은 그대로', strength='hard'),
                        tool('critique', base_product_id=ref['product_id'], axis='Fit', direction='down', step='small', quote='더 핏하게'))
        self.start_results(model)
        chosen = self.cards()[0]
        self.reference([chosen], '색은 그대로, 더 핏하게')
        required = self.active('required_constraints')
        self.assertEqual([(p['axis'], p['values']) for p in required], [('Color', chosen['facts']['Color'])])
        self.assertTrue(all(c['facts']['Color'] == chosen['facts']['Color'] for c in self.cards()))
        self.assertIsNone(self.graph()['ask'])
        self.assertNotIn('핏만', ' '.join(n['text'] for n in self.intent()['notices']))

    def test_model_guess_is_not_promoted_to_a_confirmed_style_and_relative_fit_stays_relative(self):
        self.start_results(turn(named('Style', ['Minimal'], '깔끔하게'), named('Fit', ['Regular'], '핏한 느낌', replaces=True)))
        chosen = self.cards()[0]
        self.reference([chosen], '좀 더 핏한 느낌, 깔끔하게')
        self.assertFalse(any(i.get('axis') == 'Style' for i in self.active('confirmed_preferences')))
        self.assertTrue(any(i['axis'] == 'Style' and i['values'] == ['Minimal'] for i in self.active('hypotheses')))
        self.assertEqual(next(i['values'] for i in self.active('confirmed_preferences') if i.get('axis') == 'Fit'), ['Slim'])

    def test_invalid_reference_id_is_rejected_without_changing_preferences(self):
        self.start_results()
        before = deepcopy(self.state())
        state = self.svc.state()
        active = next(r for r in self.svc.inspect_request(state['request']['id'])['snapshot']['rounds'] if r['status'] == 'active')
        result = self.send({'op': 'grid_feedback', 'round_id': active['id'], 'candidate_set_id': state['graph']['set_id'],
                          'selections': [], 'dislikes': [], 'similar': None, 'all_bad': False, 'text': '더 캐주얼하게',
                          'question_id': None, 'mode': 'request', 'references': ['not-on-this-screen']}, ok=False)
        self.assertEqual(result['outcome'], 'rejected')
        self.assertEqual(self.state(), before)

    def test_evidence_id_recovers_a_paraphrased_quote_without_relaxing_literal_validation(self):
        def model(payload):
            span = payload['current_evidence'][0]
            call = named('Color', ['Navy'], '사용자가 말하지 않은 인용', replaces=True)
            call['args']['evidence_id'] = span['id']
            return turn(call)
        self.start_results(model)
        self.say('이번에는 네이비로 보여줘')
        item = next(i for i in self.active('confirmed_preferences') if i.get('axis') == 'Color')
        self.assertEqual(item['quote'], '이번에는 네이비로 보여줘')
        self.assertEqual(item['values'], ['Navy'])

    def test_partial_recovery_keeps_valid_tools_and_restores_the_dropped_request(self):
        bad = named('Color', ['Navy'], '없는 인용', replaces=True)
        self.start_results(turn(named('Style', ['Casual'], '캐주얼'), bad),
                           turn(named('Color', ['Navy'], '네이비', replaces=True)))
        self.say('캐주얼하고 네이비로')
        axes = {i.get('axis') for i in self.active('confirmed_preferences')}
        self.assertTrue({'Style', 'Color'} <= axes)
        self.assertTrue(any(e['event'] == 'agent_recovery' for e in self.intent()['question_log']))

    def test_sleeve_body_and_physical_requirements_remain_separate_and_honest(self):
        self.start_results(turn(requirement('소매는 짧게', 'sleeve_length', verification='physical'),
                                requirement('몸판은 크롭으로', 'body_length', terms=['cropped', '크롭']),
                                named('Length', ['Cropped'], '크롭', replaces=True),
                                requirement('비침 없이', 'fabric_opacity', verification='physical')))
        chosen = self.cards()[0]
        self.reference([chosen], '소매는 짧게, 몸판은 크롭으로. 비침 없이')
        rows = {r['dimension']: r for r in self.intent()['requirements'] if r['active']}
        self.assertEqual(rows['sleeve_length']['status'], 'unverified')
        self.assertEqual(rows['fabric_opacity']['status'], 'unverified')
        self.assertIn('body_length', rows)
        self.assertIn('확인하지 못했어요', ' '.join(n['text'] for n in self.intent()['notices']))
        self.assertIsNone(self.graph()['ask'])

    def test_explicit_avoidance_survives_next_turn_and_unknown_is_not_a_confirmed_match(self):
        self.start_results(turn(requirement('목폴라는 부담스러워', 'neckline', polarity='avoid',
                                terms=['터틀넥', '모크넥', 'mock neck'], en='a high turtleneck collar')), turn())
        self.say('목폴라는 부담스러워')
        from stylemate_memory.graph import dialogue
        context = self.intent()
        self.assertFalse(dialogue.catalog_allowed(context, {'target_id': 'top', 'title': 'Washable Mock Neck Knit'}))
        self.assertTrue(dialogue.catalog_allowed(context, {'target_id': 'top', 'title': 'Knit 01'}))
        self.say('다른 색도 볼래')
        self.assertFalse(dialogue.catalog_allowed(self.intent(), {'target_id': 'top', 'title': '캐시미어 터틀넥'}))

    def test_different_direction_preserves_required_conditions_and_does_not_ask_a_gap(self):
        self.begin('네이비만', turn(named('Color', ['Navy'], '네이비만', strength='hard')),
                   turn(requirement('다른 느낌 없을까', 'exploration', polarity='explore', verification='conversation')))
        self.clear_question()
        self.say('다른 느낌 없을까')
        self.assertTrue(self.intent()['explore_direction'])
        self.assertIsNone(self.graph()['ask'])
        self.assertTrue(all(c['facts']['Color'] == ['Navy'] for c in self.cards()))
        self.assertIn('다른 방향', ' '.join(n['text'] for n in self.intent()['notices']))

    def test_two_relative_axes_are_both_applied_in_one_reference_request(self):
        def model(payload):
            pid = payload['dialogue']['reference_products'][0]['product_id']
            return turn(tool('critique', base_product_id=pid, axis='Fit', direction='down', step='small', quote='더 슬림하게'),
                        tool('critique', base_product_id=pid, axis='Tone', direction='up', step='small', quote='더 밝게'))
        self.start_results(model)
        chosen = next(c for c in self.cards() if c['facts']['Tone'] != ['Light'])
        self.reference([chosen], '더 슬림하게 그리고 더 밝게')
        changes = {c.get('axis') for c in self.intent()['turn_changes']}
        self.assertTrue({'Fit', 'Tone'} <= changes)
        self.assertFalse(any(r.get('reason') == 'second_critique' for e in self.intent()['question_log'] for r in e.get('rejected', [])))

    def test_an_unhandled_clause_is_retained_even_when_another_clause_was_interpreted(self):
        self.start_results(turn(named('Color', ['Navy'], '네이비')))
        self.say('네이비. 소매 끝이 손등을 덮지 않았으면 좋겠어')
        pending = [r for r in self.intent()['requirements'] if r['active'] and r['status'] == 'pending']
        self.assertTrue(any('손등' in r['quote'] for r in pending))
        self.assertIn('아직 추천에 반영하지 못했어요', ' '.join(n['text'] for n in self.intent()['notices']))

    def test_a_new_named_feature_direction_retires_its_old_visual_condition(self):
        self.start_results(turn(requirement('큰 로고는 싫어', 'logo_size', polarity='avoid', en='a large logo')),
                           turn(requirement('큰 로고도 좋아', 'logo_size', polarity='prefer', en='a large logo')))
        self.say('큰 로고는 싫어')
        self.say('큰 로고도 좋아')
        rows = [r for r in self.intent()['requirements'] if r['active'] and r['dimension'] == 'logo_size']
        self.assertEqual([r['polarity'] for r in rows], ['prefer'])
        active = self.active('confirmed_preferences', kind='visual')
        self.assertTrue(active)
        self.assertEqual({r['polarity'] for r in active}, {'prefer'})

    def test_an_invalid_evidence_id_does_not_legalize_an_invented_quote(self):
        call = named('Color', ['Navy'], '없는 문장')
        call['args']['evidence_id'] = 'invented-id'
        self.start_results(turn(call), turn())
        self.say('다른 색을 찾고 싶어')
        self.assertFalse(any(p.get('axis') == 'Color' for p in self.active('confirmed_preferences')))
        self.assertTrue(any(r['status'] == 'pending' for r in self.intent()['requirements'] if r['active']))

    def test_pattern_and_garment_in_same_quote_do_not_share_pi_success(self):
        self.start_results(turn(named('Type', ['Sweater'], '패턴 있는 니트'),
                                requirement('패턴 있는 니트', 'pattern', en='a visibly patterned knit top')))
        self.say('패턴 있는 니트')
        row = next(r for r in self.intent()['requirements'] if r['active'] and r['dimension'] == 'pattern')
        self.assertEqual(row['pi_coverage'], 'none')
        self.assertNotIn('update_pi', row['mechanisms'])
        self.assertNotIn('pi_matches', row)
        self.assertTrue(any(p.get('en') == 'a visibly patterned knit top'
                            for p in self.active('confirmed_preferences', kind='visual')))
        message = ' '.join(n['text'] for n in self.intent()['notices'])
        self.assertNotIn('패턴 있는 니트 → 스웨터', message)

    def test_partial_pi_mapping_keeps_residual_visual_condition(self):
        request = requirement('가슴에 작은 로고', 'pattern', en='a small logo on the chest')
        request['args'].update(pi_axes=['Pattern'], pi_coverage='partial')
        self.start_results(turn(named('Pattern', ['Logo'], '로고'), request))
        self.say('가슴에 작은 로고')
        row = next(r for r in self.intent()['requirements'] if r['active'] and r['dimension'] == 'pattern')
        self.assertEqual(row['pi_coverage'], 'partial')
        self.assertNotIn('pi_matches', row)
        self.assertTrue(any(p.get('en') == 'a small logo on the chest'
                            for p in self.active('confirmed_preferences', kind='visual')))

    def test_v_neck_never_becomes_collar_and_visual_path_survives_repair(self):
        request = requirement('브이넥', 'neckline', terms=['브이넥', 'V-neck'], en='a V-shaped neckline')
        answer = turn(named('Detail', ['Collar'], '브이넥'), request)
        self.start_results(answer, turn(request))
        self.say('브이넥')
        self.assertFalse(any(p.get('axis') == 'Detail' and 'Collar' in p.get('values', [])
                             for p in self.active('confirmed_preferences')))
        self.assertTrue(any(p.get('en') == 'a V-shaped neckline'
                            for p in self.active('confirmed_preferences', kind='visual')))
        message = ' '.join(n['text'] for n in self.intent()['notices'])
        self.assertNotIn('칼라 방향', message)
        row = next(r for r in self.intent()['requirements'] if r['active'] and r['dimension'] == 'neckline')
        self.assertNotIn('pi_matches', row)

    def test_avoidance_is_explained_as_exclusion_and_missing_facts_never_match(self):
        self.start_results(turn(named('Type', ['Shirt'], '셔츠 말고', polarity='avoid'),
                                requirement('셔츠 말고', 'garment_type', polarity='avoid', verification='catalog')))
        self.say('셔츠 말고')
        self.assertIn('셔츠 제외', ' '.join(n['text'] for n in self.intent()['notices']))
        from stylemate_memory.graph import dialogue
        intent = self.intent()
        dialogue.refresh_requirements(intent, [{'product_id': 'unknown', 'target_id': 'top', 'facts': {}}])
        row = next(r for r in intent['requirements'] if r['active'] and r['dimension'] == 'garment_type')
        self.assertEqual(row['pi_matches'], 0)

    def test_generic_pattern_request_also_supersedes_old_solid_guess(self):
        self.begin('깔끔한', turn(feeling('깔끔한', [{'axis': 'Pattern', 'values': ['Solid']}])) ,
                   turn(requirement('패턴 있는 디자인', 'pattern', en='a visibly patterned garment')))
        self.clear_question()
        self.say('패턴 있는 디자인')
        self.assertFalse(any(p.get('axis') == 'Pattern' for p in self.active('hypotheses')))
        self.assertTrue(self.active('confirmed_preferences', kind='visual'))

    def test_shared_quote_does_not_mix_two_visual_verdicts(self):
        from stylemate_memory.graph import dialogue
        intent = {'preferences': prefs.new_state(), 'requirements': []}
        for dimension, english in [('neckline', 'a V-neck'), ('pattern', 'striped fabric')]:
            intent['requirements'].append({'id': dimension, 'target_id': 'top', 'dimension': dimension,
                'quote': '브이넥에 줄무늬', 'summary': dimension, 'polarity': 'prefer',
                'verification': 'appearance', 'terms': [], 'en': english, 'status': 'unverified', 'turn': 1})
            prefs.say_feeling(intent['preferences'], target_id='top', text=dimension, quote='브이넥에 줄무늬',
                              visual=True, en=english, turn=1)
        dialogue.refresh_requirements(intent, [{'product_id': 'p', 'target_id': 'top'}],
                                      lambda c, p: 'match' if p['en'] == 'a V-neck' else 'unknown')
        self.assertEqual([r['status'] for r in intent['requirements']], ['visual_estimate', 'unverified'])


    def test_known_wrong_mapping_in_old_checkpoint_is_retired_without_erasing_evidence(self):
        from stylemate_memory.graph import dialogue
        context = {'preferences': prefs.new_state(), 'requirements': [], 'turn': 3}
        prefs.say(context['preferences'], target_id='top', axis='Detail', values=['Collar'], quote='브이넥', turn=2)
        dialogue.repair_mappings(context, {})
        self.assertEqual(prefs.active(context['preferences'], 'confirmed_preferences'), [])
        old = context['preferences']['confirmed_preferences'][0]
        self.assertEqual(old['quote'], '브이넥')
        self.assertEqual(old['status'], 'superseded')
        self.assertEqual(context['question_log'][0]['event'], 'semantic_repair')

    def test_solid_guess_cannot_override_explicit_pattern(self):
        self.begin('깔끔한', turn(feeling('깔끔한', [{'axis': 'Pattern', 'values': ['Solid']}])) ,
                   turn(named('Pattern', ['Stripe'], '스트라이프'),
                        requirement('스트라이프', 'pattern', en='striped fabric')))
        self.clear_question()
        self.say('스트라이프')
        self.assertFalse(any(p.get('axis') == 'Pattern' and p['values'] == ['Solid']
                             for p in self.active('hypotheses')))
        self.assertTrue(any(p.get('axis') == 'Pattern' and p['values'] == ['Stripe']
                            for p in self.active('confirmed_preferences')))


    def test_exploration_changes_product_directions_not_only_product_ids(self):
        from stylemate_memory.graph import grid
        products = [{'product_id': str(i), 'target_id': 'top', 'facts': {'Type': [kind], 'Style': [style], 'Fit': ['Regular']}}
                    for i, (kind, style) in enumerate([('Sweater', 'Minimal'), ('Sweater', 'Minimal'),
                          ('Cardigan', 'Casual'), ('Shirt', 'Formal'), ('Sweatshirt', 'Street'), ('Sweater', 'Casual')])]
        old = [products[0]['facts'], products[1]['facts']]
        plan = grid.plan_from_state(products, prefs.new_state(), 'top', {}, seed='diverse-directions', turn=2,
                                    size=4, different_from=old)
        self.assertNotEqual(plan['cards'][0]['facts']['Type'], ['Sweater'])
        self.assertGreaterEqual(len({c['facts']['Type'][0] for c in plan['cards']}), 3)


@unittest.skipUnless(hybrid.NUMPY and graph_available(), 'numpy or graph unavailable')
class HybridDialogueTests(DialogueTests):
    condition = 'L2'
    def make_vision(self):
        return hybrid.fake_vision()


@unittest.skipUnless(graph_available(), 'graph unavailable')
class BaselineDialogueTests(AgentHarness):
    ui = 'chat'
    setup_search = btests.BaselineTests.setup_search
    begin = btests.BaselineTests.begin

    def grid(self, **kw):
        state = self.svc.state()
        active = next(r for r in self.svc.inspect_request(state['request']['id'])['snapshot']['rounds'] if r['status'] == 'active')
        return self.send({'op': 'grid_feedback', 'round_id': active['id'], 'candidate_set_id': state['graph']['set_id'],
                         'selections': [], 'dislikes': [], 'similar': None, 'all_bad': False, 'text': None,
                         'question_id': None} | kw)

    def test_save_and_reference_requests_stay_raw_and_use_no_pi_or_vision(self):
        gateway = self.setup_search(count=32)
        with patch.object(self.svc._catalog, 'get_product_map', side_effect=AssertionError('B read PI')):
            self.begin()
            before = deepcopy(self.intent())
            card = self.svc.state()['cards'][0]
            calls = len(gateway.calls)
            self.grid(mode='save', selections=[{'candidate_id': card['candidate_id'], 'target_id': 'top', 'part_ref': None}])
            self.assertEqual(len(gateway.calls), calls)
            self.assertEqual(self.intent()['chat'], before['chat'])
            self.grid(mode='request', references=[card['candidate_id']], text='이 옷보다 캐주얼하게')
            self.assertEqual(gateway.payloads[-1]['request_reference_ids'], [card['product_id']])
            self.assertEqual(len(self.intent()['shortlist']), 1)
            self.assertEqual(self.intent().get('preferences'), before.get('preferences'))
            data = json.dumps(gateway.payloads[-1])
            self.assertNotIn('product_assertions', data)
            self.assertNotIn('hypotheses', data)
