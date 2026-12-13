/** A2's local transport. E's screen/fixture files remain independently usable. */
import { mountConsumer } from './consumer.js';

const USER_KEY = 'lumi-user';

/** user: the visitor's name when the server runs one conversation store per name (data-multi-user="on"). */
export function createHttpAdapter(user = null) {
  const who = user ? { 'X-Lumi-User': encodeURIComponent(user) } : {};
  async function read(response) {
    const result = await response.json();
    if (!response.ok && !result.state) throw new Error(result.error?.code ?? 'provider_unavailable');
    return result;
  }
  return {
    async state(requestId = null) {
      const query = requestId ? `?request_id=${encodeURIComponent(requestId)}` : '';
      return read(await fetch(`/api/state${query}`, { cache: 'no-store', credentials: 'same-origin', headers: who }));
    },
    async talk(body) {  // final LUMI free talk (LUMI_APP=on)
      const response = await fetch('/api/talk', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', ...who }, body: JSON.stringify(body) });
      if (!response.ok) throw new Error('talk_failed');
      return response.json();
    },
    async command(command) {
      return read(await fetch('/api/command', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', ...who }, body: JSON.stringify(command) }));
    },
  };
}

const root = typeof document === 'undefined' ? null : document.querySelector('#consumer-app[data-adapter="http"]');
// A visit or a reload opens on the start screen (the final app); the study keeps resuming its open request.
function storedUser() {
  try { return localStorage.getItem(USER_KEY) || ''; } catch { return ''; }
}

function start(user) {
  if (user) {
    const tag = document.createElement('div');
    tag.className = 'user-tag';
    const label = document.createElement('span');
    label.textContent = `${user}님`;
    const change = document.createElement('button');
    change.type = 'button';
    change.textContent = '이름 바꾸기';
    change.addEventListener('click', () => {
      try { localStorage.removeItem(USER_KEY); } catch { /* private mode: the name only lives in this page */ }
      location.reload();
    });
    tag.append(label, change);
    document.body.append(tag);
  }
  mountConsumer(root, createHttpAdapter(user || null), { openHome: true });
}

// One conversation store per visitor name: ask the name once, then remember it in this browser.
function askName() {
  root.innerHTML = `
    <form class="name-gate" novalidate>
      <img class="name-gate-logo" src="/brand/lumi-logo.png" alt="LUMI">
      <label for="name-gate-input">이름을 알려 주세요</label>
      <p class="name-gate-note">같은 이름으로 다시 들어오면 이전 대화를 이어서 볼 수 있어요.</p>
      <input id="name-gate-input" name="name" maxlength="20" autocomplete="nickname" required>
      <p class="name-gate-error" role="alert" hidden>1~20자로 입력해 주세요.</p>
      <button type="submit">시작하기</button>
    </form>`;
  const form = root.querySelector('.name-gate');
  const input = form.querySelector('input');
  input.focus();
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const name = input.value.trim().split(/\s+/).join(' ');
    if (!name || name.length > 20) { form.querySelector('.name-gate-error').hidden = false; return; }
    try { localStorage.setItem(USER_KEY, name); } catch { /* still usable for this page */ }
    start(name);
  });
}

if (root) {
  if (root.dataset.multiUser === 'on') {
    const user = storedUser();
    if (user) start(user); else askName();
  } else {
    start(null);
  }
}
