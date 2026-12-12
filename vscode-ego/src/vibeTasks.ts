import type { VibeTool } from './vibePi';

export interface VibeTask {
    id: string;
    title: string;
    status: 'pending' | 'in_progress' | 'completed';
}

const MAX_TASKS = 25;
const MAX_TITLE = 160;
const TASK_ID = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,47}$/;

function readTasks(args: unknown): VibeTask[] {
    const tasks = (args as { tasks?: unknown } | null)?.tasks;
    if (!Array.isArray(tasks) || tasks.length > MAX_TASKS) {
        throw new Error(`В списке может быть не более ${MAX_TASKS} задач.`);
    }
    const ids = new Set<string>();
    return Array.from(tasks, raw => {
        const { id, title, status } = (raw ?? {}) as Partial<VibeTask>;
        if (typeof id !== 'string' || !TASK_ID.test(id) || ids.has(id)) {
            throw new Error('У каждой задачи должен быть уникальный короткий ID.');
        }
        if (typeof title !== 'string' || !title.trim() || title.length > MAX_TITLE) {
            throw new Error(`Длина названия задачи должна составлять от 1 до ${MAX_TITLE} символов.`);
        }
        if (status !== 'pending' && status !== 'in_progress' && status !== 'completed') {
            throw new Error('Укажи статус pending, in_progress или completed.');
        }
        ids.add(id);
        return { id, title: title.trim(), status };
    });
}

export class VibeTasks {
    private tasks: VibeTask[] = [];

    constructor(private readonly onChange: (tasks: VibeTask[]) => void) {}

    readonly tools: VibeTool[] = [
        {
            name: 'list_tasks',
            description: 'Read the task checklist for this chat.',
            parameters: { type: 'object', properties: {}, additionalProperties: false },
            execute: async (_args, execution) => {
                execution?.signal?.throwIfAborted();
                return JSON.stringify(this.tasks);
            },
        },
        {
            name: 'update_tasks',
            description: 'Replace the complete ordered task checklist for this chat. Reuse each task ID when updating its progress.',
            parameters: {
                type: 'object', required: ['tasks'], additionalProperties: false,
                properties: {
                    tasks: {
                        type: 'array', maxItems: MAX_TASKS,
                        items: {
                            type: 'object', required: ['id', 'title', 'status'], additionalProperties: false,
                            properties: {
                                id: { type: 'string', pattern: TASK_ID.source },
                                title: { type: 'string', minLength: 1, maxLength: MAX_TITLE },
                                status: { type: 'string', enum: ['pending', 'in_progress', 'completed'] },
                            },
                        },
                    },
                },
            },
            execute: async (args, execution) => {
                execution?.signal?.throwIfAborted();
                const tasks = readTasks(args);
                this.tasks = tasks;
                this.onChange(tasks.map(task => ({ ...task })));
                return JSON.stringify(tasks);
            },
        },
    ];

    clear(): void {
        this.tasks = [];
        this.onChange([]);
    }

    snapshot(): VibeTask[] {
        return this.tasks.map(task => ({ ...task }));
    }

    restore(tasks: VibeTask[]): void {
        this.tasks = readTasks({ tasks });
        this.onChange(this.snapshot());
    }
}
