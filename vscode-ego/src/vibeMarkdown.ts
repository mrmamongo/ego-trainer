import { Marked } from 'marked';

function escapeHtml(text: string): string {
    return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

const markdown = new Marked({
    gfm: true,
    renderer: {
        html({ text }) {
            return escapeHtml(text);
        },
        text(token) {
            return 'tokens' in token && token.tokens
                ? this.parser.parseInline(token.tokens)
                : escapeHtml(token.text);
        },
        code({ text }) {
            return `<pre><code>${escapeHtml(text)}</code></pre>\n`;
        },
        link({ tokens }) {
            return this.parser.parseInline(tokens);
        },
        image({ text, tokens }) {
            return escapeHtml(tokens ? this.parser.parseInline(tokens, this.parser.textRenderer) : text);
        },
        checkbox({ checked }) {
            return checked ? '[x] ' : '[ ] ';
        },
    },
});

/** Render untrusted assistant output without active links, images, or raw HTML. */
export function renderVibeMarkdown(text: string): string {
    return markdown.parse(text, { async: false });
}
