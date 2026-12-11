/** Compact, user-facing replies across current and historical B/L1/L2 entries. */
import assert from 'node:assert/strict';
import {replyPresentation} from '../src/stylemate_memory/consumer-chat.js';
const allowed=['비교 기준','반영한 내용','고른 이유'];
const original=`선택하신 옷을 참고해, 화려한 색감 제외 — 상품명에 해당 표현이 있는 후보는 제외했어요. 표기가 없는 상품의 실제 형태는 확인이 필요해요
무채색 → 검정·차콜·에크루·회색·네이비·흰색 방향으로 반영했어요 (이번 4벌 중 4벌의 등록된 속성이 맞아요)`;
const r=replyPresentation({notices:[{kind:'refinement',text:original}]});
assert.ok(r.sections.every(s=>allowed.includes(s.title)));
assert.ok(!JSON.stringify(r).match(/상품명|등록된 속성|확인할 점/));
assert.ok(r.sections.find(s=>s.title==='반영한 내용').items.includes('검정 · 차콜 등 6가지'));
assert.deepEqual(r.details,[],'raw diagnostic text is not shown in details');
const zero=replyPresentation({notices:[{kind:'refinement',text:'슬림 → 슬림 핏 방향으로 반영했어요 (이번 4벌 중 0벌의 등록된 속성이 맞아요)'}]});
assert.match(zero.sections[0].items[0],/찾지 못/,'zero matches must not be described as satisfied');
const estimate=replyPresentation({notices:[{kind:'refinement',text:'브이넥 — 사진 유사도로 참고한 추정이에요. 이번 후보에서 충분히 가까운 모습은 찾지 못했어요'}]});
assert.ok(!estimate.sections.some(s=>s.title==='고른 이유'),'an old unverified image reading is not promoted to a factual reason');
assert.ok(!JSON.stringify(estimate).includes('사진 유사도'));
const unknown=replyPresentation({notices:[{kind:'refinement',text:'소매 길이 — 요청은 유지하지만 상품 정보로 확인하지 못했어요'}]});
assert.ok(!unknown.sections.some(s=>s.title==='반영한 내용'),'unknown legacy evidence is not a successful change');
const baseline=replyPresentation({notices:[{kind:'say',text:'이런 옷은 어떠세요?\n비교 기준: 선택한 2벌\n반영한 내용: 조금 더 차분한 색\n고른 이유: 비슷한 실루엣\n확인 필요: 실제 소매 길이'}]});
assert.equal(baseline.summary,'이런 옷은 어떠세요?');assert.deepEqual(baseline.sections.map(s=>s.title),allowed);
const metadata=replyPresentation({notices:[{kind:'refinement',text:'PI로 처리한 내부 기록',reply:{summary:'다시 골랐어요.',sections:[{title:'반영한 내용',items:['색상: 네이비']}],details:['네이비로 볼래','네이비로 볼래']}}]});
assert.deepEqual(metadata.details,['“네이비로 볼래”']);assert.ok(!JSON.stringify(metadata).includes('PI'));
const raw='알 수 없는 표현 <script>alert(1)</script>';
assert.equal(replyPresentation({text:raw}).summary,raw,'renderer must still escape untrusted text');
const implicit=replyPresentation({notices:[{kind:'basis',text:'방금 추천한 4벌의 전반적인 특징'},{kind:'say',text:'조금 더 어두운 후보예요.'}]});
assert.deepEqual(implicit.sections[0].items,['방금 추천한 4벌의 전반적인 특징']);
const wrong=replyPresentation({notices:[{kind:'rationale',text:'공통 추천 근거: ‘덜 반질반질했으면’ 표현을 미니멀로 해석 · 추정 / 패널에서 지정하신 짧은 기장'}]});
assert.deepEqual(wrong.sections[0].items,['고르신 짧은 기장']);
const capped=replyPresentation({notices:[{reply:{sections:[{title:'반영한 내용',items:['하나','둘','셋','넷']}],details:['하나','둘','셋','넷']}}]});
assert.equal(capped.sections[0].items.length,2);assert.equal(capped.details.length,3);
assert.equal(replyPresentation({text:'상품명은 코튼 셔츠예요.'}).summary,'옷 이름은 코튼 셔츠예요.');
const filler=replyPresentation({notices:[{reply:{sections:[{title:'고른 이유',items:[
 '사진에서 보이는 느낌을 참고했어요. (추정)', '기존 후보보다 광택이 덜한 표면감', '기준 옷의 분위기와 가까운 쪽을 함께 살펴봤어요']} ]}}]});
assert.deepEqual(filler.sections,[{title:'고른 이유',items:['기존 후보보다 광택이 덜한 표면감']}]);
const photoOnly=replyPresentation({text:'선택하신 사진과 분위기가 가까워요 · 추정'});
assert.equal(photoOnly.summary,'');assert.deepEqual(photoOnly.sections,[]);
const mixed=replyPresentation({notices:[{kind:'rationale',text:'공통 추천 근거: 고르신 짧은 기장 / 사진에서 보이는 느낌을 참고했어요. (추정)'}]});
assert.deepEqual(mixed.sections[0].items,['고르신 짧은 기장']);
const oldUnmet=replyPresentation({notices:[{reply:{summary:'다시 골랐어요.',sections:[
 {title:'반영한 내용',items:['소매 길이 — 원하신 정도까지 맞추지는 못했어요','색상: 네이비']}],details:[]}}]});
assert.deepEqual(oldUnmet.sections,[{title:'반영한 내용',items:['색상: 네이비']}]);
assert.ok(!JSON.stringify(replyPresentation({text:'다시 골랐어요 — 원하신 정도까지 맞추지는 못했어요'})).includes('맞추지는 못'));
console.log(JSON.stringify({ok:true,checks:16}));
