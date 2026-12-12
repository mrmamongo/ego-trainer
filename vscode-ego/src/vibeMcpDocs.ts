import type { EgoDiscovery } from './discovery';
import type { VibeTool } from './vibePi';

const PROTOCOL = '2025-11-25';
const TOOL = 'search_docs';
const MAX_RESPONSE_BYTES = 32 * 1024;

function record(value: unknown): Record<string, unknown> | undefined {
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, unknown>;
}

function endpointFor(discovery: EgoDiscovery | null): URL | undefined {
    if (!discovery?.mcp_docs) return;
    try {
        const target = new URL(discovery.mcp_docs);
        const api = new URL(discovery.api);
        if (target.origin === api.origin && (target.protocol === 'http:' || target.protocol === 'https:')
            && target.pathname === '/mcp/docs' && !target.username && !target.password && !/[?#\\]/.test(discovery.mcp_docs)) return target;
    } catch { /* Invalid discovery is not a usable MCP endpoint. */ }
}

function decodeEvent(event: string, id: number): unknown {
    const data = event.split(/\r?\n|\r/).filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).replace(/^ /, '')).join('\n');
    if (!data) return;
    const parsed: unknown = JSON.parse(data);
    if (record(parsed)?.id === id) return parsed;
}

/** Read a bounded JSON response, or the matching result in an optional SSE response. */
async function readEnvelope(response: Response, id: number): Promise<Record<string, unknown>> {
    const mediaType = response.headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase();
    const reader = response.body?.getReader();
    if (!reader) throw new Error('Сервер справки Cogito вернул пустой ответ.');
    try {
        if (mediaType !== 'application/json' && mediaType !== 'text/event-stream') throw new Error('Неверный ответ сервера справки Cogito.');
        const decoder = new TextDecoder('utf-8', { fatal: true });
        let bytes = 0;
        let buffer = '';
        let envelope: Record<string, unknown> | undefined;
        while (!envelope) {
            const chunk = await reader.read();
            if (chunk.done) break;
            bytes += chunk.value.byteLength;
            if (bytes > MAX_RESPONSE_BYTES) throw new Error('Ответ справки Cogito превышает допустимый размер.');
            buffer += decoder.decode(chunk.value, { stream: true });
            if (mediaType === 'text/event-stream') {
                let separator = /\r?\n\r?\n|\r\r/.exec(buffer);
                while (separator && !envelope) {
                    envelope = record(decodeEvent(buffer.slice(0, separator.index), id));
                    buffer = buffer.slice(separator.index + separator[0].length);
                    separator = /\r?\n\r?\n|\r\r/.exec(buffer);
                }
            }
        }
        if (mediaType === 'application/json') envelope = record(JSON.parse(buffer + decoder.decode()));
        if (!envelope || envelope.jsonrpc !== '2.0' || envelope.id !== id || envelope.error !== undefined) {
            throw new Error('Сервер справки Cogito отклонил запрос.');
        }
        return envelope;
    } finally {
        void reader.cancel().catch(() => undefined);
        reader.releaseLock();
    }
}

function renderResults(endpoint: URL, result: unknown): string {
    const data = record(result);
    if (data?.isError === true) throw new Error('Справка Cogito отклонила поисковый запрос.');
    const results = record(data?.structuredContent)?.results;
    if (!Array.isArray(results) || results.length > 5) throw new Error('Справка Cogito вернула неверный список результатов.');
    if (!results.length) return 'В справке Cogito ничего не найдено.';
    return results.map(value => {
        const item = record(value);
        if (!item || typeof item.title !== 'string' || typeof item.snippet !== 'string' || typeof item.source !== 'string') {
            throw new Error('Справка Cogito вернула неверный результат.');
        }
        const source = new URL(item.source, endpoint);
        if (source.origin !== endpoint.origin || source.username || source.password || !/^https?:$/.test(source.protocol)) {
            throw new Error('Справка Cogito вернула внешний источник.');
        }
        return item.title + '\nИсточник: ' + source.href + '\n' + item.snippet;
    }).join('\n\n');
}

export function createVibeDocsTool(discovery: EgoDiscovery | null): VibeTool | undefined {
    const endpoint = endpointFor(discovery);
    if (!endpoint) return;
    let nextId = 0;
    let ready: Promise<void> | undefined;
    let protocol: string | undefined;

    async function send(method: string, params?: object, signal?: AbortSignal, notify = false): Promise<unknown> {
        const id = ++nextId;
        const deadline = AbortSignal.timeout(5000);
        const response = await fetch(endpoint!, {
            method: 'POST',
            headers: {
                Accept: 'application/json, text/event-stream',
                'Content-Type': 'application/json',
                ...(protocol ? { 'MCP-Protocol-Version': protocol } : {}),
            },
            redirect: 'error',
            credentials: 'omit',
            signal: signal ? AbortSignal.any([signal, deadline]) : deadline,
            body: JSON.stringify({ jsonrpc: '2.0', ...(!notify && { id }), method, ...(params && { params }) }),
        });
        if (!response.ok || (notify && response.status !== 202)) {
            void response.body?.cancel().catch(() => undefined);
            throw new Error('Справка Cogito недоступна (HTTP ' + response.status + ').');
        }
        if (!notify) return (await readEnvelope(response, id)).result;
    }

    async function initialize(signal?: AbortSignal): Promise<void> {
        const result = record(await send('initialize', {
            protocolVersion: PROTOCOL, capabilities: {}, clientInfo: { name: 'cogito-vscode', version: '1.0.0' },
        }, signal));
        if (result?.protocolVersion !== PROTOCOL || !record(record(result.capabilities)?.tools)) {
            throw new Error('Сервер справки Cogito не поддерживает этот протокол.');
        }
        protocol = PROTOCOL;
        await send('notifications/initialized', undefined, signal, true);
        const listed = record(await send('tools/list', undefined, signal))?.tools;
        if (!Array.isArray(listed) || !listed.some(tool => record(tool)?.name === TOOL)) {
            throw new Error('Сервер справки Cogito не открыл поиск по документам.');
        }
    }

    return {
        name: TOOL,
        description: 'Search published Cogito help for setup, task checks, lessons, and Vibe. Cite the returned source links when answering.',
        parameters: {
            type: 'object',
            properties: { query: { type: 'string', minLength: 1, maxLength: 200 }, limit: { type: 'integer', minimum: 1, maximum: 5 } },
            required: ['query'],
            additionalProperties: false,
        },
        async execute(args, execution) {
            const input = record(args);
            const query = typeof input?.query === 'string' ? input.query.trim() : '';
            const limit = input?.limit ?? 3;
            if (!query || query.length > 200 || typeof limit !== 'number' || !Number.isInteger(limit) || limit < 1 || limit > 5) {
                throw new Error('Укажи короткий запрос и не больше пяти результатов.');
            }
            const signal = execution?.signal;
            signal?.throwIfAborted();
            ready ??= initialize(signal).catch(error => {
                ready = undefined;
                protocol = undefined;
                throw error;
            });
            await ready;
            signal?.throwIfAborted();
            return renderResults(endpoint, await send('tools/call', { name: TOOL, arguments: { query, limit } }, signal));
        },
    };
}
