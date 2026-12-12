/** Markdown → HTML for Task View (host-side, trusted task content). */

import { marked, type Tokens } from 'marked';

marked.setOptions({
    gfm: true,
    breaks: false,
});

const PY_TOKENS = /(?<comment>#[^\r\n]*)|(?<string>(?:\b[rRbBuUfF]{1,2})?(?:"""(?:\\[\s\S]|(?!""")[^\\])*"""|'''(?:\\[\s\S]|(?!''')[^\\])*'''|"(?:\\[^\r\n]|[^"\\\r\n])*"|'(?:\\[^\r\n]|[^'\\\r\n])*'))|(?<kw>\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|False|finally|for|from|global|if|import|in|is|lambda|None|nonlocal|not|or|pass|raise|return|True|try|while|with|yield)\b)|(?<num>\b\d+(?:\.\d+)?\b)/g;

/** Lightweight Python highlighter for statement/hint code blocks. */
function highlightPython(code: string): string {
    const html: string[] = [];
    let cursor = 0;
    for (const match of code.matchAll(PY_TOKENS)) {
        const start = match.index ?? cursor;
        const { comment, string, kw } = match.groups ?? {};
        const kind = comment ? 'comment' : string ? 'string' : kw ? 'kw' : 'num';
        html.push(escapeHtml(code.slice(cursor, start)), `<span class="tok-${kind}">${escapeHtml(match[0])}</span>`);
        cursor = start + match[0].length;
    }
    html.push(escapeHtml(code.slice(cursor)));
    return html.join('');
}

function escapeHtml(s: string): string {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

marked.use({
    renderer: {
        code({ text, lang }: Tokens.Code): string {
            const language = (lang ?? '').trim().split(/\s+/, 1)[0].toLowerCase();
            const body =
                language === 'python' || language === 'py'
                    ? highlightPython(text)
                    : escapeHtml(text);
            const cls = /^[a-z0-9][a-z0-9_+#-]*$/.test(language) ? `language-${language}` : '';
            return `<pre><code class="${cls}">${body}</code></pre>\n`;
        },
    },
});

/** Render arbitrary trusted markdown (hints, snippets) to HTML. */
export function renderMarkdownHtml(md: string): string {
    return marked.parse(md ?? '', { async: false }) as string;
}

/** Render task statement markdown to HTML. Strips reference-solution <details>. */
export function renderStatementHtml(md: string): string {
    const cleaned = stripSolutionDetails(md);
    return renderMarkdownHtml(cleaned);
}

/** Remove <details>…</details> blocks (etalon solution etc.). */
export function stripSolutionDetails(md: string): string {
    return md.replace(/<details\b[\s\S]*?<\/details>/gi, '').trim();
}

export function extractSection(md: string, sectionName: string): string {
    const lines = md.split('\n');
    let capturing = false;
    const result: string[] = [];
    for (const line of lines) {
        if (line.trim().startsWith('## ') && line.includes(sectionName)) {
            capturing = true;
            continue;
        }
        if (capturing && line.trim().startsWith('## ')) break;
        if (capturing) result.push(line);
    }
    return result.join('\n').trim();
}

export function extractSignature(stubPy: string): string {
    for (const line of stubPy.split('\n')) {
        if (line.trim().startsWith('def task_')) {
            return line.trim().replace(/:$/, '');
        }
    }
    return '';
}
