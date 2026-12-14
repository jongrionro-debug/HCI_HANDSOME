// Image-only LUMI character. All cues come from existing UI events; no model or network decisions.
const NEUTRAL = '/brand/lumi-character-neutral.png';
const SMILE = '/brand/lumi-character-smile.png';
// A small copy of the same neutral PNG remains available when either image request fails.
const FALLBACK = 'data:image/png;base64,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';
const HAPPY = new Set(['welcome', 'recommend', 'saved', 'finish']);
const DURATION = 1500;

export function createCharacter(root) {
  let context = null, baseline = null, reaction = null, timer = null, greeted = false;
  let serial = 0;
  const failed = new Set();
  const visible = new WeakMap();
  const observer = typeof IntersectionObserver === 'undefined' ? null : new IntersectionObserver(entries => {
    for (const entry of entries) visible.set(entry.target, entry.isIntersecting);
    pause();
  });
  const markup = hero => `<span class="c-character${hero ? ' c-character-hero' : ''}" data-state="idle" aria-hidden="true">
    <img class="c-character-fallback" src="${FALLBACK}" alt="" width="96" height="88">
    ${failed.has(NEUTRAL) ? '' : `<img class="c-character-neutral" src="${NEUTRAL}" alt="" width="512" height="468" decoding="async">`}
    ${failed.has(SMILE) || failed.has(NEUTRAL) ? '' : `<img class="c-character-smile" src="${SMILE}" alt="" width="512" height="468" decoding="async">`}</span>`;

  function pause() {
    for (const el of root.querySelectorAll('.c-character')) {
      el.dataset.paused = String(document.hidden || visible.get(el) === false);
    }
  }
  function clearReaction() { clearTimeout(timer); timer = null; reaction = null; }
  function react(mode, followup = null) {
    clearReaction();
    reaction = { mode, started: performance.now(), id: ++serial };
    timer = setTimeout(() => {
      reaction = null; timer = null;
      if (followup && !context?.working && !context?.error) react(followup);
      paint();
    }, DURATION);
  }
  function paint() {
    if (!context?.enabled) return;
    const all = [...root.querySelectorAll('.c-character')];
    for (const el of all) {
      el.dataset.state = 'idle'; el.classList.remove('is-current', 'is-smile');
      el.style.removeProperty('--c-character-delay');
    }
    const hero = root.querySelector('.c-character-hero');
    const processing = [...root.querySelectorAll('.c-thinking .c-character, .c-writing')]
      .map(el => el.matches('.c-character') ? el : el.closest('.c-row')?.querySelector('.c-character')).filter(Boolean).at(-1);
    const current = hero ?? (context.working ? processing : null) ?? all.at(-1);
    if (!current) return;
    const error = context.error || failed.has(NEUTRAL);
    const active = !error && (!reaction || performance.now() - reaction.started < DURATION) ? reaction : null;
    const mode = error ? 'idle' : context.working ? 'thinking' : active?.mode ?? 'idle';
    current.dataset.state = mode;
    current.classList.toggle('is-current', !error);
    current.classList.toggle('is-smile', HAPPY.has(mode) && !failed.has(SMILE));
    if (active && !context.working) {
      current.dataset.reaction = String(active.id);
      // The page uses innerHTML on redraw: keep elapsed time instead of replaying an entrance.
      current.style.setProperty('--c-character-delay', `-${Math.min(DURATION, performance.now() - active.started)}ms`);
    }
    pause();
  }
  function imageError(event) {
    const img = event.target;
    if (!img.matches?.('.c-character-neutral, .c-character-smile')) return;
    failed.add(img.getAttribute('src'));
    for (const el of root.querySelectorAll('.c-character img')) {
      if (failed.has(el.getAttribute('src'))) el.remove();
    }
    if (failed.has(NEUTRAL)) {
      clearReaction();
      root.querySelectorAll('.c-character-smile').forEach(el => el.remove());
    }
    paint();
  }
  function imageLoaded(event) {
    const img = event.target;
    if (img.matches?.('.c-character-neutral, .c-character-smile') && img.naturalWidth) img.dataset.loaded = 'true';
  }
  root.addEventListener('error', imageError, true);
  root.addEventListener('load', imageLoaded, true);
  document.addEventListener('visibilitychange', pause);

  return {
    // Called only after an acknowledged successful save, never on optimistic/queued edits.
    saved() { if (context?.enabled) react('saved'); },
    sync(next) {
      if (next.working && !context?.working) clearReaction();
      context = next;
      observer?.disconnect();
      if (!next.enabled) { clearReaction(); baseline = null; return; }
      const home = root.querySelector('.c-home');
      if (home) {
        home.classList.add('c-with-character');
        home.querySelector('.c-home-brand')?.insertAdjacentHTML('afterbegin', markup(true));  // beside the logo, one row
      }
      const wrap = root.querySelector('.c-wrap-page');
      if (wrap) wrap.insertAdjacentHTML('afterbegin', markup(false).replace('c-character"', 'c-character c-character-finish"'));
      for (const avatar of root.querySelectorAll('.c-avatar:not(.c-avatar-ghost)')) {
        avatar.classList.add('c-avatar-character'); avatar.innerHTML = markup(false);
      }
      for (const el of root.querySelectorAll('.c-character')) observer?.observe(el);
      for (const img of root.querySelectorAll('.c-character img')) {
        if (img.complete) { if (img.naturalWidth) imageLoaded({ target: img }); else imageError({ target: img }); }
      }
      const g = next.graph;
      const cards = (g?.chat ?? []).filter(e => e.cards?.length && !e.empty).at(-1);
      const snapshot = {
        cards: cards ? `${next.request}:${cards.id}:${cards.set_id ?? ''}` : '',
        question: g?.ask?.question_id ?? (next.preAsk ? `pre:${next.preCount}` : ''),
        final: g?.final?.product_id ?? '',
        closed: next.closed ? next.request : '',
      };
      if (!baseline) baseline = snapshot;  // loading an existing conversation does not replay its history
      if (next.error) { clearReaction(); baseline = snapshot; }
      else if (home && !greeted) { greeted = true; react('welcome'); }
      else if (!next.working && !next.saving) {
        if ((snapshot.final && snapshot.final !== baseline.final) || (snapshot.closed && snapshot.closed !== baseline.closed)) react('finish');
        else if (snapshot.cards && snapshot.cards !== baseline.cards) react('recommend', snapshot.question && snapshot.question !== baseline.question ? 'question' : null);
        else if (snapshot.question && snapshot.question !== baseline.question) react('question');
        baseline = snapshot;
      }
      paint();
    },
    destroy() {
      clearReaction(); observer?.disconnect();
      root.removeEventListener('error', imageError, true);
      root.removeEventListener('load', imageLoaded, true);
      document.removeEventListener('visibilitychange', pause);
    },
  };
}
