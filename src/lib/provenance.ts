/**
 * Provenance lookups for citations: which sources have a PDF on the server,
 * and where on the page a quoted passage is.
 *
 * The data is written by `npm run provenance` (scripts/provenance.mjs), which
 * checks every quote against its PDF. Nothing here is typed by hand.
 */
import { createHash } from 'node:crypto';
import data from '../data/provenance.json';

/** [page, x0, y0, x1, y1]: a box as fractions of that page. */
export type QuoteRect = [number, number, number, number, number];
type Provenance = {
  sources: Record<string, { pages: number }>;
  quotes: Record<string, { page: number; rects: QuoteRect[] }>;
};
const prov = data as unknown as Provenance;

/** Same as scripts/provenance.mjs: keep the two in step. */
const norm = (s: string) => s.normalize('NFKC').toLowerCase().replace(/[^a-z0-9]+/g, '');
const quoteKey = (id: string, quote: string) =>
  createHash('sha1').update(`${id}|${norm(quote)}`).digest('hex').slice(0, 12);

/** True when a PDF of this reference was on hand at the last provenance run. */
export function hasSource(id: string): boolean {
  return id in prov.sources;
}

/** The checked location of a quote, or undefined if the run has not seen it. */
export function locateQuote(id: string, quote: string): { page: number; rects: QuoteRect[] } | undefined {
  return prov.quotes[quoteKey(id, quote)];
}
