import assert from 'node:assert/strict';
import { mkdir, mkdtemp, realpath, rmdir, symlink, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test, type TestContext } from 'node:test';
import type { EgoApi, TaskFull, TaskMeta } from '../api';

class Uri {
    constructor(readonly fsPath: string, readonly scheme = 'file') {}
    static file(file: string) { return new Uri(file); }
}

type PickerItem = { label: string; uri?: Uri; id?: string };
type Document = { uri: Uri; version: number; isClosed: boolean; getText(range?: Selection): string };
type Selection = { start: { line: number }; end: { line: number }; isEmpty: boolean };

let trusted = true;
let roots: { uri: Uri }[] = [];
let files: Uri[] = [];
let documents: Document[] = [];
let activeEditor: { document: Document; selection: Selection } | undefined;
let pick = (items: PickerItem[]): PickerItem | undefined => items[0];
const vscode = {
    Uri,
    RelativePattern: class {},
    workspace: {
        get isTrusted() { return trusted; },
        get workspaceFolders() { return roots; },
        get textDocuments() { return documents; },
        async findFiles() { return files; },
    },
    window: {
        get activeTextEditor() { return activeEditor; },
        async showQuickPick(items: PickerItem[]) { return pick(items); },
    },
};

const loader = require('node:module') as { _load(name: string, ...args: unknown[]): unknown };
const originalLoad = loader._load;
loader._load = (name, ...args) => name === 'vscode' ? vscode : originalLoad.call(loader, name, ...args);
const { inlineVibeContextKinds, formatVibeAttachments, pickVibeAttachment, VibeContextError } =
    require('../vibeContext') as typeof import('../vibeContext');
loader._load = originalLoad;

const unusedApi: Pick<EgoApi, 'listTasks' | 'getTask'> = {
    async listTasks() { assert.fail('the workspace picker must not use the network'); },
    async getTask() { assert.fail('the workspace picker must not use the network'); },
};

async function workspace(t: TestContext) {
    const base = await realpath(await mkdtemp(join(tmpdir(), 'cogito-vibe-context-')));
    const root = join(base, 'project');
    const outside = join(base, 'outside');
    await mkdir(root);
    await mkdir(outside);
    const entries: string[] = [];
    trusted = true;
    roots = [{ uri: Uri.file(root) }];
    files = [];
    documents = [];
    activeEditor = undefined;
    pick = items => items[0];
    t.after(async () => {
        for (const entry of entries.reverse()) await unlink(entry);
        await rmdir(root);
        await rmdir(outside);
        await rmdir(base);
    });
    async function add(dir: 'root' | 'outside', name: string, text = 'print("code")\n') {
        const file = join(dir === 'root' ? root : outside, name);
        await writeFile(file, text);
        entries.push(file);
        return Uri.file(file);
    }
    async function linkOutside(name: string) {
        const link = join(root, name);
        await symlink(outside, link, process.platform === 'win32' ? 'junction' : 'dir');
        entries.push(link);
        return link;
    }
    return { root, add, linkOutside };
}

test('inline context picks distinct real mentions in order', () => {
    assert.deepEqual(inlineVibeContextKinds('Проверь (@Файл), @задание и @выделение. Потом @файл.'), ['file', 'task', 'selection']);
    assert.deepEqual(inlineVibeContextKinds('user@файл.test @@файл @файл_extra @задание.md \\@выделение `@файл`'), []);
    assert.deepEqual(inlineVibeContextKinds('```text\n@файл\n```\n@задание'), ['task']);
});

test('file picker contains only safe workspace files and captures the current document snapshot', async t => {
    const { root, add } = await workspace(t);
    const main = await add('root', 'main.py');
    const plain = await add('root', 'notes.md', 'Stored text');
    const secret = await add('root', '.env.local', 'private token');
    const oversize = await add('root', 'big.py', 'я'.repeat(8200));
    const other = await add('outside', 'other.py');
    files = [secret, other, oversize, plain, main];
    let buffer = 'unsaved text';
    documents = [{ uri: main, version: 1, isClosed: false, getText: () => buffer }];
    pick = items => {
        assert.deepEqual(items.map(item => item.label), ['main.py', 'notes.md']);
        return items[0];
    };
    const attached = await pickVibeAttachment('file', root, unusedApi);
    buffer = 'newer editor content';
    assert.equal(attached?.text, 'unsaved text');
    assert.equal(attached?.label, 'main.py');
    assert.doesNotMatch(attached?.label ?? '', /[:\\]/);
    pick = items => items[1];
    assert.equal((await pickVibeAttachment('file', root, unusedApi))?.text, 'Stored text');
    pick = () => undefined;
    assert.equal(await pickVibeAttachment('file', root, unusedApi), undefined);
});

test('file picker rejects links outside the workspace', async t => {
    const { root, add, linkOutside } = await workspace(t);
    await add('outside', 'personal.md', 'private content');
    let link: string;
    try { link = await linkOutside('linked'); }
    catch (error) {
        if (!['EPERM', 'EACCES', 'ENOSYS'].includes((error as NodeJS.ErrnoException).code ?? '')) throw error;
        t.skip('This environment does not allow creation of a test symlink');
        return;
    }
    files = [Uri.file(join(link, 'personal.md'))];
    await assert.rejects(pickVibeAttachment('file', root, unusedApi), VibeContextError);
});

test('out-of-scope active selection cannot attach content', async t => {
    const { root, add } = await workspace(t);
    const target = await add('outside', 'personal.md', 'private content');
    activeEditor = {
        document: { uri: target, version: 1, isClosed: false, getText: () => assert.fail('must not read outside the project') },
        selection: { start: { line: 0 }, end: { line: 0 }, isEmpty: false },
    };
    await assert.rejects(pickVibeAttachment('selection', root, unusedApi), /внутри проекта/);
});

test('selection includes only the current range and enforces trust and content size', async t => {
    const { root, add } = await workspace(t);
    const main = await add('root', 'main.py');
    const selection = { start: { line: 2 }, end: { line: 3 }, isEmpty: false };
    let selectedText = 'print("selected")\n';
    activeEditor = {
        document: { uri: main, version: 1, isClosed: false, getText: range => {
            assert.equal(range, selection);
            return selectedText;
        } },
        selection,
    };
    const snapshot = await pickVibeAttachment('selection', root, unusedApi);
    selectedText = 'я'.repeat(8200);
    assert.equal(snapshot?.label, 'main.py · 3–4');
    assert.equal(snapshot?.text, 'print("selected")\n');
    await assert.rejects(pickVibeAttachment('selection', root, unusedApi), /16 КБ/);
    trusted = false;
    await assert.rejects(pickVibeAttachment('selection', root, unusedApi), /доверенную/);
});

test('task suggestions use the student statement and attachment formatting omits private fields', async () => {
    pick = items => items[0];
    const selection = { id: 'task/42', title: 'Учебное задание', project_name: 'Курс' } as TaskMeta;
    const api: Pick<EgoApi, 'listTasks' | 'getTask'> = {
        async listTasks() { return [selection]; },
        async getTask(id, includeSolution) {
            assert.equal(id, selection.id);
            assert.equal(includeSolution, false);
            return {
                ...selection, statement_md: '## Условие\nНапиши функцию.',
                md_path: 'private-file-location', stub_py: 'stub omitted', solution_py: 'hidden solution', tests_py: 'hidden tests',
            } as TaskFull;
        },
    };
    const selected = await pickVibeAttachment('task', '', api);
    assert.ok(selected);
    const formatted = formatVibeAttachments([selected]);
    assert.match(formatted, /user explicitly attached/i);
    assert.match(formatted, /Напиши функцию/);
    assert.doesNotMatch(formatted, /hidden solution|hidden tests|private-file-location|stub omitted/);
    assert.doesNotMatch(formatted, new RegExp(selected.id));
    assert.throws(() => formatVibeAttachments([{ ...selected, text: 'x'.repeat(16 * 1024 + 1) }]), /16 КБ/);
    assert.throws(() => formatVibeAttachments(Array.from({ length: 6 }, () => selected)), /5 вложений/);
    assert.throws(() => formatVibeAttachments(Array.from({ length: 3 }, () => ({ ...selected, text: 'x'.repeat(16 * 1024) }))), /32 КБ/);
});
