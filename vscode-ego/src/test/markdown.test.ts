import assert from 'node:assert/strict';
import { test } from 'node:test';
import { renderMarkdownHtml } from '../markdown';

test('Python comments, strings and keywords are highlighted without reprocessing generated tags', () => {
    const html = renderMarkdownHtml([
        '```python',
        'if len(args) < 1: # "return" 42',
        '    return f"Записал: {args[0]} # <&>"',
        '```',
    ].join('\n'));

    assert.match(html, /<span class="tok-kw">if<\/span> len\(args\) &lt; <span class="tok-num">1<\/span>:/);
    assert.ok(html.includes('<span class="tok-comment"># "return" 42</span>'));
    assert.ok(html.includes('<span class="tok-string">f"Записал: {args[0]} # &lt;&amp;&gt;"</span>'));
    assert.doesNotMatch(html, /<span\s+<span|class=class=/);
});

test('triple-quoted Python strings retain embedded comments and line breaks', () => {
    const html = renderMarkdownHtml('```py\nmessage = """first\n# inside the string\nlast"""\n```');
    assert.ok(html.includes('<span class="tok-string">"""first\n# inside the string\nlast"""</span>'));
    assert.doesNotMatch(html, /class="tok-comment"/);
});

test('fence metadata cannot create HTML attributes', () => {
    const html = renderMarkdownHtml('```bad" onclick="anything\n<tag>&\n```');
    assert.equal(html, '<pre><code class="">&lt;tag&gt;&amp;</code></pre>\n');
    assert.match(renderMarkdownHtml('```python linenums\npass\n```'), /class="language-python"/);
});
