import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import { createPiVibeSession } from '../vibePi.js';
import type { VibeToolEvent } from '../vibeView';

const originalFetch = globalThis.fetch;

afterEach(() => { globalThis.fetch = originalFetch; });

type CompletionRequest = {
    model: string;
    tools: { function: { name: string } }[];
    messages: { role: string; content: string }[];
};

function completion(delta: object, finishReason: string): Response {
    const chunk = { id: 'pi-smoke', object: 'chat.completion.chunk', created: 0, model: 'mock/model' };
    const events = [
        { ...chunk, choices: [{ index: 0, delta: { role: 'assistant', ...delta }, finish_reason: null }] },
        { ...chunk, choices: [{ index: 0, delta: {}, finish_reason: finishReason }] },
    ];
    return new Response(events.map(event => `data: ${JSON.stringify(event)}\n\n`).join('') + 'data: [DONE]\n\n', {
        headers: { 'Content-Type': 'text/event-stream' },
    });
}

test('Pi streams text, runs only supplied tools, and sends the Cogito key to Bifrost', async () => {
    const output: string[] = [];
    const args: unknown[] = [];
    const executedIds: (string | undefined)[] = [];
    const toolEvents: VibeToolEvent[] = [];
    const requests: CompletionRequest[] = [];
    globalThis.fetch = async (input, init) => {
        const request = new Request(input, init);
        assert.equal(request.url, 'https://bifrost.invalid/v1/chat/completions');
        assert.equal(request.redirect, 'error');
        assert.equal(request.headers.get('authorization'), 'Bearer mock-student-key');
        const body = await request.json() as CompletionRequest;
        assert.equal(body.model, 'mock/model');
        requests.push(body);
        if (requests.length === 1) {
            return completion({ tool_calls: [{
                index: 0, id: 'call_1', type: 'function',
                function: { name: 'read_workspace', arguments: '{"path":"README.md"}' },
            }] }, 'tool_calls');
        }
        return completion({ content: 'Workspace checked.' }, 'stop');
    };

    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        onText: text => output.push(text),
        onToolEvent: event => toolEvents.push(event),
        tools: [{
            name: 'read_workspace', description: 'Read one workspace file.',
            parameters: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] },
            async execute(input, execution) { args.push(input); executedIds.push(execution?.id); return 'Sample contents.'; },
        }],
    });
    try {
        await session.prompt('Read README.md.');
        assert.deepEqual(args, [{ path: 'README.md' }]);
        assert.deepEqual(requests[0].tools.map(tool => tool.function.name), ['read_workspace']);
        assert.ok(requests[1].messages.some(message => message.role === 'tool' && message.content === 'Sample contents.'));
        assert.equal(output.join(''), 'Workspace checked.');
        const id = toolEvents[0]?.id;
        assert.ok(id);
        assert.deepEqual(executedIds, [id]);
        assert.deepEqual(toolEvents, [
            { id, name: 'read_workspace', path: 'README.md', status: 'running' },
            { id, name: 'read_workspace', path: 'README.md', status: 'done' },
        ]);
    } finally {
        session.dispose();
    }
    await assert.rejects(session.prompt('Another request'), /закрыта/);
    assert.equal(requests.length, 2);
});

test('Pi uses per-turn project guidance and retains checklist tools in Plan mode', async () => {
    const requests: CompletionRequest[] = [];
    const events: VibeToolEvent[] = [];
    globalThis.fetch = async (input, init) => {
        const request = new Request(input, init);
        requests.push(await request.json() as CompletionRequest);
        return completion({ content: 'Acknowledged.' }, 'stop');
    };
    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        instructorInstructions: 'Explain the acceptance criteria first.',
        onText: () => {}, onToolEvent: event => events.push(event),
        tools: ['list_tasks', 'update_tasks', 'load_skill', 'write_file'].map(name => ({
            name, description: name, parameters: { type: 'object' }, execute: async () => '',
        })),
    });
    try {
        await session.prompt('First.', 'plan', 'AGENTS.md first context');
        await session.prompt('Second.', 'plan', 'AGENTS.md updated context');
        assert.deepEqual(requests[0].tools.map(tool => tool.function.name), ['list_tasks', 'update_tasks', 'load_skill']);
        assert.ok(requests.every(request => request.messages.some(message =>
            message.role === 'system' && message.content.includes('Explain the acceptance criteria first.'))));
        assert.ok(requests[0].messages.some(message => message.role === 'user' && message.content === 'AGENTS.md first context'));
        assert.ok(requests[1].messages.some(message => message.role === 'user' && message.content === 'AGENTS.md updated context'));
        assert.ok(!requests[1].messages.some(message => message.content === 'AGENTS.md first context'));
        assert.deepEqual(events, []);
    } finally {
        session.dispose();
    }
});

test('Pi resumes visible user and assistant messages on a fresh session', async () => {
    const requests: CompletionRequest[] = [];
    globalThis.fetch = async (input, init) => {
        requests.push(await new Request(input, init).json() as CompletionRequest);
        return completion({ content: 'Resumed.' }, 'stop');
    };
    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        onText: () => {}, tools: [],
    });
    try {
        const visible = [{ role: 'user' as const, text: 'Original question' }, { role: 'assistant' as const, text: 'Original reply' }];
        session.restoreConversation(visible);
        session.restoreConversation([{ role: 'user', text: 'Duplicate restore' }]);
        await session.prompt('Follow-up.');
        const messages = requests[0].messages.filter(message => message.role === 'user' || message.role === 'assistant');
        assert.deepEqual(messages.map(({ role, content }) => [
            role, typeof content === 'string' ? content : (content as { text: string }[]).map(block => block.text).join(''),
        ]), [
            ['user', 'Original question'], ['assistant', 'Original reply'], ['user', 'Follow-up.'],
        ]);
    } finally {
        session.dispose();
    }
});

test('Pi switches between read-only planning and editing without losing the conversation', async () => {
    const requests: CompletionRequest[] = [];
    const writes: unknown[] = [];
    const events: VibeToolEvent[] = [];
    function toolCall(name: string, args: object) {
        return completion({ tool_calls: [{
            index: 0, id: 'call_1', type: 'function', function: { name, arguments: JSON.stringify(args) },
        }] }, 'tool_calls');
    }
    const replies = [
        toolCall('write_file', { path: 'code.py', text: 'unexpected' }),
        completion({ content: 'Plan prepared.' }, 'stop'),
        toolCall('write_file', { path: 'src/code.py', text: 'proposed' }),
        completion({ content: 'Change proposed.' }, 'stop'),
        toolCall('read_file', { path: '../.env' }),
        completion({ content: 'Cannot read that file.' }, 'stop'),
    ];
    globalThis.fetch = async (input, init) => {
        const request = new Request(input, init);
        requests.push(await request.json() as CompletionRequest);
        const reply = replies.shift();
        assert.ok(reply, 'unexpected extra model request');
        return reply;
    };
    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        onText: () => {}, onToolEvent: event => events.push(event),
        tools: [
            { name: 'list_files', description: 'List workspace files', parameters: { type: 'object' }, execute: async () => 'src/code.py' },
            { name: 'read_file', description: 'Read the file', parameters: { type: 'object' }, execute: async () => { throw new Error('Private path'); } },
            { name: 'write_file', description: 'Propose a change', parameters: { type: 'object' }, execute: async args => {
                writes.push(args);
                return 'Diff reviewed.';
            } },
        ],
    });
    const names = (index: number) => requests[index].tools.map(tool => tool.function.name);
    try {
        await session.prompt('Plan the change first.', 'plan');
        assert.deepEqual(names(0), ['list_files', 'read_file']);
        assert.match(JSON.stringify(requests[0].messages), /Plan mode/);
        assert.equal(writes.length, 0);
        assert.equal(events.length, 0);

        await session.prompt('Propose that change.', 'edit');
        assert.deepEqual(names(2), ['list_files', 'read_file', 'write_file']);
        assert.match(JSON.stringify(requests[2].messages), /Edit mode/);
        assert.match(JSON.stringify(requests[2].messages), /Plan the change first\./);
        assert.deepEqual(writes, [{ path: 'src/code.py', text: 'proposed' }]);

        await session.prompt('Inspect the workspace again.', 'plan');
        assert.deepEqual(names(4), ['list_files', 'read_file']);
        assert.match(JSON.stringify(requests[4].messages), /Propose that change\./);
        const writeId = events[0]?.id;
        const readId = events[2]?.id;
        assert.ok(writeId && readId);
        assert.notEqual(writeId, readId);
        assert.deepEqual(events, [
            { id: writeId, name: 'write_file', path: 'src/code.py', status: 'running' },
            { id: writeId, name: 'write_file', path: 'src/code.py', status: 'done' },
            { id: readId, name: 'read_file', status: 'running' },
            { id: readId, name: 'read_file', status: 'failed' },
        ]);
        assert.equal(replies.length, 0);
    } finally {
        session.dispose();
    }
});

test('stopping Pi aborts the provider request and keeps the session usable', { timeout: 5000 }, async () => {
    let startRequest!: () => void;
    const requestStarted = new Promise<void>(resolve => { startRequest = resolve; });
    globalThis.fetch = (_input, init) => new Promise<Response>((_resolve, reject) => {
        const signal = init?.signal;
        assert.ok(signal);
        signal.addEventListener('abort', () => reject(signal.reason), { once: true });
        startRequest();
    });
    const output: string[] = [];
    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        tools: [], onText: text => output.push(text),
    });
    try {
        const pending = session.prompt('Stop this request.');
        await requestStarted;
        session.abort();
        await pending;
        assert.deepEqual(output, []);

        globalThis.fetch = async () => completion({ content: 'Ready.' }, 'stop');
        await session.prompt('Try again.');
        assert.equal(output.join(''), 'Ready.');
    } finally {
        session.dispose();
    }
});

test('a tool returning after Stop cannot update the next turn', { timeout: 5000 }, async () => {
    const events: VibeToolEvent[] = [];
    let beginTool!: () => void;
    const toolStarted = new Promise<void>(resolve => { beginTool = resolve; });
    let finishTool!: (text: string) => void;
    const toolResult = new Promise<string>(resolve => { finishTool = resolve; });
    globalThis.fetch = async () => completion({ tool_calls: [{
        index: 0, id: 'call_1', type: 'function',
        function: { name: 'read_file', arguments: '{"path":"README.md"}' },
    }] }, 'tool_calls');
    const session = await createPiVibeSession({
        apiKey: 'mock-student-key', baseUrl: 'https://bifrost.invalid/v1', model: 'mock/model',
        onText: () => {}, onToolEvent: event => events.push(event),
        tools: [{ name: 'read_file', description: 'Read a file', parameters: { type: 'object' }, execute: () => {
            beginTool();
            return toolResult;
        } }],
    });
    try {
        const pending = session.prompt('Read README.', 'plan');
        await toolStarted;
        assert.deepEqual(events.map(event => event.status), ['running']);
        session.abort();
        finishTool('late tool output');
        await pending;

        globalThis.fetch = async () => completion({ content: 'Ready again.' }, 'stop');
        await session.prompt('Try again.', 'edit');
        assert.deepEqual(events.map(event => event.status), ['running']);
    } finally {
        session.dispose();
    }
});
