import { afterEach, test } from 'node:test';
import assert from 'node:assert/strict';
import { EgoApi, EgoApiError } from '../api';

test('the public Cogito HTTP setting uses the canonical HTTPS origin for login and updates', () => {
    const api = EgoApi.forBootstrap('http://cogito.born-in-july.ru/');
    assert.equal(api.baseUrl, 'https://cogito.born-in-july.ru');
});

const originalFetch = globalThis.fetch;

afterEach(() => {
    globalThis.fetch = originalFetch;
});

function mockFetch(status: number, body: unknown): void {
    globalThis.fetch = (async () => ({
        ok: status >= 200 && status < 300,
        status,
        json: async () => body,
    })) as unknown as typeof fetch;
}

test('public sign-in requests omit a saved bearer while auth/me uses it', async () => {
    const origin = 'https://cogito.example';
    const calls: Array<[string, string | null]> = [];
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
        const path = new URL(url).pathname;
        const authorization = new Headers(init?.headers).get('authorization');
        calls.push([path, authorization]);
        if (path === '/auth/providers' && authorization) {
            return new Response(null, { status: 401 });
        }
        return new Response(JSON.stringify({ authorization_url: `${origin}/auth/forgejo/authorize` }));
    }) as typeof fetch;
    const api = new EgoApi(origin, 'previous-session');
    await api.authProviders();
    await api.login('student', 'test-password');
    await api.register('student', 'test-password');
    await api.startForgejo('challenge', 'vscode://ego-trainer.ego-trainer/auth/forgejo/callback');
    await api.exchangeForgejo('state', 'verifier', 'ticket');
    await api.startEditorLogin('challenge', 'vscode://ego-trainer.ego-trainer/auth/forgejo/callback');
    await api.exchangeEditorLogin('state', 'verifier', 'ticket');
    await api.me();
    assert.deepEqual(calls, [
        ['/auth/providers', null],
        ['/auth/login', null],
        ['/auth/register', null],
        ['/auth/forgejo/start', null],
        ['/auth/forgejo/exchange', null],
        ['/auth/editor/start', null],
        ['/auth/editor/exchange', null],
        ['/auth/me', 'Bearer previous-session'],
    ]);
});

test('401 reports the sign-in step and preserves the login hint for auth/me', async () => {
    mockFetch(401, { detail: 'Unauthorized' });
    const api = new EgoApi('https://cogito.example');
    const cases = [
        ['/auth/providers', () => api.authProviders(), 'Сервер отклонил запрос способов входа. Проверь адрес в «Cogito: Указать адрес сервера».'],
        ['/auth/login', () => api.login('student', 'wrong-password'), 'Неверный логин или пароль.'],
        ['/auth/forgejo/exchange', () => api.exchangeForgejo('state', 'verifier', 'ticket'), 'Forgejo не подтвердил вход. Начни вход заново.'],
        ['/auth/editor/exchange', () => api.exchangeEditorLogin('state', 'verifier', 'ticket'), 'Сервер не подтвердил вход из браузера. Начни вход заново.'],
        ['/auth/me', () => api.me(), 'Нужно войти: выполни «Cogito: Войти».'],
    ] as const;
    for (const [path, request, message] of cases) {
        await assert.rejects(request, (error: unknown) => {
            assert.ok(error instanceof EgoApiError);
            assert.equal(error.status, 401);
            assert.equal(error.path, path);
            assert.equal(error.message, message);
            return true;
        });
    }
});

test('Forgejo start sends a window-bound editor URI and rejects a foreign login origin', async () => {
    const callbackUri = 'vscode://ego-trainer.ego-trainer/auth/forgejo/callback?windowId=14';
    const challenge = 'c'.repeat(43);
    let loginUrl = 'https://ego.example/auth/forgejo/authorize?state=' + 's'.repeat(43);
    globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        assert.equal(url, 'https://ego.example/auth/forgejo/start');
        assert.equal(init?.method, 'POST');
        assert.deepEqual(JSON.parse(String(init?.body)), {
            code_challenge: challenge, client: 'vscode', callback_uri: callbackUri,
        });
        return {
            ok: true, status: 200,
            json: async () => ({ state: 's'.repeat(43), authorization_url: loginUrl, expires_in: 300 }),
        };
    }) as typeof fetch;
    const api = new EgoApi('https://ego.example');
    assert.equal((await api.startForgejo(challenge, callbackUri)).authorization_url, loginUrl);
    loginUrl = 'https://attacker.example/login';
    await assert.rejects(api.startForgejo(challenge, callbackUri), /не совпадает/);
});

test('editor login resolves a cabinet URL on the configured origin and refuses redirects', async () => {
    const root = 'https://ego.example';
    const callbackUri = 'vscode://ego-trainer.ego-trainer/auth/forgejo/callback?windowId=14';
    const loginPath = '/auth/editor/authorize?state=' + 's'.repeat(43);
    let address = loginPath;
    globalThis.fetch = (async (url: string | URL | Request, init?: RequestInit) => {
        assert.equal(url, root + '/auth/editor/start');
        assert.equal(init?.redirect, 'error');
        assert.deepEqual(JSON.parse(String(init?.body)), {
            code_challenge: 'c'.repeat(43), callback_uri: callbackUri,
        });
        return Response.json({ authorization_url: address });
    }) as typeof fetch;
    const api = new EgoApi(root);
    assert.equal((await api.startEditorLogin('c'.repeat(43), callbackUri)).authorization_url, root + loginPath);
    address = 'https://elsewhere.example' + loginPath;
    await assert.rejects(api.startEditorLogin('c'.repeat(43), callbackUri), /не совпадает/);
});

test('403 throws EgoApiError with forbidden message', async () => {
    mockFetch(403, {});
    await assert.rejects(
        new EgoApi('http://localhost:8000').getProgress('student-1'),
        (error: unknown) => {
            assert.ok(error instanceof EgoApiError);
            assert.equal(error.status, 403);
            assert.equal(error.path, '/progress/student-1');
            assert.match(error.message, /Недостаточно прав/);
            return true;
        }
    );
});

test('generic API errors preserve JSON detail', async () => {
    mockFetch(500, { detail: 'Database is unavailable' });
    await assert.rejects(
        new EgoApi('http://localhost:8000').health(),
        (error: unknown) => {
            assert.ok(error instanceof EgoApiError);
            assert.equal(error.status, 500);
            assert.equal(error.path, '/health');
            assert.equal(error.message, 'Database is unavailable');
            return true;
        }
    );
});

test('successful requests return JSON', async () => {
    const value = { status: 'ok', version: '1.0.0' };
    mockFetch(200, value);
    assert.deepEqual(await new EgoApi('http://localhost:8000').health(), value);
});

test('bootstrap discovers API paths once before concurrent authenticated requests', async () => {
    const calls: string[] = [];
    const origin = 'https://cogito.example';
    globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
        const path = new URL(String(input)).pathname;
        const authorization = new Headers(init?.headers).get('authorization');
        calls.push(path);
        if (path === '/.well-known/ego') {
            assert.equal(authorization, null);
            return Response.json({
                version: 1, api: '/api/v2', student: '/student', panel: '/panel', ide: '/ide',
                auth_providers: '/auth/methods', extension_latest: '/extension/latest',
                extension_download: '/extension/download', vibe: '/gateway/v1',
            });
        }
        assert.equal(init?.redirect, 'error');
        if (path === '/auth/methods') {
            assert.equal(authorization, null);
            return Response.json({ forgejo: true, local: false });
        }
        assert.equal(path, '/api/v2/auth/me');
        assert.equal(authorization, 'Bearer existing-session');
        return Response.json({ user_id: 's-1', username: 'student', role: 'student' });
    }) as typeof fetch;
    const api = EgoApi.forBootstrap(origin, 'existing-session');
    const [providers, account] = await Promise.all([api.authProviders(), api.me()]);
    assert.equal(providers.forgejo, true);
    assert.equal(account.user_id, 's-1');
    assert.equal((await api.getDiscovery())?.vibe, `${origin}/gateway/v1`);
    assert.deepEqual(calls, ['/.well-known/ego', '/auth/methods', '/api/v2/auth/me']);
});

test('bootstrap retains a configured legacy API path when discovery returns 404', async () => {
    const calls: string[] = [];
    globalThis.fetch = (async (input: string | URL | Request) => {
        const path = new URL(String(input)).pathname;
        calls.push(path);
        if (path === '/.well-known/ego') return new Response(null, { status: 404 });
        assert.equal(path, '/old-cogito/health');
        return Response.json({ status: 'ok' });
    }) as typeof fetch;
    const api = EgoApi.forBootstrap('https://cogito.example/old-cogito/');
    assert.equal((await api.health()).status, 'ok');
    assert.equal((await api.health()).status, 'ok');
    assert.deepEqual(calls, ['/.well-known/ego', '/old-cogito/health', '/old-cogito/health']);
});

test('Vibe access and key requests use only the Cogito bearer and refuse redirects', async () => {
    const calls: string[] = [];
    globalThis.fetch = (async (url: string, init?: RequestInit) => {
        calls.push(`${init?.method} ${url}`);
        assert.equal(new Headers(init?.headers).get('authorization'), 'Bearer cogito-session');
        assert.equal(init?.redirect, 'error');
        assert.equal((init as (RequestInit & { cache?: string }) | undefined)?.cache, 'no-store');
        return new Response(JSON.stringify(url.endsWith('/access')
            ? { enabled: true, granted: true, models: ['mock/model'] }
            : { api_key: 'sk-bf-personal' }));
    }) as typeof fetch;
    const api = new EgoApi('https://cogito.example', 'cogito-session');
    assert.deepEqual((await api.getVibeAccess()).models, ['mock/model']);
    assert.equal(await api.getVibeKey(), 'sk-bf-personal');
    assert.deepEqual(calls, ['GET https://cogito.example/vibe/access', 'POST https://cogito.example/vibe/key']);
});

test('register serializes the student role', async () => {
    let request: { method?: string; body?: string } | undefined;
    globalThis.fetch = (async (_url: string, init?: RequestInit) => {
        request = { method: init?.method, body: init?.body as string };
        return { ok: true, status: 201, json: async () => ({ access_token: 'token' }) };
    }) as unknown as typeof fetch;

    await new EgoApi('http://localhost:8000').register('alice', 'secret');
    assert.equal(request?.method, 'POST');
    assert.deepEqual(JSON.parse(request?.body || '{}'), {
        username: 'alice',
        password: 'secret',
        role: 'student',
    });
});

test('listLessons maps a 404 from an old server to no lessons, other errors propagate', async () => {
    mockFetch(404, {});
    assert.deepEqual(await new EgoApi('http://localhost:8000').listLessons(), []);
    mockFetch(500, {});
    await assert.rejects(new EgoApi('http://localhost:8000').listLessons(), (e: unknown) => e instanceof EgoApiError && e.status === 500);
});

test('listLessons filters by folder and getLesson URL-encodes the id', async () => {
    const urls: string[] = [];
    globalThis.fetch = (async (url: string) => {
        urls.push(url);
        return { ok: true, status: 200, json: async () => [] };
    }) as unknown as typeof fetch;
    const api = new EgoApi('http://localhost:8000/');
    await api.listLessons('f 1');
    await api.getLesson('roles/acc');
    assert.deepEqual(urls, [
        'http://localhost:8000/lessons?folder_id=f%201',
        'http://localhost:8000/lessons/roles%2Facc',
    ]);
});
