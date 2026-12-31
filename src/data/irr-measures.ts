/**
 * Inter-rater reliability measures shown in the MeasureExplorer widget.
 * `formula` and `where` are author-written HTML (Unicode symbols + <sub> + the
 * .wiki-eq__frac fraction helper) — rendered with set:html in the component.
 * `citeIds` lists the source that backs the text first. `pendingIds` are the ones
 * nobody has opened yet, shown as "not yet checked". The evidence for each line is
 * in literature/qualitative/ledger/irr-measures.md.
 */
export type IrrMeasure = {
  id: string;
  name: string;
  citeIds: string[];
  pendingIds?: string[];
  formula: string;
  where: string;
  explanation: string;
  useCase: string;
};

const frac = (num: string, den: string) =>
  `<span class="wiki-eq__frac"><span class="wiki-eq__num">${num}</span><span class="wiki-eq__den">${den}</span></span>`;

export const irrMeasures: IrrMeasure[] = [
  {
    id: 'cohen-1960',
    name: "Cohen's κ",
    citeIds: ['cohen-1960', 'hallgren-2012', 'krippendorff-2018'],
    formula: `κ = ${frac('p<sub>o</sub> − p<sub>e</sub>', '1 − p<sub>e</sub>')}`,
    where: 'p<sub>o</sub> = observed agreement; p<sub>e</sub> = agreement expected by chance, from <em>each</em> coder’s own category rates.',
    explanation:
      'Observed agreement minus what two coders would reach by chance, rescaled by the room left above chance. Krippendorff objects that it overestimates reliability when the coders favour different categories, and calls it inappropriate for assessing reliability in content analysis.',
    useCase: 'Exactly two coders who both code every item in the reliability sample, unordered (nominal) categories.',
  },
  {
    id: 'cohen-1968',
    name: 'Weighted κ',
    citeIds: ['hallgren-2012', 'cohen-1968'],
    pendingIds: ['cohen-1968'],
    formula: `κ<sub>w</sub> = 1 − ${frac('Σ w<sub>ij</sub> o<sub>ij</sub>', 'Σ w<sub>ij</sub> e<sub>ij</sub>')}`,
    where: 'w<sub>ij</sub> = disagreement weight between categories i and j; o<sub>ij</sub> / e<sub>ij</sub> = observed / expected counts. This formula and its symbols rest on Cohen (1968), <span class="wiki-cite__pending">not yet checked</span>.',
    explanation:
      'Larger disagreements are penalised more than smaller ones, so near-misses cost less than gross errors.',
    useCase: 'Two coders, ordered (ordinal) categories where some disagreements are worse than others.',
  },
  {
    id: 'scott-1955',
    name: "Scott's π",
    citeIds: ['krippendorff-2018', 'gwet-2008', 'scott-1955'],
    pendingIds: ['scott-1955'],
    formula: `π = ${frac('p<sub>o</sub> − p<sub>e</sub>', '1 − p<sub>e</sub>')}`,
    where: 'p<sub>e</sub> = Σ p̄<sub>k</sub>², using the <em>pooled</em> category proportions p̄<sub>k</sub> shared across both coders.',
    explanation:
      'Like kappa, but chance is estimated from one shared category distribution (the pooled marginals) rather than each coder’s own.',
    useCase: 'Two coders, nominal — an alternative to kappa using pooled chance.',
  },
  {
    id: 'fleiss-1971',
    name: "Fleiss' κ",
    citeIds: ['gwet-2008', 'hallgren-2012', 'fleiss-1971'],
    pendingIds: ['fleiss-1971'],
    formula: `κ = ${frac('P̄ − P̄<sub>e</sub>', '1 − P̄<sub>e</sub>')}`,
    where: 'P̄ = mean per-item agreement across coders; P̄<sub>e</sub> = Σ p<sub>j</sub>² over all category assignments.',
    explanation:
      "Scott's π extended to more than two coders — agreement is averaged over items and corrected for the overall category split.",
    useCase: 'Three or more coders, nominal, when each item is rated by the same number of coders but a different random sample of them. If the same coders rate every item, average Cohen’s κ over all coder pairs instead.',
  },
  {
    id: 'hayes-krippendorff-2007',
    name: "Krippendorff's α",
    citeIds: ['krippendorff-2018', 'hayes-krippendorff-2007'],
    pendingIds: ['hayes-krippendorff-2007'],
    formula: `α = 1 − ${frac('D<sub>o</sub>', 'D<sub>e</sub>')}`,
    where: 'D<sub>o</sub> = observed disagreement; D<sub>e</sub> = disagreement expected by chance, via a difference function δ matched to the data’s level.',
    explanation:
      'Works on disagreement: one minus the ratio of observed to expected disagreement, with δ chosen for nominal, ordinal, or interval data.',
    useCase: 'Any common measurement level, two or more coders, and/or missing data. Krippendorff, who developed it, calls it arguably the most general and flexible agreement measure with appropriate reliability interpretations in content analysis.',
  },
  {
    id: 'gwet-2008',
    name: "Gwet's AC1",
    citeIds: ['gwet-2008', 'krippendorff-2018'],
    formula: `AC1 = ${frac('p<sub>o</sub> − p<sub>e</sub>', '1 − p<sub>e</sub>')}`,
    where: `p<sub>e</sub> = ${frac('1', 'q − 1')} · Σ π<sub>k</sub>(1 − π<sub>k</sub>); q = number of categories; π<sub>k</sub> = mean proportion classified into category k.`,
    explanation:
      'Same shape as kappa, but the chance term shrinks when one category dominates, so high agreement is less likely to come out as a low coefficient.',
    useCase: 'Skewed / high-prevalence coding where kappa is paradoxically low despite high agreement. Near 50% prevalence, Gwet finds that all the agreement statistics he compared perform alike. AC1 is contested: Krippendorff argues that the meaning of its scale is not clear.',
  },
  {
    id: 'shrout-fleiss-1979',
    name: 'ICC',
    citeIds: ['hallgren-2012', 'shrout-fleiss-1979', 'mcgraw-wong-1996', 'koo-li-2016'],
    pendingIds: ['shrout-fleiss-1979', 'mcgraw-wong-1996', 'koo-li-2016'],
    formula: `Reliability = ${frac('Var(T)', 'Var(T) + Var(E)')}`,
    where: 'Var(T) = variance in the true scores; Var(E) = variance from measurement error between coders. (This is the general reliability ratio; ICCs are computed from different combinations of variance components, depending on the study design.)',
    explanation:
      'The share of total variance reflecting real differences between targets rather than rater noise; the exact form depends on your design.',
    useCase: 'Ordinal, interval, or ratio ratings rather than unordered categories; two or more coders.',
  },
];
