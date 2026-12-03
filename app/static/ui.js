import { opsPage } from './ops.js';

export const main = document.querySelector('#main');
const dialog = document.querySelector('#auth');
const EXAMPLES = [
  ['Что входит в программу?', 'Что входит в программу?'],
  ['Что у меня в договоре?', 'Что у меня в договоре есть?'],
  ['Мне положены консультации?', 'Проверь, есть ли у меня индивидуальные консультации по договору и дополнению.'],
];
const SEND_ICON = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20V4m-6 6 6-6 6 6"/></svg>';
const MORE_ICON = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/></svg>';
const CHAT_ICON = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-7l-5 4v-4H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/><path d="M8 9h8M8 12h5"/></svg>';
const ROLE = { user: 'Вы', router: 'Помощник', profile: 'Помощник по договору', public: 'Общий консультант', contract: 'Специалист по договору', draft: 'Помощник по обращению' };
const surface = location.pathname === '/adminvk' ? 'adminvk' : location.pathname === '/dev' ? 'dev' : 'client';
const expectedRole = { client: 'student', adminvk: 'admin', dev: 'dev' }[surface];
let session, active, chat, renderedChat, chats = [], programs = [];
let busy = false, taskOpen = matchMedia('(min-width: 821px)').matches;
let noticeTimer;

export function esc(value = '') {
  return String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
}
export async function api(path, method = 'GET', body) {
  const res = await fetch('/api' + path, {
    method, headers: { 'Content-Type': 'application/json', 'X-Lesson-Client': '1' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const value = await res.json();
  if (!res.ok) throw Error(typeof value.detail === 'string' ? value.detail : 'Не удалось обработать запрос.');
  return value;
}
export function notify(message, error = false) {
  const n = document.querySelector('#notice');
  clearTimeout(noticeTimer);
  n.hidden = false;
  n.classList.toggle('error', error);
  n.textContent = message;
  noticeTimer = setTimeout(() => { n.hidden = true; }, 6000);
}
export function handle(fn) {
  return async event => {
    event?.preventDefault();
    try { await fn(event); } catch (error) { notify(error.message, true); }
  };
}
export function field(title, markup) {
  return '<label class="field"><span>' + esc(title) + '</span>' + markup + '</label>';
}
export const eye = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.6"/></svg>';
export function codedInput(name, {saved = false, clear = 'Очистить поле', required = false, min = 1} = {}) {
  return '<div class="secret-row' + (saved ? ' saved' : '') + '"><input type="password" name="' + esc(name)
    + '" minlength="' + min + '" maxlength="500" autocomplete="off" spellcheck="false"'
    + (required ? ' required' : '') + (saved ? ' placeholder="••••••••"' : '') + '>'
    + '<button type="button" class="icon quiet" data-eye aria-label="Показать ввод" aria-pressed="false" title="Показать ввод">' + eye + '</button>'
    + '<button type="button" class="icon quiet" data-clear aria-label="' + esc(clear) + '" title="' + esc(clear) + '">×</button></div>';
}
export function bindCodes(root, afterClear) {
  root.querySelectorAll('.secret-row').forEach(row => {
    const input = row.querySelector('input');
    row.querySelector('[data-eye]').onclick = event => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      event.currentTarget.setAttribute('aria-pressed', String(show));
      event.currentTarget.setAttribute('aria-label', show ? 'Скрыть ввод' : 'Показать ввод');
      event.currentTarget.title = show ? 'Скрыть ввод' : 'Показать ввод';
    };
    row.querySelector('[data-clear]').onclick = handle(async () => {
      if (input.value) {
        input.value = '';
        input.focus();
      } else if (afterClear) {
        await afterClear();
      }
    });
  });
}
function docHref(ref) {
  return '/document/' + encodeURIComponent(ref.source_id) + '/' + ref.version
    + (ref.clause_id ? '#p-' + encodeURIComponent(ref.clause_id) : '');
}
function chatStore() {
  return session.demo ? 'lesson-chat-demo' : 'lesson-chat';
}
function refLinks(refs) {
  return refs?.map(ref => '<a href="' + docHref(ref) + '">' + esc(ref.source_id) + (ref.clause_id ? ' · п. ' + esc(ref.clause_id) : ' · версия ' + esc(ref.version)) + '</a>').join(' · ') || '';
}
function profile() {
  const p = document.querySelector('#profile');
  if (session.user.role === 'guest') {
    p.innerHTML = '<button id="open-login">' + (session.demo ? 'Демо-вход' : 'Войти') + '</button>';
    p.querySelector('button').onclick = openLogin;
  } else {
    p.innerHTML = '<small>' + esc(session.user.name) + '</small><button>Выйти</button>';
    p.querySelector('button').onclick = handle(async () => {
      await api('/logout?surface=' + surface, 'POST');
      location.reload();
    });
  }
}
function loginMarkup() {
  const titles = { client: 'Вход учащегося', adminvk: 'Вход администратора', dev: 'Вход разработчика' };
  return '<h2>' + titles[surface] + '</h2><form id="login">' +
    field('Логин', '<input name="login" autocomplete="username" required>') +
    field('Пароль', codedInput('password', { required: true }).replace('autocomplete="off"', 'autocomplete="current-password"')) +
    (session.initialized ? '' : '<p class="muted">Для первого запуска создайте локальные аккаунты командой <code>python -m app.setup</code>.</p>') +
    '<div class="actions"><button class="primary">Войти</button><button type="button" data-close>Закрыть</button></div><p id="auth-error" role="alert"></p></form>';
}
async function demoEnter(login) {
  const result = await api('/demo/login/' + surface, 'POST', { login, pending_chat: active });
  if (result.chat) sessionStorage.setItem('lesson-chat-demo', result.chat);
  location.reload();
}
async function openDemoLogin() {
  if (surface !== 'client') return demoEnter();
  if (dialog.open) return;
  const profiles = await api('/demo/profiles');
  dialog.innerHTML = '<h2>Выберите учебный профиль</h2><div class="demo-profiles">'
    + profiles.map(p => '<button class="primary" data-profile="' + esc(p.login) + '">' + esc(p.name) + '</button>').join('')
    + '<button type="button" data-close>Закрыть</button></div>';
  dialog.querySelectorAll('[data-profile]').forEach(button => {
    button.onclick = handle(() => demoEnter(button.dataset.profile));
  });
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.showModal();
}
function openLogin() {
  if (session.demo) return openDemoLogin().catch(error => notify(error.message, true));
  if (dialog.open) return;
  dialog.innerHTML = loginMarkup();
  bindCodes(dialog);
  dialog.querySelector('[data-close]').onclick = () => dialog.close();
  dialog.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('.primary');
    button.disabled = true;
    const data = Object.fromEntries(new FormData(form));
    if (active) data.pending_chat = active;
    try {
      const result = await api('/login/' + surface, 'POST', data);
      if (result.chat) sessionStorage.setItem('lesson-chat', result.chat);
      dialog.close();
      location.reload();
    } catch (error) {
      dialog.querySelector('#auth-error').textContent = error.message;
      button.disabled = false;
    }
  };
  dialog.showModal();
  dialog.querySelector('[name=login]').focus();
}
function entry() {
  const text = surface === 'adminvk'
    ? ['Админка', 'Управляйте учебными профилями, документами, подключениями и рабочими режимами.']
    : ['Консоль разработчика', 'Настраивайте модели и инструкции, запускайте стенд и сравнивайте контекст.'];
  main.innerHTML = '<section class="entry"><h1>' + text[0] + '</h1><p class="subtitle">' + text[1] +
    '</p><button class="primary">' + (session.demo ? 'Войти в демо без пароля' : session.user.role === 'guest' ? 'Войти' : 'Войти с другой ролью') + '</button></section>';
  main.querySelector('button').onclick = openLogin;
}
function messageMarkup(message, pending = false) {
  const meta = message.meta || {};
  const user = message.role === 'user';
  const route = chat?.show_routes ? meta.model || meta.route : null;
  return '<article class="bubble ' + esc(message.role) + (pending ? ' pending-turn' : '') + '">'
    + (user ? '' : '<span class="bubble-avatar">' + CHAT_ICON + '</span>')
    + '<div class="bubble-content"><div class="meta"><strong>' + esc(ROLE[message.role]) + '</strong>'
    + (route ? '<span>' + esc(route) + '</span>' : '')
    + (chat?.show_routes && meta.model_note ? '<span>' + esc(meta.model_note) + '</span>' : '')
    + (chat?.show_routes && meta.fallback_reason ? '<span>Резерв</span>' : '')
    + '</div><p>' + esc(message.text) + '</p>'
    + (meta.outline?.length ? '<ul class="message-outline">' + meta.outline.map(ref => '<li><span>' + esc(ref.quote)
      + '</span><div class="message-sources">' + refLinks([ref]) + '</div></li>').join('') + '</ul>' : '')
    + (meta.links?.length ? '<div class="message-sources">' + refLinks(meta.links) + '</div>' : '')
    + '</div></article>';
}
function renderMessages() {
  if (!chat?.messages.length) {
    return '<div class="empty"><span class="empty-icon">' + CHAT_ICON + '</span>'
      + '<h2>Чем помочь?</h2><div class="example-list">' + EXAMPLES.map(([label], i) =>
        '<button data-example="' + i + '">' + esc(label) + '</button>').join('') + '</div></div>';
  }
  const messages = chat.messages.map(message => messageMarkup(message)).join('');
  const task = chat.task;
  if (chat.state === 'login') {
    return messages + '<div class="inline-consent"><button class="primary" data-login>Войти в учебный профиль</button></div>';
  }
  if (chat.state === 'consent' && task) {
    return messages + '<section class="inline-consent" aria-label="Согласие на обработку">'
      + '<h2>' + esc(task.purpose) + '</h2>'
      + (session.stand_label ? '<p>После согласия стенд выполнит проверочный сценарий.</p>'
        : '<p>Локальная ' + esc(task.mode) + ' прочитает выбранные документы после вашего согласия.</p>')
      + (task.sources?.length ? '<ul>' + task.sources.map(source =>
        '<li>' + esc(source.title) + ' · версия ' + source.version + '</li>').join('') + '</ul>' : '')
      + '<div class="actions">' + action('grant', 'Разрешить обработку', true) + action('decline', 'Отказать') + '</div></section>';
  }
  return messages;
}
function showPending(pane, text) {
  pane.querySelector('.empty')?.remove();
  if (text) pane.insertAdjacentHTML('beforeend', messageMarkup({ role: 'user', text }, true));
  pane.insertAdjacentHTML('beforeend', '<div class="chat-wait pending-turn" role="status"><span class="wait-dot"></span>'
    + (text ? 'Помощник готовит ответ…' : 'Читаю документы…') + '</div>');
  pane.scrollTop = pane.scrollHeight;
}
function action(name, label, primary = false) {
  return '<button data-action="' + name + '"' + (primary ? ' class="primary"' : '') + '>' + label + '</button>';
}
function renderTask() {
  const t = chat?.task || {};
  const state = chat?.state;
  const result = t.result;
  const panel = ['<details id="task-details"' + (taskOpen ? ' open' : '') + '><summary>Текущее поручение</summary>'];
  panel.push('<section class="card"><p class="status">' + esc(chat?.status || 'Поручение ещё не началось.') + '</p>');
  if (t.date) panel.push('<p class="meta">Дата проверки <time datetime="' + esc(t.date) + '">' + new Date(t.date + 'T12:00:00').toLocaleDateString('ru-RU') + '</time></p>');
  if (t.mode) panel.push('<span class="tag warm">' + esc(t.mode) + '</span><p class="meta">Вызовы закрытого обработчика: ' + t.calls + '</p>');
  if (state === 'consent') {
    panel.push('<p class="muted">Карточка согласия в переписке.</p>');
  }
  if (t.can_retry && !busy) panel.push(action('retry', 'Повторить проверку'));
  if (['declined', 'revoked', 'stale'].includes(state)) panel.push(action('request', 'Запросить обработку'));
  if (t.has_consent || state === 'checking' || busy && state === 'consent') panel.push('<p>' + action('revoke', 'Отозвать согласие') + '</p>');
  if (t.contracts?.length > 1) {
    panel.push(field('Договор', '<select id="contract">' + t.contracts.map((c, i) => '<option value="' + esc(c.code) + '"' + ((t.contract || t.contracts[0].code) === c.code ? ' selected' : '') + '>' + esc(c.title) + '</option>').join('') + '</select>'));
  }
  panel.push('</section>');
  if (result && result.status !== 'overview') {
    panel.push('<section class="card"><h3>Основание</h3>');
    if (result.status === 'eligible') {
      panel.push('<div class="metric">' + result.count + ' × ' + result.duration_minutes + ' мин</div>');
      if (result.valid_through) panel.push('<p>До ' + new Date(result.valid_through + 'T12:00:00').toLocaleDateString('ru-RU') + ' включительно.</p><p>Подписанное дополнение действует на дату проверки и заменяет пункт 4.1 договора.</p>');
    }
    for (const ref of result.grounds) panel.push('<p>' + refLinks([ref]) + '<br><small>' + esc(ref.quote) + '</small></p>');
    if (result.status === 'eligible' && !chat.drafts.some(item => !item.stale)) {
      panel.push('<button data-compose class="primary">Составить запрос</button>');
    }
    panel.push('</section>');
  }
  for (const [index, draft] of (chat?.drafts || []).entries()) {
    const canAct = !!result && result.status === 'eligible' && !draft.stale;
    panel.push('<details class="card draft"' + (index === 0 ? ' open' : '') + '><summary>Черновик · версия ' + draft.version + '</summary>'
      + '<p><span class="tag' + (draft.stale ? ' warm' : '') + '">' + (draft.confirmed ? 'Подтверждён' : draft.stale ? 'Основание устарело' : 'Ожидает подтверждения') + '</span></p>'
      + '<form data-version="' + draft.version + '">' + field('Текст обращения', '<textarea rows="8" name="text" aria-label="Текст обращения" maxlength="6000" ' + (canAct && !draft.confirmed ? '' : 'readonly') + '>' + esc(draft.body) + '</textarea>')
      + '<div class="actions">' + (canAct && !draft.confirmed ? '<button>Сохранить правки</button><button class="primary" type="button" data-confirm>Подтвердить</button>' : '')
      + (canAct && draft.confirmed ? '<button type="button" data-edit>Редактировать</button>' : '')
      + '<button type="button" data-copy>Копировать</button></div></form></details>');
  }
  panel.push('</details>');
  return panel.join('');
}
function formPreferences(form) {
  const data = new FormData(form);
  const topic = data.get('topic').trim(), time = data.get('time').trim(), signature = data.has('signature');
  return topic || time || signature ? { topic, time, signature } : undefined;
}
async function loadChat(id) {
  active = id;
  if (id) sessionStorage.setItem(chatStore(), id);
  else sessionStorage.removeItem(chatStore());
  chat = id ? await api('/chats/' + id) : null;
  renderChat();
}
async function refresh() {
  chats = await api('/chats');
  await loadChat(active && chats.some(c => c.id === active) ? active : chats[0]?.id);
}
async function send(text, preferences) {
  if (busy || !text.trim()) return;
  const form = main.querySelector('#compose');
  const field = form.querySelector('textarea');
  busy = true;
  const button = form.querySelector('.primary');
  button.disabled = true;
  field.value = '';
  field.style.height = 'auto';
  showPending(main.querySelector('.messages'), text);
  try {
    if (!active) active = (await api('/chats', 'POST')).id;
    const id = active;
    const updated = await api('/chats/' + id + '/messages', 'POST', { text, preferences });
    if (id === active) chat = updated;
    chats = await api('/chats');
    if (active) sessionStorage.setItem(chatStore(), active);
    busy = false;
    taskOpen ||= !!chat?.task?.date || chat?.state === 'login';
    renderChat();
    main.querySelector('#compose textarea').focus();
  } catch (error) {
    busy = false;
    button.disabled = false;
    main.querySelectorAll('.pending-turn').forEach(node => node.remove());
    if (!chat?.messages.length) renderChat();
    const input = main.querySelector('#compose textarea');
    input.value ||= text;
    input.focus();

    throw error;
  }
}
function modelStatus() {
  if (chat && !chat.show_routes) return '';
  const models = chat?.models || session.models;
  const remote = models.public_on ? 'Публичное · ' + models.public : 'Публичный маршрут выключен';
  const local = !models.private_on ? 'Личный маршрут выключен' : session.user.role !== 'student' ? 'Личное · нужен профиль'
    : 'Личное · ' + (session.stand_label ? session.stand_label : models.local);
  return '<div class="route-pills" aria-label="Настроенные обработчики"><span>' + esc(remote)
    + '</span><span>' + esc(local) + '</span>'
    + (models.public_on && models.public_fallback ? '<span>Резерв · ' + esc(models.local) + '</span>' : '') + '</div>';
}
function updateHeader() {
  const pane = main.querySelector('.messages');
  const task = main.querySelector('.task');
  const compact = window.scrollY > 22 || (pane?.scrollTop || 0) > 22 || (task?.scrollTop || 0) > 22;
  document.querySelector('.top-shell').classList.toggle('is-compact', compact);
}
function renderChat() {
  const operator = !['guest', 'student'].includes(session.user.role);
  const hasTask = !!chat?.task?.date;
  const routes = modelStatus();
  const pendingInput = active === renderedChat ? main.querySelector('#compose textarea')?.value : '';
  renderedChat = active;
  main.innerHTML = '<div class="chat-layout' + (hasTask ? ' has-task' : '') + '"><aside class="rail"><h2>Диалоги</h2>'
    + (operator ? '' : '<button id="new-chat">＋ Новый диалог</button>')
    + '<div class="chat-list">' + chats.map(c => '<button data-chat="' + esc(c.id) + '" aria-current="' + (c.id === active) + '">' + esc(c.title) + '</button>').join('') + '</div>'
    + '<div class="program-links">' + programs.map(p => '<a href="/document/' + encodeURIComponent(p.code) + '/' + p.version + '">' + esc(p.title) + '</a>').join('') + '</div></aside>'
    + '<section class="conversation"><header class="thread-header"><div class="thread-heading"><span class="thread-icon">' + CHAT_ICON
    + '</span><h1>Помощник учебного центра</h1></div><div class="thread-actions">'
    + (routes ? '<details class="thread-menu"><summary>Модели</summary><div class="thread-menu-panel">' + routes + '</div></details>' : '')
    + (chat ? '<details class="thread-menu thread-overflow"><summary aria-label="Действия с диалогом">' + MORE_ICON
      + '</summary><div class="thread-menu-panel"><button class="danger quiet" id="delete-chat">Удалить диалог</button></div></details>' : '')
    + '</div></header><div class="messages" role="log" aria-label="Переписка" tabindex="0">' + renderMessages() + '</div>'
    + (operator ? '<div class="composer"><p>Для переписки войдите в учебный профиль. <button data-login>Войти</button></p></div>' : '<form class="composer" id="compose">'
      + '<div class="composer-row"><textarea name="text" aria-label="Ваш вопрос" rows="1" maxlength="4000" required placeholder="Напишите сообщение…"></textarea>'
      + '<button class="primary send-button" aria-label="Отправить" title="Отправить">' + SEND_ICON + '</button></div>'
      + '<div class="composer-tools"><details class="options"><summary>Пожелания для черновика</summary><div class="form-grid">'
      + field('Тема занятия', '<input name="topic" maxlength="150" value="' + esc(chat?.task?.preferences?.topic) + '">')
      + field('Удобное время', '<input name="time" maxlength="150" value="' + esc(chat?.task?.preferences?.time) + '">')
      + '</div><label class="check"><input type="checkbox" name="signature"' + (chat?.task?.preferences?.signature ? ' checked' : '') + '>Добавить моё имя в подпись</label></details>'
      + '<small class="keyboard-hint">Enter — отправить · Shift + Enter — новая строка</small></div></form>')
    + '</section><aside class="task" aria-label="Панель поручения" tabindex="0"' + (hasTask ? '' : ' hidden') + '>' + renderTask() + '</aside></div>';
  const messagePane = main.querySelector('.messages');
  const taskPane = main.querySelector('.task');
  messagePane.scrollTop = messagePane.scrollHeight;
  messagePane.addEventListener('scroll', updateHeader, { passive: true });
  taskPane.addEventListener('scroll', updateHeader, { passive: true });
  updateHeader();
  main.querySelector('#task-details').ontoggle = event => { taskOpen = event.currentTarget.open; };
  main.querySelectorAll('[data-login]').forEach(b => { b.onclick = openLogin; });
  const form = main.querySelector('#compose');
  if (form) {
    form.onsubmit = handle(() => send(form.elements.text.value, formPreferences(form)));
    const input = form.elements.text;
    input.value = pendingInput || '';
    input.oninput = () => {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 120) + 'px';
    };
    if (input.value) input.oninput();
    input.onkeydown = event => {
      const desktopEnter = matchMedia('(pointer: fine)').matches && !event.shiftKey && !event.altKey;
      if (event.key === 'Enter' && !event.isComposing && (desktopEnter || event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        form.requestSubmit();
      }
    };
    main.querySelectorAll('[data-example]').forEach(b => { b.onclick = () => { form.elements.text.value = EXAMPLES[+b.dataset.example][1]; form.elements.text.focus(); }; });
    main.querySelector('[data-compose]')?.addEventListener('click', handle(() => send('Тогда составь запрос', formPreferences(form))));
  }
  main.querySelector('#new-chat')?.addEventListener('click', handle(async () => {
    if (busy) return;
    active = (await api('/chats', 'POST')).id;
    await refresh();
    main.querySelector('textarea')?.focus();
  }));
  main.querySelectorAll('[data-chat]').forEach(b => { b.onclick = handle(() => !busy && loadChat(b.dataset.chat)); });
  main.querySelectorAll('[data-action]').forEach(b => {
    b.onclick = handle(async () => {
      const actionName = b.dataset.action;
      const id = active;
      const processing = ['grant', 'retry'].includes(actionName);
      if (processing && busy) return;
      if (processing) {
        busy = true;
        b.disabled = true;
        const composerButton = main.querySelector('.send-button');
        if (composerButton) composerButton.disabled = true;
        const models = chat?.models || session.models;
        b.textContent = 'Проверяет ' + models.local + '…';
        showPending(main.querySelector('.messages'));
        const panel = main.querySelector('#task-details');
        if (!panel.querySelector('[data-action=revoke]')) {
          const stop = document.createElement('button');
          stop.textContent = 'Отозвать согласие';
          stop.onclick = handle(async () => { await api('/chats/' + id + '/control', 'POST', { action: 'revoke' }); await loadChat(id); });
          panel.append(stop);
        }
      }
      try {
        const updated = await api('/chats/' + id + '/control', 'POST', { action: actionName, offer: chat?.task?.offer });
        if (active === id) { chat = updated; if (processing) busy = false; renderChat(); }
      } catch (error) {
        if (active === id) await loadChat(id);
        throw error;
      } finally {
        if (processing) {
          busy = false;
          b.disabled = false;
          const composerButton = main.querySelector('.send-button');
          if (composerButton) composerButton.disabled = false;
          main.querySelectorAll('.pending-turn').forEach(node => node.remove());
        }
      }
    });
  });
  main.querySelector('#contract')?.addEventListener('change', handle(async event => {
    chat = await api('/chats/' + active + '/control', 'POST', { action: 'contract', contract: event.target.value });
    renderChat();
  }));
  main.querySelector('#delete-chat')?.addEventListener('click', handle(async () => {
    if (confirm('Удалить диалог, согласия и все версии черновика?')) {
      await api('/chats/' + active, 'DELETE');
      active = null;
      await refresh();
    }
  }));
  main.querySelectorAll('[data-version]').forEach(form => {
    const draft = chat.drafts.find(d => d.version === +form.dataset.version);
    const url = '/chats/' + active + '/drafts/' + draft.version;
    form.onsubmit = handle(async () => {
      chat = await api(url, 'PUT', { text: form.elements.text.value });
      renderChat();
    });
    form.querySelector('[data-edit]')?.addEventListener('click', () => {
      form.elements.text.readOnly = false;
      form.elements.text.focus();
      const button = form.querySelector('[data-edit]');
      button.textContent = 'Сохранить как новую версию';
      button.type = 'submit';
    }, { once: true });
    form.querySelector('[data-confirm]')?.addEventListener('click', handle(async () => {
      if (form.elements.text.value !== draft.body) throw Error('Сначала сохраните правки как новую версию.');
      chat = await api(url + '/confirm', 'POST');
      renderChat();
    }));
    form.querySelector('[data-copy]').onclick = handle(async () => {
      await navigator.clipboard.writeText(form.elements.text.value);
      notify('Текст скопирован.');
    });
  });
}
async function documentPage() {
  const [, , code, version] = location.pathname.split('/');
  try {
    const doc = await api('/documents/' + code + '/' + version);
    main.innerHTML = '<div class="document"><a href="/">← В чат</a><h1>' + esc(doc.title) + '</h1><p class="subtitle">'
      + esc(doc.code) + ' · версия ' + doc.version + (doc.active ? '' : ' · архив') + '</p>'
      + Object.entries(doc.clauses).map(([key, value]) => '<article id="p-' + esc(key) + '"><h2>Пункт ' + esc(key) + '</h2><p>' + esc(value) + '</p></article>').join('') + '</div>';
    document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();
  } catch (error) {
    main.innerHTML = '<div class="document"><a href="/">← В чат</a><h1>Документ недоступен</h1><p>' + esc(error.message) + '</p></div>';
  }
}
export function showDemoAccess(enabled) {
  document.querySelector('.demo-ribbon')?.remove();
  if (enabled) {
    const page = surface === 'client' ? '/' : '/' + surface;
    const detail = session.stand_label ? '<span>' + esc(session.stand_label) + '</span>' : session.demo ? '<span>Учебные данные</span>' : '<span>Демо включено</span>';
    const action = session.demo
      ? '<a href="' + page + '?normal=1">Рабочий вход</a>'
      : '<a href="' + page + '?demo=1">Перейти в демо</a>';
    document.querySelector('.top').insertAdjacentHTML('afterend',
      '<div class="demo-ribbon"><strong>Демо-доступ</strong>' + detail + action + '</div>');
  }
}
async function init() {
  const themeButton = document.querySelector('#theme');
  window.addEventListener('scroll', updateHeader, { passive: true });
  function setTheme(theme) {
    const dark = theme === 'dark';
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    themeButton.textContent = dark ? '☀' : '☾';
    themeButton.classList.add('theme-glyph');
    themeButton.setAttribute('aria-label', dark ? 'Включить светлую тему' : 'Включить тёмную тему');
    themeButton.title = themeButton.getAttribute('aria-label');
  }
  setTheme(localStorage.getItem('lesson-theme') || 'light');
  themeButton.onclick = () => {
    const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    setTheme(theme);
    localStorage.setItem('lesson-theme', theme);
  };
  document.querySelector('.top nav a[href="' + (surface === 'client' ? '/' : '/' + surface) + '"]').setAttribute('aria-current', 'page');
  const sectionTitle = surface === 'adminvk' ? 'Админка' : surface === 'dev' ? 'Консоль разработчика' : '';
  if (sectionTitle) document.title = sectionTitle + ' · Учебный центр';
  session = await api('/session?surface=' + surface);
  profile();
  showDemoAccess(session.demo_enabled);
  window.addEventListener('storage', event => {
    if (event.key === 'lesson-demo-state') {
      api('/session?surface=' + surface).then(current => {
        if (current.demo !== session.demo) location.reload();
        else showDemoAccess(current.demo_enabled);
      }).catch(error => notify(error.message, true));
    }
  });
  if (location.pathname.startsWith('/document/')) return documentPage();
  if (surface !== 'client') {
    if (session.user.role !== expectedRole) return entry();
    return opsPage(surface, session.demo);
  }
  programs = await api('/program');
  active = sessionStorage.getItem(chatStore());
  await refresh();
}
init().catch(error => { main.innerHTML = '<p class="boot">' + esc(error.message) + '</p>'; });
