# ASCEND website

## Design rules: text, color and icons

These apply to every page. They were set on 2026-12-19 after a contrast and font-size
pass over the homepage; the numbers come from WCAG 2.x (1.4.3 and 1.4.11) and the common
16px body-text baseline.

### Color

- **No gray text.** Text is `text-text` (`--color-text`). Do not use `text-text-muted`,
  `text-slate-*` / `text-gray-*` on light surfaces, or opacity-faded text such as
  `text-primary/70` or `text-text/60`.
- **Hierarchy comes from size, weight, typeface and accent color**, not from fading text.
  Accent colors for text are `text-primary` and `text-secondary`.
- **On dark surfaces** (footer, terminal blocks) text is `text-slate-100` or `text-slate-200`.
- **Contrast floors:** 4.5:1 for normal text; 3:1 for large text (24px and up, or 18.66px
  and up in bold) and for outlines or marks that carry meaning. Aim for 7:1 on body text.
- **Amber:** the site accent `#D97706` fails on light backgrounds. For amber text, outlines
  and fills that carry text, use `--color-accent-strong` (`#B45309` light, the accent in dark).
- **Text on a filled primary/secondary/accent/danger background:** `--color-on-brand`
  (white in light mode, `#0F172A` in dark, because the dark theme's brand colors are
  light). In Tailwind markup: `text-white dark:text-slate-900`.
- **Headings on dark surfaces:** the global `h1`–`h6 { color }` rule is unlayered and beats
  Tailwind color utilities. Use the important form (`!text-slate-200`) there.

### Size

- **Body text:** 16px (`text-base`) or larger.
- **Secondary text** (metadata, chips, badges, link rows, dates, captions): 14px
  (`text-sm`) minimum. Badges are the one exception at 13px.
- **12px (`text-xs`) is the floor**, and only for short uppercase labels and fine print.
- **No arbitrary pixel sizes under 12px** (`text-[10px]` and the like). The only exception
  is initials inside a 32px avatar, at 11px.

### Icons

- **No emoji anywhere on the site.** Icons are line-drawn SVGs from `src/lib/icons.ts`,
  rendered with `<Icon name="…" />` in templates and `iconSvg('…')` in client scripts.
- **Data files name an icon** (`"icon": "shield"` in `wiki-modules.json`, `wiki-tools.json`,
  `tools/*/tool.json`); they never hold an emoji. Add a new drawing to `icons.ts` if the
  set lacks one.
- Plain typographic marks (`✓`, `✕`, `↓`, `☐`) are fine as text.

### Checking

Grepping the source is not enough: measure in a browser. Walk the visible text nodes,
composite each one's color over its real background, and flag anything under the contrast
floor or under 12px, in both light and dark mode.
