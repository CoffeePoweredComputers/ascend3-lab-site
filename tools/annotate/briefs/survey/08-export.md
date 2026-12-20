## Files

| File | One row per | Notes |
| --- | --- | --- |
| `items.csv` | answer | Status, flags and notes. |
| `texts.csv` | written part | The question, the choices and the answer. |
| `rounds.csv` | answer of a settled round | Round, version coded under, agreed codes, `source`, each person's blind codes, why, jots. |
| `final_codes.csv` | code on an answer | Agreed codes as of the final codebook. After the final revision. |
| `code_history.csv` | change, per version | Added, renamed, reworded, merged, dropped. |
| `codes.csv` | code applied | As ticked. Closed decks only. `coder` is a coder code or `CONSENSUS`. |
| `assignments.csv` | card dealt to a coder | |
| `memos.csv` | memo | Jots and memos. Jots of a round still being coded are left out. |
| `agreement.csv` | code, per round | As frozen at close. |
| `codebook.csv` | code, per version | With each version's note. |
| `themes.csv` | code in a theme | |
| `quotes.csv` | quote | Card or passage, by coder code. |

- `token` identifies an answer in every file.
- `hash` is the participant id from the import file. Join on it across the questions of the survey.
- `source`: `meeting` (round 1), `agreed` (everyone the same), `consensus` (reconciled), `single` (one person coded it).
- A dropped code is off `rounds.csv` and `final_codes.csv`, and stays in `codes.csv` as ticked.
- Cells starting with `=`, `+`, `-` or `@` get a leading apostrophe so spreadsheets do not run them.
