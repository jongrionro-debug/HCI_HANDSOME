/** Reply formatting only; no browser, model or network. */
import assert from 'node:assert/strict';
import {replyPresentation} from '../src/stylemate_memory/consumer-chat.js';
const original=`선택하신 옷을 참고해, 지금 보이는 화려한 색감 제외 — 상품명에 해당 표현이 있는 후보는 제외했어요. 표기가 없는 상품의 실제 형태는 확인이 필요해요
검정·회색·차콜·흰색·에크루·네이비 → 검정·차콜·에크루·회색·네이비·흰색 방향으로 반영했어요 (이번 4벌 중 4벌의 등록된 속성이 맞아요)
어두운 톤·중간 톤 → 어두운 톤·중간 톤 방향으로 반영했어요 (이번 4벌 중 4벌의 등록된 속성이 맞아요)`;
const r=replyPresentation({notices:[{kind:'refinement',text:original}]});
assert.equal(r.summary,'선택하신 옷을 참고해 다시 골랐어요.');
assert.ok(r.sections.find(s=>s.title==='반영한 내용').items.includes('검정 · 차콜 등 6가지'));
assert.equal(r.sections.find(s=>s.title==='확인할 점').items.length,1);
assert.ok(!JSON.stringify(r.sections).includes('이번 4벌 중 4벌'));
assert.deepEqual(r.details,[original]);
const zero=replyPresentation({notices:[{kind:'refinement',text:'슬림 → 슬림 핏 방향으로 반영했어요 (이번 4벌 중 0벌의 등록된 속성이 맞아요)'}]});
assert.ok(zero.sections.find(s=>s.title==='확인할 점').items.some(s=>s.includes('0벌')));
const estimate=replyPresentation({notices:[{kind:'refinement',text:'브이넥 — 사진 유사도로 참고한 추정이에요. 이번 후보에서 충분히 가까운 모습은 찾지 못했어요'}]});
assert.ok(estimate.sections.some(s=>s.title==='추정'));
assert.ok(estimate.sections.find(s=>s.title==='확인할 점').items[0].includes('찾지 못'));
const unknown=replyPresentation({notices:[{kind:'refinement',text:'소매 길이 — 요청은 유지하지만 상품 정보로 확인하지 못했어요'}]});
assert.ok(unknown.sections.find(s=>s.title==='확인할 점').items[0].includes('확인하지 못'));
const baseline=replyPresentation({notices:[{kind:'say',text:'이런 옷은 어떠세요?\n반영: 조금 더 차분한 색\n추정: 단정한 분위기\n확인 필요: 실제 소매 길이'}]});
assert.equal(baseline.summary,'이런 옷은 어떠세요?');
assert.equal(baseline.sections.length,3);
const metadata=replyPresentation({notices:[{kind:'refinement',text:'full original evidence',reply:{summary:'다시 골랐어요.',sections:[{title:'반영한 내용',items:['색상: 네이비']} ]}}]});
assert.equal(metadata.summary,'다시 골랐어요.');
assert.deepEqual(metadata.details,['full original evidence']);
const raw='알 수 없는 표현 <script>alert(1)</script>';
assert.equal(replyPresentation({text:raw}).summary,raw,'formatting keeps data as text; renderer escapes it');
const implicit=replyPresentation({notices:[{kind:'basis',text:'방금 추천한 4벌의 전반적인 특징'},
 {kind:'say',text:'조금 더 어두운 후보예요.'}]});
assert.deepEqual(implicit.sections.find(s=>s.title==='비교 기준').items,['방금 추천한 4벌의 전반적인 특징']);
assert.equal(implicit.summary,'조금 더 어두운 후보예요.');
console.log(JSON.stringify({ok:true,checks:8}));
