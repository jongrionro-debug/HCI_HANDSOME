"""Explicit final-app category changes, scoped to the same device/user.

Request targets remain immutable. A new request carries only the user's shared
preferences; old candidates, questions and category-specific fits never migrate.
The previous request stays intact and can be reopened from the new conversation.
"""
from copy import deepcopy
import re

from ..errors import StyleMateError
from . import preferences as prefs
from . import talk

SHARED_AXES = frozenset(('Color', 'Tone', 'Style', 'Pattern'))


def prepare(service, request_id, targets):
    if (not talk.enabled() or not isinstance(request_id, str) or not request_id
            or not isinstance(targets, list) or len(targets) != 1 or not isinstance(targets[0], dict)
            or not isinstance(targets[0].get('target_id'), str) or not targets[0]['target_id']
            or targets[0].get('garment_type') not in talk.GARMENTS):
        raise StyleMateError('invalid_input')
    snapshot = service._snapshot(request_id)  # ownership, retention and contract checks
    old = service._graph.intent(request_id)
    if (snapshot['request']['mode'] != 'shopping' or not old or old.get('condition') != 'L2'
            or len(old['targets']) != 1 or request_id in service._jobs):
        raise StyleMateError('context_blocked')
    target = targets[0]
    if target['garment_type'] == old['targets'][0]['garment_type']:
        raise StyleMateError('invalid_input')
    state = prefs.new_state()
    # Descriptions are reused as looks, without the old category's noun.
    types = service.registry.describe()['product_information']['Type']['values']
    names = sorted((re.sub(r'(?<!^)(?=[A-Z])', ' ', v).lower() for v in types), key=len, reverse=True)
    nouns = re.compile(r'\b(?:' + '|'.join(re.escape(v) for v in names) + r')s?\b', re.I)
    for bucket in ('required_constraints', 'confirmed_preferences'):
        for item in prefs.active(prefs.ensure(old), bucket, old['targets'][0]['target_id'],
                                 {s['key']: s['value'] for s in old['situations']}):
            if item['kind'] == 'pi':
                if item['axis'] not in SHARED_AXES:
                    continue
                try:
                    service.registry.validate_binding({'domain': 'PI', 'feature': item['axis'],
                        'values': item['values'], 'match': 'any', 'polarity': item['polarity'],
                        'strength': 'hard' if bucket == 'required_constraints' else 'soft'}, target['garment_type'])
                except Exception:
                    continue
            elif item['kind'] not in ('feeling', 'price'):
                continue
            copied = deepcopy(item)
            state['seq'] += 1
            copied.update(id=f"continued-{state['seq']}", target_id=target['target_id'], turn=0, replaced_by=None)
            copied.pop('fea_ref', None)
            copied['continued_from'] = {'request_id': request_id, 'item_id': item['id']}
            if copied.get('en'):
                copied['en'] = nouns.sub('garment', copied['en'])
            state[bucket].append(copied)
    return {'request_id': request_id, 'preferences': state, 'situations': deepcopy(old['situations'])}
