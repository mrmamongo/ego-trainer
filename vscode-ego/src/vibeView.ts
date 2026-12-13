import type { Disposable, Webview, WebviewView, WebviewViewProvider } from 'vscode';
import type { VibeAgentPolicy } from './api';
import type { VibeAttachment, VibeContextKind } from './vibeContext';
import type { VibeSavedChat, VibeSavedEntry } from './vibeHistory';
import { renderVibeMarkdown } from './vibeMarkdown';
import { renderVibeViewHtml } from './vibeViewHtml';
import type { VibeReview, VibeReviewAction } from './vibeReview';
import type { VibeTask } from './vibeTasks';

export type VibeMode = 'plan' | 'edit';
type AttachmentLabel = Pick<VibeAttachment, 'id' | 'kind' | 'label'>;

export interface VibeToolEvent {
    id: string;
    name: string;
    path?: string;
    status: 'running' | 'done' | 'failed';
}

interface VibeViewAccess {
    models: string[];
    token_limit: number | null;
    tokens_used: number | null;
    window_hours: number | null;
    agent_policy?: Pick<VibeAgentPolicy, 'allow_edits' | 'require_read_approval'>;
}

interface VibeViewCallbacks {
    ready(): Promise<void>;
    prompt(prompt: string, model: string, mode: VibeMode): Promise<void>;
    stop(): void;
    reset(): void;
    reviewAction(id: string, action: VibeReviewAction): Promise<void>;
    setAutoRead(autoRead: boolean): void;
    attachContext?(kind: VibeContextKind): Promise<void>;
    removeContext?(id: string): void;
}

interface ChatMessage {
    role: 'user' | 'assistant' | 'system';
    text: string;
    html?: string;
    contexts?: AttachmentLabel[];
}

type ChatTool = Omit<VibeToolEvent, 'status'> & {
    kind: 'tool';
    status: VibeToolEvent['status'] | 'stopped';
    review?: VibeReview;
};

interface ViewConnection {
    webview: Webview;
    ready: boolean;
    subscriptions: Disposable[];
}

export class VibeViewProvider implements WebviewViewProvider, Disposable {
    private connection?: ViewConnection;
    private messages: (ChatMessage | ChatTool)[] = [];
    private readonly tools = new Map<string, ChatTool>();
    private stream?: ChatMessage;
    private access: VibeViewAccess | null = null;
    private accessMessage = 'Проверяю доступ…';
    private busy = false;
    private autoRead = true;
    private tasks: VibeTask[] = [];
    private attachments: AttachmentLabel[] = [];
    private preferredModel?: string;
    private chatRevision = 0;

    constructor(private readonly callbacks: VibeViewCallbacks) {}

    resolveWebviewView(view: WebviewView): void {
        this.disconnect();
        const connection: ViewConnection = { webview: view.webview, ready: false, subscriptions: [] };
        this.connection = connection;
        view.webview.options = { enableScripts: true, localResourceRoots: [] };
        connection.subscriptions.push(
            view.webview.onDidReceiveMessage(message => this.onMessage(connection, message)),
            view.onDidDispose(() => {
                if (this.connection !== connection) return;
                this.disconnect();
                if (this.busy) this.callbacks.stop();
            }),
        );
        view.webview.html = renderVibeViewHtml();
    }

    setAccess(access: VibeViewAccess | null, message?: string): void {
        this.access = access ? {
            models: [...access.models],
            token_limit: access.token_limit,
            tokens_used: access.tokens_used,
            window_hours: access.window_hours,
            ...(access.agent_policy ? { agent_policy: {
                allow_edits: access.agent_policy.allow_edits,
                require_read_approval: access.agent_policy.require_read_approval,
            } } : {}),
        } : null;
        this.accessMessage = message ?? (access ? '' : 'Проверяю доступ…');
        this.post({ type: 'access', access: this.access, message: this.accessMessage });
    }

    addMessage(role: ChatMessage['role'], text: string, contexts?: readonly VibeAttachment[]): void {
        this.finishStream();
        const message: ChatMessage = { role, text, ...(contexts?.length ? { contexts: attachmentLabels(contexts) } : {}) };
        this.messages.push(message);
        this.stream = role === 'assistant' ? message : undefined;
        this.post({ type: 'message', message });
    }

    appendText(text: string): void {
        if (!text) return;
        if (this.stream) {
            this.stream.text += text;
            this.post({ type: 'delta', text });
        } else {
            this.addMessage('assistant', text);
        }
    }

    setToolEvent(event: VibeToolEvent): void {
        const tool = this.getOrAddTool(event);
        tool.status = event.status;
        this.post({ type: 'tool', tool });
    }

    setReview(review: VibeReview): void {
        const tool = this.getOrAddTool({
            id: review.id, name: review.operation, path: review.path, status: 'running',
        });
        if (review.path) tool.path = review.path;
        tool.review = review;
        this.post({ type: 'tool', tool });
    }

    setAutoRead(autoRead: boolean): void {
        this.autoRead = autoRead;
        this.post({ type: 'policy', autoRead });
    }

    setTasks(tasks: VibeTask[]): void {
        this.tasks = tasks.map(({ id, title, status }) => ({ id, title, status }));
        this.post({ type: 'tasks', tasks: this.tasks });
    }

    setAttachments(attachments: readonly VibeAttachment[]): void {
        this.attachments = attachmentLabels(attachments);
        this.post({ type: 'attachments', attachments: this.attachments });
    }

    saveEntries(diffIds: ReadonlySet<string>): VibeSavedEntry[] {
        return this.messages.map(entry => {
            if ('role' in entry) {
                return { role: entry.role, text: entry.text,
                    ...(entry.contexts ? { contexts: attachmentLabels(entry.contexts) } : {}) };
            }
            const pending = entry.review?.state === 'pending' || entry.review?.state === 'applying';
            const review = entry.review && {
                ...entry.review, state: pending ? 'cancelled' as const : entry.review.state,
                hasDiff: !pending && diffIds.has(entry.id),
            };
            return { ...entry, status: entry.status === 'running' ? 'stopped' : entry.status, review };
        });
    }

    restoreChat(chat: VibeSavedChat, diffIds: ReadonlySet<string>): void {
        this.chatRevision++;
        this.stream = undefined;
        this.tools.clear();
        this.autoRead = chat.autoRead;
        this.tasks = chat.tasks.map(task => ({ ...task }));
        this.preferredModel = chat.model;
        this.messages = chat.entries.map(entry => {
            if ('role' in entry) {
                return { ...entry, html: entry.role === 'assistant' && entry.text ? renderVibeMarkdown(entry.text) : undefined };
            }
            const tool: ChatTool = { ...entry, review: entry.review && {
                ...entry.review, hasDiff: diffIds.has(entry.id),
            } };
            this.tools.set(tool.id, tool);
            return tool;
        });
        this.postSnapshot();
    }

    private postSnapshot(): void {
        this.post({ type: 'snapshot', access: this.access, message: this.accessMessage, busy: this.busy,
            messages: this.messages, autoRead: this.autoRead, tasks: this.tasks,
            attachments: this.attachments, ...(this.preferredModel ? { preferredModel: this.preferredModel } : {}) });
    }

    private getOrAddTool(event: VibeToolEvent): ChatTool {
        const existing = this.tools.get(event.id);
        if (existing) return existing;
        this.finishStream();
        const tool: ChatTool = { kind: 'tool', ...event };
        this.tools.set(tool.id, tool);
        this.messages.push(tool);
        return tool;
    }

    setBusy(busy: boolean): void {
        this.busy = busy;
        if (!busy) {
            this.finishStream();
            for (const tool of this.tools.values()) {
                if (tool.status !== 'running') continue;
                tool.status = 'stopped';
                this.post({ type: 'tool', tool });
            }
        }
        this.post({ type: 'busy', busy });
    }

    clear(): void {
        this.chatRevision++;
        this.messages = [];
        this.tools.clear();
        this.tasks = [];
        this.attachments = [];
        this.preferredModel = undefined;
        this.stream = undefined;
        this.post({ type: 'clear' });
    }

    private finishStream(): void {
        const message = this.stream;
        this.stream = undefined;
        if (!message?.text) return;
        message.html = renderVibeMarkdown(message.text);
        this.post({ type: 'render', html: message.html });
    }

    dispose(): void {
        this.disconnect();
    }

    private disconnect(): void {
        const connection = this.connection;
        this.connection = undefined;
        connection?.subscriptions.forEach(disposable => disposable.dispose());
    }

    private post(message: object): void {
        const connection = this.connection;
        if (connection?.ready) void connection.webview.postMessage(message).then(undefined, () => undefined);
    }

    private async onMessage(connection: ViewConnection, value: unknown): Promise<void> {
        if (this.connection !== connection || !value || typeof value !== 'object') return;
        const message = value as {
            type?: unknown; prompt?: unknown; model?: unknown; mode?: unknown;
            id?: unknown; action?: unknown; autoRead?: unknown; kind?: unknown;
        };
        if (message.type === 'ready') {
            connection.ready = true;
            this.postSnapshot();
            await this.refresh(connection);
            return;
        }
        if (!connection.ready) return;
        if (message.type === 'refresh') await this.refresh(connection);
        else if (message.type === 'stop' && this.busy) this.callbacks.stop();
        else if (message.type === 'reset') this.callbacks.reset();
        else if (message.type === 'attachContext' && !this.busy &&
            (message.kind === 'file' || message.kind === 'selection' || message.kind === 'task')) {
            await this.callbacks.attachContext?.(message.kind);
        } else if (message.type === 'removeContext' && !this.busy && typeof message.id === 'string'
            && this.attachments.some(attachment => attachment.id === message.id)) {
            this.callbacks.removeContext?.(message.id);
        } else if (message.type === 'setAutoRead' && typeof message.autoRead === 'boolean') {
            this.callbacks.setAutoRead(message.autoRead);
        } else if (message.type === 'reviewAction' && typeof message.id === 'string'
            && (message.action === 'preview' || message.action === 'approve' || message.action === 'reject')) {
            const review = this.tools.get(message.id)?.review;
            if (!review || (message.action === 'preview' ? !review.hasDiff : review.state !== 'pending')) return;
            const revision = this.chatRevision;
            try {
                await this.callbacks.reviewAction(message.id, message.action);
            } catch {
                if (this.connection === connection && this.chatRevision === revision) {
                    this.addMessage('system', 'Не удалось открыть или обработать предложение Pi.');
                }
            }
        } else if (message.type === 'prompt' && !this.busy && typeof message.prompt === 'string'
            && typeof message.model === 'string'
            && (message.mode === 'plan' || message.mode === 'edit')
            && this.access?.models.includes(message.model)) {
            const prompt = message.prompt.trim();
            if (!prompt || prompt.length > 20000) return;
            const revision = this.chatRevision;
            try {
                await this.callbacks.prompt(prompt, message.model, message.mode);
            } catch {
                if (this.connection === connection && this.chatRevision === revision) {
                    this.addMessage('system', 'Не удалось отправить сообщение. Попробуй ещё раз.');
                }
            }
        }
    }

    private async refresh(connection: ViewConnection): Promise<void> {
        try {
            await this.callbacks.ready();
        } catch {
            if (this.connection === connection) this.setAccess(null, 'Не удалось проверить доступ. Попробуй ещё раз.');
        }
    }
}

function attachmentLabels(attachments: readonly AttachmentLabel[]): AttachmentLabel[] {
    return attachments.map(({ id, kind, label }) => ({ id, kind, label }));
}
