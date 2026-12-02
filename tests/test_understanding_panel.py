"""New RQ contrast: identical visual core, L2-only silent explanation/edit panel; no external model."""
from copy import deepcopy
from unittest.mock import patch

from stylemate_memory.graph import conditions, panel, preferences as prefs, scoring
from tests.test_structured import StructuredHarness, named, feeling, turn
from tests.test_dialogue import requirement


class UnderstandingPanelTests(StructuredHarness):
    condition = 'L2'
    catalog_size = 64

    def edit(self, key, operation, value=None, ok=True):
        return self.send({'op':'adjust_intent','action':'panel_edit','key':key,'feature':None,
                          'edit':{'operation':operation,'value':value}}, ok=ok)

    def apply(self):
        return self.send({'op':'adjust_intent','action':'panel_apply','key':None,'feature':None})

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
        changed=next(r for r in self.graph()['understanding']['items'] if r['axis']=='Color')
        self.assertEqual(changed['quote'],'네이비')
        self.assertIn('베이지',changed['edit_note'])
        self.assertFalse(changed['pending'])
        self.assertFalse(any(r['active'] and r['quote']=='네이비' for r in self.intent().get('requirements',[])))
        self.say('같은 조건으로 더 보여줘')
        self.assertTrue(all(c['facts']['Color']==['Beige'] for c in self.cards()))
        self.assertNotEqual(self.intent()['last_grid']['set_id'],before['last_grid']['set_id'])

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
        self.assertEqual(self.state(),before)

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
        self.assertEqual(panel._chip_label({'dimension':'unresolved:1'},'출근할 때 입을 옷이에요'),'추가 요구')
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
