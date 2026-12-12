import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Uri } from 'vscode';
import type { VibeHistoryScope, VibeSavedChat } from '../vibeHistory';

const files = new Map<string, Uint8Array>();
const operations: string[] = [];
let failRename = false;

const missing = () => Object.assign(new Error('File not found'), { code: 'FileNotFound' });
class MockUri {
    constructor(readonly value: string) {}
    static joinPath(parent: MockUri, ...segments: string[]) {
        return new MockUri([parent.value, ...segments].join('/'));
    }
}
const vscode = {
    Uri: MockUri,
    workspace: { fs: {
        async createDirectory() {},
        async stat(uri: MockUri) {
            const bytes = files.get(uri.value);
            if (!bytes) throw missing();
            return { size: bytes.byteLength };
        },
        async readFile(uri: MockUri) {
            const bytes = files.get(uri.value);
            if (!bytes) throw missing();
            return bytes;
        },
        async writeFile(uri: MockUri, bytes: Uint8Array) {
            assert.match(uri.value, /\.tmp$/);
            operations.push('write');
            files.set(uri.value, bytes);
        },
        async rename(from: MockUri, to: MockUri, options: { overwrite: boolean }) {
            assert.equal(options.overwrite, true);
            if (failRename) throw new Error('Rename blocked');
            operations.push('rename');
            files.set(to.value, files.get(from.value)!);
            files.delete(from.value);
        },
        async delete(uri: MockUri) {
            operations.push('delete');
            if (!files.delete(uri.value)) throw missing();
        },
    } },
};

const loader = require('node:module') as { _load(name: string, ...args: unknown[]): unknown };
const load = loader._load;
loader._load = (name, ...args) => name === 'vscode' ? vscode : load.call(loader, name, ...args);
const { VibeHistoryStore } = require('../vibeHistory') as typeof import('../vibeHistory');
loader._load = load;

const scope: VibeHistoryScope = { origin: 'https://cogito.test', userId: 'student-id', root: 'C:/workspace/project' };
const makeStore = () => {
    files.clear();
    operations.length = 0;
    failRename = false;
    return new VibeHistoryStore(new MockUri('extension-storage') as unknown as Uri);
};
const chat = (text: string): VibeSavedChat => ({
    model: 'model/test', autoRead: false, entries: [{ role: 'user', text }], tasks: [], diffs: [],
});

test('last chat uses an opaque exact server, account and workspace key', async () => {
    const store = makeStore();
    await store.save(scope, chat('original'));
    assert.deepEqual([...files.keys()].map(key => key.replace(/[a-f0-9]{64}/, 'HASH')), ['extension-storage/vibe-history/HASH.json']);
    assert.deepEqual(await store.load(scope), chat('original'));
    assert.equal(await store.load({ ...scope, userId: 'other' }), null);
    assert.equal(await store.load({ ...scope, origin: 'https://other.test' }), null);
    assert.equal(await store.load({ ...scope, root: 'C:/workspace/other' }), null);
    const snapshot = chat('updated');
    const save = store.save(scope, snapshot);
    snapshot.entries = [];
    assert.deepEqual(await store.load(scope), chat('updated'));
    await save;
});

test('queued writes and clear are ordered and failed commits leave the previous snapshot', async () => {
    const store = makeStore();
    await Promise.all([store.save(scope, chat('first')), store.save(scope, chat('second'))]);
    assert.deepEqual(operations, ['write', 'rename', 'write', 'rename']);
    failRename = true;
    await assert.rejects(store.save(scope, chat('broken')), /Rename blocked/);
    assert.deepEqual(await store.load(scope), chat('second'));
    assert.equal(files.size, 1);
    failRename = false;
    await Promise.all([store.save(scope, chat('third')), store.clear(scope)]);
    assert.equal(await store.load(scope), null);
    assert.equal(files.size, 0);
});

test('persisted chats drop private fields and restore only settled matching diffs', async () => {
    const store = makeStore();
    const value = {
        ...chat('Explain'), token: 'mock-secret',
        entries: [
            { role: 'user', text: 'Explain', html: '<img src="bad">', contexts: [{ id: 'f1', kind: 'file', label: 'src/main.ts', text: 'attachment-secret' }] },
            { kind: 'tool', id: 'pending', name: 'write_file', status: 'running', fullToolResult: 'large-tool-payload',
                review: { id: 'pending', operation: 'write_file', path: 'src/main.ts', state: 'pending', hasDiff: true } },
            { kind: 'tool', id: 'saved', name: 'write_file', status: 'done',
                review: { id: 'saved', operation: 'write_file', path: 'src/main.ts', state: 'applied', hasDiff: true } },
        ],
        diffs: [
            { id: 'pending', path: 'src/main.ts', state: 'pending', before: 'a', after: 'b' },
            { id: 'saved', path: 'src/main.ts', state: 'applied', before: 'a', after: 'b' },
            { id: 'bad', path: '../outside.txt', state: 'applied', before: 'm', after: 'n' },
        ],
        tasks: [{id: 'one', title: 'Verify', status: 'in_progress'}, {id: 'bad', title: 'Invalid', status: 'surprise'}],
    } as unknown as VibeSavedChat;
    await store.save(scope, value);
    const persisted = Buffer.from([...files.values()][0]).toString('utf8');
    assert.doesNotMatch(persisted, /mock-secret|attachment-secret|large-tool-payload|img src|outside\.txt/);
    const restored = (await store.load(scope))!;
    assert.deepEqual(restored.entries[0], { role: 'user', text: 'Explain', contexts: [{ id: 'f1', kind: 'file', label: 'src/main.ts' }] });
    assert.deepEqual(restored.entries[1], { kind: 'tool', id: 'pending', name: 'write_file', status: 'stopped',
        review: { id: 'pending', operation: 'write_file', path: 'src/main.ts', state: 'cancelled', hasDiff: false } });
    assert.deepEqual(restored.diffs, [{ id: 'saved', path: 'src/main.ts', state: 'applied', before: 'a', after: 'b' }]);
    assert.deepEqual(restored.tasks, [{ id: 'one', title: 'Verify', status: 'in_progress' }]);
    const path = [...files.keys()][0];
    files.set(path, Buffer.from('truncated JSON{'));
    assert.equal(await store.load(scope), null);
});
