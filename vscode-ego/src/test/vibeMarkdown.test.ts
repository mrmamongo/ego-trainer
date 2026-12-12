import assert from 'node:assert/strict';
import { test } from 'node:test';
import { renderMarkdownHtml } from '../markdown';
import { renderVibeMarkdown } from '../vibeMarkdown';

test('Vibe Markdown preserves paragraphs, inline formatting, lists and code fences', () => {
    const html = renderVibeMarkdown([
        'A **bold** *example* with `a < b`.', '',
        '- First', '- Second', '',
        '```python', 'print("<hello>")', '```',
    ].join('\n'));

    assert.match(html, /<p>A <strong>bold<\/strong> <em>example<\/em> with <code>a &lt; b<\/code>\.<\/p>/);
    assert.match(html, /<ul>\s*<li>First<\/li>\s*<li>Second<\/li>\s*<\/ul>/);
    assert.match(html, /<pre><code>print\(&quot;&lt;hello&gt;&quot;\)<\/code><\/pre>/);
});

test('Vibe Markdown escapes raw HTML and fence info independently of trusted task rendering', () => {
    const raw = '<button onclick="alert(1)">click</button>';
    const html = renderVibeMarkdown([
        raw, '',
        '<pre><img src=x onerror=alert(1)></pre>', '',
        '```html" onclick="alert(1)', '<svg onload=alert(1)>', '```',
    ].join('\n'));

    assert.match(renderMarkdownHtml(raw), /<button /);
    assert.match(html, /&lt;button onclick=&quot;alert\(1\)&quot;&gt;click&lt;\/button&gt;/);
    assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
    assert.match(html, /<pre><code>&lt;svg onload=alert\(1\)&gt;<\/code><\/pre>/);
    assert.doesNotMatch(html, /<(?:button|img|svg)\b|<code[^>]+onclick=/i);
});

test('Vibe Markdown renders link labels and image alt text without URL attributes', () => {
    const html = renderVibeMarkdown([
        '[**label**](javascript:alert%281%29) ![alt <b>](https://example.test/image.png)', '',
        '[reference][link] and <https://example.test/page>', '',
        '[link]: https://example.test/other "title"', '',
        '- [x] Checked item',
    ].join('\n'));

    assert.match(html, /<strong>label<\/strong> alt &lt;b&gt;/);
    assert.match(html, /reference and https:\/\/example\.test\/page/);
    assert.match(html, /<li>\[x\] Checked item<\/li>/);
    assert.doesNotMatch(html, /<(?:a|b|img|input)\b|javascript:|image\.png|\/other/i);
});
