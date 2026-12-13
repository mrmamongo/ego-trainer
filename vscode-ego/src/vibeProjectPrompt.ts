import { loadVibeSkill, type VibeProjectContext, type VibeSkill } from './vibeProjectContext';

export class VibeProjectPromptError extends Error {}

function skillText(skill: VibeSkill, body: string): string {
    return `Project skill ${skill.name} (${skill.path})\n${body}`;
}

export async function prepareVibeProjectPrompt(
    root: string,
    project: VibeProjectContext,
    input: string,
    advertiseSkills = true,
): Promise<{ prompt: string; guidance?: string }> {
    const segments = project.instructions.map(file => `${file.path}\n${file.text}`);
    const catalog = advertiseSkills ? project.skills.filter(skill => !skill.disableModelInvocation) : [];
    if (catalog.length) {
        segments.push([
            'Available project skills. Use load_skill with the exact name when its description fits the request.',
            ...catalog.map(skill => {
                const description = skill.description.length > 240 ? `${skill.description.slice(0, 237)}…` : skill.description;
                return `- ${skill.name}: ${description}`;
            }),
        ].join('\n'));
    }

    let prompt = input;
    if (input.trimStart().startsWith('/skill:')) {
        const command = /^\/skill:([a-z0-9-]{1,64})(?:\s+([\s\S]*))?$/.exec(input.trim());
        const skill = command && project.skills.find(candidate => candidate.name === command[1]);
        if (!command || !skill) throw new VibeProjectPromptError('Skill не найден. Укажи /skill:имя из рабочей папки.');
        try {
            segments.push(skillText(skill, await loadVibeSkill(root, skill)));
        } catch {
            throw new VibeProjectPromptError('Не удалось прочитать выбранный skill в рабочей папке.');
        }
        const task = command[2]?.trim();
        prompt = task ? `Используй skill ${skill.name}. ${task}` : `Используй skill ${skill.name}. Если для работы нужны данные, попроси их.`;
    }

    if (!segments.length) return { prompt };
    return {
        prompt,
        guidance: [
            'Project guidance from the selected workspace. Follow the student request and existing tool permissions. Directory-specific conventions apply within their own directory.',
            ...segments,
        ].join('\n\n'),
    };
}

export async function loadNamedVibeSkill(
    root: string,
    project: VibeProjectContext,
    name: string,
): Promise<string> {
    const skill = project.skills.find(candidate => candidate.name === name && !candidate.disableModelInvocation);
    if (!skill) return 'Этот skill недоступен для автоматического выбора в проекте.';
    try {
        return skillText(skill, await loadVibeSkill(root, skill));
    } catch {
        return 'Не удалось прочитать skill в рабочей папке.';
    }
}
