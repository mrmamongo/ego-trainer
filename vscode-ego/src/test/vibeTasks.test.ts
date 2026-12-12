import assert from 'node:assert/strict';
import { test } from 'node:test';
import { VibeTasks, type VibeTask } from '../vibeTasks';

test('agent checklist snapshots preserve task IDs, order and statuses until new chat', async () => {
    const updates: VibeTask[][] = [];
    const tasks = new VibeTasks(update => updates.push(update));
    const [list, update] = tasks.tools;
    assert.equal(list.name, 'list_tasks');
    assert.equal(update.name, 'update_tasks');
    assert.equal(await list.execute({}), '[]');

    const work: VibeTask[] = [
        { id: 'inspect', title: 'Inspect importer', status: 'in_progress' },
        { id: 'test', title: 'Check regression', status: 'pending' },
    ];
    assert.deepEqual(JSON.parse(await update.execute({ tasks: work })), work);
    work[0].status = 'completed';
    work[1].status = 'in_progress';
    await update.execute({ tasks: work });
    assert.deepEqual(JSON.parse(await list.execute({})), work);
    assert.equal(updates[0][0].status, 'in_progress');
    updates[1][0].title = 'External mutation';
    assert.equal(JSON.parse(await list.execute({}))[0].title, 'Inspect importer');

    tasks.clear();
    assert.equal(await list.execute({}), '[]');
    assert.deepEqual(updates.at(-1), []);
});

test('invalid or cancelled updates leave the current checklist intact', async () => {
    const updates: VibeTask[][] = [];
    const tasks = new VibeTasks(update => updates.push(update));
    const [list, update] = tasks.tools;
    const entry = { id: 'inspect', title: 'Inspect importer', status: 'pending' } as const;
    await update.execute({ tasks: [entry] });
    for (const invalid of [
        null,
        { tasks: [entry, entry] },
        { tasks: [{ ...entry, id: '../unsafe' }] },
        { tasks: [{ ...entry, title: '  ' }] },
        { tasks: [{ ...entry, title: 'x'.repeat(161) }] },
        { tasks: [{ ...entry, status: 'blocked' }] },
        { tasks: Array.from({ length: 26 }, (_, i) => ({ ...entry, id: `task-${i}` })) },
    ]) {
        await assert.rejects(update.execute(invalid));
    }
    const stopped = new AbortController();
    stopped.abort();
    await assert.rejects(update.execute({ tasks: [] }, { id: 'stopped', signal: stopped.signal }), { name: 'AbortError' });
    assert.deepEqual(updates, [[entry]]);
    assert.deepEqual(JSON.parse(await list.execute({})), [entry]);
});
