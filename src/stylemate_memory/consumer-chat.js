const researchUi = g => Boolean(g?.study_ui || g?.panel === false);
/** Chat screen (Phase 3, STYLEMATE_UI=chat). Markup only: state, sending and events stay in consumer.js.
 * Every control reuses an existing action (select, answer-q, ask-pick, adjust, end ...) so the server contract
 * is the grid screen's. Bubbles come from graph_view.chat; the latest card set and the open question are live.
 */
const GENDERS = [["", "전체"], ["women", "여성"], ["men", "남성"]];
const GARMENT_ICON = {
  Top: "M8 4 3 7l2 4 3-1v10h8V10l3 1 2-4-5-3c-.6 1.8-2.1 3-4 3s-3.4-1.2-4-3z",
  Bottom: "M7 3h10l1.2 18h-4.4L12 10l-1.8 11H5.8z",
  Outer: "M8.5 3 4 6v15h5.5v-9L12 8l2.5 4v9H20V6l-4.5-3L12 8z",
  Skirt: "M8 4h8l4.5 16h-17z",
  Pants: "M7 3h10l1.2 18h-4.4L12 10l-1.8 11H5.8z",
};
const GARMENT_SUB = { Top: "니트 · 셔츠 · 카디건", Bottom: "슬랙스 · 데님 · 쇼츠", Outer: "코트 · 재킷 · 패딩", Skirt: "미니 · 미디 · 롱" };
const SWITCH_LABEL = { photo_chips: "사진으로 볼게요", select_images: "사진으로 비교할게요" };
const BACK = '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14 4 9l5-5M4 9h10a6 6 0 0 1 0 12h-3"></path></svg>';
const PEN = '<svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4L19 9l-4-4L4 16z"></path></svg>';
const IMAGE_MODES = ["select_images", "photo_chips", "explain_images", "relative_adjust"];
const ICON_MORE = '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"></path></svg>';
const ICON_TURN = '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 0 1 14-5.3M20 4v5h-5M20 12a8 8 0 0 1-14 5.3M4 20v-5h5"></path></svg>';
const FACT_AXES = ["Fit", "Tone", "Length", "Color", "Texture"];

const svg = (path, size = 22) => `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"><path d="${path}"></path></svg>`;
// The four-point star of the logo, in the logo's chrome blue (avatar and accents).
// LUMI mark (2026-12-11): a faceted four-point star — each arm split into a lit and a shaded half — on a glossy
// midnight tile, so it reads as a small solid object rather than a flat glyph.
const STAR = `<svg class="c-mark" width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><defs>
  <linearGradient id="lm-lit" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#cfe0ff"/></linearGradient>
  <linearGradient id="lm-shade" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#8fb3ff"/><stop offset="1" stop-color="#3a66e8"/></linearGradient>
  <radialGradient id="lm-glow" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#bcd2ff" stop-opacity=".9"/><stop offset="1" stop-color="#bcd2ff" stop-opacity="0"/></radialGradient></defs>
  <circle cx="12" cy="12" r="7" fill="url(#lm-glow)"/>
  <path d="M12 1.2 14.3 9.7 12 12z" fill="url(#lm-lit)"/><path d="M12 1.2 9.7 9.7 12 12z" fill="url(#lm-shade)"/>
  <path d="M22.8 12 14.3 14.3 12 12z" fill="url(#lm-shade)"/><path d="M22.8 12 14.3 9.7 12 12z" fill="url(#lm-lit)"/>
  <path d="M12 22.8 9.7 14.3 12 12z" fill="url(#lm-shade)"/><path d="M12 22.8 14.3 14.3 12 12z" fill="#5d86f2"/>
  <path d="M1.2 12 9.7 9.7 12 12z" fill="url(#lm-lit)"/><path d="M1.2 12 9.7 14.3 12 12z" fill="url(#lm-shade)"/>
  <circle cx="12" cy="12" r=".9" fill="#fff"/></svg>`;
const SEND_ICON = '<svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M6 11l6-6 6 6"></path></svg>';
const ARROW = '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"></path></svg>';

export function chatStart(x) {
  const { state, esc, button } = x;
  const options = (state.garment_types ?? []).filter(g => !(x.startGender === "men" && g.value === "Skirt"));
  const garment = options.some(g => g.value === x.startGarment) ? x.startGarment : options[0]?.value;
  const label = options.find(g => g.value === garment)?.label_ko ?? "옷";
  const open = state.requests.filter(r => r.mode === "shopping" && r.status === "open");
  return `<div class="chat-ui c-start">
    ${topBar(x, null)}
    <main class="c-start-main" id="workspace" tabindex="-1">${x.statusMarkup()}
      <section class="c-hero">
        <img class="c-hero-logo" src="/brand/lumi-logo.png" alt="LUMI" width="220" height="83">
        <span class="c-eyebrow">새 요청</span>
        <h1>오늘은 어떤 옷을<br>찾아볼까요?</h1>
        <p>누구 옷인지와 품목만 골라 주세요. 나머지는 대화하면서 사진을 보고 함께 좁혀 갈게요.</p>
        ${open.length ? `<section class="c-resume" aria-label="이어서 보기"><h2>이어서 보기</h2>${open.map((r, i) =>
          button("resume", `${esc(x.garmentLabel(r.targets?.[0]?.garment_type ?? ""))} 요청 ${i + 1} 이어서 보기`, `data-request="${esc(r.id)}" class="c-btn ghost"`)).join("")}</section>` : ""}
      </section>
      <form class="c-start-card" data-form="start" aria-label="새 요청 시작">
        <fieldset><legend>누구 옷을 볼까요?</legend>
          <div class="c-seg" role="group" aria-label="성별">${GENDERS.map(([value, name]) =>
            button("gender", name, `data-gender="${value}" aria-pressed="${x.startGender === value}" class="c-seg-btn"`, x.busy)).join("")}</div>
        </fieldset>
        <fieldset><legend>어떤 옷을 찾으세요?</legend>
          <div class="c-tiles">${options.map(g => button("garment", `<span class="c-tile-icon">${svg(GARMENT_ICON[g.value] ?? GARMENT_ICON.Top, 30)}</span>
            <span class="c-tile-text"><strong>${esc(g.label_ko)}</strong><span>${esc(GARMENT_SUB[g.value] ?? "")}</span></span>`,
            `data-garment="${esc(g.value)}" aria-pressed="${g.value === garment}" class="c-tile"`, x.busy)).join("")}</div>
          ${x.startGender === "men" ? '<p class="c-hint">스커트는 여성 · 전체에서 볼 수 있어요.</p>' : ""}
        </fieldset>
        <input type="hidden" id="target" name="target" value="${esc(garment ?? "")}">
        <button class="c-btn primary c-cta" ${x.busy || !garment ? "disabled" : ""}>${esc(label)} 찾기 시작 ${ARROW}</button>
        ${state.request ? button("cancel-start", "보던 대화로 돌아가기", 'class="c-btn quiet"') : ""}
      </form>
    </main></div>`;
}

function topBar(x, g) {
  const { state, esc, button } = x;
  const gender = { men: "남성", women: "여성" }[g?.gender] ?? (g ? "전체" : null);
  const garment = g ? x.garmentLabel(g.garment ?? state.request?.targets?.[0]?.garment_type ?? "") : null;
  const count = (g?.shortlist ?? []).length;
  const panel = g?.panel !== false;  // ADR 0025: B and L1 have no understanding panel
  return `<header class="c-top"><div class="c-top-left"><img class="c-logo" src="/brand/lumi-logo.png" alt="LUMI" width="96" height="36">
      ${g ? `<span class="c-pill">${esc([gender, garment].filter(Boolean).join(" · "))}</span>` : ""}</div>
    <nav class="c-top-right" aria-label="주요 메뉴">
      ${g && !g.pending && x.isOpen() ? button("shortlist-drawer", `후보함 <span class="c-badge">${count}</span>`, `class="c-btn ghost c-drawer-btn" aria-expanded="${Boolean(x.drawerOpen && x.sideTab() === "t")}" aria-controls="c-side"`, false) : ""}
      ${g && panel && !g.pending && x.isOpen() ? button("drawer", '이해한 것', `class="c-btn ghost c-drawer-btn" aria-label="지금까지 이해한 것 열기" aria-expanded="${x.drawerOpen}" aria-controls="c-side"`, false) : ""}
      ${g?.pending ? button("cancel-pending", "품목 다시 고르기", 'class="c-btn ghost"', false)
        : g && x.isOpen() ? button("end", "마치기", 'class="c-btn ghost"') : button("new", "새 요청", 'class="c-btn ghost"', false)}
    </nav></header>`;
}

// ===== Final LUMI app (LUMI_APP=on, 2026-12-11) =====
// How long LUMI has been working, ticking each second (consumer.js updates [data-since]).
const elapsed = x => x.waitSince ? `<span class="c-elapsed" data-since="${x.waitSince}">${Math.max(0, Math.round((Date.now() - x.waitSince) / 1000))}초</span>` : "";
// No study chrome: the opening screen is the logo and one input; the conversation screen keeps only the logo
// (tap = new conversation). Garment and gender are read from the first words, and only what is missing is asked.
const HOME_EXAMPLES = ["주말 카페에 입을 코트 찾아 줘", "출근할 때 입을 니트", "데이트룩은 어떻게 입을까?"];
const SCOPE_GARMENTS = [["Outer", "아우터"], ["Top", "상의"], ["Bottom", "바지"], ["Skirt", "스커트"]];
const SCOPE_GENDERS = [["women", "여성"], ["men", "남성"], ["any", "상관없어요"]];

// What the user did while LUMI was still working: their words show at once and go out when LUMI is free.
function queuedNote(x) {
  const items = x.queued ?? [];
  if (!items.length) return "";
  const words = items.filter(q => q.text !== undefined).map(q => talkUser(x, q.text)).join("");
  const changes = items.filter(q => q.text === undefined).length;
  return `${words}<p class="c-queued" role="status">${changes ? `바꾼 내용 ${changes}개와 ` : ""}${words ? "이 메시지는" : ""} 지금 하던 일이 끝나면 바로 이어서 할게요.</p>`
    .replace("개와  지금", "개는 지금");
}

function appBar(x, g) {
  const { button } = x;
  const count = (g?.shortlist ?? []).length;
  const live = g && !g.pending && x.isOpen();
  return `<header class="c-top c-top-app">${button("home", '<img class="c-logo" src="/brand/lumi-logo.png" alt="" width="96" height="36">',
      'class="c-logo-btn" aria-label="LUMI · 새 대화"', false)}
    <nav class="c-top-right" aria-label="패널">
      ${live && g.understanding ? button("drawer", "이해한 것", `class="c-btn ghost c-drawer-btn" aria-expanded="${x.drawerOpen && x.sideTab() === "u"}" aria-controls="c-side"`, false) : ""}
      ${live ? button("shortlist-drawer", `후보함 <span class="c-badge">${count}</span>`, `class="c-btn ghost c-drawer-btn" aria-expanded="${Boolean(x.drawerOpen && x.sideTab() === "t")}" aria-controls="c-side"`, false) : ""}
      ${g && x.isOpen() ? button("end", '<span class="c-end-long">대화 마치기</span><span class="c-end-short">마치기</span>', 'class="c-btn ghost c-end-btn" aria-label="대화 마치기"', false) : ""}
    </nav></header>`;
}

export function lumiHome(x) {
  const { esc, button } = x;
  const text = x.home.text;
  return `<div class="chat-ui c-home${x.homeIntro ? " c-intro" : ""}">
    <main class="c-home-main" id="workspace" tabindex="-1">${x.statusMarkup()}
      <div class="c-home-center">
        <h1 class="c-home-brand"><img class="c-home-logo" src="/brand/lumi-logo-1600.png" alt="LUMI" width="1600" height="606" decoding="async"></h1>
        <p class="c-home-line">오늘은 어떤 옷을 찾아볼까요?</p>
        <div class="c-home-who" role="group" aria-label="누구 옷을 볼까요?">${[["women", "여성"], ["men", "남성"]].map(([v, l]) =>
          button("home-gender", l, `data-gender="${v}" aria-pressed="${x.home.gender === v}" class="c-home-pill"`, x.busy)).join("")}</div>
        <form data-form="home" class="c-composer c-home-composer" aria-label="LUMI에게 말하기">
          <label for="home-text" class="visually-hidden">찾는 옷이나 궁금한 것</label>
          <textarea id="home-text" rows="1" maxlength="1000" placeholder="${x.home.gender ? "입을 자리나 찾는 옷을 편하게 적어 주세요" : "먼저 위에서 누구 옷인지 골라 주세요"}" ${x.busy || !x.home.gender ? "disabled" : ""}>${esc(text)}</textarea>
          <button type="submit" class="c-send" aria-label="보내기" ${x.busy || !x.home.gender || !text.trim() ? "disabled" : ""}>${SEND_ICON}</button>
        </form>
        <div class="c-home-examples" role="group" aria-label="이렇게 말해 보세요">${HOME_EXAMPLES.map(t =>
          button("home-example", esc(t), `data-text="${esc(t)}" class="c-home-ex"`, x.busy || !x.home.gender)).join("")}</div>
      </div>
    </main></div>`;
}

function talkLumi(x, m, live) {
  const { esc, button } = x;
  if (m.pending) return lumi(`<div class="c-assistant c-writing"><span class="c-dots" aria-label="LUMI가 답을 쓰고 있어요"><i></i><i></i><i></i></span>${elapsed(x)}</div>`);
  const go = m.suggest && live ? `<div class="c-next c-next-light">${button("talk-suggest", `‘${esc(m.suggest)}’ 보러 가기 ${ICON_MORE}`,
    `data-text="${esc(m.suggest)}" class="c-link-btn"`, x.busy)}</div>` : "";
  return lumi(`<div class="c-assistant"><p class="c-say">${esc(m.text)}</p></div>${go}`);
}
const talkUser = (x, text) => `<div class="c-row user"><div class="c-user"><p>${x.esc(text)}</p></div></div>`;

function scopeCard(x) {
  const { button } = x;
  const pre = x.pre;
  const rows = [];
  if (!pre.garment) rows.push(`<div class="c-scope-row"><span>어떤 옷부터 볼까요?</span><div class="c-quick">${SCOPE_GARMENTS
    .filter(([v]) => !(v === "Skirt" && pre.gender === "men")).map(([v, label]) => button("scope-garment", label, `data-garment="${v}" class="c-chip"`, x.busy)).join("")}</div></div>`);
  if (false && pre.gender == null) rows.push(`<div class="c-scope-row"><span>누구 옷이에요?</span><div class="c-quick">${SCOPE_GENDERS
    .map(([v, label]) => button("scope-gender", label, `data-gender="${v}" class="c-chip"`, x.busy)).join("")}</div></div>`);
  return lumi(`<div class="c-assistant c-scope"><p class="c-say">${pre.asked || "좋아요. 하나만 알려 주시면 바로 골라 볼게요."}</p>${rows.join("")}</div>`);
}

/** Before a request exists: the first words, LUMI's answer to a question, and the one card asking what is missing. */
export function lumiPre(x) {
  const pre = x.pre;
  const thread = pre.messages.map(m => m.role === "user" ? talkUser(x, m.text) : talkLumi(x, m, true)).join("")
    + (pre.ask ? scopeCard(x) : "") + (pre.starting ? thinking(x, true) : "");
  return `<div class="chat-ui c-workspace c-pre">${appBar(x, null)}
    <div class="c-body"><main class="c-thread" id="workspace" tabindex="-1" aria-label="대화">${thread}
      <div class="c-status-slot">${x.statusMarkup()}</div>
      <form data-form="pre" class="c-composer" aria-label="메시지 보내기">
        <label for="pre-text" class="visually-hidden">메시지</label>
        <textarea id="pre-text" rows="1" maxlength="1000" placeholder="LUMI에게 메시지 보내기">${x.esc(pre.text)}</textarea>
        <button type="submit" class="c-send" aria-label="보내기" ${x.busy || !pre.text.trim() ? "disabled" : ""}>${SEND_ICON}</button></form>
    </main></div></div>`;
}

const SITUATIONS = ["출근할 때 입을 옷이에요", "데이트에 입고 갈 거예요", "주말에 편하게 입을 거예요", "여행 갈 때 입으려고요"];

/** After gender and garment: the conversation opens, but nothing is recommended until the user says the occasion. */
export function chatPending(x) {
  const { esc, button } = x;
  const garment = x.garmentLabel(x.pending.garment);
  const g = { pending: true, gender: x.pending.gender || null, garment: x.pending.garment, turn: 0, shortlist: [] };
  return `<div class="chat-ui">${topBar(x, g)}
    <div class="c-body"><main class="c-thread c-solo" id="workspace" tabindex="-1" aria-label="대화">
      ${lumi(`<div class="c-assistant"><p class="c-say">${esc(garment)}${josa(garment)} 찾아볼게요. <strong>어떤 자리에서 입으실 건가요?</strong> 상황과 원하는 느낌을 편하게 말씀해 주세요.</p>
        <p class="c-hint">예: 다음 주 발표가 있어서 단정한데 너무 딱딱하지 않은 옷이요</p>
        <div class="c-quick" role="group" aria-label="상황 예시">${SITUATIONS.map(s => button("start-quick", esc(s), `data-text="${esc(s)}" class="c-chip"`, x.busy)).join("")}</div></div>`).replace('class="c-row ', 'class="c-row c-enter ')}
      ${x.busy ? thinking(x) : ""}
      <div class="c-status-slot">${x.statusMarkup()}</div>
      <form data-form="chat-start" class="c-composer" aria-label="상황 보내기">
        <label for="start-text" class="visually-hidden">상황과 원하는 느낌</label>
        <textarea id="start-text" rows="1" maxlength="4000" placeholder="어떤 자리에 입을 옷인지 알려 주세요" ${x.busy ? "disabled" : ""}>${esc(x.pending.text)}</textarea>
        <button type="submit" class="c-send" aria-label="보내기" ${x.busy || !x.pending.text.trim() ? "disabled" : ""}>${SEND_ICON}</button></form>
    </main></div></div>`;
}

/** [마치기]: one sheet with what this conversation came to. Nothing is saved; the next conversation starts fresh. */
export function chatWrap(x) {
  const { button } = x;
  const g = x.state.graph;
  if (!g) return "";
  return `<div class="sheet-backdrop"><section class="sheet c-wrap" role="dialog" aria-modal="true" aria-labelledby="c-wrap-title">
    <h2 id="c-wrap-title">이번 대화 정리</h2>${recap(x, g)}
    <p class="c-hint">마치면 이 대화는 닫혀요. 내용은 저장하지 않고, 다음 대화는 처음부터 시작해요.</p>
    <div class="c-wrap-actions">${button("wrap-cancel", "계속 보기", 'class="c-btn ghost"', false)}${button("wrap-end", x.app ? "대화 마치기" : "마치기", 'class="c-btn primary"', x.busy)}</div></section></div>`;
}

function recap(x, g) {
  const { esc } = x;
  const f = g.final;
  const price = f?.price_krw ? `${Number(f.price_krw).toLocaleString("ko-KR")}원` : "";
  const decided = f ? `<article class="c-wrap-final">${f.image_url ? `<img src="${esc(f.image_url)}" alt="">` : ""}<div>
      <span class="c-wrap-label">결정한 옷</span>${f.brand ? `<span class="c-final-brand">${esc(f.brand)}</span>` : ""}<strong>${esc(f.title)}</strong>
      ${price ? `<span class="c-final-price">${price}</span>` : ""}
      ${f.url ? `<a class="c-btn ghost" href="${esc(f.url)}" target="_blank" rel="noopener noreferrer">29CM에서 보기</a>` : ""}</div></article>`
    : researchUi(g) ? `<p class="c-wrap-none">후보함에 ${g.shortlist?.length ?? 0}벌을 남겼어요.</p>` : '<p class="c-wrap-none">아직 결정한 옷은 없어요.</p>';
  const tray = (g.shortlist ?? []).filter(s => s.product_id !== f?.product_id);
  const trayHtml = tray.length ? `<div class="c-wrap-sec"><span class="c-wrap-label">후보함 ${tray.length}벌</span><ul class="c-wrap-tray">${(researchUi(g) ? tray : tray.slice(-6)).map(item =>
    `<li>${item.url ? `<a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer" title="${esc(item.title)}">` : `<span title="${esc(item.title)}">`}${item.image_url ? `<img src="${esc(item.image_url)}" alt="${esc(item.title)}">` : ""}${item.url ? "</a>" : "</span>"}</li>`).join("")}</ul></div>` : "";
  const named = (g.said ?? []).map(s => `${esc(s.label_ko)} ${esc(s.values_ko.join("·"))}${s.polarity === "avoid" ? " 빼기" : ""}`);
  const picked = (g.chips ?? []).filter(c => c.pinned || c.confirmed).map(c => `${esc(c.label_ko)} ${esc(c.value_label_ko ?? c.value)}`);
  const situation = (g.situations ?? []).map(s => esc(s.raw || s.value)).join(" · ");
  const pills = [...named, ...picked].map(t => `<li class="c-p confirmed"><span class="c-p-text">${t}</span></li>`).join("");
  const understood = (situation || pills) && !researchUi(g) ? `<div class="c-wrap-sec"><span class="c-wrap-label">이해한 것</span>
    ${situation ? `<p class="c-situ"><span>상황</span>${situation}</p>` : ""}${pills ? `<ul class="c-ps">${pills}</ul>` : ""}</div>` : "";
  return `${decided}${trayHtml}${understood}`;
}

/** A shortlist item, large: photo, brand, title, price, link, decide. */
export function trayDetail(x) {
  const { esc, button } = x;
  if (x.trayOpen === "all") {
    const items = x.state.graph?.shortlist ?? [];
    return `<div class="sheet-backdrop">${button("tray-close", "", 'class="c-sheet-scrim" aria-label="닫기"', false)}
      <section class="sheet c-library" role="dialog" aria-modal="true" aria-labelledby="c-library-title">
      <div class="c-library-head"><div><h2 id="c-library-title">후보함 <span>${items.length}벌</span></h2>
        <p class="c-hint">사진을 누르면 다음 메시지의 대상으로 선택돼요. 담기와 삭제는 추천 취향을 바꾸지 않아요.</p></div>
        ${button("tray-close", "닫기", 'id="c-library-close" class="c-btn ghost"', false)}</div>
      ${items.length ? `<ul class="c-library-grid">${items.map(item => `<li>
        ${referencePhoto(x, item)}
        ${item.brand ? `<span class="c-card-brand">${esc(item.brand)}</span>` : ""}<strong>${esc(item.title)}</strong>
        <div class="c-library-actions">${/^https?:\/\//.test(item.url ?? "") ? `<a class="c-btn ghost" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">29CM에서 보기</a>` : ""}
          ${button("tray-remove", "후보함에서 제거", `data-product="${esc(item.product_id)}" class="c-btn quiet"`, !x.canFeedback())}</div></li>`).join("")}</ul>`
        : '<p class="c-library-empty">아직 저장한 옷이 없어요. 상품의 ‘후보함에 담기’를 눌러 저장해 보세요.</p>'}
      </section></div>`;
  }
  const item = (x.state.graph?.shortlist ?? []).find(s => s.product_id === x.trayOpen);
  if (!item) return "";
  const price = item.price_krw ? `${Number(item.price_krw).toLocaleString("ko-KR")}원` : "";
  return `<div class="sheet-backdrop">${button("tray-close", "", 'class="c-sheet-scrim" aria-label="닫기"', false)}
    <section class="sheet c-detail" role="dialog" aria-modal="true" aria-labelledby="c-detail-title">
      <div class="c-detail-img">${item.image_url ? `<img src="${esc(item.image_url)}" alt="${esc(item.title)}">` : ""}</div>
      <div class="c-detail-body">${item.brand ? `<span class="c-final-brand">${esc(item.brand)}</span>` : ""}
        <h2 id="c-detail-title">${esc(item.title)}</h2>${price ? `<span class="c-final-price">${price}</span>` : ""}
        ${item.url ? `<a class="c-btn ghost" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">29CM에서 보기</a>` : ""}
        <div class="c-detail-actions">${!researchUi(x.state.graph) ? button("tray-decide", "이걸로 결정할게요", `data-product="${esc(item.product_id)}" class="c-btn primary"`, !x.canFeedback()) : button("tray-view", "후보함 전체 보기", 'class="c-btn primary"', false)}
          ${button("tray-close", "닫기", 'class="c-btn quiet"', false)}</div></div>
    </section></div>`;
}

export function chatScreen(x) {
  const { state, button } = x;
  // Before the first turn finishes there is no graph view yet: draw the empty conversation with "고르고 있어요".
  const g = state.graph ?? { chat: [], turn: 0, shortlist: [], chips: [], hypotheses: [], said: [], visual_conditions: [] };
  if (!x.isOpen()) {
    return `<div class="chat-ui">${topBar(x, g)}<main class="c-done" id="workspace" tabindex="-1">${x.statusMarkup()}
      <section class="c-wrap c-wrap-page" aria-labelledby="c-wrap-title"><span class="c-eyebrow">대화를 마쳤어요</span><h1 id="c-wrap-title">이번 대화 정리</h1>
        ${recap(x, g)}<p class="c-hint">이 대화의 내용은 다음 대화로 이어지지 않아요.</p>
        <div class="c-wrap-actions">${button("new", `새 대화 시작 ${ARROW}`, 'class="c-btn primary"', false)}</div></section></main></div>`;
  }
  const app = x.app;
  const opening = app ? (x.preLog ?? []).map(m => m.role === "user" ? talkUser(x, m.text) : talkLumi(x, m, false)).join("") : enter(greeting(x, g), x.animateFrom === 0);
  const waiting = app && x.talkWaiting ? talkUser(x, x.talkWaiting) + talkLumi(x, { pending: true }, false) : "";
  return `<div class="chat-ui c-workspace${app ? " c-app" : ""}${x.arriving ? " c-arrive" : ""}">${app ? appBar(x, g) : topBar(x, g)}
    <div class="c-body">
      <main class="c-thread" id="workspace" tabindex="-1" aria-label="대화">
        ${app && g.continued_from ? `<div class="c-scope-return">${button('resume', '이전 품목의 대화·후보함 보기', `data-request="${x.esc(g.continued_from)}" class="c-btn quiet"`, x.busy)}</div>` : ''}
        ${opening}${(g.chat ?? []).map((entry, i) => entry.role === "user" && x.preHide && entry.text === x.preHide && !(g.chat ?? []).slice(0, i).some(e => e.role === "user") ? "" : enter(bubble(x, g, entry), i >= x.animateFrom)).join("")}${waiting}${liveBanners(x, g)}${finalBubble(x, g)}${thinking(x)}${app ? queuedNote(x) : ""}
        <div class="c-status-slot">${x.statusMarkup()}</div>
        ${composer(x, g)}
      </main>
      ${x.drawerOpen ? button("panels-close", "", 'class="c-scrim" aria-label="패널 닫기"', false) : ""}
      <aside class="c-side c-side-tabs" id="c-side" aria-label="이해한 것과 후보함" data-open="${x.drawerOpen}">${sidePanel(x, g)}</aside>
    </div>
    ${x.overlays()}</div>`;
}

// One side panel (2026-12-11): [이해한 것 | 후보함] tabs. Without an understanding panel (B, L1) only the tray shows.
function sidePanel(x, g) {
  const { button } = x;
  const hasPanel = Boolean(g.understanding) || g.panel !== false;
  const tab = hasPanel ? x.sideTab() : "t";
  const count = (g.shortlist ?? []).length;
  const tabs = hasPanel ? `<div class="c-tabs" role="tablist" aria-label="패널">
      ${button("side-tab", "이해한 것", `data-tab="u" role="tab" aria-selected="${tab === "u"}" class="c-tab"`, false)}
      ${button("side-tab", `후보함 <span class="c-badge">${count}</span>`, `data-tab="t" role="tab" aria-selected="${tab === "t"}" class="c-tab"`, false)}</div>` : "";
  const body = tab === "t" ? tray(x, g) : g.understanding ? understandingPanel(x, g) : understood(x, g);
  return `<div class="c-side-card ${tab === 'u' && g.understanding ? 'c-side-understanding' : tab === 't' ? 'c-side-tray' : ''}">${tabs}<div class="c-tabpane" role="tabpanel" data-tab="${tab}">${body}</div></div>`;
}

// New bubbles slide in once; a re-render of the same conversation never replays the animation.
const enter = (html, fresh) => fresh ? html.replace('class="c-row ', 'class="c-row c-enter ') : html;
const lumi = (body, label = "LUMI") => `<section class="c-row lumi" aria-label="${label}"><span class="c-avatar" aria-hidden="true">${STAR}</span><div class="c-col">${body}</div></section>`;

function greeting(x, g) {
  const garment = x.garmentLabel(x.state.request?.targets?.[0]?.garment_type ?? "");
  return lumi(`<div class="c-assistant"><p class="c-say">${x.esc(garment)}${josa(garment)} 찾아볼게요. <strong>어떤 자리에서 입으실 건가요?</strong></p></div>`);
}

function josa(word) {
  const last = word.charCodeAt(word.length - 1);
  return last >= 0xac00 && last <= 0xd7a3 && (last - 0xac00) % 28 ? "을" : "를";
}

function bubble(x, g, entry) {
  const { esc } = x;
  if (entry.kind === "talk") return entry.role === "user" ? talkUser(x, entry.text) : talkLumi(x, entry, x.isOpen() && x.canFeedback());
  if (entry.role === "user") {
    const parts = [];
    if (entry.answer) parts.push(`<p>${esc(entry.answer)}</p>`);
    if (entry.picks?.length) parts.push(`<div class="c-picked"><span>${entry.picks.length}벌 담았어요</span><span class="c-picked-thumbs">${entry.picks.slice(0, 4).map(p =>
      p.image_url ? `<img src="${esc(p.image_url)}" alt="${esc(p.title)}">` : "").join("")}</span></div>`);
    if (entry.similar?.length) parts.push(`<div class="c-picked"><span class="c-picked-thumbs">${entry.similar.slice(0, 4).map(s =>
      s.image_url ? `<img src="${esc(s.image_url)}" alt="${esc(s.title)}">` : "").join("")}</span><span>${entry.similar.length > 1 ? `이 ${entry.similar.length}벌과` : "이 옷과"} 비슷한 걸 보여 주세요</span></div>`);
    if (entry.comparison_basis?.source === 'latest_grid') parts.push(`<span class="c-comparison-basis">방금 추천한 ${esc(entry.comparison_basis.count)}벌을 기준으로</span>`);
    if (entry.references?.length) parts.push(`<div class="c-picked">${x.app ? "" : `<span>${entry.references.length}벌을 기준으로 요청</span>`}<span class="c-picked-thumbs">${entry.references.map(p => p.image_url ? `<img src="${esc(p.image_url)}" alt="${esc(p.title)}">` : "").join("")}</span></div>`);
    if (entry.all_bad) parts.push("<p>다른 방향으로 볼래요</p>");
    if (entry.text) parts.push(`<p>${esc(entry.text)}</p>`);
    if (!parts.length) return "";
    return `<div class="c-row user" data-entry="${esc(entry.id)}">${rewindControls(x, g, entry, `<div class="c-user">${parts.join("")}</div>`)}</div>`;
  }
  if (entry.kind === "ask") return askBubble(x, g, entry);
  const presentation = replyPresentation(entry);
  presentation.natural = entry.natural ?? null;  // final LUMI: the stylist sentence written after the cards
  // final LUMI: an answer about a picked product ("이건 무슨 소재야?") or a "which one?" comes as a say notice
  const said = (entry.notices || []).filter(n => n.kind === "say" && n.text).map(n => n.text.replace(/^(?:비교|추정|확인 필요)\s*[:：]\s*/gm, "")).join("\n");
  if (x.app && !presentation.natural && said && !entry.cards?.length) presentation.natural = { text: said };
  const notices = presentation.natural || presentation.summary || presentation.sections.length ? assistantReply(x, presentation) : '';
  const text = '';
  const empty = entry.empty && x.app ? `<div class="c-assistant"><p class="c-say">${entry.empty === "hidden_empty" ? "넘긴 옷을 빼니 더 보여 드릴 옷이 없어요." : "이 조건에 맞는 옷은 다 보여 드렸어요. 조금 다르게 말씀해 주시면 다시 찾아볼게요."}</p></div>`
    : entry.empty ? `<div class="c-assistant"><p class="c-say">${entry.empty === "hidden_empty" ? "별로라고 하신 옷을 빼니 남은 옷이 없어요." : "현재 조건에서 새로 볼 수 있는 옷이 없어요. 원하는 조건을 바꾸거나 후보함을 열어 보세요."}</p>
    ${entry.empty === "hidden_empty" && liveSet(x, g, entry) ? x.button("adjust", "숨긴 옷 다시 보기", 'data-adjust="unhide" class="c-btn ghost"', !x.canFeedback()) : ""}</div>` : "";
  // An image question takes the place of the cards only while it is open: skipped or answered, the live set shows again.
  // One thing to answer per screen: while a question is open its cards wait; skipped or answered, they show again.
  const askOpen = Boolean(g.ask);
  const live = liveSet(x, g, entry);
  // Final LUMI: the cards the reply talks about stay on screen; the question simply follows them.
  const hidden = x.app ? false : live ? askOpen && entry.kind !== "compare" : entry.hidden_by_ask;
  let cards = "";
  if (entry.cards?.length && !hidden) cards = entry.kind === "compare" ? compareCards(x, g, entry) : recCards(x, g, entry);
  const intro = entry.cards?.length && !hidden && !notices && entry.kind !== "compare"
    ? '<div class="c-assistant"><p class="c-say">이런 옷은 어떠세요? 마음에 드는 옷을 골라 주세요.</p></div>'
    : entry.kind === "compare" && entry.cards?.length ? '<div class="c-assistant"><p class="c-say">후보함의 옷을 나란히 놓아 봤어요.</p></div>' : "";
  if (!notices && !text && !empty && !cards && !intro) return "";
  return lumi(`${notices}${intro}${text}${empty}${cards}`);
}

function compactValues(text) {
  const values = text.split(/[·ㆍ]/).map(s=>s.trim()).filter(Boolean);
  return values.length > 3 ? `${values.slice(0,2).join(' · ')} 등 ${values.length}가지` : values.join(' · ');
}

/** Presentation of one reply, including older saved transcripts. Original evidence stays in details. */
function humanReplyText(value) {
  return String(value || '').split(/\s+\/\s+/).filter(part=>
    !(/[‘'“][^’'”]*(?:반질|번들|광택|윤기|소매|단추)[^’'”]*[’'”].*(?:미니멀|캐주얼|빈티지).*해석/.test(part)))
    .map(part=>part.replace(/\s*[—–-]?\s*원하신 정도까지 맞추지는 못했어요[.!]?/g,'')
      .replace(/패널에서 지정하신/g,'고르신').replace(/수정 요청을 (.*?)으로 해석/g,'원하신 $1')
      .replace(/‘[^’]+’ 표현을 (.*?)로 해석\s*·?\s*추정/g,'$1')
      .replace(/^(.*?) 느낌도 어울릴 것 같아 참고했어요\s*(?:\(추정\))?\s*$/,'$1')
      .replace(/^선택하신 옷에서 (.*?) 취향을 추정\s*$/,'$1')
      .replace(/\s*\((?:추정|확정 아님)\)|\s*·\s*추정\s*$/g,'')
      .replace(/^톤\s*:/,'색감:').replace(/등록 속성을 모두 맞춘 후보는 \d+벌 중 0벌이에요\./g,'원하신 조건에 맞는 후보를 아직 찾지 못했어요.')
      .split(/\n+/).filter(line=>!/(?:상품명(?:에|에서).*(?:표현|표시|확인|제외)|\bPI\b|\bFEA\b|SigLIP|임베딩|등록된?\s*속성)/i.test(line)).join(' ').replace(/상품명/g,'옷 이름'))
    .map(s=>s.trim()).filter(s=>s && !/^(?:사진에서 보이는 느낌|사진 유사도|선택(?:한|하신) 사진과 분위기|‘[^’]+’ 느낌과 사진).*(?:참고|가까)/.test(s)
      && !/^(?:선택(?:한|하신)|기준|마음에 드신) 옷의 (?:전체 )?분위기.*(?:참고|가까|살펴)/.test(s)).join(' · ');
}

export function replyPresentation(entry) {
  const groups = new Map();
  const add = (title, text) => {
    if (!text?.trim() || text.includes('원하신 정도까지 맞추지는 못했어요')) return;
    if (!groups.has(title)) groups.set(title, []);
    if (!groups.get(title).includes(text.trim())) groups.get(title).push(text.trim());
  };
  const details = [], prose = [];
  let summary = '';
  for (const notice of entry.notices || []) {
    const original = String(notice.text || '').trim();
    if (notice.kind==='basis') { add('비교 기준',original); continue; }
    if (notice.reply) {
      summary ||= notice.reply.summary || '';
      for (const section of notice.reply.sections || []) for (const item of section.items || []) add(section.title,item);
      if (original) details.push(original);
      continue;
    }
    if (!original) continue;
    let converted = false;
    for (const line of original.split(/\n+/).map(s=>s.trim()).filter(Boolean)) {
      const tagged = line.match(/^(비교 기준|반영한 내용|반영|추정|확인할 점|확인 필요|고른 이유|공통 추천 근거)\s*[:：]\s*(.+)$/);
      if (tagged) { add(tagged[1]==='비교 기준'?'비교 기준':/반영/.test(tagged[1])?'반영한 내용':/확인/.test(tagged[1])?'확인할 점':/근거|이유/.test(tagged[1])?'고른 이유':'추정',tagged[2]); converted = true; continue; }
      const count = line.match(/이번 (\d+)벌 중 (\d+)벌의 등록된 속성이 맞아요/);
      const clean = line.replace(/\s*\(이번 \d+벌 중 \d+벌의 등록된 속성이 맞아요\)/g,'').replace(/^선택하신 옷을 참고해,?\s*/,'');
      if (clean.includes(' → ') && /방향으로 반영했어요/.test(clean)) {
        const value=compactValues(clean.split(' → ').slice(1).join(' → ').replace(/ 방향으로 반영했어요.*$/,''));
        add('반영한 내용',value + (count && +count[2]===0?' — 이번에는 원하신 방향에 맞는 후보를 찾지 못했어요':''));
        if (count && +count[2] < +count[1]) add('확인할 점',`등록 속성을 모두 맞춘 후보는 ${count[1]}벌 중 ${count[2]}벌이에요.`);
        converted = true;
      } else if (clean.includes(' — ')) {
        const [title, ...rest] = clean.split(' — '); const note = rest.join(' — ');
        const short = title.replace(/^지금 보이는\s*/,'');
        if (/상품명/.test(note)) {
          add('반영한 내용',short);
          add('확인할 점',/제외/.test(note)?'상품명에 표시되지 않은 특징은 유무를 확인하지 못했어요.':'상품명에서 확인되는 표현을 우선 참고했어요.');
        } else if (/추정|취향 해석/.test(note)) {
          add('추정',short + (/사진 유사도/.test(note)?' — 사진 유사도로 참고했어요.':''));
          if (/찾지 못/.test(note)) add('확인할 점','이번 후보에서 요청한 모습과 충분히 가까운 옷은 찾지 못했어요.');
        } else if (/확인하지 못|반영하지 못|일부 속성/.test(note)) add('확인할 점',short + ' — ' + note);
        else if (/분위기|맥락/.test(note)) add('반영한 내용',short);
        else { prose.push(clean); continue; }
        converted = true;
      } else if (notice.kind === 'rationale') { add('고른 이유',line.replace(/^공통 추천 근거:\s*/,'')); converted=true; }
      else prose.push(line);
    }
    if (converted) { details.push(original); if (notice.kind==='refinement') summary ||= /참고해|기준으로/.test(original)?'선택하신 옷을 참고해 다시 골랐어요.':'말씀하신 내용을 참고해 다시 골랐어요.'; }
  }
  if (entry.text?.trim()) prose.push(entry.text.trim());
  if (!summary && prose.length) summary = prose.shift();
  // Unclassified messages remain intact; no inferred meaning is added by the renderer.
  const paragraphs = [...new Set(prose)].filter(text=>text!==summary);
  // Current and older replies share three user-facing rows. Internal verification stays in the logs.
  const visible = new Map(['비교 기준','반영한 내용','고른 이유'].map(title=>[title,[]]));
  for (const title of visible.keys()) {
    const items=groups.get(title)||[];
    visible.set(title,[...new Set(items.map(humanReplyText).filter(Boolean))].slice(0,2));
  }
  const quotes=(entry.notices||[]).flatMap(n=>n.reply?.details||[]);
  if (!quotes.length) for (const text of details) for (const match of text.matchAll(/[‘“]([^’”]{2,160})[’”]/g)) quotes.push(match[1]);
  return {summary:humanReplyText(summary), paragraphs:paragraphs.map(humanReplyText).filter(Boolean),
    sections:[...visible].filter(([,items])=>items.length).map(([title,items])=>({title,items})),
    details:[...new Set(quotes)].slice(0,3).map(q=>`“${q.length>140?q.slice(0,140)+'…':q}”`)};
}

// LUMI (2026-12-11): one spoken paragraph instead of a report. What was applied joins the opening sentence
// ("…다시 골랐어요. 코트를 우선했어요."); the comparison basis is a quiet line; reasons and quotes fold into 자세히.
const sentence = text => { const t = String(text).replace(/^[^:：]{1,10}[:：]\s*/, '').trim(); return !t ? '' : /[.!?요다]$/.test(t) ? t : t + '.'; };
function assistantReply(x, reply) {
  const {esc} = x;
  if (x.app) {  // final LUMI: only the stylist's own sentence; no system report, no "못 찾았어요", no evidence fold
    if (reply.natural?.pending) return `<div class="c-assistant c-writing"><span class="c-dots" aria-label="LUMI가 답을 쓰고 있어요"><i></i><i></i><i></i></span>${elapsed(x)}</div>`;
    const said = humanReplyText(reply.natural?.text);
    return said ? `<div class="c-assistant"><p class="c-reply-summary">${esc(said)}</p></div>` : '';
  }
  const section = title => reply.sections.find(s => s.title === title)?.items ?? [];
  const applied = section('반영한 내용').map(sentence).filter(Boolean);
  const basis = section('비교 기준');
  const reasons = section('고른 이유');
  // Cards and the checked result sentence are already ready; do not hide them behind a second writing wait.
  const opening = humanReplyText(reply.natural?.text) || [reply.summary, ...applied].filter(Boolean).join(' ')
    || (reply.natural?.pending ? '이런 옷은 어떠세요? 마음에 드는 옷을 골라 주세요.' : '');
  const more = [...reasons.map(r => `고른 이유 · ${r}`), ...reply.details];
  return `<div class="c-assistant">
    ${opening ? `<p class="c-reply-summary">${esc(opening)}</p>`:''}
    ${reply.paragraphs.map(text=>`<p class="c-say">${esc(text)}</p>`).join('')}
    ${basis.length && !reply.natural?.text ? `<p class="c-reply-basis">${basis.map(esc).join(' · ')}</p>`:''}
    ${more.length ? `<details class="c-reply-evidence"><summary>자세히</summary>${more.map(text=>`<p>${esc(text)}</p>`).join('')}</details>`:''}
  </div>`;
}

// Going back: "여기로 돌아가기" drops everything after this bubble and shows that moment's screen again;
// "고치기" does the same and sends the corrected words in its place.
function rewindControls(x, g, entry, bubbleHtml) {
  const { esc, button } = x;
  if (!entry.rewind || !x.isOpen() || g.final) return bubbleHtml;
  const r = x.rewindDraft();
  const off = !x.canFeedback();
  if (r?.id === entry.id && r.mode === "edit") {
    return `<form data-form="rewind-edit" class="c-user c-edit" aria-label="보낸 말 고치기"><label for="rewind-text" class="visually-hidden">고칠 내용</label>
      <textarea id="rewind-text" rows="2" maxlength="4000">${esc(r.text)}</textarea>
      <p class="c-edit-note">이 말 뒤의 대화는 지워지고, 여기부터 다시 찾아요.</p>
      <div class="c-edit-actions">${button("rewind-cancel", "취소", 'class="c-btn quiet"', false)}
        <button type="submit" class="c-btn light" ${off || !r.text.trim() ? "disabled" : ""}>고쳐서 보내기</button></div></form>`;
  }
  if (r?.id === entry.id && r.mode === "back") {
    return `${bubbleHtml}<div class="c-rewind-confirm" role="group" aria-label="여기로 돌아가기"><span>이 답 뒤의 대화가 지워져요.</span>
      ${button("rewind-cancel", "취소", 'class="c-btn quiet"', false)}${button("rewind-go", "돌아가기", `data-entry="${esc(entry.id)}" class="c-btn primary"`, off)}</div>`;
  }
  const tools = `<div class="c-rewind" role="group" aria-label="이 답 다시 하기">
    ${entry.text ? button("rewind-edit", `${PEN}고치기`, `data-entry="${esc(entry.id)}" class="c-rewind-btn"`, off) : ""}
    ${button("rewind-back", `${BACK}여기로 돌아가기`, `data-entry="${esc(entry.id)}" class="c-rewind-btn"`, off)}</div>`;
  return `${bubbleHtml}${tools}`;
}

// Shop titles carry campaign tags and codes ("[29CM 단독]", "_black", "SW6W…"); show the product name only.
// Final LUMI: a question card says only the question (no "종류는 옷의 형태를 뜻해요. 용어 대신 사진으로 볼게요.").
function askLine(prompt) {
  return askLineFull(prompt).replace(/\s*여러 개 골라도 돼요\.?/, "");
}
function askLineFull(prompt) {
  const parts = String(prompt ?? "").split(/(?<=[.?!요])\s+/).filter(Boolean);
  const asked = parts.filter(t => /\?$/.test(t));
  return (asked.length ? asked : parts.slice(-1)).join(" ") + (asked.length && /여러 개/.test(prompt) && !asked.some(t => /여러 개/.test(t)) ? " 여러 개 골라도 돼요." : "");
}

function cleanTitle(title) {
  const t = String(title ?? "").replace(/\[[^\]]*\]/g, " ").replace(/\((?:[^)]*(?:착용|pick|PICK|단독|리오더|EDITION|우먼|여성|남성)[^)]*)\)/g, " ")
    .replace(/_[^\s_]+$/, "").replace(/\(\s*\d+\s*colou?rs?\s*\)/gi, " ").replace(/\s+-?\s*\d+\s*colou?rs?\b/gi, " ")
    .replace(/\s+-?\s*[A-Z][A-Z0-9]*\d[A-Z0-9]{3,}\b/g, "").replace(/\s+-\s*$/, "").replace(/\s+/g, " ").trim();
  return t || String(title ?? "");
}

const highlight = html => html.replace(/^'([^']+)'/, (_, q) => `<mark>‘${q}’</mark>`);
const liveSet = (x, g, entry) => entry.set_id && entry.set_id === g.set_id && x.isOpen();

// One reference selection everywhere: recommendations, history and the shortlist.
function referencePhoto(x, card, badge = "", source = "library") {
  const picked = (x.draft().productReferences ?? []).includes(card.product_id);
  const image = card.image_url ? `<img src="${x.esc(card.image_url)}" alt="" loading="lazy">` : '<span class="c-noimg">사진 없음</span>';
  return x.button("object-reference", `${image}${badge}<span class="c-check" aria-hidden="true">✓</span>`,
    `data-product="${x.esc(card.product_id)}" data-reference-source="${x.esc(source)}" class="c-card-img" aria-pressed="${picked}" aria-label="${x.esc(card.title)} 대화 대상 ${picked ? '선택 해제' : '선택'}" title="사진을 눌러 다음 메시지의 대상으로 선택해요"`, !x.canFeedback());
}

function recCards(x, g, entry) {
  const { esc, button } = x;
  const live = liveSet(x, g, entry);
  const d = x.draft();
  const inTray = new Set((g.shortlist ?? []).map(s => s.product_id));
  const cards = entry.cards.map((card, i) => {
    const picked = live ? (d.selections.some(s => s.candidate_id === card.candidate_id) || (d.references ?? []).includes(card.candidate_id)) : inTray.has(card.product_id);
    const image = card.image_url ? `<img src="${esc(card.image_url)}" alt="" loading="lazy">` : '<span class="c-noimg">사진 없음</span>';
    const badge = card.slot === "novel" ? '<span class="c-new">새로운 스타일</span>' : "";
    const frame = `${image}${badge}<span class="c-check" aria-hidden="true">✓</span>`;
    const pic = x.app && !x.isOpen() ? `<div class="c-card-img is-static">${image}${badge}</div>` : researchUi(g) && x.isOpen() ? referencePhoto(x, card, badge, entry.id) : live
      ? `<button type="button" class="c-card-img" data-action="select" data-card="${esc(card.candidate_id)}" aria-pressed="${picked}" aria-label="${esc(card.title)} ${picked ? "선택 해제" : "선택"}" ${x.canFeedback() ? "" : "disabled"}>${frame}</button>`
      : `<div class="c-card-img is-static" data-picked="${picked}">${frame}</div>`;
    const decide = live && !researchUi(g) ? button("preview-final", "이걸로 결정할게요", `data-card="${esc(card.candidate_id)}" class="c-decide"`, !x.canFeedback()) : "";
    const brand = card.brand ? `<span class="c-card-brand">${esc(card.brand)}</span>` : "";
    const saved = inTray.has(card.product_id);
    // 2026-12-11: saving is a heart on the photo, not a wide button under every card
    const save = researchUi(g) && x.isOpen() ? button(live?"card-save":"product-save", saved ? HEART_ON : HEART_OFF,
      `data-card="${esc(card.candidate_id)}" data-product="${esc(card.product_id)}" class="c-save c-heart" aria-pressed="${saved}" aria-label="${esc(card.title)} ${saved ? '후보함에서 빼기' : '후보함에 담기'}" title="${saved ? '후보함에서 빼기' : '후보함에 담기'}"`, !x.canFeedback()) : "";
    // B shows no per-card reason under the product (team decision 2026-12-05); the reason stays in state and logs.
    const why = g.condition === "B" ? "" : humanReplyText(card.why);
    // one line under the photo: why this card (the attribute list lives in the product detail)
    return `<article class="c-card" style="--i:${i}"><div class="c-card-media">${pic}${save}</div>${brand}<span class="c-card-title" title="${esc(card.title)}">${esc(cleanTitle(card.title))}</span>${why ? `<span class="c-card-match">${esc(why)}</span>` : `<span class="c-card-why">${esc(factLine(x, card.facts))}</span>`}${decide}</article>`;
  }).join("");
  if (!live) return `<div class="c-cards past">${cards}</div>`;
  const count = researchUi(g) ? (d.productReferences ?? []).length : d.selections.length;
  if (!researchUi(g)) {
  // Two choices in one row: the same direction (with picks or not) or a different direction.
  const next = count
    ? `<button type="submit" form="feedback-form" class="c-btn primary" data-submit="grid" ${x.canSubmit(d) ? "" : "disabled"}>${count}벌 담고 더 보기</button>`
    : g.panel_dirty  // the panel's edits are applied from here (no separate search button)
      ? button("explore", `${ICON_MORE}바뀐 조건으로 보기`, 'class="c-btn primary" title="패널에서 바꾼 조건으로 새 옷을 보여 드려요"', !x.canFeedback() || Boolean(d.text))
      : button("explore", `${ICON_MORE}같은 방향으로 더 보기`, 'class="c-btn ghost" title="지금까지 이해한 것은 그대로 두고 새 옷을 보여 드려요"', !x.canFeedback() || Boolean(d.text));
  // Second choice: nothing checked -> a different direction; cards checked -> look-alikes without putting them in the tray.
  const other = count
    ? button("similar-go", `${ICON_MORE}담지 않고 비슷한 옷 보기`, 'class="c-btn ghost" title="체크한 옷은 후보함에 넣지 않고, 비슷한 옷으로 다시 골라 드려요"', !x.canFeedback() || Boolean(d.text))
    : button("all-bad-go", `${ICON_TURN}다른 방향으로 보기`, 'class="c-btn ghost" title="이번 옷들은 별로예요. 다른 스타일로 넓혀 볼게요"', !x.canFeedback());
  return `<div class="c-cards">${cards}</div>
    <div class="c-next" role="group" aria-label="이번 추천">${next}${other}</div>`;
  }
  const actions = count
    ? button("similar-go", "선택한 옷들과 비슷하게 더 보기", 'class="c-btn primary" title="채팅창에 선택한 옷들을 기준으로 새 후보를 찾아요. 후보함 저장은 상품별 버튼으로 선택해 주세요."', !x.canFeedback())
    : `${button("explore", `${(g.panel_dirty && !g.understanding) ? "바뀐 조건으로 보기" : "비슷하게 더 보기"} ${ARROW}`, 'class="c-link-btn"', !x.canFeedback() || Boolean(d.text))}
       ${button("all-bad-go", "다른 스타일 보기 ↺", 'class="c-link-btn"', !x.canFeedback())}`;
  return `<div class="c-cards">${cards}</div><div class="c-next c-next-light" role="group" aria-label="이번 추천">${actions}</div>`;
}

const HEART_OFF = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>';
const HEART_ON = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" fill="currentColor"/></svg>';

function factLine(x, facts) {
  return FACT_AXES.filter(a => facts?.[a]?.length).slice(0, 3).map(a => facts[a].map(v => x.valueLabel(a, v)).join("·")).join(" · ");
}

function compareCards(x, g, entry) {
  const { esc, button } = x;
  const live = liveSet(x, g, entry);
  return `<div class="c-compare">${entry.cards.map(card => `<article class="c-cmp">
      <div class="c-cmp-img">${card.image_url ? `<img src="${esc(card.image_url)}" alt="" loading="lazy">` : ""}</div>
      <strong>${esc(card.title)}</strong>
      ${g.condition === "B" ? "" : `<p class="c-cmp-facts"><span class="c-tag ok">확인된 속성</span>${esc(factLine(x, card.facts) || "확인된 속성이 아직 없어요")}</p>`}
      ${live ? `<div class="c-cmp-actions">${button("preview-final", "이걸로 결정", `data-card="${esc(card.candidate_id)}" class="c-btn primary"`, !x.canFeedback())}
        ${button("adjust", "빼기", `data-adjust="shortlist_remove" data-key="${esc(card.product_id)}" class="c-btn quiet"`, !x.canFeedback())}</div>` : ""}
    </article>`).join("")}</div>
    ${live ? `<div class="c-card-actions">${button("explore", "더 둘러볼게요", 'class="c-btn ghost"', !x.canFeedback())}</div>` : ""}`;
}

function askBubble(x, g, entry) {
  const { esc, button } = x;
  const live = !entry.answer && g.ask?.question_id === entry.question_id && x.isOpen();
  let q = live ? g.ask : entry.ask;
  if (!q) return "";
  if (x.app && q.mode !== "relative_adjust" && q.mode !== "reason_chips" && q.multi) q = { ...q, multi: false };  // one tap answers
  if (live) x.syncAsk(q.question_id);
  const off = !live || !x.canFeedback();
  const ans = entry.answer ?? {};
  const pick = x.askPick();
  const chosen = id => live ? pick.picks.includes(id) : (ans.option_ids ?? []).includes(id);
  const done = entry.answer ? `<span class="c-done-tag">${ans.choice === "closed" ? "지나간 질문" : "답했어요"}</span>` : "";
  const prompt = q.mode === "explain_images" && q.term
    ? `말씀하신 <em>‘${esc(q.term)}’</em>은 어느 쪽에 가까워요?${q.multi && !x.app ? " 여러 개 골라도 돼요." : ""}` : esc(x.app ? askLine(q.prompt) : q.prompt);
  if (q.mode === "propose_compare") {
    return lumi(`<div class="c-propose ${entry.answer ? "is-done" : ""}"><div><strong>${prompt}</strong><span>고르신 기준으로 나란히 보여 드려요.</span></div>
      <div class="c-propose-actions">${q.options.map((o, i) => button("answer-q", esc(o.label), `data-choice="options" data-option="${esc(o.id)}" class="c-btn ${i ? "outline" : "light"}" aria-pressed="${chosen(o.id)}"`, off)).join("")}</div>${done}</div>`, "LUMI 비교 제안");
  }
  let body = "";
  const actions = [];
  if (q.mode === "reason_chips" && q.strengths?.length) {
    body = `<ul class="c-reasons">${q.options.map(o => {
      const s = live ? (pick.picks.includes(o.id) ? pick.strengths[o.id] ?? "more" : null)
        : (ans.option_ids ?? []).includes(o.id) ? ans.strengths?.[o.id] ?? "more" : null;
      return `<li><span>${esc(o.label)}</span><span class="c-pair" role="group" aria-label="${esc(o.label)} 중요도">
        ${button("ask-chip", "꼭 있어야 해요", `data-option="${esc(o.id)}" data-strength="only" aria-pressed="${s === "only"}" class="c-chip"`, off)}
        ${button("ask-chip", "있으면 좋아요", `data-option="${esc(o.id)}" data-strength="more" aria-pressed="${s === "more"}" class="c-chip"`, off)}</span></li>`;
    }).join("")}</ul>`;
    actions.push(button("ask-submit", "확인", 'class="c-btn primary"', off || !pick.picks.length));
  } else if (q.mode === "relative_adjust") {
    const groups = {};
    for (const o of q.options) (groups[o.axis] ??= []).push(o);
    const axisName = { Fit: "핏", Tone: "톤", Length: "기장", Weight: "두께" };
    const bases = q.base_choices?.length >= 2 ? `<div class="c-bases"><span class="c-hint">어느 옷을 기준으로 할까요?</span><div>${q.base_choices.map(c =>
      button("set-base", c.image_url ? `<img src="${esc(c.image_url)}" alt="">` : "기준", `data-product="${esc(c.product_id)}" aria-pressed="${c.product_id === q.base?.product_id}" class="c-base-pick" aria-label="이 옷을 기준으로"`, off)).join("")}</div></div>` : "";
    body = `<div class="c-adjust">${q.base?.image_url ? `<figure class="c-base"><img src="${esc(q.base.image_url)}" alt="기준 상품"><figcaption>기준</figcaption></figure>` : ""}
      <div class="c-adjust-body">${bases}${Object.entries(groups).map(([axis, opts]) => `<div class="c-adjust-row"><span>${axisName[axis] ?? axis}</span>${opts.map(o =>
        q.multi  // one step per row, several rows at once, sent with 확인
          ? button("ask-pick", esc(o.label), `data-option="${esc(o.id)}" data-group="${esc(axis)}" aria-pressed="${chosen(o.id)}" class="c-chip"`, off)
          : button("answer-q", esc(o.label), `data-choice="options" data-option="${esc(o.id)}" aria-pressed="${chosen(o.id)}" class="c-chip"`, off)).join("")}</div>`).join("")}
      ${live ? '<p class="c-hint">줄마다 하나씩, 여러 줄을 함께 골라도 돼요. 입력창에 “이것보다 조금 더 짧게”처럼 적어도 돼요.</p>' : ""}</div></div>`;
    if (q.multi) actions.push(button("ask-submit", "확인", 'class="c-btn primary"', off || !pick.picks.length));
  } else if (q.options.some(o => o.image_url)) {
    const pair = q.layout === "pair";
    const multi = q.multi && !pair;
    body = `<div class="c-photos ${pair ? "pair" : ""} n${q.options.length}">${q.options.map(o => {
      const inner = `<span class="c-photo-img">${o.image_url ? `<img src="${esc(o.image_url)}" alt="" loading="lazy">` : ""}<span class="c-check" aria-hidden="true">✓</span></span><span class="c-photo-label">${esc(o.label)}</span>`;
      return multi ? button("ask-pick", inner, `data-option="${esc(o.id)}" aria-pressed="${chosen(o.id)}" class="c-photo"`, off)
        : button("answer-q", inner, `data-choice="options" data-option="${esc(o.id)}" aria-pressed="${chosen(o.id)}" class="c-photo"`, off);
    }).join("")}</div>`;
    if (multi) actions.push(button("ask-submit", "골랐어요", 'class="c-btn primary"', off || !pick.picks.length));
    if (pair) actions.push(button("ask-both", "둘 다 좋아요", 'class="c-btn ghost"', off));
  } else {
    body = `<div class="c-options">${q.options.map(o => button(q.multi ? "ask-pick" : "answer-q", esc(o.label),
      `${q.multi ? "" : 'data-choice="options"'} data-option="${esc(o.id)}" aria-pressed="${chosen(o.id)}" class="c-chip"`, off)).join("")}</div>`;
    if (q.multi) actions.push(button("ask-submit", "확인", 'class="c-btn primary"', off || !pick.picks.length));
  }
  const allow = q.allow ?? [];
  if (live && !x.app) actions.unshift(typeChip(x, q.question_id, off));
  if (x.app) {
    actions.push(button("answer-q", "건너뛰기", 'data-choice="skip" class="c-btn quiet"', off));
  } else {
  if (allow.includes("neither")) actions.push(button("answer-q", q.layout === "pair" ? "둘 다 아니에요" : "다 별로예요", 'data-choice="neither" class="c-btn quiet"', off));
  if (allow.includes("unsure") && q.mode !== "reason_chips") actions.push(button("answer-q", "모르겠어요", 'data-choice="unsure" class="c-btn quiet"', off));
  actions.push(button("answer-q", "건너뛰기", 'data-choice="skip" class="c-btn quiet"', off));
  for (const m of (q.switch_to ?? []).filter(m => SWITCH_LABEL[m])) actions.push(button("answer-q", SWITCH_LABEL[m] ?? m, `data-choice="switch" data-mode="${esc(m)}" class="c-btn quiet"`, off));
  }
  if (x.app) {  // part of LUMI's answer above: no second avatar, a slim strip under the cards
    return `<section class="c-row lumi c-ask-follow" aria-label="LUMI 질문"><span class="c-avatar c-avatar-ghost" aria-hidden="true"></span><div class="c-col"><div class="c-ask c-ask-slim ${live ? "is-live" : "is-done"}" data-mode="${esc(q.mode)}"><div class="c-ask-head"><p class="c-ask-q">${prompt}</p>${done}</div>${body}
      ${live ? `<div class="c-ask-actions">${actions.join("")}</div>` : ""}</div></div></section>`;
  }
  return lumi(`<div class="c-ask ${live ? "is-live" : "is-done"}" data-mode="${esc(q.mode)}"><div class="c-ask-head"><p class="c-ask-q">${prompt}</p>${done}</div>${body}
    ${live ? `${typeForm(x, q.question_id, off)}<div class="c-ask-actions c-ask-split"><div class="c-ask-aside">${actions.filter(a => !/c-btn primary/.test(a)).join("")}</div><div class="c-ask-main">${actions.filter(a => /c-btn primary/.test(a)).join("")}</div></div>` : ""}</div>`, "LUMI 질문");
}

// "직접 입력": every chip question can be answered in the user's own words, right in the card.
function typeChip(x, key, off) {
  const open = x.askTyping()?.key === key;
  return x.button("ask-type", `${PEN}직접 입력`, `data-key="${x.esc(key)}" aria-expanded="${open}" class="c-chip c-type"`, off);
}

function typeForm(x, key, off) {
  const t = x.askTyping();
  if (t?.key !== key) return "";
  return `<form data-form="ask-text" class="c-ask-text" aria-label="직접 입력"><label for="ask-text" class="visually-hidden">직접 입력</label>
    <input id="ask-text" type="text" maxlength="400" autocomplete="off" placeholder="생각나는 대로 적어 주세요" value="${x.esc(t.text)}" ${off ? "disabled" : ""}>
    <button type="submit" class="c-btn primary" ${off || !t.text.trim() ? "disabled" : ""}>보내기</button></form>`;
}

function liveBanners(x, g) {
  const { esc } = x;
  const out = [];
  if (g.question && !g.ask) out.push(lumi(`<p class="c-say">${esc(g.question)}</p>`));
  return out.join("");
}

function finalBubble(x, g) {
  const { esc, button } = x;
  const f = g.final;
  if (!f) return "";
  const price = f.price_krw ? `${Number(f.price_krw).toLocaleString("ko-KR")}원` : "";
  const facts = Object.entries(f.facts ?? {}).filter(([, v]) => v.length).slice(0, 5)
    .map(([, v]) => `<span class="c-chip-static">${esc(v.join("·"))}</span>`).join("");
  const last = f.title.charCodeAt(f.title.length - 1);
  const ro = last >= 0xac00 && last <= 0xd7a3 && (last - 0xac00) % 28 && (last - 0xac00) % 28 !== 8 ? "으로" : "로";
  return lumi(`<p class="c-say"><strong>${esc(f.title)}</strong>${ro} 결정하셨어요. 상품 정보예요.</p>
    <article class="c-final">${f.image_url ? `<img src="${esc(f.image_url)}" alt="">` : ""}
      <div class="c-final-body">${f.brand ? `<span class="c-final-brand">${esc(f.brand)}</span>` : ""}<strong>${esc(f.title)}</strong>
        ${price ? `<span class="c-final-price">${price}</span>` : ""}<div class="c-final-facts">${facts}</div>
        ${f.url ? `<a class="c-btn primary" href="${esc(f.url)}" target="_blank" rel="noopener noreferrer">29CM에서 보기</a>` : ""}
        <div class="c-card-actions">${button("explore", "계속 둘러보기", 'class="c-btn ghost"', !x.canFeedback())}${button("end", "마치기", 'class="c-btn ghost"')}</div></div>
    </article>`, "결정한 옷");
}

function thinking(x, force = false) {
  if (x.silentPanel && !force) return "";
  const op = x.state.operation;
  const waiting = force || (x.pending ? x.busy : (x.busy && !x.talkWaiting) || op === "running" || op === "interpretation_pending" || !x.state.graph);
  if (!waiting) return "";
  const label = x.pending || op !== "interpretation_pending" ? "말씀을 읽고 옷을 고르고 있어요" : "말씀을 정리하고 있어요";
  // Skeleton: the shape of the coming answer (a line of text and four cards) shimmers until it is filled in.
  return `<div class="c-row lumi c-thinking" role="status" aria-live="polite"><span class="c-avatar" aria-hidden="true">${STAR}</span>
    <div class="c-col c-skeleton" aria-hidden="true">${x.app ? `<span class="c-wait">${x.pending || op !== "interpretation_pending" ? "옷을 고르는 중" : "말씀을 정리하는 중"} ${elapsed(x)}</span>` : ""}<span class="c-sk-line w70"></span><span class="c-sk-line w45"></span>
      <div class="c-sk-cards"><span></span><span></span><span></span><span></span></div></div><span class="visually-hidden">${label}</span></div>`;
}

function composer(x, g) {
  const { esc } = x;
  const d = x.draft();
  const ask = g.ask;
  const hint = d.productReferences?.length ? `선택한 ${d.productReferences.length}벌에 대해 말씀해 주세요. 예: 좀 더 캐주얼하게`
    : ask && IMAGE_MODES.includes(ask.mode) ? "사진 대신 말로 답해도 돼요" : ask?.mode === "relative_adjust" ? "이것보다 어떻게 바꿀까요?" : x.app ? "LUMI에게 메시지 보내기" : "편하게 말씀해 주세요. 예: 소매가 너무 길지 않았으면 해요";
  return `<form data-form="feedback" id="feedback-form" class="c-composer" aria-label="메시지 보내기">
    ${(d.productReferences??[]).length?`<div class="c-reference-bar" aria-label="선택한 상품으로 요청"><span class="c-reference-label" role="status">대화 대상 <strong>${d.productReferences.length}벌</strong></span>${d.productReferences.map(id=>{
      const card=[...x.state.cards,...(g.shortlist??[]),...(g.chat??[]).flatMap(e=>e.cards??[])].find(c=>c.product_id===id);
      return card?`<span class="c-reference-item">${card.image_url?`<img src="${esc(card.image_url)}" alt="${esc(card.title)}">`:''}${x.button('object-remove','×',`data-product="${esc(id)}" aria-label="${esc(card.title)} 기준에서 제외"`,!x.canFeedback())}</span>`:'';
    }).join('')}</div>`:''}
    ${(d.references ?? []).length ? `<div class="c-reference-bar" aria-label="요청 기준 상품"><span>이 옷들을 기준으로 요청해요</span>${d.references.map(id => {
      const card = x.state.cards.find(c => c.candidate_id === id);
      return card ? `<span class="c-reference-item">${card.image_url ? `<img src="${esc(card.image_url)}" alt="${esc(card.title)}">` : ""}${x.button("reference-remove", "×", `data-card="${esc(id)}" aria-label="${esc(card.title)} 기준에서 제외"`, !x.canFeedback())}</span>` : "";
    }).join("")}</div>` : ""}
    <label for="free-text" class="visually-hidden">메시지</label>
    <textarea id="free-text" rows="1" maxlength="4000" placeholder="${esc(hint)}" ${x.canFeedback() || x.silentPanel || (x.app && x.isOpen()) ? "" : "disabled"}>${esc(d.text)}</textarea>
    <button type="submit" class="c-send" data-submit="grid" aria-label="보내기" ${x.canSubmit(d) ? "" : "disabled"}>${SEND_ICON}</button></form>`;
}

function understood(x, g) {
  const { esc, button } = x;
  const off = !x.canFeedback();
  // 꼭 / 좋아하는 것 are drop zones: drag a pill (or tap it) to move it between them; "맞는지 확인" is grouped by
  // attribute and opens one attribute at a time. Edits wait for [바뀐 조건으로 보기] under the cards (chat engine holds them).
  const pill = ({ cls, axis, value, drag, main, removeAttrs, source }) => {
    const word = (axis ?? "").split(" ").pop();
    const showAxis = axis && !(word && value.includes(word));  // "여유 핏" already names the axis
    const text = `${showAxis ? `<span class="c-p-axis">${axis}</span>` : ""}${value}`;
    const dragAttrs = drag && !off ? ` draggable="true" data-drag="${drag.kind}" data-key="${esc(drag.key)}" data-from="${drag.from}"` : "";
    return `<li class="c-p ${cls}" title="${esc(source)}"${dragAttrs}>${main ? main(text) : `<span class="c-p-text">${text}</span>`}${removeAttrs ? button("adjust", "×", `${removeAttrs} class="c-p-x"`, off) : ""}</li>`;
  };
  const must = [], liked = [];
  for (const s of g.said ?? []) {
    const value = `${esc(s.values_ko.join("·"))}${s.polarity === "avoid" ? " 빼기" : ""}`;
    const from = s.hard ? "must" : "liked";
    const movable = !s.fixed;
    const main = movable ? text => button("adjust", text, `data-adjust="${s.hard ? "said_soft" : "said_hard"}" data-key="${esc(s.key)}" class="c-p-text" title="${s.hard ? "누르면 좋아하는 것으로" : "누르면 꼭 지킬게요"}"`, off) : null;
    (s.hard ? must : liked).push(pill({ cls: s.hard ? `fixed${s.polarity === "avoid" ? " avoid" : ""}` : `confirmed${s.polarity === "avoid" ? " avoid" : ""}`,
      axis: esc(s.label_ko), value, main, drag: movable ? { kind: "said", key: s.key, from } : null,
      removeAttrs: `data-adjust="said_remove" data-key="${esc(s.key)}" aria-label="${esc(s.label_ko)} ${value} 풀기"`, source: "말씀하신 것" }));
  }
  for (const v of g.visual_conditions ?? []) {
    must.push(pill({ cls: "fixed", axis: "", value: `${esc(v.target)} ${v.direction === "absent" ? "없음" : "있음"}`,
      removeAttrs: `data-adjust="visual_remove" data-key="${esc(v.id)}" aria-label="${esc(v.target)} 조건 풀기"`, source: v.status === "checked" ? "말씀하신 것 · 사진으로 확인해 반영해요" : "말씀하신 것 · 사진 확인 전" }));
  }
  const named = new Set((g.said ?? []).filter(s => s.polarity === "prefer").flatMap(s => s.values_ko.map(v => `${s.label_ko}|${v}`)));
  const rising = [];
  for (const c of g.chips ?? []) {
    if (named.has(`${c.label_ko}|${c.value_label_ko ?? c.value}`)) continue;
    const value = esc(c.value_label_ko ?? c.value);
    const main = text => button("adjust", text, `data-adjust="${c.pinned ? "unpin" : "pin"}" data-key="${esc(c.key)}" aria-pressed="${c.pinned}" class="c-p-text" title="${c.pinned ? "누르면 좋아하는 것으로" : "누르면 꼭 지킬게요"}"`, off);
    const item = pill({ cls: c.pinned ? "fixed" : c.confirmed ? "confirmed" : "rising", axis: esc(c.label_ko), value, main,
      drag: { kind: "chip", key: c.key, from: c.pinned ? "must" : "liked" },
      removeAttrs: `data-adjust="remove" data-key="${esc(c.key)}" aria-label="${esc(c.label_ko)} ${value} 빼기"`,
      source: c.pinned ? "꼭" : c.confirmed ? "확인함" : c.evidence ? `고른 ${c.evidence.of}벌 중 ${c.evidence.with}벌` : "고른 사진" });
    (c.pinned ? must : c.confirmed ? liked : rising).push(item);
  }
  liked.push(...rising.slice(-4));  // only the latest values that rose from picks
  // Guesses grouped by attribute: one tab per attribute, the open one lists its values.
  const chipKeys = new Set((g.chips ?? []).map(c => c.key));
  const axes = new Map();
  for (const h of g.hypotheses ?? []) {
    const entry = axes.get(h.feature) ?? { label: h.label_ko, reasons: new Set(), items: new Map() };
    if (h.reason) entry.reasons.add(h.reason);
    for (const item of h.items ?? []) if (!chipKeys.has(item.key)) entry.items.set(item.key, item);
    axes.set(h.feature, entry);
  }
  const open = [...axes.entries()].filter(([, e]) => e.items.size);
  const current = open.find(([f]) => f === x.hypAxis()) ?? null;
  const guess = open.length ? `<div class="c-pg"><h3>맞는지 확인 <span class="c-pg-hint">속성을 눌러 보세요</span></h3>
    <div class="c-axes" role="group" aria-label="추정한 속성">${open.map(([f, e]) => button("hyp-axis", `${esc(e.label)}<span class="c-axis-n">${e.items.size}</span>`,
      `data-feature="${esc(f)}" aria-expanded="${current?.[0] === f}" class="c-axis-tab"`, false)).join("")}</div>
    ${current ? `<div class="c-axis-open">${[...current[1].reasons].slice(0, 1).map(r => `<p class="c-axis-why">${esc(r)}</p>`).join("")}
      <ul class="c-ps">${[...current[1].items.values()].map(item => pill({ cls: "hyp", axis: "", value: esc(item.value_label_ko),
        main: text => button("adjust", `${text}<span class="c-q" aria-hidden="true">맞아요</span>`, `data-adjust="confirm" data-key="${esc(item.key)}" class="c-p-text" title="맞으면 눌러 주세요"`, off),
        drag: { kind: "hyp", key: item.key, from: "guess" },
        removeAttrs: `data-adjust="hyp_drop" data-key="${esc(item.key)}" aria-label="${esc(item.value_label_ko)} 아니에요"`, source: "눌러서 확인하거나 위로 끌어 옮기세요" })).join("")}</ul></div>` : ""}</div>` : "";
  const zone = (id, title, items, empty) => `<div class="c-pg c-zone" data-drop="${id}"><h3>${title}</h3>
    ${items.length ? `<ul class="c-ps">${items.join("")}</ul>` : `<p class="c-zone-empty">${empty}</p>`}</div>`;
  const situation = (g.situations ?? []).map(s => esc(s.raw || s.value)).join(" · ");
  const dirty = Boolean(g.panel_dirty);
  const cardsShown = !g.ask && (g.chat ?? []).some(e => e.kind === "cards" && e.cards?.length && liveSet(x, g, e));
  return `<section class="c-panel c-panel-u" aria-labelledby="c-understood"><h2 id="c-understood">지금까지 이해한 것</h2>
    ${situation ? `<p class="c-situ"><span>상황</span>${situation}</p>` : ""}
    ${zone("must", "꼭", must, "여기로 끌어 오면 꼭 지킬게요")}
    ${zone("liked", "좋아하는 것", liked, "고른 옷에서 알게 된 취향이 쌓여요")}
    ${vibeBlock(x, g)}
    ${guess}
    ${dirty ? (cardsShown
      ? '<p class="c-dirty" role="status">조건이 바뀌었어요. 카드 아래 [바뀐 조건으로 보기]를 누르면 반영돼요.</p>'
      // no cards on screen (nothing matched, or a question is open): the panel keeps its own button
      : `<div class="c-research"><p class="c-dirty" role="status">조건이 바뀌었어요</p>${button("explore", "바뀐 조건으로 보기", 'class="c-btn primary c-wide"', off)}</div>`) : ""}</section>`;
}

// Proposed ADR 0027 (vibe layer): the feeling the user said and the one learned from picked photos. Words are a
// hint, the photos are the meaning; a said feeling starts the search and gives way to the photos as they are picked.
export const INTENT_PLACEMENTS = [
  {key:'required_prefer',label:'원하는 것',level:'꼭 지킬 조건'},
  {key:'required_avoid',label:'피하고 싶은 것',level:'꼭 지킬 조건'},
  {key:'optional_prefer',label:'원하는 것',level:'가능하면 반영'},
  {key:'optional_avoid',label:'피하고 싶은 것',level:'가능하면 반영'},
];
export function intentPlacement(item) {
  if(!item.required && !item.panel_placed && item.group!=='stated')return null;
  return `${item.required?'required':'optional'}_${item.polarity==='avoid'?'avoid':'prefer'}`;
}

function understandingPanel(x, g) {
  const {esc, button} = x;
  const panel = g.understanding;
  const off = !x.canFeedback();
  const keyword = item => (item.chip_label || item.label).replace(/^피하기:\s*/, '');
  const order = panel.feature_order ?? [];
  const rank = f => { const i = order.indexOf(f); return i < 0 ? order.length : i; };
  const items = panel.items.filter(item => item.feature !== 'Other');
  const guesses = items.filter(item => item.group === 'guess' && !item.panel_placed
    && (panel.suggested_keys ?? []).includes(item.key)).slice(0, 1);
  const stated = items.filter(item => item.group !== 'guess' || item.panel_placed);
  const editor = item => {
    if (x.panelEditor !== item.key) return '';
    const choices = item.choices ?? [];
    const current = x.panelEditValue ?? (choices.length ? item.values[0] : keyword(item));
    return `<form data-form="panel-edit" data-panel-key="${esc(item.key)}" class="c-intent-form c-inline-edit">
      <label for="panel-value">${esc(keyword(item))} 수정</label>
      ${choices.length ? `<select id="panel-value" name="value" ${off ? 'disabled' : ''}>${choices.map(o =>
        `<option value="${esc(o.value)}" ${current === o.value ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`
        : `<input id="panel-value" name="value" maxlength="400" value="${esc(current)}" required ${off ? 'disabled' : ''}>`}
      <div class="c-inline-actions"><button type="submit" class="c-btn light" ${off ? 'disabled' : ''}>저장</button>
        ${button('panel-editor', '취소', `data-panel-key="${esc(item.key)}" class="c-btn quiet"`, off)}</div></form>`;
  };
  const value = (item, guess) => {
    const word = keyword(item), editing = x.panelEditor === item.key;
    const toggle = button('tile-must', '<i aria-hidden="true"></i>',
      `data-keys="${esc(item.key)}" data-avoid="${item.polarity === 'avoid'}" role="switch" aria-checked="${Boolean(item.required)}"
       class="c-toggle" aria-label="${esc(word)} 꼭 지키기"`, off);
    return `<div class="c-condition ${x.freshKeys?.has(item.key) ? 'is-new' : ''}" data-intent-key="${esc(item.key)}">
      <div class="c-condition-row"><span class="c-val ${item.required ? 'is-must' : ''}" title="${esc(item.label)}">${esc(word)}</span>
        <span class="c-condition-actions">${toggle}
          ${button('panel-editor', PEN, `data-panel-key="${esc(item.key)}" class="c-condition-icon" aria-label="${esc(word)} 수정" aria-expanded="${editing}" title="직접 수정"`, off)}
          ${button('panel-command', '×', `data-panel-key="${esc(item.key)}" data-panel-op="remove" class="c-condition-icon" aria-label="${esc(word)} 삭제" title="삭제"`, off)}
        </span></div>
      ${guess ? `<div class="c-condition-note">${button('guess-yes', '맞아요',
        `data-panel-key="${esc(item.key)}" data-confirm="${Boolean(item.can_confirm)}" data-yes="${item.polarity === 'avoid' ? 'optional_avoid' : 'optional_prefer'}" class="c-guess-confirm"`, off)}</div>`
        : ''}
      ${editor(item)}</div>`;
  };
  const tiles = (items, avoid = false, guess = false) => {
    const features = new Map();
    for (const item of items) {
      const f = item.feature ?? 'Other';
      if (!features.has(f)) features.set(f, {label: item.feature_label ?? f, items: []});
      features.get(f).items.push(item);
    }
    return [...features.entries()].sort((a, b) => rank(a[0]) - rank(b[0])).map(([f, row]) =>
      `<div class="c-ftile ${avoid ? 'is-avoid' : ''} ${guess ? 'is-guess' : ''}" data-feature="${esc(f)}">
        <span class="c-ftile-h">${esc(row.label)}${row.items.some(item => item.verification_pending) ? '<span class="c-feature-status">상품 확인 필요</span>' : ''}</span>
        <div class="c-feature-values">${row.items.map(item => value(item, guess)).join('')}</div></div>`).join('');
  };
  const section = (kind, title, items, empty, guess = false) => `<section class="c-preference-group ${items.length ? '' : 'is-empty'}" data-preference="${kind}" aria-label="${title}">
    <h3>${title}${items.length ? '<span class="c-must-head" aria-hidden="true">꼭</span>' : ''}</h3>${items.length ? `<div class="c-ftiles">${tiles(items, kind === 'avoid', guess)}</div>` : `<span class="c-empty-note">${empty}</span>`}</section>`;
  const pending = Boolean(panel.search_pending);
  return `<section class="c-panel c-panel-u c-understanding" aria-busy="${Boolean(x.silentPanel && off)}" aria-labelledby="c-understanding-title">
    <h2 id="c-understanding-title" class="visually-hidden">지금까지 이해한 것</h2>
    <div id="c-understanding-content">
      ${(() => { const who = { women: '여성', men: '남성' }[g.gender]; const what = x.garmentLabel(g.garment ?? x.state.request?.targets?.[0]?.garment_type ?? '');
        return who || what ? `<p class="c-scope-line">${esc([who, what].filter(Boolean).join(' · '))}</p>` : ''; })()}
      ${x.app && x.state.operation === "running" ? '<p class="c-panel-reading" role="status">방금 하신 말을 읽고 있어요. 곧 여기에 더해져요.</p>' : ""}
      ${section('prefer', '원하는 것', stated.filter(item => item.polarity !== 'avoid'), '원하는 취향을 알려 주세요.')}
      ${section('avoid', '피하고 싶은 것', stated.filter(item => item.polarity === 'avoid'), '아직 없어요')}
      ${guesses.length ? section('guess', '확인할 취향', guesses, '', true) : ''}
    </div>
    <div class="c-panel-search ${pending ? 'is-pending' : ''}">${pending ? '<p role="status">바꾼 조건으로 다시 찾아볼까요?</p>' : ''}
      ${button('panel-search', '이 조건으로 다시 찾기', `class="c-btn ${pending ? 'primary' : 'ghost'} c-wide"`, off)}</div>
  </section>`;
}

function vibeBlock(x, g) {
  const v = g.vibe;
  if (!v) return "";
  const { esc, button } = x;
  const off = !x.canFeedback();
  const pct = v.text_share == null ? null : Math.round(v.text_share * 100);
  const said = (v.texts ?? []).map(t => `<li class="c-p vibe-said" title="${esc(t.en)}"><span class="c-p-text">“${esc(t.quote)}”</span>${button("adjust", "×", `data-adjust="vibe_text_off" data-key="${esc(t.id)}" class="c-p-x" aria-label="말한 느낌 ${esc(t.quote)} 빼기"`, off)}</li>`).join("");
  const words = (v.words ?? []).map(w => `<li class="c-p vibe" title="고른 사진들이 기대는 느낌"><span class="c-p-text">${esc(w.ko)}</span></li>`).join("");
  const thumbs = (v.examples ?? []).map(e => `<span class="c-vibe-thumb"><img src="${esc(e.image_url)}" alt="${esc(e.title)}"></span>`).join("");
  const share = pct == null ? "" : `<div class="c-vibe-share" role="img" aria-label="말한 느낌 ${pct}%, 고른 사진 ${100 - pct}%">
      <span class="c-vibe-bar"><span style="width:${pct}%"></span></span><span class="c-vibe-share-txt">말 ${pct}% · 사진 ${100 - pct}%</span></div>`;
  const hint = v.picks ? `고른 사진 ${v.picks}장에서 배우는 중` : said ? "말씀하신 느낌으로 시작해요" : "사진에서 배워요";
  const photo = !v.picks
    ? `<p class="c-zone-empty">${said ? "옷을 담을수록 말보다 고른 사진을 따라가요" : "마음에 드는 옷을 담으면, 말로 하기 어려운 느낌도 사진에서 배워요"}</p>`
    : `${words ? `<ul class="c-ps">${words}</ul>` : '<p class="c-zone-empty">조금 더 고르면 느낌을 말로 짚어 볼게요</p>'}${thumbs ? `<div class="c-vibe-ex" role="group" aria-label="이 느낌에 가장 가까운 고른 옷">${thumbs}</div>` : ""}`;
  return `<div class="c-pg c-vibe"><h3>느낌 <span class="c-pg-hint">${hint}</span></h3>
    ${said ? `<ul class="c-ps" aria-label="말한 느낌">${said}</ul>` : ""}${share}${photo}
    ${v.picks || said ? button("adjust", "느낌 지우기", 'data-adjust="vibe_reset" class="c-vibe-reset" title="말한 느낌과 넘긴 옷에서 배운 것을 지워요. 후보함은 그대로예요"', off) : ""}</div>`;
}

const TRAY_RECENT = 4;

function tray(x, g) {
  const { esc, button } = x;
  const items = g.shortlist ?? [];
  // Latest picks first; older ones fold away so the tray stays a short list of real candidates.
  const recent = items.slice().reverse();
  const shown = x.app || x.trayAll() ? recent : recent.slice(0, TRAY_RECENT);  // the app scrolls the whole list
  const more = !x.app && recent.length > TRAY_RECENT
    ? button("tray-more", x.trayAll() ? "최근 것만 보기" : `이전에 담은 ${recent.length - TRAY_RECENT}벌 더 보기`, `class="c-tray-more" aria-expanded="${x.trayAll()}"`, false) : "";
  return `<section class="c-panel" aria-labelledby="c-tray"><div class="c-panel-head"><h2 id="c-tray">후보함</h2><span>${items.length}벌</span></div>
    ${items.length ? `<ul class="c-tray">${shown.map(item => {
      const selected = (x.draft().productReferences ?? []).includes(item.product_id);
      return `<li>${button(researchUi(g) ? "object-reference" : "tray-open", `<span class="c-thumb">${item.image_url ? `<img src="${esc(item.image_url)}" alt="">` : ""}${researchUi(g) ? '<span class="c-check" aria-hidden="true">✓</span>' : ''}</span>
      <span class="c-tray-title">${esc(cleanTitle(item.title))}</span>`, `data-product="${esc(item.product_id)}" data-reference-source="shortlist" class="c-tray-open" ${researchUi(g) ? `aria-pressed="${selected}" aria-label="${esc(item.title)} 대화 대상 ${selected ? '선택 해제' : '선택'}"` : `aria-label="${esc(item.title)} 자세히 보기"`}`, researchUi(g) && !x.canFeedback())}${!researchUi(g) ? button("tray-decide", "결정", `data-product="${esc(item.product_id)}" class="c-tray-decide" aria-label="${esc(item.title)}로 결정"`, !x.canFeedback()) : ""}${button("adjust", "×", `data-adjust="shortlist_remove" data-key="${esc(item.product_id)}" class="c-u-x" aria-label="${esc(item.title)} 후보함에서 빼기"`, !x.canFeedback())}</li>`;
    }).join("")}</ul>`
      : '<p class="c-hint">상품의 ‘후보함에 담기’를 누르면 여기에 모여요.</p>'}${more}
    ${researchUi(g) && items.length ? '<p class="c-hint">사진을 누르면 채팅 대상으로 선택돼요.</p>' : ''}
    ${researchUi(g) ? button("tray-view", "후보함 보기", 'class="c-btn primary c-wide"', false) : button("adjust", "후보 비교하기", 'data-adjust="shortlist_compare" class="c-btn primary c-wide"', !x.canFeedback() || items.length < 2)}</section>`;
}
