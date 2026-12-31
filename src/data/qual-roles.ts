/**
 * "Who does what, and when" — the people-and-handoffs of each tradition, for
 * the RoleWalkthrough component on the Choosing Your Path lesson.
 *
 * Both paths are shown with two people, so the only variable left is what the
 * second person is *for*: in the codebook path the two coders CONVERGE
 * (reconcile toward one shared codebook); in reflexive TA a second person is
 * optional and is there to DEEPEN the reading (never to reach agreement, never
 * scored). This is the lab's recommended way to run each path; the evidence is
 * in literature/qualitative/ledger/qual-roles.md. The two paths share a five-stage spine and align by
 * index so the component can show the same step in the other path.
 *
 * Each step also carries a small `visual` — the artifact that step produces
 * (a memo, two parallel drafts, a consolidation, the shared codebook, themes) —
 * reusing the running-example data so the walkthrough tells the same story as
 * the deeper lessons.
 */
import { codebookEntries, consolidationGroups, reflexiveThemes } from './qual-example';

type Tone = 'neutral' | 'good' | 'warn';

/** A small artifact rendered under a step. */
type Visual =
  | { kind: 'memo'; quote: string; note: string }
  | { kind: 'columns'; groups: { label: string; items: { code: string; tag?: string }[] }[] }
  | { kind: 'consolidation'; raw: string[]; into: string; rationale?: string }
  | { kind: 'codebook'; entries: { code: string; definition: string }[] }
  | { kind: 'themes'; items: { name: string; codes: string[] }[] };

type Step = {
  /** shared spine label */
  stage: string;
  /** role ids active at this step */
  actors: string[];
  /** what they do (1–2 sentences) */
  body: string;
  /** short purpose tag rendered as a badge */
  purpose: string;
  /** badge colour: neutral = independent, good = converge, warn = deepen */
  tone: Tone;
  /** one-liner used as the cross-path contrast */
  summary: string;
  /** the artifact this step produces */
  visual: Visual;
};

type Path = { id: string; label: string; steps: Step[] };

const cbEntries = codebookEntries.slice(0, 3).map((e) => ({ code: e.code, definition: e.definition }));
const reconcile = consolidationGroups[0];
const rtaThemes = reflexiveThemes.slice(0, 2).map((t) => ({
  name: t.name,
  codes: t.categories.flatMap((c) => c.codes),
}));

export const roleWalkthrough: {
  roles: { id: string; label: string; icon: string }[];
  paths: Path[];
} = {
  roles: [
    { id: 'coderA', label: 'Coder A', icon: 'user' },
    { id: 'coderB', label: 'Coder B', icon: 'user' },
    { id: 'analyst', label: 'Analyst', icon: 'mirror' },
    { id: 'friend', label: 'Critical friend', icon: 'users' },
  ],
  paths: [
    {
      id: 'codebook',
      label: 'Codebook / coding-reliability',
      steps: [
        {
          stage: 'Familiarize & memo',
          actors: ['coderA', 'coderB'],
          body: 'Both coders read the transcripts and write their own memos and jottings. Do this separately, so that neither of you anchors the other.',
          purpose: 'Independent',
          tone: 'neutral',
          summary: 'Both coders read + memo, separately.',
          visual: {
            kind: 'memo',
            quote: 'I sat there for probably an hour before I asked',
            note: 'Jotting: a whole hour stuck before asking — why wait? Social risk? Flag to watch.',
          },
        },
        {
          stage: 'First codes',
          actors: ['coderA', 'coderB'],
          body: 'Each coder independently drafts codes on the same first few interviews, giving two parallel drafts. Overlap in different words is what the next step resolves.',
          purpose: 'Independent',
          tone: 'neutral',
          summary: 'Each drafts their own codes, independently.',
          visual: {
            kind: 'columns',
            groups: [
              {
                label: "Coder A's draft",
                items: [{ code: 'help-seeking delay' }, { code: 'fear of judgment' }, { code: 'trial-and-error' }],
              },
              {
                label: "Coder B's draft",
                items: [{ code: 'waited to ask' }, { code: 'scared to look dumb' }, { code: 'random changes' }],
              },
            ],
          },
        },
        {
          stage: 'The second person…',
          actors: ['coderA', 'coderB'],
          body: 'The two compare their draft codebooks and reconcile them into one shared codebook. We recommend settling disagreements by sharpening definitions; some teams may instead let the more experienced researcher decide.',
          purpose: 'Converge → agreement',
          tone: 'good',
          summary: 'Reconcile the two drafts into one shared codebook.',
          visual: {
            kind: 'consolidation',
            raw: reconcile.raw,
            into: reconcile.consolidated,
            rationale: "Both coders' wording for the same affective barrier → one shared, defined code.",
          },
        },
        {
          stage: 'Expand',
          actors: ['coderA', 'coderB'],
          body: 'They apply the shared codebook to the next set of interviews, add or split codes as needed, and consolidate again. Expect several rounds before new codes stop appearing.',
          purpose: 'Converge (iterate)',
          tone: 'good',
          summary: 'Apply to the next set, expand, consolidate — loop.',
          visual: { kind: 'codebook', entries: cbEntries },
        },
        {
          stage: 'How you defend it',
          actors: ['coderA', 'coderB'],
          body: 'Show how you reached consensus and keep an audit trail. A reported κ/α is a separate, optional claim. It is generally accepted that the double-coding is done independently, without conferring. We recommend computing it on a held-out portion you have not discussed.',
          purpose: 'Consensus (+ optional IRR)',
          tone: 'good',
          summary: 'Consensus + audit trail (κ only via a held-out pass).',
          visual: {
            kind: 'memo',
            quote: "v0.3 — merged 'felt stupid' into 'fear of negative evaluation'",
            note: 'Audit trail: who changed what, when, and why. The log lets a reader follow how the codebook got here.',
          },
        },
      ],
    },
    {
      id: 'rta',
      label: 'Reflexive thematic analysis',
      steps: [
        {
          stage: 'Familiarize & memo',
          actors: ['analyst', 'friend'],
          body: 'The analyst reads deeply and keeps reflexive memos, questioning their own assumptions and position as well as the data. One analyst is enough for reflexive TA; here a critical friend reads along and does the same.',
          purpose: 'Immersive',
          tone: 'neutral',
          summary: 'Read + memo reflexively; a critical friend is optional.',
          visual: {
            kind: 'memo',
            quote: "didn't want the TA to think I was dumb",
            note: 'Reflexive note: am I reading my own student-anxiety into this? What is *their* stake in looking competent?',
          },
        },
        {
          stage: 'First codes',
          actors: ['analyst', 'friend'],
          body: 'The analyst codes for semantic and latent meaning, bringing their own interpretive lens. If the critical friend codes too, expect two different readings; that is not an error to fix.',
          purpose: 'Interpretive',
          tone: 'neutral',
          summary: 'Code for semantic + latent meaning.',
          visual: {
            kind: 'columns',
            groups: [
              { label: "Analyst's reading", items: [{ code: 'asking as last resort', tag: 'latent' }] },
              { label: "Critical friend's reading", items: [{ code: 'managing how I am seen', tag: 'latent' }] },
            ],
          },
        },
        {
          stage: 'The second person…',
          actors: ['analyst', 'friend'],
          body: 'They talk. The critical friend challenges the reading — "what makes you see it that way?" — to deepen and complicate it. Codes may change as a result, but the aim is a richer reading, not consensus, and nobody scores agreement.',
          purpose: 'Discuss → depth',
          tone: 'warn',
          summary: 'Critical friend challenges the reading; no consensus sought, nothing scored.',
          visual: {
            kind: 'memo',
            quote: '"the tool talks past me" — the error withholds access',
            note: 'Critical friend: what makes you read it as *withholding* rather than just confusing? Push the interpretation further.',
          },
        },
        {
          stage: 'Construct themes',
          actors: ['analyst', 'friend'],
          body: 'The analyst constructs themes from the codes. Themes are interpretive outputs, created by the analyst; talking them through can deepen them, but a second reader is not a way to guarantee that they are true or accurate.',
          purpose: 'Interpret (enrich)',
          tone: 'warn',
          summary: 'Construct themes from the codes.',
          visual: { kind: 'themes', items: rtaThemes },
        },
        {
          stage: 'How you defend it',
          actors: ['analyst', 'friend'],
          body: 'Show your reflexivity, keep a clear audit trail, and name and define themes carefully. Inter-rater reliability is rejected on principle; a second person, if you have one, is here for depth, not agreement.',
          purpose: 'Reflexivity (no IRR)',
          tone: 'neutral',
          summary: 'Reflexivity + audit trail; IRR rejected on principle.',
          visual: {
            kind: 'memo',
            quote: 'Reflexivity statement + audit trail',
            note: "No κ here — a second reader deepened the analysis, they didn't 'agree' with it.",
          },
        },
      ],
    },
  ],
};
