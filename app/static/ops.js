import { main, esc, api, notify, handle, field, codedInput, bindCodes, showDemoAccess } from './ui.js';

const TABS = {
  adminvk: { overview: 'Обзор', library: 'Документы и профили', keys: 'Ключи платформы', settings: 'Переключатели' },
  dev: { overview: 'Обзор', keys: 'Ключи платформы', settings: 'Модели и маршрутизация', demo: 'Демо-режим', prompts: 'Инструкции моделей', trace: 'Трассировка и сравнение' },
};
const SETTINGS = {
  public_on: ['Публичный маршрут', 'Общие ответы через OpenAI по опубликованным пунктам.'],
  private_on: ['Закрытый маршрут', 'Личные проверки по согласованным версиям учебных документов.'],
  public_fallback: ['Публичный резерв через Qwen', 'Если OpenAI недоступен, отвечает локальная Qwen по открытым пунктам.'],
  show_routes: ['Панель маршрутов', 'Показывает маршрут и модель в чате. Технический журнал ведётся всегда.'],
  demo_date: ['Учебная дата', 'Для учебных профилей используется 15.12.2026. Иначе берётся текущая дата компьютера.'],
};
const TECH = {
  gpt: 'Модель GPT', qwen: 'Тег Qwen', ollama: 'Адрес Ollama',
  gpt_timeout: 'Тайм-аут GPT, с', qwen_timeout: 'Тайм-аут Qwen, с', retries: 'Повторы при временном сбое',
  temperature: 'Температура', context_chars: 'Предел контекста, символов', output_tokens: 'Предел ответа, токенов',
};
const ROLE = { router: 'Маршрутизатор', public: 'Общий консультант', contract: 'Специалист по договору', draft: 'Помощник по обращению' };
const STATUS = {
  ok: 'Успешно', missing_key: 'Нужен ключ', model_missing: 'Модель не установлена', unreachable: 'Недоступно',
  timeout: 'Время ожидания истекло', proxy_unavailable: 'Прокси OpenAI недоступен', invalid_openai_proxy: 'Проверьте адрес прокси OpenAI', proxy_dependency_missing: 'Нужна поддержка SOCKS', http_401: 'Проверьте ключ', http_403: 'Проверьте доступ', region_unsupported: 'OpenAI API недоступен из региона запуска', http_404: 'Модель не найдена',
  draft: 'Черновик доступен', ineligible: 'Не входит', insufficient_data: 'Недостаточно данных', error: 'Обработчик недоступен',
};
const card = (title, content) => '<section class="card"><h2>' + esc(title) + '</h2>' + content + '</section>';
const opts = (values, selected) => Object.entries(values).map(([key, val]) => '<option value="' + esc(key) + '"' + (key === String(selected) ? ' selected' : '') + '>' + esc(val) + '</option>').join('');
const input = (name, value = '', properties = '') => '<input name="' + esc(name) + '" value="' + esc(value) + '" ' + properties + '>';
const checked = (name, title, state) => '<label class="check"><input type="checkbox" name="' + esc(name) + '"' + (state ? ' checked' : '') + '>' + esc(title) + '</label>';
const submit = label => '<button class="primary">' + esc(label) + '</button>';
const status = key => STATUS[key] || key;
let base, area, data, library, experiment, demoWorkspace, demoState;

function connected(provider) {
  const last = data.events.find(e => e.stage === 'connection' && e.provider === provider);
  return last ? '<p class="meta">' + esc(status(last.reason)) + (last.channel === 'local_proxy' ? ' · через локальный прокси' : '') + ' · ' + esc(last.at) + ' UTC</p>' : '<p class="meta">Проверка ещё не запускалась.</p>';
}
function overview() {
  const s = data.settings;
  return '<div class="grid">' +
    card('OpenAI', '<div class="metric">' + esc(s.gpt) + '</div><p>' + (s.public_on ? 'Публичный маршрут включён' : 'Публичный маршрут выключен') + '</p>' + connected('openai') + '<a href="#keys">Ключ и проверка</a>') +
    card('Ollama', '<div class="metric">' + esc(s.qwen) + '</div><p>' + esc(s.ollama) + '</p>' + connected('ollama') + '<a href="#keys">Подключение и проверка</a>') +
    card('Закрытый маршрут', '<div class="metric">' + esc(s.private_on ? 'Включён' : 'Выключен') + '</div><p>' + esc(s.qwen) + '</p><a href="#settings">Открыть настройки</a>') +
    '</div>' + card('Последние прогоны', eventTable(data.events.filter(e => ['task', 'connection'].includes(e.stage)).slice(0, 10), false));
}
function keys() {
  const integrations = [['openai', 'OpenAI', 'Внешний API для ответов по открытой программе.', true]];
  integrations.push(['ollama', 'Ollama', 'Локальная модель для анализа договора. Адрес ' + data.settings.ollama, !!data.proxy]);
  return integrations.map(([key, title, help, editable]) => {
    const current = data.secrets[key];
    return card(title, '<p class="muted">' + esc(help) + '</p><form data-secret="' + key + '">'
      + (editable ? '<span class="field-title">Ключ API</span>' + codedInput('value', { saved: current.saved, clear: current.saved ? 'Очистить ввод или удалить сохранённый ключ' : 'Очистить ввод', min: 6 }).replace('<input ', '<input aria-label="Ключ API ' + title + '" ')
        + '<p class="meta">' + (current.saved ? '<span class="tag success">' + (current.usable ? '✓ Ключ сохранён' : 'Ключ сохранён · не расшифрован') + '</span>' : 'Ключ ещё не сохранён.') + '</p>' : '<p>Прямое локальное подключение.</p>')
      + '<div class="actions">' + (editable ? submit(current.saved ? 'Заменить ключ' : 'Сохранить ключ') : '')
      + '<button type="button" data-connection>Проверить соединение</button></div>' + connected(key) + '</form>');
  }).join('') + (!data.cipher_ready ? card('Хранилище секретов', '<p>Установите переменную <code>LESSON_MASTER_KEY</code> в окружении сервера.</p>') : '');
}
function settings() {
  const s = data.settings;
  const descriptions = Object.entries(SETTINGS).map(([key, [name, help]]) => '<div>'
    + checked(key, name, s[key]) + '<p class="meta">' + esc(help) + '</p></div>').join('');
  const advanced = area === 'dev' ? card('Модели и пределы', '<div class="form-grid">'
    + Object.entries(TECH).map(([key, name]) => field(name, key === 'ollama'
      ? '<select name="ollama">' + opts(Object.fromEntries(['http://127.0.0.1:11434', data.proxy].filter(Boolean).map(url => [url, url])), s[key]) + '</select>'
      : input(key, s[key], typeof s[key] === 'number' ? 'type="number" step="' + (key === 'temperature' ? '0.1' : '1') + '" required' : 'required'))).join('')
    + '</div><p class="meta">Адрес защитного прокси настраивается переменной LESSON_OLLAMA_PROXY. Сервер разрешает только указанные loopback-адреса.</p>') : '';
  return '<form id="settings">' + card('Рабочие переключатели', '<div class="grid">' + descriptions + '</div>') + advanced + submit('Сохранить настройки') + '</form>';
}
function demoSettings() {
  if (demoWorkspace) {
    return card('Демо включено', '<p>На всех трёх страницах доступен вход без пароля. Переключатель доступен из рабочего кабинета разработчика.</p>'
      + '<a class="button primary" href="/dev?normal=1#demo">Открыть рабочую консоль</a>');
  }
  const enabled = demoState.enabled;
  return card('Доступ к учебному контуру', '<form id="demo-settings"><div class="demo-option"><div><h3>Вход без пароля</h3>'
    + '<p>Чат, админка и консоль со всеми функциями на отдельной учебной базе.</p></div>'
    + '<label class="switch"><input type="checkbox" name="enabled" role="switch" aria-label="Демо-режим"'
    + (enabled ? ' checked' : '') + '><span class="switch-track" aria-hidden="true"></span></label></div>'
    + '<p class="meta" id="demo-indicator">' + (enabled ? 'Демо-режим включён' : 'Демо-режим выключен') + '</p>'
    + (enabled ? '<div class="actions"><a class="button primary" href="/?demo=1">Открыть демо</a></div>' : '')
    + '</form>');
}
function libraryMarkup() {
  const profiles = library.profiles;
  const docs = library.docs;
  const defaultDoc = JSON.stringify({ '2.1': 'Введите текст пункта.' }, null, 2);
  return card('Учебные профили', '<div class="actions">' + profiles.map(profile => '<button data-profile="' + profile.id + '">' + esc(profile.name) + '</button>').join('')
    + '<button data-profile="0">＋ Новый профиль</button></div><form id="profile-form">'
    + '<div class="form-grid">' + field('Логин', input('login', '', 'required pattern="[a-z][a-z0-9_\-]{2,35}"')) + field('Имя', input('name', '', 'required'))
    + field('Пароль', codedInput('password', { min: 10 })) + '</div>'
    + '<p class="meta">Для действующего профиля пустое поле сохраняет текущий пароль.</p>'
    + checked('training', 'Учебный профиль', true) + '<p>' + submit('Сохранить профиль') + '</p></form>')
    + card('Документы', '<div class="table"><table><thead><tr><th>Документ</th><th>Тип и версия</th><th>Состояние</th><th>Действия</th></tr></thead><tbody>'
      + docs.map((doc, i) => '<tr><td>' + esc(doc.code) + '<br><small>' + esc(doc.title) + '</small></td><td>' + esc(doc.kind) + ' · ' + doc.version
        + '</td><td>' + (doc.active ? 'Активен' : 'Черновик или архив') + '</td><td class="actions"><button data-doc="' + i + '">Новая версия</button>'
        + '<button data-activate="' + i + '">' + (doc.active ? 'Снять' : 'Активировать') + '</button></td></tr>').join('')
      + '</tbody></table></div>')
    + card('Документ или новая версия', '<form id="doc-form"><div class="form-grid">'
    + field('Идентификатор', input('code', '', 'required'))
    + field('Видимость и тип', '<select name="kind">' + opts({ public: 'Публичная карточка', contract: 'Закрытый договор', addendum: 'Закрытое дополнение' }, 'contract') + '</select>')
    + field('Название', input('title', '', 'required')) + field('Программа', input('program', 'AI-PRACTICE', 'required'))
    + field('Владелец', '<select name="owner"><option value="">Без владельца</option>' + opts(Object.fromEntries(profiles.map(p => [p.id, p.name]))) + '</select>')
    + field('Связанный договор', input('related')) + field('Заменяемый пункт', input('replaces'))
    + field('Вступает в силу', input('starts', '', 'type="date"')) + field('Действует по', input('ends', '', 'type="date"'))
    + field('Число консультаций', input('count', 0, 'type="number" min="0" max="100" required'))
    + field('Минут на консультацию', input('duration_minutes', 0, 'type="number" min="0" max="480" required'))
    + '</div>' + checked('signed', 'Документ подписан', false)
    + checked('active', 'Активировать или явно опубликовать эту версию', false)
    + field('Пункты документа в JSON', '<textarea name="clauses" rows="7" required>' + esc(defaultDoc) + '</textarea>')
    + '<div class="actions">' + submit('Сохранить новую версию') + '<button type="reset">Очистить форму</button></div></form>');
}
function prompts() {
  const content = Object.entries(ROLE).map(([role, label]) => {
    const rows = data.prompts.filter(p => p.role === role);
    const active = rows.find(p => p.active);
    return card(label, '<form data-prompt="' + role + '">' + field('Инструкция · активна версия ' + active.version, '<textarea name="body" rows="4" minlength="10" maxlength="4000" required>' + esc(active.body) + '</textarea>')
      + '<div class="actions">' + submit('Сохранить и активировать') + '<select name="version" aria-label="Версия для отката">' + opts(Object.fromEntries(rows.map(r => [r.version, 'Версия ' + r.version + (r.active ? ' · активна' : '')])), active.version) + '</select><button type="button" data-rollback>Активировать версию</button></div></form>');
  }).join('');
  return '<p class="subtitle">Версии инструкций применяются к следующим вызовам моделей.</p>' + content;
}
function eventTable(events, full) {
  if (!events.length) return '<p class="muted">Записей пока нет.</p>';
  return '<div class="table"><table><thead><tr><th>Время UTC</th><th>Этап и маршрут</th><th>Результат</th>'
    + (full ? '<th>Источники</th><th>Вызовы / мс</th><th>Токены</th>' : '') + '</tr></thead><tbody>'
    + events.map(e => '<tr><td>' + esc(e.at) + (full ? '<br><code>' + esc(e.run_id.slice(0, 12)) + '</code>' : '')
      + '</td><td>' + esc(e.role || e.stage) + '<br><small>' + esc([e.route, e.provider, e.model, e.mode, e.variant].filter(Boolean).join(' · '))
      + '</small></td><td>' + esc(status(e.state || e.reason || '—')) + (e.validation ? ' · ' + esc(e.validation) : '') + '</td>'
      + (full ? '<td>' + esc(e.sources?.map(s => s.type + ' · v' + s.version + (s.clause ? ' · п. ' + s.clause : '')).join(', ') || '—')
      + '</td><td>' + esc(e.calls ?? '—') + ' / ' + esc(e.ms ?? '—') + '</td><td>' + tokenPair(e) + '</td>' : '') + '</tr>').join('')
    + '</tbody></table></div>';
}
function tokenPair(row) {
  return [row.input_tokens, row.output_tokens].every(value => value == null) ? 'Провайдер не вернул'
    : esc(row.input_tokens ?? 'Провайдер не вернул') + ' / ' + esc(row.output_tokens ?? 'Провайдер не вернул');
}
function comparisonMarkup() {
  const yes = value => value == null ? '—' : value ? 'Да' : 'Нет';
  const table = '<div class="table"><table><thead><tr><th>Прогон</th><th>Контекст, зн.</th><th>Вызовы</th><th>мс</th><th>Токены вх. / исх.</th><th>Кэш, токены</th><th>Группы</th><th>Договор</th><th>Ссылки</th><th>Итог</th></tr></thead><tbody>'
    + experiment.rows.map(r => '<tr><td>' + r.index + ' · ' + esc(r.variant) + '</td><td>' + r.context_chars + '</td><td>' + r.calls + '</td><td>' + esc(r.ms ?? '—')
      + '</td><td>' + tokenPair(r) + '</td><td>' + esc(r.cached_tokens ?? 'Провайдер не вернул') + '</td><td>' + yes(r.groups)
      + '</td><td>' + yes(r.contract) + '</td><td>' + yes(r.references) + '</td><td>' + esc(status(r.reason)) + '</td></tr>').join('')
    + '</tbody></table></div>';
  const summary = Object.entries(experiment.medians).map(([variant, r]) => '<li>' + esc(variant) + ' · '
    + esc(r.ms == null ? 'время не измерено' : r.ms + ' мс') + ' · ' + esc(r.context_chars == null ? 'нет успешных прогонов' : r.context_chars + ' символов')
    + ' · ' + tokenPair(r) + '</li>').join('');
  return '<p>' + esc(experiment.question) + '</p><p class="meta">Прогон <code>' + esc(experiment.run_id) + '</code></p>'
    + table + '<h3>Медианы успешных прогонов</h3><ul>' + summary + '</ul>'
    + '<details class="options"><summary>Ответы и ссылки для сверки</summary>'
    + experiment.rows.filter(row => row.answer).map(row => '<section class="card"><h3>Прогон '
      + row.index + ' · ' + esc(row.variant) + '</h3><p>' + esc(row.answer) + '</p><p class="meta">'
      + esc(row.cited_clauses.map(ref => ref.source_id + ' v' + ref.version + ' · п. ' + ref.clause_id).join(', ')) + '</p></section>').join('')
    + '</details><button id="export-comparison">Скачать результаты сравнения</button>';
}
function traces() {
  return card('Сравнение публичного контекста', '<p>Шесть реальных запросов OpenAI. A получает всю карточку, B — пункты 2.1 и 3.2. Запросы чередуются.</p>'
    + '<button class="primary" id="compare">Запустить сравнение A/B</button><div id="comparison-result">' + (experiment ? comparisonMarkup() : '') + '</div>')
    + card('Технические события', '<button id="export">Скачать обезличенный отчёт</button>' + eventTable(data.events, true))
    + card('Аудит настроек', '<div class="table"><table><thead><tr><th>Время UTC</th><th>Оператор</th><th>Раздел</th><th>Действие</th></tr></thead><tbody>'
      + data.audit.map(row => '<tr><td>' + esc(row.created) + '</td><td>' + esc(row.login) + '</td><td>' + esc(row.surface) + '</td><td>' + esc(row.action) + '</td></tr>').join('')
      + '</tbody></table></div>');
}
function download(name, value) {
  const link = document.createElement('a');
  link.download = name;
  link.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
function populate(form, object) {
  for (const [key, value] of Object.entries(object)) {
    const control = form.elements.namedItem(key);
    if (!control) continue;
    if (control.type === 'checkbox') control.checked = !!value;
    else control.value = value ?? '';
  }
}
function bind() {
  main.querySelectorAll('[data-secret]').forEach(form => {
    const key = form.dataset.secret;
    bindCodes(form, async () => {
      if (data.secrets[key].saved && confirm('Удалить сохранённый ключ?')) {
        await api(base + '/secrets/' + key, 'DELETE');
        notify('Ключ удалён.');
        await render();
      }
    });
    form.onsubmit = handle(async () => {
      const value = form.elements.value?.value.trim();
      if (!value) throw Error('Введите новый ключ.');
      await api(base + '/secrets/' + key, 'PUT', { value });
      notify('Ключ сохранён.');
      await render();
    });
    form.querySelector('[data-connection]').onclick = handle(async event => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const result = await api(base + '/connections/' + key, 'POST');
        notify(status(result.reason) + (result.version ? ' · Ollama ' + result.version : ''), result.reason !== 'ok');
        await render();
      } finally { button.disabled = false; }
    });
  });
  const demoSwitch = main.querySelector('#demo-settings [name=enabled]');
  if (demoSwitch) demoSwitch.onchange = handle(async () => {
    demoSwitch.disabled = true;
    try {
      demoState = await api('/demo/settings', 'PUT', { enabled: demoSwitch.checked });
      showDemoAccess(demoState.enabled);
      localStorage.setItem('lesson-demo-state', String(demoState.enabled));
      notify(demoState.enabled ? 'Демо-режим включён.' : 'Демо-режим выключен.');
      await render();
      main.querySelector('#demo-settings [name=enabled]').focus();
    } catch (error) {
      demoSwitch.checked = !demoSwitch.checked;
      throw error;
    } finally {
      demoSwitch.disabled = false;
    }
  });
  const settingsForm = main.querySelector('#settings');
  if (settingsForm) settingsForm.onsubmit = handle(async () => {
    const changes = {};
    for (const element of settingsForm.elements) {
      if (element.name) changes[element.name] = element.type === 'checkbox' ? element.checked : element.type === 'number' ? Number(element.value) : element.value;
    }
    await api(base + '/settings', 'PUT', changes);
    notify('Настройки сохранены.');
    await render();
  });
  const profile = main.querySelector('#profile-form');
  if (profile) {
    bindCodes(profile);
    main.querySelectorAll('[data-profile]').forEach(button => {
      button.onclick = () => {
        const row = library.profiles.find(p => p.id === +button.dataset.profile);
        if (row) populate(profile, row);
        else profile.reset();
        profile.elements.login.readOnly = !!row;
        profile.elements.password.value = '';
        profile.elements.name.focus();
      };
    });
    profile.onsubmit = handle(async () => {
      const form = new FormData(profile);
      await api(base + '/profiles', 'PUT', { login: form.get('login'), name: form.get('name'), training: form.has('training'), password: form.get('password') || null });
      notify('Профиль сохранён.');
      await render();
    });
    const documentForm = main.querySelector('#doc-form');
    main.querySelectorAll('[data-doc]').forEach(button => { button.onclick = () => {
      const row = library.docs[+button.dataset.doc];
      populate(documentForm, { ...row, ...row.facts, clauses: JSON.stringify(row.clauses, null, 2), active: false });
      documentForm.elements.title.focus();
    }; });
    main.querySelectorAll('[data-activate]').forEach(button => {
      button.onclick = handle(async () => {
        const doc = library.docs[+button.dataset.activate];
        await api(base + '/documents/' + encodeURIComponent(doc.code) + '/' + doc.version + '?active=' + !doc.active, 'PUT');
        notify('Состояние версии изменено.');
        await render();
      });
    });
    documentForm.onsubmit = handle(async () => {
      const form = new FormData(documentForm);
      let clauses;
      try { clauses = JSON.parse(form.get('clauses')); } catch { throw Error('Проверьте JSON с пунктами документа.'); }
      const doc = Object.fromEntries(form);
      for (const key of ['starts', 'ends', 'related', 'replaces']) doc[key] ||= null;
      doc.owner = Number(doc.owner) || null;
      doc.count = Number(doc.count);
      doc.duration_minutes = Number(doc.duration_minutes);
      doc.signed = form.has('signed');
      doc.active = form.has('active');
      doc.clauses = clauses;
      await api(base + '/documents', 'POST', doc);
      notify('Версия документа сохранена.');
      await render();
    });
  }
  main.querySelectorAll('[data-prompt]').forEach(form => {
    const path = base + '/prompts/' + form.dataset.prompt;
    const save = async payload => { await api(path, 'POST', payload); notify('Версия инструкции активирована.'); await render(); };
    form.onsubmit = handle(() => save({ body: form.elements.body.value }));
    form.querySelector('[data-rollback]').onclick = handle(() => save({ version: Number(form.elements.version.value) }));
  });
  main.querySelector('#compare')?.addEventListener('click', handle(async event => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Выполняются запросы A/B…';
    try {
      experiment = await api(base + '/compare', 'POST');
      await render();
    } finally {
      button.disabled = false;
      button.textContent = 'Запустить сравнение A/B';
    }
  }));
  main.querySelector('#export')?.addEventListener('click', handle(async () => download('lesson11-trace.json', await api(base + '/report'))));
  main.querySelector('#export-comparison')?.addEventListener('click', () => download('lesson11-context-ab.json', experiment));
}
async function render() {
  const tabs = TABS[area];
  const slug = location.hash.slice(1);
  const tab = Object.hasOwn(tabs, slug) ? slug : 'overview';
  data = await api(base);
  if (tab === 'library') library = await api(base + '/library');
  if (tab === 'demo' && !demoWorkspace) demoState = await api('/demo/settings');
  const screens = { overview, library: libraryMarkup, keys, settings, demo: demoSettings, prompts, trace: traces };
  main.innerHTML = '<div class="ops"><nav class="rail" aria-label="Настройки">' + Object.entries(tabs).map(([key, name]) =>
    '<a href="#' + key + '" aria-current="' + (tab === key) + '">' + esc(name) + '</a>').join('')
    + '</nav><section class="ops-body"><span class="tag">' + (area === 'dev' ? 'Консоль разработчика' : 'Админка') + '</span><h1>'
    + esc(tabs[tab]) + '</h1>' + screens[tab]() + '</section></div>';
  bind();
}
export async function opsPage(surface, isDemo) {
  area = surface;
  demoWorkspace = isDemo;
  base = '/ops/' + surface;
  addEventListener('hashchange', handle(render));
  await render();
}
