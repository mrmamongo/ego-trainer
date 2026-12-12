import { createHash, randomUUID } from 'node:crypto';
import { lstat, open, realpath, stat } from 'node:fs/promises';
import * as path from 'node:path';
import * as vscode from 'vscode';
import { MAX_SAVED_DIFFS, parseVibeSavedDiff, type VibeSavedDiff } from './vibeHistory';
import type { VibeTool, VibeToolExecution } from './vibePi';
import type { VibeReview, VibeReviewAction } from './vibeReview';

const MAX_FILE_BYTES = 100_000;
const MAX_RETAINED_DIFFS = 50;
const PREVIEW_SCHEME = 'ego-vibe-preview';
const PRIVATE_DIRS = new Set(['.git', '.ego', '.ego-server', '.ssh', '.aws', '.codex', 'node_modules', '.venv']);
export const LIST_EXCLUDE = '**/{.git,.ego,.ego-server,.ssh,.aws,.codex,node_modules,.venv}/**';

export function safeRelativePath(value: unknown): string {
    if (typeof value !== 'string' || !value || value.length > 1024 || /[:\0]/.test(value)) {
        throw new Error('Укажи относительный путь к файлу проекта.');
    }
    const segments = value.replace(/\\/g, '/').split('/');
    if (segments.some(segment => !segment || segment === '.' || segment === '..')) {
        throw new Error('Путь должен оставаться внутри проекта.');
    }
    if (segments.some(segment => {
        const name = segment.toLowerCase();
        return PRIVATE_DIRS.has(name) || /^\.env(?:\.|$)|^id_(rsa|ed25519)$|\.(pem|key|p12|pfx)$/.test(name);
    })) {
        throw new Error('Этот путь закрыт для инструментов вайбкодинга.');
    }
    return segments.join(path.sep);
}

function checkInside(root: string, target: string): void {
    safeRelativePath(path.relative(root, target));
}

function argsObject(value: unknown): Record<string, unknown> {
    return value !== null && typeof value === 'object' ? value as Record<string, unknown> : {};
}

const pathParameter = { type: 'string', description: 'Путь относительно корня рабочей папки.' };

interface ReviewOptions {
    autoRead?(): boolean;
    onReview(review: VibeReview): void;
}

type Decision = 'approved' | 'rejected' | 'cancelled';
type DiffSnapshot = { before: vscode.Uri; after: vscode.Uri };

interface ReviewEntry {
    review: VibeReview;
    onReview(review: VibeReview): void;
    active(): boolean;
    settle?: (decision: Decision) => void;
    diff?: DiffSnapshot;
}

async function diskFingerprint(file: string): Promise<string> {
    const handle = await open(file, 'r');
    try {
        const info = await handle.stat();
        if (!info.isFile() || info.size > MAX_FILE_BYTES) throw new Error('Нужен файл размером до 100 КБ.');
        const buffer = Buffer.alloc(MAX_FILE_BYTES + 1);
        let size = 0;
        while (size < buffer.length) {
            const { bytesRead } = await handle.read(buffer, size, buffer.length - size, null);
            if (!bytesRead) break;
            size += bytesRead;
        }
        if (size > MAX_FILE_BYTES) throw new Error('Файл превышает 100 КБ.');
        return createHash('sha256').update(buffer.subarray(0, size)).digest('hex');
    } finally {
        await handle.close();
    }
}

async function fileExists(file: string): Promise<boolean> {
    try {
        await lstat(file);
        return true;
    } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
        return false;
    }
}

export class VibeWorkspace implements vscode.Disposable {
    private readonly reviews = new Map<string, ReviewEntry>();
    private readonly previewText = new Map<string, string>();
    private previewChanged?: vscode.EventEmitter<vscode.Uri>;
    private previewProvider?: vscode.Disposable;

    async selectRoot(): Promise<string> {
        if (!vscode.workspace.isTrusted) throw new Error('Открой проект в доверенной рабочей папке.');
        const folders = (vscode.workspace.workspaceFolders ?? []).filter(folder => folder.uri.scheme === 'file');
        const active = vscode.window.activeTextEditor?.document.uri;
        const selected = (active && folders.find(folder => folder === vscode.workspace.getWorkspaceFolder(active)))
            ?? (folders.length === 1 ? folders[0] : undefined)
            ?? (folders.length > 1 ? (await vscode.window.showQuickPick(
                folders.map(folder => ({ label: folder.name, description: folder.uri.fsPath, folder })),
                { placeHolder: 'Выбери рабочую папку для вайбкодинга' },
            ))?.folder : undefined);
        if (!selected) throw new Error('Выбери локальную папку проекта.');
        return realpath(selected.uri.fsPath);
    }

    tools(root: string, active: () => boolean, options: ReviewOptions): VibeTool[] {
        const isActive = (execution?: VibeToolExecution) =>
            active() && vscode.workspace.isTrusted && !execution?.signal?.aborted;
        const guard = (execution?: VibeToolExecution) => {
            if (!isActive(execution)) throw new Error('Сессия вайбкодинга завершена.');
        };
        const getPath = async (value: unknown, execution?: VibeToolExecution) => {
            guard(execution);
            const file = path.join(root, safeRelativePath(value));
            const canonical = await realpath(file);
            checkInside(root, canonical);
            if (path.relative(file, canonical) !== '') throw new Error('Открой исходный файл вместо ссылки.');
            return canonical;
        };
        return [
            {
                name: 'list_files',
                description: 'Список первых 100 файлов в рабочей папке, без зависимостей и закрытых путей.',
                parameters: { type: 'object', properties: {}, additionalProperties: false },
                execute: async (_args, execution) => {
                    guard(execution);
                    if (options.autoRead?.() === false) {
                        const result = await this.waitForReview('list_files', undefined, execution, () => isActive(execution), options);
                        if (result.decision !== 'approved') return this.unapproved(result.decision);
                    }
                    guard(execution);
                    const files = await vscode.workspace.findFiles(
                        new vscode.RelativePattern(vscode.Uri.file(root), '**/*'), LIST_EXCLUDE, 100,
                    );
                    const paths = await Promise.all(files.map(async file => {
                        try {
                            const relative = safeRelativePath(path.relative(root, file.fsPath));
                            await getPath(relative, execution);
                            return relative.split(path.sep).join('/');
                        } catch { return ''; }
                    }));
                    return paths.filter(Boolean).join('\n') || 'Файлов нет.';
                },
            },
            {
                name: 'read_file',
                description: 'Прочитать текстовый файл в рабочей папке, включая текущий буфер VS Code.',
                parameters: { type: 'object', properties: { path: pathParameter }, required: ['path'], additionalProperties: false },
                execute: async (args, execution) => {
                    guard(execution);
                    const relative = safeRelativePath(argsObject(args).path);
                    if (options.autoRead?.() === false) {
                        const result = await this.waitForReview('read_file', relative, execution, () => isActive(execution), options);
                        if (result.decision !== 'approved') return this.unapproved(result.decision);
                    }
                    const file = await getPath(relative, execution);
                    const info = await stat(file);
                    if (!info.isFile() || info.size > MAX_FILE_BYTES) throw new Error('Нужен текстовый файл размером до 100 КБ.');
                    guard(execution);
                    const document = await vscode.workspace.openTextDocument(vscode.Uri.file(file));
                    const text = document.getText();
                    if (text.includes('\0') || Buffer.byteLength(text) > MAX_FILE_BYTES) throw new Error('Нужен текстовый файл размером до 100 КБ.');
                    return text;
                },
            },
            {
                name: 'write_file',
                description: 'Предложить полный новый текст файла в рабочей папке. Ученик увидит diff и решит, применить ли правку. Для нового файла его папка должна существовать.',
                parameters: {
                    type: 'object', properties: { path: pathParameter, text: { type: 'string' } },
                    required: ['path', 'text'], additionalProperties: false,
                },
                execute: async (args, execution) => {
                    guard(execution);
                    const { path: value, text } = argsObject(args);
                    const relative = safeRelativePath(value);
                    if (typeof text !== 'string' || Buffer.byteLength(text) > MAX_FILE_BYTES || text.includes('\0')) {
                        throw new Error('Нужен текст размером до 100 КБ.');
                    }
                    const file = path.join(root, relative);
                    let document: vscode.TextDocument | undefined;
                    let fingerprint: string | undefined;
                    try {
                        const canonical = await getPath(relative, execution);
                        fingerprint = await diskFingerprint(canonical);
                        document = await vscode.workspace.openTextDocument(vscode.Uri.file(canonical));
                    } catch (error) {
                        if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
                        const parent = path.dirname(file);
                        if (path.relative(parent, await realpath(parent)) !== '') {
                            throw new Error('Открой исходную папку вместо ссылки.');
                        }
                    }
                    guard(execution);
                    return this.propose(
                        file, relative, document, fingerprint, text, execution, () => isActive(execution), options,
                        () => getPath(relative, execution),
                    );
                },
            },
        ];
    }

    private diffSnapshot(file: string, original: string, text: string): DiffSnapshot {
        if (!this.previewProvider) {
            this.previewChanged = new vscode.EventEmitter<vscode.Uri>();
            this.previewProvider = vscode.workspace.registerTextDocumentContentProvider(PREVIEW_SCHEME, {
                provideTextDocumentContent: uri => this.previewText.get(uri.toString()) ?? '',
                onDidChange: this.previewChanged.event,
            });
        }
        const prefix = `/${randomUUID()}/${path.basename(file)}`;
        const before = vscode.Uri.from({ scheme: PREVIEW_SCHEME, path: prefix, query: 'before' });
        const after = before.with({ query: 'after' });
        this.previewText.set(before.toString(), original);
        this.previewText.set(after.toString(), text);
        return { before, after };
    }

    private dropDiff(entry: ReviewEntry): void {
        if (!entry.diff) return;
        for (const uri of [entry.diff.before, entry.diff.after]) {
            this.previewText.delete(uri.toString());
            this.previewChanged?.fire(uri);
        }
        entry.diff = undefined;
        entry.review = { ...entry.review, hasDiff: false };
    }

    private setReviewState(entry: ReviewEntry, state: VibeReview['state']): void {
        if (this.reviews.get(entry.review.id) !== entry) return;
        if (state === 'cancelled') this.dropDiff(entry);
        entry.review = { ...entry.review, state };
        if (!entry.diff) this.reviews.delete(entry.review.id);
        entry.onReview(entry.review);
    }

    private trimReviews(): void {
        for (const entry of this.reviews.values()) {
            if (this.reviews.size <= MAX_RETAINED_DIFFS) return;
            if (!entry.diff || entry.review.state === 'pending' || entry.review.state === 'applying') continue;
            this.dropDiff(entry);
            this.reviews.delete(entry.review.id);
            entry.onReview(entry.review);
        }
    }

    private async waitForReview(
        operation: VibeReview['operation'], relative: string | undefined, execution: VibeToolExecution | undefined,
        active: () => boolean, { onReview }: ReviewOptions, diff?: DiffSnapshot,
    ): Promise<{ entry: ReviewEntry; decision: Decision }> {
        const id = execution?.id ?? randomUUID();
        const review: VibeReview = {
            id, operation, path: relative?.split(path.sep).join('/'), state: 'pending', hasDiff: !!diff,
        };
        const entry: ReviewEntry = { review, onReview, active, diff };
        const signal = execution?.signal;
        if (this.reviews.has(id)) {
            this.dropDiff(entry);
            throw new Error('Это действие уже ожидает подтверждения.');
        }
        this.reviews.set(id, entry);
        const decision = await new Promise<Decision>(resolve => {
            const abort = () => entry.settle?.('cancelled');
            entry.settle = outcome => {
                entry.settle = undefined;
                signal?.removeEventListener('abort', abort);
                const state = outcome === 'approved' ? (diff ? 'applying' : 'allowed') : outcome;
                resolve(outcome);
                this.setReviewState(entry, state);
            };
            if (!active()) { abort(); return; }
            signal?.addEventListener('abort', abort, { once: true });
            this.trimReviews();
            onReview(review);
            if (diff) void this.reviewAction(id, 'preview').catch(() => {});
        });
        return { entry, decision };
    }

    private unapproved(decision: Decision): string {
        return decision === 'rejected' ? 'Ученик отклонил действие.' : 'Действие отменено.';
    }

    async reviewAction(id: string, action: VibeReviewAction): Promise<void> {
        const entry = this.reviews.get(id);
        if (!entry) return;
        if (action === 'preview') {
            if (entry.diff && vscode.workspace.isTrusted) {
                await vscode.commands.executeCommand(
                    'vscode.diff', entry.diff.before, entry.diff.after, `Cogito · ${entry.review.path}`,
                    { preserveFocus: true, preview: true },
                );
            }
            return;
        }
        if (!entry.settle) return;
        if (!entry.active()) entry.settle('cancelled');
        else if (action === 'approve') entry.settle('approved');
        else if (action === 'reject') entry.settle('rejected');
    }

    exportDiffs(): VibeSavedDiff[] {
        return [...this.reviews.values()].flatMap(entry => {
            if (!entry.diff || entry.review.operation !== 'write_file') return [];
            const diff = parseVibeSavedDiff({
                id: entry.review.id, path: entry.review.path, state: entry.review.state,
                before: this.previewText.get(entry.diff.before.toString()),
                after: this.previewText.get(entry.diff.after.toString()),
            });
            return diff ? [diff] : [];
        }).slice(-MAX_SAVED_DIFFS);
    }

    restoreDiffs(root: string, diffs: readonly VibeSavedDiff[], onReview: ReviewOptions['onReview'] = () => {}): Set<string> {
        const restored = new Set<string>();
        if (!vscode.workspace.isTrusted || !path.isAbsolute(root)) return restored;
        for (const candidate of diffs.slice(-MAX_SAVED_DIFFS)) {
            const diff = parseVibeSavedDiff(candidate);
            if (!diff || this.reviews.has(diff.id)) continue;
            let file: string;
            try {
                file = path.join(root, safeRelativePath(diff.path));
                checkInside(root, file);
            } catch {
                continue;
            }
            this.reviews.set(diff.id, {
                review: { id: diff.id, operation: 'write_file', path: diff.path, state: diff.state, hasDiff: true },
                diff: this.diffSnapshot(file, diff.before, diff.after),
                active: () => false,
                onReview,
            });
            restored.add(diff.id);
        }
        this.trimReviews();
        return restored;
    }

    private async propose(
        file: string, relative: string, document: vscode.TextDocument | undefined, fingerprint: string | undefined,
        text: string, execution: VibeToolExecution | undefined, active: () => boolean, options: ReviewOptions,
        getPath: () => Promise<string>,
    ): Promise<string> {
        const original = document?.getText() ?? '';
        const version = document?.version;
        if (Buffer.byteLength(original) > MAX_FILE_BYTES || original.includes('\0')) throw new Error('Нужен текстовый файл размером до 100 КБ.');
        if (document && text === original) return 'Файл уже содержит этот текст.';
        const diff = this.diffSnapshot(file, original, text);
        const { entry, decision } = await this.waitForReview('write_file', relative, execution, active, options, diff);
        if (decision !== 'approved') return this.unapproved(decision);
        const isCurrent = () => active() && this.reviews.get(entry.review.id) === entry;
        const edit = new vscode.WorkspaceEdit();
        const uri = vscode.Uri.file(file);
        try {
            if (document) {
                if (await diskFingerprint(await getPath()) !== fingerprint || document.isClosed || document.version !== version) {
                    throw new Error('Файл изменился.');
                }
                edit.replace(uri, new vscode.Range(document.positionAt(0), document.positionAt(original.length)), text);
            } else {
                const parent = path.dirname(file);
                if (path.relative(parent, await realpath(parent)) !== '' || await fileExists(file)) {
                    throw new Error('Папка или файл изменились.');
                }
                edit.createFile(uri, { overwrite: false, ignoreIfExists: false });
                edit.insert(uri, new vscode.Position(0, 0), text);
            }
        } catch {
            if (!isCurrent()) {
                this.setReviewState(entry, 'cancelled');
                return this.unapproved('cancelled');
            }
            this.setReviewState(entry, 'conflict');
            return 'Файл или его путь изменились после предпросмотра. Правка не применена.';
        }
        if (!isCurrent()) {
            this.setReviewState(entry, 'cancelled');
            return this.unapproved('cancelled');
        }
        try {
            const applied = await vscode.workspace.applyEdit(edit);
            this.setReviewState(entry, applied ? 'applied' : 'failed');
            return applied ? 'Правка применена.' : 'VS Code отклонил изменение.';
        } catch {
            this.setReviewState(entry, 'failed');
            return 'VS Code не удалось применить правку.';
        }
    }

    clearReviews(): void {
        const entries = [...this.reviews.values()];
        this.reviews.clear();
        for (const entry of entries) {
            entry.settle?.('cancelled');
            this.dropDiff(entry);
        }
    }

    dispose(): void {
        this.clearReviews();
        this.previewProvider?.dispose();
        this.previewProvider = undefined;
        this.previewChanged?.dispose();
        this.previewChanged = undefined;
    }
}
