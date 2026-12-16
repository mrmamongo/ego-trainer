export interface EgoDiscovery {
    version: 1;
    api: string;
    student: string;
    panel: string;
    ide: string;
    auth_providers: string;
    extension_latest: string;
    extension_download: string;
    vibe: string | null;
    mcp_docs?: string | null;
}

export class EgoDiscoveryError extends Error {
    constructor(message: string, readonly status?: number) {
        super(message);
        this.name = 'EgoDiscoveryError';
    }
}

function parseHttpUrl(value: unknown, base?: URL): URL | undefined {
    if (typeof value !== 'string' || /[\s\\?#\p{Cc}]/u.test(value)) return;
    const authority = /^https?:\/\/([^/]+)/i.exec(value)?.[1];
    const isRootRelative = value.startsWith('/') && !value.startsWith('//');
    if (authority?.includes('@') || (!authority && !(base && isRootRelative))) return;
    try {
        const url = new URL(value, base);
        if (url.protocol === 'http:' || url.protocol === 'https:') return url;
    } catch { /* Invalid URL. */ }
}

export function normalizeCogitoServerUrl(value: string): string {
    const configured = value.trim().replace(/\/+$/, '');
    const url = parseHttpUrl(configured);
    if (url?.origin !== 'http://cogito.born-in-july.ru') return configured;
    // The public deployment redirects HTTP before discovery. Start with HTTPS
    // so the redirect guard remains in effect for all other responses.
    url.protocol = 'https:';
    return url.href.replace(/\/+$/, '');
}

export async function fetchEgoDiscovery(bootstrapUrl: string): Promise<EgoDiscovery | null> {
    const bootstrap = parseHttpUrl(normalizeCogitoServerUrl(bootstrapUrl));
    if (!bootstrap) throw new EgoDiscoveryError('Укажи корректный HTTP(S)-адрес сервера Cogito.');

    let response: Response;
    try {
        response = await fetch(new URL('/.well-known/ego', bootstrap), {
            method: 'GET',
            headers: { Accept: 'application/json' },
            credentials: 'omit',
            redirect: 'error',
            signal: AbortSignal.timeout(5000),
        });
    } catch {
        throw new EgoDiscoveryError('Не удалось получить конфигурацию Cogito по /.well-known/ego.');
    }
    if (response.status === 404) return null;
    if (!response.ok) {
        throw new EgoDiscoveryError(`Конфигурация Cogito недоступна (HTTP ${response.status}).`, response.status);
    }

    const body: unknown = await response.json().catch(() => undefined);
    if (body === null || typeof body !== 'object' || Array.isArray(body)) {
        throw new EgoDiscoveryError('Сервер вернул некорректный JSON конфигурации Cogito.');
    }
    const manifest = body as Record<string, unknown>;
    if (manifest.version !== 1) {
        throw new EgoDiscoveryError('Версия конфигурации Cogito не поддерживается.');
    }

    const link = (field: keyof Omit<EgoDiscovery, 'version'>) => {
        const url = parseHttpUrl(manifest[field], bootstrap);
        if (!url || url.origin !== bootstrap.origin) {
            throw new EgoDiscoveryError(`Поле ${field} должно указывать на тот же сервер Cogito.`);
        }
        return url.href;
    };

    return {
        version: 1,
        api: link('api').replace(/\/+$/, ''),
        student: link('student'),
        panel: link('panel'),
        ide: link('ide'),
        auth_providers: link('auth_providers'),
        extension_latest: link('extension_latest'),
        extension_download: link('extension_download'),
        vibe: manifest.vibe === null ? null : link('vibe'),
        ...(manifest.mcp_docs === undefined ? {} : { mcp_docs: manifest.mcp_docs === null ? null : link('mcp_docs') }),
    };
}
