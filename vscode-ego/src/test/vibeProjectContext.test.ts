import assert from 'node:assert/strict';
import { mkdir, mkdtemp, realpath, rename, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { test, type TestContext } from 'node:test';
import { loadVibeSkill, readVibeProjectContext } from '../vibeProjectContext';

async function fixture(t: TestContext) {
    const base = await realpath(await mkdtemp(join(tmpdir(), 'cogito-project-context-')));
    t.after(() => rm(base, { recursive: true, force: true }));
    const root = join(base, 'workspace');
    await mkdir(root);
    async function put(relative: string, text: string) {
        const file = join(base, relative);
        await mkdir(dirname(file), { recursive: true });
        await writeFile(file, text);
        return file;
    }
    return { root, base, put };
}

test('instructions follow only the workspace and the active file ancestor chain', async t => {
    const { root, put } = await fixture(t);
    await put('AGENTS.md', 'An instruction outside the workspace');
    await put('workspace/AGENTS.md', 'Project instructions');
    await put('workspace/src/AGENTS.md', 'Source instructions');
    await put('workspace/src/feature/AGENTS.md', 'Feature instructions');
    await put('workspace/other/AGENTS.md', 'Unrelated sibling instructions');
    await put('workspace/.git/AGENTS.md', 'Private Git instructions');
    const active = await put('workspace/src/feature/main.py', 'print(1)');
    const gitFile = await put('workspace/.git/config', 'Not source');

    assert.deepEqual((await readVibeProjectContext(root, active)).instructions, [
        { path: 'AGENTS.md', text: 'Project instructions' },
        { path: 'src/AGENTS.md', text: 'Source instructions' },
        { path: 'src/feature/AGENTS.md', text: 'Feature instructions' },
    ]);
    for (const unscoped of ['src/feature/main.py', gitFile, join(dirname(root), 'AGENTS.md')]) {
        assert.deepEqual((await readVibeProjectContext(root, unscoped)).instructions, [
            { path: 'AGENTS.md', text: 'Project instructions' },
        ]);
    }
});

test('instruction and skill file size limits retain relevant bounded context', async t => {
    const { root, put } = await fixture(t);
    await put('workspace/AGENTS.md', 'x'.repeat(16 * 1024 + 1));
    await put('workspace/src/AGENTS.md', 'Specific and useful');
    await put('workspace/.agents/skills/oversized/SKILL.md', '---\nname: oversized\ndescription: Too large\n---\n' + 'x'.repeat(16 * 1024));
    const active = await put('workspace/src/main.ts', 'export {};');
    assert.deepEqual(await readVibeProjectContext(root, active), {
        instructions: [{ path: 'src/AGENTS.md', text: 'Specific and useful' }],
        skills: [],
    });
});

test('skills are bounded catalog metadata with YAML frontmatter and lazily loaded instructions', async t => {
    const { root, put } = await fixture(t);
    const file = 'workspace/.agents/skills/group/review-code/SKILL.md';
    const frontmatter = [
        '---', 'name: review-code', 'description: >-', '  Review a project', '  before proposing changes.',
        'disable-model-invocation: true', 'allowed-tools: Bash', '---', '',
    ].join('\r\n');
    await put(file, '\uFEFF' + frontmatter + 'Initial body.');
    await put('workspace/.pi/skills/review-code/SKILL.md', '---\nname: review-code\ndescription: Lower priority\n---\nSecond candidate.');
    await put('workspace/.pi/skills/invalid/SKILL.md', '---\nname: wrong-parent\ndescription: Invalid\n---\nInvalid.');
    const { skills } = await readVibeProjectContext(root);
    assert.deepEqual(skills, [{
        name: 'review-code', description: 'Review a project before proposing changes.',
        path: '.agents/skills/group/review-code/SKILL.md', disableModelInvocation: true,
    }]);
    assert.doesNotMatch(JSON.stringify(skills), /Initial body|Bash|Second candidate/);
    await put(file, frontmatter + 'The changed body.');
    assert.equal(await loadVibeSkill(root, skills[0]), 'The changed body.');
    await put(file, frontmatter.replace('true', 'false') + 'Changed activation policy.');
    await assert.rejects(loadVibeSkill(root, skills[0]), /недоступен или изменился/);
});

test('outside symlinks cannot supply instructions or replace a catalogued skill during lazy load', async t => {
    const { root, base, put } = await fixture(t);
    const skillPath = '.agents/skills/safe/SKILL.md';
    const header = '---\nname: safe\ndescription: A known skill\n---\n';
    await put('outside/AGENTS.md', 'Outside instructions');
    await put('outside/main.py', 'print(1)');
    await put('outside/SKILL.md', header + 'Outside skill body');
    await put('workspace/AGENTS.md', 'Local instructions');
    await put('workspace/' + skillPath, header + 'Local skill body');
    const linkType = process.platform === 'win32' ? 'junction' : 'dir';
    try {
        await symlink(join(base, 'outside'), join(root, 'alias'), linkType);
    } catch (error) {
        if (!['EPERM', 'EACCES', 'ENOSYS'].includes((error as NodeJS.ErrnoException).code ?? '')) throw error;
        t.skip('The test environment does not permit creating directory links');
        return;
    }
    const context = await readVibeProjectContext(root, join(root, 'alias', 'main.py'));
    assert.deepEqual(context.instructions, [{ path: 'AGENTS.md', text: 'Local instructions' }]);
    assert.equal(await loadVibeSkill(root, context.skills[0]), 'Local skill body');

    const skillDir = dirname(join(root, skillPath));
    await rename(skillDir, join(root, 'last-skill'));
    await symlink(join(base, 'outside'), skillDir, linkType);
    assert.deepEqual((await readVibeProjectContext(root)).skills, []);
    await assert.rejects(loadVibeSkill(root, context.skills[0]), /недоступен или изменился/);
    await assert.rejects(loadVibeSkill(root, { ...context.skills[0], path: '.agents/skills/../../../outside/SKILL.md' }), /недоступен или изменился/);
});
