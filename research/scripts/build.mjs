// Builds gallery/index.html: one file with every tool, that works when opened straight from disk.
import { build } from 'esbuild';
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';

const root = new URL('../', import.meta.url);
const read = (p, enc = 'utf8') => readFile(new URL(p, root), enc);
const hash = (s) => `'sha256-${createHash('sha256').update(s).digest('base64')}'`;

const font = (await read('web/fonts/schibsted-grotesk-latin-wght-normal.woff2', 'base64'));
const css = (await read('web/app.css')).replace('/*FONT*/', () => `@font-face{font-family:"Schibsted Grotesk";font-weight:400 900;font-display:swap;src:url(data:font/woff2;base64,${font}) format("woff2")}`);
const out = await build({ entryPoints: [new URL('web/app.js', root).pathname], bundle: true, format: 'iife', target: 'es2022', charset: 'utf8', write: false, legalComments: 'none' });
const js = `\n${out.outputFiles[0].text.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '<\\!--')}`;
// Only this exact script may run, nothing may load from elsewhere, and the page may only talk to the local server that served it.
const csp = `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src ${hash(js)}; style-src 'unsafe-inline'; font-src data:; img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'">`;
const html = (await read('web/template.html')).replace('/*CSS*/', () => css).replace('/*JS*/', () => js).replace('<!--CSP-->', () => csp);
await writeFile(new URL('gallery/index.html', root), html);
console.log(`gallery/index.html, ${Math.round(html.length / 1024)} KB`);
