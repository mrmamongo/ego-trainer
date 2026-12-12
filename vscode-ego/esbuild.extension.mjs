#!/usr/bin/env node
/** Bundle the host entry for the Node 22 runtime of VS Code 1.106+.
 * Pi's ESM packages are loaded only when selected and included as VSIX dependencies.
 */

import * as esbuild from 'esbuild';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const watch = process.argv.includes('--watch');

const options = {
    entryPoints: [join(__dirname, 'src', 'extension.ts')],
    bundle: true,
    outfile: join(__dirname, 'out', 'extension.cjs'),
    format: 'cjs',
    platform: 'node',
    target: 'node22',
    external: ['vscode', '@earendil-works/pi-agent-core', '@earendil-works/pi-ai'],
    sourcemap: false,
    minify: true,
    logLevel: 'info',
};

if (watch) {
    const ctx = await esbuild.context(options);
    await ctx.watch();
    console.log('[extension] watching…');
} else {
    await esbuild.build(options);
    console.log('[extension] bundled out/extension.cjs');
}
