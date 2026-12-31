#!/usr/bin/env node
/**
 * Wiki provenance: check every quoted passage a citation carries against its
 * source PDF, and record where on the page it is.
 *
 *   npm run provenance            check, and rewrite src/data/provenance.json
 *   npm run provenance -- --check check only; exit 1 if the file would change
 *
 * A lesson cites with <Cite id="gale-2013" page={4} quote="exact words from the source" />.
 * The PDFs live in literature/<any folder>/<ref-id>.pdf, which git ignores:
 * the papers are copyrighted and are never committed. What this writes IS
 * committed: for each source on disk its page count, and for each quote the
 * page it was found on and its rectangles as fractions of the page, so the
 * site can draw the highlight without searching the PDF in the browser.
 *
 * A quote matches as letters and digits only, so line breaks, hyphenation,
 * ligatures and quote marks do not matter. A quote that is not in its source
 * fails the run. A source that is not on this machine keeps whatever the file
 * already records for it, so a partial literature folder loses nothing.
 *
 * Needs `pdftotext` (poppler) on the PATH.
 */
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname), '..');
const OUT = path.join(ROOT, 'src/data/provenance.json');
const LIT = path.join(ROOT, 'literature');
const CONTENT = path.join(ROOT, 'src/content/wiki');
const checkOnly = process.argv.includes('--check');

/** Same as src/lib/provenance.ts: keep the two in step. */
const norm = (s) => s.normalize('NFKC').toLowerCase().replace(/[^a-z0-9]+/g, '');
const quoteKey = (id, quote) => createHash('sha1').update(`${id}|${norm(quote)}`).digest('hex').slice(0, 12);

function walk(dir, test, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, test, out);
    else if (test(e.name)) out.push(p);
  }
  return out;
}

const unescapeXml = (s) =>
  s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;|&#39;/g, "'").replace(/&amp;/g, '&');

/** Every word of a PDF with its box, plus the words joined into one stream. */
function readPdf(file) {
  const xml = execFileSync('pdftotext', ['-bbox', file, '-'], { encoding: 'utf8', maxBuffer: 256 * 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore'] });
  const words = [];
  let pages = 0;
  for (const pm of xml.matchAll(/<page width="([\d.]+)" height="([\d.]+)">([\s\S]*?)<\/page>/g)) {
    pages += 1;
    const w = Number(pm[1]);
    const h = Number(pm[2]);
    for (const wm of pm[3].matchAll(/<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" yMax="([-\d.]+)">([\s\S]*?)<\/word>/g)) {
      const s = norm(unescapeXml(wm[5]));
      if (s) words.push({ page: pages, x0: wm[1] / w, y0: wm[2] / h, x1: wm[3] / w, y1: wm[4] / h, s });
    }
  }
  let stream = '';
  const owner = [];
  words.forEach((wd, i) => {
    stream += wd.s;
    for (let k = 0; k < wd.s.length; k += 1) owner.push(i);
  });
  return { pages, words, stream, owner };
}

/** One box per run of words on a line: [page, x0, y0, x1, y1], fractions of the page. */
function rectsFor(pdf, a, b) {
  const r = [];
  for (const i of [...new Set(pdf.owner.slice(a, b))].sort((x, y) => x - y)) {
    const w = pdf.words[i];
    const last = r[r.length - 1];
    if (last && last[0] === w.page && Math.abs(last[2] - w.y0) < 0.006 && w.x0 - last[3] > -0.01 && w.x0 - last[3] < 0.04) {
      last[3] = Math.max(last[3], w.x1);
      last[2] = Math.min(last[2], w.y0);
      last[4] = Math.max(last[4], w.y1);
    } else r.push([w.page, w.x0, w.y0, w.x1, w.y1]);
  }
  return r.map(([p, ...q]) => [p, ...q.map((v) => Math.round(v * 10000) / 10000)]);
}

/** The passage nearest the stated page, or null. */
function locate(pdf, quote, page) {
  const q = norm(quote);
  if (!q) return null;
  const hits = [];
  for (let at = pdf.stream.indexOf(q); at !== -1; at = pdf.stream.indexOf(q, at + 1)) hits.push(at);
  if (!hits.length) return null;
  const pageOf = (h) => pdf.words[pdf.owner[h]].page;
  const a = page ? hits.reduce((best, h) => (Math.abs(pageOf(h) - page) < Math.abs(pageOf(best) - page) ? h : best)) : hits[0];
  const rects = rectsFor(pdf, a, a + q.length);
  return { page: rects[0][0], rects };
}

// ── the citations that carry a quote ──
const attr = (tag, name) => {
  const m = tag.match(new RegExp(`\\b${name}=(?:"([^"]*)"|\\{\\s*(?:"([^"]*)"|'([^']*)'|\`([^\`]*)\`|(\\d+))\\s*\\})`));
  return m ? (m[1] ?? m[2] ?? m[3] ?? m[4] ?? m[5]) : undefined;
};
const cites = [];
for (const file of walk(CONTENT, (n) => n.endsWith('.mdx'))) {
  const text = fs.readFileSync(file, 'utf8');
  for (const m of text.matchAll(/<Cite\b[^>]*>/g)) {
    const quote = attr(m[0], 'quote');
    if (!quote) continue;
    const line = text.slice(0, m.index).split('\n').length;
    cites.push({ where: `${path.relative(ROOT, file)}:${line}`, id: attr(m[0], 'id'), page: Number(attr(m[0], 'page')) || 0, quote });
  }
}

// ── the gate: in an audited module every citation says what backs it ──
const AUDITED = ['qualitative'];
let unmarked = 0;
for (const mod of AUDITED) {
  for (const file of walk(path.join(CONTENT, mod), (n) => n.endsWith('.mdx'))) {
    const text = fs.readFileSync(file, 'utf8');
    for (const m of text.matchAll(/<Cite\b[^>]*>/g)) {
      if (attr(m[0], 'quote') || /\s(whole|pending)[\s/>=]/.test(m[0])) continue;
      const line = text.slice(0, m.index).split('\n').length;
      console.error(`UNMARKED    ${path.relative(ROOT, file)}:${line}  ${attr(m[0], 'id')}: needs a quote, or \`whole\`, or \`pending\``);
      unmarked += 1;
    }
  }
}

// ── the sources on this machine ──
const textFiles = new Map();
for (const f of walk(LIT, (n) => n.endsWith('.txt'))) {
  // A source with no pages (an e-book's text): quotes are checked, nothing is highlighted.
  if (path.relative(LIT, f).split(path.sep).length === 2) textFiles.set(path.basename(f, '.txt'), f);
}
const pdfFiles = new Map();
for (const f of walk(LIT, (n) => n.endsWith('.pdf'))) {
  const id = path.basename(f, '.pdf');
  // literature/<module>/<id>.pdf only: PDFs kept deeper (a discover run's own folder) are not wiki sources.
  if (path.relative(LIT, f).split(path.sep).length === 2 && !pdfFiles.has(id)) pdfFiles.set(id, f);
}

const before = fs.existsSync(OUT) ? JSON.parse(fs.readFileSync(OUT, 'utf8')) : { sources: {}, quotes: {} };
const next = { sources: { ...before.sources }, quotes: {} };
const cache = new Map();
const pdfOf = (id) => {
  if (!cache.has(id)) cache.set(id, readPdf(pdfFiles.get(id)));
  return cache.get(id);
};
for (const id of pdfFiles.keys()) next.sources[id] = { pages: pdfOf(id).pages };

let bad = 0;
let kept = 0;
for (const c of cites) {
  const key = quoteKey(c.id, c.quote);
  const n = c.quote.trim().split(/\s+/).length;
  if (n < 4 || n > 25) {
    console.error(`BAD LENGTH  ${c.where}  ${c.id}: ${n} words (4 to 25)`);
    bad += 1;
    continue;
  }
  if (!pdfFiles.has(c.id) && textFiles.has(c.id)) {
    if (norm(fs.readFileSync(textFiles.get(c.id), 'utf8')).includes(norm(c.quote))) next.quotes[key] = { page: 0, rects: [] };
    else {
      console.error(`NOT FOUND   ${c.where}  ${c.id}: "${c.quote}"`);
      bad += 1;
    }
    continue;
  }
  if (!pdfFiles.has(c.id)) {
    if (before.quotes[key]) {
      next.quotes[key] = before.quotes[key];
      kept += 1;
    } else {
      console.error(`NO SOURCE   ${c.where}  ${c.id}: no PDF in literature/ and nothing recorded for this quote`);
      bad += 1;
    }
    continue;
  }
  const hit = locate(pdfOf(c.id), c.quote, c.page);
  if (!hit) {
    console.error(`NOT FOUND   ${c.where}  ${c.id}: "${c.quote}"`);
    bad += 1;
    continue;
  }
  if (c.page && hit.page !== c.page) {
    console.error(`WRONG PAGE  ${c.where}  ${c.id}: says p. ${c.page}, found on p. ${hit.page}`);
    bad += 1;
    continue;
  }
  next.quotes[key] = hit;
}

const sorted = (o) => Object.fromEntries(Object.keys(o).sort().map((k) => [k, o[k]]));
const json = `${JSON.stringify({ sources: sorted(next.sources), quotes: sorted(next.quotes) }, null, 1)}\n`;
const changed = !fs.existsSync(OUT) || fs.readFileSync(OUT, 'utf8') !== json;
console.log(
  `${cites.length} quoted citations, ${Object.keys(next.quotes).length} located (${kept} kept from the file, source not on this machine), ` +
    `${Object.keys(next.sources).length} sources recorded, ${bad} failed`,
);
if (unmarked) console.error(`${unmarked} citation(s) in an audited module say nothing about what backs them`);
if (bad || unmarked) process.exit(1);
if (checkOnly) {
  if (changed) {
    console.error('src/data/provenance.json is out of date: run `npm run provenance`');
    process.exit(1);
  }
} else if (changed) {
  fs.writeFileSync(OUT, json);
  console.log(`wrote ${path.relative(ROOT, OUT)}`);
}
