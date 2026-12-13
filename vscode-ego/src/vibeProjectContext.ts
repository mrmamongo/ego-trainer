import { constants, type BigIntStats } from 'node:fs';
import { lstat, open, opendir, realpath } from 'node:fs/promises';
import * as path from 'node:path';
import { parse } from 'yaml';

export interface VibeSkill {
    name: string;
    description: string;
    path: string;
    disableModelInvocation: boolean;
}

export interface VibeProjectContext {
    instructions: { path: string; text: string }[];
    skills: VibeSkill[];
}

const SKILL_ROOTS = ['.agents/skills', '.pi/skills'];
const MAX_INSTRUCTION_BYTES = 16 * 1024;
const MAX_INSTRUCTION_DIRECTORIES = 32;
const MAX_SKILL_BYTES = 16 * 1024;
const MAX_FRONTMATTER_BYTES = 8 * 1024;
const MAX_SKILLS = 24;
const MAX_CATALOG_BYTES = 4 * 1024;
const MAX_SKILL_ENTRIES = 256;
const MAX_SKILL_DEPTH = 4;
const PRIVATE_DIRECTORIES = new Set(['.git', '.ego', '.ego-server', '.ssh', '.aws', '.codex', 'node_modules', '.venv']);
const UTF8 = new TextDecoder('utf-8', { fatal: true });

function projectPath(root: string, file: string): string | undefined {
    const relative = path.relative(root, file);
    if (!relative || path.isAbsolute(relative)) return;
    const segments = relative.split(path.sep);
    if (segments.some(part => part === '..' || /[:\\\0]/.test(part) || PRIVATE_DIRECTORIES.has(part.toLowerCase()))) return;
    return segments.join('/');
}

async function trustedRoot(root: string): Promise<string> {
    try {
        if (path.isAbsolute(root) && path.relative(root, await realpath(root)) === '' && (await lstat(root)).isDirectory()) {
            return path.resolve(root);
        }
    } catch { /* The workspace may have disappeared. */ }
    throw new Error('Рабочая папка Cogito недоступна.');
}

async function localEntry(root: string, file: string): Promise<BigIntStats | undefined> {
    try {
        if (!projectPath(root, file) || path.relative(file, await realpath(file)) !== '') return;
        const entry = await lstat(file, { bigint: true });
        if (!entry.isSymbolicLink()) return entry;
    } catch { /* A missing or inaccessible file is not project context. */ }
}

/** Bound both the file size and the bytes read, and verify the opened file before reading. */
export async function readLocal(root: string, file: string, maxBytes: number, prefixBytes = maxBytes): Promise<Buffer | undefined> {
    try {
        if (!(await localEntry(root, file))?.isFile()) return;
        const handle = await open(file, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | constants.O_NONBLOCK);
        try {
            const opened = await handle.stat({ bigint: true });
            const current = await localEntry(root, file);
            if (!opened.isFile() || !current?.isFile() || current.dev !== opened.dev || current.ino !== opened.ino
                || opened.size > BigInt(maxBytes)) return;

            const buffer = Buffer.alloc(Math.min(prefixBytes, maxBytes) + 1);
            let offset = 0;
            while (offset < buffer.length) {
                const { bytesRead } = await handle.read(buffer, offset, buffer.length - offset, offset);
                if (!bytesRead) break;
                offset += bytesRead;
            }
            if (offset > maxBytes) return;
            return buffer.subarray(0, Math.min(offset, prefixBytes));
        } finally {
            await handle.close();
        }
    } catch { /* Treat inaccessible, replaced or unsupported files as absent. */ }
}

function decode(buffer: Buffer | undefined): string | undefined {
    if (!buffer || buffer.includes(0)) return;
    try { return UTF8.decode(buffer); } catch { /* Only UTF-8 text is supported. */ }
}

async function readInstructions(root: string, activeFile?: string): Promise<VibeProjectContext['instructions']> {
    const directories: string[] = [];
    if (activeFile && path.isAbsolute(activeFile) && (await localEntry(root, activeFile))?.isFile()) {
        let directory = path.dirname(activeFile);
        while (projectPath(root, directory) && directories.length < MAX_INSTRUCTION_DIRECTORIES - 1) {
            directories.push(directory);
            directory = path.dirname(directory);
        }
    }
    directories.push(root);
    const instructions: VibeProjectContext['instructions'] = [];
    let remaining = MAX_INSTRUCTION_BYTES;
    // Under the byte budget, prefer the instructions nearest the active file.
    for (const directory of directories) {
        if (!remaining) break;
        const file = path.join(directory, 'AGENTS.md');
        const relative = projectPath(root, file);
        if (!relative) continue;
        const source = await readLocal(root, file, remaining);
        const text = decode(source)?.trim();
        if (source && text) {
            instructions.push({ path: relative, text });
            remaining -= source.byteLength;
        }
    }
    return instructions.reverse();
}

function skillFromText(text: string, relative: string): { skill: VibeSkill; body: string } | undefined {
    const header = /^\uFEFF?---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(text);
    if (!header || header[0].includes('\uFFFD') || Buffer.byteLength(header[0]) > MAX_FRONTMATTER_BYTES) return;
    try {
        const meta: unknown = parse(header[1], { schema: 'core', maxAliasCount: 0 });
        if (!meta || typeof meta !== 'object' || Array.isArray(meta)) return;
        const { name, description, 'disable-model-invocation': disabled } = meta as Record<string, unknown>;
        if (typeof name !== 'string' || name.length > 64 || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name)
            || name !== path.posix.basename(path.posix.dirname(relative)) || typeof description !== 'string'
            || (disabled !== undefined && typeof disabled !== 'boolean')) return;

        const shortDescription = description.trim().replace(/\s+/g, ' ');
        if (!shortDescription || shortDescription.length > 1024 || /\p{Cc}/u.test(shortDescription)) return;
        return {
            skill: { name, description: shortDescription, path: relative, disableModelInvocation: disabled === true },
            body: text.slice(header[0].length).trim(),
        };
    } catch { /* Invalid YAML does not advertise a skill. */ }
}

async function discoverSkills(root: string): Promise<VibeSkill[]> {
    const skills = new Map<string, VibeSkill>();
    let remaining = MAX_SKILL_ENTRIES;
    let availableBytes = MAX_CATALOG_BYTES;
    const visit = async (directory: string, depth: number): Promise<void> => {
        if (skills.size >= MAX_SKILLS || !(await localEntry(root, directory))?.isDirectory()) return;
        if (depth > 0) {
            const file = path.join(directory, 'SKILL.md');
            const prefix = await readLocal(root, file, MAX_SKILL_BYTES, MAX_FRONTMATTER_BYTES);
            // The prefix may end midway through a body character. Only the YAML header is parsed.
            const relative = projectPath(root, file);
            const parsed = relative && prefix && skillFromText(prefix.toString('utf8'), relative);
            if (parsed) {
                const item = parsed.skill;
                const bytes = Buffer.byteLength(JSON.stringify(item));
                if (!skills.has(item.name) && bytes <= availableBytes) {
                    skills.set(item.name, item);
                    availableBytes -= bytes;
                }
                return;
            }
        }
        if (!remaining || depth >= MAX_SKILL_DEPTH) return;

        const children: string[] = [];
        try {
            for await (const entry of await opendir(directory)) {
                remaining--;
                if (entry.isDirectory() && !entry.name.startsWith('.')) children.push(entry.name);
                if (!remaining) break;
            }
        } catch { /* An unavailable skill directory contributes nothing. */ }
        for (const child of children.sort()) await visit(path.join(directory, child), depth + 1);
    };

    for (const location of SKILL_ROOTS) await visit(path.join(root, location), 0);
    return [...skills.values()];
}

export async function readVibeProjectContext(root: string, activeFile?: string, includeSkills = true): Promise<VibeProjectContext> {
    const workspace = await trustedRoot(root);
    const [instructions, skills] = await Promise.all([
        readInstructions(workspace, activeFile),
        includeSkills ? discoverSkills(workspace) : [],
    ]);
    return { instructions, skills };
}

export async function loadVibeSkill(root: string, skill: VibeSkill): Promise<string> {
    const workspace = await trustedRoot(root);
    const segments = skill.path.split('/');
    if (segments.length >= 4 && segments.length <= MAX_SKILL_DEPTH + 3
        && SKILL_ROOTS.includes(segments.slice(0, 2).join('/')) && segments.at(-1) === 'SKILL.md'
        && segments.every(part => part && part !== '.' && part !== '..' && !/[:\\\0]/.test(part))) {
        const file = path.join(workspace, ...segments);
        const source = decode(await readLocal(workspace, file, MAX_SKILL_BYTES));
        const parsed = source && skillFromText(source, skill.path);
        if (parsed && parsed.body && parsed.skill.name === skill.name
            && parsed.skill.disableModelInvocation === skill.disableModelInvocation) return parsed.body;
    }
    throw new Error('Навык Cogito недоступен или изменился.');
}
