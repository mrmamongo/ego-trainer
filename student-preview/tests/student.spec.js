import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';

const tasks = [
  { id: 'V01', task_id: 'V01', title: 'Первая переменная', block: 'variables', slug: 'v01', level: 'start', version: '1.0.0', project_id: 'python', project_name: 'Python с нуля', project_order: 0, folder_id: 'variables', folder_name: 'Переменные', folder_order: 0, theory: ['v-assignment'] },
  { id: 'V02', task_id: 'V02', title: 'Переменные и типы', block: 'variables', slug: 'v02', level: 'start', version: '1.0.0', project_id: 'python', project_name: 'Python с нуля', project_order: 0, folder_id: 'variables', folder_name: 'Переменные', folder_order: 0, theory: ['v-assignment'] },
  { id: 'V03', task_id: 'V03', title: 'Изменяем значение', block: 'variables', slug: 'v03', level: 'start', version: '1.0.0', project_id: 'python', project_name: 'Python с нуля', project_order: 0, folder_id: 'variables', folder_name: 'Переменные', folder_order: 0, theory: [] },
  { id: 'F2', task_id: 'F2', title: 'Аргументы функции', block: 'functions', slug: 'f2', level: 'base', version: '1.0.0', project_id: 'python', project_name: 'Python с нуля', project_order: 0, folder_id: 'functions', folder_name: 'Функции', folder_order: 1, theory: [] },
  { id: 'F10', task_id: 'F10', title: 'Возвращаем результат', block: 'functions', slug: 'f10', level: 'base', version: '1.0.0', project_id: 'python', project_name: 'Python с нуля', project_order: 0, folder_id: 'functions', folder_name: 'Функции', folder_order: 1, theory: [] },
  { id: 'XL-A02', task_id: 'XL-A02', title: 'Сообщения в пределах бюджета', block: 'xl_a', slug: 'xl-a02', level: 'project', version: '1.0.0', project_id: 'xl', project_name: 'XL-A', project_order: 1, folder_id: 'xl_a', folder_name: 'Продуктовые задачи', folder_order: 0, theory: [] },
];
const lesson = { id: 'v-assignment', title: 'Знак = — это команда записи', block: 'variables', project_id: 'python', folder_id: 'variables', order: 1, version: '1.0.0', content_hash: 'hash' };
const lessonBody = `# Знак = — это команда записи\n\n**Переменная** — это имя для значения.\n\n| Строка | x |\n|---|---|\n| 1 | 5 |\n\n## Проверь себя\n\nЧто будет после \`x = 7\`?\n\n<details><summary>Ответ</summary>\n\nВ переменной останется \`7\`. Перейди к [следующей задаче](task:V03).\n\n</details>`;
const egorProgress = [
  { task_id: 'V01', version: '1.0.0', status: 'passed', solution_hash: 'h1', attempts: 1, passed_tests: 3, total_tests: 3, last_run_at: '2026-10-23T10:00:00Z' },
  { task_id: 'V02', version: '1.0.0', status: 'passed', solution_hash: 'h2', attempts: 2, passed_tests: 3, total_tests: 3, last_run_at: '2026-10-24T07:00:00Z' },
  { task_id: 'V03', version: '1.0.0', status: 'failed', solution_hash: 'h3', attempts: 1, passed_tests: 1, total_tests: 3, last_run_at: '2026-10-24T07:10:00Z' },
  { task_id: 'F2', version: '1.0.0', status: 'partial', solution_hash: 'h4', attempts: 1, passed_tests: 2, total_tests: 4, last_run_at: '2026-10-24T07:20:00Z' },
  { task_id: 'XL-A02', version: '0.9.0', status: 'passed', solution_hash: 'old', attempts: 1, passed_tests: 3, total_tests: 3, last_run_at: '2026-10-22T07:20:00Z' },
];
const activityWindow = { start_date: '2025-10-25', end_date: '2026-10-24' };
const egorActivity = { ...activityWindow, days: [
  { date: '2025-10-25', checks: 5 },
  { date: '2026-10-22', checks: 1 },
  { date: '2026-10-23', checks: 2 },
  { date: '2026-10-24', checks: 21 },
] };

async function mockApi(page, { username = 'Егор', role = 'student', progress = egorProgress, activity = egorActivity } = {}) {
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== 'http://127.0.0.1:7100') return route.continue();
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/providers') return json({ local: true, registration: true, forgejo: true });
    if (path === '/auth/login' && request.method() === 'POST') return json({ access_token: 'test-token' });
    if (path === '/auth/me') return json({ id: 'egor', username, role });
    if (path === '/tasks') return json(tasks);
    if (path === '/projects') return json([{ id: 'python', name: 'Python с нуля', order: 0 }, { id: 'xl', name: 'XL-A', order: 1 }]);
    const taskMatch = path.match(/^\/tasks\/([^/]+)$/);
    if (taskMatch) {
      const id = decodeURIComponent(taskMatch[1]);
      const task = tasks.find((item) => item.id === id);
      return task ? json({ ...task, statement_md: `# ${task.title}\n\nНапиши функцию и проверь пример.\n\n\`\`\`python\nx = 5\nx = 7\n\`\`\``, stub_py: 'def solution():\n    pass', solution_py: '' }) : json({ detail: 'Not found' }, 404);
    }
    const hintsMatch = path.match(/^\/tasks\/([^/]+)\/hints$/);
    if (hintsMatch) return json({ hints: [{ level: 1, title: 'Начни с примера', content: 'Посмотри, **как меняется значение**.' }, { level: 2, title: 'Проверь порядок', content: 'Строки выполняются сверху вниз.' }] });
    if (path === '/progress/me') return json(progress);
    if (path === '/progress/me/activity') {
      expect(request.headers().authorization).toBe('Bearer test-token');
      return json(activity);
    }
    if (path === '/progress/me/understanding') return json([{ task_id: 'V01', version: '1.0.0', solution_hash: 'h1', understanding: 'confirmed', created_at: '2026-10-23T10:10:00Z' }]);
    if (path === '/progress/me/breakdown') return json({ detail: 'Not found' }, 404);
    if (path === '/ai/me') return json({ enabled: true, defense_required: true, available: true, reason: 'available', balance_usd: '5' });
    if (path === '/lessons') return json([lesson]);
    if (path === '/lessons/v-assignment') return json({ ...lesson, body_md: lessonBody });
    if (path === '/extension/latest') return json({ version: '0.2.1', download_url: '/extension/download' });
    return route.continue();
  });
  return errors;
}

async function signIn(page) {
  await page.addInitScript(() => localStorage.setItem('ego_student_token', 'test-token'));
}

async function expectNoOverflow(page) {
  const dimensions = await page.evaluate(() => ({ width: window.innerWidth, scroll: document.documentElement.scrollWidth }));
  expect(dimensions.scroll).toBeLessThanOrEqual(dimensions.width);
}

const calendarDateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'long', timeZone: 'UTC' });
function calendarDetail(date, checks) {
  return `${calendarDateFormat.format(new Date(`${date}T00:00:00Z`))} · ${checks}`;
}

test('browser sign-in for VS Code confirms the current account without loading the course', async ({ page }) => {
  const errors = await mockApi(page);
  const state = 's'.repeat(43);
  const ticket = 't'.repeat(43);
  const callback = `vscode://ego-trainer.ego-trainer/auth/forgejo/callback?windowId=14&state=${state}&ticket=${ticket}`;
  let catalogRequests = 0;
  let completionRequests = 0;
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (/^\/(tasks|projects|progress|lessons)(\/|$)/.test(path)) catalogRequests++;
  });
  await page.route('**/auth/editor/complete', async (route) => {
    completionRequests++;
    expect(route.request().method()).toBe('POST');
    expect(route.request().headers().authorization).toBe('Bearer test-token');
    expect(route.request().postDataJSON()).toEqual({ state });
    await route.fulfill({ json: { callback_url: callback } });
  });

  await page.goto(`/student?editor_login=${state}`);
  const login = async () => {
    await expect(page.getByRole('heading', { name: 'Войти в Cogito для VS Code' })).toBeVisible();
    await page.getByLabel('Логин').fill('egor');
    await page.getByLabel('Пароль').fill('password');
    await page.getByRole('button', { name: 'Войти →' }).click();
  };
  const approve = page.getByRole('button', { name: 'Подключить VS Code как Егор' });
  await login();
  await expect(approve).toBeVisible();
  expect(completionRequests).toBe(0);
  await page.getByRole('button', { name: 'Сменить аккаунт' }).click();
  expect(await page.evaluate(() => localStorage.getItem('ego_student_token'))).toBeNull();
  await login();
  await approve.click();
  await expect(page.getByRole('link', { name: 'Открыть VS Code' })).toHaveAttribute('href', callback);
  await expect(page.locator('#dashboard')).toBeHidden();
  expect(new URL(page.url()).searchParams.get('editor_login')).toBe(state);
  expect(completionRequests).toBe(1);
  expect(catalogRequests).toBe(0);
  expect(errors).toEqual([]);
});

test('browser sign-in for VS Code rejects a callback with unexpected parameters', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  const state = 's'.repeat(43);
  const ticket = 't'.repeat(43);
  await page.route('**/auth/editor/complete', (route) => route.fulfill({ json: {
    callback_url: `vscode-insiders://ego-trainer.ego-trainer/auth/forgejo/callback?state=${state}&ticket=${ticket}&token=test-token`,
  } }));
  await page.goto(`/student?editor_login=${state}`);
  await page.getByRole('button', { name: 'Подключить VS Code как Егор' }).click();
  await expect(page.getByRole('alert')).toContainText('Не удалось проверить ссылку возврата.');
  await expect(page.locator('#editor-login-return')).not.toHaveAttribute('href');
});

const vibeAccess = {
  enabled: true, granted: true, has_key: false, base_url: 'https://models.example.test/v1',
  models: ['pilot/coding-model'], token_limit: 100000, tokens_used: 1200, window_hours: 24,
};

test('vibe direct link checks access without requiring the course catalog', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  let catalogRequests = 0;
  let keyRequests = 0;
  await page.route(/\/(tasks|progress\/me)$/, (route) => {
    catalogRequests++;
    return route.fulfill({ status: 503, json: { detail: 'Catalog unavailable' } });
  });
  await page.route('**/vibe/access', async (route) => {
    expect(route.request().headers().authorization).toBe('Bearer test-token');
    await route.fulfill({ json: { ...vibeAccess, granted: false } });
  });
  await page.route('**/vibe/key', (route) => {
    keyRequests++;
    return route.fulfill({ status: 403 });
  });
  await page.goto('/student?view=vibe');
  await expect(page.getByRole('heading', { name: 'Вайбкодинг' })).toBeVisible();
  await expect(page.getByText('За доступом обратись к наставнику.', { exact: false })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Получить API-ключ' })).toHaveCount(0);
  expect(catalogRequests).toBe(0);
  expect(keyRequests).toBe(0);
});

test('vibe reveals the API key on demand and clears it on navigation and logout', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  const secret = 'vibe-test-secret';
  let keyRequests = 0;
  await page.route('**/vibe/access', (route) => route.fulfill({ json: { ...vibeAccess, has_key: keyRequests > 0 } }));
  await page.route('**/vibe/key', async (route) => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().headers().authorization).toBe('Bearer test-token');
    keyRequests++;
    await route.fulfill({ json: { api_key: secret } });
  });
  await page.goto('/student');
  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();
  await page.getByRole('link', { name: 'Вайбкодинг' }).click();
  await expect(page.getByText('https://models.example.test/v1')).toBeVisible();
  await expect(page.getByText('pilot/coding-model')).toBeVisible();
  await expect(page.getByText('24 ч', { exact: true })).toBeVisible();
  await expect(page.getByText(/100\s*000 токенов/)).toBeVisible();
  await expect(page.getByText(/1\s*200 токенов/)).toBeVisible();
  expect(keyRequests).toBe(0);
  await page.getByRole('button', { name: 'Получить API-ключ' }).click();
  const key = page.getByRole('textbox', { name: 'API-ключ', exact: true });
  await expect(key).toHaveValue(secret);
  expect(await key.getAttribute('value')).toBeNull();
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).not.toContain(secret);
  await page.evaluate(() => {
    window.vibeClipboard = '';
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: {
      writeText: async (value) => { window.vibeClipboard = value; },
    } });
  });
  await page.getByRole('button', { name: 'Копировать', exact: true }).click();
  await expect(page.getByText('API-ключ скопирован.')).toBeVisible();
  expect(await page.evaluate(() => window.vibeClipboard)).toBe(secret);
  await page.evaluate(() => { delete window.vibeClipboard; });

  const formerField = await key.elementHandle();
  await page.getByRole('link', { name: 'Cogito — личный кабинет' }).click();
  await expect(page).toHaveURL('/student');
  expect(await formerField.evaluate((element) => element.value)).toBe('');
  await page.goBack();
  await expect(page.getByRole('button', { name: 'Показать API-ключ' })).toBeVisible();
  await expect(key).toHaveCount(0);
  await page.getByRole('button', { name: 'Показать API-ключ' }).click();
  await expect(key).toHaveValue(secret);
  const logoutField = await key.elementHandle();
  await page.getByRole('button', { name: 'Выйти из аккаунта' }).click();
  expect(await logoutField.evaluate((element) => element.value)).toBe('');
  await expect(page.getByRole('heading', { name: 'Рад тебя видеть!' })).toBeVisible();
});

test('vibe ignores a pending key response after leaving the view', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  await page.route('**/vibe/access', (route) => route.fulfill({ json: vibeAccess }));
  let releaseKey;
  const pendingKey = new Promise((resolve) => { releaseKey = resolve; });
  await page.route('**/vibe/key', async (route) => {
    await pendingKey;
    await route.fulfill({ json: { api_key: 'late-test-secret' } }).catch(() => {});
  });
  await page.goto('/student?view=vibe');
  const firstKeyRequest = page.waitForRequest('**/vibe/key');
  await page.getByRole('button', { name: 'Получить API-ключ' }).click();
  await firstKeyRequest;
  await page.getByRole('link', { name: 'Cogito — личный кабинет' }).click();
  await expect(page).toHaveURL('/student');
  await page.getByRole('link', { name: 'Вайбкодинг' }).click();
  releaseKey();
  await expect(page.getByRole('button', { name: 'Получить API-ключ' })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'API-ключ', exact: true })).toHaveCount(0);
});

test('guest sees friendly login and opens the private dashboard after signing in', async ({ page }) => {
  const errors = await mockApi(page);
  const activityRequests = [];
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/progress/me/activity') activityRequests.push(request);
  });
  await page.goto('/student');
  await expect(page.getByRole('heading', { name: 'Рад тебя видеть!' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Админка', exact: true })).toHaveCount(0);
  await page.screenshot({ path: 'test-results/guest-desktop.png', fullPage: true });
  await page.setViewportSize({ width: 375, height: 812 });
  await expectNoOverflow(page);
  await page.screenshot({ path: 'test-results/guest-mobile.png', fullPage: true });
  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toHaveCount(0);
  expect(activityRequests).toHaveLength(0);
  await page.getByLabel('Логин').fill('egor');
  await page.getByLabel('Пароль').fill('password');
  await page.getByRole('button', { name: 'Войти →' }).click();
  await expect(page).toHaveURL('/student');
  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();
  await expect(page.getByRole('group', { name: 'Календарь проверок' })).toBeVisible();
  expect(activityRequests).toHaveLength(1);
  await page.getByRole('button', { name: 'Выйти из аккаунта' }).click();
  await expect(page.getByRole('heading', { name: 'Рад тебя видеть!' })).toBeVisible();
  await expect(page.locator('button[data-date]')).toHaveCount(0);
  expect(errors).toEqual([]);
});

for (const role of ['student', 'mentor', 'admin']) {
  test(`admin panel navigation for ${role}`, async ({ page }) => {
    await mockApi(page, { role });
    await signIn(page);
    await page.goto('/student');
    await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();

    const panel = page.getByRole('link', { name: 'Админка', exact: true });
    if (role === 'admin') {
      await expect(panel).toBeVisible();
      await expect(panel).toHaveAttribute('href', '/panel?from=student');
      await page.setViewportSize({ width: 320, height: 780 });
      await expect(panel).toBeVisible();
      await expectNoOverflow(page);
      const brand = await page.locator('.brand-copy strong').boundingBox();
      const theme = await page.locator('#theme-toggle').boundingBox();
      expect(brand.x + brand.width).toBeLessThanOrEqual(theme.x);
      await page.getByRole('button', { name: 'Выйти из аккаунта' }).click();
    }
    await expect(panel).toHaveCount(0);
  });
}

test('the cabinet session opens the panel and saves agent settings for a student', async ({ page }) => {
  const errors = await mockApi(page, { role: 'admin' });
  const shell = await readFile(new URL('../../ego_server/static/admin.html', import.meta.url), 'utf8');
  const modelAccess = {
    configured: true, enabled: true, models: ['mock/small'], model_options: ['mock/small', 'mock/large'],
    token_limit: 100, tokens_used: 15, window: '24h', has_key: true, reset_at: '2026-03-01T10:00:00Z',
  };
  const agentBehavior = {
    instructions: '', require_read_approval: false, allow_edits: true, allow_skills: true, allow_docs_mcp: true,
  };
  await page.route('**/panel?from=student', route => route.fulfill({ body: shell, contentType: 'text/html; charset=utf-8' }));
  await page.route('**/auth/panel-session', route => {
    expect(route.request().headers().authorization).toBe('Bearer test-token');
    return route.fulfill({ json: { user_id: 'egor', username: 'Егор', role: 'admin' } });
  });
  await page.route('**/admin/users/lena/account', route => route.fulfill({ json: {
    id: 'lena', username: 'Лена', role: 'student', status: 'active', sessions: [],
    identity: null, approval: null, local_enabled: false, forgejo_enabled: true,
  } }));
  await page.route('**/admin/learning/students/lena/policy', route => route.fulfill({ json: {
    policy: agentBehavior, profiles: [], personal: false,
  } }));
  await page.route('**/admin/users', route => route.fulfill({ json: [{
    student_id: 'lena', username: 'Лена', role: 'student',
    tasks_total: 0, tasks_passed: 0, tasks_partial: 0, tasks_failed: 0,
  }] }));
  await page.route('**/progress/lena', route => route.fulfill({ json: [] }));
  await page.route('**/admin/vibe/students/lena/access', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: modelAccess });
    const body = route.request().postDataJSON();
    expect(body).toEqual({ enabled: true, models: ['mock/small', 'mock/large'], token_limit: 200, window_hours: 48 });
    return route.fulfill({ json: { ...modelAccess, ...body, window: '48h' } });
  });
  await page.route('**/admin/vibe/students/lena/behavior', route => {
    if (route.request().method() === 'GET') return route.fulfill({ json: agentBehavior });
    const body = route.request().postDataJSON();
    expect(body).toEqual({ ...agentBehavior, require_read_approval: true, instructions: 'Сначала объясни план.' });
    return route.fulfill({ json: body });
  });

  await signIn(page);
  await page.goto('/student');
  await page.getByRole('link', { name: 'Админка', exact: true }).click();
  await expect(page).toHaveURL(/\/panel\?from=student$/);
  await expect(page.getByRole('button', { name: 'Войти через Forgejo' })).toHaveCount(0);
  expect(await page.evaluate(() => localStorage.getItem('ego_admin_token'))).toBeNull();
  await page.getByRole('button', { name: 'Пользователи' }).click();
  await page.getByRole('button', { name: 'Лена', exact: true }).click();
  await page.getByRole('button', {name:'Агент Pi', exact:true}).click();
  await page.getByLabel('Общий лимит токенов').fill('200');
  await page.getByLabel('Период, часов').fill('48');
  await page.getByRole('checkbox', { name: 'mock/large' }).check();
  await page.getByRole('button', { name: 'Сохранить доступ' }).click();
  await expect(page.getByText('Доступ обновлён.')).toBeVisible();
  await expect(page.getByText(/Осталось 185 токенов/)).toBeVisible();
  await page.getByLabel('Инструкции для агента').fill('Сначала объясни план.');
  await page.getByRole('checkbox', { name: 'Запрашивать разрешение на чтение файлов' }).check();
  await page.getByRole('button', { name: 'Сохранить поведение' }).click();
  await expect(page.getByText('Настройки агента сохранены.')).toBeVisible();
  expect(errors).toEqual([]);
});

test('admin can distinguish gateway failures and save student token limits', async ({ page }) => {
  const errors = await mockApi(page, { role: 'admin' });
  const shell = await readFile(new URL('../../ego_server/static/admin.html', import.meta.url), 'utf8');
  await page.route('**/panel?from=student', route => route.fulfill({ body: shell, contentType: 'text/html; charset=utf-8' }));
  await page.route('**/auth/panel-session', route => route.fulfill({ json: {
    user_id: 'egor', username: 'Егор', role: 'admin',
  } }));
  let gateway = 'unconfigured';
  await page.route('**/admin/operations', route => route.fulfill({ json: {
    gateway: gateway !== 'unconfigured', gateway_status: gateway, revocations: [], waiting: 0,
    versions: [], releases: [], collab: false, last_inference: null,
  } }));
  const model = { base_url: 'https://models.test/v1', model: 'test', json_mode: true,
    input_usd_per_million: 0, output_usd_per_million: 0, max_output_tokens: 1024 };
  let config = { enabled: true, main: model, guard: { ...model, max_output_tokens: 256 },
    max_context_tokens: 12000, max_reply_tokens: 3000, timeout_seconds: 45, max_turns: 20 };
  await page.route('**/admin/ai/settings', route => {
    if (route.request().method() === 'PUT') config = route.request().postDataJSON();
    return route.fulfill({ json: config });
  });
  await signIn(page);
  await page.goto('/panel?from=student');
  await page.getByRole('button', { name: 'Диагностика', exact: true }).click();
  await expect(page.getByText('Bifrost · не настроен')).toBeVisible();
  for (const [status, label] of [['denied', 'доступ запрещён'], ['available', 'API управления доступен']]) {
    gateway = status;
    await page.getByRole('button', { name: 'Проверить снова' }).click();
    await expect(page.getByText('Bifrost · ' + label)).toBeVisible();
  }
  await page.getByRole('button', { name: 'Студенческий AI', exact: true }).click();
  await page.getByLabel('Контекст, токены').fill('24000');
  await page.getByLabel('Ответ, токены').fill('500');
  await expect(page.getByText(/До 500 токенов/)).toBeVisible();
  await expect(page.getByText(/До 256 токенов/)).toBeVisible();
  await page.getByRole('button', { name: 'Сохранить настройки' }).click();
  await expect(page.getByText(/Настройки сохранены/)).toBeVisible();
  expect(config).toMatchObject({ max_context_tokens: 24000, max_reply_tokens: 500 });
  expect(config).not.toHaveProperty('max_reply_bytes');
  expect(config).not.toHaveProperty('max_context_bytes');
  expect(errors).toEqual([]);
});

test('the model registry saves a write-only Go key and publishes selected models', async ({ page }) => {
  const errors = await mockApi(page, { role: 'admin' });
  const shell = await readFile(new URL('../../ego_server/static/admin.html', import.meta.url), 'utf8');
  const initial = {
    revision: 0, credential_saved: false, vault_ready: true, gateway_ready: true,
    catalog: [], published_models: [], credential_pending: false, configured_models: [],
    connection: { provider: 'cogito-opencode-go', name: 'OpenCode Go', active: true },
    connections: [{ provider: 'cogito-opencode-go', name: 'OpenCode Go', active: true }],
    assignments: [], admin_locked: false, expired: false,
  };
  const catalog = [{ id: 'coding-go', name: 'Coding Go', context: 65536, enabled: true, tools: true, input_price: '1', output_price: '2' }];
  await page.route('**/panel?from=student', route => route.fulfill({ body: shell, contentType: 'text/html; charset=utf-8' }));
  await page.route('**/auth/panel-session', route => route.fulfill({ json: {
    user_id: 'egor', username: 'Егор', role: 'admin',
  } }));
  await page.route('**/admin/model-registry', route => route.fulfill({ json: initial }));
  await page.route('**/admin/model-registry/opencode-go/catalog', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 0, api_key: 'oc_sk_mock' });
    return route.fulfill({ json: {
      ...initial, revision: 1, credential_saved: true, credential_pending: true, catalog,
    } });
  });
  await page.route('**/admin/model-registry/opencode-go/models', route => {
    expect(route.request().postDataJSON()).toEqual({ revision: 1, models: ['coding-go'] });
    return route.fulfill({ json: {
      ...initial, revision: 2, credential_saved: true, published_models: ['coding-go'], catalog,
    } });
  });
  await page.route('**/admin/model-registry/connections/cogito-opencode-go/model', route => {
    const body = route.request().postDataJSON();
    expect(body).toMatchObject({ revision: 2, name: 'Учебная', model: 'coding-go', enabled: true });
    return route.fulfill({ json: {
      ...initial, revision: 3, credential_saved: true, published_models: ['coding-go'],
      catalog: [{ ...catalog[0], name: body.name }],
    } });
  });
  await signIn(page);
  await page.goto('/panel?from=student');
  await page.getByRole('button', { name: 'Реестр моделей' }).click();
  await page.getByLabel('Ключ сервисного аккаунта OpenCode Go').fill('oc_sk_mock');
  await page.getByRole('button', { name: 'Проверить ключ и загрузить модели' }).click();
  await expect(page.getByText('Каталог обновлён.')).toBeVisible();
  await expect(page.getByLabel('Ключ сервисного аккаунта OpenCode Go')).toHaveValue('');
  await page.getByRole('checkbox', { name: /Coding Go/ }).check();
  await page.getByRole('button', { name: 'Применить в Bifrost' }).click();
  await expect(page.getByText('Модели доступны для выдачи ученикам.')).toBeVisible();
  await page.getByRole('button', { name: 'Настроить', exact: true }).click();
  await page.getByLabel('Отображаемое имя').fill('Учебная');
  await page.getByRole('button', { name: 'Сохранить модель' }).click();
  await expect(page.getByText('Карточка модели сохранена.')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /Учебная/ })).toBeVisible();
  expect(errors).toEqual([]);
});

test('guest can sign in on a direct task link and stays on that task', async ({ page }) => {
  await mockApi(page);
  await page.goto('/student/tasks/F10');
  await expect(page.getByRole('heading', { name: 'Рад тебя видеть!' })).toBeVisible();
  await expect(page.locator('.reader-page')).toHaveCount(0);
  await page.getByLabel('Логин').fill('egor');
  await page.getByLabel('Пароль').fill('password');
  await page.getByRole('button', { name: 'Войти →' }).click();
  await expect(page).toHaveURL('/student/tasks/F10');
  await expect(page.getByRole('heading', { name: 'Возвращаем результат', exact: true })).toBeVisible();
});

test('switching courses filters the dashboard, next task, sidebar and lesson search', async ({ page }) => {
  const errors = await mockApi(page);
  await page.route('**/projects', route => route.fulfill({ json: [
    { id: 'python', name: 'Python с нуля', order: 0, course_id: 'manual', course_name: 'Ручной кодинг' },
    { id: 'xl', name: 'XL-A', order: 1, course_id: 'vibe', course_name: 'Вайбкодинг' },
  ] }));
  await signIn(page);
  await page.goto('/student');
  const picker = page.getByLabel('Учебный курс');
  await picker.selectOption('vibe');
  await expect(page.locator('.sidebar-progress-head')).toContainText('0 из 1');
  await expect(page.locator('.overall-number')).toHaveText('0 из 1');
  await expect(page.getByRole('link', {name:/Читать условие/})).toHaveAttribute('href','/student/tasks/XL-A02');
  await expect(page.locator('.project-progress-row')).toHaveCount(1);
  await page.locator('#sidebar-search').fill('команда записи');
  await expect(page.locator('#sidebar-catalog')).toContainText('Ничего не нашлось');
  await picker.selectOption('manual');
  await expect(page.locator('#sidebar-search')).toHaveValue('');
  await expect(page.locator('.overall-number')).toHaveText('1 из 5');
  await expect(page.getByRole('link', {name:/Читать условие/})).toHaveAttribute('href','/student/tasks/V02');
  await picker.selectOption({label:'Все курсы'});
  await expect(page.locator('.overall-number')).toHaveText('1 из 6');
  expect(errors).toEqual([]);
});

test('dashboard counts credited tasks once and keeps the next task one click away', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.goto('/student');
  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Прогресс по проектам', level: 2 })).toBeVisible();
  await expect(page.getByRole('progressbar', { name: 'Прогресс по проекту «Python с нуля»' })).toHaveAttribute('aria-valuenow', '20');
  await expect(page.getByRole('progressbar', { name: 'Прогресс по проекту «XL-A»' })).toHaveAttribute('aria-valuenow', '0');
  await expect(page.locator('.sidebar-progress-head')).toContainText('1 из 6');
  const next = page.getByRole('link', { name: /Читать условие/ });
  await expect(next).toHaveAttribute('href', '/student/tasks/V02');
  await next.click();
  await expect(page).toHaveURL(/\/student\/tasks\/V02$/);
  await expect(page.getByRole('heading', { name: 'Переменные и типы', exact: true })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL('/student');
  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();
  expect(errors).toEqual([]);
});

test('empty progress shows an empty calendar and a link to the first task', async ({ page }) => {
  const errors = await mockApi(page, { progress: [], activity: { ...activityWindow, days: [] } });
  await signIn(page);
  await page.goto('/student');
  await expect(page).toHaveURL('/student');
  await expect(page.getByRole('link', { name: /Читать условие/ })).toHaveAttribute('href', '/student/tasks/V01');
  await expect(page.locator('.sidebar-progress-head')).toContainText('0 из 6');
  await expect(page.getByText('За этот период проверок пока нет.')).toBeVisible();
  const calendar = page.getByRole('group', { name: 'Календарь проверок' });
  await expect(calendar.locator('button[data-date]')).toHaveCount(365);
  await page.setViewportSize({ width: 375, height: 812 });
  await expectNoOverflow(page);
  await page.screenshot({ path: 'test-results/empty-mobile.png', fullPage: true });
  expect(errors).toEqual([]);
});

test('legacy course bookmarks stay in the cabinet until a task is selected', async ({ page }) => {
  const errors = await mockApi(page, { progress: [] });
  await signIn(page);
  await page.goto('/student?view=course');

  await expect(page.getByRole('heading', { name: 'Мой прогресс', level: 1 })).toBeVisible();
  await expect(page).toHaveURL('/student?view=course');
  await page.getByRole('link', { name: /Читать условие/ }).click();
  await expect(page).toHaveURL('/student/tasks/V01');
  await expect(page.getByRole('heading', { name: 'Первая переменная', level: 1 })).toBeVisible();
  expect(errors).toEqual([]);
});

test('calendar displays exact UTC day counts and moves selection with arrow keys', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.goto('/student');
  await expect(page.getByRole('heading', { name: 'Активность', level: 2 })).toBeVisible();
  const calendar = page.getByRole('group', { name: 'Календарь проверок' });
  const days = calendar.locator('button[data-date]');
  await expect(days).toHaveCount(365);
  await expect(days.first()).toHaveAttribute('data-date', activityWindow.start_date);
  await expect(days.last()).toHaveAttribute('data-date', activityWindow.end_date);
  await days.last().click();
  await expect(page.getByText(calendarDetail('2026-10-24', '21 проверка'), { exact: true })).toBeVisible();
  await page.keyboard.press('ArrowUp');
  await expect(calendar.locator('[data-date="2026-10-23"]')).toBeFocused();
  await expect(page.getByText(calendarDetail('2026-10-23', '2 проверки'), { exact: true })).toBeVisible();
  await page.keyboard.press('ArrowLeft');
  await expect(calendar.locator('[data-date="2026-10-16"]')).toBeFocused();
  await expect(page.getByText(calendarDetail('2026-10-16', '0 проверок'), { exact: true })).toBeVisible();
  await page.screenshot({ path: 'test-results/dashboard-desktop.png', fullPage: true });
  expect(errors).toEqual([]);
});

test.describe('dashboard on a touch screen', () => {
  test.use({ hasTouch: true, viewport: { width: 375, height: 812 } });

  test('limits overflow to the calendar and shows exact counts after a tap', async ({ page }) => {
    await mockApi(page);
    await signIn(page);
    await page.goto('/student');
    const calendar = page.getByRole('group', { name: 'Календарь проверок' });
    await expect(calendar).toBeVisible();
    await expectNoOverflow(page);
    expect(await calendar.locator('.activity-scroll').evaluate((node) => node.scrollWidth > node.clientWidth)).toBe(true);
    await calendar.locator('button[data-date="2026-10-22"]').tap();
    await expect(page.getByText(calendarDetail('2026-10-22', '1 проверка'), { exact: true })).toBeVisible();
    await page.screenshot({ path: 'test-results/dashboard-mobile.png', fullPage: true });
  });
});

test('activity can be retried without hiding the next task or project progress', async ({ page }) => {
  await mockApi(page);
  await signIn(page);
  let requests = 0;
  await page.route('**/progress/me/activity', async (route) => {
    requests++;
    expect(route.request().headers().authorization).toBe('Bearer test-token');
    if (requests === 1) return route.fulfill({ status: 503, json: { detail: 'Activity temporarily unavailable' } });
    return route.fulfill({ json: egorActivity });
  });
  await page.goto('/student');
  await expect(page.getByText('Не удалось загрузить активность.')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Прогресс по проектам', level: 2 })).toBeVisible();
  await expect(page.getByRole('link', { name: /Читать условие/ })).toHaveAttribute('href', '/student/tasks/V02');
  await page.getByRole('button', { name: 'Повторить загрузку' }).click();
  await expect(page.getByRole('group', { name: 'Календарь проверок' })).toBeVisible();
  expect(requests).toBe(2);
});

test('desktop sidebar selects, searches and opens a clean task page', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.goto('/student/tasks/V02');
  await expect(page).toHaveURL(/\/student\/tasks\/V02$/);
  await expect(page.locator('#course-sidebar')).toBeVisible();
  await expect(page.locator('[data-task-link="V02"]')).toHaveAttribute('aria-current', 'page');
  const contentBox = await page.locator('#view-content').boundingBox();
  const sidebarBox = await page.locator('#course-sidebar').boundingBox();
  expect(contentBox.x + contentBox.width).toBeLessThan(sidebarBox.x);
  await expect(page.locator('.reader-vscode')).toHaveAttribute('href', 'vscode://ego-trainer.ego-trainer/open?task=V02');
  await expect(page.locator('.reader-statement')).toContainText('Напиши функцию и проверь пример.');
  await expect(page.locator('.task-theory, .attempt-card, .hint-item, .next-card')).toHaveCount(0);
  await page.locator('#sidebar-toggle').click();
  await expect(page.locator('#course-sidebar')).toBeHidden();
  await expect(page.locator('#dashboard')).toHaveClass(/sidebar-collapsed/);
  const expandedBox = await page.locator('#view-content').boundingBox();
  expect(expandedBox.width).toBeGreaterThan(contentBox.width + sidebarBox.width);
  await page.screenshot({ path: 'test-results/task-expanded-desktop.png', fullPage: true });
  await page.locator('#sidebar-toggle').click();
  await expect(page.locator('#course-sidebar')).toBeVisible();
  const folder = page.locator('.sidebar-folder').filter({ hasText: 'Функции' });
  const transition = await folder.evaluate((node) => getComputedStyle(node, '::details-content').transitionProperty);
  expect(transition).toContain('height');
  await folder.locator('summary').click();
  await expect(folder).toHaveAttribute('open', '');
  await folder.locator('summary').click();
  await expect(folder).not.toHaveAttribute('open', '');
  await page.screenshot({ path: 'test-results/task-desktop.png', fullPage: true });
  await page.getByRole('searchbox', { name: 'Поиск по задачам и теории' }).fill('F10');
  await expect(page.locator('#sidebar-catalog .task-link')).toHaveCount(1);
  await expect(page.locator('#sidebar-catalog .task-link .item-title')).toContainText('F10');
  await page.locator('[data-task-link="F10"]').click();
  await expect(page).toHaveURL(/\/student\/tasks\/F10$/);
  await expect(page.getByRole('heading', { name: 'Возвращаем результат', exact: true })).toBeVisible();
  await expect(page.locator('.reader-statement')).toContainText('Напиши функцию и проверь пример.');
  expect(errors).toEqual([]);
});

test('theory opens separately and keeps self-check answers and VS Code guide', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.goto('/student/tasks/V02');
  await page.locator('[data-lesson-link="v-assignment"]').click();
  await expect(page).toHaveURL(/\/student\?view=theory&lesson=v-assignment$/);
  await expect(page.getByRole('heading', { name: 'Знак = — это команда записи', exact: true })).toBeVisible();
  await expect(page.locator('[data-lesson-link="v-assignment"]')).toHaveAttribute('aria-current', 'page');
  await expect(page.locator('.reader-statement table')).toHaveCount(1);
  const answer = page.locator('.reader-statement details');
  await answer.locator('summary').click();
  await expect(answer).toHaveAttribute('open', '');
  await expect(answer.getByText(/В переменной останется/)).toBeVisible();
  await page.screenshot({ path: 'test-results/theory-desktop.png', fullPage: true });
  await page.locator('.sidebar-setup').click();
  await expect(page.getByText('Версия 0.2.1')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Скачать расширение ↓' })).toHaveAttribute('href', '/extension/download');
  expect(errors).toEqual([]);
});

test('dark theme persists and keeps the reader usable', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.goto('/student/tasks/V02');
  await expect(page.getByRole('heading', { name: 'Переменные и типы', exact: true })).toBeVisible();
  const activeTask = page.locator('#sidebar-catalog [data-task-link="V02"]');
  const otherTask = page.locator('#sidebar-catalog [data-task-link="V01"]');
  await expect(activeTask).toHaveAttribute('aria-current', 'page');
  const lightActive = await activeTask.evaluate(node => getComputedStyle(node).backgroundColor);
  await otherTask.hover();
  const lightHover = await otherTask.evaluate(node => getComputedStyle(node).backgroundColor);
  const lightBackground = await page.locator('body').evaluate((node) => getComputedStyle(node).backgroundColor);
  await page.locator('#theme-toggle').click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  const darkBackground = await page.locator('body').evaluate((node) => getComputedStyle(node).backgroundColor);
  expect(darkBackground).not.toBe(lightBackground);
  const darkActive = await activeTask.evaluate(node => getComputedStyle(node).backgroundColor);
  expect(darkActive).not.toBe(lightActive);
  await activeTask.hover();
  await expect(activeTask).toHaveCSS('background-color', darkActive);
  await otherTask.hover();
  const darkPaper = await page.locator('#view-content').evaluate(node => getComputedStyle(node).backgroundColor);
  expect(darkPaper).not.toBe(lightHover);
  await expect(otherTask).toHaveCSS('background-color', darkPaper);
  await otherTask.focus();
  await page.keyboard.press('Tab');
  await expect(activeTask).toBeFocused();
  await expect(activeTask).toHaveCSS('outline-width', '2px');
  await expect(activeTask).toHaveCSS('outline-offset', '-2px');
  await page.screenshot({ path: 'test-results/task-dark-desktop.png', fullPage: true });
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await expect(page.getByRole('heading', { name: 'Переменные и типы', exact: true })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  await expectNoOverflow(page);
  await page.screenshot({ path: 'test-results/task-dark-mobile.png', fullPage: true, animations: 'disabled' });
  await page.locator('#theme-toggle').click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  expect(errors).toEqual([]);
});

test('mobile drawer closes after task selection and supports Escape', async ({ page }) => {
  const errors = await mockApi(page);
  await signIn(page);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/student/tasks/V02');
  await expect(page.getByRole('heading', { name: 'Переменные и типы', exact: true })).toBeVisible();
  await expectNoOverflow(page);
  await page.screenshot({ path: 'test-results/task-mobile.png', fullPage: true });
  await page.locator('#sidebar-toggle').click();
  await expect(page.locator('body')).toHaveClass(/sidebar-open/);
  await expect(page.locator('#course-sidebar')).toHaveCSS('transform', 'matrix(1, 0, 0, 1, 0, 0)');
  const drawerBox = await page.locator('#course-sidebar').boundingBox();
  expect(drawerBox.x).toBeGreaterThan(0);
  expect(drawerBox.x + drawerBox.width).toBe(375);
  await page.screenshot({ path: 'test-results/sidebar-mobile.png', fullPage: true, animations: 'disabled' });
  await page.getByRole('searchbox', { name: 'Поиск по задачам и теории' }).fill('F10');
  await page.locator('[data-task-link="F10"]').click();
  await expect(page).toHaveURL(/\/student\/tasks\/F10$/);
  await expect(page.locator('body')).not.toHaveClass(/sidebar-open/);
  await expect(page.getByRole('heading', { name: 'Возвращаем результат', exact: true })).toBeVisible();
  await page.locator('#sidebar-toggle').click();
  await page.keyboard.press('Escape');
  await expect(page.locator('body')).not.toHaveClass(/sidebar-open/);
  await expectNoOverflow(page);
  expect(errors).toEqual([]);
});
