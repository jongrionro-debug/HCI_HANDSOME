"""A category change reuses explicit shared wishes, not the previous category's constraints."""
from copy import deepcopy
import os
from unittest.mock import patch

from stylemate_memory.graph import preferences as prefs
from tests.test_structured import StructuredHarness, turn, named, feeling


class ContinuationTests(StructuredHarness):
    condition = 'L2'
    catalog_size = 64
    def test_common_preferences_continue_but_type_and_fit_do_not(self):
        with patch.dict(os.environ,{'LUMI_APP':'on'}):
            self.begin('네이비 니트, 오버핏으로 단정하게',turn(
                named('Color',['Navy'],'네이비'),named('Type',['Sweater'],'니트'),
                named('Fit',['Oversized'],'오버핏'),named('Texture',['Knit'],'니트'),feeling('단정하게',[])))
            self.clear_question()
            previous=self.svc.state()['request']['id']
            old=deepcopy(self.intent())
            self.svc.gateway.answers.append(turn(named('Type',['Blazer'],'재킷')))
            self.send({'op':'start_request','mode':'shopping','timezone':'Asia/Seoul',
                       'targets':[{'target_id':'outer','garment_type':'Outer'}],
                       'text':'이제 재킷으로 보여줘','gender':'women','situation':None,'continue_from':previous})
            current=self.intent()
            self.assertNotEqual(current['request_id'],previous)
            self.assertEqual(current['targets'],[{'target_id':'outer','garment_type':'Outer'}])
            carried=[i for b in ('required_constraints','confirmed_preferences') for i in prefs.active(current['preferences'],b)]
            self.assertTrue(any(i.get('axis')=='Color' and i['values']==['Navy'] for i in carried))
            self.assertTrue(any(i.get('kind')=='feeling' and '단정' in i['text'] for i in carried))
            self.assertFalse(any(i.get('axis')=='Fit' for i in carried))
            self.assertFalse(any(i.get('axis')=='Texture' for i in carried))
            self.assertFalse(any('Sweater' in i.get('values',[]) for i in carried))
            self.assertEqual(prefs.validate(current['preferences']),[])
            self.assertEqual(self.svc._graph.intent(previous),old)
            self.assertEqual(self.svc.state()['graph']['continued_from'],previous)

    def test_another_users_request_cannot_supply_continuation(self):
        with patch.dict(os.environ,{'LUMI_APP':'on'}):
            self.begin('네이비',turn())
            owner=self.svc
            foreign=owner.state()['request']['id']
            from stylemate_memory.app import ConsumerService
            from tests.test_structured import StudyGateway
            other=ConsumerService(self.root/f'memory-{id(owner.gateway)}.sqlite3',
                self.root/f'catalog-{id(owner.gateway)}.sqlite3',StudyGateway([]),user_id='another-user',
                image_root=self.images,engine='graph',registry=owner.registry)
            self.addCleanup(other.close)
            self.svc=other
            before=[r['id'] for r in other.state()['requests']]
            self.send({'op':'start_request','mode':'shopping','timezone':'Asia/Seoul',
                       'targets':[{'target_id':'outer','garment_type':'Outer'}],
                       'text':'재킷','gender':'women','continue_from':foreign},ok=False)
            self.assertEqual([r['id'] for r in self.svc.state()['requests']],before)

    def test_invalid_or_non_l2_continuation_is_rejected_before_creating_a_request(self):
        with patch.dict(os.environ,{'LUMI_APP':'on'}):
            self.begin('네이비',turn())
            previous=self.svc.state()['request']['id']
            before=[r['id'] for r in self.svc.state()['requests']]
            base={'op':'start_request','mode':'shopping','timezone':'Asia/Seoul',
                  'targets':[{'target_id':'outer','garment_type':'Outer'}],
                  'text':'재킷','gender':'women','continue_from':previous}
            for change in ({'continue_from':None},{'targets':None},{'targets':[{}]},{'condition':'L1'}):
                with self.subTest(change=change):
                    self.send(base|change,ok=False)
                    self.assertEqual([r['id'] for r in self.svc.state()['requests']],before)
