"""Real-product degree comparisons. Numbers describe catalog properties or visual relations, not preference scores."""
from __future__ import annotations
from . import questions, preferences as prefs, grid
from .labels import value_label

PROMPTS={
 'fuzziness':['an outer jacket with a smooth surface and no fluffy pile','an outer jacket with a lightly fuzzy short-pile surface','an outer jacket with abundant long fluffy fur'],
 'button_visibility':['a jacket with small subtle low-contrast buttons','a jacket with moderately visible buttons','a jacket with large prominent contrasting buttons'],
}
LABELS={'fuzziness':['거의 매끈함','살짝 복실함','풍성한 털감'],
        'button_visibility':['눈에 덜 띄는 단추','중간 정도 단추','눈에 띄는 단추'],
        'Fit':['몸에 가까운 쪽','중간 정도','여유 있는 쪽'], 'Tone':['어두운 쪽','중간 정도','밝은 쪽'],
        'Length':['짧은 쪽','중간 정도','긴 쪽'], 'Weight':['가벼운 쪽','중간 정도','두꺼운 쪽']}


def build(intent,pool,axis,vision=None):
    exclusions=[i for b in ('required_constraints','confirmed_preferences')
                for i in prefs.active(prefs.ensure(intent),b,kind='pi')
                if i.get('polarity')=='avoid' and i.get('axis')!=axis]
    pool=[p for p in pool if p.get('image_id') and not any(grid.judge(p,i)=='violate' for i in exclusions)]
    # Thickness is not a visually established physical measurement.
    if axis=='Weight' or len(pool)<3:return None
    refs=(intent.get('refinement') or {}).get('product_ids') or (intent.get('conversation_focus') or {}).get('product_ids') or [p['product_id'] for p in (intent.get('last_grid') or {}).get('cards',[])]
    base=next((p for p in pool if p['product_id'] in refs),pool[0])
    same=[p for p in pool if p['target_id']==base['target_id'] and p['facts'].get('Type')==base['facts'].get('Type')]
    if len(same)<3:return None
    pool=same
    def difference(p):
        return sum(not bool(set(p['facts'].get(a) or []) & set(base['facts'].get(a) or []))
                   for a in ('Type','Color','Tone','Fit','Length') if a!=axis)
    vecs=vision.text(PROMPTS[axis]) if axis in PROMPTS and vision else None
    scores={}
    for p in pool:
        if axis in PROMPTS:
            v=vision.vector(p) if vision and vecs else None
            score=float(v@vecs[-1]-v@vecs[0]) if v is not None else None
        else:score=questions.v3_score(p,axis)
        if score is not None:scores[p['product_id']]=score
    valid=[p for p in pool if p['product_id'] in scores]
    unique=sorted(set(scores.values()))
    if len(unique)<3 or (axis in PROMPTS and unique[-1]-unique[0]<0.015):return None
    # Use representative ranges, not the most extreme vector outliers.
    targets=[unique[round((len(unique)-1)*q)] for q in (0.1,0.5,0.9)] if axis in PROMPTS else [unique[0],unique[len(unique)//2],unique[-1]]
    if len(set(targets))<3:return None
    chosen=[]
    for target in targets:
        candidates=[p for p in valid if p['product_id'] not in {c['product_id'] for c in chosen}]
        chosen.append(min(candidates,key=lambda p:(abs(scores[p['product_id']]-target),difference(p))))
    options=[{'id':f'o{n}','value':f'degree-{n}','label':LABELS[axis][n],
              **{k:p[k] for k in ('product_id','image_id','image_version')}} for n,p in enumerate(chosen)]
    varying=[a for a in ('Color','Tone','Fit','Length','Texture') if a!=axis
             and len({tuple(p['facts'].get(a) or []) for p in chosen})>1]
    for option,p in zip(options,chosen):
        details=['·'.join(value_label(a,v) for v in p['facts'].get(a) or []) for a in varying[:2]]
        if any(details):option['label']+=' · '+' / '.join(d for d in details if d)
    qid=f"q{intent['turn']}-degree:{axis}"
    return {'question_id':qid,'mode':'photo_chips','kind':'degree','target_id':base['target_id'],'axis':axis,
            'prompt':'원하시는 정도는 어느 쪽에 가까워요? 다른 특징이 가능한 한 가까운 실제 상품이며, 사진의 정도는 추정이에요.',
            'multi':False,'options':options,'allow':['skip','unsure'],'strengths':[], 'switch_to':[], 'term':None,'layout':None,
            'study':{'id':'degree:'+axis,'kind':'degree','target_id':base['target_id'],'axes':[axis],'axis':axis,
                     'values':[o['value'] for o in options], 'image_options':{o['value']:o['product_id'] for o in options},
                     'scores':[scores[p['product_id']] for p in chosen], 'facts':[p['facts'].get(axis,[]) for p in chosen],
                     'prompts':PROMPTS.get(axis),'labels':LABELS[axis],'modes':['photo_chips'],'hypothesis_id':None}}


def answer(intent,question,reply):
    study=question['study'];axis=study['axis']
    chosen=[o for o in question['options'] if o['id'] in (reply.get('option_ids') or [])]
    if reply.get('choice')!='options' or len(chosen)!=1:
        intent['ask']=None
        return False
    index=study['values'].index(chosen[0]['value']);scores=study['scores']
    lower=(scores[index-1]+scores[index])/2 if index else None
    upper=(scores[index]+scores[index+1])/2 if index<2 else None
    quote=study['labels'][index]
    evidence=prefs.observe(prefs.ensure(intent),'answer',target_id=study['target_id'],axis=axis,
                           product_ids=[chosen[0]['product_id']],quote=quote,turn=intent['turn'])
    state=prefs.ensure(intent)
    for bucket in ('required_constraints','confirmed_preferences'):
        for old in prefs.active(state,bucket,study['target_id']):
            if (old.get('degree') or {}).get('axis')==axis:
                old['status'],old['replaced_by']='superseded','degree-answer:'+question['question_id']
    if study.get('prompts'):
        item=prefs.say_feeling(prefs.ensure(intent),target_id=study['target_id'],text=quote,quote=quote,
            en=study['prompts'][index],visual=True,evidence=[evidence],turn=intent['turn'])
    else:
        values=study['facts'][index]
        if not values:return False
        item=prefs.correct(prefs.ensure(intent),target_id=study['target_id'],axis=axis,values=values,
                           quote=quote,evidence=[evidence],turn=intent['turn'])
    prefs.find(prefs.ensure(intent),item)[1]['degree']={'axis':axis,'lower':lower,'upper':upper,
            'prompts':study.get('prompts'),'source_products':list(study['image_options'].values())}
    intent['ask']=None
    return True
