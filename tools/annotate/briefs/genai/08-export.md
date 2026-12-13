One zip of CSVs for the whole study.

## Files

| File | One row per | Notes |
| --- | --- | --- |
| `items.csv` | card | Triage status, flags and notes. `coding_only` is 1 for a card that was not in the reading sample, 0 for one everyone read. |
| `texts.csv` | part of a card | `reported`, `tools`, `reflection` and `chats`. `chats` is a JSON list of conversations, each with its turns. `kind` is hidden in the tool: `chats read`, `chats not all read`, `AI, no chat` or `no AI`, the groups the sample was drawn over. |
| `codes.csv` | code applied | Closed decks only. `coder` is a coder code or `CONSENSUS`. |
| `assignments.csv` | card dealt to a coder | A done card with no `codes.csv` rows for a multi-label dimension was coded "none". |
| `memos.csv` | memo | Jottings, memos and questions. |
| `questions.csv` | wording of a research question | Every wording, oldest first. |
| `personal_codes.csv` | person's own code | From open coding, with what the merge made of it in `became`. |
| `personal_code_cards.csv` | card a personal code is on | Joins to `personal_codes.csv` on `code_id`. |
| `agreement.csv` | dimension or code, per round | As frozen at close. |
| `codebook.csv` | code, per version | With each version's note. |
| `final_codes.csv` | code on a card | From the final pass. `source` is `single`, `agreed` or `consensus`. A row with no code means nothing applied. |
| `themes.csv` | code in a theme | The team's themes with their statements. |

Every file identifies a card by `token`. `hash` is the student's P-ID, the same across deliverables, so a student's cards can be followed from D1 to D5. `homework` is the deliverable and `project` is always `Project_3`.

## Using it

- Keep the export where the dataset is kept: it carries P-IDs.
- Keep the export you analysed.

## Reporting the sample

- Say how many cards were read (`coding_only` 0) and how many were coded.
- Say how the sample was drawn: an equal number from each kind and deliverable, one card a student, with the seed the importer printed.
- The cards that were read shaped the codebook. Say so, and check that codes on the unread cards look the same before pooling them.

Cells starting with `=`, `+`, `-` or `@` have a leading apostrophe so spreadsheets do not run them.
