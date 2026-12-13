"""Current-turn context shared by research screens. References are not saved likes.

The structured agent sees explicit references, concise history and evidence state. Retrieval keeps the
reference look inside preference tiers; only the attributes actually requested become preference edits.
B receives the same reference IDs/history through its own raw-product payload, never this PI summary.
"""
from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from . import preferences as prefs
from . import conversation
from .labels import value_label


def begin(intent: dict[str, Any], event: dict[str, Any], products: list[dict[str, Any]],
          dictionary: dict[str, Any] | None = None) -> None:
    if event['type'] == 'save':
        return
    if dictionary is not None:
        repair_mappings(intent, dictionary)
    intent.pop('dialogue_issue', None)
    intent['explore_direction'] = False
    intent['requirement_turn'] = []
    intent['previous_grid_facts'] = [deepcopy(c.get('facts', {})) for c in (intent.get('last_grid') or {}).get('cards', [])]
    intent['turn_changes'] = []
    intent['relative_comparisons'] = []
    intent['dialogue_was_started'] = bool(intent.get('turn'))
    intent['dialogue_before'] = deepcopy((intent.get('preferences') or {}).get('confirmed_preferences', [])
                                        + (intent.get('preferences') or {}).get('required_constraints', []))
    signal = event.get('grid') or {}
    # Photo references belong to one submitted request; conversation preferences persist separately.
    intent.pop('refinement', None)
    cards = (intent.get('last_grid') or {}).get('cards', [])
    ids = signal.get('references') or (signal.get('selected') if event.get('chat_text') else []) or []
    references = [c['product_id'] for c in cards if c['candidate_id'] in ids]
    automatic = False
    text = event.get('chat_text') or ''
    # Only a visible recommendation grid can be the implicit subject. A question's images,
    # old grids, shortlist dialogs and generic 'show more' are different contexts.
    if (intent.get('condition') in ('B','L1','L2') and not references and not ids and text and is_relative_text(text) and not event.get('start')
            and not intent.get('ask') and not (intent.get('last_grid') or {}).get('compare')):
        references = [c['product_id'] for c in cards if c['product_id'] not in intent.get('hidden', [])]
        automatic = bool(references)
    if references:
        intent['refinement'] = {'product_ids': references, 'changed_axes': [],
                                'source': 'latest_grid' if automatic else 'selection', 'automatic': automatic,
                                'all_members': bool(re.search(r'(?:모두|전부).{0,12}(?:보다|더)|가장\s*(?:어두|밝|짧|길|얇|두꺼|슬림|넉넉).{0,12}보다', text))}

    if event.get('chat_text') and intent.get('refinement'):
        intent['reference_turn'] = True
        by_id = {p['product_id']: p for p in products}
        if not automatic:
            intent['chat_in']['references'] = [{k: by_id[pid].get(k) for k in ('product_id', 'image_id', 'image_version')}
                                               for pid in intent['refinement']['product_ids'] if pid in by_id]
        else:
            intent['chat_in']['comparison_basis'] = {'source':'latest_grid', 'count':len(references)}
    else:
        intent['reference_turn'] = False


def payload(intent: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    ids = (intent.get('refinement') or {}).get('product_ids', [])
    history = conversation.history(intent,products)
    state = prefs.ensure(intent)
    return {'session_context':conversation.context(intent,products), 'reference_context': reference_context(intent),
            'reference_products': [{k: p.get(k) for k in ('product_id', 'target_id', 'title', 'facts')}
                                   for p in products if p['product_id'] in ids],
            'history': history,
            'panel_changes': [e['changes'] for e in intent.get('study_log', []) if e.get('event')=='panel_saved'][-8:],
            'requirements': [{k: r.get(k) for k in ('id', 'target_id', 'dimension', 'quote', 'summary', 'polarity', 'status')}
                             for r in active_requirements(intent)],
            'preferences': [{k: item.get(k) for k in ('id', 'kind', 'target_id', 'scope', 'axis', 'values', 'text', 'quote', 'polarity', 'relative')}
                            | {'required': bucket == 'required_constraints'}
                            for bucket in ('required_constraints', 'confirmed_preferences')
                            for item in prefs.active(state, bucket)],
            'policy': 'shortlisted items are storage only; explicit reference edits are current intent; panel changes are explicit user instructions, already reflected in preferences, and supersede older dialogue unless the current text corrects them'}


def finish(intent: dict[str, Any]) -> None:
    literal_style_exclusions(intent)
    before = {p['id']: p for p in intent.get('dialogue_before', [])}
    state = prefs.ensure(intent)
    changed = [p for b in ('required_constraints', 'confirmed_preferences') for p in prefs.active(state, b)
               if p != before.get(p['id'])]
    intent['turn_changes'] = [{'axis': p.get('axis'), 'values': p.get('values', []), 'kind': p['kind'],
                               'quote': p['quote'], 'polarity': p.get('polarity'), 'target_id': p.get('target_id')} for p in changed]
    if intent.get('refinement'):
        intent['refinement']['changed_axes'] = list(dict.fromkeys(intent['refinement'].get('changed_axes', [])
                                                   + [p['axis'] for p in changed if p.get('axis')]))


def relative_moves(text: str) -> list[dict[str, Any]]:
    """Literal ordered edits only. Preserve every clause; abstain on negated/ambiguous comparisons."""
    rules = [('Fit', -1, r'더\s*(?:핏|슬림)|너무\s*(?:커|크)|덜\s*넉넉|slimmer|tighter'),
             ('Fit', 1, r'더\s*(?:여유|넉넉)|너무\s*(?:끼|작)|looser'),
             ('Tone', -1, r'더\s*(?:어두|어둡)|너무\s*밝|darker'),
             ('Tone', 1, r'더\s*밝|너무\s*(?:어두|어둡)|brighter'),
             ('Length', -1, r'더\s*짧|shorter'), ('Length', 1, r'더\s*길|longer'),
             ('Weight', -1, r'더\s*얇|thinner'), ('Weight', 1, r'더\s*두꺼|thicker')]
    found = []
    for clause in re.split(r'[,，.!?\n]|그리고\s*|하지만\s*|근데\s*', text):
        clause = clause.strip()
        if not clause or re.search(r'않|아니|싫|말고|빼|제외|피하|보다가|더\s*이상', clause):
            continue
        for axis, direction, pattern in rules:
            if re.search(pattern,clause,re.I) and not (axis=='Length' and re.search(r'소매|팔',clause)):
                found.append({'axis':axis,'direction':direction,'step':'step_large' if re.search(r'훨씬|아주|많이',clause) else 'step_small','quote':clause[:400]})
    # Opposite moves on the same axis need interpretation, not a forced regex choice.
    return [m for m in found if len({n['direction'] for n in found if n['axis']==m['axis']})==1]


def is_relative_text(text: str) -> bool:
    if relative_moves(text):
        return True
    # Qualitative comparisons still go to the LLM, with the same explicit subject.
    return bool(re.search(r'(?:더|덜)\s*(?:어두|어둡|밝|슬림|핏|여유|넉넉|얇|두꺼|짧|길|캐주얼|클래식|힙|화려|단정|깔끔|빈티지|페미닌|부드럽|차분)|'
                          r'(?:more|less)\s+(?:casual|formal|vintage|feminine)|(?:패턴|그래픽|로고).{0,8}(?:덜|더|적게|적은)',text,re.I))


def reference_context(intent: dict[str, Any]) -> dict[str, Any] | None:
    context = intent.get('refinement') or {}
    if not context.get('product_ids'):
        return None
    return {k:deepcopy(context[k]) for k in ('source','automatic','product_ids','all_members') if k in context}


def basis_label(intent: dict[str, Any]) -> str:
    context = intent.get('refinement') or {}
    count = len(context.get('product_ids', []))
    if not count:return ''
    if context.get('source')=='shortlist':return f'후보함의 {count}벌'
    if context.get('source')=='named_product':return f'말씀하신 상품 {count}벌'
    if context.get('source')=='conversation_focus':return f'앞서 기준으로 보신 {count}벌'
    return (f'방금 추천한 {count}벌 모두' if context.get('all_members') else f'방금 추천한 {count}벌의 전반적인 특징') if context.get('automatic') else f'선택하신 {count}벌'



def ordinal_fallback(intent: dict[str, Any], text: str) -> list[dict[str, Any]]:
    refs = (intent.get('refinement') or {}).get('product_ids', [])
    return [dict(move,base_product_id=refs[0]) for move in relative_moves(text)] if refs else []


def relative_allowed(intent: dict[str, Any], product: dict[str, Any]) -> bool:
    """Direct catalog-property comparisons, never preference scores or inferred likes."""
    from . import questions
    scope = {s['key']:s['value'] for s in intent.get('situations',[]) if s['value']!='기타'}
    for bucket in ('required_constraints','confirmed_preferences'):
        for item in prefs.active(prefs.ensure(intent),bucket,product['target_id'],scope,kind='pi'):
            interval=item.get('degree')
            if interval and not interval.get('prompts'):
                value=questions.v3_score(product,item['axis'])
                if value is None:return False
                inside=(interval['lower'] is None or value>=interval['lower']) and (interval['upper'] is None or value<=interval['upper'])
                if inside==(item.get('polarity')=='avoid'):return False
            comparison = item.get('relative')
            if not comparison:
                continue
            value = questions.v3_score(product,item['axis'])
            if value is None:return False
            matches=(value-comparison['base'])*comparison['direction'] > 1e-7
            if matches==(item.get('polarity')=='avoid'):return False
    return True


def results_first(intent: dict[str, Any]) -> bool:
    return bool(intent.get('reference_turn') or intent.get('explore_direction')
                or (intent.get('dialogue_was_started') and (intent.get('requirement_turn') or intent.get('turn_changes'))))


def literal_style_exclusions(intent: dict[str, Any]) -> None:
    """Protect named rejections if a model omits them. Never infer an exclusion from an occasion alone."""
    if intent.get('condition') not in ('L1','L2'):return
    text=(intent.get('chat_in') or {}).get('text') or ''
    aliases={'Outdoor':r'등산복|아웃도어', 'Sporty':r'운동복|스포티|스포츠웨어',
             'Casual':r'캐주얼', 'Street':r'스트릿|스트리트'}
    state=prefs.ensure(intent)
    for clause in re.split(r'[,.;!?。\n]|그리고|하지만|그런데',text):
        if not re.search(r'싫|말고|말아|제외|피하|부담|추천하지|아니',clause) or re.search(r'싫지\s*않|피하지\s*않|아니면|아니어도',clause):continue
        for value,pattern in aliases.items():
            if not re.search(pattern,clause):continue
            exists=any(p.get('axis')=='Style' and value in p.get('values',[]) and p.get('polarity')=='avoid'
                       for b in ('required_constraints','confirmed_preferences') for p in prefs.active(state,b))
            if not exists:
                prefs.say(state,target_id=None,axis='Style',values=[value],polarity='avoid',quote=clause.strip(),
                          evidence=['literal-style:'+str(intent.get('turn',0))],turn=intent.get('turn',0))


def affinity(intent: dict[str, Any], products: list[dict[str, Any]], tid: str):
    context = intent.get('refinement') or {}
    references = [p for p in products if p['product_id'] in context.get('product_ids', []) and p['target_id'] == tid]
    if not references:
        return None
    changed = set(context.get('changed_axes', []))
    def similarity(product):
        def overlap(reference):
            axes = set(reference['facts']) - changed - {'Price', 'Brand'}
            matches = [len(set(product['facts'].get(a) or []) & set(reference['facts'][a])) /
                       max(1, len(set(product['facts'].get(a) or []) | set(reference['facts'][a]))) for a in axes]
            return sum(matches) / max(1, len(matches))
        return max(overlap(r) for r in references)
    return similarity


# A requirement is about a semantic dimension, not every tool sharing its source sentence.
_DIMENSIONS = {
    'garment_type': ('Type',), 'type': ('Type',), 'color': ('Color',), 'colour': ('Color',),
    'pattern': ('Pattern',), 'detail': ('Detail',), 'texture': ('Texture',),
    'fabric_structure': ('Texture',), 'fabric': ('Fabric',), 'material': ('Fabric',),
    'surface_gloss': ('Texture',), 'surface_texture': ('Texture',),
    'button_visibility': (), 'button_size': (),
    'style': ('Style',), 'fit': ('Fit',), 'tone': ('Tone',), 'weight': ('Weight',),
    'body_length': ('Length',), 'length': ('Length',), 'silhouette': ('Silhouette',),
    # No current PI value describes neckline shape, sleeve measurements or logo size.
    'neckline': (), 'sleeve_length': (), 'logo_size': (), 'fabric_opacity': (),
}


def requirement_axes(row: dict[str, Any]) -> set[str]:
    dimension = row['dimension'].strip().casefold().replace('-', '_')
    known = _DIMENSIONS.get(dimension)
    declared = row.get('pi_axes')
    if known is not None:
        return set(known) if declared is None else set(known) & set(declared)
    # New/compound dimensions need an explicit link; never infer it from quote containment.
    return set(declared or [])


def related(row: dict[str, Any], item: dict[str, Any], *, pi: bool = False) -> bool:
    quote = item.get('quote') or ''
    if not quote or not (quote in row['quote'] or row['quote'] in quote):
        return False
    if item.get('target_id') not in (None, row.get('target_id')) and row.get('target_id') is not None:
        return False
    if pi:
        return (item.get('axis') in requirement_axes(row)
                and item.get('polarity', 'prefer') == ('avoid' if row['polarity'] == 'avoid' else 'prefer'))
    return True


def concrete_reading_axes(quote: str) -> set[str] | None:
    """A local feature is not permission to infer every correlated attribute in its look-alikes."""
    axes = set()
    concrete = False
    for pattern, allowed in (
        (r'반질|번들|광택|윤기|유광|무광|매트|gloss|shiny|matte', {'Texture'}),
        (r'표면|보풀|털감|복슬|복실|짜임|니트\s*소재|질감', {'Texture'}),
        (r'단추.{0,12}(?:크기|작|크|두드러|눈에|튀)|(?:작은|큰)\s*단추', set()),
        (r'소매.{0,12}(?:길|짧|기장)|네크라인|목선|브이넥|브이\s*넥|터틀넥|목폴라|모크넥', set()),
        (r'몸판|총장|크롭|옷\s*기장', {'Length'}),
        (r'패턴|무늬|스트라이프|체크무늬', {'Pattern'}),
        (r'나일론|코튼|린넨|원단|소재', {'Fabric','Texture'}),
    ):
        if re.search(pattern, quote, re.I):
            axes.update(allowed); concrete = True
    if not concrete:
        return None
    # Preserve explicitly combined requests; "느낌" alone does not authorize a Style guess.
    if re.search(r'미니멀|캐주얼|빈티지|스트리트|스트릿|페미닌|스포티|클래식|프레피|스타일.{0,8}(?:유지|그대로)',quote,re.I):axes.add('Style')
    if re.search(r'재킷|자켓|코트|셔츠|가디건|블루종|패딩|블레이저',quote):axes.add('Type')
    if re.search(r'색감|색상|베이지|아이보리|네이비|검정|흰색|회색',quote):axes.update(('Color','Tone'))
    if re.search(r'핏|실루엣',quote):axes.update(('Fit','Silhouette'))
    return axes


def reading_axes(intent: dict[str, Any], quote: str) -> set[str] | None:
    if not quote.strip():
        return None
    direct = concrete_reading_axes(quote)
    if direct is not None:
        return direct
    local = {'surface_gloss','surface_texture','fabric_structure','fabric_opacity','neckline',
             'sleeve_length','body_length','button_visibility','button_size','logo_size'}
    rows = [r for r in active_requirements(intent) if r['quote'] and
            (quote in r['quote'] or r['quote'] in quote) and r['dimension'].casefold() in local]
    return set().union(*(requirement_axes(r) for r in rows)) if rows else None


def pi_semantic_issue(axis: str, values: list[str], quote: str, pi: dict[str, Any], polarity: str | None = None) -> str | None:
    """Reject known coarse substitutions; schema membership alone is not semantic equivalence."""
    if polarity == 'avoid':
        for value in values:
            names=[value, *value_label(axis,value).split('·')]
            if any(prefs.disliked_absence(name,quote)
                   for name in names if len(name.strip())>=2):
                return 'disliked_absence_not_feature_avoidance'
    if axis=='Detail' and 'Buttons' in values and re.search(r'눈에|튀|작은|작게|두드러|은은|덜|적당|큰|크게|크기|단추.{0,6}커',quote):
        return 'button_visibility_not_presence'
    if axis=='Pattern' and 'Logo' in values and re.search(r'눈에|튀|작은|작게|두드러|은은|덜|적당|큰|크게|크기|로고.{0,6}커',quote):
        return 'logo_visibility_not_presence'
    if axis in ('Texture','Fabric') and set(values)&{'Fuzzy','Fur','Shearling'} and re.search(r'너무|과하|과한|적당|덜|살짝|많이|조금',quote):
        return 'fur_degree_not_absence'
    if axis == 'Detail' and 'Collar' in values and re.search(
            r'브이넥|브이\s*넥|[vV]\s*[- ]?넥|v[- ]?neck|라운드넥|크루넥|목폴라|터틀넥|모크넥|하프\s*폴라', quote, re.I):
        if not re.search(r'(?:칼라|카라|옷깃)\s*(?:는\s*|가\s*)?(?:없|빼|제외)|collarless|without\s+(?:a\s+)?collar', quote, re.I):
            return 'neckline_not_collar'
    if axis == 'Type' and 'Sweater' in values and re.search(r'니트\s*(?:소재|조직|짜임)|knit\s*(?:fabric|texture)', quote, re.I):
        return 'material_not_garment_type'
    if axis == 'Pattern' and re.search(r'패턴|무늬', quote):
        # A generic patterned design does not name a particular pattern. An OR of all non-solid
        # patterns is allowed; per-garment validation still runs separately in the converter.
        named = any(value_label(axis, v).casefold() in quote.casefold() or v.casefold() in quote.casefold()
                    for v in values)
        non_solid = set((pi.get(axis) or {}).get('values') or []) - {'Solid', 'Dot'}
        if not named and not (set(values) >= non_solid or (values == ['Solid'] and re.search(
                r'무지|solid|(?:무늬|패턴)\s*(?:가|이|은|는)?\s*없(?:는|이|었)', quote, re.I))):
            return 'pattern_not_named'
    allowed = concrete_reading_axes(quote)
    if allowed is not None and axis not in allowed:
        return 'attribute_outside_request'
    return None


def repair_mappings(intent: dict[str, Any], dictionary: dict[str, Any]) -> None:
    """Retain old evidence, but stop using a known invalid coarse mapping in an ongoing conversation."""
    state = intent.get('preferences')
    if not state:
        return
    for bucket in prefs.BUCKETS:
        for item in state[bucket]:
            if item.get('replaced_by') == 'semantic-repair':
                item['replaced_by'] = None
    for bucket in ('required_constraints','confirmed_preferences'):
        for item in prefs.active(state,bucket,kind='visual'):
            normalized=prefs.normalize_visual(item)
            if normalized!=item:
                item.update(normalized)
                intent.setdefault('question_log',[]).append({'event':'semantic_repair','turn':intent.get('turn',0),
                    'preference_id':item['id'],'reason':'duplicated_negation'})
    for row in active_requirements(intent):
        normalized=prefs.normalize_feature(row)
        if normalized!=row:row.update(normalized)
    for item in prefs.active(state, 'hypotheses', kind='pi'):
        allowed = reading_axes(intent, item.get('quote') or '')
        if allowed is not None and item['axis'] not in allowed:
            item['status'], item['replaced_by'] = 'superseded', None
            intent.setdefault('question_log', []).append({'event':'semantic_repair','turn':intent.get('turn',0),
                'preference_id':item['id'],'reason':'attribute_outside_request'})
    for item in prefs.active(state, 'confirmed_preferences', kind='feeling'):
        if item.get('semantic_explicit_target') or any(ref.startswith(('panel:','obs-')) for ref in item.get('evidence_refs', [])):
            continue
        quote = item.get('quote') or ''
        if concrete_reading_axes(quote) == {'Texture'} and re.search(r'반질|번들|광택|윤기',quote) and re.search(r'덜|줄|않|없',quote):
            item.setdefault('semantic_original', {'text':item.get('text'),'en':item.get('en')})
            item['text'], item['en'] = '광택이 덜한 표면감', 'a garment with a low sheen matte surface'
    for bucket in ('required_constraints', 'confirmed_preferences'):
        for item in prefs.active(state, bucket, kind='pi'):
            issue = pi_semantic_issue(item['axis'], item['values'], item.get('quote', ''), dictionary, item.get('polarity'))
            if not issue:
                continue
            if issue=='attribute_outside_request' and any(ref.startswith(('obs-','hyp-','panel:')) for ref in item.get('evidence_refs', [])):
                continue  # An explicit confirmation/edit belongs to the user, not the image correlation.
            item['status'], item['replaced_by'] = 'superseded', None
            intent.setdefault('question_log', []).append({'event': 'semantic_repair', 'turn': intent.get('turn', 0),
                                                         'preference_id': item['id'], 'reason': issue})
            for row in active_requirements(intent):
                if related(row, item):
                    row['pi_coverage'], row['status'] = 'none', 'unverified'
                    row.pop('pi_matches', None)
                    row.pop('candidate_count', None)


def explain(intent: dict[str, Any]) -> None:
    """Describe applied state and returned candidates, never 'only changed X' without checking invariants."""
    if intent.get('interaction_only') or intent.get('event', {}).get('type') == 'save':
        return
    if intent.get('outcome') == 'question' and intent.get('route_question'):
        return
    changes = [c for c in intent.get('turn_changes', []) if c.get('axis')]
    requirements = [r for r in active_requirements(intent) if r['id'] in intent.get('requirement_turn', [])]
    if not intent.get('reference_turn') and not changes and not requirements:
        return
    intent['notices'] = [n for n in intent.get('notices', []) if n.get('kind') not in ('critique', 'impression', 'visual')]
    cards = (intent.get('last_grid') or {}).get('cards', []) if intent.get('outcome') == 'grid' else []
    if requirements:
        phrases = []
        for r in requirements:
            label = r['summary']
            if r['status'] == 'unverified':
                label += ' — 요청은 유지하지만 상품 정보로 확인하지 못했어요'
            elif r['status'] == 'visual_estimate':
                label += ' — 사진 유사도로 참고한 추정이에요'
                if not r.get('visual_matches'):
                    label += '. 이번 후보에서 충분히 가까운 모습은 찾지 못했어요'
            elif r['status'] == 'partial':
                label += ' — 일부 속성만 반영했고, 나머지 모습은 아직 확인하지 못했어요'
            elif r['status'] == 'pending':
                label += ' — 아직 추천에 반영하지 못했어요'
            elif r['status'] == 'retained':
                label += ' — 선택한 옷의 분위기를 계속 참고했어요'
            elif r['status'] == 'noted':
                label += ' — 말씀하신 맥락으로 남겨 두었어요'
            elif r['status'] == 'tentative':
                label += ' — 취향 해석으로 참고했어요'
            elif r['status'] == 'catalog':
                label += (' — 상품명에 해당 표현이 있는 후보는 제외했어요. 표기가 없는 상품의 실제 형태는 확인이 필요해요'
                          if r['polarity'] == 'avoid' else ' — 상품명의 해당 표현을 우선 참고했어요')
            elif r['status'] == 'exploring':
                label = '필수 조건은 유지하고, 이전 후보와 스타일·종류·실루엣이 다른 방향을 찾아봤어요'
            else:
                edits = [c for c in changes if related(r, c, pi=True)]
                values = [value_label(c['axis'], v) + (' 제외' if c.get('polarity') == 'avoid' else '')
                          for c in edits for v in c.get('values', [])]
                label += (' → ' + '·'.join(values) if values else '') + ' 방향으로 반영했어요'
            if r.get('pi_coverage') == 'partial' and r['status'] == 'visual_estimate':
                label += ' (PI로 표현한 속성 외의 모습은 추정이에요)'
            if r.get('pi_coverage') == 'exact' and r.get('candidate_count') and r.get('pi_matches') is not None:
                label += f" (이번 {r['candidate_count']}벌 중 {r['pi_matches']}벌의 등록된 속성이 맞아요)"
            phrases.append(label)
        text = (basis_label(intent) + '을 기준으로, ' if intent.get('reference_turn') else '') + '\n'.join(phrases)
        if not cards:
            text += '\n현재 조건에서 새 후보를 찾지 못했어요.'
        intent['notices'].insert(0, {'kind': 'refinement', 'text': text})
    elif changes:
        phrases = []
        for change in changes[:3]:
            values = '·'.join(value_label(change['axis'], v) for v in change['values'])
            phrases.append(values + (' 제외' if change['polarity'] == 'avoid' else ''))
        text = (basis_label(intent) + '을 기준으로, ' if intent.get('reference_turn') else '말씀하신 내용을 ')
        text += ', '.join(phrases) + ' 방향으로 반영했어요.'
        if not cards:
            text += ' 현재 조건에서 새 후보를 찾지 못했어요.'
        else:
            count = sum(all((not set(c['values']) & set(p['facts'].get(c['axis']) or [])) if c['polarity'] == 'avoid'
                            else bool(set(c['values']) & set(p['facts'].get(c['axis']) or [])) for c in changes) for p in cards)
            if count:
                text += f' 이번 {len(cards)}벌 중 {count}벌이 이 속성들에 맞아요.'
            else:
                text = (basis_label(intent) + '을 기준으로 ' if intent.get('reference_turn') else '') + ', '.join(phrases)
                text += ' 방향을 찾았지만, 기존 조건과 함께 맞는 새 후보는 없었어요. 아래는 기존 필수 조건을 지킨 대안이에요.'
        intent['notices'].insert(0, {'kind': 'refinement', 'text': text})
    elif intent.get('reference_turn'):
        text = basis_label(intent) + ('을 기준으로 새 후보를 골랐어요. 구체적인 속성 수정은 아직 확인되지 않아, 원하는 방향을 살펴볼 후보예요.'
                if cards else '을 기준으로 현재 조건에 맞는 새 후보를 찾지 못했어요.')
        intent['notices'].insert(0, {'kind': 'refinement', 'text': text})

    for notice in intent['notices']:
        if notice['kind'] == 'refinement':
            notice['reply'] = reply_outline(intent, cards, requirements, changes)

    if intent.get('dialogue_issue'):
        intent['notices'].append({'kind': 'clarification', 'text': intent['dialogue_issue']})


_RESPONSE_AXIS = {'Type':'종류','Color':'색상','Tone':'톤','Fit':'핏','Pattern':'패턴','Texture':'표면감',
                  'Fabric':'소재','Detail':'디테일','Style':'스타일','Length':'기장','Weight':'두께','Silhouette':'실루엣'}


def reply_outline(intent, cards, requirements, changes):
    """A compact account of the user's direction, never a catalog/debug report."""
    sections = {'비교 기준': [], '반영한 내용': [], '고른 이유': []}
    def add(group, text):
        if text and text not in sections[group]:
            sections[group].append(text)
    def values(axis, vals):
        words = [value_label(axis,v) for v in vals]
        return ' · '.join(words[:2]) + (f' 등 {len(words)}가지' if len(words)>3 else (' · '+words[2] if len(words)==3 else ''))
    def particle(text, pair):
        char = text[-1:] or ' '
        final = 0xac00 <= ord(char) <= 0xd7a3 and (ord(char)-0xac00)%28
        return text + pair[0 if final else 1]
    for change in changes:
        rows = [r for r in requirements if r.get('quote') and related(r,change,pi=True)]
        if rows and all(r.get('status') in ('unverified','pending','partial') or
                        r.get('candidate_count') and r.get('pi_matches') == 0 for r in rows):
            continue
        name = '색감' if change['axis']=='Tone' else _RESPONSE_AXIS.get(change['axis'],change['axis'])
        text = name + ': ' + values(change['axis'],change['values'])
        add('반영한 내용',particle(text,('은','는')) + ' 피하는 방향' if change.get('polarity')=='avoid'
            else particle(text,('을','를')) + ' 우선했어요')
    details = []
    for row in requirements:
        title = re.sub(r'^지금\s*보이는\s*','',row['summary']).strip()
        status = row['status']
        quote = row.get('quote') or ''
        if quote and quote not in details: details.append(quote)
        if row.get('polarity')=='retain' or status=='retained':
            continue  # Keep the user's wish in state; do not pad the reply with a generic method sentence.
        elif status == 'applied':
            count,total=row.get('pi_matches'),row.get('candidate_count')
            if total and count == 0:
                add('반영한 내용',title + ' — 이번에는 원하신 방향에 맞는 후보를 찾지 못했어요')
            elif not row.get('quote') or not any(related(row,c,pi=True) for c in changes):
                add('반영한 내용',title)
        elif status in ('catalog','tentative','visual_estimate'):
            if row['polarity']=='avoid':
                title = re.sub(r'^(?:피하기|제외)\s*:\s*|\s*(?:제외|싫음)$','',title).strip()
                add('반영한 내용',particle(title,('은','는')) + ' 피하는 방향으로 찾았어요')
            else:
                add('반영한 내용',title)
            if status=='visual_estimate' and not row.get('visual_matches'):
                add('고른 이유',title + ' — 원하신 모습과 꼭 맞는 후보는 아직 찾기 어려웠어요')
        elif status in ('unverified','partial','pending'):
            continue  # Retain verification in state; do not repeat an unmet-condition disclaimer in the reply.
        elif status == 'exploring':
            add('반영한 내용','꼭 지킬 조건은 유지하며 다른 디자인을 찾아봤어요')
    if intent.get('refinement'):
        add('비교 기준',basis_label(intent))
    summary = '말씀하신 방향으로 다시 골랐어요.' if cards else '말씀하신 방향에 맞는 새 후보를 아직 찾지 못했어요.'
    return {'summary':summary,'sections':[{'title':title,'items':items[:2]} for title,items in sections.items() if items],
            'details':details[:3]}


def active_requirements(intent: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in intent.get('requirements', []) if r.get('active', True)]


IMPRESSION_DIMENSIONS = ('style', 'feeling', 'mood')


def _explicit_correction(old: dict[str, Any], row: dict[str, Any]) -> bool:
    """A new clause corrects a panel-set requirement only when it names that same concrete attribute.
    A new mood ("좀 더 밝게") is added beside a panel-set mood ("단정한 느낌"), it does not replace it."""
    if str(row.get('dimension', '')).casefold() in IMPRESSION_DIMENSIONS:
        return False
    return not str(row.get('dimension', '')).startswith('unresolved:')


def record_requirements(intent: dict[str, Any], out: dict[str, Any], evidence: list[dict[str, str]]) -> None:
    """Keep every expressed clause, including unsupported physical requests, outside the fixed PI dictionary."""
    ledger = intent.setdefault('requirements', [])
    rows = list(out.get('requirements', []))
    semantic = [c for c in out.get('kept_calls', []) if c['name'] not in ('ask_question', 'track_requirement')]
    # Literal comparative repair is an applied operation too. Use its actual direction/value,
    # rather than leaving a model's earlier absolute proposal or calling the fallback unhandled.
    for bucket in ('required_constraints', 'confirmed_preferences'):
        for item in prefs.active(prefs.ensure(intent), bucket, kind='pi'):
            if item['turn'] != intent['turn'] or not any(ref.startswith('product:') for ref in item['evidence_refs']):
                continue
            semantic = [c for c in semantic if not (c['name'] in ('update_pi','critique')
                         and related({'target_id':item['target_id'],'dimension':item['axis'],'quote':item['quote'],'polarity':item['polarity']},
                                     c['args'],pi=True))]
            semantic.append({'name':'critique','args':{k:item[k] for k in ('target_id','axis','values','quote','polarity')}})
    for c in semantic:
        a = c['args']; quote = a.get('quote')
        if not quote or any(related(r, a, pi=c['name'] in ('update_pi', 'critique')) for r in rows):
            continue
        rows.append({'target_id': a.get('target_id'), 'quote': quote,
                     'dimension': a.get('axis') or ('style' if c['name'] == 'add_impression' else a.get('target', c['name'])),
                     'summary': ('·'.join(value_label(a['axis'], v) for v in a.get('values', []))
                                 if a.get('axis') and a.get('values') else a.get('target') if c['name']=='add_visual_condition' else quote),
                     'polarity': ('avoid' if a.get('direction')=='absent' else 'prefer') if c['name']=='add_visual_condition' else a.get('polarity', 'prefer'),
                     'verification': 'conversation', 'terms': [], 'en': a.get('en')})
    # Character coverage keeps an unhandled second clause visible even when one substring was interpreted.
    for span in evidence:
        remaining = span['text']
        for r in rows:
            remaining = remaining.replace(r['quote'], '\n')
        for situation in out.get('parse', {}).get('situations', []):
            if situation.get('quote'):
                remaining = remaining.replace(situation['quote'], '\n')
        for k, part in enumerate(remaining.splitlines()):
            part = part.strip(' ,.!?')
            if len(re.sub(r'\s', '', part)) < 8:
                continue
            rows.append({'target_id': None, 'quote': part[:400],
                         'dimension': f"unresolved:{intent['turn']}:{span['id']}:{k}",
                         'summary': '“' + part[:120] + '”', 'polarity': 'prefer',
                         'verification': 'conversation', 'terms': [], 'en': None})
    for row in rows:
        row=prefs.normalize_feature(row)
        if row['target_id'] is None and len(intent.get('targets', [])) == 1:
            row = dict(row, target_id=intent['targets'][0]['target_id'])
        key = (row['target_id'], row['dimension'])
        for old in ledger:
            if (old['target_id'], old['dimension']) == key and old.get('active', True):
                if old.get('panel_placed') and not _explicit_correction(old, row):
                    continue  # a panel-set condition stays until the user's own words correct that same thing
                old['active'] = False
                state = prefs.ensure(intent)
                for bucket in ('confirmed_preferences', 'required_constraints'):
                    for item in prefs.active(state, bucket, kind='visual'):
                        if item.get('quote') == old['quote'] and item['turn'] < intent['turn']:
                            prefs.reject(state, item['id'], quote=row['quote'], turn=intent['turn'])
                intent['visual_conditions'] = [c for c in intent.get('visual_conditions', [])
                                               if c.get('quote') != old['quote'] or c.get('turn') == intent['turn']]
        entry = dict(row, id=f"req-{len(ledger)+1}", turn=intent['turn'], active=True, status='pending')
        linked = [c for c in semantic if related(row, c['args'], pi=c['name'] in ('update_pi', 'critique'))
                  and (c['name'] != 'add_impression' or row['dimension'].casefold() in ('style', 'feeling', 'mood'))]
        entry['mechanisms'] = list(dict.fromkeys(c['name'] for c in linked))
        entry['pi_axes'] = sorted(requirement_axes(row))
        has_pi = any(c['name'] in ('update_pi', 'critique') for c in linked)
        entry['pi_coverage'] = row.get('pi_coverage', 'exact') if has_pi else 'none'
        linked_axes = {c['args'].get('axis') for c in linked if c['name'] in ('update_pi', 'critique')}
        if entry['pi_coverage'] == 'exact' and not set(entry['pi_axes']) <= linked_axes:
            entry['pi_coverage'] = 'partial'
        if entry['pi_coverage'] == 'none':
            entry['mechanisms'] = [n for n in entry['mechanisms'] if n not in ('update_pi', 'critique')]
        if row['polarity'] == 'explore':
            intent['explore_direction'] = True
            intent.pop('refinement', None)
            entry['status'] = 'exploring'
        elif row['verification'] == 'physical':
            entry['status'] = 'unverified'
        elif row['polarity'] == 'retain' and row['verification'] == 'conversation':
            entry['status'] = 'retained' if intent.get('reference_turn') else 'noted'
        elif 'add_impression' in entry['mechanisms']:
            entry['status'] = 'tentative'
        elif entry['pi_coverage'] == 'exact':
            entry['status'] = 'applied'
        elif entry['pi_coverage'] == 'partial':
            entry['status'] = 'partial'
        elif row.get('terms') and row['verification'] in ('appearance', 'catalog'):
            entry['status'] = 'catalog'
        elif row['verification'] == 'appearance':
            entry['status'] = 'unverified'
        if (row['verification'] in ('appearance', 'catalog') and row['polarity'] in ('prefer', 'avoid')
                and 'add_impression' not in entry['mechanisms']):
            # Explicit requests on an axis outrank older guesses even when no exact PI value exists.
            for hyp in prefs.active(prefs.ensure(intent), 'hypotheses', row['target_id'], kind='pi'):
                if hyp['axis'] in requirement_axes(row) and hyp['turn'] < intent['turn']:
                    hyp['status'], hyp['replaced_by'] = 'superseded', entry['id']
        ledger.append(entry)
        intent.setdefault('requirement_turn', []).append(entry['id'])


def catalog_hit(product: dict[str, Any], requirement: dict[str, Any]) -> bool:
    # Only seller title: absence of a word is UNKNOWN, not proof the garment lacks the feature.
    title = re.sub(r'[\W_]+', '', str(product.get('title') or '').casefold())
    return any(re.sub(r'[\W_]+', '', term.casefold()) in title for term in requirement.get('terms', []))


def catalog_allowed(intent: dict[str, Any], product: dict[str, Any]) -> bool:
    return not any(r['polarity'] == 'avoid' and r['verification'] in ('appearance', 'catalog')
                   and r['target_id'] in (None, product['target_id']) and catalog_hit(product, r)
                   for r in active_requirements(intent))


def requirement_priority(intent: dict[str, Any], product: dict[str, Any]) -> tuple:
    rows = [r for r in active_requirements(intent) if r['target_id'] in (None, product['target_id'])
            and r.get('terms') and r['verification'] in ('appearance', 'catalog') and r['polarity'] in ('prefer', 'retain')]
    return tuple(-int(catalog_hit(product, r)) for r in sorted(rows, key=lambda r: -r['turn']))


def refresh_requirements(intent: dict[str, Any], cards: list[dict[str, Any]], visual: Any = None) -> None:
    """Actual evidence coverage, not the model's assertion that a condition has been met."""
    state = prefs.ensure(intent)
    items = [p for bucket in ('required_constraints', 'confirmed_preferences') for p in prefs.active(state, bucket)]
    for r in active_requirements(intent):
        if r['verification'] == 'physical' or r['status'] == 'exploring':
            continue
        r['catalog_hits'] = [c['product_id'] for c in cards if catalog_hit(c, r)]
        matching = [p for p in items if related(r, p, pi=p.get('kind') == 'pi')]
        pi = [p for p in matching if p.get('kind') == 'pi']
        # Old checkpoints have no coverage fields; rebuild conservatively using dimension-aware links.
        r.setdefault('pi_axes', sorted(requirement_axes(r)))
        r.setdefault('pi_coverage', 'exact' if pi else 'none')
        if r['pi_coverage'] == 'exact' and pi and not set(r['pi_axes']) <= {p['axis'] for p in pi}:
            r['pi_coverage'] = 'partial'
            r['status'] = 'partial'
        r.pop('pi_matches', None)
        r.pop('candidate_count', None)
        if pi and r.get('pi_coverage') == 'exact':
            def matches(card, item):
                facts = card.get('facts', {}).get(item['axis']) or []
                if not facts:
                    return False  # absent catalog facts are unknown, including for a negative request
                overlap = bool(set(item['values']) & set(facts))
                return not overlap if item.get('polarity') == 'avoid' else overlap
            r['pi_matches'] = sum(all(matches(c, p) for p in pi) for c in cards)
            r['candidate_count'] = len(cards)
        r['catalog_conflicts'] = []  # excluded by catalog_allowed before ranking
        if r['status'] == 'catalog' and not r['catalog_hits'] and r['polarity'] != 'avoid':
            r['status'] = 'unverified'
        if r['status'] == 'applied':
            matching = [p for p in items if related(r, p, pi=p.get('kind') == 'pi')]
            if not pi:
                r['status'] = 'unverified'
        if r['verification'] == 'appearance' and r.get('en') and r['status'] in ('pending', 'unverified', 'partial', 'visual_estimate'):
            looks = [p for p in items if p.get('kind') == 'visual' and p.get('quote') == r['quote']
                     and p.get('en') == r.get('en')]
            verdicts = [visual(c, p) for c in cards for p in looks] if visual else []
            r['visual_matches'] = verdicts.count('match')
            r['visual_unknown'] = verdicts.count('unknown')
            r['status'] = 'visual_estimate' if any(v in ('match', 'violate') for v in verdicts) else ('partial' if pi else 'unverified')


def compact_card_reasons(intent: dict[str, Any], cards: list[dict[str, Any]], notices: list[dict[str, Any]]) -> None:
    """Common inference once per group; each card describes a distinguishing product fact."""
    if len(cards) < 2:
        return
    reason_parts = [[p for p in (c.get('why') or '').split(' / ') if p] for c in cards]
    common = [p for p in dict.fromkeys(p for parts in reason_parts for p in parts)
              if sum(p in parts for parts in reason_parts) >= 2]
    if not common:
        return
    already_explained = [value_label(c['axis'], v) for c in intent.get('turn_changes', [])
                         if c.get('axis') for v in c.get('values', [])]
    group = [p for p in common if not (p.startswith(('말씀하신 ', '수정 요청을 ')) and any(v in p for v in already_explained))]
    if group:
        notices.append({'kind': 'rationale', 'text': '공통 추천 근거: ' + ' / '.join(group)})
    axes = ('Type', 'Style', 'Fit', 'Length', 'Texture', 'Color')
    for card, parts in zip(cards, reason_parts):
        unique = [p for p in parts if p not in common]
        if unique:
            card['why'] = ' / '.join(unique[:2])
            continue
        facts = card.get('facts') or {}
        differences = []
        for axis in axes:
            vals = facts.get(axis) or []
            if vals and any((other.get('facts') or {}).get(axis) != vals for other in cards):
                differences.append('·'.join(value_label(axis, v) for v in vals))
        card['why'] = ' · '.join(differences[:2]) or None
