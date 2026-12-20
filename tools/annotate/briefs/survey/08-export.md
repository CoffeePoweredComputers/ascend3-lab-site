One zip of CSVs for this question.

## Files

| File | One row per | Notes |
| --- | --- | --- |
| `items.csv` | answer | Status, flags and notes. |
| `texts.csv` | written part | The question, the choices and the answer. |
| `codes.csv` | code applied | Closed decks only. `coder` is a coder code or `CONSENSUS`. |
| `assignments.csv` | card dealt to a coder | |
| `memos.csv` | memo | Jots and memos. |
| `agreement.csv` | question or code, per deck | As frozen at close. |
| `codebook.csv` | code, per version | With each version's note. |
| `final_codes.csv` | code on an answer | From the final pass. `source` is `single`, `agreed` or `consensus`. |
| `themes.csv` | code in a theme | |

- Every file identifies an answer by `token`.
- `hash` is the participant id from the import file. Join on it across the questions of the survey.

Cells starting with `=`, `+`, `-` or `@` have a leading apostrophe so spreadsheets do not run them.
