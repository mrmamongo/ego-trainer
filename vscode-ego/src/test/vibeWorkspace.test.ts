import assert from 'node:assert/strict';
import { mkdtemp, realpath, rmdir, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test, type TestContext } from 'node:test';
import type { VibeReview } from '../vibeReview';

class Uri {
    constructor(readonly fsPath: string, readonly scheme = 'file', readonly query = '') {}
    static file(file: string) { return new Uri(file); }
    static from({ scheme, path, query }: { scheme: string; path: string; query: string }) {
        return new Uri(path, scheme, query);
    }
    with({ query }: { query: string }) { return new Uri(this.fsPath, this.scheme, query); }
    toString() { return `${this.scheme}:${this.fsPath}?${this.query}`; }
}

class WorkspaceEdit {
    readonly replacements: { uri: Uri; text: string }[] = [];
    readonly creations: { uri: Uri; options: unknown }[] = [];
    replace(uri: Uri, _range: unknown, text: string) { this.replacements.push({ uri, text }); }
    createFile(uri: Uri, options: unknown) { this.creations.push({ uri, options }); }
    insert(uri: Uri, _position: unknown, text: string) { this.replacements.push({ uri, text }); }
}

interface Fixture {
    file: string;
    document: { version: number; isClosed: boolean; getText(): string; positionAt(offset: number): number };
    edits: WorkspaceEdit[];
    previews: { before: Uri; after: Uri; title: string }[];
    previewText(uri: Uri): string;
    findCalls: number;
}

let fixture: Fixture;
const disposable = { dispose() {} };
const vscode = {
    Uri,
    WorkspaceEdit,
    Range: class {},
    Position: class {},
    RelativePattern: class {},
    EventEmitter: class { event = () => disposable; fire() {} dispose() {} },
    commands: {
        async executeCommand(command: string, before: Uri, after: Uri, title: string) {
            assert.equal(command, 'vscode.diff');
            fixture.previews.push({ before, after, title });
        },
    },
    workspace: {
        isTrusted: true,
        registerTextDocumentContentProvider(_scheme: string, provider: { provideTextDocumentContent(uri: Uri): string }) {
            fixture.previewText = uri => provider.provideTextDocumentContent(uri);
            return disposable;
        },
        async findFiles() {
            fixture.findCalls++;
            return [Uri.file(fixture.file)];
        },
        async openTextDocument(uri: Uri) {
            assert.equal(uri.fsPath, fixture.file);
            return fixture.document;
        },
        async applyEdit(edit: WorkspaceEdit) {
            fixture.edits.push(edit);
            return true;
        },
    },
};

const moduleLoader = require('node:module') as { _load(name: string, ...args: unknown[]): unknown };
const originalLoad = moduleLoader._load;
moduleLoader._load = (name, ...args) => name === 'vscode' ? vscode : originalLoad.call(moduleLoader, name, ...args);
const { VibeWorkspace } = require('../vibeWorkspace') as typeof import('../vibeWorkspace');
moduleLoader._load = originalLoad;

async function workspaceFixture(t: TestContext) {
    const root = await realpath(await mkdtemp(join(tmpdir(), 'cogito-vibe-review-')));
    const file = join(root, 'main.py');
    const newFile = join(root, 'new.py');
    await writeFile(file, 'disk version\n');
    fixture = {
        file,
        document: { version: 1, isClosed: false, getText: () => 'unsaved buffer\n', positionAt: offset => offset },
        edits: [], previews: [], previewText: () => '', findCalls: 0,
    };
    const workspace = new VibeWorkspace();
    t.after(async () => {
        workspace.dispose();
        await unlink(file);
        await unlink(newFile).catch(error => { if (error.code !== 'ENOENT') throw error; });
        await rmdir(root);
    });
    const reviews: VibeReview[] = [];
    const pending = new Map<string, (review: VibeReview) => void>();
    let autoRead = true;
    const tools = workspace.tools(root, () => true, {
        autoRead: () => autoRead,
        onReview(review) {
            reviews.push(review);
            if (review.state === 'pending') pending.get(review.id)?.(review);
        },
    });
    return {
        workspace, root, reviews, setAutoRead: (value: boolean) => { autoRead = value; },
        waitForReview: (id: string) => new Promise<VibeReview>(resolve => pending.set(id, resolve)),
        run: (operation: string, args: unknown, id: string, signal?: AbortSignal) =>
            tools.find(tool => tool.name === operation)!.execute(args, { id, signal }),
        file, newFile,
    };
}

test('settled diff snapshots can reopen after restore without granting an edit action', { timeout: 5000 }, async t => {
    const { workspace, root, waitForReview, run } = await workspaceFixture(t);
    const queued = waitForReview('saved');
    const write = run('write_file', { path: 'main.py', text: 'after restore\n' }, 'saved');
    await queued;
    assert.deepEqual(workspace.exportDiffs(), []);
    await workspace.reviewAction('saved', 'approve');
    await write;
    const diffs = workspace.exportDiffs();
    assert.deepEqual(diffs, [{ id: 'saved', path: 'main.py', before: 'unsaved buffer\n', after: 'after restore\n', state: 'applied' }]);
    assert.equal(fixture.edits.length, 1);
    workspace.clearReviews();
    const next = new VibeWorkspace();
    t.after(() => next.dispose());
    assert.deepEqual([...next.restoreDiffs(root, [
        ...diffs,
        { ...diffs[0], id: 'escape', path: '../main.py' },
        { ...diffs[0], id: 'private', path: '.env' },
    ])], ['saved']);
    await next.reviewAction('saved', 'approve');
    assert.equal(fixture.edits.length, 1);
    await next.reviewAction('saved', 'preview');
    const preview = fixture.previews.at(-1)!;
    assert.equal(fixture.previewText(preview.before), 'unsaved buffer\n');
    assert.equal(fixture.previewText(preview.after), 'after restore\n');
    assert.deepEqual(next.exportDiffs(), diffs);
});

test('manual read/list waits for permission while auto-read does not', { timeout: 5000 }, async t => {
    const { workspace, reviews, setAutoRead, waitForReview, run } = await workspaceFixture(t);
    assert.equal(await run('read_file', { path: 'main.py' }, 'auto-read'), 'unsaved buffer\n');
    assert.equal(reviews.length, 0);

    setAutoRead(false);
    const waitingList = waitForReview('list');
    const list = run('list_files', {}, 'list');
    assert.equal((await waitingList).hasDiff, false);
    assert.equal(fixture.findCalls, 0);
    await workspace.reviewAction('list', 'approve');
    assert.equal(await list, 'main.py');
    assert.equal(fixture.findCalls, 1);
    assert.equal(reviews.at(-1)?.state, 'allowed');

    const waitingRead = waitForReview('read');
    const read = run('read_file', { path: 'main.py' }, 'read');
    assert.equal((await waitingRead).path, 'main.py');
    await workspace.reviewAction('read', 'reject');
    assert.match(await read, /отклонил/);
    assert.equal(reviews.at(-1)?.state, 'rejected');
});

test('write review opens a stable diff and applies the unsaved buffer change once', { timeout: 5000 }, async t => {
    const { workspace, reviews, waitForReview, run } = await workspaceFixture(t);
    const waiting = waitForReview('write');
    const write = run('write_file', { path: 'main.py', text: 'proposed content\n' }, 'write');
    assert.equal((await waiting).hasDiff, true);
    assert.equal(fixture.previews.length, 1);
    assert.equal(fixture.edits.length, 0);
    await workspace.reviewAction('write', 'preview');
    const { before, after } = fixture.previews[0];
    assert.equal(fixture.previews[1].before.toString(), before.toString());
    assert.equal(fixture.previews[1].after.toString(), after.toString());
    assert.equal(fixture.previewText(before), 'unsaved buffer\n');
    assert.equal(fixture.previewText(after), 'proposed content\n');

    await Promise.all([workspace.reviewAction('write', 'approve'), workspace.reviewAction('write', 'approve')]);
    assert.match(await write, /Правка применена/);
    assert.equal(fixture.edits.length, 1);
    assert.deepEqual(fixture.edits[0].replacements, [{ uri: Uri.file(fixture.file), text: 'proposed content\n' }]);
    assert.deepEqual(reviews.map(review => review.state), ['pending', 'applying', 'applied']);
    await workspace.reviewAction('write', 'preview');
    assert.equal(fixture.previews[2].before.toString(), before.toString());
    workspace.clearReviews();
    assert.equal(fixture.previewText(before), '');
    await workspace.reviewAction('write', 'preview');
    assert.equal(fixture.previews.length, 3);
});

for (const change of ['editor', 'disk', 'new-file'] as const) {
    test(`write approval detects ${change} conflict and leaves the diff available`, { timeout: 5000 }, async t => {
        const { workspace, reviews, waitForReview, run, file, newFile } = await workspaceFixture(t);
        const waiting = waitForReview('conflict');
        const name = change === 'new-file' ? 'new.py' : 'main.py';
        const write = run('write_file', { path: name, text: 'proposed content\n' }, 'conflict');
        await waiting;
        if (change === 'editor') fixture.document.version++;
        else await writeFile(change === 'disk' ? file : newFile, 'newer contents\n');
        await workspace.reviewAction('conflict', 'approve');
        assert.match(await write, /Правка не применена/);
        assert.equal(fixture.edits.length, 0);
        assert.equal(reviews.at(-1)?.state, 'conflict');
        await workspace.reviewAction('conflict', 'preview');
        assert.equal(fixture.previews.length, 2);
    });
}

test('reject, abort and clear all settle a pending review without a write', { timeout: 5000 }, async t => {
    const { workspace, reviews, waitForReview, run } = await workspaceFixture(t);
    const writeArgs = { path: 'main.py', text: 'proposed content\n' };
    let waiting = waitForReview('reject');
    const rejected = run('write_file', writeArgs, 'reject');
    await waiting;
    await workspace.reviewAction('reject', 'reject');
    assert.match(await rejected, /отклонил/);
    assert.equal(reviews.at(-1)?.state, 'rejected');
    await workspace.reviewAction('reject', 'preview');
    assert.equal(fixture.previews.length, 2);

    const controller = new AbortController();
    waiting = waitForReview('abort');
    const aborted = run('write_file', writeArgs, 'abort', controller.signal);
    await waiting;
    controller.abort();
    assert.match(await aborted, /отменено/);
    assert.equal(reviews.at(-1)?.state, 'cancelled');
    assert.equal(reviews.at(-1)?.hasDiff, false);

    waiting = waitForReview('clear');
    const cleared = run('write_file', writeArgs, 'clear');
    await waiting;
    workspace.clearReviews();
    assert.match(await cleared, /отменено/);
    for (const id of ['reject', 'abort', 'clear']) await workspace.reviewAction(id, 'approve');
    assert.equal(fixture.edits.length, 0);
});
