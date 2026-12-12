import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Script } from 'node:vm';
import type { WebviewView } from 'vscode';
import { VibeViewProvider } from '../vibeView';

function webviewView() {
    const messages: unknown[] = [];
    let receive: ((message: unknown) => Promise<void>) | undefined;
    let close: (() => void) | undefined;
    const webview = {
        html: '',
        options: {},
        onDidReceiveMessage(handler: typeof receive) {
            receive = handler;
            return { dispose() { receive = undefined; } };
        },
        async postMessage(message: unknown) {
            messages.push(structuredClone(message));
            return true;
        },
    };
    const view = {
        webview,
        onDidDispose(handler: typeof close) {
            close = handler;
            return { dispose() { close = undefined; } };
        },
    } as unknown as WebviewView;
    return { view, messages, webview, receive: (message: unknown) => receive?.(message), close: () => close?.() };
}

test('vibe view checks the allowed model and sends only UI access fields', async () => {
    const prompts: unknown[] = [];
    let stops = 0;
    let resets = 0;
    const widget = webviewView();
    const access = { models: ['p/code'], token_limit: 100, tokens_used: 40, window_hours: 24, api_key: 'secret-test-key' };
    const provider = new VibeViewProvider({
        ready: async () => { provider.setAccess(access); },
        prompt: async (...args) => { prompts.push(args); },
        stop: () => { stops++; },
        reset: () => { resets++; },
        reviewAction: async () => {},
        setAutoRead: () => {},
    });
    provider.resolveWebviewView(widget.view);
    assert.deepEqual(widget.webview.options, { enableScripts: true, localResourceRoots: [] });
    const script = widget.webview.html.match(/<script nonce="([^"]+)">([\s\S]*)<\/script>/);
    assert.ok(script);
    assert.match(widget.webview.html, /default-src 'none'/);
    assert.ok(widget.webview.html.includes(`script-src 'nonce-${script[1]}'`));
    assert.doesNotThrow(() => new Script(script[2]));
    const valid = { type: 'prompt', prompt: ' Build this ', model: 'p/code', mode: 'plan' };
    await widget.receive(valid);
    await widget.receive({ type: 'ready' });
    assert.deepEqual(widget.messages.at(-1), {
        type: 'access', access: { models: ['p/code'], token_limit: 100, tokens_used: 40, window_hours: 24 }, message: '',
    });
    assert.doesNotMatch(JSON.stringify(widget.messages), /secret-test-key/);
    await widget.receive({ ...valid, model: 'p/other' });
    await widget.receive({ ...valid, mode: 'unknown' });
    await widget.receive(valid);
    provider.setBusy(true);
    await widget.receive(valid);
    await widget.receive({ type: 'stop' });
    await widget.receive({ type: 'reset' });
    assert.deepEqual(prompts, [['Build this', 'p/code', 'plan']]);
    assert.equal(stops, 1);
    assert.equal(resets, 1);
});

test('vibe view streams separate text deltas, restores a view and clears its chat', async () => {
    let stops = 0;
    const provider = new VibeViewProvider({
        ready: async () => {}, prompt: async () => {}, stop: () => { stops++; }, reset: () => {},
        reviewAction: async () => {}, setAutoRead: () => {},
    });
    const original = webviewView();
    provider.resolveWebviewView(original.view);
    await original.receive({ type: 'ready' });
    provider.setBusy(true);
    provider.addMessage('user', 'Prompt');
    provider.addMessage('assistant', '');
    provider.appendText('Hello ');
    provider.appendText('<script>plain</script>');
    assert.deepEqual(original.messages.slice(-3), [
        { type: 'message', message: { role: 'assistant', text: '' } },
        { type: 'delta', text: 'Hello ' },
        { type: 'delta', text: '<script>plain</script>' },
    ]);
    original.close();
    assert.equal(stops, 1);
    provider.setBusy(false);
    const reopened = webviewView();
    provider.resolveWebviewView(reopened.view);
    await reopened.receive({ type: 'ready' });
    assert.deepEqual(reopened.messages[0], {
        type: 'snapshot', access: null, message: 'Проверяю доступ…', busy: false, autoRead: true, tasks: [], attachments: [],
        messages: [
            { role: 'user', text: 'Prompt' },
            { role: 'assistant', text: 'Hello <script>plain</script>', html: '<p>Hello &lt;script&gt;plain&lt;/script&gt;</p>\n' },
        ],
    });
    provider.clear();
    assert.deepEqual(reopened.messages.at(-1), { type: 'clear' });
    provider.dispose();
    provider.addMessage('system', 'Ignored by a disconnected view');
    assert.deepEqual(reopened.messages.at(-1), { type: 'clear' });
});

test('context chips expose labels and restored chat keeps accepted diffs only', async () => {
    const chosen: string[] = [];
    const fixture = { id: 'file-1', kind: 'file', label: 'src/main.py', text: 'private fixture source' } as const;
    const provider = new VibeViewProvider({
        ready: async () => {}, prompt: async () => {}, stop: () => {}, reset: () => {},
        reviewAction: async () => {}, setAutoRead: () => {},
        attachContext: async kind => { chosen.push(kind); provider.setAttachments([fixture]); },
        removeContext: id => { chosen.push(id); provider.setAttachments([]); },
    });
    const widget = webviewView();
    provider.resolveWebviewView(widget.view);
    await widget.receive({ type: 'ready' });
    await widget.receive({ type: 'attachContext', kind: 'file' });
    await widget.receive({ type: 'removeContext', id: 'other' });
    assert.deepEqual(widget.messages.at(-1), { type: 'attachments', attachments: [{
        id: 'file-1', kind: 'file', label: 'src/main.py',
    }] });
    await widget.receive({ type: 'removeContext', id: 'file-1' });
    assert.deepEqual(chosen, ['file', 'file-1']);

    provider.addMessage('user', 'Review this.', [fixture]);
    provider.setReview({ id: 'done', operation: 'write_file', path: 'src/main.py', state: 'applied', hasDiff: true });
    provider.setReview({ id: 'old', operation: 'write_file', path: 'src/other.py', state: 'pending', hasDiff: true });
    const entries = provider.saveEntries(new Set(['done', 'old']));
    provider.clear();
    provider.restoreChat({
        model: 'p/code', autoRead: false, entries, diffs: [],
        tasks: [{ id: 'review', title: 'Review changes', status: 'in_progress' }],
    }, new Set(['done']));
    const snapshot = widget.messages.at(-1);
    assert.match(JSON.stringify(snapshot), /"preferredModel":"p\/code"/);
    assert.match(JSON.stringify(snapshot), /"state":"applied","hasDiff":true/);
    assert.match(JSON.stringify(snapshot), /"state":"cancelled","hasDiff":false/);
    assert.doesNotMatch(JSON.stringify(widget.messages), /private fixture source/);
});

test('tool activity is ordered with messages and leaves one completed or interrupted row', async () => {
    const provider = new VibeViewProvider({
        ready: async () => {}, prompt: async () => {}, stop: () => {}, reset: () => {},
        reviewAction: async () => {}, setAutoRead: () => {},
    });
    const widget = webviewView();
    provider.resolveWebviewView(widget.view);
    await widget.receive({ type: 'ready' });
    provider.setBusy(true);
    provider.addMessage('assistant', 'Читаю.');
    provider.setToolEvent({ id: 'read', name: 'read_file', path: 'main.py', status: 'running' });
    provider.setToolEvent({ id: 'read', name: 'read_file', path: 'main.py', status: 'done' });
    provider.appendText('Вот результат.');
    provider.setToolEvent({ id: 'edit', name: 'write_file', path: 'main.py', status: 'running' });
    provider.setBusy(false);
    const reopened = webviewView();
    provider.resolveWebviewView(reopened.view);
    await reopened.receive({ type: 'ready' });
    const snapshot = reopened.messages[0] as { messages: Array<{ id?: string; status?: string; text?: string }> };
    assert.deepEqual(snapshot.messages.map(entry => entry.text ?? entry.id), ['Читаю.', 'read', 'Вот результат.', 'edit']);
    assert.deepEqual(snapshot.messages.flatMap(entry => entry.status ?? []), ['done', 'stopped']);
});

test('approvals update their existing tool card and accept only current actions while Pi is busy', async () => {
    const actions: string[] = [];
    const review = { id: 'edit', operation: 'write_file', path: 'main.py', state: 'pending', hasDiff: true } as const;
    const provider = new VibeViewProvider({
        ready: async () => {}, prompt: async () => {}, stop: () => {}, reset: () => {},
        setAutoRead: autoRead => provider.setAutoRead(autoRead),
        reviewAction: async (id, action) => {
            actions.push(`${id}/${action}`);
            if (action === 'approve') provider.setReview({ ...review, state: 'applied' });
        },
    });
    const widget = webviewView();
    provider.resolveWebviewView(widget.view);
    await widget.receive({ type: 'ready' });
    await widget.receive({ type: 'setAutoRead', autoRead: false });
    assert.deepEqual(widget.messages.at(-1), { type: 'policy', autoRead: false });
    provider.setBusy(true);
    provider.setToolEvent({ id: 'edit', name: 'write_file', status: 'running' });
    provider.setReview(review);
    await widget.receive({ type: 'reviewAction', id: 'other', action: 'approve' });
    await widget.receive({ type: 'reviewAction', id: 'edit', action: 'preview' });
    await widget.receive({ type: 'reviewAction', id: 'edit', action: 'approve' });
    await widget.receive({ type: 'reviewAction', id: 'edit', action: 'reject' });
    provider.setToolEvent({ id: 'edit', name: 'write_file', status: 'done' });
    assert.deepEqual(widget.messages.at(-1), {
        type: 'tool', tool: { kind: 'tool', id: 'edit', name: 'write_file', path: 'main.py', status: 'done',
            review: { ...review, state: 'applied' } },
    });
    await widget.receive({ type: 'reviewAction', id: 'edit', action: 'preview' });
    provider.clear();
    await widget.receive({ type: 'reviewAction', id: 'edit', action: 'preview' });
    assert.deepEqual(actions, ['edit/preview', 'edit/approve', 'edit/preview']);
});
