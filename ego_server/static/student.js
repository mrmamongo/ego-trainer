(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const L = window.StudentLogic;
  const markdown = window.StudentMarkdown;
  const root = $('view-content');
  const authScreen = $('auth-screen');
  const editorScreen = $('editor-login-screen');
  const editorApprove = $('editor-login-approve');
  const editorReturn = $('editor-login-return');
  const dashboard = $('dashboard');
  const authForm = $('auth-form');
  const authError = $('auth-error');
  const loginProof = /^[A-Za-z0-9_-]{43}$/;
  const editorStates = /^\/student\/?$/.test(location.pathname)
    ? new URLSearchParams(location.search).getAll('editor_login') : [];
  const isEditorLogin = editorStates.length > 0;
  const editorLoginState = editorStates.length === 1 && loginProof.test(editorStates[0]) ? editorStates[0] : null;
  const validViews = ['today', 'theory', 'vscode', 'vibe'];
  const state = {
    token: localStorage.getItem('ego_student_token'), user: null, providers: null,
    tasks: [], progress: [], understanding: [], evidenceByTask: new Map(),
    evidenceAvailable: false, account: null, lessons: [], lessonDetails: new Map(),
    projects: [], projectById: new Map(), courseId: '',
    breakdowns: new Map(), breakdownPending: new Set(),
    extension: null, registering: false, epoch: 0, taskEpoch: 0,
    catalogLoaded: false, catalogLoading: false, vibe: null,
    sidebarCollapsed: localStorage.getItem('ego_student_sidebar_collapsed') === 'true',
    course: { query: '', openOnly: false, defenseOnly: false }, theoryQuery: '',
  };
  let attempt = 0;
  let popup = null;
  let channel = null;
  let toastTimer = null;
  let editorCompletion = null;

  class ApiError extends Error {
    constructor(message, status) { super(message); this.status = status; }
  }

  function h(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function append(parent, ...children) {
    parent.append(...children.filter(Boolean));
    return parent;
  }

  function isPlainNavigation(event) {
    return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;
  }

  function plural(n, one, few, many) {
    const mod100 = Math.abs(n) % 100;
    if (mod100 >= 11 && mod100 <= 14) return many;
    const mod10 = mod100 % 10;
    return mod10 === 1 ? one : mod10 >= 2 && mod10 <= 4 ? few : many;
  }

  async function request(path, options = {}) {
    const headers = { Accept: 'application/json' };
    if (state.token && path !== '/auth/providers') headers.Authorization = `Bearer ${state.token}`;
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, {
      method: options.method || 'GET', headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal, cache: options.cache,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new ApiError(data?.detail || `Ошибка сервера: ${response.status}`, response.status);
    return data;
  }

  function showToast(message) {
    clearTimeout(toastTimer);
    $('toast').textContent = message;
    $('toast').classList.remove('hidden');
    toastTimer = setTimeout(() => $('toast').classList.add('hidden'), 3500);
  }

  function showAuth(error = '') {
    leaveVibe();
    editorScreen.classList.add('hidden');
    dashboard.classList.add('hidden');
    setSidebarOpen(false);
    $('sidebar-toggle').classList.add('hidden');
    $('user-actions').classList.add('hidden');
    authScreen.classList.remove('hidden');
    authError.textContent = error;
    authError.classList.toggle('hidden', !error);
    document.title = isEditorLogin ? 'Вход в VS Code — Cogito' : 'Вход — Cogito';
  }

  function showCabinet() {
    authScreen.classList.add('hidden');
    dashboard.classList.remove('hidden');
    $('sidebar-toggle').classList.remove('hidden');
    $('admin-panel-link').classList.toggle('hidden', state.user?.role !== 'admin');
    $('user-actions').classList.remove('hidden');
    $('user-name').textContent = state.user?.username || '';
  }

  function setMode(registering) {
    state.registering = registering = Boolean(registering && state.providers?.local && state.providers?.registration);
    $('auth-title').textContent = registering ? 'Создай свой аккаунт'
      : isEditorLogin ? 'Войти в Cogito для VS Code' : 'Рад тебя видеть!';
    $('auth-description').textContent = isEditorLogin ? 'После входа подтверди подключение редактора.' : registering
      ? 'Сохраняй прогресс и возвращайся к курсу с любого устройства.'
      : 'Войди, чтобы продолжить с того места, где остановился.';
    $('auth-submit').textContent = registering ? 'Создать аккаунт →' : 'Войти →';
    $('auth-switch').textContent = registering ? 'Уже есть аккаунт? Войти' : 'Ещё нет аккаунта? Создать';
    authForm.elements.password.autocomplete = registering ? 'new-password' : 'current-password';
    authForm.elements.password.minLength = registering ? 8 : 1;
    authForm.elements.username.minLength = registering ? 3 : 1;
    authError.classList.add('hidden');
  }

  function editorLoginError(message = '') {
    const error = $('editor-login-error');
    error.textContent = message;
    error.classList.toggle('hidden', !message);
  }

  function clearEditorLogin() {
    editorCompletion?.abort();
    editorCompletion = null;
    editorReturn.removeAttribute('href');
    editorReturn.classList.add('hidden');
    editorApprove.disabled = false;
    $('editor-login-status').textContent = '';
    editorLoginError();
  }

  function showEditorLogin() {
    authScreen.classList.add('hidden');
    dashboard.classList.add('hidden');
    editorScreen.classList.remove('hidden');
    $('sidebar-toggle').classList.add('hidden');
    $('user-actions').classList.toggle('hidden', !state.user);
    $('user-name').textContent = state.user?.username || '';
    const logout = $('logout');
    logout.textContent = logout.title = 'Сменить аккаунт';
    logout.setAttribute('aria-label', 'Сменить аккаунт');
    document.title = 'Подключение VS Code — Cogito';
    editorApprove.classList.toggle('hidden', !editorLoginState);
    if (editorLoginState) {
      editorApprove.textContent = `Подключить VS Code как ${state.user.username}`;
    } else {
      editorLoginError('Ссылка входа недействительна. Начни вход заново в VS Code.');
    }
    $('editor-login-title').focus({ preventScroll: true });
  }

  function editorCallbackUrl(value) {
    if (typeof value !== 'string') return null;
    let url;
    try { url = new URL(value); } catch { return null; }
    if (!['vscode:', 'vscode-insiders:'].includes(url.protocol) || url.host !== 'ego-trainer.ego-trainer'
      || url.username || url.password || url.hash || url.pathname !== '/auth/forgejo/callback') return null;
    const params = url.searchParams;
    const windowIds = params.getAll('windowId');
    if (params.getAll('state').length !== 1 || params.get('state') !== editorLoginState
      || params.getAll('ticket').length !== 1 || !loginProof.test(params.get('ticket') || '')
      || windowIds.length > 1 || (windowIds.length && !/^[1-9][0-9]{0,9}$/.test(windowIds[0]))) return null;
    for (const name of params.keys()) if (!['state', 'ticket', 'windowId'].includes(name)) return null;
    return url.href;
  }

  editorApprove.addEventListener('click', async () => {
    if (!editorLoginState || !state.user || editorCompletion || editorReturn.hasAttribute('href')) return;
    const completion = new AbortController();
    editorCompletion = completion;
    const status = $('editor-login-status');
    editorApprove.disabled = true;
    editorLoginError();
    status.textContent = 'Подключаю редактор…';
    try {
      const result = await request('/auth/editor/complete', {
        method: 'POST', body: { state: editorLoginState }, signal: completion.signal, cache: 'no-store',
      });
      if (editorCompletion !== completion) return;
      const callback = editorCallbackUrl(result?.callback_url);
      if (!callback) {
        status.textContent = '';
        editorLoginError('Не удалось проверить ссылку возврата. Начни вход заново в VS Code.');
        return;
      }
      editorReturn.href = callback;
      editorReturn.classList.remove('hidden');
      editorApprove.classList.add('hidden');
      status.textContent = 'Вход подтверждён. Открой исходное окно редактора.';
      editorReturn.focus({ preventScroll: true });
    } catch (error) {
      if (editorCompletion !== completion) return;
      status.textContent = '';
      if (error.status === 401) expireStudentSession();
      else if ([400, 403, 404, 409, 410].includes(error.status)) {
        editorLoginError('Эта ссылка входа больше не действует. Начни вход заново в VS Code.');
      } else editorLoginError('Не удалось подключить VS Code. Попробуй ещё раз.');
    } finally {
      if (editorCompletion === completion) {
        editorCompletion = null;
        editorApprove.disabled = false;
      }
    }
  });

  function progressFor(task) {
    return state.progress.find((row) => row.task_id === task.id
      && (row.effective_version === undefined ? row.version : row.effective_version) === task.version) || null;
  }

  function stateOf(task) {
    const required = L.effectiveDefenseRequired(state.account?.defense_required, state.evidenceAvailable);
    return L.taskState(task, progressFor(task), state.evidenceByTask.get(task.id), required);
  }

  function statusBadge(taskOrState) {
    const key = typeof taskOrState === 'string' ? taskOrState : stateOf(taskOrState);
    return h('span', `status-badge ${key}`, L.taskStateLabel(key));
  }

  function statusIcon(taskOrState) {
    const key = typeof taskOrState === 'string' ? taskOrState : stateOf(taskOrState);
    const symbols = { passed: '✓', defense: '!', started: '↻', failed: '!', new: '·' };
    const icon = h('span', `status-icon ${key}`, symbols[key]);
    icon.setAttribute('aria-hidden', 'true');
    return icon;
  }

  function groupCatalog(tasks = state.tasks) {
    return L.groupCatalog(tasks, (project, folder, task) => {
      if (stateOf(task) === 'passed') { project.passed++; folder.passed++; }
    });
  }

  function taskUrl(id) { return `/student/tasks/${encodeURIComponent(id)}`; }

  // === Soft recommendations (GET /projects) — degrade silently on old servers ===

  function projectRow(projectId) {
    return projectId ? state.projectById.get(projectId) || null : null;
  }

  function projectDisplayName(projectId) {
    const row = projectRow(projectId);
    return (row && row.name) || projectId;
  }

  function readinessLineFor(project) {
    return project && project.id ? L.readinessLine(projectRow(project.id), projectDisplayName) : null;
  }

  /** How the task's project relates to its recommendations (task link tooltip). */
  function recommendationHint(projectId) {
    return L.recommendationHint(projectId, state.projects, (row) => L.readinessLine(row, projectDisplayName));
  }

  function recommendationsFor(projectId) {
    return L.unmetRecommendations(state.projects)
      .filter((row) => row.recommended_after.project === projectId)
      .map((row) => ({ project: row, line: L.readinessLine(row, projectDisplayName), note: row.recommended_after.note || '' }));
  }

  /** Per-kind breakdown card under a project (loaded lazily, cached per project id). */
  function breakdownCard(projectId) {
    const data = state.breakdowns.get(projectId);
    if (!data || !L.hasBreakdown(data)) return null;
    const title = projectDisplayName(projectId);
    const card = h('section', 'breakdown-card card');
    append(card, h('h3', '', `Разбивка «${title}»`), h('p', 'breakdown-caption', 'Задачи по виду работы: найди баг, доработай или напиши с нуля.'));
    const list = h('ul', 'breakdown-list');
    for (const row of L.breakdownRows(data)) {
      if (!row.total) continue;
      const item = h('li', 'breakdown-row');
      const head = h('div', 'breakdown-head');
      append(head, h('span', '', row.label), h('strong', '', `${row.passed}/${row.total}`));
      append(item, head, progressBar(row.passed, row.total, `${row.label}: пройдено ${row.passed} из ${row.total}`));
      list.append(item);
    }
    card.append(list);
    return card;
  }

  function ensureBreakdown(projectId, onLoaded) {
    if (!projectId || state.breakdowns.has(projectId) || state.breakdownPending.has(projectId)) return;
    state.breakdownPending.add(projectId);
    const epoch = state.epoch;
    request(`/progress/me/breakdown?project=${encodeURIComponent(projectId)}`)
      .then((data) => {
        if (epoch !== state.epoch) return;
        state.breakdowns.set(projectId, data);
        if (onLoaded) onLoaded();
      })
      // Old server (404) or any failure: the card is simply not shown.
      .catch(() => undefined)
      .finally(() => state.breakdownPending.delete(projectId));
  }

  function viewUrl(view, lessonId = '') {
    if (view === 'today') return '/student';
    const params = new URLSearchParams({ view });
    if (lessonId) params.set('lesson', lessonId);
    return `/student?${params}`;
  }
  function vscodeUrl(id) { return `vscode://ego-trainer.ego-trainer/open?task=${encodeURIComponent(id)}`; }

  function taskLink(task, className = 'task-link') {
    const anchor = h('a', className);
    anchor.href = taskUrl(task.id);
    anchor.dataset.taskLink = task.id;
    const hint = recommendationHint(task.project_id);
    if (hint) anchor.title = hint;
    const title = h('span', 'item-title', task.title || task.task_id || task.id);
    title.append(h('span', 'item-meta', task.id));
    append(anchor, statusIcon(task), title, h('span', 'item-tail', stateOf(task) === 'defense' ? 'Защита' : stateOf(task) === 'passed' ? 'Готово' : 'Открыть →'));
    return anchor;
  }

  function lessonLink(lesson) {
    const anchor = h('a', 'lesson-link');
    anchor.href = viewUrl('theory', lesson.id);
    anchor.dataset.lessonLink = lesson.id;
    const title = h('span', 'item-title', lesson.title || lesson.id);
    title.append(h('span', 'item-meta', 'Карточка теории'));
    const icon = h('span', 'status-icon', '≡');
    icon.setAttribute('aria-hidden', 'true');
    append(anchor, icon, title, h('span', 'item-tail', 'Прочитать →'));
    return anchor;
  }

  function readRoute() {
    const prefix = '/student/tasks/';
    if (location.pathname.startsWith(prefix)) {
      let taskId = '';
      try { taskId = decodeURIComponent(location.pathname.slice(prefix.length)); } catch { /* invalid id */ }
      return { view: 'task', taskId, lessonId: '' };
    }
    const params = new URLSearchParams(location.search);
    const requested = params.get('view') || 'today';
    return { view: validViews.includes(requested) ? requested : 'today', taskId: '', lessonId: params.get('lesson') || '' };
  }

  function setActiveNav(route) {
    const active = route.view === 'task' ? 'course' : route.view;
    document.querySelectorAll('[data-nav]').forEach((anchor) => {
      if (anchor.dataset.nav === active) anchor.setAttribute('aria-current', 'page');
      else anchor.removeAttribute('aria-current');
    });
  }

  function navigate(url, { replace = false, focus = true } = {}) {
    leaveVibe();
    setSidebarOpen(false);
    if (replace) history.replaceState({}, '', url);
    else history.pushState({}, '', url);
    renderRoute({ focus });
  }

  function loading(message = 'Загружаю…') {
    const wrap = h('div', 'loading-state');
    wrap.setAttribute('role', 'status');
    append(wrap, h('span', 'loading-mark'), h('p', '', message));
    wrap.firstChild.setAttribute('aria-hidden', 'true');
    root.replaceChildren(wrap);
  }

  function errorState(error, retry) {
    const wrap = h('div', 'empty-state card');
    append(wrap, h('h2', '', 'Не получилось загрузить данные'), h('p', '', error?.message || 'Проверь соединение и попробуй ещё раз.'));
    const button = h('button', 'button button-primary', 'Попробовать ещё раз');
    button.type = 'button';
    button.addEventListener('click', retry);
    wrap.append(button);
    root.replaceChildren(wrap);
  }

  function heading(eyebrow, title, description, className = 'page-heading') {
    const section = h('section', className);
    const copy = h('div');
    append(copy, h('p', 'eyebrow', eyebrow), h('h1', '', title));
    if (description) copy.append(h('p', 'subheading', description));
    section.append(copy);
    return section;
  }

  function progressBar(passed, total, label) {
    const value = L.percent(passed, total);
    const track = h('div', 'progress-track');
    track.setAttribute('role', 'progressbar');
    track.setAttribute('aria-label', label);
    track.setAttribute('aria-valuemin', '0');
    track.setAttribute('aria-valuemax', '100');
    track.setAttribute('aria-valuenow', String(value));
    const fill = h('div', `progress-fill${value === 100 ? ' complete' : ''}`);
    fill.style.width = `${value}%`;
    track.append(fill);
    return track;
  }

  const activityDayMs = 86_400_000;
  const activityDate = new Intl.DateTimeFormat('ru', { dateStyle: 'long', timeZone: 'UTC' });
  const activityMonth = new Intl.DateTimeFormat('ru', { month: 'short', timeZone: 'UTC' });
  const activityNumber = new Intl.NumberFormat('ru');
  const activityLevels = [
    { min: 0, label: '0' }, { min: 1, label: '1–2' }, { min: 3, label: '3–5' },
    { min: 6, label: '6–9' }, { min: 10, label: '10+' },
  ];
  const weekdayLabels = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

  function checkCount(count) {
    return `${activityNumber.format(count)} ${plural(count, 'проверка', 'проверки', 'проверок')}`;
  }

  function renderActivityCalendar(content, data) {
    const start = new Date(`${data.start_date}T00:00:00Z`);
    const end = new Date(`${data.end_date}T00:00:00Z`);
    const dayCount = (end - start) / activityDayMs + 1;
    if (dayCount !== 365) throw new Error('Некорректный диапазон активности');
    const checksByDate = new Map(data.days.map(({ date, checks }) => [date, checks]));
    const total = data.days.reduce((sum, day) => sum + day.checks, 0);
    const startRow = (start.getUTCDay() + 6) % 7;
    const weekCount = Math.ceil((startRow + dayCount) / 7);

    const facts = h('div', 'activity-facts');
    append(facts, h('p', 'activity-range', `${activityDate.format(start)} — ${activityDate.format(end)} · UTC`),
      h('p', 'activity-total', total ? `${checkCount(total)} за 365 дней` : 'За этот период проверок пока нет.'));
    const calendar = h('div', 'activity-calendar');
    calendar.setAttribute('role', 'group');
    calendar.setAttribute('aria-label', 'Календарь проверок');
    const weekdays = h('div', 'activity-weekdays');
    weekdays.setAttribute('aria-hidden', 'true');
    for (const label of weekdayLabels) weekdays.append(h('span', '', label));
    const scroller = h('div', 'activity-scroll');
    const grid = h('div', 'activity-grid');
    grid.style.setProperty('--activity-weeks', weekCount);
    scroller.append(grid);
    append(calendar, weekdays, scroller);

    const detail = h('p', 'activity-detail');
    detail.setAttribute('role', 'status');
    const buttons = [];
    let selected = dayCount - 1;
    const describe = (index) => { detail.textContent = buttons[index].getAttribute('aria-label'); };
    const select = (index) => {
      buttons[selected].tabIndex = -1;
      buttons[selected].setAttribute('aria-pressed', 'false');
      selected = index;
      buttons[selected].tabIndex = 0;
      buttons[selected].setAttribute('aria-pressed', 'true');
      describe(selected);
    };

    for (let index = 0; index < dayCount; index++) {
      const date = new Date(start.getTime() + index * activityDayMs);
      const iso = date.toISOString().slice(0, 10);
      const checks = checksByDate.get(iso) || 0;
      const column = Math.floor((startRow + index) / 7) + 1;
      if (date.getUTCDate() === 1) {
        const month = h('span', 'activity-month', activityMonth.format(date));
        month.style.gridColumn = column;
        if (column > weekCount - 2) month.classList.add('activity-month-end');
        grid.append(month);
      }

      const day = h('button', 'activity-day');
      day.type = 'button';
      day.tabIndex = -1;
      day.setAttribute('aria-label', `${activityDate.format(date)} · ${checkCount(checks)}`);
      day.setAttribute('aria-pressed', 'false');
      day.dataset.date = iso;
      day.dataset.level = activityLevels.findLastIndex(({ min }) => checks >= min);
      day.style.gridColumn = column;
      day.style.gridRow = (startRow + index) % 7 + 2;
      day.addEventListener('focus', () => select(index));
      day.addEventListener('click', () => select(index));
      day.addEventListener('pointerenter', (event) => {
        if (event.pointerType === 'mouse') describe(index);
      });
      buttons.push(day);
      grid.append(day);
    }
    grid.addEventListener('pointerleave', () => describe(selected));
    grid.addEventListener('keydown', (event) => {
      const offset = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 }[event.key];
      const index = event.key === 'Home' ? 0 : event.key === 'End' ? dayCount - 1 : selected + offset;
      if (!Number.isInteger(index)) return;
      event.preventDefault();
      buttons[Math.max(0, Math.min(dayCount - 1, index))].focus();
    });
    select(selected);

    const legend = h('ul', 'activity-legend');
    legend.setAttribute('aria-label', 'Количество проверок за день');
    for (const [level, { label }] of activityLevels.entries()) {
      const key = h('li');
      const swatch = h('span', 'activity-swatch');
      swatch.dataset.level = level;
      swatch.setAttribute('aria-hidden', 'true');
      append(key, swatch, h('span', '', label));
      legend.append(key);
    }
    const footer = append(h('div', 'activity-footer'), detail, legend);
    content.replaceChildren(facts, calendar, footer);
    scroller.scrollLeft = scroller.scrollWidth;
  }

  async function loadActivity(content) {
    const epoch = state.epoch;
    const busy = h('p', 'activity-message', 'Загружаю активность…');
    busy.setAttribute('role', 'status');
    content.replaceChildren(busy);
    try {
      const data = await request('/progress/me/activity', { cache: 'no-store' });
      if (epoch === state.epoch && content.isConnected) renderActivityCalendar(content, data);
    } catch (error) {
      if (epoch !== state.epoch || !content.isConnected) return;
      if (error.status === 401) { expireStudentSession(); return; }
      const message = h('p', 'activity-message', 'Не удалось загрузить активность.');
      message.setAttribute('role', 'status');
      const retry = h('button', 'button button-small button-soft', 'Повторить загрузку');
      retry.type = 'button';
      retry.addEventListener('click', () => void loadActivity(content));
      content.replaceChildren(message, retry);
    }
  }

  function renderToday() {
    document.title = 'Мой прогресс — Cogito';
    const fragment = document.createDocumentFragment();
    const title = h('header', 'today-heading');
    title.append(h('h1', '', 'Мой прогресс'));
    fragment.append(title);

    const visible = courseTasks();
    const grid = h('div', 'today-grid');
    const next = L.pickNextTask(visible, stateOf);
    const nextCard = h('section', 'next-card card');
    if (next) {
      const nextState = stateOf(next);
      const top = h('div', 'next-top');
      append(top, h('p', 'eyebrow', 'Следующее задание'), statusBadge(nextState));
      const copy = h('div');
      append(copy, h('h2', '', next.title || next.id),
        h('p', 'next-meta', [next.project_name, next.folder_name, next.id].filter(Boolean).join(' · ')));
      const actions = h('div', 'next-actions');
      const read = h('a', 'button button-primary', 'Читать условие');
      read.href = taskUrl(next.id);
      read.dataset.taskLink = next.id;
      const open = h('a', 'button button-secondary', nextState === 'defense' ? 'Защитить в VS Code ↗' : 'Открыть в VS Code ↗');
      open.href = vscodeUrl(next.id);
      append(actions, read, open);
      append(nextCard, top, copy, actions);
    } else {
      nextCard.append(h('h2', '', visible.length ? 'Все задачи зачтены' : 'Задания пока не добавлены'));
    }

    const projects = groupCatalog(visible).projects;
    const passed = projects.reduce((sum, project) => sum + project.passed, 0);
    const total = visible.length;
    const overall = h('section', 'overall-card card');
    append(overall, h('h2', '', 'Общий прогресс'), h('p', 'overall-number', `${passed} из ${total}`),
      h('p', 'overall-caption', 'Зачтено задач'), progressBar(passed, total, 'Доля зачтённых задач'));
    append(grid, nextCard, overall);
    fragment.append(grid);

    const activity = h('section', 'activity-panel panel');
    const activityContent = h('div');
    append(activity, h('h2', '', 'Активность'), activityContent);
    fragment.append(activity);

    const progressPanel = h('section', 'project-progress panel');
    progressPanel.append(h('h2', '', 'Прогресс по проектам'));
    if (projects.length) {
      const list = h('ul', 'project-progress-list');
      for (const project of projects) {
        const row = h('li', 'project-progress-row');
        const head = h('div', 'project-progress-head');
        append(head, h('h3', '', project.name), h('span', '', `${project.passed} из ${project.total}`));
        append(row, head, progressBar(project.passed, project.total, `Прогресс по проекту «${project.name}»`));
        list.append(row);
      }
      progressPanel.append(list);
    } else {
      progressPanel.append(h('p', 'muted', 'Проекты пока не добавлены.'));
    }
    fragment.append(progressPanel);

    root.replaceChildren(fragment);
    void loadActivity(activityContent);
  }

  function filteredTasks() {
    const query = state.course.query.trim().toLocaleLowerCase('ru');
    return state.tasks.filter((task) => {
      if (query && !`${task.id} ${task.task_id || ''} ${task.title || ''}`.toLocaleLowerCase('ru').includes(query)) return false;
      const taskState = stateOf(task);
      if (state.course.openOnly && !L.isOpenState(taskState)) return false;
      if (state.course.defenseOnly && taskState !== 'defense') return false;
      return true;
    });
  }

  function lessonsForFolder(folder, tasks) {
    const block = tasks[0]?.block;
    const query = state.course.query.trim().toLocaleLowerCase('ru');
    return state.lessons.filter((lesson) => (folder.id ? lesson.folder_id === folder.id : lesson.block === block)
      && (!query || `${lesson.id} ${lesson.title}`.toLocaleLowerCase('ru').includes(query)));
  }

  function drawCourseCatalog(container, countLabel) {
    const tasks = filteredTasks();
    countLabel.textContent = `${tasks.length} ${plural(tasks.length, 'задача', 'задачи', 'задач')}`;
    if (!tasks.length) {
      const empty = h('div', 'empty-state course-empty');
      append(empty, h('h2', '', state.tasks.length ? 'Ничего не нашлось' : 'Задачи пока не добавлены'), h('p', '', state.tasks.length ? 'Попробуй изменить запрос или сбросить фильтры.' : 'Загляни сюда чуть позже.'));
      if (state.tasks.length) {
        const reset = h('button', 'button button-secondary', 'Сбросить фильтры');
        reset.type = 'button';
        reset.addEventListener('click', () => {
          state.course = { query: '', openOnly: false, defenseOnly: false };
          renderCourse();
        });
        empty.append(reset);
      }
      container.replaceChildren(empty);
      return;
    }
    const catalog = groupCatalog(tasks);
    const next = L.pickNextTask(state.tasks, stateOf);
    const hasFilters = Boolean(state.course.query || state.course.openOnly || state.course.defenseOnly);
    const fragment = document.createDocumentFragment();
    for (const project of catalog.projects) {
      const projectSection = h('section', 'catalog-project card');
      const projectHead = h('div', 'project-heading');
      append(projectHead, h('h2', '', project.name), h('span', '', `${project.passed}/${project.total} решено`));
      // «рекомендуем после XL-A: 14/21» — a hint, never a gate (old server: no line).
      const readiness = readinessLineFor(project);
      if (readiness) {
        const hint = h('p', 'project-recommendation', readiness);
        const note = recommendationsFor(project.id)[0]?.note;
        if (note) hint.title = note;
        projectHead.append(hint);
      }
      projectSection.append(projectHead);
      // XL-A style per-kind card; the breakdowns were requested by renderCourse.
      if (project.id) {
        const card = breakdownCard(project.id);
        if (card) projectSection.append(card);
      }
      for (const folder of project.folders) {
        const details = h('details', 'folder-block');
        details.open = hasFilters || Boolean(next && folder.tasks.some((task) => task.id === next.id));
        const summary = h('summary');
        const mini = h('span', 'folder-mini-progress');
        const miniFill = h('span'); miniFill.style.width = `${L.percent(folder.passed, folder.total)}%`; mini.append(miniFill);
        append(summary, h('span', 'folder-name', folder.name), mini, h('span', 'folder-count', `${folder.passed}/${folder.total}`));
        const items = h('div', 'folder-items');
        for (const lesson of lessonsForFolder(folder, folder.tasks)) items.append(lessonLink(lesson));
        for (const task of folder.tasks) items.append(taskLink(task));
        details.append(summary, items);
        projectSection.append(details);
      }
      fragment.append(projectSection);
    }
    container.replaceChildren(fragment);
  }

  function renderCourse() {
    document.title = 'Курс — Cogito';
    const fragment = document.createDocumentFragment();
    const head = heading('Весь учебный путь', 'Курс', 'Теория идёт перед задачами. Открывай папки в своём темпе — прогресс уже сохранён.');
    const actions = h('div', 'heading-actions');
    const refresh = h('button', 'button button-small button-secondary', 'Обновить');
    refresh.type = 'button';
    refresh.addEventListener('click', async () => {
      refresh.disabled = true;
      try { await loadDashboard(); showToast('Прогресс обновлён'); }
      catch (error) { showToast(error.message); }
      finally { refresh.disabled = false; }
    });
    actions.append(refresh); head.append(actions); fragment.append(head);
    const toolbar = h('section', 'course-toolbar');
    const search = h('div', 'search-box');
    const input = h('input'); input.type = 'search'; input.value = state.course.query;
    input.placeholder = 'Номер или название задачи'; input.setAttribute('aria-label', 'Поиск задачи по номеру и названию');
    search.append(input);
    const filters = h('div', 'filter-chips');
    filters.setAttribute('aria-label', 'Фильтры задач');
    const open = h('button', 'filter-chip', 'Нерешённые');
    const defense = h('button', 'filter-chip', 'Требуют защиты');
    for (const button of [open, defense]) button.type = 'button';
    open.setAttribute('aria-pressed', String(state.course.openOnly));
    defense.setAttribute('aria-pressed', String(state.course.defenseOnly));
    append(filters, open, defense); append(toolbar, search, filters); fragment.append(toolbar);
    const count = h('div', 'catalog-count'); fragment.append(count);
    const catalog = h('div'); fragment.append(catalog);
    const redraw = () => drawCourseCatalog(catalog, count);
    input.addEventListener('input', () => { state.course.query = input.value; redraw(); });
    open.addEventListener('click', () => { state.course.openOnly = !state.course.openOnly; open.setAttribute('aria-pressed', String(state.course.openOnly)); redraw(); });
    defense.addEventListener('click', () => { state.course.defenseOnly = !state.course.defenseOnly; defense.setAttribute('aria-pressed', String(state.course.defenseOnly)); redraw(); });
    root.replaceChildren(fragment);
    redraw();
    // The breakdown arrives after the first draw: refill the catalog in place.
    for (const project of catalog.projects) ensureBreakdown(project.id, redraw);
  }

  function lessonCard(lesson, open = false) {
    const details = h('details', 'lesson-card card');
    details.dataset.lessonCard = lesson.id;
    details.open = open;
    const summary = h('summary');
    const icon = h('span', 'status-icon', '≡'); icon.setAttribute('aria-hidden', 'true');
    const title = h('span', 'lesson-card-title', lesson.title || lesson.id);
    title.append(h('span', 'lesson-card-id', lesson.id));
    append(summary, icon, title);
    const body = h('div', 'lesson-body');
    append(details, summary, body);
    details.addEventListener('toggle', () => { if (details.open) void loadLessonInto(lesson, body); });
    return { details, body };
  }

  async function loadLessonInto(lesson, body) {
    if (body.dataset.loaded === 'true' || body.dataset.loading === 'true') return;
    body.dataset.loading = 'true';
    const cached = state.lessonDetails.get(lesson.id);
    if (cached) {
      markdown.render(cached.body_md || 'В этой карточке пока нет текста.', body);
      body.dataset.loaded = 'true'; delete body.dataset.loading;
      return;
    }
    body.replaceChildren(h('p', 'muted', 'Открываю карточку…'));
    try {
      const full = await request(`/lessons/${encodeURIComponent(lesson.id)}`);
      if (!body.isConnected) return;
      state.lessonDetails.set(lesson.id, full);
      markdown.render(full.body_md || 'В этой карточке пока нет текста.', body);
      body.dataset.loaded = 'true';
    } catch (error) {
      if (!body.isConnected) return;
      const message = h('div', 'message message-error', error.message);
      const retry = h('button', 'button button-small button-secondary', 'Повторить');
      retry.type = 'button'; retry.addEventListener('click', () => void loadLessonInto(lesson, body));
      body.replaceChildren(message, retry);
    } finally { delete body.dataset.loading; }
  }

  function theoryFolders(lessons) {
    const folders = new Map();
    for (const lesson of lessons) {
      const key = lesson.folder_id || `block:${lesson.block}`;
      if (!folders.has(key)) folders.set(key, { key, lessons: [], sample: null });
      const folder = folders.get(key);
      folder.lessons.push(lesson);
      if (!folder.sample) folder.sample = state.tasks.find((task) => lesson.folder_id ? task.folder_id === lesson.folder_id : task.block === lesson.block);
    }
    const sample = (folder) => folder.sample || { id: '', block: folder.lessons[0]?.block || '' };
    return [...folders.values()].sort((a, b) => L.compareProjectOrder(sample(a), sample(b)) || L.compareCatalogOrder(sample(a), sample(b)));
  }

  function drawTheoryLibrary(container) {
    const query = state.theoryQuery.trim().toLocaleLowerCase('ru');
    const lessons = state.lessons.filter((lesson) => !query || `${lesson.id} ${lesson.title}`.toLocaleLowerCase('ru').includes(query));
    if (!lessons.length) {
      const empty = h('div', 'empty-state course-empty');
      append(empty, h('h2', '', state.lessons.length ? 'Такой карточки не нашлось' : 'Теория пока не добавлена'), h('p', '', state.lessons.length ? 'Попробуй другое слово или номер карточки.' : 'Условия задач по-прежнему доступны в разделе «Курс».'));
      container.replaceChildren(empty);
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const folder of theoryFolders(lessons)) {
      const section = h('section', 'theory-folder');
      const title = h('h2', '', folder.sample?.folder_name || (folder.lessons[0].block ? `Блок ${folder.lessons[0].block}` : 'Теория'));
      title.append(h('span', '', `${folder.lessons.length} ${plural(folder.lessons.length, 'карточка', 'карточки', 'карточек')}`));
      const list = h('div', 'lesson-list');
      folder.lessons.sort((a, b) => (a.order || 0) - (b.order || 0) || L.naturalCompare(a.id, b.id));
      for (const lesson of folder.lessons) {
        const card = lessonCard(lesson, Boolean(readRoute().lessonId === lesson.id));
        list.append(card.details);
      }
      append(section, title, list); fragment.append(section);
    }
    container.replaceChildren(fragment);
    const selectedId = readRoute().lessonId;
    if (selectedId) {
      const selected = [...container.querySelectorAll('[data-lesson-card]')].find((node) => node.dataset.lessonCard === selectedId);
      if (selected) {
        selected.scrollIntoView({ block: 'start' });
        const body = selected.querySelector('.lesson-body');
        const lesson = state.lessons.find((item) => item.id === selectedId);
        if (lesson) void loadLessonInto(lesson, body);
      }
    }
  }

  function renderTheory() {
    document.title = 'Теория — Cogito';
    const fragment = document.createDocumentFragment();
    fragment.append(heading('Библиотека курса', 'Теория под рукой', 'Короткие карточки с примерами и ответами для самопроверки. Удобно перечитать с телефона.', 'page-heading theory-intro'));
    const search = h('div', 'search-box theory-search');
    const input = h('input'); input.type = 'search'; input.value = state.theoryQuery;
    input.placeholder = 'Найти тему или карточку'; input.setAttribute('aria-label', 'Поиск по теории');
    search.append(input); fragment.append(search);
    const library = h('div'); fragment.append(library);
    input.addEventListener('input', () => { state.theoryQuery = input.value; drawTheoryLibrary(library); });
    root.replaceChildren(fragment);
    drawTheoryLibrary(library);
  }

  function safeDownloadUrl(release) {
    const value = release?.download_url || '/extension/download';
    return value.startsWith('/') && !value.startsWith('//') ? value : '/extension/download';
  }

  function renderVSCode() {
    document.title = 'VS Code — Cogito';
    const fragment = document.createDocumentFragment();
    fragment.append(heading('Рабочее место', 'Как начать в VS Code', 'Три шага — и можно писать код, запускать проверку и продолжать курс с того же места.'));
    const hero = h('section', 'vscode-hero');
    const intro = h('article', 'vscode-intro card');
    append(intro, h('p', 'eyebrow', 'Всё для практики'), h('h2', '', 'Не просто читать — писать настоящий код'), h('p', '', 'Расширение Cogito показывает задачи и теорию рядом с редактором. Проверка запускается прямо в VS Code, а результат появляется здесь автоматически.'));
    const download = h('article', 'download-card card');
    const release = state.extension;
    const version = release?.version || '';
    download.append(h('span', 'version-pill', version ? `Версия ${version}` : 'Расширение Cogito'));
    download.append(h('h2', '', version ? 'Готово к установке' : 'Установочный пакет'));
    download.append(h('p', '', version ? 'Скачай один файл — больше ничего настраивать не нужно.' : 'Если файл пока недоступен, загляни сюда немного позже.'));
    if (version) {
      const link = h('a', 'button button-primary button-full', 'Скачать расширение ↓');
      link.href = safeDownloadUrl(release); link.setAttribute('download', ''); download.append(link);
    }
    append(hero, intro, download); fragment.append(hero);

    const section = h('section', 'install-section');
    const title = h('div', 'section-title'); title.append(h('h2', '', 'Три шага до первой проверки')); section.append(title);
    const steps = h('div', 'install-steps');
    const stepData = [
      ['Скачай пакет', version ? `Сохрани файл cogito-${version}.vsix на компьютер.` : 'Скачай установочный файл расширения, когда он станет доступен.'],
      ['Добавь в VS Code', 'Открой «Расширения» → «⋯» → «Install from VSIX…» и выбери скачанный файл.'],
      ['Войди в курс', 'Выполни команду «Cogito: Войти», затем скачай задачи и открой первую.'],
    ];
    stepData.forEach(([stepTitle, text], index) => {
      const step = h('article', 'install-step card');
      append(step, h('span', 'step-number', index + 1), h('h3', '', stepTitle), h('p', '', text)); steps.append(step);
    });
    section.append(steps); fragment.append(section);
    const note = h('section', 'note-card card');
    const noteCopy = h('div'); append(noteCopy, h('h3', '', 'Обновления придут сами'), h('p', '', 'После установки расширение проверяет новые версии. Тебе не нужно следить за релизами.'));
    append(note, h('span', 'note-icon', '✓'), noteCopy); fragment.append(note);
    const deep = h('section', 'deeplink-explainer panel');
    append(deep, h('h2', '', 'Переходы из кабинета'), h('p', '', 'Кнопка «Открыть в VS Code» запускает установленное расширение и сразу показывает выбранную задачу. Если ничего не произошло, сначала установи расширение по шагам выше.'));
    fragment.append(deep);
    root.replaceChildren(fragment);
  }

  function leaveVibe() {
    const view = state.vibe;
    if (!view) return;
    state.vibe = null;
    view.controller.abort();
    if (view.keyField) view.keyField.value = '';
  }

  function vibeError(error, fallback) {
    if (error.status === 401) {
      expireStudentSession();
      return '';
    }
    if (error.status === 403) return 'Доступ к вайбкодингу закрыт. Обратись к наставнику.';
    if (error.status === 429) return 'Слишком много запросов. Попробуй чуть позже.';
    if (error.status === 502 || error.status === 503) return 'Шлюз моделей временно недоступен. Попробуй ещё раз позже.';
    return fallback;
  }

  async function renderVibe() {
    leaveVibe();
    const view = { controller: new AbortController(), keyField: null };
    state.vibe = view;
    const options = { signal: view.controller.signal, cache: 'no-store' };
    document.title = 'Вайбкодинг — Cogito';
    const page = h('article', 'reader-page vibe-page');
    page.append(h('h1', '', 'Вайбкодинг'));
    const status = h('p', 'vibe-caption', 'Проверяю доступ…');
    status.setAttribute('role', 'status');
    page.append(status);
    root.replaceChildren(page);

    let access;
    try {
      access = await request('/vibe/access', options);
    } catch (error) {
      if (state.vibe !== view) return;
      if (error.status === 404) {
        status.textContent = 'Раздел пока недоступен на этом сервере.';
        return;
      }
      status.textContent = vibeError(error, 'Не удалось проверить доступ. Проверь подключение и повтори запрос.');
      if (state.vibe !== view) return;
      const retry = h('button', 'button button-secondary', 'Проверить ещё раз');
      retry.type = 'button';
      retry.addEventListener('click', () => void renderVibe());
      page.append(retry);
      return;
    }
    if (state.vibe !== view) return;
    if (!access?.enabled) {
      status.textContent = 'Пилот по вайбкодингу пока выключен.';
      return;
    }
    if (!access.granted) {
      status.textContent = 'Пилот работает по приглашениям. За доступом обратись к наставнику.';
      return;
    }
    status.textContent = 'Подключи доступные модели к своему OpenAI-совместимому клиенту.';

    const usage = h('section', 'vibe-section');
    const stats = h('dl', 'vibe-stats');
    const format = new Intl.NumberFormat('ru-RU');
    for (const [label, value, unit] of [
      ['Общий лимит', access.token_limit, ' токенов'],
      ['Израсходовано', access.tokens_used, ' токенов'],
      ['Период учёта', access.window_hours, ' ч'],
    ]) {
      const item = h('div');
      append(item, h('dt', '', label), h('dd', '', Number.isFinite(value) ? format.format(value) + unit : '—'));
      stats.append(item);
    }
    append(usage, h('h2', '', 'Использование'), stats);

    const connection = h('section', 'vibe-section');
    const address = h('code', 'vibe-code', access.base_url || 'Адрес пока не настроен');
    const models = h('ul', 'vibe-models');
    for (const model of access.models || []) models.append(append(h('li'), h('code', 'vibe-code', model)));
    const settings = h('dl', 'vibe-settings');
    append(settings, h('dt', '', 'Base URL'), append(h('dd'), address), h('dt', '', 'Модели'),
      append(h('dd'), models.childElementCount ? models : h('p', 'vibe-caption', 'Модели пока не настроены.')));
    append(connection, h('h2', '', 'Настройки клиента'), settings);
    append(page, usage, connection);
    if (!access.base_url || !models.childElementCount) return;

    const keySection = h('section', 'vibe-section');
    const keyButton = h('button', 'button button-primary', access.has_key ? 'Показать API-ключ' : 'Получить API-ключ');
    keyButton.type = 'button';
    const keyRow = h('div', 'vibe-key-row hidden');
    const keyField = h('input', 'vibe-code');
    keyField.type = 'text';
    keyField.readOnly = true;
    keyField.autocomplete = 'off';
    keyField.spellcheck = false;
    keyField.setAttribute('aria-label', 'API-ключ');
    view.keyField = keyField;
    const copy = h('button', 'button button-secondary', 'Копировать');
    copy.type = 'button';
    append(keyRow, keyField, copy);
    const feedback = h('p', 'vibe-caption');
    feedback.setAttribute('role', 'status');
    append(keySection, h('h2', '', 'API-ключ'),
      h('p', 'vibe-caption', 'В настройках клиента выбери OpenAI-совместимого провайдера. Укажи Base URL целиком, вставь API-ключ и выбери одну из моделей выше.'),
      keyButton, keyRow, feedback);
    page.append(keySection);

    keyButton.addEventListener('click', async () => {
      feedback.textContent = '';
      if (keyField.value) {
        keyField.value = '';
        keyRow.classList.add('hidden');
        keyButton.textContent = 'Показать API-ключ';
        return;
      }
      keyButton.disabled = true;
      try {
        const result = await request('/vibe/key', { ...options, method: 'POST' });
        if (state.vibe !== view) return;
        if (typeof result?.api_key !== 'string' || !result.api_key) throw new Error('Empty API key');
        keyField.value = result.api_key;
        keyRow.classList.remove('hidden');
        keyButton.textContent = 'Скрыть API-ключ';
      } catch (error) {
        if (state.vibe !== view) return;
        feedback.textContent = vibeError(error, 'Не удалось получить API-ключ. Попробуй ещё раз.');
      } finally {
        if (state.vibe === view) keyButton.disabled = false;
      }
    });
    copy.addEventListener('click', async () => {
      if (!keyField.value) return;
      try {
        await navigator.clipboard.writeText(keyField.value);
        if (state.vibe === view && keyField.value) feedback.textContent = 'API-ключ скопирован.';
      } catch {
        if (state.vibe !== view || !keyField.value) return;
        keyField.select();
        feedback.textContent = 'Автокопирование недоступно. Скопируй выделенный ключ вручную.';
      }
    });
  }

  function isMobileSidebar() {
    return window.matchMedia('(max-width: 760px)').matches;
  }

  function syncSidebarVisibility() {
    const mobile = isMobileSidebar();
    dashboard.classList.toggle('sidebar-collapsed', state.sidebarCollapsed && !mobile);
    const expanded = mobile ? document.body.classList.contains('sidebar-open') : !state.sidebarCollapsed;
    const toggle = $('sidebar-toggle');
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.setAttribute('aria-label', expanded ? 'Скрыть список задач' : 'Показать список задач');
    toggle.title = expanded ? 'Скрыть список задач' : 'Показать список задач';
  }

  function setSidebarOpen(open) {
    document.body.classList.toggle('sidebar-open', Boolean(open));
    syncSidebarVisibility();
    if (open) $('sidebar-close').focus({ preventScroll: true });
  }

  function setSidebarCollapsed(collapsed) {
    state.sidebarCollapsed = Boolean(collapsed);
    localStorage.setItem('ego_student_sidebar_collapsed', String(state.sidebarCollapsed));
    syncSidebarVisibility();
  }

  function applyTheme(theme, { persist = true } = {}) {
    const dark = theme === 'dark';
    document.documentElement.dataset.theme = dark ? 'dark' : 'light';
    if (persist) localStorage.setItem('ego_student_theme', dark ? 'dark' : 'light');
    $('theme-color').content = dark ? '#111622' : '#f4f6fb';
    const toggle = $('theme-toggle');
    toggle.setAttribute('aria-label', dark ? 'Включить светлую тему' : 'Включить тёмную тему');
    toggle.title = dark ? 'Включить светлую тему' : 'Включить тёмную тему';
    const [icon, label] = toggle.querySelectorAll('span');
    icon.textContent = dark ? '☀' : '☾';
    label.textContent = dark ? 'Светлая' : 'Тёмная';
  }

  function sidebarTaskLink(task, route) {
    const link = taskLink(task);
    if (route.view === 'task' && route.taskId.toLowerCase() === task.id.toLowerCase()) {
      link.classList.add('selected');
      link.setAttribute('aria-current', 'page');
    }
    return link;
  }

  function sidebarLessonLink(lesson, route) {
    const link = lessonLink(lesson);
    if (route.view === 'theory' && route.lessonId === lesson.id) {
      link.classList.add('selected');
      link.setAttribute('aria-current', 'page');
    }
    return link;
  }

  function courseTasks() {
    return state.courseId ? state.tasks.filter(task => projectRow(task.project_id)?.course_id === state.courseId) : state.tasks;
  }

  function drawSidebarCatalog() {
    const container = $('sidebar-catalog');
    const route = readRoute();
    const query = state.course.query.trim().toLocaleLowerCase('ru');
    const tasks = courseTasks().filter((task) => !query || `${task.id} ${task.task_id || ''} ${task.title || ''}`.toLocaleLowerCase('ru').includes(query));
    const availableLessons = state.lessons.filter(lesson => !state.courseId || projectRow(lesson.project_id)?.course_id === state.courseId);
    if (!tasks.length && !availableLessons.some((lesson) => `${lesson.id} ${lesson.title}`.toLocaleLowerCase('ru').includes(query))) {
      container.replaceChildren(h('p', 'sidebar-empty', 'Ничего не нашлось. Попробуй другое название.'));
      return;
    }
    const fragment = document.createDocumentFragment();
    for (const project of groupCatalog(tasks).projects) {
      const projectSection = h('section', 'sidebar-project');
      projectSection.append(h('h3', 'sidebar-project-name', project.name));
      const readiness = readinessLineFor(project);
      if (readiness) projectSection.append(h('p', 'sidebar-project-recommendation', readiness));
      for (const folder of project.folders) {
        const lessons = lessonsForFolder(folder, folder.tasks);
        if (!folder.tasks.length && !lessons.length) continue;
        const selectedTask = route.view === 'task' && folder.tasks.some((task) => task.id.toLowerCase() === route.taskId.toLowerCase());
        const selectedLesson = route.view === 'theory' && lessons.some((lesson) => lesson.id === route.lessonId);
        const details = h('details', 'sidebar-folder');
        details.open = Boolean(query || selectedTask || selectedLesson);
        const summary = h('summary');
        append(summary, h('span', 'folder-name', folder.name), h('span', 'folder-count', `${folder.passed}/${folder.total}`));
        const items = h('div', 'sidebar-folder-items');
        for (const lesson of lessons) items.append(sidebarLessonLink(lesson, route));
        for (const task of folder.tasks) items.append(sidebarTaskLink(task, route));
        details.append(summary, items);
        projectSection.append(details);
      }
      if (projectSection.querySelector('.sidebar-folder')) fragment.append(projectSection);
    }
    if (!fragment.childNodes.length) {
      const matchingLessons = availableLessons.filter((lesson) => `${lesson.id} ${lesson.title}`.toLocaleLowerCase('ru').includes(query));
      const section = h('section', 'sidebar-project');
      section.append(h('h3', 'sidebar-project-name', 'Теория'));
      for (const lesson of matchingLessons) section.append(sidebarLessonLink(lesson, route));
      fragment.append(section);
    }
    container.replaceChildren(fragment);
  }

  function renderSidebar() {
    const courses = new Map(state.projects.filter(p => p.course_id).map(p => [p.course_id,p.course_name]));
    const select = $('course-picker');
    select.replaceChildren(new Option('Все курсы', ''));
    for (const [id, name] of courses) select.append(new Option(name, id));
    select.hidden = courses.size < 2;
    select.value = state.courseId;
    const visible = courseTasks();
    const passed = visible.filter((task) => stateOf(task) === 'passed').length;
    const total = visible.length;
    const progress = $('sidebar-progress');
    const head = h('div', 'sidebar-progress-head');
    append(head, h('span', '', 'Пройдено'), h('strong', '', `${passed} из ${total}`));
    progress.replaceChildren(head, progressBar(passed, total, 'Общий прогресс по курсу'));
    $('sidebar-search').value = state.course.query;
    drawSidebarCatalog();
  }

  function renderTaskPage(meta, detail) {
    const article = h('article', 'reader-page');
    const header = h('header', 'reader-header');
    const copy = h('div', 'reader-heading');
    append(copy, h('p', 'eyebrow', [meta.project_name, meta.folder_name].filter(Boolean).join(' · ') || 'Задача курса'), h('h1', '', detail.title || meta.title || meta.id));
    // «рекомендуем после XL-A: 14/21» when the project's prerequisite is not met yet.
    const readiness = readinessLineFor({ id: meta.project_id });
    if (readiness) {
      const hint = h('p', 'project-recommendation', readiness);
      const note = recommendationsFor(meta.project_id)[0]?.note;
      if (note) hint.title = note;
      copy.append(hint);
    }
    const metaLine = h('div', 'reader-meta');
    append(metaLine, h('span', '', `${meta.id} · версия ${meta.version}`), statusBadge(meta));
    copy.append(metaLine);
    const progress = progressFor(meta);
    if (progress?.review_comment) {
      copy.append(h('p', 'project-recommendation', `Комментарий наставника. ${progress.review_comment}`));
    }
    const open = h('a', 'button button-primary reader-vscode', stateOf(meta) === 'defense' ? 'Защитить в VS Code ↗' : 'Открыть в VS Code ↗');
    open.href = vscodeUrl(meta.id);
    append(header, copy, open);
    const body = h('div', 'reader-statement');
    markdown.render(detail.statement_md || 'У этой задачи пока нет описания.', body);
    const cards = h('div', 'project-cards');
    const card = breakdownCard(meta.project_id);
    if (card) cards.append(card);
    // No card yet: ask for the breakdown; it re-renders this page when it arrives.
    else if (meta.project_id) {
      const taskEpoch = state.taskEpoch;
      ensureBreakdown(meta.project_id, () => { if (taskEpoch === state.taskEpoch) renderTaskPage(meta, detail); });
    }
    append(article, header, body, cards);
    root.replaceChildren(article);
  }

  async function renderLessonReader(route) {
    const meta = state.lessons.find((lesson) => lesson.id === route.lessonId);
    document.title = `${meta?.title || 'Теория'} — Cogito`;
    if (!meta) {
      root.replaceChildren(h('div', 'empty-state', 'Эта карточка теории недоступна. Выбери другую в списке слева.'));
      return;
    }
    const current = ++state.taskEpoch;
    loading('Открываю теорию…');
    try {
      const full = state.lessonDetails.get(meta.id) || await request(`/lessons/${encodeURIComponent(meta.id)}`);
      if (current !== state.taskEpoch || readRoute().view !== 'theory' || readRoute().lessonId !== route.lessonId) return;
      state.lessonDetails.set(meta.id, full);
      const article = h('article', 'reader-page');
      const header = h('header', 'reader-header');
      const copy = h('div', 'reader-heading');
      append(copy, h('p', 'eyebrow', 'Теория · почитать в своём темпе'), h('h1', '', full.title || meta.title || meta.id));
      append(header, copy);
      const body = h('div', 'reader-statement');
      markdown.render(full.body_md || 'В этой карточке пока нет текста.', body);
      append(article, header, body);
      root.replaceChildren(article);
    } catch (error) {
      if (current === state.taskEpoch) errorState(error, () => void renderLessonReader(route));
    }
  }

  async function renderTask(route) {
    const meta = state.tasks.find((task) => task.id.toLowerCase() === route.taskId.toLowerCase());
    document.title = `${meta?.title || route.taskId || 'Задача'} — Cogito`;
    if (!meta) {
      const empty = h('div', 'empty-state card');
      append(empty, h('h2', '', 'Такой задачи не нашлось'), h('p', '', 'Возможно, ссылка устарела. Выбери другую задачу в списке слева.'));
      root.replaceChildren(empty); return;
    }
    const current = ++state.taskEpoch;
    loading('Открываю условие задачи…');
    try {
      const detail = await request(`/tasks/${encodeURIComponent(meta.id)}`);
      if (current !== state.taskEpoch || readRoute().view !== 'task' || readRoute().taskId !== route.taskId) return;
      renderTaskPage(meta, detail);
    } catch (error) {
      if (current === state.taskEpoch) errorState(error, () => void renderTask(route));
    }
  }

  function renderRoute({ focus = false } = {}) {
    if (!state.user) return;
    let route = readRoute();
    if (route.view !== 'vibe') leaveVibe();
    if (route.view === 'theory' && !route.lessonId && state.lessons.length) {
      history.replaceState({}, '', viewUrl('theory', state.lessons[0].id));
      route = readRoute();
    }
    root.dataset.view = route.view;
    setActiveNav(route);
    $('sidebar-search').closest('.sidebar-search').classList.toggle('hidden', !state.catalogLoaded);
    if (state.catalogLoaded) renderSidebar();
    if (route.view === 'vibe') {
      if (!state.vibe) void renderVibe();
    } else if (!state.catalogLoaded) {
      document.title = 'Мой курс — Cogito';
      loading('Собираю твой курс…');
      void loadDashboard();
    } else if (route.view === 'today') renderToday();
    else if (route.view === 'task') void renderTask(route);
    else if (route.view === 'theory') void renderLessonReader(route);
    else if (route.view === 'vscode') renderVSCode();
    if (focus) {
      window.scrollTo({ top: 0, behavior: 'instant' });
      root.focus({ preventScroll: true });
    }
  }

  function clearStudentData() {
    leaveVibe();
    if (isEditorLogin) clearEditorLogin();
    state.user = null; state.tasks = []; state.progress = []; state.understanding = [];
    $('admin-panel-link').classList.add('hidden');
    state.evidenceByTask = new Map(); state.evidenceAvailable = false; state.account = null;
    state.lessons = []; state.lessonDetails = new Map(); state.taskEpoch++;
    state.projects = []; state.projectById = new Map(); state.courseId = '';
    state.breakdowns = new Map(); state.breakdownPending = new Set();
    state.catalogLoaded = false; state.catalogLoading = false;
    state.course = { query: '', openOnly: false, defenseOnly: false };
    setSidebarOpen(false);
    $('sidebar-search').value = '';
    $('sidebar-progress').replaceChildren();
    $('sidebar-catalog').replaceChildren();
    root.replaceChildren();
  }

  function expireStudentSession() {
    state.epoch++;
    state.token = null;
    localStorage.removeItem('ego_student_token');
    clearStudentData();
    showAuth('Сессия закончилась. Войди ещё раз.');
  }

  async function loadDashboard() {
    if (state.catalogLoading) return;
    state.catalogLoading = true;
    const epoch = state.epoch;
    try {
      const [tasks, progress] = await Promise.all([request('/tasks'), request('/progress/me')]);
      const optional = await Promise.allSettled([
        request('/progress/me/understanding'), request('/ai/me'), request('/lessons'), request('/projects'),
      ]);
      if (epoch !== state.epoch || !state.token) return;
      state.tasks = Array.isArray(tasks) ? tasks : [];
      state.progress = Array.isArray(progress) ? progress : [];
      const [understanding, account, lessons, projects] = optional;
      state.evidenceAvailable = understanding.status === 'fulfilled' && Array.isArray(understanding.value);
      state.understanding = state.evidenceAvailable ? understanding.value : [];
      state.evidenceByTask = L.newestEvidenceByTask(state.understanding);
      state.account = account.status === 'fulfilled' ? account.value : null;
      state.lessons = lessons.status === 'fulfilled' && Array.isArray(lessons.value) ? lessons.value : [];
      // GET /projects: old servers answer 404 — no recommendations, no cards.
      state.projects = projects.status === 'fulfilled' && Array.isArray(projects.value) ? projects.value : [];
      state.projectById = L.indexProjects(state.projects);
      state.breakdowns = new Map();
      state.catalogLoaded = true;
      renderRoute();
    } catch (error) {
      if (epoch !== state.epoch) return;
      if (error.status === 401) expireStudentSession();
      else if (readRoute().view !== 'vibe') errorState(error, () => renderRoute());
    } finally {
      if (epoch === state.epoch) state.catalogLoading = false;
    }
  }

  async function enter(token) {
    const epoch = ++state.epoch;
    clearStudentData();
    state.token = token;
    localStorage.setItem('ego_student_token', token);
    try {
      const user = await request('/auth/me');
      if (epoch !== state.epoch || state.token !== token) return;
      state.user = user;
      if (isEditorLogin) showEditorLogin();
      else {
        showCabinet();
        renderRoute();
      }
    } catch (error) {
      if (epoch !== state.epoch || state.token !== token) return;
      if (error.status === 401) expireStudentSession();
      else showAuth(error.message);
    }
  }

  authForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!state.providers?.local) return;
    const fields = new FormData(authForm);
    const body = { username: String(fields.get('username')).trim(), password: String(fields.get('password')) };
    const button = $('auth-submit');
    button.disabled = true; button.textContent = state.registering ? 'Создаю…' : 'Вхожу…';
    authError.classList.add('hidden');
    try {
      const result = await request(state.registering ? '/auth/register' : '/auth/login', { method: 'POST', body });
      authForm.reset(); setMode(false); await enter(result.access_token);
    } catch (error) {
      authError.textContent = error.status === 401 ? 'Логин или пароль не подошли.' : error.status === 409 ? 'Такой логин уже занят.' : error.message;
      authError.classList.remove('hidden');
    } finally {
      button.disabled = false; button.textContent = state.registering ? 'Создать аккаунт →' : 'Войти →';
    }
  });

  $('auth-switch').addEventListener('click', () => setMode(!state.registering));
  $('logout').addEventListener('click', () => {
    state.epoch++; cancelForgejo(); clearStudentData();
    state.token = null; localStorage.removeItem('ego_student_token');
    setMode(false); showAuth();
  });

  function cancelForgejo() {
    attempt++; popup?.close(); channel?.close(); popup = channel = null;
    $('forgejo-login').disabled = false; $('forgejo-login').textContent = 'Войти через Forgejo →';
    $('forgejo-cancel').classList.add('hidden');
  }

  async function forgejoLogin() {
    const current = ++attempt;
    popup = window.open('about:blank', '_blank');
    if (!popup) { showAuth('Разреши новую вкладку для входа через Forgejo.'); return; }
    popup.opener = null;
    $('forgejo-login').disabled = true; $('forgejo-login').textContent = 'Ожидаю вход…';
    $('forgejo-cancel').classList.remove('hidden');
    const encode = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    try {
      const verifier = encode(crypto.getRandomValues(new Uint8Array(32)));
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
      const flow = await request('/auth/forgejo/start', { method: 'POST', body: { client: 'browser', code_challenge: encode(new Uint8Array(digest)) } });
      if (current !== attempt) return;
      if (new URL(flow.authorization_url).origin !== location.origin) throw new Error('Проверь адрес сервиса для входа через Forgejo.');
      let ticket = '';
      let failed = false;
      channel = new BroadcastChannel(`ego-forgejo-${flow.state}`);
      channel.onmessage = (event) => {
        if (event.data?.error === 'login_failed') failed = true;
        if (typeof event.data?.ticket === 'string' && /^[A-Za-z0-9_-]{43}$/.test(event.data.ticket)) ticket = event.data.ticket;
      };
      popup.location.href = flow.authorization_url;
      const deadline = Date.now() + flow.expires_in * 1000;
      while (current === attempt && Date.now() < deadline) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (current !== attempt) return;
        if (failed) throw new Error('Вход не завершён или регистрация закрыта. Попробуй другой способ входа.');
        if (!ticket) continue;
        const result = await request('/auth/forgejo/exchange', { method: 'POST', body: { state: flow.state, code_verifier: verifier, ticket } });
        if (current !== attempt) return;
        if (!result.pending) { cancelForgejo(); await enter(result.access_token); return; }
      }
      if (current === attempt) throw new Error('Время входа истекло. Попробуй ещё раз.');
    } catch (error) { if (current === attempt) showAuth(error.message); }
    finally { if (current === attempt) cancelForgejo(); }
  }
  $('forgejo-login').addEventListener('click', forgejoLogin);
  $('forgejo-cancel').addEventListener('click', cancelForgejo);
  window.addEventListener('pagehide', cancelForgejo);

  $('sidebar-toggle').addEventListener('click', () => {
    if (isMobileSidebar()) setSidebarOpen(!document.body.classList.contains('sidebar-open'));
    else setSidebarCollapsed(!state.sidebarCollapsed);
  });
  $('theme-toggle').addEventListener('click', () => {
    applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  });
  window.matchMedia('(max-width: 760px)').addEventListener('change', () => setSidebarOpen(false));
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', (event) => {
    if (!localStorage.getItem('ego_student_theme')) applyTheme(event.matches ? 'dark' : 'light', { persist: false });
  });
  $('sidebar-close').addEventListener('click', () => {
    setSidebarOpen(false);
    $('sidebar-toggle').focus({ preventScroll: true });
  });
  $('sidebar-backdrop').addEventListener('click', () => setSidebarOpen(false));
  $('course-picker').addEventListener('change', event => {
    state.courseId = event.target.value;
    state.course.query = '';
    if (readRoute().view === 'today') renderRoute();
    else navigate(viewUrl('today'));
  });
  $('sidebar-search').addEventListener('input', (event) => {
    state.course.query = event.target.value;
    drawSidebarCatalog();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && document.body.classList.contains('sidebar-open')) {
      setSidebarOpen(false);
      $('sidebar-toggle').focus({ preventScroll: true });
    }
  });

  document.addEventListener('click', (event) => {
    if (isEditorLogin) return;
    const taskAnchor = event.target.closest('[data-task-link]');
    if (taskAnchor && isPlainNavigation(event)) {
      event.preventDefault(); navigate(taskUrl(taskAnchor.dataset.taskLink)); return;
    }
    const lessonAnchor = event.target.closest('[data-lesson-link]');
    if (lessonAnchor && isPlainNavigation(event)) {
      event.preventDefault(); navigate(viewUrl('theory', lessonAnchor.dataset.lessonLink)); return;
    }
    const navAnchor = event.target.closest('[data-nav]');
    if (navAnchor && isPlainNavigation(event)) {
      event.preventDefault(); navigate(viewUrl(navAnchor.dataset.nav));
    }
  });
  window.addEventListener('popstate', () => {
    if (isEditorLogin) return;
    leaveVibe();
    renderRoute({ focus: true });
  });
  window.addEventListener('pagehide', leaveVibe);
  if (isEditorLogin) window.addEventListener('pagehide', clearEditorLogin);
  window.addEventListener('pageshow', (event) => {
    if (!event.persisted) return;
    if (isEditorLogin) {
      if (state.user || !editorLoginState) showEditorLogin();
    } else if (readRoute().view === 'vibe') renderRoute();
  });

  if (!isEditorLogin || editorLoginState) request('/auth/providers').then((providers) => {
    state.providers = providers;
    $('forgejo-login').classList.toggle('hidden', !providers.forgejo);
    $('local-fields').classList.toggle('hidden', !providers.local);
    $('auth-switch').classList.toggle('hidden', !providers.local || !providers.registration);
    $('provider-divider').classList.toggle('hidden', !providers.local || !providers.forgejo);
    setMode(false);
    if (!state.user && !providers.local && !providers.forgejo) showAuth('Вход пока не настроен. Попробуй заглянуть позже.');
  }).catch((error) => { if (!state.user) showAuth(error.message); });

  if (!isEditorLogin) fetch('/extension/latest', { headers: { Accept: 'application/json' } })
    .then((response) => response.ok ? response.json() : null)
    .then((release) => {
      if (release && /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/.test(release.version || '')) {
        state.extension = release;
        if (state.user && readRoute().view === 'vscode') renderVSCode();
      }
    }).catch(() => {});

  fetch('/static/branding/brand.json', { headers: { Accept: 'application/json' } })
    .then((response) => response.ok ? response.json() : null)
    .then((brand) => {
      if (!brand) return;
      document.querySelectorAll('[data-brand-name]').forEach((node) => { node.textContent = brand.name || 'Cogito'; });
      if (brand.logo_url && brand.logo_url.startsWith('/static/branding/')) {
        document.querySelectorAll('.brand-mark').forEach((image) => { image.src = '/static/branding/cogito-mark.png'; });
      }
    }).catch(() => {});

  applyTheme(document.documentElement.dataset.theme || 'light', { persist: false });
  syncSidebarVisibility();
  if (isEditorLogin) {
    authScreen.classList.add('editor-login-shell');
    setMode(false);
  }
  if (isEditorLogin && !editorLoginState) showEditorLogin();
  else if (state.token) void enter(state.token);
  else showAuth();
})();
