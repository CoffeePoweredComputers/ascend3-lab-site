One zip of CSVs for the whole study.

## Files

| File | One row per | Notes |
| --- | --- | --- |
| `items.csv` | submission | Status, flags and notes. |
| `texts.csv` | written part | Concepts, links, README and file list. |
| `codes.csv` | code applied | Closed decks only. `coder` is a coder code or `CONSENSUS`. |
| `assignments.csv` | card dealt to a coder | |
| `memos.csv` | memo | Jots and memos. |
| `agreement.csv` | question or code, per deck | As frozen at close. |
| `codebook.csv` | code, per version | With each version's note. |
| `final_codes.csv` | code on a submission | From the final pass. `source` is `single`, `agreed` or `consensus`. |

Every file identifies a submission by `token`. `project` is which project it was handed in for and `hash` is the team, as `group<N>`: join these to the course's own list of submissions.

## Using it

- For the counts by project, count rows per `code` and `project` in `final_codes.csv`.
- Keep the export you analysed.

Cells starting with `=`, `+`, `-` or `@` have a leading apostrophe so spreadsheets do not run them.
