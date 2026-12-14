"""Editable explanation of the canonical preference state. Edits persist silently for the next conversation turn and are score-free.

Only the panel treatment exposes this view and accepts its commands. Viewing and editing never trigger retrieval or a chat reply. Each edit is validated before updating
the shared core state; the next user input uses it. Old saved drafts are retained across the upgrade.
"""
from __future__ import annotations

import os
from copy import deepcopy
import re
from typing import Any

from ..errors import StyleMateError
from . import conditions, dialogue, intent as it, preferences as prefs, structured
from .labels import value_label

ACTIONS = ('panel_edit', 'panel_apply', 'panel_cancel')
OPERATIONS = ('confirm', 'remove', 'required', 'optional', 'replace', 'prefer', 'avoid', 'place')
PLACEMENTS = {'required_prefer': ('prefer', True), 'required_avoid': ('avoid', True),
              'optional_prefer': ('prefer', False), 'optional_avoid': ('avoid', False)}
PLACEMENT_LABELS = {'required_prefer':'꼭 지킬 조건 · 원하는 것', 'required_avoid':'꼭 지킬 조건 · 피하고 싶은 것',
                    'optional_prefer':'가능하면 반영 · 원하는 것', 'optional_avoid':'가능하면 반영 · 피하고 싶은 것'}


def _error(code='invalid_input'):
    raise StyleMateError(code, '조건이 바뀌었어요. 패널을 확인하고 다시 수정해 주세요.')


def _scope(intent):
    return structured.scope(intent) if "situations" in intent else {}


def _items(intent):
    state = prefs.ensure(intent)
    result = {}
    for bucket in ('required_constraints', 'confirmed_preferences', 'hypotheses'):
        for item in prefs.active(state, bucket, scope=_scope(intent)):
            if item.get('kind') in ('feeling', 'visual') and prefs.points_only(item.get('text') or item.get('quote')):
                continue  # "이런 느낌 좋아" is the picked photos, not a wish in words
            result['state:' + item['id']] = (bucket, item)
    for row in dialogue.active_requirements(intent):
        # Navigation is not a clothing preference. Keep its ledger/evidence without showing a taste chip.
        # A residual that names a real clothing quality stays visible, even when it has no PI mapping.
        dimension = str(row.get('dimension') or '').strip().casefold().replace('-', '_')
        if (row.get('polarity') == 'explore'
                or dimension in ('exploration', 'navigation', 'pagination', 'more_results', 'similar_items',
                                 'search_request', 'recommendation_request', 'additional_request', 'conversation')):
            continue
        if dimension.startswith('unresolved:') and not re.search(
                r'소매|기장|단추|지퍼|주머니|안감|비침|통기|착용감|신축|보풀|목선|넥라인|핏|색상|색감|톤|소재|원단|패턴|로고|두께|털|광택',
                row.get('quote') or row.get('summary') or ''):
            continue
        if row.get('summary', '').strip(' “”.') in ('추가 요구', '추가 요청'):
            continue
        if prefs.points_only(row.get('summary')) or prefs.points_only(row.get('quote')) and not row.get('pi_axes'):
            continue  # "이런 느낌 유지": the meaning is the photo the user pointed at
        # Mapped state items already explain the request; keep unsupported/physical clauses separately.
        if row.get('status') in ('pending', 'unverified', 'partial', 'catalog', 'noted', 'retained'):
            result['request:' + row['id']] = ('requirements', row)
    return result


def _validate_item(intent, key, edit, registry):
    if not isinstance(key, str) or not isinstance(edit, dict) or set(edit) != {'operation', 'value'}:
        _error()
    operation, value = edit['operation'], edit['value']
    found = _items(intent).get(key)
    if operation not in OPERATIONS or not found:
        _error()
    bucket, item = found
    if operation == 'confirm' and bucket != 'hypotheses':
        _error()
    if operation == 'place' and (not isinstance(value,str) or value not in PLACEMENTS):
        _error()
    if operation not in ('replace','place') and value is not None:
        _error()
    if operation == 'replace':
        if not isinstance(value, str) or not value.strip() or len(value) > 400:
            _error()
        if item.get('kind') == 'pi':
            target = next((t for t in intent['targets'] if t['target_id'] == item['target_id']), None)
            try:
                registry.validate_binding({'domain': 'PI', 'feature': item['axis'], 'values': [value],
                                           'match': 'any', 'polarity': 'prefer', 'strength': 'soft'},
                                          target['garment_type'] if target else None)
            except Exception:
                _error()
        elif item.get('kind') == 'price':
            _error()  # budgets are not solicited or edited by this panel
    return bucket, item


def _place(intent, bucket, old, destination, quote):
    """One atomic edit changes direction and importance, preserving the selected meaning and its evidence."""
    polarity, required = PLACEMENTS[destination]
    if bucket == 'requirements':
        old['polarity'],old['required'],old['panel_placed']=polarity,required,True
        return  # Explicit importance does not verify a physical fact.
    state,turn=prefs.ensure(intent),intent['turn']
    if bucket == 'hypotheses':
        new_id=prefs.confirm(state,old['id'],quote=quote,evidence=['panel:'+old['id']],required=required,turn=turn)
        prefs.find(state,new_id)[1]['polarity']=polarity
    else:
        if old.get('polarity','prefer')==polarity and (bucket=='required_constraints')==required:return
        if old['kind']=='pi':
            new_id=prefs.say(state,target_id=old['target_id'],axis=old['axis'],values=old['values'],polarity=polarity,
                quote=quote,evidence=[*old.get('evidence_refs',[]),'panel:'+old['id']],scope=old['scope'],required=required,turn=turn)
        elif old['kind'] in ('feeling','visual'):
            new_id=prefs.say_feeling(state,target_id=old['target_id'],text=old['text'],quote=quote,en=old.get('en'),
                visual=old['kind']=='visual',polarity=polarity,scope=old['scope'],required=required,
                evidence=[*old.get('evidence_refs',[]),'panel:'+old['id']],turn=turn,feature_is_target=bool(old.get('semantic_explicit_target')))
        else:_error()
        old['status'],old['replaced_by']='superseded',new_id
    item=prefs.find(state,new_id)[1]
    for field in ('relative','degree','panel_original_quote','panel_original_quotes'):
        if old.get(field) is not None:item[field]=deepcopy(old[field])
    _retire_legacy(intent,old)


def _linked_requirement(item, row):
    if item.get('quote') != row.get('quote') or item.get('target_id') != row.get('target_id'):
        return False
    if item.get('kind') == 'pi':
        return dialogue.related(row, item, pi=True)
    if item.get('kind') == 'feeling':
        return row.get('dimension','').casefold() in ('style','feeling','mood')
    return (row.get('summary') == item.get('text')
            or bool(item.get('en') and row.get('en') == item['en']))


def _linked_visual(item, other):
    return (item.get('target_id') == other.get('target_id') and item.get('quote') == other.get('quote')
            and (other.get('target', other.get('text')) == item.get('text', item.get('summary'))
                 or bool(item.get('en') and other.get('en') == item['en'])))


def _retire_legacy(intent, item):
    """Retire this meaning only: independent axes can share an entire source sentence."""
    quote = item.get('quote')
    if quote:
        def same_wish(wish):
            if wish.get('quote') != quote or wish.get('target_id') != item.get('target_id'):
                return False
            axes = {item['axis']} if item.get('axis') else dialogue.requirement_axes(item) if item.get('dimension') else set()
            if axes:
                return bool(axes & {b['feature'] for b in wish.get('pi', [])})
            return item.get('kind') == 'feeling' and bool(wish.get('fea')) and not wish.get('pi')
        intent['wishes'] = [w for w in intent.get('wishes', []) if not same_wish(w)]
        intent['visual_conditions'] = [v for v in intent.get('visual_conditions', []) if not _linked_visual(item,v)]
    if item.get('axis'):
        intent['hypotheses'] = [h for h in intent.get('hypotheses', [])
                               if not (h['target_id'] == item['target_id'] and h['axis'] == item['axis'])]


def _mutate_item(intent, key, edit, registry, replacement_polarity=None):
    bucket, old = _validate_item(intent, key, edit, registry)
    normalized=prefs.normalize_feature(old)
    if normalized!=old:old.update(normalized)
    operation, value = edit['operation'], edit['value']
    state, turn = prefs.ensure(intent), intent['turn']
    source = prefs.find(state, old.get('fea_ref')) if old.get('fea_ref') else None
    quote = old.get('quote') or (source[1].get('quote') if source else None) or '패널에서 수정'
    if operation=='place':
        _place(intent,bucket,old,value,quote)
        return
    if bucket == 'requirements':
        if operation == 'confirm':
            _error()
        if operation == 'remove':
            old['active'] = False
        elif operation == 'replace':
            old['active'] = False
            new = dict(old, id=f"req-{len(intent['requirements'])+1}", active=True, quote=value, summary=value,
                       terms=[], en=None, status='unverified', turn=turn, polarity=replacement_polarity or old['polarity'],semantic_explicit_target=True)
            intent['requirements'].append(new)
        elif operation in ('prefer','avoid'):
            old['polarity']=operation
            return
        else:
            old['required'] = operation == 'required'
            return
        _retire_legacy(intent, old)
        # Remove any visual proposal made from that exact requirement. Physical facts remain unverified.
        for b in ('required_constraints', 'confirmed_preferences'):
            for item in prefs.active(state, b, scope=_scope(intent), kind='visual'):
                if _linked_visual(old, item):
                    prefs.reject(state, item['id'], quote=quote, turn=turn)
        return
    if operation in ('prefer','avoid'):
        if old.get('polarity','prefer')==operation:return
        if bucket=='hypotheses':
            new_id=prefs.confirm(state,old['id'],quote=quote,evidence=['panel:'+old['id']],turn=turn)
            _,old=prefs.find(state,new_id)
        if old['kind']=='pi':
            new_id=prefs.correct(state,target_id=old['target_id'],axis=old['axis'],values=old['values'],
                polarity=operation,quote=quote,evidence=['panel:'+old['id']],scope=old['scope'],
                required=bucket=='required_constraints',turn=turn)
            if old.get('relative'):prefs.find(state,new_id)[1]['relative']=deepcopy(old['relative'])
            if old.get('degree'):prefs.find(state,new_id)[1]['degree']=deepcopy(old['degree'])
        else:
            prefs.reject(state,old['id'],quote=quote,turn=turn)
            new_id=prefs.say_feeling(state,target_id=old['target_id'],text=old['text'],quote=quote,en=old.get('en'),
                visual=old['kind']=='visual',polarity=operation,scope=old.get('scope'),required=bucket=='required_constraints',
                evidence=['panel:'+old['id']],turn=turn,feature_is_target=bool(old.get('semantic_explicit_target')))
            if old.get('degree'):prefs.find(state,new_id)[1]['degree']=deepcopy(old['degree'])
        _retire_legacy(intent,old)
        return
    old_id = old['id']
    if operation == 'confirm' or bucket == 'hypotheses' and operation in ('required', 'optional'):
        prefs.confirm(state, old_id, quote=quote, evidence=['panel:' + old_id], required=operation=='required', turn=turn)
        _retire_legacy(intent, old)
        return
    if operation == 'remove':
        prefs.reject(state, old_id, quote=quote, evidence=['panel:' + old_id], turn=turn, deleted=True)
        if old.get('kind') == 'feeling':
            for hyp in prefs.active(state, 'hypotheses', scope=_scope(intent)):
                if hyp.get('fea_ref') == old_id:
                    prefs.reject(state, hyp['id'], quote=quote, turn=turn)
        for r in dialogue.active_requirements(intent):
            if _linked_requirement(old, r):
                r['active'] = False
        _retire_legacy(intent, old)
        return
    if operation == 'optional' and bucket == 'required_constraints':
        prefs.release(state, old_id, quote=quote, evidence=['panel:' + old_id], turn=turn)
        return
    if operation in ('required', 'optional'):
        # Move a state item without converting an unconfirmed interpretation into a preference.
        required = operation == 'required'
        if required == (bucket == 'required_constraints'):
            return
        prefs.reject(state, old_id, quote=quote, turn=turn)
        if old['kind'] == 'pi':
            new_id = prefs.say(state, target_id=old['target_id'], axis=old['axis'], values=old['values'], polarity=old['polarity'],
                      quote=quote, evidence=['panel:' + old_id], scope=old['scope'], required=required, turn=turn)
            if old.get('relative'):
                prefs.find(state,new_id)[1]['relative'] = deepcopy(old['relative'])
            if old.get('degree'):prefs.find(state,new_id)[1]['degree']=deepcopy(old['degree'])
        elif old['kind'] in ('feeling', 'visual'):
            new_id=prefs.say_feeling(state, target_id=old['target_id'], text=old['text'], quote=quote, en=old.get('en'),
                              visual=old['kind']=='visual', polarity=old['polarity'], scope=old['scope'], required=required, turn=turn,feature_is_target=bool(old.get('semantic_explicit_target')))
            if old.get('degree'):prefs.find(state,new_id)[1]['degree']=deepcopy(old['degree'])
        else:
            _error()
        return
    if operation == 'replace':
        _retire_legacy(intent, old)
        for requirement in dialogue.active_requirements(intent):
            if _linked_requirement(old, requirement):
                requirement['active'] = False
        if old['kind'] == 'pi':
            prefs.correct(state, target_id=old['target_id'], axis=old['axis'], values=[value], polarity=old['polarity'],
                          quote=value_label(old["axis"], value), evidence=['panel:' + old_id], scope=old['scope'], required=bucket=='required_constraints', turn=turn)
        elif old['kind'] in ('feeling', 'visual'):
            prefs.reject(state, old_id, quote=value, turn=turn)
            for hyp in prefs.active(state, 'hypotheses', scope=_scope(intent)):
                if hyp.get('fea_ref') == old_id:
                    prefs.reject(state, hyp['id'], quote=value, turn=turn)
            prefs.say_feeling(state, target_id=old['target_id'], text=value, quote=value, en=value,
                              visual=old['kind']=='visual', polarity=replacement_polarity or old['polarity'], scope=old['scope'],
                              required=bucket=='required_constraints', evidence=['panel:' + old_id], turn=turn,feature_is_target=True)
            for r in dialogue.active_requirements(intent):
                if _linked_requirement(old, r):
                    r['active'] = False
        else:
            _error()


def _mutate_single(intent, key, edit, registry, replacement_polarity=None):
    original = deepcopy(_items(intent).get(key, (None, {}))[1])
    source = prefs.find(prefs.ensure(intent), original.get('fea_ref')) if original.get('fea_ref') else None
    original_quote = original.get('panel_original_quote') or (source[1].get('quote') if source else None) or original.get('quote')
    keys = set(_items(intent))
    _mutate_item(intent, key, edit, registry,replacement_polarity)
    label = (PLACEMENT_LABELS[edit['value']] if edit['operation']=='place' else
             value_label(original['axis'], edit['value']) if original.get('kind') == 'pi' and edit['operation']=='replace' else edit.get('value'))
    note = '패널에서 ‘' + label + '’로 수정' if label else {
        'confirm':'패널에서 추정을 확인', 'required':'패널에서 필수로 지정',
        'optional':'패널에서 선호로 전환'}.get(edit['operation'], '')
    for new_key, (_, item) in _items(intent).items():
        if new_key not in keys:
            item['panel_original_quote'] = original_quote
            item['panel_note'] = note
            item['panel_pending'] = True


def validate_edit(intent, key, edit, registry):
    group = _find_group(intent, key, registry)
    if not group:
        _error()
    # A replacement becomes one canonical item; companions are retired, not each rewritten.
    primary = group['key']
    result = _validate_item(intent, primary, edit, registry)
    for member in group['member_keys']:
        if member != primary:
            _validate_item(intent, member, {'operation':'remove','value':None} if edit['operation']=='replace' else edit, registry)
    return result


def _mutate(intent, key, edit, registry):
    validate_edit(intent, key, edit, registry)
    group = _find_group(intent, key, registry)
    keys = group['member_keys']
    before = set(_items(intent))
    original_polarities={k:('avoid' if item.get('polarity')=='avoid' else 'prefer') for k,(_,item) in _items(intent).items()}
    for member in [group['key']] + [k for k in keys if k != group['key']]:
        if member not in _items(intent):
            continue  # removing a source can also retire its dependent interpretation
        operation = edit if edit['operation'] != 'replace' or member == group['key'] else {'operation':'remove','value':None}
        if edit['operation']=='place':
            direction,required=PLACEMENTS[edit['value']]
            group_direction='avoid' if group['polarity']=='avoid' else 'prefer'
            # "Prefer fewer graphics" and "avoid Graphic" express one wish with opposite encodings.
            if original_polarities[member]!=group_direction:direction='prefer' if direction=='avoid' else 'avoid'
            operation={'operation':'place','value':('required_' if required else 'optional_')+direction}
        _mutate_single(intent, member, operation, registry,group['polarity'] if edit['operation']=='replace' else None)
    # Every original wording remains available after a group edit.
    for new_key, (_, item) in _items(intent).items():
        if new_key not in before:
            item['panel_original_quotes'] = list(group['quotes'])


def preview(intent, registry):
    result = deepcopy(intent)
    for entry in intent.get('panel_draft', []):
        _mutate(result, entry['key'], entry['edit'], registry)
    return result


def validate_command(intent, action, registry):
    if not it.panel(intent) or not structured.on(intent):
        raise StyleMateError('invalid_input', '이 조건에서는 이해 패널을 제공하지 않아요.')
    if action['action'] == 'panel_edit':
        if action.get('feature') is not None:
            _error()
        validate_edit(preview(intent, registry), action.get('key'), action.get('edit'), registry)
    elif action.get('key') is not None or action.get('feature') is not None or action.get('edit') is not None:
        _error()
    elif action['action'] == 'panel_apply':
        preview(intent, registry)


def _save(intent, changes, registry):
    """Commit user edits quietly. Retrieval and dialogue only run on the user's next conversation action."""
    edited = deepcopy(intent)
    for change in changes:
        _mutate(edited, change['key'], change['edit'], registry)
    for field in ('preferences', 'requirements', 'wishes', 'hypotheses', 'visual_conditions'):
        if field in edited:
            intent[field] = edited[field]
    intent['panel_draft'] = []
    intent['panel_dirty'] = False
    intent['panel_interaction'] = 'silent_next_turn'
    for _, item in _items(intent).values():
        item['panel_pending'] = False
    if changes:
        intent['panel_search_pending'] = True
        from . import study
        study.log(intent, {'event':'panel_saved', 'changes':deepcopy(changes), 'count':len(changes),
                           'interaction':'silent_next_turn'})


def settle_legacy_draft(intent, registry):
    """An already saved old-style draft must survive the UI upgrade and be used by the next input."""
    if intent.get('panel_draft') and it.panel(intent) and structured.on(intent):
        _save(intent, intent['panel_draft'], registry)


def command(intent, event, registry):
    action = event['action']
    if action == 'panel_cancel':  # compatibility with a previously loaded page; there is no new draft UI
        intent['panel_draft'] = []
    elif action == 'panel_edit':
        settle_legacy_draft(intent, registry)
        _save(intent, [{'key':event['key'], 'edit':event['edit']}], registry)
    elif action == 'panel_apply':  # old pages can finish a saved draft, without generating a response/grid
        settle_legacy_draft(intent, registry)
    intent['panel_dirty'] = False
    intent['chat_fresh'] = False


def _chip_label(item: dict[str, Any], label: str) -> str:
    """Compact presentation only. Keep the full meaning/evidence in label/quote and never alter preferences."""
    summary=prefs.feature_summary(item)
    if summary:
        return ('피하기: ' if summary['polarity']=='avoid' else '')+summary['label']
    if item.get('kind') == 'pi':
        values = item.get('values') or []
        words = [value_label(item['axis'], v) for v in values[:2]]
        return ('피하기: ' if item.get('polarity') == 'avoid' else '') + ' · '.join(words) + (f' 외 {len(values)-2}개' if len(values)>2 else '')
    candidates = [label, item.get('summary'), item.get('quote')]
    if item.get('kind') == 'feeling' and not item.get('panel_note'):
        candidates = [item.get('quote'), label]
    if item.get('panel_note'):
        candidates = [label]  # after an edit the old evidence must not become the new chip title
    meaningful = None
    for candidate in candidates:
        if not candidate:
            continue
        text = re.sub(r'\s+', ' ', candidate).strip(' \"“”‘’.,!?')
        text = re.sub(r'^(?:저는|나는|제가|이번에는|최대한)\s*', '', text)
        if item.get('polarity') == 'avoid':
            text = re.sub(r'^지금\s*보이는\s*', '', text)
            text = re.sub(r'\s*(?:제외|기피|회피|배제|지양|싫음|거부)$', '', text).strip()
        # Remove reporting/request wrappers, not the condition or its negation.
        text = re.sub(r'\s*(?:을|를)?\s*(?:원해요|원해|원한다|원합니다|찾고 있어요|찾는다|찾아요|필요해요|필요해|필요하다|보고 싶어 해요|보고 싶어해요|선호해요)[.!?]*$', '', text)
        text = re.sub(r'\s*(?:입고 싶어요|입고 싶어|입고 싶다)[.!?]*$', '', text)
        text = re.sub(r'\s*(?:상의|하의|아우터|옷|아이템|상품)(?:을|를)?$', '', text)
        text = re.sub(r'\s*(?:인상|느낌|분위기|스타일)(?:을|를)?\s*(?:주는|보이는)$', '', text)
        text = re.sub(r'([가-힣]{2,})하고\s*', r'\1함 · ', text)
        text = re.sub(r'([가-힣]{2,})한$', r'\1함', text).strip(' ·')
        if text and meaningful is None:
            meaningful = text
        if 0 < len(text) <= 20 and not re.search(r'(?:어요|아요|에요|해요|입니다|합니다|싶어|주세요)$', text):
            return ('피하기: ' if item.get('polarity')=='avoid' and not text.startswith('피하기:') else '') + text
    # A compound request may need more than 20 characters. Keep its actual meaning
    # instead of "원하는 분위기", which _tidy would shorten further to "원하는".
    if meaningful:
        return ('피하기: ' if item.get('polarity')=='avoid' and not meaningful.startswith('피하기:') else '') + meaningful
    return {'feeling':'원하는 분위기', 'visual':'외형 조건'}.get(item.get('kind'), {
        'sleeve_length':'소매 길이', 'body_length':'몸판 기장', 'fabric_opacity':'비침 조건',
        'fabric_structure':'원단 조건', 'neckline':'목 형태', 'reference_mood':'선택한 옷의 분위기',
    }.get(item.get('dimension'), label.strip(' “”.')))


def _rows(state: dict[str, Any], registry) -> list[dict[str, Any]]:
    dictionary = registry.describe()['product_information']
    rows = []
    for key, (bucket, item) in _items(state).items():
        item=prefs.normalize_feature(item)
        kind = item.get('kind')
        values = item.get('values') or []
        axis = item.get('axis')
        if kind == 'pi':
            label = ' · '.join(value_label(axis, v) for v in values)
            label = ('피하기: ' if item.get('polarity') == 'avoid' else '') + label
        else:
            label = item.get('text') or item.get('summary') or item.get('quote') or '요구'
        if kind == 'price':
            continue
        group = 'guess' if bucket == 'hypotheses' else 'unverified' if bucket == 'requirements' and item.get('status') in ('unverified','pending','partial') else 'stated'
        origin = prefs.find(prefs.ensure(state), item.get('fea_ref')) if item.get('fea_ref') else None
        summary=prefs.feature_summary(item)
        if summary:label=('피하기: ' if summary['polarity']=='avoid' else '')+summary['label']
        quote = item.get('panel_original_quote') or (origin[1].get('quote') if origin else item.get('quote'))
        choices = []
        if kind == 'pi':
            target = next((t for t in state['targets'] if t['target_id'] == item['target_id']), None)
            spec = dictionary.get(axis, {})
            allowed = spec.get('values_by_garment_type', {}).get(target['garment_type'], spec.get('values', [])) if target else spec.get('values', [])
            choices = [{'value': v, 'label': value_label(axis, v)} for v in allowed]
        rows.append({'key': key, 'group': group, 'label': label, 'chip_label': _chip_label(item, label), 'quote': quote, 'axis': axis,
                     'values': values, 'choices': choices, 'required': bucket=='required_constraints' or bool(item.get('required')),
                     'kind': kind or 'requirement', 'polarity':summary['polarity'] if summary else item.get('polarity','prefer'), 'pending': False,
                     'panel_placed':bool(item.get('panel_placed')),
                     'edit_note': item.get('panel_note'),
                     'target_id': item.get('target_id'), 'scope': item.get('scope') or {},
                     'quotes': list(dict.fromkeys(item.get('panel_original_quotes') or [quote])) if quote else [],
                     'status': ('상황에서 추정' if item.get('source')=='situation' else '확인 전 추정') if group=='guess'
                               else '확인할 정보 부족' if group=='unverified' else '사용자 요구',
                     'source': item.get('source'),
                     'verification': item.get('verification'),
                     'origin_label': prefs.ORIGIN_LABELS['system' if group=='guess' else 'user'],
                     'can_confirm': bucket=='hypotheses'})
    return rows


def _plain(text):
    return re.sub(r'[\W_]+', '', str(text or '').casefold())


def _concept(item, dictionary):
    """Only literal dictionary words identify concepts. Abstract moods are never guessed into PI here."""
    kind = item.get('kind')
    if kind == 'pi':
        return item['axis'], frozenset(item['values'])
    text = (item.get('quote') if kind == 'feeling' and not item.get('panel_note') else item.get('text') or item.get('summary') or item.get('quote')) or ''
    # A negative sentence must not become a positive style keyword merely because it contains the name.
    if kind == 'feeling' and item.get('polarity') != 'avoid' and re.search(r'않|말고|싫|제외|피하|없는', text):
        return None
    found = {}
    aliases = {('Style','Street'): ('스트릿',), ('Style','Sporty'): ('스포츠 스타일',)}
    for axis in ('Style','Pattern','Detail','Texture','Tone','Color','Type'):
        for value in dictionary.get(axis, {}).get('values', []):
            words = [value_label(axis, value), *aliases.get((axis, value), ())]
            ko_match = any(len(word) >= 2 and word in text for word in words)
            en_match = bool(re.search(r'(?<![a-z])' + re.escape(value.casefold()) + r'(?![a-z])', text.casefold()))
            if ko_match or en_match:
                found.setdefault(axis, set()).add(value)
    # 니트 can name Type or Texture: do not disambiguate a free-text request in the presentation layer.
    if len(found) != 1:
        return None
    axis, values = next(iter(found.items()))
    if kind == 'feeling' and axis != 'Style':
        return None
    return axis, frozenset(values)


def _descriptor(row, item, dictionary):
    item=prefs.normalize_feature(item)
    concept = _concept(item, dictionary)
    text = item.get('text') or item.get('summary') or item.get('quote') or row['label']
    compact=_plain(text)
    if not concept and not re.search(r'털|복실|핏|색|기장|단추|카라|살짝|너무|과하|덜',text):
        for word in ('단정','깔끔','귀여','포근'):
            if word in text:compact=word;break
    return {'concept': concept, 'text': compact, 'quote': item.get('quote') or '',
            'en': item.get('en'), 'polarity': row['polarity'], 'physical': item.get('verification') == 'physical',
            'semantic':prefs.feature_summary(item), 'relative':item.get('relative'), 'degree':item.get('degree')}


def _same_group(a, b):
    if (a['target_id'],a['scope']) != (b['target_id'],b['scope']):
        return False
    if (a['group']=='guess') != (b['group']=='guess'):
        return False
    x,y = a['_meaning'],b['_meaning']
    if x['physical'] != y['physical']:
        return False
    for relation in ('degree','relative'):
        if x[relation] and y[relation] and x[relation]!=y[relation]:return False
        if bool(x[relation])!=bool(y[relation]) and x['quote']!=y['quote']:return False
    if x['semantic'] and y['semantic'] and x['semantic']['key']==y['semantic']['key']:
        return x['polarity']==y['polarity']
    # a said feeling and its request-ledger line ("따뜻한" -> "따뜻한 패딩") are one wish, not a feeling and a 종류
    if {a['kind'], b['kind']} == {'feeling', 'requirement'} and x['quote'] and x['quote'] == y['quote']:
        return x['polarity'] == y['polarity']
    if x['polarity'] == y['polarity'] and x['text'] == y['text']:
        if x['concept'] == y['concept'] or not x['concept'] and not y['concept']:
            return True
        if a['kind'] != 'pi' and b['kind'] != 'pi' and (not x['concept'] or not y['concept']):
            return True
    if not x['concept'] or not y['concept'] or x['concept'][0] != y['concept'][0]:
        return False
    axis = x['concept'][0]
    if axis == 'Style' and x['polarity'] == y['polarity']:
        return bool(x['concept'][1] & y['concept'][1])
    # PI and residual vision can express the same feature at different precision/direction
    # (avoid Graphic vs prefer fewer graphics). Link only to the same original clause.
    if x['quote'] == y['quote'] and x['concept'][1] == y['concept'][1]:
        if 'pi' in (a['kind'],b['kind']):
            return x['polarity'] == y['polarity'] or bool(re.search(r'적|덜|줄|less|fewer', x['quote'], re.I))
        return bool(x['en'] and x['en']==y['en'] and x['polarity']==y['polarity'])
    if a['kind'] == b['kind'] == 'pi':
        return x['polarity'] == y['polarity'] and x['concept'] == y['concept']
    return False


def _groups(intent, registry):
    dictionary = registry.describe()['product_information']
    raw = _items(intent)
    rows = _rows(intent, registry)
    for row in rows:
        row['_meaning'] = _descriptor(row, raw[row['key']][1], dictionary)
    groups = []
    for row in rows:
        linked = [group for group in groups if any(_same_group(row, other) for other in group)]
        merged = [row]
        for group in linked:
            groups.remove(group)
            merged += group
        groups.append(merged)
    result = []
    for members in groups:
        # A visual residual preserves qualifiers; otherwise prefer the explicit PI editor.
        # The final app names the dictionary value ("피하기: 와이드") over the model's paraphrase of the same words.
        kinds = {'pi':0,'visual':1,'requirement':2} if _app() else {'visual':0,'requirement':1,'pi':2}
        primary = min(members, key=lambda r: (not bool(r['_meaning']['degree'] or r['_meaning']['relative']),
                                             kinds.get(r['kind'],3),
                                             not r['required'], rows.index(r)))
        item = {k:v for k,v in primary.items() if k != '_meaning'}
        item['feature'] = _feature(primary, raw[primary['key']][1], primary['_meaning'])
        item['feature_label'] = _feature_label(item['feature'], dictionary)
        item['member_keys'] = [primary['key']] + [r['key'] for r in members if r['key'] != primary['key']]
        item['required'] = any(r['required'] for r in members)
        item['panel_placed'] = any(r['panel_placed'] for r in members)
        item['polarity'] = primary['_meaning']['polarity']
        item['verification_pending']=any(r['group']=='unverified' for r in members)
        if item['verification_pending'] and any(r['group']=='stated' for r in members):
            item['group'],item['status']='stated','사용자 요구 · 상품 정보 확인 필요'
        elif item['verification_pending']:
            item['group'],item['status'] = 'unverified','확인할 정보 부족'
        item['quotes'] = list(dict.fromkeys(q for r in members for q in r['quotes'] if q))
        item['quote'] = primary['quote']
        styles = set().union(*(r['_meaning']['concept'][1] for r in members
                              if r['_meaning']['concept'] and r['_meaning']['concept'][0]=='Style'))
        if styles:
            order = dictionary['Style']['values']
            words = [value_label('Style', v) for v in order if v in styles]
            title = ('피하기: ' if primary['_meaning']['polarity']=='avoid' else '') + ' · '.join(words)
            item['chip_label'] = title
            if len(members)>1:
                item['label'] = title
            if primary['kind']=='pi':
                item['values'] = [v for v in order if v in styles]
        # Restoring groups in source order keeps the panel stable after a pure read.
        result.append((min(rows.index(r) for r in members), item))
    return [row for _,row in sorted(result,key=lambda r:r[0])]


# Every visible chip names a clothing feature. Other is an internal classification fallback filtered out by
# view(); it is never an extra-requirement box. Presentation never changes a preference or confirms a guess.
FEATURE_ORDER = ('Type', 'Style', 'Color', 'Tone', 'Fit', 'Silhouette', 'Length', 'Fabric', 'Texture', 'Pattern', 'Detail', 'Weight',
                 'Brand', 'Look', 'Other')
FEATURE_LABELS = {'Style': '스타일·분위기', 'Look': '외형', 'Other': '그 밖의 요구'}
FAMILY_FEATURES = {'body_length': 'Length', 'sleeve_length': 'Length', 'tone': 'Tone', 'surface': 'Texture',
                   'fur_amount': 'Texture', 'fur_look': 'Texture', 'mood_blend': 'Style', 'ornamentation': 'Detail'}
DIMENSION_FEATURES = {'sleeve_length': 'Length', 'body_length': 'Length', 'fabric_opacity': 'Fabric',
                      'fabric_structure': 'Fabric', 'neckline': 'Detail', 'reference_mood': 'Style',
                      'logo_size': 'Detail', 'button_size': 'Detail', 'button_visibility': 'Detail',
                      'comfort': 'Look', 'breathability': 'Fabric', 'stretch': 'Fabric'}


def _feature(row, item, meaning):
    if row['kind'] == 'pi' and row.get('axis') in FEATURE_ORDER:
        return row['axis']
    semantic = meaning.get('semantic')
    if semantic and isinstance(semantic.get('key'), tuple) and semantic['key'][0] in FAMILY_FEATURES:
        return FAMILY_FEATURES[semantic['key'][0]]
    if meaning.get('concept') and meaning['concept'][0] in FEATURE_ORDER:
        return meaning['concept'][0]
    dimension = str(item.get('dimension') or '').strip().casefold().replace('-', '_')
    if dimension in DIMENSION_FEATURES:
        return DIMENSION_FEATURES[dimension]
    titled = dimension[:1].upper() + dimension[1:]
    if titled in FEATURE_ORDER[:-2]:  # not Look / Other
        return titled
    if row['kind'] == 'feeling':
        return 'Style'
    if row['kind'] == 'visual':
        return 'Look'
    if dimension.startswith('unresolved:'):
        text = item.get('quote') or item.get('summary') or ''
        for feature, words in (('Length', r'소매|기장'), ('Detail', r'단추|지퍼|주머니|목선|넥라인|로고'),
                               ('Fabric', r'안감|비침|통기|신축|소재|원단'), ('Texture', r'보풀|털|광택'),
                               ('Fit', r'핏'), ('Color', r'색상|색감'), ('Tone', r'톤'), ('Weight', r'두께')):
            if re.search(words, text):
                return feature
    return 'Other'


def _feature_label(feature, dictionary):
    if feature in FEATURE_LABELS:
        return FEATURE_LABELS[feature]
    return re.sub(r'\s*\(.*?\)', '', dictionary.get(feature, {}).get('label_ko') or feature)


def _find_group(intent, key, registry):
    if not isinstance(key, str):
        return None
    groups = _groups(intent, registry)
    if _app():  # an edit reaches what the shopper saw merged into this row (_tidy)
        groups = _tidy(groups) + [g for g in groups if g.get('axis') is None and g.get('group') == 'unverified']
    return next((g for g in groups if key in g['member_keys']), None)


def _app() -> bool:
    return os.environ.get('LUMI_APP', 'off').strip().casefold() == 'on'


AXIS_NOUNS = ('톤', '핏', '기장', '소매', '두께', '색감', '무늬', '소재', '디테일')


def _words(text: str) -> str:
    return re.sub(r'^피하기:\s*|\s*(피하기|빼고|싫어요?)$', '', str(text or '')).strip()


_LEAD = re.compile(r'^(?:좀\s*더|조금\s*더|약간|살짝|너무|훨씬|더|좀)\s+')
_TAIL = re.compile(r'\s*(?:(?:한|인|스러운|스런|해\s*보이는)\s*)?(?:느낌|분위기|스타일|무드|감성|룩|옷)(?:을|를|이|가)?(?:\s*원함|\s*원해요?)?$'
                   r'|(?:했으면|하였으면|였으면|이었으면|했으면\s*좋겠어요?|하면\s*좋겠어요?|했으면\s*해요?|해\s*보이게|하게|해요?)$')


def _word_form(text: str) -> str:
    """A chip reads as a word, not the user's sentence: "좀 더 섹시한 느낌" / "섹시했으면" -> "섹시"."""
    word = str(text or '').strip()
    if len(word) > 20 or re.search(r'지만|면서|고\s', word):
        return word  # compound meaning is more useful than a short, truncated adjective
    for _ in range(3):
        shorter = _TAIL.sub('', _LEAD.sub('', word)).strip()
        if len(shorter) < 2 or shorter == word:
            break
        word = shorter
    return word


def _same_words(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Same feature and labels that start the same way (5+ letters, spaces ignored). One sentence can hold two
    needs ("목까지 올라오고 단추도"), so a shared quote alone is not enough."""
    if a.get('feature') != b.get('feature'):
        return False
    x, y = (re.sub(r"\s+", "", r.get('label') or '') for r in (a, b))
    n = 0
    while n < min(len(x), len(y)) and x[n] == y[n]:
        n += 1
    return n >= 5


def _tokens(text):
    return [t for t in re.findall(r'[가-힣A-Za-z]{2,}', str(text or '').replace('피하기', '')) if t not in ('느낌', '스타일')]


def _tidy(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Final LUMI panel (2026-12-11): what reads as noise to a shopper is folded away, never lost.
    - an unread residual ("좀 더 색감 있는걸로", unverified) is not shown; explicit physical needs stay visible;
    - a free-text item that only repeats a dictionary item of the same direction ("니트" under "스웨터·니트",
      "칙칙한 톤" beside "어두운 톤") is merged into it, so removing the one removes both."""
    shown, folded = [], []
    for row in rows:
        if row.get('axis') is None and row.get('group') == 'unverified' and row.get('verification') != 'physical':
            continue
        shown.append(row)
    keep = []
    for row in shown:
        if row.get('axis') is not None or row.get('group') == 'guess':
            keep.append(row)
            continue
        words = _word_form(_words(row.get('chip_label') or row.get('label')))
        same = [r for r in shown if r is not row and r.get('axis') is not None and r['polarity'] == row['polarity']]
        host = next((r for r in same if words and words in _words(r.get('chip_label') or r.get('label'))), None)
        # one sentence read twice ("색만 밝게" -> 밝은 톤 + "밝은 색상"): a shared word under the same quote is one row
        host = host or next((r for r in same if row.get('quote') and row['quote'] in (r.get('quotes') or [r.get('quote')])
                             and set(_tokens(row.get('chip_label') or row.get('label')))
                             & set(_tokens(r.get('chip_label') or r.get('label')))), None)
        host = host or next((r for r in same for noun in AXIS_NOUNS
                             if noun in words and noun in _words(r.get('chip_label') or r.get('label'))), None)
        # two free readings of the same words ("목 끝까지 올라온 넥" / "목 끝까지 올라오는 넥라인") are one row
        host = host or next((r for r in keep if r.get('axis') is None and r.get('group') != 'guess'
                             and r['polarity'] == row['polarity']
                             and (_words(r.get('chip_label')) == words or _same_words(r, row)
                                  # one sentence, one direction, read as two looks ("반짝이는 건 빼줘") is one wish
                                  or (row.get('quote') and row['quote'] in (r.get('quotes') or [r.get('quote')])))), None)
        if host is None:
            row['chip_label'] = ('피하기: ' if row['polarity'] == 'avoid' else '') + words if words else row.get('chip_label')
            keep.append(row)
        else:
            host['required'] = bool(host.get('required') or row.get('required'))
            host['member_keys'] = list(dict.fromkeys([*host.get('member_keys', [host['key']]), *row.get('member_keys', [row['key']])]))
            host.setdefault('quotes', [])
            for quote in row.get('quotes') or []:
                if quote not in host['quotes']:
                    host['quotes'].append(quote)
    return keep


def view(intent: dict[str, Any], registry) -> dict[str, Any]:
    rows = [r for r in _groups(preview(intent, registry), registry) if r['feature'] != 'Other']
    # The panel is not another questionnaire. Context-derived guesses and competing readings of one axis
    # stay internal. Offer at most one concrete reading grounded in the user's words/photos, and do not repeat
    # the same axis that the conversation is already asking about. No hypothesis is implicitly confirmed.
    guesses = [r for r in rows if r['group'] == 'guess' and not r.get('panel_placed')]
    counts = {}
    for row in guesses:
        pair = (row.get('target_id'), row['feature'])
        counts[pair] = counts.get(pair, 0) + 1
    ask = intent.get('ask') or {}
    useful = [r for r in guesses if r.get('source') != 'situation' and r.get('quote')
              and counts[(r.get('target_id'), r['feature'])] == 1
              and not (ask.get('axis') == r.get('axis') and ask.get('target_id') == r.get('target_id'))]
    priorities = {'common_pi': 0, 'siglip_style': 1, 'text': 2, 'siglip_feeling': 3}
    useful.sort(key=lambda r: priorities.get(r.get('source'), 4))
    if _app():
        rows = _tidy(rows)
    return {'version': conditions.DESIGN_VERSION, 'items': rows, 'feature_order': list(FEATURE_ORDER), 'dirty': False,
            'draft_count': 0, 'interaction':'silent_next_turn',
            'suggested_keys': [r['key'] for r in useful[:1]],
            'search_pending': bool(intent.get('panel_search_pending'))}
