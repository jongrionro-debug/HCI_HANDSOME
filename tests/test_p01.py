"""P01 context/actions/absence/degree regressions over real commands and SQLite, no live API."""
from copy import deepcopy
import unittest
from unittest.mock import patch
from stylemate_memory.graph import conversation, degree, dialogue, grid, preferences as prefs, structured
from tests.test_structured import StructuredHarness, turn, named, feeling
from tests import test_baseline as baseline_tests
from tests.test_agent import AgentHarness


class P01CoreTests(StructuredHarness):
    catalog_size=64

    def begin_results(self,*answers):
        self.begin('레귤러 핏 상의',turn(named('Fit',['Regular'],'레귤러')),*answers)
        self.clear_question()

    def product(self,op,ids,text=None,ok=True):
        return self.send({'op':'product_action','operation':op,'product_ids':ids,'text':text},ok=ok)

    def test_rejecting_the_screen_in_words_shows_new_cards(self):
        # 2026-12-13: "이건 별로야 다른 스타일로" with no photo picked asked "어느 옷을 말하는지" and kept the cards
        self.begin_results(turn())
        before={c['product_id'] for c in self.cards()}
        self.feedback(text='이건 별로야 다른 스타일로')
        self.assertNotEqual(self.intent()['conversation_action']['action'],'clarify')
        said=[e for e in self.intent()['chat'] if e.get('role')=='user'][-1]
        self.assertTrue(said['all_bad'])
        self.assertFalse(before & {c['product_id'] for c in self.cards()})
        # a liked screen or one unclear card still behaves as before
        self.assertFalse(conversation.rejects_shown('좋은데 다른 색도 있어?'))
        self.assertFalse(conversation.rejects_shown('별로 안 비싼 걸로'))

    def test_historical_save_is_independent_and_replay_safe(self):
        self.begin_results(turn())
        old=self.cards()[0]['product_id']
        self.feedback()
        before=deepcopy(self.intent());calls=len(self.svc.gateway.calls)
        self.product('save',[old])
        self.assertEqual(self.graph()['shortlist'][0]['product_id'],old)
        self.assertTrue(self.intent()['shortlist'][0]['storage_only'])
        for key in ('turn','last_grid','chat','ask','preferences','pick_history'):
            self.assertEqual(self.intent().get(key),before.get(key),key)
        self.assertEqual(len(self.svc.gateway.calls),calls)
        self.product('save',[old]);self.assertEqual(len(self.graph()['shortlist']),1)
        self.product('unsave',[old]);self.assertEqual(self.graph()['shortlist'],[])
        self.product('save',['outside-this-session'],ok=False)
        self.assertEqual(self.graph()['shortlist'],[])

    def test_saved_product_question_preserves_recommendations_and_preferences(self):
        self.begin_results()
        product=self.cards()[0]['product_id'];self.product('save',[product])
        before=deepcopy(self.intent());gateway=self.svc.gateway
        original=gateway.complete
        def complete(instructions,payload,schema):
            if instructions==conversation.REPLY_INSTRUCTIONS:
                self.assertEqual(payload['action']['product_ids'],[product])
                self.assertEqual(payload['context']['shortlist'][0]['product_id'],product)
                return {'message':'선택한 옷은 현재 면접 목적과 비교해 볼 수 있어요. 확인 필요: 실제 착용감은 알 수 없어요.'}
            return original(instructions,payload,schema)
        with patch.object(gateway,'complete',side_effect=complete):
            self.product('request',[product],'이 옷 어때?')
        after=self.intent()
        self.assertEqual(self.svc.state()['operation'],'idle')
        for key in ('turn','last_grid','preferences','shortlist','ask'):
            self.assertEqual(after.get(key),before.get(key),key)
        self.assertEqual(len(after['chat']),len(before['chat'])+2)
        self.assertEqual(after['chat'][-2]['references'][0]['product_id'],product)
        self.assertIn('면접 목적',after['chat'][-1]['notices'][0]['text'])
        self.assertFalse(after['chat'][-1].get('cards'))
        explained=deepcopy(after)
        explained['reference_turn']=True
        notices=deepcopy(explained['notices'])
        dialogue.explain(explained)
        self.assertEqual(explained['notices'],notices,'a question about selected photos must not claim new recommendations')

    def test_shortlist_summary_does_not_infer_or_recommend(self):
        self.begin_results()
        self.product('save',[c['product_id'] for c in self.cards()[:2]])
        before=deepcopy(self.intent())
        self.say('후보함을 보고 내 취향을 말해줘')
        self.assertEqual(self.intent()['conversation_action']['action'],'shortlist_summary')
        self.assertEqual(self.intent()['preferences'],before['preferences'])
        self.assertEqual(self.intent()['last_grid'],before['last_grid'])
        self.assertFalse(self.intent()['chat'][-1].get('cards'))

    def test_history_retains_photo_actions_and_original_purpose(self):
        self.begin_results()
        ids=[c['product_id'] for c in self.cards()[:2]]
        self.feedback(similar=[c['candidate_id'] for c in self.cards()[:2]])
        payload=conversation.context(self.intent(),self.svc._graph._products(self.intent()))
        self.assertIn('레귤러',payload['initial_request'])
        self.assertTrue(any({p['product_id'] for p in e.get('similar',[])}==set(ids) for e in payload['recent_events']))
        self.assertEqual(set(payload['focus']['product_ids']),set(ids))

    def test_qualified_details_are_not_coarse_absence(self):
        self.assertEqual(dialogue.pi_semantic_issue('Detail',['Buttons'],'단추가 눈에 안 띄었으면',{}),'button_visibility_not_presence')
        self.assertEqual(dialogue.pi_semantic_issue('Texture',['Fuzzy'],'털이 너무 많이 없으면 좋겠어',{}),'fur_degree_not_absence')
        item={'kind':'pi','axis':'Detail','values':['Buttons'],'polarity':'avoid'}
        self.assertEqual(grid.judge({'facts':{'Detail':['Hood']}},item),'unknown')
        self.assertEqual(grid.judge({'facts':{'Detail':['Buttons']}},item),'violate')
        self.assertEqual(grid.judge({'facts':{'Detail':['Hood']},'absent_facts':{'Detail':['Buttons']}},item),'match')

    def test_named_product_and_shortlist_are_references_not_likes(self):
        self.begin_results();chosen=self.cards()[0]['product_id']
        products=self.svc._graph._products(self.intent())
        self.assertTrue(all(p.get('title') for p in products),'structured views retain real product names')
        products=deepcopy(products);next(p for p in products if p['product_id']==chosen)['title']='Alpaca blend half coat_ivory'
        i=deepcopy(self.intent());i['chat_in']={'text':'Alpaca blend half coat_ivory 얘랑 비슷한 옷 보여줘'}
        before=deepcopy(i['preferences'])
        result=conversation.prepare(i,{'chat_text':i['chat_in']['text']},products)
        self.assertEqual(result['product_ids'],[chosen]);self.assertEqual(result['action'],'similar')
        self.assertEqual(i['preferences'],before);self.assertEqual(i['shortlist'],[])

    def test_degree_question_uses_real_products_and_only_updates_the_axis(self):
        self.begin_results()
        products=self.svc._graph._products(self.intent());pool=structured.pool(self.intent(),products,'top')
        question=degree.build(self.intent(),pool,'Tone',self.make_vision())
        self.assertIsNotNone(question);self.assertFalse(question['multi'])
        self.assertEqual(len(set(o['product_id'] for o in question['options'])),3)
        self.assertTrue(all(o['product_id'] in {p['product_id'] for p in pool} for o in question['options']))
        i=deepcopy(self.intent());fit=deepcopy([p for p in i['preferences']['confirmed_preferences'] if p.get('axis')=='Fit'])
        i['ask']=question
        self.assertTrue(degree.answer(i,question,{'choice':'options','option_ids':['o1']}))
        self.assertEqual([p for p in i['preferences']['confirmed_preferences'] if p.get('axis')=='Fit'],fit)
        self.assertFalse(i['ask']);self.assertEqual(i['shortlist'],[])
        self.assertTrue(any(p.get('degree') for p in prefs.active(i['preferences'],'confirmed_preferences')))
        self.assertIsNone(degree.build(self.intent(),pool,'fuzziness',self.make_vision()))

    def test_panel_polarity_changes_are_silent_and_distinct_from_required(self):
        from stylemate_memory.graph import panel
        self.begin_results()
        row=next(r for r in self.graph()['understanding']['items'] if r.get('axis')=='Fit') if self.condition=='L2' else panel.view(self.intent(),self.svc.registry)['items'][0]
        i=deepcopy(self.intent());before=deepcopy(i['chat'])
        panel._mutate(i,row['key'],{'operation':'avoid','value':None},self.svc.registry)
        after=panel.view(i,self.svc.registry)
        changed=next(r for r in after['items'] if r.get('axis')=='Fit')
        self.assertEqual(changed['polarity'],'avoid');self.assertFalse(changed['required'])
        self.assertEqual(i['chat'],before)


class P01BaselineTests(AgentHarness):
    ui='chat'
    setup_search=baseline_tests.BaselineTests.setup_search
    begin=baseline_tests.BaselineTests.begin
    # Inherit only one focused test; the original baseline suite remains its own regression set.
    def test_product_actions_never_read_pi(self):
        self.setup_search();self.begin()
        chosen=self.svc.state()['cards'][0]['product_id']
        before=deepcopy(self.intent());original=self.svc.gateway.complete
        def complete(instructions,payload,schema):
            if instructions==conversation.REPLY_INSTRUCTIONS:
                self.assertTrue(all('facts' not in p for p in payload['products']))
                return {'message':'후보함에 저장한 상품을 원문과 사진을 기준으로 비교할 수 있어요.'}
            return original(instructions,payload,schema)
        with patch.object(self.svc._catalog,'get_product_map',side_effect=AssertionError('B accessed PI')),patch.object(self.svc.gateway,'complete',side_effect=complete):
            self.send({'op':'product_action','operation':'save','product_ids':[chosen],'text':None})
            self.send({'op':'product_action','operation':'request','product_ids':[chosen],'text':'이 옷 어때?'})
        self.assertEqual(self.intent()['last_grid'],before['last_grid'])
        self.assertFalse(self.intent().get('preferences'))


class P01PolicyTests(unittest.TestCase):
    def test_new_style_preserves_unrelated_rejected_directions(self):
        state=prefs.new_state()
        prefs.say(state,target_id='outer',axis='Style',values=['Outdoor','Sporty'],polarity='avoid',quote='등산복과 운동복은 말고')
        prefs.say(state,target_id='outer',axis='Style',values=['Casual'],quote='캐주얼')
        prefs.correct(state,target_id='outer',axis='Style',values=['Minimal'],quote='미니멀하게')
        active=prefs.active(state,'confirmed_preferences','outer')
        self.assertTrue(any(p['polarity']=='avoid' and set(p['values'])=={'Outdoor','Sporty'} for p in active))
        pool=[{'product_id':'bad','target_id':'outer','facts':{'Style':['Outdoor','Minimal']}},
              {'product_id':'good','target_id':'outer','facts':{'Style':['Minimal']}}]
        for reference in (None,pool[0]):
            result=grid.plan_from_state(pool,state,'outer',{},seed='p01',turn=1,reference=reference)
            self.assertEqual([p['product_id'] for p in result['cards']],['good'])
        # An explicit opposite correction retracts only the overlapping exclusion.
        prefs.correct(state,target_id='outer',axis='Style',values=['Outdoor'],quote='아웃도어는 괜찮아')
        self.assertTrue(any(p['polarity']=='avoid' and p['values']==['Sporty'] for p in prefs.active(state,'confirmed_preferences','outer')))

    def test_plain_named_rejection_is_protected_without_inventing_occasion_rules(self):
        i={'condition':'L1','turn':2,'chat_in':{'text':'등산복 같은 방향은 추천하지 말아줘. 미니멀하게'},'preferences':prefs.new_state()}
        dialogue.literal_style_exclusions(i);dialogue.literal_style_exclusions(i)
        self.assertEqual(len(prefs.active(i['preferences'],'confirmed_preferences')),1)
        self.assertEqual(prefs.active(i['preferences'],'confirmed_preferences')[0]['values'],['Outdoor'])
        i['preferences']=prefs.new_state();i['chat_in']['text']='겨울 면접용 아우터. 등산복도 싫지 않아'
        dialogue.literal_style_exclusions(i)
        self.assertEqual(prefs.active(i['preferences'],'confirmed_preferences'),[])

    def test_duplicate_evidence_does_not_multiply_retrieval_conditions(self):
        state=prefs.new_state()
        for quote in ('미니멀','미니멀한걸로'):
            prefs.say(state,target_id='top',axis='Style',values=['Minimal'],quote=quote)
        prefs.say(state,target_id='top',axis='Style',values=['Minimal'],polarity='avoid',quote='다른 상황에서는 피하기',scope={'occasion':'여행'})
        self.assertEqual(len(grid.state_items(state,'top',{})['confirmed_preferences']),1)
        self.assertEqual(len(grid.state_items(state,'top',{'occasion':'여행'})['confirmed_preferences']),2)
        self.assertEqual(len(state['confirmed_preferences']),3,'all original evidence remains editable')

    def test_ambiguous_deictic_feedback_asks_without_inventing_a_preference(self):
        products=[{'product_id':str(n),'title':'상의'+str(n)} for n in range(4)]
        i={'condition':'L1','chat_in':{},'chat':[],'shortlist':[], 'last_grid':{'cards':products}}
        action=conversation.prepare(i,{'chat_text':'이거 좀 부담스러워'},products)
        self.assertEqual(action['action'],'clarify')
        self.assertNotIn('preferences',i)
        i['conversation_focus']={'product_ids':['1']}
        action=conversation.prepare(i,{'chat_text':'이거 좀 부담스러워'},products)
        self.assertEqual(action['product_ids'],['1'])

    def test_a_question_about_a_picked_photo_is_answered_not_searched(self):
        # 2026-12-13: "이거 겨울에 입기 따뜻할까?" on a picked card ran a ~30 s search and showed new clothes
        products=[{'product_id':str(n),'title':'상의'+str(n)} for n in range(4)]
        for text,action in (('이거 겨울에 입기 따뜻할까?','explain'),('이건 무슨 소재야?','explain'),('이거 데이트에 입어도 돼?','explain'),
                            ('이거랑 비슷한 거 있어?','similar'),('이 색으로 더 보여줘','recommend'),('이거 다른 색도 있어?','recommend')):
            i={'condition':'L2','chat_in':{},'chat':[],'shortlist':[],'last_grid':{'cards':products},'seen_products':['0','1','2','3']}
            self.assertEqual(conversation.prepare(i,{'chat_text':text,'product_references':['1']},products)['action'],action,text)

    def test_question_format_follows_the_uncertainty_not_a_rotation_quota(self):
        candidate={'kind':'check','axes':['Style'],'modes':['photo_chips','text_options']}
        self.assertEqual(structured.default_mode({},candidate),'text_options')
        candidate={'kind':'open','axes':['Fit'],'modes':['photo_chips','text_options']}
        self.assertEqual(structured.default_mode({},candidate),'photo_chips')

    def test_degree_cannot_claim_verified_thickness_or_small_detail_absence(self):
        i={'preferences':prefs.new_state(),'turn':1}
        self.assertIsNone(degree.build(i,[],'Weight'))
        p={'facts':{'Detail':['Hood']}}
        self.assertEqual(grid.judge(p,{'kind':'pi','axis':'Detail','values':['Buttons'],'polarity':'avoid'}),'unknown')
        i={'condition':'L1','turn':2,'chat_in':{},'chat':[],'shortlist':[],'last_grid':None}
        self.assertEqual(conversation.prepare(i,{'chat_text':'색감 정도를 비교해줘'},[])['action'],'recommend')


class ContinuationTests(StructuredHarness):
    catalog_size = 64

    def test_more_is_a_stable_page_without_questions_inference_or_preference_changes(self):
        self.begin('단정한 옷', turn(feeling('단정한', [{'axis':'Style','values':['Minimal']}], en='a neat garment')))
        self.clear_question()
        before = deepcopy(self.intent())
        seen = set(before.get('browse_seen', []))
        queue = before['browse_search']['queues']['top']
        with patch.object(self.svc.gateway, 'complete', side_effect=AssertionError('more called a model')):
            for _ in range(2):
                expected = [pid for pid in queue if pid not in seen][:4]
                self.send({'op':'explore'})
                after = self.intent()
                actual = [c['product_id'] for c in after['last_grid']['cards']] if after['outcome']=='grid' else []
                self.assertEqual(actual, expected)
                seen.update(actual)
                self.assertIsNone(after['ask'])
                for key in ('preferences','hypotheses','shortlist','pick_history','browse_search'):
                    self.assertEqual(after.get(key), before.get(key), key)
                self.assertTrue(all(c['slot']=='main' for c in after['last_grid']['cards']))
                self.assertFalse(any(e.get('event')=='ask' for e in after['question_log'][len(before['question_log']):]))

    def test_more_reports_exhaustion_without_recycling_or_relaxing(self):
        self.begin('레귤러 핏', turn(named('Fit',['Regular'],'레귤러 핏')))
        self.clear_question()
        original = deepcopy(self.intent()['preferences'])
        seen = set(self.intent().get('browse_seen', []))
        for _ in range(18):
            self.send({'op':'explore'})
            self.assertIsNone(self.graph()['ask'])
            self.assertEqual(self.intent()['preferences'], original)
            if self.intent()['outcome'] != 'grid':
                self.assertEqual(self.svc.state()['cards'], [])
                self.assertIn('후보가 더 없어요', self.intent()['notices'][0]['text'])
                break
            ids = {c['product_id'] for c in self.cards()}
            self.assertFalse(ids & seen)
            self.assertTrue(all(c['facts'].get('Fit')==['Regular'] for c in self.cards()))
            seen.update(ids)
        else:
            self.fail('continuation did not exhaust a finite catalog')

    def test_new_request_replaces_the_search_and_storage_filters_the_queue(self):
        self.begin('레귤러 핏', turn(named('Fit',['Regular'],'레귤러 핏')), turn(named('Tone',['Dark'],'어두운 톤')))
        self.clear_question()
        previous = deepcopy(self.intent()['browse_search'])
        self.say('어두운 톤으로')
        self.clear_question()
        self.assertNotEqual(self.intent()['browse_search']['key'], previous['key'])
        intent = deepcopy(self.intent())
        queue = intent['browse_search']['queues']['top']
        fresh = [pid for pid in queue if pid not in intent.get('browse_seen', [])]
        if fresh:
            intent['shortlist'].append({'product_id':fresh[0]})
        plan = structured.continue_search(intent, self.svc._graph._products(intent))
        self.assertNotIn(fresh[0] if fresh else None, [c['product_id'] for c in plan['cards']])
        self.assertTrue(all(c['facts'].get('Tone')==['Dark'] for c in plan['cards']))
        prefs.say(intent['preferences'], target_id='top', axis='Color', values=['Navy'], quote='네이비')
        self.assertIsNone(structured.continue_search(intent, self.svc._graph._products(intent)), 'panel/preference edits invalidate the old queue')

    def test_old_session_and_edited_conditions_rebuild_without_inference(self):
        self.begin('레귤러 핏', turn(named('Fit',['Regular'],'레귤러 핏')))
        self.clear_question()
        original = deepcopy(self.intent())
        for edited in (False, True):
            intent = deepcopy(original)
            if edited:
                prefs.say(intent['preferences'], target_id='top', axis='Tone', values=['Dark'], quote='어두운 톤', required=True)
            else:
                intent.pop('browse_search')
            before = deepcopy(intent['preferences'])
            intent['browse_more'] = True
            with patch.object(self.svc.gateway, 'complete', side_effect=AssertionError('continuation inferred a preference')):
                after = self.svc._graph._plan_probe({'intent':intent})['intent']
            self.assertEqual(after['preferences'], before)
            self.assertEqual(after['browse_search']['key'], structured.search_key(after))
            self.assertTrue(all(c['slot']=='main' for c in after['planned']['cards']))
            self.assertFalse({c['product_id'] for c in original['last_grid']['cards']} & {c['product_id'] for c in after['planned']['cards']})
            if edited:
                self.assertTrue(all(c['facts'].get('Tone')==['Dark'] for c in after['planned']['cards']))


class L2ContinuationTests(ContinuationTests):
    condition = 'L2'
