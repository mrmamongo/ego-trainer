import { createHash } from 'node:crypto';
import type { Memento } from 'vscode';

const BINDING_KEY = 'ego.vibe.session';

export function safeVibeUrl(value: string): string {
    const url = new URL(value);
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback)) ||
        url.username || url.password || url.search || url.hash) {
        throw new Error('Вайбкодинг требует HTTPS или локальный сервер.');
    }
    return url.href.replace(/\/+$/, '');
}

function sessionBinding(serverUrl: string, token: string): string {
    const digest = createHash('sha256').update(token).digest('hex');
    return `${safeVibeUrl(serverUrl)} ${digest}`;
}

export async function bindVibeLogin(state: Memento, serverUrl: string, token: string): Promise<void> {
    let binding: string | undefined;
    try { binding = sessionBinding(serverUrl, token); } catch { /* Ordinary Cogito login remains available. */ }
    await state.update(BINDING_KEY, binding);
}

export function hasVibeLogin(state: Memento, serverUrl: string, token: string | undefined): boolean {
    return !!token && state.get<string>(BINDING_KEY) === sessionBinding(serverUrl, token);
}

export async function clearVibeLogin(state: Memento): Promise<void> {
    await state.update(BINDING_KEY, undefined);
}
