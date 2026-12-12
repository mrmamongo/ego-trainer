import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import type { EgoDiscovery } from '../discovery';
import { createVibeDocsTool } from '../vibeMcpDocs';

const originalFetch = globalThis.fetch;
const origin = 'https://cogito.example';
const discovery: EgoDiscovery = {
    version: 1, api: origin, student: origin + '/student', panel: origin + '/panel', ide: origin + '/ide',
    auth_providers: origin + '/auth/providers', extension_latest: origin + '/extension/latest',
    extension_download: origin + '/extension/download', vibe: null, mcp_docs: origin + '/mcp/docs',
};

afterEach(() => { globalThis.fetch = originalFetch; });

test('MCP docs runs the Streamable HTTP handshake once, without any credentials', async () => {
    const methods: string[] = [];
    globalThis.fetch = async (input, options) => {
        const request = new Request(input, options);
        const message = await request.json() as { id?: number; method: string; params?: unknown };
        methods.push(message.method);
        assert.equal(request.url, origin + '/mcp/docs');
        assert.equal(request.method, 'POST');
        assert.equal(request.credentials, 'omit');
        assert.equal(request.redirect, 'error');
        assert.equal(request.headers.get('authorization'), null);
        assert.equal(request.headers.get('cookie'), null);
        assert.equal(request.headers.get('accept'), 'application/json, text/event-stream');
        assert.equal(request.headers.get('mcp-protocol-version'), message.method === 'initialize' ? null : '2025-11-25');
        let result: object;
        if (message.method === 'initialize') {
            result = { protocolVersion: '2025-11-25', capabilities: { tools: {} } };
        } else if (message.method === 'notifications/initialized') {
            assert.equal(message.id, undefined);
            return new Response(null, { status: 202 });
        } else if (message.method === 'tools/list') {
            result = { tools: [{ name: 'search_docs' }] };
        } else {
            assert.equal(message.method, 'tools/call');
            assert.deepEqual(message.params, { name: 'search_docs', arguments: { query: 'diff', limit: 3 } });
            result = { structuredContent: { results: [{ title: 'Правки', source: '/student?view=vibe', snippet: 'Открой Diff.' }] } };
            const frame = JSON.stringify({ jsonrpc: '2.0', id: message.id, result });
            return new Response('id: test\ndata:\n\ndata: ' + frame + '\n\n', { headers: { 'Content-Type': 'text/event-stream' } });
        }
        return Response.json({ jsonrpc: '2.0', id: message.id, result });
    };
    const tool = createVibeDocsTool(discovery)!;
    assert.equal(tool.name, 'search_docs');
    assert.deepEqual(methods, []);
    const found = await tool.execute({ query: 'diff' });
    assert.equal(found, 'Правки\nИсточник: https://cogito.example/student?view=vibe\nОткрой Diff.');
    assert.equal(await tool.execute({ query: 'diff' }), found);
    assert.deepEqual(methods, ['initialize', 'notifications/initialized', 'tools/list', 'tools/call', 'tools/call']);
});

test('MCP docs does not expose a tool for absent, foreign or teacher endpoints', async () => {
    globalThis.fetch = async () => assert.fail('Invalid discovery or arguments must not make a request');
    for (const mcp_docs of [undefined, null, 'https://another.example/mcp/docs', origin + '/mcp', origin + '/mcp/docs?key=x']) {
        assert.equal(createVibeDocsTool({ ...discovery, mcp_docs }), undefined);
    }
    const tool = createVibeDocsTool(discovery)!;
    await assert.rejects(tool.execute({ query: '   ' }), /короткий запрос/);
    await assert.rejects(tool.execute({ query: 'diff', limit: 10 }), /короткий запрос/);
});

test('MCP docs does not pass a foreign response source to Pi', async () => {
    globalThis.fetch = async (input, options) => {
        const { id, method } = await new Request(input, options).json() as { id?: number; method: string };
        const result = method === 'initialize' ? { protocolVersion: '2025-11-25', capabilities: { tools: {} } }
            : method === 'tools/list' ? { tools: [{ name: 'search_docs' }] }
                : { structuredContent: { results: [{ title: 'External', source: 'https://another.example/', snippet: 'Foreign body' }] } };
        return method === 'notifications/initialized' ? new Response(null, { status: 202 }) : Response.json({ jsonrpc: '2.0', id, result });
    };
    await assert.rejects(createVibeDocsTool(discovery)!.execute({ query: 'docs' }), /внешний источник/);
});
