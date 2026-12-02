"""Editable explanation of the canonical preference state. Edits persist silently for the next conversation turn and are score-free.

Only the panel treatment exposes this view and accepts its commands. Viewing and editing never trigger retrieval or a chat reply. Each edit is validated before updating
the shared core state; the next user input uses it. Old saved drafts are retained across the upgrade.
"""
from __future__ import annotations
from copy import deepcopy
import re
from typing import Any

from ..errors import StyleMateError
from . import conditions, dialogue, intent as it, preferences as prefs, structured
from .labels import value_label

ACTIONS = ('panel_edit', 'panel_apply', 'panel_cancel')
OPERATIONS = ('confirm', 'remove', 'required', 'optional', 'replace')


def _error(code='invalid_input'):
    raise StyleMateError(code, '조건이 바뀌었어요. 패널을 확인하고 다시 수정해 주세요.')


def _items(intent):
    state = prefs.ensure(intent)
    result = {}
    for bucket in ('required_constraints', 'confirmed_preferences', 'hypotheses'):
        for item in prefs.active(state, bucket):
            result['state:' + item['id']] = (bucket, item)
    for row in dialogue.active_requirements(intent):
        # Mapped state items already explain the request; keep unsupported/physical clauses separately.
        if row.get('status') in ('pending', 'unverified', 'catalog', 'noted', 'retained'):
            result['request:' + row['id']] = ('requirements', row)
    return result


def validate_edit(intent, key, edit, registry):
    if not isinstance(key, str) or not isinstance(edit, dict) or set(edit) != {'operation', 'value'}:
        _error()
    operation, value = edit['operation'], edit['value']
    found = _items(intent).get(key)
    if operation not in OPERATIONS or not found:
        _error()
    bucket, item = found
    if operation == 'confirm' and bucket != 'hypotheses':
        _error()
    if operation != 'replace' and value is not None:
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


def _retire_legacy(intent, item):
    """An old legacy projection must not resurrect a removed/corrected interpretation on the next turn."""
    quote = item.get('quote')
    if quote:
        intent['wishes'] = [w for w in intent.get('wishes', []) if w.get('quote') != quote]
        intent['visual_conditions'] = [v for v in intent.get('visual_conditions', []) if v.get('quote') != quote]
    if item.get('axis'):
        intent['hypotheses'] = [h for h in intent.get('hypotheses', [])
                               if not (h['target_id'] == item['target_id'] and h['axis'] == item['axis'])]


def _mutate_item(intent, key, edit, registry):
    bucket, old = validate_edit(intent, key, edit, registry)
    operation, value = edit['operation'], edit['value']
    state, turn = prefs.ensure(intent), intent['turn']
    source = prefs.find(state, old.get('fea_ref')) if old.get('fea_ref') else None
    quote = old.get('quote') or (source[1].get('quote') if source else None) or '패널에서 수정'
    if bucket == 'requirements':
        if operation == 'confirm':
            _error()
        if operation == 'remove':
            old['active'] = False
        elif operation == 'replace':
            old['active'] = False
            new = dict(old, id=f"req-{len(intent['requirements'])+1}", active=True, quote=value, summary=value,
                       terms=[], en=None, status='unverified', turn=turn)
            intent['requirements'].append(new)
        else:
            old['required'] = operation == 'required'
            return
        _retire_legacy(intent, old)
        # Remove any visual proposal made from that exact requirement. Physical facts remain unverified.
        for b in ('required_constraints', 'confirmed_preferences'):
            for item in prefs.active(state, b, kind='visual'):
                if item.get('quote') == quote:
                    prefs.reject(state, item['id'], quote=quote, turn=turn)
        return
    old_id = old['id']
    if operation == 'confirm' or bucket == 'hypotheses' and operation in ('required', 'optional'):
        prefs.confirm(state, old_id, quote=quote, evidence=['panel:' + old_id], required=operation=='required', turn=turn)
        _retire_legacy(intent, old)
        return
    if operation == 'remove':
        prefs.reject(state, old_id, quote=quote, evidence=['panel:' + old_id], turn=turn)
        if old.get('kind') == 'feeling':
            for hyp in prefs.active(state, 'hypotheses'):
                if hyp.get('fea_ref') == old_id:
                    prefs.reject(state, hyp['id'], quote=quote, turn=turn)
        for r in dialogue.active_requirements(intent):
            if r.get('quote') == quote:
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
            prefs.say(state, target_id=old['target_id'], axis=old['axis'], values=old['values'], polarity=old['polarity'],
                      quote=quote, evidence=['panel:' + old_id], scope=old['scope'], required=required, turn=turn)
        elif old['kind'] in ('feeling', 'visual'):
            prefs.say_feeling(state, target_id=old['target_id'], text=old['text'], quote=quote, en=old.get('en'),
                              visual=old['kind']=='visual', polarity=old['polarity'], scope=old['scope'], required=required, turn=turn)
        else:
            _error()
        return
    if operation == 'replace':
        _retire_legacy(intent, old)
        for requirement in dialogue.active_requirements(intent):
            if requirement.get('quote') == quote:
                requirement['active'] = False
        if old['kind'] == 'pi':
            prefs.correct(state, target_id=old['target_id'], axis=old['axis'], values=[value], polarity=old['polarity'],
                          quote=value_label(old["axis"], value), evidence=['panel:' + old_id], scope=old['scope'], required=bucket=='required_constraints', turn=turn)
        elif old['kind'] in ('feeling', 'visual'):
            prefs.reject(state, old_id, quote=value, turn=turn)
            for hyp in prefs.active(state, 'hypotheses'):
                if hyp.get('fea_ref') == old_id:
                    prefs.reject(state, hyp['id'], quote=value, turn=turn)
            prefs.say_feeling(state, target_id=old['target_id'], text=value, quote=value, en=value,
                              visual=old['kind']=='visual', polarity=old['polarity'], scope=old['scope'],
                              required=bucket=='required_constraints', evidence=['panel:' + old_id], turn=turn)
            for r in dialogue.active_requirements(intent):
                if r.get('quote') == quote:
                    r['active'] = False
        else:
            _error()


def _mutate(intent, key, edit, registry):
    original = deepcopy(_items(intent).get(key, (None, {}))[1])
    source = prefs.find(prefs.ensure(intent), original.get('fea_ref')) if original.get('fea_ref') else None
    original_quote = original.get('panel_original_quote') or (source[1].get('quote') if source else None) or original.get('quote')
    keys = set(_items(intent))
    _mutate_item(intent, key, edit, registry)
    label = value_label(original['axis'], edit['value']) if original.get('kind') == 'pi' and edit['operation']=='replace' else edit.get('value')
    note = '패널에서 ‘' + label + '’로 수정' if label else {
        'confirm':'패널에서 추정을 확인', 'required':'패널에서 필수로 지정',
        'optional':'패널에서 선호로 전환'}.get(edit['operation'], '')
    for new_key, (_, item) in _items(intent).items():
        if new_key not in keys:
            item['panel_original_quote'] = original_quote
            item['panel_note'] = note
            item['panel_pending'] = True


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
    if item.get('kind') == 'pi':
        values = item.get('values') or []
        words = [value_label(item['axis'], v) for v in values[:2]]
        return ('피하기: ' if item.get('polarity') == 'avoid' else '') + ' · '.join(words) + (f' 외 {len(values)-2}개' if len(values)>2 else '')
    candidates = [label, item.get('summary'), item.get('quote')]
    if item.get('kind') == 'feeling' and not item.get('panel_note'):
        candidates = [item.get('quote'), label]
    if item.get('panel_note'):
        candidates = [label]  # after an edit the old evidence must not become the new chip title
    for candidate in candidates:
        if not candidate:
            continue
        text = re.sub(r'\s+', ' ', candidate).strip(' \"“”‘’.,!?')
        text = re.sub(r'^(?:저는|나는|제가|이번에는|최대한)\s*', '', text)
        # Remove reporting/request wrappers, not the condition or its negation.
        text = re.sub(r'\s*(?:을|를)?\s*(?:원해요|원해|원한다|원합니다|찾고 있어요|찾는다|찾아요|필요해요|필요해|필요하다)[.!?]*$', '', text)
        text = re.sub(r'\s*(?:입고 싶어요|입고 싶어|입고 싶다)[.!?]*$', '', text)
        text = re.sub(r'\s*(?:상의|하의|아우터|옷|아이템|상품)(?:을|를)?$', '', text)
        text = re.sub(r'\s*(?:인상|느낌|분위기|스타일)(?:을|를)?\s*(?:주는|보이는)$', '', text)
        text = re.sub(r'([가-힣]{2,})하고\s*', r'\1함 · ', text)
        text = re.sub(r'([가-힣]{2,})한$', r'\1함', text).strip(' ·')
        if 0 < len(text) <= 20 and not re.search(r'(?:어요|아요|에요|입니다|합니다|싶어|주세요)$', text):
            return ('피하기: ' if item.get('polarity')=='avoid' and not text.startswith('피하기:') else '') + text
    # Do not cut off an unparsed sentence and accidentally hide negation or attach a new PI interpretation.
    return {'feeling':'원하는 분위기', 'visual':'외형 조건'}.get(item.get('kind'), {
        'sleeve_length':'소매 길이', 'body_length':'몸판 기장', 'fabric_opacity':'비침 조건',
        'fabric_structure':'원단 조건', 'neckline':'목 형태', 'reference_mood':'선택한 옷의 분위기',
    }.get(item.get('dimension'), '추가 요구'))


def view(intent: dict[str, Any], registry) -> dict[str, Any]:
    state = preview(intent, registry)
    dictionary = registry.describe()['product_information']
    rows = []
    for key, (bucket, item) in _items(state).items():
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
        group = 'guess' if bucket == 'hypotheses' else 'unverified' if bucket == 'requirements' and item.get('status') in ('unverified','pending') else 'stated'
        origin = prefs.find(prefs.ensure(state), item.get('fea_ref')) if item.get('fea_ref') else None
        quote = item.get('panel_original_quote') or (origin[1].get('quote') if origin else item.get('quote'))
        choices = []
        if kind == 'pi':
            target = next((t for t in intent['targets'] if t['target_id'] == item['target_id']), None)
            spec = dictionary.get(axis, {})
            allowed = spec.get('values_by_garment_type', {}).get(target['garment_type'], spec.get('values', [])) if target else spec.get('values', [])
            choices = [{'value': v, 'label': value_label(axis, v)} for v in allowed]
        rows.append({'key': key, 'group': group, 'label': label, 'chip_label': _chip_label(item, label), 'quote': quote, 'axis': axis,
                     'values': values, 'choices': choices, 'required': bucket=='required_constraints' or bool(item.get('required')),
                     'kind': kind or 'requirement', 'pending': False,
                     'edit_note': item.get('panel_note'),
                     'status': '확인 전 추정' if group=='guess' else '확인할 정보 부족' if group=='unverified' else '사용자 요구',
                     'can_confirm': bucket=='hypotheses'})
    return {'version': conditions.DESIGN_VERSION, 'items': rows, 'dirty': False,
            'draft_count': 0, 'interaction':'silent_next_turn'}
