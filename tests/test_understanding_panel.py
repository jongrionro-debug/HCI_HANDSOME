"""New RQ contrast: identical visual core, L2-only silent explanation/edit panel; no external model."""
from copy import deepcopy
import re
import unittest
from unittest.mock import patch

from stylemate_memory.graph import conditions, panel, preferences as prefs, scoring
from tests.test_structured import StructuredHarness, named, feeling, turn
from tests.test_agent import tool
from tests.test_dialogue import requirement


class UnderstandingPanelTests(StructuredHarness):
    condition = 'L2'
    catalog_size = 64

    def edit(self, key, operation, value=None, ok=True):
        return self.send({'op':'adjust_intent','action':'panel_edit','key':key,'feature':None,
                          'edit':{'operation':operation,'value':value}}, ok=ok)

    def apply(self):
        return self.send({'op':'adjust_intent','action':'panel_apply','key':None,'feature':None})

    def test_final_app_defaults_to_l2_while_explicit_server_conditions_are_preserved(self):
        from stylemate_memory.graph.service import study_condition
        with patch.dict('os.environ', {'LUMI_APP':'on','LUMI_STUDY_CONDITION':''}):
            self.assertEqual(study_condition(),'L2')
        with patch.dict('os.environ', {'LUMI_APP':'off','LUMI_STUDY_CONDITION':''}):
            self.assertIsNone(study_condition())
        with patch.dict('os.environ', {'LUMI_APP':'on','LUMI_STUDY_CONDITION':'L1'}):
            self.assertEqual(study_condition(),'L1')

    def labels(self):
        return [(r['feature_label'], r.get('chip_label') or r['label'], r['group'])
                for r in self.graph()['understanding']['items']]

    def test_words_that_only_point_at_the_photos_are_not_a_wish_in_words(self):
        self.assertTrue(all(prefs.points_only(t) for t in ('이런 느낌 좋아', '이런 느낌 유지', '이거랑 비슷한 거', '이런 스타일 좋아요')))
        self.assertFalse(any(prefs.points_only(t) for t in ('이런 느낌인데 좀 더 길었으면', '깔끔한 느낌', '비슷한데 색만 밝게')))
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            self.begin('니트',turn(named('Type',['Sweater'],'니트')));self.clear_question()
            self.svc.gateway.answers.append(turn(feeling('이런 느낌 좋아',[{'axis':'Style','values':['Minimal']}]),
                                                requirement('이런 느낌인데','style','이런 느낌 유지',polarity='retain')))
            self.say('이런 느낌 좋아')
            self.assertFalse(self.active('confirmed_preferences',kind='feeling'))
            self.assertFalse([l for l in self.labels() if '느낌' in l[1]], self.labels())

    def test_a_style_read_from_a_negative_sentence_keeps_its_direction(self):
        self.begin('슬랙스 말고',turn(named('Style',['Formal'],'슬랙스 말고',polarity='avoid')))
        guesses=prefs.active(self.state(),'hypotheses',kind='pi')
        self.assertEqual([(h['axis'],h['values'],h['polarity']) for h in guesses if h.get('source')=='text'],
                         [('Style',['Formal'],'avoid')])

    def test_final_app_names_the_dictionary_value_once_for_one_sentence(self):
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            from tests.test_structured import StudyGateway
            self.service(StudyGateway([turn(named('Silhouette',['Wide'],'와이드는 별로야',polarity='avoid'),
                       tool('add_visual_condition',target_id='top',target='와이드 실루엣 기피',direction='absent',strength='want',
                            quote='와이드는 별로야',en='wide trousers'))]))
            self.svc._graph.vision = self.make_vision()
            self.send({'op':'start_request','mode':'shopping','timezone':'Asia/Seoul','condition':self.condition,
                       'targets':[{'target_id':'top','garment_type':'Bottom'}],'text':'와이드는 별로야','gender':'women',
                       'situation':None})
            self.clear_question()
            self.svc.gateway.answers.append(turn(named('Tone',['Light'],'색만 밝게'),
                tool('add_visual_condition',target_id='top',target='밝은 색상',direction='present',strength='want',
                     quote='색만 밝게',en='a lighter colour')))
            self.say('색만 밝게')
            rows=self.labels()
            self.assertIn(('실루엣','피하기: 와이드','stated'),rows)
            self.assertEqual([r for r in rows if '밝은' in r[1]],[('색 톤','밝은 톤','stated')])
            self.assertFalse([r for r in rows if re.search('기피|회피|배제',r[1])],rows)

    def test_a_twice_negated_look_is_a_wish_for_it_not_against_it(self):
        flipped=prefs.normalize_visual({'kind':'visual','polarity':'avoid','quote':'핏은 너무 붙지 않게','text':'너무 붙지 않는 핏',
                                        'en':'a relaxed shirt fit that is not tight on the body'})
        self.assertEqual((flipped['polarity'],flipped['en']),('prefer','a relaxed shirt fit that is not tight on the body'))
        named=prefs.normalize_visual({'kind':'visual','polarity':'avoid','quote':'너무 부해 보여','text':'너무 부해 보이지 않는',
                                      'en':'an overly bulky or puffy silhouette'})
        self.assertEqual((named['polarity'],named['text']),('avoid','너무 부해 보이는'))

    def test_common_pattern_words_go_to_the_dictionary(self):
        from stylemate_memory.graph.agent import _named_value
        pi=self.svc.registry.describe()['product_information'] if hasattr(self,'svc') else None
        if pi is None:
            from stylemate_memory.registry import load_registry
            pi=load_registry('lumi-pi-v5.1').describe()['product_information']
        self.assertEqual(_named_value('무늬 없는',pi),('Pattern','Solid'))
        self.assertEqual(_named_value('줄무늬',pi),('Pattern','Stripe'))
        self.assertIsNone(_named_value('줄무늬 패턴 허용',pi))

    def test_l1_and_l2_only_differ_in_panel_profile(self):
        a,b=conditions.profile('L1'),conditions.profile('L2')
        self.assertEqual((a.structured,a.vision,a.memory,a.agent),(b.structured,b.vision,b.memory,b.agent))
        self.assertFalse(a.panel); self.assertTrue(b.panel)

    def test_panel_shows_original_needs_guesses_and_unverified_clauses_without_confirming_them(self):
        self.begin('레귤러로 단정하게, 비침 없이',turn(named('Fit',['Regular'],'레귤러'),
                   feeling('단정하게',[{'axis':'Style','values':['Minimal']}]),
                   requirement('비침 없이','fabric_opacity',verification='physical')))
        before=deepcopy(self.state())
        rows=self.graph()['understanding']['items']
        self.assertEqual({r['group'] for r in rows},{'stated','guess','unverified'})
        self.assertTrue(all(r['quote'] for r in rows))
        self.assertEqual(self.state(),before)
        self.assertTrue(self.graph()['study_ui'])

    def test_edit_is_saved_silently_and_used_by_the_next_conversation(self):
        def model(payload):
            color=next(p for p in payload['dialogue']['preferences'] if p.get('axis')=='Color')
            self.assertEqual(color['values'],['Beige'])
            self.assertTrue(payload['dialogue']['panel_changes'])
            return turn()
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')),model);self.clear_question()
        before=deepcopy(self.intent()); calls=len(self.svc.gateway.calls)
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.edit(row['key'],'replace','Beige')
        active=self.active('confirmed_preferences',kind='pi')
        self.assertEqual([(i['axis'],i['values']) for i in active],[('Color',['Beige'])])
        self.assertEqual(self.intent()['last_grid'],before['last_grid'])
        self.assertEqual(self.intent()['chat'],before['chat'])
        self.assertEqual(self.intent()['turn'],before['turn'])
        self.assertEqual(len(self.svc.gateway.calls),calls)
        self.assertFalse(self.graph()['understanding']['dirty'])
        self.assertTrue(self.graph()['understanding']['search_pending'])
        changed=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.assertEqual(changed['quote'],'네이비')
        self.assertIn('베이지',changed['edit_note'])
        self.assertFalse(changed['pending'])
        self.assertFalse(any(r['active'] and r['quote']=='네이비' for r in self.intent().get('requirements',[])))
        self.say('같은 조건으로 더 보여줘')
        self.assertTrue(all(c['facts']['Color']==['Beige'] for c in self.cards()))
        self.assertNotEqual(self.intent()['last_grid']['set_id'],before['last_grid']['set_id'])
        self.assertFalse(self.graph()['understanding']['search_pending'])

    def test_saved_edits_wait_for_explicit_search_and_survive_state_refresh(self):
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')));self.clear_question()
        before=deepcopy(self.intent())
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.edit(row['key'],'replace','Beige')
        self.assertTrue(self.graph()['understanding']['search_pending'])
        self.assertEqual(self.intent()['last_grid'],before['last_grid'])
        self.assertEqual(self.intent()['chat'],before['chat'])
        self.send({'op':'explore'})
        self.assertFalse(self.graph()['understanding']['search_pending'])
        self.assertNotEqual(self.intent()['last_grid']['set_id'],before['last_grid']['set_id'])
        self.assertTrue(all(c['facts']['Color']==['Beige'] for c in self.cards()))

    def test_navigation_and_unparsed_text_are_not_presented_as_clothing_preferences(self):
        self.begin('레귤러, 비침 없이',turn(named('Fit',['Regular'],'레귤러'),
                   requirement('비침 없이','fabric_opacity',verification='physical')))
        intent=deepcopy(self.intent())
        for i,(dimension,summary) in enumerate((
                ('unresolved:1','선택한 옷과 비슷한 옷을 더 보여줘'),
                ('more_results','다른 상품 더 보기'),('additional_request','추가 요구'))):
            intent['requirements'].append({'id':f'navigation-{i}','dimension':dimension,'summary':summary,
                'quote':summary,'polarity':'prefer','target_id':'top','active':True,'status':'pending'})
        intent['requirements'].append({'id':'clothing-residual','dimension':'unresolved:2',
            'summary':'소매 끝이 손등을 덮지 않았으면 좋겠어','quote':'소매 끝이 손등을 덮지 않았으면 좋겠어',
            'polarity':'prefer','target_id':'top','active':True,'status':'pending'})
        before=deepcopy(intent)
        rows=panel.view(intent,self.svc.registry)['items']
        self.assertFalse(any('navigation-' in r['key'] for r in rows))
        self.assertTrue(any(r['chip_label']=='비침 없이' and r['verification_pending'] for r in rows))
        self.assertTrue(any(r['key']=='request:clothing-residual' for r in rows))
        self.assertEqual(intent,before)  # the ledger and original wording are still retained

    def test_confirm_require_relax_and_remove_all_use_the_state_without_scores(self):
        self.begin('단정하게',turn(feeling('단정하게',[{'axis':'Style','values':['Minimal']}])));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='guess')
        with patch.object(scoring,'get',side_effect=AssertionError('score read')):
            self.edit(row['key'],'confirm')
            row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
            self.edit(row['key'],'required')
            self.assertTrue(self.active('required_constraints'))
            required=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
            self.assertEqual(required['quote'],'단정하게')
            row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
            self.edit(row['key'],'optional')
            self.assertFalse(self.active('required_constraints'))
            row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
            self.edit(row['key'],'remove')
            self.assertFalse(any(i.get('axis')=='Style' for i in self.active('confirmed_preferences')))
        self.assertEqual(prefs.validate(self.state()),[])

    def test_invalid_value_and_unknown_item_are_rejected_atomically(self):
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')));self.clear_question()
        before=deepcopy(self.intent())
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.edit(row['key'],'replace','invented-color',ok=False)
        self.edit('state:missing','remove',ok=False)
        self.assertEqual(self.state(),before['preferences'])
        self.assertFalse(self.intent().get('panel_draft'))

    def test_l1_rejects_panel_commands_on_the_server(self):
        self.condition='L1'
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')));self.clear_question()
        self.assertNotIn('understanding',self.graph())
        item=self.active('confirmed_preferences')[0]
        before=deepcopy(self.state())
        self.edit('state:'+item['id'],'remove',ok=False)
        self.edit('state:'+item['id'],'place','required_avoid',ok=False)
        self.assertEqual(self.state(),before)

    def test_four_cell_placement_changes_both_fields_silently_in_one_command(self):
        self.begin('네이비 레귤러',turn(named('Color',['Navy'],'네이비'),named('Fit',['Regular'],'레귤러')));self.clear_question()
        before=deepcopy(self.intent());calls=len(self.svc.gateway.calls)
        for location,(polarity,required) in panel.PLACEMENTS.items():
            row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
            self.edit(row['key'],'place',location)
            changed=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
            self.assertEqual((changed['polarity'],changed['required']),(polarity,required))
            self.assertEqual(changed['quotes'],['네이비'])
            for key in ('last_grid','chat','turn','ask','shortlist'):
                self.assertEqual(self.intent().get(key),before.get(key),key)
            self.assertEqual(len(self.svc.gateway.calls),calls)
            self.assertEqual(prefs.validate(self.state()),[])
            self.assertEqual(self.svc.state()['operation'],'idle')
        self.assertEqual([i['values'] for i in self.active('confirmed_preferences',kind='pi') if i['axis']=='Fit'],[['Regular']])

    def test_invalid_placement_is_rejected_without_partially_changing_importance(self):
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        before=deepcopy(self.state())
        for value in (None,'missing',[],{'polarity':'avoid'}):
            self.edit(row['key'],'place',value,ok=False)
            self.assertEqual(self.state(),before)

    def test_explicit_placement_does_not_turn_an_unknown_physical_fact_into_verified(self):
        self.begin('비침 없이',turn(requirement('비침 없이','fabric_opacity',verification='physical')));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.edit(row['key'],'place','required_avoid')
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.assertTrue(row['required']);self.assertEqual(row['polarity'],'avoid')
        self.edit(row['key'],'place','optional_avoid')
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.assertFalse(row['required']);self.assertTrue(row['panel_placed'])
        self.assertEqual(row['status'],'확인할 정보 부족')

    def test_placing_one_hypothesis_confirms_only_that_interpretation(self):
        self.begin('단정하게',turn(feeling('단정하게',[{'axis':'Style','values':['Minimal']}, {'axis':'Tone','values':['Dark']}])));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['can_confirm'] and r['axis']=='Style')
        self.edit(row['key'],'place','required_avoid')
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
        self.assertTrue(row['required']);self.assertEqual(row['polarity'],'avoid');self.assertFalse(row['can_confirm'])
        self.assertTrue(any(p['axis']=='Tone' for p in self.active('hypotheses')))

    def test_physical_requirement_is_still_unverified_after_edit(self):
        self.begin('비침 없이',turn(requirement('비침 없이','fabric_opacity',verification='physical')));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.edit(row['key'],'replace','비침이 적은 원단')
        rows=self.graph()['understanding']['items']
        self.assertTrue(any(r['label']=='비침이 적은 원단' and r['group']=='unverified' for r in rows))

    def test_saved_edits_do_not_block_conversation_and_record_actual_operations(self):
        from stylemate_memory.graph import study
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')),turn());self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.edit(row['key'],'replace','Beige')
        self.say('다시 보여줘')
        metrics=study.summarize(self.intent())
        self.assertEqual(metrics['study_design'],conditions.DESIGN_VERSION)
        self.assertTrue(metrics['visual_enabled']);self.assertTrue(metrics['panel_enabled'])
        self.assertEqual(metrics['panel_applied_operations'],{'replace':1})
        self.assertEqual(metrics['panel_apply_count'],0)
        self.assertEqual(metrics['panel_save_count'],1)
        self.assertEqual(metrics['panel_interaction'],'silent_next_turn')

    def test_moving_a_guess_saves_confirmation_without_a_new_chat_turn(self):
        for operation,required in [('required',True),('optional',False)]:
            self.begin('단정하게',turn(feeling('단정하게',[{'axis':'Style','values':['Minimal']}])));self.clear_question()
            row=next(r for r in self.graph()['understanding']['items'] if r['can_confirm'])
            before=deepcopy(self.intent())
            self.edit(row['key'],operation)
            self.assertNotEqual(self.state(),before['preferences'])
            self.assertEqual(self.intent()['chat'],before['chat'])
            self.assertEqual(self.intent()['last_grid'],before['last_grid'])
            preview=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Style')
            self.assertEqual(preview['required'],required)
            self.assertFalse(preview['can_confirm'])
            bucket='required_constraints' if required else 'confirmed_preferences'
            self.assertTrue(any(i.get('axis')=='Style' for i in self.active(bucket)))
            self.assertFalse(any(i.get('axis')=='Style' for i in self.active('hypotheses')))

    def test_unverified_requirement_keeps_its_status_when_moved_to_required(self):
        self.begin('비침 없이',turn(requirement('비침 없이','fabric_opacity',verification='physical')));self.clear_question()
        row=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.edit(row['key'],'required')
        changed=next(r for r in self.graph()['understanding']['items'] if r['group']=='unverified')
        self.assertTrue(changed['required'])
        self.assertEqual(changed['status'],'확인할 정보 부족')

    def test_chip_has_keywords_but_details_keep_the_full_request_and_evidence(self):
        from stylemate_memory.graph import panel
        original='단정하고 깔끔한 인상을 주는 상의를 원해요.'
        item={'kind':'feeling','text':original,'quote':original,'polarity':'prefer'}
        self.assertEqual(panel._chip_label(item, original),'단정함 · 깔끔함')
        self.assertEqual(panel._chip_label({'dimension':'reference_mood'},'선택한 옷들의 전체 분위기'),'선택한 옷들의 전체 분위기')
        self.assertEqual(panel._chip_label({'dimension':'unresolved:1'},'출근할 때 입을 옷이에요'),'출근할 때 입을 옷이에요')
        self.begin(original,turn(feeling(original,[])));self.clear_question()
        before=deepcopy(self.state())
        row=next(r for r in self.graph()['understanding']['items'] if r['kind']=='feeling')
        self.assertEqual(row['chip_label'],'단정함 · 깔끔함')
        self.assertIn(original.rstrip('.'),row['label'])
        self.assertEqual(row['quote'],original)
        self.assertEqual(self.state(),before)

    def test_keyword_formatting_preserves_negation_and_uses_the_edited_text(self):
        from stylemate_memory.graph import panel
        for text in ('비침 없이','너무 딱딱하지 않게','로고 없는 옷을 원해요.'):
            short=panel._chip_label({'kind':'visual','text':text,'quote':text},text)
            self.assertTrue(any(s in short for s in ('없이','않게','없는')),short)
        self.assertEqual(panel._chip_label({'kind':'feeling','quote':'단정한','panel_note':'수정'},'힙한'),'힙한')
        self.assertEqual(panel._chip_label({'kind':'pi','axis':'Tone','values':['Light']},'밝은 톤'),'밝은 톤')

    def test_long_compound_feeling_keeps_its_meaning_in_the_final_panel(self):
        text='과하지 않게 귀여우면서 좀 어른스러운 느낌'
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            self.begin(text,turn(feeling(text,[])))
            rows=self.graph()['understanding']['items']
            row=next(r for r in rows if r['kind']=='feeling')
            self.assertIn('귀여',row['chip_label'])
            self.assertIn('어른스러',row['chip_label'])
            self.assertIn('과하지 않게',row['chip_label'])
            self.assertEqual(row['quote'],text)
            self.assertNotEqual(row['chip_label'],'원하는')

    def test_negated_visual_target_is_repaired_without_reversing_the_preference(self):
        text='장식 없이 깔끔한 걸로'
        bad=tool('add_visual_condition',target_id=None,target='장식 없이 깔끔한',direction='absent',
                 strength='want',quote=text,en='minimal clean design with extra ornamentation')
        fixed=tool('add_visual_condition',target_id=None,target='과한 장식',direction='absent',
                   strength='want',quote=text,en='a garment with excessive ornamentation')
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            from tests.test_structured import StudyGateway
            self.service(StudyGateway([turn(feeling(text,[]),bad),turn(fixed)]))
            self.svc._graph.vision=self.make_vision()
            self.start(text)
            rows=self.graph()['understanding']['items']
            self.assertFalse(any(r['polarity']=='avoid' and '장식 없이' in r['chip_label'] for r in rows))
            self.assertTrue(any(r['polarity']=='avoid' and '과한 장식' in r['chip_label'] for r in rows))

    def test_english_negation_is_repaired_instead_of_avoiding_a_relaxed_fit(self):
        text='몸에 너무 붙는 건 싫어'
        bad=tool('add_visual_condition',target_id=None,target='몸에 너무 붙는 여유 핏',direction='absent',
                 strength='want',quote=text,en='a relaxed, non-slim fit jacket')
        fixed=tool('add_visual_condition',target_id=None,target='몸에 너무 붙는 핏',direction='absent',
                   strength='want',quote=text,en='a tight body-hugging garment')
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            from tests.test_structured import StudyGateway
            self.service(StudyGateway([turn(bad),turn(fixed)]))
            self.svc._graph.vision=self.make_vision()
            self.start(text)
            looks=prefs.active(self.state(),'confirmed_preferences',kind='visual')
            self.assertEqual([i['en'] for i in looks],['a tight body-hugging garment'])

    def test_button_size_does_not_exclude_all_buttons(self):
        text='단추 큰 건 싫어'
        bad=named('Detail',['Buttons'],text,polarity='avoid')
        fixed=tool('add_visual_condition',target_id=None,target='큰 단추',direction='absent',
                   strength='want',quote=text,en='a garment with large prominent buttons')
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            from tests.test_structured import StudyGateway
            self.service(StudyGateway([turn(bad),turn(fixed)]))
            self.svc._graph.vision=self.make_vision()
            self.start(text)
            self.assertFalse(any(i.get('axis')=='Detail' and 'Buttons' in i.get('values',[])
                                 for i in prefs.active(self.state(),'confirmed_preferences')))
            self.assertTrue(any('큰 단추' in i['chip_label'] for i in self.graph()['understanding']['items']))

    def test_disliking_logo_free_clothes_does_not_mean_disliking_logos(self):
        from stylemate_memory.graph.dialogue import pi_semantic_issue
        self.assertEqual(pi_semantic_issue('Pattern',['Logo'],'로고 없는 건 싫어',{},'avoid'),
                         'disliked_absence_not_feature_avoidance')
        self.assertIsNone(pi_semantic_issue('Pattern',['Logo'],'로고 없는 건 싫어',{},'prefer'))
        self.assertEqual(pi_semantic_issue('Pattern',['Logo'],'로고 큰 건 빼줘',{},'avoid'),
                         'logo_visibility_not_presence')

    def test_final_panel_keeps_an_explicit_physical_requirement_as_unverified(self):
        text='비치는 건 절대 싫어'
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            self.begin(text,turn(requirement(text,'fabric_opacity',summary='비침',polarity='avoid',verification='physical')))
            row=next(i for i in self.graph()['understanding']['items'] if i.get('verification')=='physical')
            self.assertEqual((row['polarity'],row['group']),('avoid','unverified'))
            self.assertTrue(row['verification_pending'])
            self.assertIn('비침',row['chip_label'])

    def test_avoiding_no_transparency_keeps_the_physical_target_affirmative(self):
        text='비치는 건 절대 싫어'
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            self.begin(text,turn(requirement(text,'fabric_opacity',summary='비침 없음',polarity='avoid',
                                            verification='physical',en='a fabric that is not see-through')))
            row=next(i for i in self.graph()['understanding']['items'] if i.get('verification')=='physical')
            self.assertEqual((row['chip_label'],row['polarity']),('피하기: 비침','avoid'))
            self.assertIsNone(self.intent()['requirements'][0]['en'])

    def test_opacity_cannot_be_misclassified_as_verified_appearance(self):
        text='비치는 건 절대 싫어'
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            self.begin(text,turn(requirement(text,'fabric_opacity',summary='비침 없음',polarity='avoid',
                    verification='appearance',en='non-sheer, opaque fabric',terms=['비침','시스루','sheer'])))
            row=next(i for i in self.graph()['understanding']['items'] if i.get('verification')=='physical')
            self.assertEqual((row['chip_label'],row['polarity'],row['group']),('피하기: 비침','avoid','unverified'))
            self.assertTrue(row['verification_pending'])
            self.assertIsNone(self.intent()['requirements'][0]['en'])

    def test_avoidance_summary_does_not_repeat_the_avoidance_operator(self):
        from stylemate_memory.graph.preferences import normalize_feature
        for quote,summary,expected,verification in (
            ('비치는 건 싫어','비침 방지','비침','physical'),
            ('로고 없는 건 싫어','로고 없음 방지','로고 없음','appearance')):
            with self.subTest(summary=summary):
                row=normalize_feature({'summary':summary,'quote':quote,'polarity':'avoid','verification':verification})
                self.assertEqual(row['summary'],expected)

    def test_visual_and_requirement_tools_cannot_invert_a_disliked_absence(self):
        text='로고 없는 건 싫어'
        bad=tool('add_visual_condition',target_id=None,target='로고',direction='absent',
                 strength='must',quote=text,en='a visible logo')
        residual=requirement(text,'logo_presence',summary='로고',polarity='avoid',en='a visible logo')
        fixed=named('Pattern',['Logo'],text,polarity='prefer')
        with patch.dict('os.environ', {'LUMI_APP':'on'}):
            from tests.test_structured import StudyGateway
            self.service(StudyGateway([turn(bad,residual),turn(fixed)]))
            self.svc._graph.vision=self.make_vision()
            self.start(text)
            rows=self.graph()['understanding']['items']
            self.assertFalse(any(r['polarity']=='avoid' and r['chip_label']=='피하기: 로고' for r in rows))
            self.assertTrue(any(r['axis']=='Pattern' and r['values']==['Logo'] and r['polarity']=='prefer' for r in rows))

    def test_legacy_apply_is_silent_and_previous_draft_survives_the_upgrade(self):
        self.begin('네이비',turn(named('Color',['Navy'],'네이비')));self.clear_question()
        intent=deepcopy(self.intent())
        row=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        intent['panel_draft']=[{'key':row['key'],'edit':{'operation':'replace','value':'Beige'}}]
        before=deepcopy(intent['last_grid'])
        panel.settle_legacy_draft(intent,self.svc.registry)
        self.assertEqual(intent['last_grid'],before)
        self.assertFalse(intent['panel_draft'])
        self.assertEqual([p['values'] for p in prefs.active(intent['preferences'],'confirmed_preferences',kind='pi')],[['Beige']])
        saved=deepcopy(self.intent()['chat']);grid=deepcopy(self.intent()['last_grid'])
        self.apply()
        self.assertEqual(self.intent()['chat'],saved)
        self.assertEqual(self.intent()['last_grid'],grid)


class UnifiedChipTests(unittest.TestCase):
    def setUp(self):
        from stylemate_memory.registry import load_registry
        self.registry=load_registry('lumi-pi-v5.1')
        self.intent={'preferences':prefs.new_state(),'requirements':[],'targets':[{'target_id':'top','garment_type':'Top'}],
                     'turn':3,'wishes':[],'hypotheses':[],'visual_conditions':[]}

    def feeling(self,text,**kwargs):
        return prefs.say_feeling(self.intent['preferences'],target_id='top',text=text,quote=text,turn=1,**kwargs)

    def pi(self,axis,values,quote,**kwargs):
        return prefs.say(self.intent['preferences'],target_id='top',axis=axis,values=values,quote=quote,turn=2,**kwargs)

    def rows(self):
        return panel.view(self.intent,self.registry)['items']

    def edit(self,row,op,value=None):
        panel._save(self.intent,[{'key':row['key'],'edit':{'operation':op,'value':value}}],self.registry)

    def test_placing_a_group_moves_all_evidence_and_keeps_its_degree_relation(self):
        quote='그래픽이 좀 적은거'
        self.pi('Pattern',['Graphic'],quote,polarity='avoid')
        visual=prefs.say_feeling(self.intent['preferences'],target_id='top',text='그래픽 적은 편',quote=quote,
                                visual=True,en='a small amount of graphics',turn=2)
        relation={'axis':'graphics','lower':None,'upper':0.2,'prompts':['few graphics','many graphics']}
        prefs.find(self.intent['preferences'],visual)[1]['degree']=deepcopy(relation)
        row,=self.rows();self.edit(row,'place','required_avoid')
        moved,=self.rows()
        self.assertEqual((moved['required'],moved['polarity']),(True,'avoid'))
        self.assertEqual(len(moved['member_keys']),2)
        active=prefs.active(self.intent['preferences'],'required_constraints','top')
        self.assertEqual(next(i for i in active if i['kind']=='visual')['polarity'],'avoid')
        self.assertEqual(next(i for i in active if i['kind']=='pi')['polarity'],'prefer','inverting a composite wish preserves its internal opposite encoding')
        self.assertEqual(next(i for i in active if i['kind']=='visual')['degree'],relation)
        self.assertEqual(prefs.active(self.intent['preferences'],'confirmed_preferences','top'),[])

    def test_placing_a_relative_wish_in_avoid_negates_its_existing_comparison(self):
        from stylemate_memory.graph import dialogue
        self.pi('Tone',['Light'],'더 밝은 쪽')
        item=prefs.active(self.intent['preferences'],'confirmed_preferences','top')[0]
        item['relative']={'base':0.5,'direction':1}
        row,=self.rows();self.edit(row,'place','optional_avoid')
        def product(score):return {'target_id':'top','v3':{'axes':{'Tone':{'score':score}}}}
        self.assertTrue(dialogue.relative_allowed(self.intent,product(0.2)))
        self.assertFalse(dialogue.relative_allowed(self.intent,product(0.8)))

    def test_style_rephrasings_and_compound_preserve_all_words_and_evidence_in_one_chip(self):
        self.feeling('빈티지와 스트릿함이 살아있으면')
        self.feeling('빈티지한거로')
        self.pi('Style',['Vintage'],'빈티지한거로 볼래')
        before=deepcopy(self.intent)
        row,=self.rows()
        self.assertEqual(row['chip_label'],'빈티지 · 스트리트')
        self.assertEqual(len(row['member_keys']),3)
        self.assertEqual(set(row['quotes']),{'빈티지와 스트릿함이 살아있으면','빈티지한거로','빈티지한거로 볼래'})
        self.assertEqual(self.intent,before)

    def test_degree_request_combines_pi_and_visual_without_losing_the_qualifier(self):
        quote='그래픽이 좀 적은거'
        self.pi('Pattern',['Graphic'],quote,polarity='avoid')
        prefs.say_feeling(self.intent['preferences'],target_id='top',text='그래픽 적은 편',quote=quote,
                          visual=True,en='a small amount of graphics',turn=2)
        row,=self.rows()
        self.assertEqual(row['chip_label'],'그래픽 적은 편')
        self.assertEqual(len(row['member_keys']),2)
        self.edit(row,'required')
        self.assertEqual(len(self.rows()),1)
        self.assertTrue(self.rows()[0]['required'])
        self.assertEqual(len(prefs.active(self.intent['preferences'],'required_constraints')),2)
        self.edit(self.rows()[0],'optional')
        self.assertFalse(prefs.active(self.intent['preferences'],'required_constraints'))
        self.edit(self.rows()[0],'remove')
        self.assertFalse(self.rows())

    def test_visual_and_request_duplicate_cannot_resurrect_after_remove(self):
        quote='이런 색감말고'
        self.feeling(quote)  # unrelated abstract context stays separate
        prefs.say_feeling(self.intent['preferences'],target_id='top',text='지금 보이는 화려한 색감 제외',quote=quote,
                          visual=True,polarity='avoid',en='vivid colors',turn=2)
        self.intent['requirements']=[{'id':'req-1','active':True,'status':'catalog','target_id':'top',
            'dimension':'color','quote':quote,'summary':'지금 보이는 화려한 색감 제외','polarity':'avoid',
            'verification':'appearance','en':'vivid colors','terms':[]}]
        duplicate=next(r for r in self.rows() if len(r['member_keys'])==2)
        self.assertEqual(duplicate['chip_label'],'피하기: 화려한 색감')
        self.edit(duplicate,'remove')
        self.assertFalse(self.intent['requirements'][0]['active'])
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(self.rows()[0]['kind'],'feeling')

    def test_replace_a_group_creates_one_replacement_with_every_original_quote(self):
        self.feeling('빈티지한거로')
        self.pi('Style',['Vintage'],'빈티지로 볼래')
        self.edit(self.rows()[0],'replace','Casual')
        row,=self.rows()
        self.assertEqual(row['values'],['Casual'])
        self.assertEqual(row['chip_label'],'캐주얼')
        self.assertEqual(set(row['quotes']),{'빈티지한거로','빈티지로 볼래'})
        self.assertEqual(len(prefs.active(self.intent['preferences'],'confirmed_preferences')),1)

    def test_same_quote_does_not_merge_or_delete_different_axes_or_scopes(self):
        self.intent['situations']=[{'key':'occasion','value':'date'}]
        self.pi('Color',['Navy'],'네이비 레귤러')
        self.pi('Fit',['Regular'],'네이비 레귤러')
        self.pi('Color',['Navy'],'네이비 레귤러',scope={'occasion':'date'})
        self.intent['requirements']=[{'id':'req-1','active':True,'target_id':'top','dimension':'fit',
            'quote':'네이비 레귤러','summary':'레귤러','status':'applied','verification':'catalog','polarity':'prefer'}]
        self.intent['wishes']=[{'target_id':'top','quote':'네이비 레귤러','pi':[{'feature':'Fit','values':['Regular']}]}]
        self.assertEqual(len(self.rows()),3)
        row=next(r for r in self.rows() if r['axis']=='Color' and not r['scope'])
        self.edit(row,'remove')
        self.assertTrue(self.intent['requirements'][0]['active'])
        self.assertEqual(len(self.intent['wishes']),1)
        self.assertEqual(len(self.rows()),2)

    def test_different_polarity_qualifiers_and_uncertainty_are_not_flattened(self):
        self.pi('Style',['Vintage'],'빈티지')
        self.pi('Style',['Vintage'],'빈티지 싫어',polarity='avoid')
        self.feeling('너무 캐주얼하지 않게')
        self.assertEqual(len(self.rows()),3)
        self.assertTrue(any('않게' in r['chip_label'] for r in self.rows()))
        self.intent['requirements']=[{'id':f'req-{n}','active':True,'target_id':'top','dimension':'sleeve_length',
            'quote':text,'summary':text,'status':'unverified','verification':'physical','polarity':'prefer'}
            for n,text in enumerate(['소매가 손등 위로 왔으면 좋겠어요','소매 둘레가 넉넉했으면 좋겠어요'])]
        self.assertEqual(len([r for r in self.rows() if r['group']=='unverified']),2)

    def test_unknown_fallback_labels_do_not_merge_unrelated_requests(self):
        self.intent['requirements']=[{'id':f'req-{n}','active':True,'target_id':'top','dimension':'other',
            'quote':text,'summary':text,'status':'pending','verification':'conversation','polarity':'prefer'}
            for n,text in enumerate(['오늘 만날 사람에게 좋은 인상을 주고 싶어요','집에 가지고 있는 옷과 같이 입고 싶어요'])]
        before=deepcopy(self.intent)
        self.assertEqual(len(panel._groups(self.intent,self.registry)),2)  # retain distinct context/evidence internally
        self.assertEqual(self.rows(),[])  # context is not an editable clothing quality
        self.assertEqual(self.intent,before)

    def test_panel_offers_one_grounded_guess_and_skips_context_and_competing_alternatives(self):
        for value in ('Dark','Medium','Light'):
            prefs.suppose(self.intent['preferences'],target_id='top',axis='Tone',values=[value],
                          source='situation',quote='면접',turn=2)
        hid=prefs.suppose(self.intent['preferences'],target_id='top',axis='Fit',values=['Slim'],
                          source='text',quote='깔끔한 실루엣',turn=2)
        before=deepcopy(self.intent)
        self.assertEqual(panel.view(self.intent,self.registry)['suggested_keys'],['state:'+hid])
        self.assertEqual(self.intent,before)
        self.intent['ask']={'axis':'Fit','target_id':'top'}
        self.assertEqual(panel.view(self.intent,self.registry)['suggested_keys'],[])
        self.intent['ask']=None
        prefs.suppose(self.intent['preferences'],target_id='top',axis='Fit',values=['Regular'],
                      source='text',quote='깔끔한 실루엣',turn=2)
        self.assertEqual(panel.view(self.intent,self.registry)['suggested_keys'],[])

    def test_appearance_unknown_is_preserved_in_a_single_visual_request_chip(self):
        prefs.say_feeling(self.intent['preferences'],target_id='top',text='작은 로고',quote='작은 로고',
                          visual=True,en='a small logo',turn=2)
        self.intent['requirements']=[{'id':'req-1','active':True,'status':'unverified','target_id':'top',
            'dimension':'logo_size','quote':'작은 로고','summary':'작은 로고','polarity':'prefer',
            'verification':'appearance','en':'a small logo','terms':[]}]
        row,=self.rows()
        self.assertEqual(row['group'],'stated')
        self.assertTrue(row['verification_pending'])
        self.assertEqual(self.intent['requirements'][0]['status'],'unverified')
        self.assertEqual(len(row['member_keys']),2)
        self.assertFalse(row['can_confirm'])

    def test_different_visual_qualifiers_on_the_same_feature_remain_distinct(self):
        for text,en in [('큰 로고','a large logo'),('작은 로고','a small logo')]:
            prefs.say_feeling(self.intent['preferences'],target_id='top',text=text,quote='가슴엔 큰 로고 소매엔 작은 로고',
                              visual=True,en=en,turn=2)
        self.assertEqual(len(self.rows()),2)


class ChipMeaningTests(unittest.TestCase):
    setUp=UnifiedChipTests.setUp
    feeling=UnifiedChipTests.feeling
    pi=UnifiedChipTests.pi
    rows=UnifiedChipTests.rows
    edit=UnifiedChipTests.edit

    def visual(self,text,quote,**kw):
        return prefs.say_feeling(self.intent['preferences'],target_id='top',text=text,quote=quote,visual=True,**kw)

    def test_duplicate_absence_is_repaired_for_search_and_quote_is_preserved(self):
        pid=self.visual('화려하지 않은 디자인','너무 화려하기보다',polarity='avoid',en='no busy loud prints or decoration')
        item=prefs.find(self.intent['preferences'],pid)[1]
        self.assertEqual(item['text'],'화려한 디자인');self.assertEqual(item['en'],'busy loud prints or decoration')
        self.assertEqual(item['quote'],'너무 화려하기보다')
        self.assertEqual(item['semantic_original']['en'],'no busy loud prints or decoration')

    def test_visual_fallback_records_the_feature_and_direction_separately_from_the_quote(self):
        from stylemate_memory.graph import dialogue
        quote='너무 털달린 옷보다'
        dialogue.record_requirements(self.intent,{'requirements':[],'kept_calls':[{'name':'add_visual_condition','args':{
            'target_id':'top','target':'털이 과하게 달린 표면','quote':quote,'direction':'absent','en':'an overly shaggy surface'}}]},[])
        row=self.intent['requirements'][0]
        self.assertEqual(row['polarity'],'avoid');self.assertEqual(row['summary'],'털이 과하게 달린 표면')
        self.assertEqual(row['quote'],quote)

    def test_legacy_echoes_become_one_avoid_chip_and_can_move_to_wanted(self):
        quote='너무 화려하기보다'
        pid=self.visual('화려한 디자인',quote,polarity='avoid',en='busy loud prints or decoration')
        prefs.find(self.intent['preferences'],pid)[1].update(text='화려하지 않은 디자인',en='no busy loud prints or decoration')
        prefs.say_feeling(self.intent['preferences'],target_id='top',text='화려하지 않은 무드',quote=quote,en='a plain understated garment')
        self.intent['requirements']=[{'id':'req-echo','active':True,'status':'catalog','target_id':'top','dimension':'ornamentation',
            'summary':'화려하지 않은 디자인','quote':quote,'polarity':'avoid','verification':'appearance','en':'no busy loud prints or decoration'}]
        before=deepcopy(self.intent);row,=self.rows()
        self.assertEqual(self.intent,before,'reading the panel is pure')
        self.assertEqual(row['chip_label'],'피하기: 화려한 디자인');self.assertEqual(row['polarity'],'avoid')
        self.assertEqual(len(row['member_keys']),3)
        self.edit(row,'place','optional_prefer')
        row,=self.rows();self.assertEqual(row['polarity'],'prefer')
        self.assertEqual(row['chip_label'],'화려한 디자인')
        visual=next(i for i in prefs.active(self.intent['preferences'],'confirmed_preferences','top') if i['kind']=='visual')
        self.assertEqual((visual['text'],visual['polarity']),('화려한 디자인','prefer'))
        self.assertEqual(row['quotes'],[quote])

    def test_equivalent_fur_degrees_merge_across_importance_but_not_amount_or_location(self):
        from stylemate_memory.graph import grid
        self.visual('털이 과하게 달린 표면','털은 너무 풍성하지 않게',polarity='avoid',required=True)
        self.visual('털이 과하게 많은 표면','털이 너무 많아',polarity='avoid')
        self.visual('살짝 복실한 표면','살짝 복실한',polarity='avoid')
        self.visual('카라에 과하게 많은 털','카라의 털은 과하지 않게',polarity='avoid')
        rows=self.rows();self.assertEqual(len(rows),3)
        main=next(r for r in rows if r['chip_label']=='피하기: 과한 털감')
        self.assertTrue(main['required']);self.assertEqual(len(main['member_keys']),2)
        effective=grid.state_items(self.intent['preferences'],'top',{})
        self.assertEqual(len(effective['required_constraints']),1);self.assertEqual(len(effective['confirmed_preferences']),2)
        self.edit(main,'place','optional_avoid');main=next(r for r in self.rows() if r['chip_label']=='피하기: 과한 털감')
        self.assertFalse(main['required']);self.assertEqual(len(main['quotes']),2)
        self.edit(main,'remove');self.assertEqual(len(self.rows()),2)

    def test_compound_mood_and_relative_body_length_keep_their_distinct_meanings(self):
        quote='단정함과 복실함의 경계'
        self.visual(quote,quote)
        prefs.say_feeling(self.intent['preferences'],target_id='top',text='단정함과 복실함이 만나는 경계의 무드를 원해요.',quote=quote)
        self.pi('Length',['Short'],'기장이 더 짧았음 좋겠어')
        pi=next(i for i in prefs.active(self.intent['preferences'],'confirmed_preferences','top') if i['kind']=='pi')
        pi['relative']={'base':3.0,'direction':-1,'source':'latest_grid'}
        self.visual('기장이 더 짧은 것','기장이 더 짧았음 좋겠어')
        rows=self.rows();self.assertEqual(len(rows),2)
        self.assertEqual({r['chip_label'] for r in rows},{'단정한 복실함','더 짧은 기장'})
        self.assertEqual(next(r for r in rows if r['chip_label']=='더 짧은 기장')['key'],'state:'+pi['id'])
        self.assertTrue(all(len(r['member_keys'])==2 for r in rows))

    def test_rejecting_absence_itself_is_not_reinterpreted_as_rejecting_presence(self):
        pid=self.visual('화려하지 않은 디자인','화려하지 않은 디자인은 싫어',polarity='avoid',en='no flashy decoration')
        item=prefs.find(self.intent['preferences'],pid)[1]
        self.assertEqual((item['text'],item['en']),('화려하지 않은 디자인','no flashy decoration'))
        row,=self.rows();self.assertEqual((row['chip_label'],row['polarity']),('화려한 디자인','prefer'))

    def test_editing_the_canonical_avoided_feature_preserves_the_displayed_direction(self):
        self.feeling('화려하지 않은 무드')
        row,=self.rows();self.assertEqual(row['polarity'],'avoid')
        self.edit(row,'replace','큰 장식')
        row,=self.rows();self.assertEqual(row['polarity'],'avoid')
        self.assertIn('큰 장식',row['chip_label'])

    def test_different_degree_relations_and_negated_compounds_are_not_merged(self):
        a=self.visual('털이 과하게 많은 표면','털의 정도')
        b=self.visual('털이 과하게 달린 표면','털의 정도')
        for pid,bound in ((a,0.1),(b,0.4)):
            prefs.find(self.intent['preferences'],pid)[1]['degree']={'axis':'fuzziness','upper':bound,'lower':None}
        self.assertEqual(len(self.rows()),2)
        self.feeling('단정함과 복실함의 경계')
        self.feeling('단정함과 복실함의 경계지만 털은 없게')
        self.assertEqual(len(self.rows()),4)


class AppChipWordTests(unittest.TestCase):
    """Final app panel: a free chip reads as a word, and the same word from two readings is one row."""

    def test_sentences_become_one_word_chip(self):
        from stylemate_memory.graph import panel
        rows = [dict(key='a', group='stated', label='좀 더 섹시한 느낌을 원함', chip_label='섹시했으면', axis=None,
                     polarity='prefer', required=False, feature='Style', quotes=['섹시했으면']),
                dict(key='b', group='stated', label='좀 더 섹시한 느낌', chip_label='좀 더 섹시한 느낌', axis=None,
                     polarity='prefer', required=False, feature='Look', quotes=['좀 더 섹시했으면 좋겠어']),
                dict(key='c', group='stated', label='목 끝까지 올라온 넥', chip_label='목 끝까지 올라온 넥', axis=None,
                     polarity='prefer', required=False, feature='Look', quotes=['목이 끝까지 올라왔으면']),
                dict(key='d', group='stated', label='목 끝까지 올라오는 넥라인', chip_label='목 끝까지 올라오는 넥라인', axis=None,
                     polarity='prefer', required=True, feature='Look', quotes=['목이 끝까지 올라왔으면'])]
        kept = panel._tidy(rows)
        self.assertEqual([(r['chip_label'], r.get('member_keys')) for r in kept],
                         [('섹시', ['a', 'b']), ('목 끝까지 올라온 넥', ['c', 'd'])])
        self.assertTrue(kept[1]['required'])
