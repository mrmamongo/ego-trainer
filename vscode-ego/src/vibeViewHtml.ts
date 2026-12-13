import { randomBytes } from 'node:crypto';

export function renderVibeViewHtml(): string {
    const nonce = randomBytes(16).toString('base64');
    return `<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'; base-uri 'none'; form-action 'none'">
  <title>Вайбкодинг · Cogito</title>
  <style nonce="${nonce}">
    :root {
      --surface: var(--vscode-sideBar-background, #f8f8f8);
      --card: color-mix(in srgb, var(--vscode-foreground, #222) 6%, var(--surface));
      --line: var(--vscode-sideBarSectionHeader-border, var(--vscode-panel-border, #bfbfbf));
      --muted: var(--vscode-descriptionForeground, #656565);
      --field: var(--vscode-input-background, #fff);
      --focus: var(--vscode-focusBorder, #0078d4);
      --mono: var(--vscode-editor-font-family, Consolas, monospace);
    }
    * { box-sizing: border-box; }
    [hidden] { display: none !important; }
    html, body { height: 100%; }
    body { display: grid; grid-template-rows: auto minmax(0, 1fr) auto; margin: 0; overflow: hidden; background: var(--surface); color: var(--vscode-foreground, #222); font: var(--vscode-font-size, 13px) / 1.45 var(--vscode-font-family, system-ui); }
    button, select, textarea { font: inherit; color: inherit; }
    button, select { cursor: pointer; }
    button:disabled, select:disabled { cursor: default; opacity: .55; }
    :focus-visible { outline: 1px solid var(--focus); outline-offset: 1px; }
    p { margin: 0; }
    .overview { padding: 6px 7px 0; min-width: 0; }
    .session { background: var(--card); border-radius: 4px; padding: 5px 7px 6px; }
    .session-top { display: flex; align-items: center; gap: 3px; }
    .task-title { display: flex; align-items: center; gap: 7px; flex: 1; min-width: 0; text-align: left; border: 0; background: transparent; padding: 3px 2px; }
    .task-title:disabled { opacity: 1; }
    #task-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .chevron { display: inline-block; width: 6px; height: 6px; flex: 0 0 6px; border-right: 1px solid; border-bottom: 1px solid; transform: rotate(-45deg); margin: 0 2px; }
    .task-title[aria-expanded="true"] .chevron { transform: rotate(45deg); }
    .icon-button { display: inline-grid; place-items: center; min-width: 24px; min-height: 24px; padding: 0 3px; border: 0; border-radius: 3px; background: transparent; font-size: 17px; font-weight: normal; line-height: 1; }
    .icon-button:hover:enabled, .task-title:hover:enabled { background: var(--vscode-toolbar-hoverBackground, #80808024); }
    .task-detail { margin: 3px 0 4px; max-height: 18vh; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
    .quota { display: grid; grid-template-columns: auto minmax(22px, 1fr) auto; align-items: center; gap: 6px; margin: 4px 1px 0; color: var(--muted); font-size: 11px; font-variant-numeric: tabular-nums; }
    .quota progress { display: block; width: 100%; height: 6px; min-width: 0; border: 0; border-radius: 5px; overflow: hidden; appearance: none; color: var(--vscode-progressBar-background, #0078d4); }
    .quota progress::-webkit-progress-bar { background: color-mix(in srgb, var(--vscode-foreground, #222) 15%, var(--card)); border-radius: 5px; }
    .quota progress::-webkit-progress-value { background: currentColor; border-radius: 5px; }
    .changes, .task-checklist { margin: 5px 1px 0; font-size: 11px; }
    .changes summary, .task-checklist summary { cursor: pointer; color: var(--muted); }
    .changes ul, .task-checklist ol { max-height: 16vh; overflow: auto; margin: 3px 0 0; padding: 0; list-style: none; }
    .changes li { display: flex; align-items: center; gap: 6px; padding: 2px 0; }
    .changes code { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .task-checklist li { display: grid; grid-template-columns: 12px minmax(0, 1fr); gap: 4px; padding: 2px 0; overflow-wrap: anywhere; }
    .task-check-status { color: var(--muted); text-align: center; }
    .task-checklist [data-status="in_progress"] .task-check-status { color: var(--focus); }
    .task-checklist [data-status="completed"] .task-check-status { color: var(--vscode-testing-iconPassed, #388a34); }
    .status { margin: 5px 2px 0; color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
    .thread { min-width: 0; overflow: auto; overflow-wrap: anywhere; padding: 8px 8px 5px; }
    .thread::-webkit-scrollbar, pre::-webkit-scrollbar { width: 7px; height: 7px; }
    .thread::-webkit-scrollbar-thumb, pre::-webkit-scrollbar-thumb { background: var(--vscode-scrollbarSlider-background, #93939366); }
    #empty { color: var(--muted); margin: 8px 2px; }
    .message { margin: 0 0 9px; }
    .message.user { background: var(--card); padding: 6px 8px; border-radius: 4px; }
    .message.system { padding: 4px 7px; border-left: 2px solid var(--vscode-notificationsWarningIcon-foreground, var(--line)); color: var(--muted); }
    .message-text { white-space: pre-wrap; }
    .message-text.markdown { white-space: normal; }
    .markdown > * { margin: 0 0 7px; }
    .markdown > :last-child { margin-bottom: 0; }
    .markdown h1, .markdown h2, .markdown h3, .markdown h4 { font-size: inherit; font-weight: 600; }
    .markdown ul, .markdown ol { padding-left: 21px; }
    .markdown li + li { margin-top: 3px; }
    .markdown blockquote { border-left: 2px solid var(--line); padding-left: 7px; color: var(--muted); }
    .markdown table { display: block; overflow: auto; border-collapse: collapse; }
    .markdown th, .markdown td { border: 1px solid var(--line); padding: 2px 5px; }
    code { font-family: var(--mono); font-size: .94em; }
    .markdown :not(pre) > code { border-radius: 2px; background: var(--vscode-textCodeBlock-background, var(--card)); padding: 1px 3px; }
    .markdown pre { padding: 6px 8px; max-width: 100%; overflow: auto; border-radius: 3px; background: var(--vscode-textCodeBlock-background, var(--card)); white-space: pre; }
    .tool { margin: 0 0 8px; border: 1px solid var(--line); border-radius: 4px; overflow: hidden; }
    .tool-header { display: flex; align-items: center; gap: 6px; padding: 4px 7px; background: var(--card); }
    .tool-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
    .tool-state { flex-shrink: 0; margin-left: auto; color: var(--muted); font-size: 11px; }
    .tool-dot { width: 6px; height: 6px; flex: 0 0 6px; border-radius: 50%; background: var(--muted); }
    .tool[data-status="running"] .tool-dot { background: var(--vscode-progressBar-background, #0078d4); }
    .tool[data-status="done"] .tool-dot { background: var(--vscode-testing-iconPassed, #388a34); }
    .tool[data-status="failed"] .tool-dot { background: var(--vscode-errorForeground, #a1260d); }
    .tool[data-review="pending"] .tool-dot, .tool[data-review="conflict"] .tool-dot { background: var(--vscode-notificationsWarningIcon-foreground, #bf8803); }
    .tool[data-review="applying"] .tool-dot { background: var(--vscode-progressBar-background, #0078d4); }
    .tool[data-review="applied"] .tool-dot, .tool[data-review="allowed"] .tool-dot { background: var(--vscode-testing-iconPassed, #388a34); }
    .tool[data-review="failed"] .tool-dot { background: var(--vscode-errorForeground, #a1260d); }
    .tool[data-review="rejected"] .tool-dot, .tool[data-review="cancelled"] .tool-dot { background: var(--muted); }
    .tool-path { display: block; margin: 0; padding: 5px 7px; background: var(--field); overflow-wrap: anywhere; }
    .tool-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; padding: 4px 7px; }
    .review-button { min-height: 22px; border: 1px solid var(--vscode-button-border, transparent); border-radius: 3px; padding: 1px 6px; color: var(--vscode-button-secondaryForeground, var(--vscode-foreground)); background: var(--vscode-button-secondaryBackground, var(--card)); font-size: 11px; }
    .review-button:hover:enabled { background: var(--vscode-button-secondaryHoverBackground, var(--card)); }
    .review-button.approve { background: var(--vscode-button-background, #0066b8); color: var(--vscode-button-foreground, #fff); }
    .review-button.approve:hover:enabled { background: var(--vscode-button-hoverBackground, #005eaa); }
    .composer { display: grid; gap: 5px; padding: 5px 7px 6px; border-top: 1px solid var(--line); min-width: 0; }
    .run-row { display: flex; align-items: center; gap: 6px; }
    .run-row p { flex: 1; color: var(--muted); font-size: 12px; }
    .stop { min-height: 24px; border: 1px solid var(--vscode-button-border, transparent); border-radius: 3px; padding: 2px 8px; color: var(--vscode-button-secondaryForeground, var(--vscode-foreground)); background: var(--vscode-button-secondaryBackground, var(--card)); }
    .stop:hover { background: var(--vscode-button-secondaryHoverBackground, var(--card)); }
    .field { min-width: 0; position: relative; border: 1px solid var(--vscode-input-border, var(--line)); border-radius: 4px; background: var(--field); }
    .field:focus-within { border-color: var(--focus); }
    textarea { display: block; width: 100%; min-height: 64px; max-height: 24vh; resize: vertical; padding: 7px 9px 28px; border: 0; outline: none; color: var(--vscode-input-foreground, var(--vscode-foreground)); background: transparent; }
    textarea::placeholder { color: var(--vscode-input-placeholderForeground, var(--muted)); }
    textarea:focus-visible { outline: none; }
    .send { position: absolute; right: 4px; bottom: 3px; }
    .footer { display: flex; align-items: center; gap: 6px; min-width: 0; }
    .context-picker { position: relative; flex: 0 0 auto; }
    .context-menu { position: absolute; z-index: 2; left: 0; bottom: calc(100% + 4px); min-width: 116px; padding: 3px; border: 1px solid var(--line); border-radius: 4px; background: var(--field); box-shadow: 0 2px 7px #0003; }
    .context-menu button { display: block; width: 100%; text-align: left; border: 0; padding: 4px 6px; background: transparent; }
    .context-menu button:hover, .context-menu button:focus-visible { background: var(--vscode-toolbar-hoverBackground, var(--card)); }
    .context-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; min-width: 0; }
    .context-chips.message-context { margin: 4px 0 1px; }
    .context-chip { display: inline-flex; align-items: center; gap: 4px; min-width: 0; max-width: 100%; border: 1px solid var(--line); border-radius: 4px; padding: 1px 4px; background: var(--card); color: var(--muted); font-size: 11px; }
    .context-chip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .context-chip button { flex: 0 0 auto; border: 0; margin: 0; padding: 0 2px; background: transparent; line-height: 15px; }
    .context-chip button:hover:enabled { background: var(--vscode-toolbar-hoverBackground, #80808024); }
    .model { width: 0; flex: 1; min-width: 0; height: 23px; padding: 1px 2px; border: 0; background: var(--surface); color: var(--muted); text-overflow: ellipsis; }
    .modes { display: inline-flex; flex: 0 0 auto; border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
    .modes button { padding: 1px 7px; border: 0; background: transparent; font-size: 11px; line-height: 17px; }
    .modes button:focus-visible { outline-offset: -2px; }
    .modes button[aria-pressed="true"] { background: var(--vscode-button-background, #0066b8); color: var(--vscode-button-foreground, #fff); }
    .permissions { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 2px 7px; color: var(--muted); font-size: 11px; }
    .permissions label { display: inline-flex; align-items: center; gap: 4px; cursor: pointer; }
    .permissions input { margin: 0; accent-color: var(--vscode-checkbox-selectBackground, var(--focus)); }
  </style>
</head>
<body>
  <header class="overview">
    <div class="session">
      <div class="session-top">
        <button id="task-toggle" class="task-title" type="button" aria-expanded="false" aria-controls="task-detail" disabled>
          <span id="task-chevron" class="chevron" aria-hidden="true" hidden></span><span id="task-name">Новая задача</span>
        </button>
        <button id="refresh" class="icon-button" type="button" title="Обновить доступ и квоту" aria-label="Обновить доступ и квоту">↻</button>
        <button id="reset" class="icon-button" type="button" title="Новый чат" aria-label="Новый чат" disabled>+</button>
      </div>
      <p id="task-detail" class="task-detail" hidden></p>
      <div id="task-context" class="context-chips message-context" aria-label="Контекст задачи" hidden></div>
      <div id="quota" class="quota" hidden>
        <span id="used"></span><progress id="meter" aria-label="Израсходовано от квоты токенов" max="100" value="0"></progress><span id="limit"></span>
      </div>
      <details id="task-checklist" class="task-checklist" hidden>
        <summary id="task-checklist-title">Задачи (0/0)</summary>
        <ol id="task-checklist-items"></ol>
      </details>
      <details id="changes" class="changes" hidden>
        <summary id="changes-title">Правки (0)</summary>
        <ul id="changes-list"></ul>
      </details>
    </div>
    <p id="status" class="status" role="status">Проверяю доступ…</p>
  </header>
  <section id="thread" class="thread" aria-label="Переписка" tabindex="0">
    <p id="empty">Опиши задачу для проекта.</p>
    <div id="messages"></div>
  </section>
  <form id="composer" class="composer">
    <div id="run-row" class="run-row" hidden>
      <p role="status">В работе…</p><button id="stop" class="stop" type="button">Остановить</button>
    </div>
    <div id="attachments" class="context-chips" aria-label="Прикреплённый контекст" hidden></div>
    <div class="field">
      <textarea id="prompt" rows="2" maxlength="20000" placeholder="Напиши запрос…" aria-label="Сообщение" disabled></textarea>
      <button id="send" class="icon-button send" type="submit" title="Отправить (Enter)" aria-label="Отправить" aria-keyshortcuts="Enter Control+Enter Meta+Enter" disabled>↑</button>
    </div>
    <div class="footer">
      <div class="context-picker">
        <button id="context-toggle" class="icon-button" type="button" title="Добавить контекст" aria-label="Добавить контекст" aria-controls="context-menu" aria-expanded="false" disabled>@</button>
        <div id="context-menu" class="context-menu" role="group" aria-label="Тип контекста" hidden>
          <button type="button" data-context="file">Файл</button>
          <button type="button" data-context="selection">Выделение</button>
          <button type="button" data-context="task">Задание</button>
        </div>
      </div>
      <select id="model" class="model" aria-label="Модель" disabled><option value="">Модель</option></select>
      <div id="modes" class="modes" role="group" aria-label="Режим работы">
        <button type="button" data-mode="plan" aria-pressed="false" title="План и чтение файлов">План</button>
        <button type="button" data-mode="edit" aria-pressed="true" title="Предлагать правки через diff">Правки</button>
      </div>
    </div>
    <div class="permissions" role="group" aria-label="Разрешения">
      <label><input id="auto-read" type="checkbox" checked> Авторазрешение чтения</label>
      <span>Правки с подтверждением</span>
    </div>
  </form>
  <script nonce="${nonce}">
    const vscode = acquireVsCodeApi();
    const byId = id => document.getElementById(id);
    const model = byId('model');
    const prompt = byId('prompt');
    const thread = byId('thread');
    const messages = byId('messages');
    const send = byId('send');
    const refresh = byId('refresh');
    const reset = byId('reset');
    const composer = byId('composer');
    const contextToggle = byId('context-toggle');
    const contextMenu = byId('context-menu');
    const attachments = byId('attachments');
    const taskToggle = byId('task-toggle');
    const taskDetail = byId('task-detail');
    const modes = byId('modes').querySelectorAll('button');
    const autoReadInput = byId('auto-read');
    const changes = byId('changes');
    const changesList = byId('changes-list');
    const taskChecklist = byId('task-checklist');
    const checklistItems = byId('task-checklist-items');
    const counts = new Intl.NumberFormat('ru-RU');
    const compact = new Intl.NumberFormat('ru-RU', { notation: 'compact', maximumFractionDigits: 1 });
    const toolNames = {
      read_file: 'Чтение файла', list_files: 'Список файлов', write_file: 'Предложение правки',
      list_tasks: 'Список задач', update_tasks: 'Обновление задач', load_skill: 'Загрузка skill', search_docs: 'Документация · MCP',
    };
    const toolStates = { running: 'В работе', done: 'Готово', failed: 'Ошибка', stopped: 'Остановлено' };
    const taskStates = {
      pending: ['○', 'Ожидает'], in_progress: ['◐', 'В работе'], completed: ['✓', 'Выполнена'],
    };
    const reviewStates = {
      pending: 'Нужно решение', applying: 'Применяется', allowed: 'Разрешено', applied: 'Применено',
      rejected: 'Отклонено', cancelled: 'Отменено', conflict: 'Файл изменился', failed: 'Ошибка',
    };
    const toolRows = new Map();
    const pendingRows = new Set();
    const appliedRows = new Map();
    let access = null;
    let busy = false;
    let refreshing = true;
    let submitted = '';
    let task = '';
    let streaming = null;
    let autoRead = true;
    let mode = vscode.getState()?.mode === 'plan' ? 'plan' : 'edit';

    function updateControls() {
      const available = !!access?.models.length;
      model.disabled = busy || !available;
      contextToggle.disabled = busy || !available;
      if (contextToggle.disabled) toggleContext(false);
      for (const button of attachments.querySelectorAll('button')) button.disabled = busy;
      model.title = model.value;
      prompt.disabled = !available;
      const requireReadApproval = access?.agent_policy?.require_read_approval === true;
      const allowEdits = access?.agent_policy?.allow_edits !== false;
      autoReadInput.disabled = !available || requireReadApproval;
      autoReadInput.checked = autoRead && !requireReadApproval;
      if (!allowEdits) mode = 'plan';
      send.disabled = busy || !available || !model.value || !prompt.value.trim();
      byId('run-row').hidden = !busy;
      refresh.disabled = busy || refreshing;
      reset.disabled = !busy && !task && !messages.childElementCount && taskChecklist.hidden;
      byId('empty').hidden = !!task || !!messages.childElementCount || !available;
      for (const button of modes) {
        button.disabled = busy || (!allowEdits && button.dataset.mode === 'edit');
        button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
      }
      for (const row of pendingRows) {
        for (const button of row.decisions) button.disabled = !busy || row.decisionSent;
      }
    }

    function updateAccess(value, message, preferredModel) {
      const previous = preferredModel || model.value || vscode.getState()?.model;
      access = value;
      refreshing = false;
      model.replaceChildren();
      for (const name of access?.models || []) {
        const option = document.createElement('option');
        option.value = option.textContent = name;
        model.append(option);
      }
      if (access?.models.includes(previous)) model.value = previous;
      if (!model.options.length) model.add(new Option('Модель', ''));
      const used = access?.tokens_used;
      const limit = access?.token_limit;
      const duration = access?.window_hours;
      const hasQuota = Number.isFinite(used) && Number.isFinite(limit) && limit > 0;
      const quota = byId('quota');
      quota.hidden = !hasQuota;
      if (hasQuota) {
        quota.title = counts.format(used) + ' из ' + counts.format(limit) + ' токенов'
          + (Number.isFinite(duration) ? ' за ' + counts.format(duration) + ' ч' : '');
        byId('used').textContent = compact.format(used);
        byId('limit').textContent = compact.format(limit);
        byId('meter').value = Math.min(100, Math.max(0, used / limit * 100));
        byId('meter').setAttribute('aria-valuetext', quota.title);
      }
      const status = byId('status');
      status.textContent = message || (hasQuota && used >= limit ? 'Лимит токенов исчерпан.' : '');
      status.hidden = !status.textContent;
    }

    function setTask(text) {
      task = text;
      taskToggle.disabled = !task;
      taskToggle.setAttribute('aria-expanded', 'false');
      byId('task-chevron').hidden = !task;
      byId('task-name').textContent = task ? task.replace(/\\s+/g, ' ') : 'Новая задача';
      taskDetail.textContent = task;
      taskDetail.hidden = true;
    }

    function drawTasks(value) {
      const tasks = Array.isArray(value) ? value : [];
      const completed = tasks.filter(task => task.status === 'completed').length;
      byId('task-checklist-title').textContent = 'Задачи (' + completed + '/' + tasks.length + ')';
      taskChecklist.hidden = !tasks.length;
      if (!tasks.length) taskChecklist.open = false;
      checklistItems.replaceChildren();
      for (const task of tasks) {
        const row = document.createElement('li');
        row.dataset.status = task.status;
        const status = document.createElement('span');
        status.className = 'task-check-status';
        const [symbol, label] = taskStates[task.status];
        status.textContent = symbol;
        status.title = label;
        status.setAttribute('role', 'img');
        status.setAttribute('aria-label', label);
        const title = document.createElement('span');
        title.textContent = task.title;
        row.append(status, title);
        checklistItems.append(row);
      }
    }

    function drawMessage(message) {
      if (message.role === 'user' && !task) {
        setTask(message.text);
        drawAttachments(byId('task-context'), message.contexts, false);
        streaming = null;
        return;
      }
      const article = document.createElement('article');
      article.classList.add('message', message.role);
      article.setAttribute('aria-label', ({ user: 'Ты', assistant: 'Pi', system: 'Статус' })[message.role]);
      article.hidden = !message.text;
      const body = document.createElement('div');
      body.className = 'message-text';
      if (message.html) {
        body.classList.add('markdown');
        body.innerHTML = message.html;
      } else body.textContent = message.text;
      article.append(body);
      if (message.contexts?.length) {
        const contexts = document.createElement('div');
        contexts.className = 'context-chips message-context';
        contexts.setAttribute('aria-label', 'Контекст сообщения');
        drawAttachments(contexts, message.contexts, false);
        article.append(contexts);
      }
      messages.append(article);
      streaming = message.role === 'assistant' && !message.html ? body : null;
    }

    function drawAttachments(container, values, removable) {
      container.replaceChildren();
      for (const attachment of values || []) {
        const chip = document.createElement('span');
        chip.className = 'context-chip';
        const label = document.createElement('span');
        label.textContent = label.title = attachment.label;
        chip.append(label);
        if (removable) {
          const remove = document.createElement('button');
          remove.type = 'button';
          remove.textContent = '×';
          remove.setAttribute('aria-label', 'Удалить ' + attachment.label);
          remove.addEventListener('click', () => vscode.postMessage({ type: 'removeContext', id: attachment.id }));
          chip.append(remove);
        }
        container.append(chip);
      }
      container.hidden = !container.childElementCount;
    }

    function toggleContext(open) {
      contextMenu.hidden = !open;
      contextToggle.setAttribute('aria-expanded', String(open));
    }

    function reviewButton(label, title, action, primary = false) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = primary ? 'review-button approve' : 'review-button';
      button.textContent = label;
      button.title = title;
      button.addEventListener('click', action);
      return button;
    }

    function postReview(id, action) {
      vscode.postMessage({ type: 'reviewAction', id, action });
    }

    function updateApplied(review) {
      let row = appliedRows.get(review.id);
      if (review.state === 'applied') {
        if (!row) {
          const element = document.createElement('li');
          const path = document.createElement('code');
          const preview = reviewButton('Diff', 'Открыть сравнение', () => postReview(review.id, 'preview'));
          element.append(path, preview);
          changesList.append(element);
          row = { element, path, preview };
          appliedRows.set(review.id, row);
        }
        row.path.textContent = row.path.title = review.path || 'Правка';
        row.preview.hidden = !review.hasDiff;
      } else if (row) {
        row.element.remove();
        appliedRows.delete(review.id);
      }
      byId('changes-title').textContent = 'Правки (' + counts.format(appliedRows.size) + ')';
      changes.hidden = !appliedRows.size;
    }

    function drawReview(row, tool, review) {
      const previous = row.review;
      row.review = review;
      const finishedRead = review.state === 'allowed' && tool.status !== 'running';
      row.element.dataset.review = finishedRead ? tool.status : review.state;
      const label = finishedRead ? toolStates[tool.status] : reviewStates[review.state];
      if (label !== row.state.textContent) row.state.textContent = label;
      if (previous?.id === review.id && previous.state === review.state && previous.hasDiff === review.hasDiff && previous.path === review.path) return;
      const restoreFocus = document.hasFocus() && row.actions.contains(document.activeElement);
      row.actions.replaceChildren();
      row.decisions = [];
      row.decisionSent = false;
      pendingRows.delete(row);
      if (review.hasDiff) {
        row.actions.append(reviewButton('Diff', 'Открыть сравнение', () => postReview(review.id, 'preview')));
      }
      if (review.state === 'pending') {
        const decide = action => {
          if (!busy || row.decisionSent || row.review?.state !== 'pending') return;
          row.decisionSent = true;
          updateControls();
          postReview(review.id, action);
        };
        const edit = tool.name === 'write_file' || review.hasDiff;
        row.decisions = [
          reviewButton(edit ? 'Применить' : 'Разрешить', edit ? 'Применить правку' : 'Разрешить чтение', () => decide('approve'), true),
          reviewButton('Отклонить', 'Отклонить запрос', () => decide('reject')),
        ];
        row.actions.append(...row.decisions);
        pendingRows.add(row);
      }
      row.actions.hidden = !row.actions.childElementCount;
      if (restoreFocus) row.state.focus({ preventScroll: true });
      updateApplied(review);
    }

    function drawTool(tool) {
      let row = toolRows.get(tool.id);
      if (!row) {
        streaming = null;
        const element = document.createElement('div');
        element.className = 'tool';
        const header = document.createElement('div');
        header.className = 'tool-header';
        const dot = document.createElement('span');
        dot.className = 'tool-dot';
        dot.setAttribute('aria-hidden', 'true');
        const label = document.createElement('span');
        label.className = 'tool-label';
        label.textContent = toolNames[tool.name] || tool.name;
        const state = document.createElement('span');
        state.className = 'tool-state';
        state.setAttribute('role', 'status');
        state.tabIndex = -1;
        header.append(dot, label, state);
        const path = document.createElement('code');
        path.className = 'tool-path';
        const actions = document.createElement('div');
        actions.className = 'tool-actions';
        actions.hidden = true;
        element.append(header, path, actions);
        messages.append(element);
        row = { element, state, path, actions };
        toolRows.set(tool.id, row);
      }
      row.element.dataset.status = tool.status;
      const review = tool.review || row.review;
      row.path.textContent = review?.path || tool.path || '';
      row.path.hidden = !row.path.textContent;
      if (review) drawReview(row, tool, review);
      else row.state.textContent = toolStates[tool.status];
    }

    function clearThread() {
      setTask('');
      drawAttachments(byId('task-context'), [], false);
      drawTasks([]);
      toolRows.clear();
      pendingRows.clear();
      appliedRows.clear();
      messages.replaceChildren();
      changesList.replaceChildren();
      byId('changes-title').textContent = 'Правки (0)';
      changes.open = false;
      changes.hidden = true;
      streaming = null;
    }

    window.addEventListener('message', ({ data }) => {
      const follow = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 48;
      if (data.type === 'snapshot') {
        updateAccess(data.access, data.message, data.preferredModel);
        refreshing = data.message === 'Проверяю доступ…';
        busy = data.busy;
        autoRead = data.autoRead !== false;
        clearThread();
        drawTasks(data.tasks);
        drawAttachments(attachments, data.attachments, true);
        for (const entry of data.messages) {
          if (entry.kind === 'tool') drawTool(entry);
          else drawMessage(entry);
        }
      } else if (data.type === 'access') updateAccess(data.access, data.message);
      else if (data.type === 'tasks') drawTasks(data.tasks);
      else if (data.type === 'attachments') drawAttachments(attachments, data.attachments, true);
      else if (data.type === 'message') {
        if (data.message.role === 'user' && submitted === data.message.text) {
          if (prompt.value.trim() === submitted) prompt.value = '';
          submitted = '';
        }
        drawMessage(data.message);
      }
      else if (data.type === 'tool') drawTool(data.tool);
      else if (data.type === 'delta' && streaming) {
        streaming.append(document.createTextNode(data.text));
        streaming.parentElement.hidden = false;
      } else if (data.type === 'render' && streaming) {
        streaming.classList.add('markdown');
        streaming.innerHTML = data.html;
        streaming = null;
      } else if (data.type === 'busy') busy = data.busy;
      else if (data.type === 'policy' && typeof data.autoRead === 'boolean') autoRead = data.autoRead;
      else if (data.type === 'clear') {
        clearThread();
        drawAttachments(attachments, [], true);
        submitted = '';
        prompt.value = '';
      }
      updateControls();
      if (follow) thread.scrollTop = thread.scrollHeight;
    });

    taskToggle.addEventListener('click', () => {
      const expanded = taskToggle.getAttribute('aria-expanded') === 'true';
      taskToggle.setAttribute('aria-expanded', String(!expanded));
      taskDetail.hidden = expanded;
    });
    for (const button of modes) button.addEventListener('click', () => {
      mode = button.dataset.mode;
      vscode.setState({ mode, model: model.value });
      updateControls();
    });
    prompt.addEventListener('input', updateControls);
    prompt.addEventListener('keydown', event => {
      if (!event.isComposing && event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        if (!send.disabled) composer.requestSubmit();
      }
    });
    model.addEventListener('change', () => {
      vscode.setState({ mode, model: model.value });
      updateControls();
    });
    contextToggle.addEventListener('click', () => {
      toggleContext(contextMenu.hidden);
      if (!contextMenu.hidden) contextMenu.querySelector('button').focus();
    });
    contextMenu.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      toggleContext(false);
      contextToggle.focus();
    });
    document.addEventListener('pointerdown', event => {
      if (!contextMenu.hidden && !contextMenu.contains(event.target) && !contextToggle.contains(event.target)) toggleContext(false);
    });
    for (const button of contextMenu.querySelectorAll('button')) button.addEventListener('click', () => {
      toggleContext(false);
      prompt.focus();
      vscode.postMessage({ type: 'attachContext', kind: button.dataset.context });
    });
    autoReadInput.addEventListener('change', () => {
      autoRead = autoReadInput.checked;
      vscode.postMessage({ type: 'setAutoRead', autoRead });
    });
    composer.addEventListener('submit', event => {
      event.preventDefault();
      if (send.disabled) return;
      submitted = prompt.value.trim();
      vscode.postMessage({ type: 'prompt', prompt: submitted, model: model.value, mode });
    });
    byId('stop').addEventListener('click', () => vscode.postMessage({ type: 'stop' }));
    reset.addEventListener('click', () => vscode.postMessage({ type: 'reset' }));
    refresh.addEventListener('click', () => {
      refreshing = true;
      updateControls();
      vscode.postMessage({ type: 'refresh' });
    });
    updateControls();
    vscode.postMessage({ type: 'ready' });
  </script>
</body>
</html>`;
}
