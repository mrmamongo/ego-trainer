import { createHash, randomUUID } from 'node:crypto';
import * as vscode from 'vscode';
import type { VibeReview } from './vibeReview';
import type { VibeTask } from './vibeTasks';

export interface VibeHistoryScope {
    origin: string;
    userId: string;
    root: string;
}

export interface VibeSavedContext {
    id: string;
    kind: 'file' | 'selection' | 'task';
    label: string;
}

export type VibeSavedEntry = {
    role: 'user' | 'assistant' | 'system';
    text: string;
    contexts?: VibeSavedContext[];
} | {
    kind: 'tool';
    id: string;
    name: string;
    path?: string;
    status: 'done' | 'failed' | 'stopped';
    review?: VibeReview;
};

export interface VibeSavedDiff {
    id: string;
    path: string;
    before: string;
    after: string;
    state: 'applied' | 'rejected' | 'conflict' | 'failed';
}

export interface VibeSavedChat {
    model: string;
    autoRead: boolean;
    entries: VibeSavedEntry[];
    tasks: VibeTask[];
    diffs: VibeSavedDiff[];
}

export const MAX_SAVED_DIFFS = 12;
const MAX_DIFF_BYTES = 100_000;
const MAX_FILE_BYTES = 16 * 1024 * 1024;
const MAX_TEXT_CHARS = 192_000;
const MAX_ENTRY_CHARS = 24_000;
const MAX_ENTRIES = 240;
const SCHEMA_VERSION = 1;
const ID = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$/;
const OPERATIONS = new Set(['list_files', 'read_file', 'write_file']);
const SETTLED_REVIEW_STATES = new Set(['allowed', 'applied', 'rejected', 'cancelled', 'conflict', 'failed']);
const DIFF_STATES = new Set(['applied', 'rejected', 'conflict', 'failed']);

function record(value: unknown): Record<string, unknown> | undefined {
    return value && typeof value === 'object' && !Array.isArray(value)
        ? value as Record<string, unknown> : undefined;
}

function identifier(value: unknown): value is string {
    return typeof value === 'string' && ID.test(value);
}

function label(value: unknown, max: number): value is string {
    return typeof value === 'string' && value.length <= max && !!value.trim() && !/[\x00-\x1f\x7f]/.test(value);
}

function relativePath(value: unknown): value is string {
    return label(value, 1024) && !/[:\\]/.test(value)
        && value.split('/').every(segment => segment && segment !== '.' && segment !== '..');
}

export function parseVibeSavedDiff(value: unknown): VibeSavedDiff | undefined {
    const item = record(value);
    if (!item || !identifier(item.id) || !relativePath(item.path) || typeof item.state !== 'string'
        || !DIFF_STATES.has(item.state)) return;
    const { id, path, before, after } = item;
    if (typeof before !== 'string' || typeof after !== 'string' || before.includes('\0') || after.includes('\0')
        || Buffer.byteLength(before) > MAX_DIFF_BYTES || Buffer.byteLength(after) > MAX_DIFF_BYTES) return;
    return { id, path, before, after, state: item.state as VibeSavedDiff['state'] };
}

function parseContext(value: unknown): VibeSavedContext | undefined {
    const item = record(value);
    if (!item || !identifier(item.id) || !label(item.label, 1024)) return;
    const { id, kind, label: caption } = item;
    if (kind !== 'file' && kind !== 'selection' && kind !== 'task') return;
    return { id, kind, label: caption };
}

function parseReview(value: unknown, id: string, diff: VibeSavedDiff | undefined): VibeReview | undefined {
    const item = record(value);
    if (!item || item.id !== id || typeof item.operation !== 'string' || !OPERATIONS.has(item.operation)
        || typeof item.state !== 'string') return;
    const state = item.state === 'pending' || item.state === 'applying' ? 'cancelled' : item.state;
    if (!SETTLED_REVIEW_STATES.has(state)) return;
    return {
        id, operation: item.operation as VibeReview['operation'], state: state as VibeReview['state'],
        hasDiff: item.operation === 'write_file' && diff?.state === state && diff.path === item.path,
        ...(relativePath(item.path) ? { path: item.path } : {}),
    };
}

function parseEntry(value: unknown, textBudget: number, diffs: Map<string, VibeSavedDiff>): VibeSavedEntry | undefined {
    const item = record(value);
    if (!item) return;
    if (item.kind === 'tool') {
        const { id, name, path } = item;
        if (!identifier(id) || !label(name, 128)) return;
        const status = item.status === 'running' ? 'stopped' : item.status;
        if (status !== 'done' && status !== 'failed' && status !== 'stopped') return;
        const review = parseReview(item.review, id, diffs.get(id));
        return { kind: 'tool', id, name, status, ...(relativePath(path) ? { path } : {}), ...(review ? { review } : {}) };
    }
    const { role, text } = item;
    if ((role !== 'user' && role !== 'assistant' && role !== 'system') || typeof text !== 'string' || !textBudget) return;
    const clipped = text.slice(0, Math.min(textBudget, MAX_ENTRY_CHARS));
    const contexts = role === 'user' && Array.isArray(item.contexts)
        ? item.contexts.slice(0, 12).flatMap(context => parseContext(context) ?? []) : [];
    if (!clipped.trim() && !contexts.length) return;
    return { role, text: clipped, ...(contexts.length ? { contexts } : {}) };
}

function parseTask(value: unknown): VibeTask | undefined {
    const item = record(value);
    if (!item || !identifier(item.id) || item.id.length > 48 || !label(item.title, 160)) return;
    const { id, title, status } = item;
    if (status !== 'pending' && status !== 'in_progress' && status !== 'completed') return;
    return { id, title, status };
}

function normalizeChat(value: unknown): VibeSavedChat | null {
    const raw = record(value);
    if (!raw || !label(raw.model, 256) || typeof raw.autoRead !== 'boolean' || !Array.isArray(raw.entries)
        || !Array.isArray(raw.tasks) || !Array.isArray(raw.diffs)) return null;
    const diffs = new Map<string, VibeSavedDiff>();
    for (const candidate of raw.diffs.slice(-MAX_SAVED_DIFFS)) {
        const diff = parseVibeSavedDiff(candidate);
        if (diff) diffs.set(diff.id, diff);
    }
    const entries: VibeSavedEntry[] = [];
    const retainedIds = new Set<string>();
    const toolIds = new Set<string>();
    let remaining = MAX_TEXT_CHARS;
    for (const candidate of raw.entries.slice(-MAX_ENTRIES).reverse()) {
        const entry = parseEntry(candidate, remaining, diffs);
        if (!entry) continue;
        if ('role' in entry) remaining -= entry.text.length;
        else {
            if (toolIds.has(entry.id)) continue;
            toolIds.add(entry.id);
            if (entry.review?.hasDiff) retainedIds.add(entry.id);
        }
        entries.push(entry);
    }
    const tasks = new Map<string, VibeTask>();
    for (const candidate of raw.tasks.slice(0, 25)) {
        const task = parseTask(candidate);
        if (task) tasks.set(task.id, task);
    }
    return { model: raw.model, autoRead: raw.autoRead, entries: entries.reverse(), tasks: [...tasks.values()],
        diffs: [...diffs.values()].filter(diff => retainedIds.has(diff.id)) };
}

function missing(error: unknown): boolean {
    return (error as { code?: unknown } | null)?.code === 'FileNotFound';
}

/** Stores only the last visible conversation and completed previews for a scoped workspace. */
export class VibeHistoryStore {
    private readonly directory: vscode.Uri;
    private readonly pending = new Map<string, Promise<void>>();

    constructor(storageUri: vscode.Uri) {
        this.directory = vscode.Uri.joinPath(storageUri, 'vibe-history');
    }

    load(scope: VibeHistoryScope): Promise<VibeSavedChat | null> {
        return this.queue(scope, async target => {
            try {
                if ((await vscode.workspace.fs.stat(target)).size > MAX_FILE_BYTES) return null;
                const bytes = await vscode.workspace.fs.readFile(target);
                if (bytes.byteLength > MAX_FILE_BYTES) return null;
                try {
                    const data = record(JSON.parse(Buffer.from(bytes).toString('utf8')));
                    return data?.version === SCHEMA_VERSION ? normalizeChat(data.chat) : null;
                } catch {
                    return null;
                }
            } catch (error) {
                if (missing(error)) return null;
                throw error;
            }
        });
    }

    save(scope: VibeHistoryScope, snapshot: VibeSavedChat): Promise<void> {
        const chat = normalizeChat(snapshot);
        if (!chat) return Promise.reject(new Error('Некорректная история чата Cogito.'));
        const bytes = Buffer.from(JSON.stringify({ version: SCHEMA_VERSION, chat }), 'utf8');
        if (bytes.byteLength > MAX_FILE_BYTES) return Promise.reject(new Error('История чата Cogito слишком велика.'));
        return this.queue(scope, async target => {
            await vscode.workspace.fs.createDirectory(this.directory);
            const temporary = vscode.Uri.joinPath(this.directory, `${randomUUID()}.tmp`);
            try {
                await vscode.workspace.fs.writeFile(temporary, bytes);
                await vscode.workspace.fs.rename(temporary, target, { overwrite: true });
            } catch (error) {
                try { await vscode.workspace.fs.delete(temporary); } catch { /* Preserve the original write failure. */ }
                throw error;
            }
        });
    }

    clear(scope: VibeHistoryScope): Promise<void> {
        return this.queue(scope, async target => {
            try { await vscode.workspace.fs.delete(target); }
            catch (error) { if (!missing(error)) throw error; }
        });
    }

    private queue<T>(scope: VibeHistoryScope, operation: (target: vscode.Uri) => Promise<T>): Promise<T> {
        const { origin, userId, root } = scope;
        if (!label(origin, 2048) || !label(userId, 512) || !label(root, 4096)) {
            return Promise.reject(new Error('Не удалось определить область истории чата Cogito.'));
        }
        const key = createHash('sha256').update(JSON.stringify([origin, userId, root])).digest('hex');
        const target = vscode.Uri.joinPath(this.directory, `${key}.json`);
        const next = (this.pending.get(key) ?? Promise.resolve()).then(() => operation(target));
        const completed = next.then(() => {}, () => {});
        this.pending.set(key, completed);
        void completed.then(() => { if (this.pending.get(key) === completed) this.pending.delete(key); });
        return next;
    }
}
