One zip of CSVs for the whole study.

## Files

| File | One row per | Notes |
| --- | --- | --- |
| `items.csv` | submission | Status, flags and notes. |
| `texts.csv` | written part | Concepts, links, README and file list. |
| `codes.csv` | code applied | Closed decks only. `coder` is a coder code or `CONSENSUS`. |
| `assignments.csv` | card dealt to a coder | |
| `memos.csv` | memo | Jots and memos. Jots on a card whose round is not closed yet are left out. |
| `agreement.csv` | question or code, per round | As frozen at close. |
| `codebook.csv` | code, per version | With each version's note. |
| `rounds.csv` | submission of a settled round | Round, version coded under, agreed kind, `source`, each person's blind kind, why, jots. |
| `final_codes.csv` | kind on a submission | The agreed kind as of the final codebook. After the final revision. |
| `code_history.csv` | change, per version | Added, renamed, reworded, merged, dropped. |

Every file identifies a submission by `token`. `project` is which project it was handed in for and `hash` is the team, as `group<N>`: join these to the course's own list of submissions.

## Using it

- For the counts by project, count rows per `code` and `project` in `final_codes.csv`.
- `source`: `agreed` (everyone chose the same), `consensus` (reconciled), `single` (one person coded it).
- Keep the export you analysed.

Cells starting with `=`, `+`, `-` or `@` have a leading apostrophe so spreadsheets do not run them.
