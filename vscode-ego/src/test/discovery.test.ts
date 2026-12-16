import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { EgoDiscoveryError, fetchEgoDiscovery } from '../discovery.js';

const originalFetch = globalThis.fetch;
const manifest = {
    version: 1,
    api: '/',
    student: '/student',
    panel: '/panel',
    ide: '/ide',
    auth_providers: '/auth/providers',
    extension_latest: '/extension/latest',
    extension_download: '/extension/download',
    vibe: '/vibe/v1',
};

afterEach(() => { globalThis.fetch = originalFetch; });

test('discovery probes only the origin root without credentials and resolves links', async () => {
    globalThis.fetch = async (input, init) => {
        const request = new Request(input, init);
        assert.equal(request.url, 'https://cogito.example:8443/.well-known/ego');
        assert.equal(request.method, 'GET');
        assert.equal(request.credentials, 'omit');
        assert.equal(request.redirect, 'error');
        assert.equal(request.headers.get('authorization'), null);
        assert.equal(request.headers.get('cookie'), null);
        assert.equal(request.headers.get('accept'), 'application/json');
        assert.ok(init?.signal && !init.signal.aborted);
        return Response.json({ ...manifest, panel: 'https://cogito.example:8443/panel' });
    };
    assert.deepEqual(await fetchEgoDiscovery('https://cogito.example:8443/some/path'), {
        version: 1,
        api: 'https://cogito.example:8443',
        student: 'https://cogito.example:8443/student',
        panel: 'https://cogito.example:8443/panel',
        ide: 'https://cogito.example:8443/ide',
        auth_providers: 'https://cogito.example:8443/auth/providers',
        extension_latest: 'https://cogito.example:8443/extension/latest',
        extension_download: 'https://cogito.example:8443/extension/download',
        vibe: 'https://cogito.example:8443/vibe/v1',
    });
});

test('discovery keeps an explicitly configured HTTP server and a disabled Vibe link', async () => {
    globalThis.fetch = async () => Response.json({ ...manifest, api: '/api/v1/', vibe: null });
    const discovery = await fetchEgoDiscovery('http://cogito.lan:8000');
    assert.equal(discovery?.api, 'http://cogito.lan:8000/api/v1');
    assert.equal(discovery?.vibe, null);
});

test('discovery starts on HTTPS for the public Cogito host even if configured with HTTP', async () => {
    globalThis.fetch = async (input, init) => {
        const request = new Request(input, init);
        assert.equal(request.url, 'https://cogito.born-in-july.ru/.well-known/ego');
        assert.equal(request.redirect, 'error');
        assert.equal(request.credentials, 'omit');
        return Response.json(manifest);
    };
    const discovery = await fetchEgoDiscovery(' http://cogito.born-in-july.ru:80/ ');
    assert.equal(discovery?.api, 'https://cogito.born-in-july.ru');
});

test('docs MCP is optional on older servers and normalized only within the same origin', async () => {
    globalThis.fetch = async () => Response.json(manifest);
    assert.equal((await fetchEgoDiscovery('https://cogito.example'))?.mcp_docs, undefined);
    globalThis.fetch = async () => Response.json({ ...manifest, mcp_docs: null });
    assert.equal((await fetchEgoDiscovery('https://cogito.example'))?.mcp_docs, null);
    globalThis.fetch = async () => Response.json({ ...manifest, mcp_docs: '/mcp/docs' });
    assert.equal((await fetchEgoDiscovery('https://cogito.example'))?.mcp_docs, 'https://cogito.example/mcp/docs');
    globalThis.fetch = async () => Response.json({ ...manifest, mcp_docs: 'https://external.example/mcp/docs' });
    await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /Поле mcp_docs/);
});

test('only HTTP 404 means the configured server has no discovery endpoint', async () => {
    globalThis.fetch = async () => new Response(null, { status: 404 });
    assert.equal(await fetchEgoDiscovery('https://cogito.example'), null);

    for (const status of [302, 401, 503]) {
        globalThis.fetch = async () => new Response(null, { status });
        await assert.rejects(fetchEgoDiscovery('https://cogito.example'), (error: unknown) => {
            assert.ok(error instanceof EgoDiscoveryError);
            assert.equal(error.status, status);
            assert.match(error.message, new RegExp(String(status)));
            return true;
        });
    }
});

test('invalid input fails before fetch, and malformed discovery raises a meaningful error', async () => {
    globalThis.fetch = async () => assert.fail('Invalid bootstrap must not make a request');
    for (const url of ['//cogito.example', 'file:///local', 'https:///cogito.example',
        'https://user:secret@cogito.example', 'https://cogito.example/?', 'https://cogito.example/#',
        'https://cogito.example\\panel']) {
        await assert.rejects(fetchEgoDiscovery(url), /HTTP\(S\)-адрес/);
    }

    globalThis.fetch = async () => new Response('not json');
    await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /JSON/);
    globalThis.fetch = async () => Response.json({ ...manifest, version: 2 });
    await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /Версия/);
    globalThis.fetch = async () => Response.json({ ...manifest, vibe: undefined });
    await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /Поле vibe/);
    globalThis.fetch = async () => { throw new Error('network failure'); };
    await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /Не удалось получить конфигурацию/);
});

test('discovery rejects links that switch authority or hide unsafe URL syntax', async () => {
    for (const api of [
        'https://elsewhere.example/', 'https://cogito.example:8443/', 'http://cogito.example/',
        '//cogito.example/', 'https://user:secret@cogito.example/', 'https://@cogito.example/',
        '/api?key=secret', '/api#fragment', '/api?', '/api#', '/\\cogito.example/', 'api',
    ]) {
        globalThis.fetch = async () => Response.json({ ...manifest, api });
        await assert.rejects(fetchEgoDiscovery('https://cogito.example'), /Поле api/);
    }
});
