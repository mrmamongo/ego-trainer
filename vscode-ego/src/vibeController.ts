import { realpath } from 'node:fs/promises';
import * as vscode from 'vscode';
import type { EgoApi, VibeAccess } from './api';
import { EgoDiscoveryError } from './discovery';
import { safeVibeUrl } from './vibeAuth';
import { formatVibeAttachments, inlineVibeContextKinds, pickVibeAttachment, VibeContextError, type VibeAttachment, type VibeContextKind } from './vibeContext';
import { VibeHistoryStore, type VibeHistoryScope } from './vibeHistory';
import { createVibeDocsTool } from './vibeMcpDocs';
import { createPiVibeSession, type PiVibeSession, type VibeToolExecution } from './vibePi';
import { readVibeProjectContext, type VibeProjectContext } from './vibeProjectContext';
import { loadNamedVibeSkill, prepareVibeProjectPrompt, VibeProjectPromptError } from './vibeProjectPrompt';
import type { VibeReview } from './vibeReview';
import { VibeTasks } from './vibeTasks';
import { VibeViewProvider, type VibeMode } from './vibeView';
import { VibeWorkspace } from './vibeWorkspace';

export class VibeUnavailable extends Error {}

interface Session {
    model: string;
    baseUrl: string;
    workspacePath: string;
    project: VibeProjectContext;
    policy: string;
    runtime?: PiVibeSession;
}

function message(error: unknown): string {
    if (error instanceof VibeUnavailable || error instanceof EgoDiscoveryError || error instanceof VibeProjectPromptError
        || error instanceof VibeContextError) return error.message;
    const status = (error as { status?: number } | null)?.status;
    if (status === 401) return 'Сессия истекла. Войди в Cogito ещё раз.';
    if (status === 403) return 'Доступ к модели или ключу ограничен.';
    if (status === 404) return 'На этом сервере ещё нет раздела вайбкодинга.';
    if (status === 429) return 'Bifrost остановил запрос по лимиту. Проверь остаток токенов.';
    return 'Не удалось получить ответ от шлюза моделей. Попробуй ещё раз.';
}

export class VibeController implements vscode.Disposable {
    readonly view = new VibeViewProvider({
        ready: () => this.refresh(),
        prompt: (text, model, mode) => this.prompt(text, model, mode),
        stop: () => this.stop(),
        reset: () => this.reset(true),
        reviewAction: (id, action) => this.workspace.reviewAction(id, action),
        attachContext: kind => this.attachContext(kind),
        removeContext: id => this.setAttachments(this.attachments.filter(item => item.id !== id)),
        setAutoRead: autoRead => {
            if (this.autoRead !== autoRead) this.historyDirty = true;
            this.autoRead = autoRead;
            this.view.setAutoRead(autoRead);
            this.saveChat();
        },
    });
    private readonly workspace = new VibeWorkspace();
    private readonly tasks = new VibeTasks(tasks => {
        this.view.setTasks(tasks);
        this.historyDirty = true;
    });
    private session?: Session;
    private run?: AbortController;
    private refreshRequest?: AbortController;
    private opened = false;
    private autoRead = true;
    private reviewEpoch = 0;
    private readonly history?: VibeHistoryStore;
    private workspaceRoot?: string;
    private historyScope?: VibeHistoryScope;
    private historyLoading?: { root: string; promise: Promise<void> };
    private readonly historyWrites = new Set<Promise<void>>();
    private historyDirty = false;
    private lastModel?: string;
    private attachments: VibeAttachment[] = [];
    private choosingContext = false;

    constructor(private readonly getApi: () => EgoApi, storageUri?: vscode.Uri) {
        if (storageUri) this.history = new VibeHistoryStore(storageUri);
    }

    private showReview(review: VibeReview): void {
        this.view.setReview(review);
        this.historyDirty = true;
        if (review.state === 'applied') this.saveChat();
    }

    private async candidateRoot(): Promise<string | undefined> {
        if (!vscode.workspace.isTrusted) return undefined;
        if (this.workspaceRoot) return this.workspaceRoot;
        const folders = (vscode.workspace.workspaceFolders ?? []).filter(folder => folder.uri.scheme === 'file');
        const uri = vscode.window.activeTextEditor?.document.uri;
        const active = uri && vscode.workspace.getWorkspaceFolder(uri);
        const folder = active?.uri.scheme === 'file' ? active : folders.length === 1 ? folders[0] : undefined;
        return folder && await realpath(folder.uri.fsPath).catch(() => undefined);
    }

    private async chooseRoot(epoch: number): Promise<string> {
        if (!vscode.workspace.isTrusted) throw new VibeUnavailable('Открой доверенную рабочую папку.');
        if (this.workspaceRoot) return this.workspaceRoot;
        let root: string;
        try { root = await this.workspace.selectRoot(); }
        catch { throw new VibeUnavailable('Открой и выбери доверенную локальную папку проекта.'); }
        if (epoch !== this.reviewEpoch) throw new VibeUnavailable('Открой новую сессию вайбкодинга.');
        return this.workspaceRoot ??= root;
    }

    private async tryHistory(api: EgoApi, root: string): Promise<void> {
        const history = this.history;
        if (!history) return;
        if (this.historyLoading?.root === root) return this.historyLoading.promise;
        if (this.historyScope?.root === root) return;
        const epoch = this.reviewEpoch;
        const promise = (async () => {
            const current = () => epoch === this.reviewEpoch && this.historyLoading?.root === root
                && (!this.workspaceRoot || this.workspaceRoot === root);
            try {
                const { user_id } = await api.me();
                if (!current()) return;
                const scope = { origin: api.baseUrl, userId: user_id, root };
                const saved = await history.load(scope);
                if (!current()) return;
                this.historyScope = scope;
                if (this.lastModel) {
                    this.saveChat();
                    return;
                }
                if (!saved?.entries.length) return;
                this.workspaceRoot ??= root;
                this.lastModel = saved.model;
                this.autoRead = saved.autoRead;
                const restored = this.workspace.restoreDiffs(root, saved.diffs, review => {
                    if (epoch === this.reviewEpoch) this.showReview(review);
                });
                this.tasks.restore(saved.tasks);
                this.view.restoreChat(saved, restored);
                this.historyDirty = false;
            } catch { /* A missing or inaccessible history leaves the current chat usable. */ }
        })();
        this.historyLoading = { root, promise };
        await promise;
        if (this.historyLoading?.promise === promise) this.historyLoading = undefined;
    }

    private saveChat(): void {
        const { history, historyScope, lastModel } = this;
        if (!this.historyDirty || !history || !historyScope || !lastModel || historyScope.root !== this.workspaceRoot) return;
        const diffs = this.workspace.exportDiffs();
        const entries = this.view.saveEntries(new Set(diffs.map(diff => diff.id)));
        if (!entries.some(entry => 'role' in entry && entry.role === 'user')) return;
        this.historyDirty = false;
        const epoch = this.reviewEpoch;
        this.trackHistoryWrite(history.save(historyScope, {
            model: lastModel, autoRead: this.autoRead, entries, tasks: this.tasks.snapshot(), diffs,
        }).catch(() => {
            if (this.reviewEpoch === epoch && this.historyScope === historyScope) this.historyDirty = true;
        }));
    }

    private trackHistoryWrite(write: Promise<void>): void {
        const pending = write.catch(() => {});
        this.historyWrites.add(pending);
        void pending.then(() => this.historyWrites.delete(pending));
    }

    private setAttachments(attachments: VibeAttachment[]): void {
        this.attachments = attachments;
        this.view.setAttachments(attachments);
    }

    private async attachContext(kind: VibeContextKind): Promise<void> {
        if (this.run || this.choosingContext) return;
        const epoch = this.reviewEpoch;
        this.choosingContext = true;
        try {
            const api = this.getApi();
            const root = await this.chooseRoot(epoch);
            const attachment = await pickVibeAttachment(kind, root, api);
            if (!attachment || epoch !== this.reviewEpoch) return;
            const items = [...this.attachments, attachment];
            formatVibeAttachments(items); // Validate the combined budget before updating the composer.
            this.setAttachments(items);
        } catch (error) {
            if (epoch === this.reviewEpoch) this.view.addMessage('system', message(error));
        } finally {
            if (epoch === this.reviewEpoch) this.choosingContext = false;
        }
    }

    private async attachmentsFor(
        text: string, root: string, api: EgoApi, signal: AbortSignal,
    ): Promise<VibeAttachment[]> {
        const items = [...this.attachments];
        for (const kind of inlineVibeContextKinds(text)) {
            if (items.some(item => item.kind === kind)) continue;
            signal.throwIfAborted();
            const item = await pickVibeAttachment(kind, root, api);
            if (!item) throw new VibeUnavailable('Контекст не выбран. Запрос можно отправить после выбора.');
            items.push(item);
        }
        signal.throwIfAborted();
        return items;
    }

    private async access(api: EgoApi, signal: AbortSignal): Promise<VibeAccess> {
        const access = await api.getVibeAccess(signal);
        if (!access.enabled) throw new VibeUnavailable('Вайбкодинг пока выключен на этом сервере.');
        if (!access.granted) throw new VibeUnavailable('Доступ к пилоту выдаёт наставник.');
        const baseUrl = (await api.getDiscovery())?.vibe ?? access.base_url;
        if (!baseUrl || !Array.isArray(access.models) || !access.models.length) {
            throw new VibeUnavailable('У наставника пока нет настроенных моделей для этого ключа.');
        }
        return { ...access, base_url: baseUrl };
    }

    async refresh(): Promise<void> {
        this.opened = true;
        this.refreshRequest?.abort();
        const request = new AbortController();
        this.refreshRequest = request;
        try {
            const api = this.getApi();
            const access = await this.access(api, request.signal);
            if (request.signal.aborted) return;
            this.view.setAccess(access);
            if (this.history) {
                const root = await this.candidateRoot();
                if (root && !request.signal.aborted && !this.run) await this.tryHistory(api, root);
            }
        } catch (error) {
            if (!request.signal.aborted) this.view.setAccess(null, message(error));
        }
    }

    private async prompt(text: string, model: string, mode: VibeMode): Promise<void> {
        if (this.run || this.choosingContext) return;
        const request = new AbortController();
        this.run = request;
        this.refreshRequest?.abort();
        this.view.setBusy(true);
        try {
            const api = this.getApi();
            const access = await this.access(api, request.signal);
            request.signal.throwIfAborted();
            this.view.setAccess(access);
            if (!access.models.includes(model)) throw new VibeUnavailable('Эта модель больше не доступна.');
            let baseUrl: string;
            try { baseUrl = safeVibeUrl(access.base_url!); }
            catch { throw new VibeUnavailable('Адрес шлюза моделей должен использовать HTTPS или loopback.'); }

            const root = await this.chooseRoot(this.reviewEpoch);
            request.signal.throwIfAborted();
            await this.tryHistory(api, root);
            request.signal.throwIfAborted();
            const attachments = await this.attachmentsFor(text, root, api, request.signal);
            const packedContext = formatVibeAttachments(attachments);
            const policy = access.agent_policy;
            const policyKey = JSON.stringify(policy ?? null);
            const autoSkills = policy?.allow_skills !== false && policy?.require_read_approval !== true;

            let session = this.session;
            if (!session?.runtime || session.model !== model || session.baseUrl !== baseUrl
                || session.policy !== policyKey) {
                this.disposeSession();
                const workspacePath = root;
                const apiKey = await api.getVibeKey(request.signal);
                const docsTool = policy?.allow_docs_mcp === false ? undefined : createVibeDocsTool(await api.getDiscovery());
                const next: Session = {
                    model, baseUrl, workspacePath, policy: policyKey,
                    project: { instructions: [], skills: [] },
                };
                const reviewEpoch = this.reviewEpoch;
                const active = () => this.session === next && !!this.run && !this.run.signal.aborted;
                const runtime = await createPiVibeSession({
                    baseUrl, apiKey, model, instructorInstructions: policy?.instructions,
                    tools: [
                        ...this.workspace.tools(workspacePath, active, {
                            autoRead: () => policy?.require_read_approval !== true && this.autoRead,
                            onReview: review => {
                                if (reviewEpoch === this.reviewEpoch) this.showReview(review);
                            },
                        }).filter(tool => tool.name !== 'write_file' || policy?.allow_edits !== false),
                        ...this.tasks.tools,
                        ...(docsTool ? [docsTool] : []),
                        ...(autoSkills ? [{
                            name: 'load_skill',
                            description: 'Load a named project skill from the available skills catalog.',
                            parameters: {
                                type: 'object', properties: { name: { type: 'string' } },
                                required: ['name'], additionalProperties: false,
                            },
                            async execute(args: unknown, execution?: VibeToolExecution) {
                                execution?.signal?.throwIfAborted();
                                if (!active() || !vscode.workspace.isTrusted) throw new Error('Сессия вайбкодинга завершена.');
                                const name = (args as { name?: unknown } | null)?.name;
                                if (typeof name !== 'string') return 'Укажи имя skill из списка проекта.';
                                const result = await loadNamedVibeSkill(next.workspacePath, next.project, name);
                                execution?.signal?.throwIfAborted();
                                return result;
                            },
                        }] : []),
                    ],
                    onText: fragment => {
                        if (!active()) return;
                        this.view.appendText(fragment);
                        this.historyDirty = true;
                    },
                    onToolEvent: event => {
                        if (!active()) return;
                        this.view.setToolEvent(event);
                        this.historyDirty = true;
                    },
                });
                if (request.signal.aborted) {
                    runtime.dispose();
                    return;
                }
                const transcript = this.view.saveEntries(new Set()).flatMap(entry => {
                    if (!('role' in entry) || entry.role === 'system') return [];
                    const labels = entry.contexts?.map(context => context.label).join(', ');
                    return [{ role: entry.role, text: labels ? `${entry.text}\nКонтекст сообщения: ${labels}` : entry.text }];
                });
                runtime.restoreConversation(transcript);
                next.runtime = runtime;
                this.session = session = next;
            }
            if (!vscode.workspace.isTrusted) throw new VibeUnavailable('Открой доверенную рабочую папку.');
            const activeUri = vscode.window.activeTextEditor?.document.uri;
            session.project = await readVibeProjectContext(
                session.workspacePath, activeUri?.scheme === 'file' ? activeUri.fsPath : undefined,
                policy?.allow_skills !== false,
            );
            request.signal.throwIfAborted();
            const turn = await prepareVibeProjectPrompt(session.workspacePath, session.project, text, autoSkills);
            request.signal.throwIfAborted();
            this.lastModel = model;
            this.view.addMessage('user', text, attachments);
            this.setAttachments([]);
            this.historyDirty = true;
            this.saveChat();
            this.view.addMessage('assistant', '');
            try {
                const effectivePrompt = packedContext ? `${turn.prompt}\n\n${packedContext}` : turn.prompt;
                await session.runtime!.prompt(effectivePrompt, policy?.allow_edits === false ? 'plan' : mode, turn.guidance);
            } catch (error) {
                const status = (error as { status?: number } | null)?.status;
                if (!request.signal.aborted && (status === 401 || status === 403)) this.disposeSession();
                if (status === 401) throw new VibeUnavailable('Персональный ключ устарел. Отправь запрос ещё раз.');
                throw error;
            }
        } catch (error) {
            if (!request.signal.aborted) {
                this.view.addMessage('system', message(error));
                this.historyDirty = true;
            }
        } finally {
            if (this.run === request) {
                this.run = undefined;
                this.view.setBusy(false);
                this.saveChat();
                void this.refresh();
            }
        }
    }

    private disposeSession(): void {
        const runtime = this.session?.runtime;
        this.session = undefined;
        runtime?.dispose();
    }

    private stop(): void {
        if (!this.run || this.run.signal.aborted) return;
        this.run.abort();
        this.session?.runtime?.abort();
        this.view.addMessage('system', 'Остановлено.');
        this.historyDirty = true;
    }

    private reset(forget = false): void {
        if (forget) {
            if (this.history && this.historyScope) this.trackHistoryWrite(this.history.clear(this.historyScope));
        } else {
            this.saveChat();
            this.historyScope = undefined;
            this.workspaceRoot = undefined;
            this.autoRead = true;
            this.view.setAutoRead(true);
        }
        this.reviewEpoch++;
        this.run?.abort();
        this.run = undefined;
        this.refreshRequest?.abort();
        this.historyLoading = undefined;
        this.lastModel = undefined;
        this.attachments = [];
        this.choosingContext = false;
        this.disposeSession();
        this.workspace.clearReviews();
        this.tasks.clear();
        this.view.setBusy(false);
        this.view.clear();
        this.historyDirty = false;
    }

    accountChanged(): void {
        this.reset();
        this.view.setAccess(null);
        if (this.opened) void this.refresh();
    }

    dispose(): void {
        this.reset();
        this.workspace.dispose();
        this.view.dispose();
    }

    async shutdown(): Promise<void> {
        this.dispose();
        await Promise.all(this.historyWrites);
    }
}
