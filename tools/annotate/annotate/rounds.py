"""The round pathway (studies.Study.rounds), on top of what repo.py has.

The kept items are shuffled once and cut into equal parts, one per round,
when the lead locks the team (deal). Round 1's part is the reading pass
(coding_only = 0; the rest are coding_only = 1), and is then coded together at
one meeting: a batch of kind "meeting" pinned to the codebook draft, whose
consensus rows are the codes agreed card by card while the codes are written.
Publishing that draft is v1. Each later round is a batch of kind "round",
pinned to the latest published version and dealt to the whole team, coded
blind with a jot on every card; once closed its splits get consensus rows,
then a forward-only revision publishes the next version.

Where the codes are suggested (Study.suggest) there is no meeting. Everything
is read first, the model proposes the codes from everyone's jots, the lead
publishes that draft as v1, and every round from 1 is a blind round. A round's
cards are drawn when it is dealt: an equal share, at random, of the kept items
no round has yet, so items loaded later are in the rounds still to come.

A code's key is its identity across versions. A rename or reword keeps the
key, so the newest label is shown wherever an older version's code with that
key was ticked. A merge or drop takes the code out of the draft and is written
to code_change; agreed() carries every answer's codes through those changes.
Published versions, and what was coded under them, are never rewritten.
"""

from __future__ import annotations

import random
import sqlite3
from typing import Optional

from annotate import repo, stages, studies
from annotate.repo import Refused

# ----------------------------------------------------------------------- the deal


def _study(conn: sqlite3.Connection, track_id: int) -> Optional[studies.Study]:
    study = repo.study_of(conn, track_id)
    return study if study and study.rounds else None


def sizes(n: int, parts: int) -> list[int]:
    """n items cut into `parts` near-equal parts, the remainder to the first."""
    return [n // parts + (1 if k < n % parts else 0) for k in range(parts)]


def dealt(conn: sqlite3.Connection, track_id: int) -> bool:
    return bool(conn.execute("SELECT 1 FROM item WHERE track_id = ? AND round > 0 LIMIT 1", (track_id,)).fetchone())


def deal(conn: sqlite3.Connection, track_id: int) -> bool:
    """Shuffle the items once and cut them into the rounds. Made when the team
    is locked, and never again: a study already locked when this was built is
    dealt the first time it is opened. Returns True when it dealt."""
    study = _study(conn, track_id)
    if not study or study.suggest or dealt(conn, track_id) or not repo.team_locked(conn, track_id):
        return False  # where the codes are suggested, each round is drawn when it is dealt
    ids = [r["id"] for r in conn.execute(
        "SELECT i.id FROM item i JOIN item_state st ON st.item_id = i.id WHERE i.track_id = ? AND st.status != 'excluded' ORDER BY i.id",
        (track_id,),
    )]
    if not ids:
        return False
    random.shuffle(ids)
    start = 0
    for k, size in enumerate(sizes(len(ids), study.rounds), start=1):
        # Round 1 is read and jotted; the rest are only coded.
        conn.executemany(
            "UPDATE item SET round = ?, coding_only = ? WHERE id = ?", [(k, int(k > 1), i) for i in ids[start:start + size]]
        )
        start += size
    return True


def pool(conn: sqlite3.Connection, track_id: int) -> list[int]:
    """The kept items no round has yet."""
    return [r["id"] for r in conn.execute(
        "SELECT i.id FROM item i JOIN item_state st ON st.item_id = i.id"
        " WHERE i.track_id = ? AND i.round = 0 AND st.status = 'cleared' ORDER BY i.id",
        (track_id,),
    )]


def _draw(conn: sqlite3.Connection, track_id: int, study: studies.Study, k: int) -> None:
    """Round k's cards, where a round is drawn when it is dealt: an equal
    share of the pool, counting the rounds still to come, at random."""
    left = pool(conn, track_id)  # empty is no harm: the round has no cards, as a short study's last quarter has none
    random.shuffle(left)
    size = sizes(len(left), study.rounds - k + 1)[0]
    conn.executemany("UPDATE item SET round = ? WHERE id = ?", [(k, i) for i in left[:size]])


def closed_to_new(conn: sqlite3.Connection, track_id: int) -> bool:
    """No new item can join: the rounds were cut once (the meeting pathway),
    or the last round has been dealt (where each round is drawn as it is dealt)."""
    study = _study(conn, track_id)
    if not study:
        return False
    return bool(round_deck(conn, track_id, study.rounds)) if study.suggest else dealt(conn, track_id)


def round_items(conn: sqlite3.Connection, track_id: int, k: int) -> list[dict]:
    """The kept items of round k, in the deck's order. An item excluded since
    the deal is not in it: its round is just smaller."""
    return repo._items(conn, conn.execute(
        f"SELECT {repo.ITEM_COLUMNS} {repo.ITEM_FROM} WHERE i.track_id = ? AND i.round = ? AND st.status = 'cleared' ORDER BY i.shuffle_key",
        (track_id, k),
    ).fetchall())


def jots_on(conn: sqlite3.Connection, track_id: int, item_id: int) -> list[tuple[str, str]]:
    """Everyone's jot on one card, as (coder code, text). Only for a card whose
    blind work is over: the meeting's cards and a closed round's."""
    out: dict[str, list[str]] = {}
    for m in conn.execute(
        f"SELECT r.coder_code, {repo.JOT_TEXT} AS body FROM memo m JOIN roster r ON r.id = m.roster_id"
        " WHERE m.track_id = ? AND m.item_id = ? AND m.kind = 'jotting' ORDER BY r.coder_code, m.id",
        (track_id, item_id),
    ):
        out.setdefault(m["coder_code"], []).append(m["body"])
    return [(who, "\n\n".join(bodies)) for who, bodies in out.items()]


def _answers(conn: sqlite3.Connection, track_id: int, item_ids) -> dict[int, str]:
    """Each item's main written parts (Study.main_parts; all if none), for
    a code's example: on a survey card, the answer without the question."""
    study = repo.study_of(conn, track_id)
    main = set(study.main_parts) if study and study.main_parts else None
    out: dict[int, list[str]] = {}
    for i in item_ids:
        for t in conn.execute("SELECT part, text FROM item_text WHERE item_id = ? AND hidden = 0 ORDER BY ord, part", (i,)):
            if main is None or t["part"] in main:
                out.setdefault(i, []).append(t["text"])
    return {k: " ".join(v) for k, v in out.items()}


# -------------------------------------------------------------------- the meeting


def meeting(conn: sqlite3.Connection, track_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT b.*, v.n AS version_n FROM batch b JOIN codebook_version v ON v.id = b.version_id"
        " WHERE b.track_id = ? AND b.kind = 'meeting'",
        (track_id,),
    ).fetchone()


def open_meeting(conn: sqlite3.Connection, track_id: int, by: str) -> sqlite3.Row:
    """The meeting's deck: round 1's cards, pinned to the draft that becomes
    v1. Its rows are consensus rows only; nothing in it is blind."""
    existing = meeting(conn, track_id)
    if existing:
        return existing
    repo.require_open(conn, track_id, 4)
    study = _study(conn, track_id)
    version = repo.draft(conn, track_id) or repo.new_draft(conn, track_id, by)
    if not repo.version_tree(conn, version["id"]):
        repo.save_dimension(conn, track_id, "codes", "Codes", "multi", study.parts[0], study.parts, new=True)
    conn.execute(
        "INSERT INTO batch (track_id, version_id, kind, round_no, title, created_by, created_at) VALUES (?, ?, 'meeting', 1, ?, ?, ?)",
        (track_id, version["id"], "Round 1: codebook", by, repo.now()),
    )
    return meeting(conn, track_id)


def tick_counts(conn: sqlite3.Connection, batch_id: int) -> dict[int, int]:
    """{code id: cards it is ticked on} among a batch's consensus rows."""
    return {r["code_id"]: r["n"] for r in conn.execute(
        "SELECT an.code_id, COUNT(*) AS n FROM annotation an JOIN assignment a ON a.id = an.assignment_id"
        " WHERE a.batch_id = ? AND a.is_consensus = 1 GROUP BY an.code_id",
        (batch_id,),
    )}


def recorded(conn: sqlite3.Connection, batch_id: int) -> dict[int, set[str]]:
    """{item id: {"dimension/code"}} for every card with a consensus row."""
    out: dict[int, set[str]] = {}
    for r in conn.execute(
        "SELECT a.item_id, d.key AS dim, c.key AS code FROM assignment a"
        " LEFT JOIN annotation an ON an.assignment_id = a.id LEFT JOIN code c ON c.id = an.code_id"
        " LEFT JOIN dimension d ON d.id = c.dimension_id"
        " WHERE a.batch_id = ? AND a.is_consensus = 1 AND a.done_at IS NOT NULL",
        (batch_id,),
    ):
        codes = out.setdefault(r["item_id"], set())
        if r["code"]:
            codes.add(f"{r['dim']}/{r['code']}")
    return out


def _consensus_row(conn: sqlite3.Connection, batch_id: int, item_id: int) -> int:
    row = conn.execute(
        "SELECT id FROM assignment WHERE batch_id = ? AND item_id = ? AND is_consensus = 1", (batch_id, item_id)
    ).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO assignment (batch_id, item_id, is_consensus) VALUES (?, ?, 1)", (batch_id, item_id)).lastrowid


def meeting_record(
    conn: sqlite3.Connection, track_id: int, item: dict, chosen: list[str], new: Optional[tuple[str, str]] = None
) -> None:
    """The codes agreed on one round 1 card. `chosen` are code keys of the
    draft; `new` is (name, definition) for a code made on this card, which
    becomes its example and is ticked. Nothing ticked is "none of these"."""
    batch = meeting(conn, track_id)
    if not batch or batch["status"] != "open":
        raise Refused("The meeting is over: codebook v1 is published.")
    if item["round"] != 1 or item["status"] != "cleared":
        raise Refused("That card is not one of round 1's.")
    dim = repo.version_tree(conn, batch["version_id"])[0]
    keys = list(dict.fromkeys(chosen))
    if new:
        name, definition = (v.strip() for v in new)
        same = next((c for c in dim["codes"] if repo._norm(c["label"]) == repo._norm(name)), None)
        if same:
            keys.append(same["key"])  # already in the codebook; tick that one
        else:
            if not name or not definition:
                raise Refused("A new code needs a name and a definition.")
            key = repo._free_key(name, {c["key"] for c in dim["codes"]})
            example = _answers(conn, track_id, [item["id"]]).get(item["id"], "")
            repo.save_code(conn, track_id, dim["key"], key, {"label": name[:80], "definition": definition, "example": example[:600]}, new=True)
            keys.append(key)
    repo.save_codes(conn, batch, _consensus_row(conn, batch["id"], item["id"]), {dim["key"]: keys})


def reword(conn: sqlite3.Connection, track_id: int, key: str, label: str, definition: str) -> None:
    """Rename or reword a code of the draft. It is the same code (same key),
    so the change shows on every card it is ticked on, earlier ones too."""
    version = repo.draft(conn, track_id)
    if not version:
        raise Refused("There is no draft to change.")
    dim = repo.version_tree(conn, version["id"])[0]
    code = next((c for c in dim["codes"] if c["key"] == key), None)
    if not code:
        raise Refused("No such code in the draft.")
    if not label.strip() or not definition.strip():
        raise Refused("A code needs a name and a definition.")
    if any(c["key"] != key and repo._norm(c["label"]) == repo._norm(label) for c in dim["codes"]):
        raise Refused("Another code already has that name. To put two codes together, merge them.")
    repo.save_code(conn, track_id, dim["key"], key, {
        "label": label.strip()[:80], "definition": definition, "include": code["include"], "exclude": code["exclude"], "example": code["example"],
    })


def publish_meeting(conn: sqlite3.Connection, track_id: int, by: str) -> None:
    """The last card is recorded: the draft becomes v1, the meeting closes and
    every round 1 answer carries the codes agreed on it."""
    batch = meeting(conn, track_id)
    if not batch or batch["status"] != "open":
        raise Refused("There is no meeting under way.")
    done = recorded(conn, batch["id"])
    left = [i for i in round_items(conn, track_id, 1) if i["id"] not in done]
    if left:
        raise Refused(f"{len(left)} card(s) are not recorded yet.")
    repo.publish(conn, track_id, "Written at the round 1 meeting, coding the round 1 answers together.")
    conn.execute("UPDATE batch SET status = 'closed', closed_at = ? WHERE id = ?", (repo.now(), batch["id"]))
    repo.set_stage_done(conn, track_id, 4, True, by)


# ---------------------------------------------------------- the suggested codebook


def seed(conn: sqlite3.Connection, track_id: int, by: str, codes: list[dict]) -> int:
    """The model's suggestion as the draft that becomes v1: the study's one
    dimension and a code for each {"name", "definition"}. Once, before any
    version exists. Returns how many codes went in."""
    study = _study(conn, track_id)
    if not study or not study.suggest:
        raise Refused("In this study the codes are not suggested.")
    repo.require_open(conn, track_id, 4)
    if repo.versions(conn, track_id):
        raise Refused("This study already has a codebook.")
    key, name, mode = study.question
    repo.new_draft(conn, track_id, by)
    repo.save_dimension(conn, track_id, key, name, mode, study.parts[0], study.parts, new=True)
    taken: set[str] = set()
    for c in codes:
        label, definition = str(c.get("name") or "").strip()[:80], str(c.get("definition") or "").strip()
        if not label or not definition or any(repo._norm(label) == repo._norm(t) for t in taken):
            continue
        dim = repo.version_tree(conn, repo.draft(conn, track_id)["id"])[0]
        repo.save_code(conn, track_id, key, repo._free_key(label, {x["key"] for x in dim["codes"]}), {"label": label, "definition": definition}, new=True)
        taken.add(label)
    return len(taken)


def publish_first(conn: sqlite3.Connection, track_id: int, by: str) -> None:
    """The suggested draft, as the lead left it, becomes v1 and the rounds open."""
    study = _study(conn, track_id)
    if not study or not study.suggest:
        raise Refused("In this study v1 is written at the round 1 meeting.")
    if repo.latest_published(conn, track_id):
        raise Refused("Codebook v1 is already published.")
    repo.publish(conn, track_id, "Suggested by the model from everyone's jots, then looked over by the lead.")
    repo.set_stage_done(conn, track_id, 4, True, by)


# ------------------------------------------------------------------ later rounds


def round_deck(conn: sqlite3.Connection, track_id: int, k: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT b.*, v.n AS version_n FROM batch b JOIN codebook_version v ON v.id = b.version_id"
        " WHERE b.track_id = ? AND b.kind = 'round' AND b.round_no = ?",
        (track_id, k),
    ).fetchone()


def deal_round(conn: sqlite3.Connection, track_id: int, k: int, by: str) -> int:
    """Round k's cards to everyone on the team, pinned to the latest published
    version. Once."""
    study = _study(conn, track_id)
    if not study or not stages.first_round(study) <= k <= study.rounds:
        raise Refused("No such round.")
    repo.require_open(conn, track_id, stages.round_number(study, k))
    if round_deck(conn, track_id, k):
        raise Refused(f"Round {k} has already been dealt.")
    version = repo.latest_published(conn, track_id)
    if not version:
        raise Refused("Publish a codebook version first.")
    if repo.draft(conn, track_id):
        raise Refused("A codebook draft is open. Publish it first.")
    coders = [r["id"] for r in repo.roster(conn, track_id, active_only=True)]
    if len(coders) < 2:
        raise Refused("A round needs at least two people, so their codes can be compared.")
    if study.suggest:
        held = conn.execute(
            "SELECT COUNT(*) FROM item i JOIN item_state st ON st.item_id = i.id WHERE i.track_id = ? AND i.round = 0 AND st.status = 'pii_hold'",
            (track_id,),
        ).fetchone()[0]
        if k == study.rounds and held:
            # Kept after the last draw, it would be in no round and never coded.
            raise Refused(f"{held} flagged card(s) no round has yet are waiting for you. Keep or exclude them before the last round is dealt.")
        _draw(conn, track_id, study, k)
    batch_id = conn.execute(
        "INSERT INTO batch (track_id, version_id, kind, round_no, title, created_by, created_at) VALUES (?, ?, 'round', ?, ?, ?, ?)",
        (track_id, version["id"], k, f"Round {k}", by, repo.now()),
    ).lastrowid
    conn.executemany("INSERT INTO batch_coder (batch_id, roster_id) VALUES (?, ?)", [(batch_id, c) for c in coders])
    conn.executemany(
        "INSERT INTO assignment (batch_id, item_id, roster_id) VALUES (?, ?, ?)",
        [(batch_id, i["id"], c) for i in round_items(conn, track_id, k) for c in coders],
    )
    return batch_id


def into_round(conn: sqlite3.Connection, item_id: int) -> None:
    """A card the lead keeps while its round is being coded goes back to
    everyone on that deck, whose submit is undone."""
    item = conn.execute("SELECT track_id, round FROM item WHERE id = ?", (item_id,)).fetchone()
    study = _study(conn, item["track_id"]) if item else None
    if not study or item["round"] < stages.first_round(study):
        return
    deck = round_deck(conn, item["track_id"], item["round"])
    if not deck or deck["status"] != "open":
        return
    for c in conn.execute("SELECT roster_id FROM batch_coder WHERE batch_id = ?", (deck["id"],)).fetchall():
        conn.execute("INSERT OR IGNORE INTO assignment (batch_id, item_id, roster_id) VALUES (?, ?, ?)", (deck["id"], item_id, c["roster_id"]))
        conn.execute("UPDATE batch_coder SET submitted_at = NULL WHERE batch_id = ? AND roster_id = ?", (deck["id"], c["roster_id"]))


def waiting_flags(conn: sqlite3.Connection, track_id: int, k: int) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM item i JOIN item_state st ON st.item_id = i.id WHERE i.track_id = ? AND i.round = ? AND st.status = 'pii_hold'",
        (track_id, k),
    ).fetchone()[0]


def coded(conn: sqlite3.Connection, batch_id: int) -> dict[int, dict[str, set[str]]]:
    """{item id: {coder code: {"dimension/code"}}} for a closed deck: what each
    person ticked blind. Only cards someone finished."""
    out: dict[int, dict[str, set[str]]] = {}
    for r in conn.execute(
        "SELECT a.item_id, r.coder_code, d.key AS dim, c.key AS code FROM assignment a JOIN roster r ON r.id = a.roster_id"
        " LEFT JOIN annotation an ON an.assignment_id = a.id LEFT JOIN code c ON c.id = an.code_id"
        " LEFT JOIN dimension d ON d.id = c.dimension_id"
        " WHERE a.batch_id = ? AND a.is_consensus = 0 AND a.done_at IS NOT NULL",
        (batch_id,),
    ):
        codes = out.setdefault(r["item_id"], {}).setdefault(r["coder_code"], set())
        if r["code"]:
            codes.add(f"{r['dim']}/{r['code']}")
    return out


def splits(conn: sqlite3.Connection, deck: sqlite3.Row) -> list[dict]:
    """The cards of a closed round that were not coded alike, in deck order:
    each with what everyone ticked, what all of them ticked, the codes they
    split on, and the consensus and why if it has been settled."""
    if deck["status"] != "closed":
        raise Refused("Reconciling starts when the lead closes the round.")
    by_item = coded(conn, deck["id"])
    settled = recorded(conn, deck["id"])
    why = {r["item_id"]: r["why"] for r in conn.execute(
        "SELECT item_id, why FROM assignment WHERE batch_id = ? AND is_consensus = 1", (deck["id"],)
    )}
    out = []
    for item in repo.batch_items(conn, deck["id"]):
        sets = list(by_item.get(item["id"], {}).values())
        if len({frozenset(s) for s in sets}) < 2:
            continue
        both = set.intersection(*sets)
        out.append({
            "item": item, "by_coder": by_item[item["id"]], "both": both, "split": set.union(*sets) - both,
            "consensus": settled.get(item["id"]), "why": why.get(item["id"], ""),
        })
    return out


def reconcile(conn: sqlite3.Connection, deck: sqlite3.Row, item_id: int, on: set[str], why: str) -> None:
    """Settle one split card: the codes everyone ticked stay, and of the codes
    they split on, those in `on`."""
    card = next((s for s in splits(conn, deck) if s["item"]["id"] == item_id), None)
    if not card:
        raise Refused("That card was coded alike; there is nothing to settle.")
    if not on <= card["split"]:
        raise Refused("Settle only the codes the card was split on.")
    keep = card["both"] | on
    tree = repo.version_tree(conn, deck["version_id"])
    if any(d["mode"] == "single" for d in tree) and (
        repo.draft(conn, deck["track_id"]) or repo.latest_published(conn, deck["track_id"])["n"] > deck["version_n"]
    ) and card["consensus"] is not None:
        # The revision may have dropped the other code: a card must not end with none.
        raise Refused("This card was settled before the codebook was revised, and stays as settled.")
    for d in tree:
        if d["mode"] == "single" and sum(1 for full in keep if full.split("/", 1)[0] == d["key"]) != 1:
            raise Refused(f"Pick the one they agree on for '{d['name']}'.")
    chosen: dict[str, list[str]] = {}
    for full in keep:
        dim, code = full.split("/", 1)
        chosen.setdefault(dim, []).append(code)
    repo.save_consensus(conn, deck, item_id, chosen)
    conn.execute(
        "UPDATE assignment SET why = ? WHERE batch_id = ? AND item_id = ? AND is_consensus = 1",
        (why.strip()[:500], deck["id"], item_id),
    )


# ---------------------------------------------------------------------- revision


def _published_keys(conn: sqlite3.Connection, track_id: int) -> dict[tuple[str, str], sqlite3.Row]:
    base = repo.latest_published(conn, track_id)
    return {(d["key"], c["key"]): c for d in repo.version_tree(conn, base["id"]) for c in d["codes"]} if base else {}


def revision_draft(conn: sqlite3.Connection, track_id: int, k: int, by: str) -> sqlite3.Row:
    """The draft revised after round k: a copy of the latest version, opened
    once the round is closed and every split card is settled."""
    deck = round_deck(conn, track_id, k)
    if not deck or deck["status"] != "closed":
        raise Refused(f"Revising starts when round {k} is closed.")
    if any(s["consensus"] is None for s in splits(conn, deck)):
        raise Refused("Settle every split card first.")
    base = repo.latest_published(conn, track_id)
    if base["n"] > deck["version_n"]:
        raise Refused(f"The revision after round {k} is already published.")
    return repo.draft(conn, track_id) or repo.new_draft(conn, track_id, by)


def _draft_dim(conn: sqlite3.Connection, track_id: int) -> tuple[sqlite3.Row, dict]:
    version = repo.draft(conn, track_id)
    if not version:
        raise Refused("There is no draft to change.")
    return version, repo.version_tree(conn, version["id"])[0]


def add(conn: sqlite3.Connection, track_id: int, label: str, definition: str) -> str:
    """A new code, applied from the next round on."""
    _, dim = _draft_dim(conn, track_id)
    if not label.strip() or not definition.strip():
        raise Refused("A code needs a name and a definition.")
    if any(repo._norm(c["label"]) == repo._norm(label) for c in dim["codes"]):
        raise Refused("There is a code with that name already.")
    taken = {c["key"] for c in dim["codes"]} | {key for _, key in _published_keys(conn, track_id)} | _ever_keys(conn, track_id)
    key = repo._free_key(label, taken)
    repo.save_code(conn, track_id, dim["key"], key, {"label": label.strip()[:80], "definition": definition}, new=True)
    return key


def _ever_keys(conn: sqlite3.Connection, track_id: int) -> set[str]:
    """Every code key the study has used: a new code never takes the key of
    one merged or dropped before, which would make the two one code."""
    return {r["key"] for r in conn.execute(
        "SELECT c.key FROM code c JOIN dimension d ON d.id = c.dimension_id JOIN codebook_version v ON v.id = d.version_id WHERE v.track_id = ?",
        (track_id,),
    )}


def merge(conn: sqlite3.Connection, track_id: int, from_key: str, into_key: str) -> None:
    """Two codes become one: `from_key` goes, and every answer carrying it
    carries `into_key` instead."""
    version, dim = _draft_dim(conn, track_id)
    keys = {c["key"] for c in dim["codes"]}
    if from_key == into_key or from_key not in keys or into_key not in keys:
        raise Refused("Pick two different codes of the draft.")
    repo.delete_code(conn, track_id, dim["key"], from_key)
    # An earlier merge into the code going now goes on into the one it joins.
    conn.execute(
        "UPDATE code_change SET into_key = ? WHERE version_id = ? AND dimension_key = ? AND into_key = ?",
        (into_key, version["id"], dim["key"], from_key),
    )
    if (dim["key"], from_key) in _published_keys(conn, track_id):
        conn.execute(
            "INSERT INTO code_change (version_id, dimension_key, code_key, change, into_key) VALUES (?, ?, ?, 'merged', ?)",
            (version["id"], dim["key"], from_key, into_key),
        )


def drop(conn: sqlite3.Connection, track_id: int, key: str) -> None:
    """A code taken out. It comes off every answer carrying it (agreed())."""
    version, dim = _draft_dim(conn, track_id)
    if key not in {c["key"] for c in dim["codes"]}:
        raise Refused("No such code in the draft.")
    if len(dim["codes"]) < 2:
        raise Refused("The codebook needs at least one code.")
    if dim["mode"] == "single":
        # Counting what was merged into it in this draft: those cards would go with it.
        going = {key} | {r["code_key"] for r in conn.execute(
            "SELECT code_key FROM code_change WHERE version_id = ? AND dimension_key = ? AND into_key = ?", (version["id"], dim["key"], key)
        )}
        if any((dim["key"], k) in codes for codes, _, _ in agreed(conn, track_id)["items"].values() for k in going):
            raise Refused("Cards already carry that one, and each card keeps exactly one. Merge it into another instead.")
    repo.delete_code(conn, track_id, dim["key"], key)
    # A code merged into this one in the same draft goes with it.
    conn.execute(
        "UPDATE code_change SET change = 'dropped', into_key = NULL WHERE version_id = ? AND dimension_key = ? AND into_key = ?",
        (version["id"], dim["key"], key),
    )
    if (dim["key"], key) in _published_keys(conn, track_id):
        conn.execute(
            "INSERT INTO code_change (version_id, dimension_key, code_key, change) VALUES (?, ?, ?, 'dropped')",
            (version["id"], dim["key"], key),
        )


def changes(conn: sqlite3.Connection, track_id: int, version_id: Optional[int] = None) -> list[dict]:
    """What a version changes from the one before it, code by code: added,
    renamed, reworded, merged (into) and dropped. The draft by default."""
    version = (conn.execute("SELECT * FROM codebook_version WHERE id = ?", (version_id,)).fetchone()
               if version_id else repo.draft(conn, track_id))
    if not version:
        return []
    before = conn.execute(
        "SELECT * FROM codebook_version WHERE track_id = ? AND status = 'published' AND n < ? ORDER BY n DESC LIMIT 1",
        (track_id, version["n"]),
    ).fetchone()
    old = {(d["key"], c["key"]): c for d in repo.version_tree(conn, before["id"]) for c in d["codes"]} if before else {}
    new = {(d["key"], c["key"]): c for d in repo.version_tree(conn, version["id"]) for c in d["codes"]}
    out = []
    for key, c in new.items():
        if key not in old:
            out.append({"change": "added", "key": key[1], "label": c["label"]})
            continue
        if c["label"] != old[key]["label"]:
            out.append({"change": "renamed", "key": key[1], "label": c["label"], "was": old[key]["label"]})
        if c["definition"] != old[key]["definition"]:
            out.append({"change": "reworded", "key": key[1], "label": c["label"]})
    for r in conn.execute("SELECT * FROM code_change WHERE version_id = ? ORDER BY id", (version["id"],)):
        was = old.get((r["dimension_key"], r["code_key"]))
        into = new.get((r["dimension_key"], r["into_key"]))
        out.append({
            "change": r["change"], "key": r["code_key"], "label": was["label"] if was else r["code_key"],
            "into": into["label"] if into else r["into_key"],
        })
    return out


def change_note(rows: list[dict]) -> str:
    words = {
        "added": lambda r: f"added {r['label']}",
        "renamed": lambda r: f"renamed {r['was']} to {r['label']}",
        "reworded": lambda r: f"reworded {r['label']}",
        "merged": lambda r: f"merged {r['label']} into {r['into']}",
        "dropped": lambda r: f"dropped {r['label']}",
    }
    return "; ".join(words[r["change"]](r) for r in rows) or "No change."


def publish_revision(conn: sqlite3.Connection, track_id: int, k: int, by: str) -> None:
    """Publish the revision after round k: the next version, and round k done.
    After the last round it is the final codebook."""
    revision_draft(conn, track_id, k, by)
    repo.publish(conn, track_id, change_note(changes(conn, track_id)))
    repo.set_stage_done(conn, track_id, stages.round_number(_study(conn, track_id), k), True, by)


def check_finished(conn: sqlite3.Connection, track_id: int, stage: int) -> None:
    """What set_stage_done asks before the meeting or a round counts as done."""
    study = _study(conn, track_id)
    if stage == 4 and study.suggest:
        if not repo.latest_published(conn, track_id):
            raise Refused("Publish codebook v1 first.")
        return
    if stage == 4:
        batch = meeting(conn, track_id)
        if not batch or batch["status"] != "closed":
            raise Refused("Record every round 1 card at the meeting and publish v1 first.")
        return
    k = stages.round_of(study, stage)
    deck = round_deck(conn, track_id, k)
    if not deck or deck["status"] != "closed":
        raise Refused(f"Close round {k} first.")
    if any(s["consensus"] is None for s in splits(conn, deck)):
        raise Refused("Settle every split card first.")
    if repo.latest_published(conn, track_id)["n"] <= deck["version_n"]:
        raise Refused(f"Publish the revision after round {k} first.")


# ------------------------------------------------------------ the agreed codes


def _carry(conn: sqlite3.Connection, track_id: int):
    """A function taking a set of (dimension, code) coded under version n to
    the codes they are now: through every merge and drop published after n."""
    rows = conn.execute(
        "SELECT v.n, x.dimension_key, x.code_key, x.change, x.into_key FROM code_change x"
        " JOIN codebook_version v ON v.id = x.version_id WHERE v.track_id = ? AND v.status = 'published' ORDER BY v.n, x.id",
        (track_id,),
    ).fetchall()

    def carry(codes: set[tuple[str, str]], n: int) -> set[tuple[str, str]]:
        codes = set(codes)
        for r in rows:
            if r["n"] > n and (r["dimension_key"], r["code_key"]) in codes:
                codes.discard((r["dimension_key"], r["code_key"]))
                if r["change"] == "merged":
                    codes.add((r["dimension_key"], r["into_key"]))
        return codes

    return carry


def agreed(conn: sqlite3.Connection, track_id: int) -> dict:
    """Every answer's agreed codes, as they stand in the latest version.

    {"items": {item id: (set of (dimension, code), source, round)}, "unresolved": [item ids], "uncoded": [item ids]}

    source is "meeting" (round 1), "consensus" (settled at reconcile), "agreed"
    (everyone ticked the same) or "single" (only one person finished it). A
    closed round's split card with no consensus yet is unresolved; a card in
    a round not yet closed is not counted."""
    carry = _carry(conn, track_id)
    out: dict = {"items": {}, "unresolved": [], "uncoded": []}
    kept = {r["id"] for r in conn.execute(
        "SELECT i.id FROM item i JOIN item_state st ON st.item_id = i.id WHERE i.track_id = ? AND st.status = 'cleared'", (track_id,)
    )}
    decks = conn.execute(
        "SELECT b.*, v.n AS version_n FROM batch b JOIN codebook_version v ON v.id = b.version_id"
        " WHERE b.track_id = ? AND b.kind IN ('meeting', 'round') AND b.status = 'closed' ORDER BY b.round_no",
        (track_id,),
    ).fetchall()
    for deck in decks:
        settled = recorded(conn, deck["id"])
        blind = coded(conn, deck["id"]) if deck["kind"] == "round" else {}
        dealt_ids = {r["item_id"] for r in conn.execute("SELECT DISTINCT item_id FROM assignment WHERE batch_id = ?", (deck["id"],))}
        for item_id in sorted(dealt_ids & kept):
            if item_id in settled:
                codes, source = settled[item_id], "meeting" if deck["kind"] == "meeting" else "consensus"
            else:
                sets = list(blind.get(item_id, {}).values())
                if not sets:
                    out["uncoded"].append(item_id)
                    continue
                if len({frozenset(s) for s in sets}) > 1:
                    out["unresolved"].append(item_id)
                    continue
                codes, source = sets[0], "agreed" if len(sets) > 1 else "single"
            pairs = {tuple(c.split("/", 1)) for c in codes}
            out["items"][item_id] = (carry(pairs, deck["version_n"]), source, deck["round_no"])
    return out


def since(conn: sqlite3.Connection, track_id: int) -> dict[tuple[str, str], int]:
    """{(dimension, code): the first round it was applied in}. A code first in
    version n is used from round n + 1 (v1 is round 1's), or from round n where
    v1 was suggested before round 1; one that others were merged into counts
    from the earliest of them."""
    study = _study(conn, track_id)
    early = 1 if study and study.suggest else 0
    first: dict[tuple[str, str], int] = {}
    for r in conn.execute(
        "SELECT d.key AS dim, c.key AS code, MIN(v.n) AS n FROM code c JOIN dimension d ON d.id = c.dimension_id"
        " JOIN codebook_version v ON v.id = d.version_id WHERE v.track_id = ? AND v.status = 'published' GROUP BY d.key, c.key",
        (track_id,),
    ):
        first[(r["dim"], r["code"])] = 1 if r["n"] == 1 else r["n"] + 1 - early
    for r in conn.execute(
        "SELECT x.dimension_key, x.code_key, x.into_key FROM code_change x JOIN codebook_version v ON v.id = x.version_id"
        " WHERE v.track_id = ? AND v.status = 'published' AND x.change = 'merged' ORDER BY v.n, x.id",
        (track_id,),
    ):
        source, target = (r["dimension_key"], r["code_key"]), (r["dimension_key"], r["into_key"])
        if source in first and target in first:
            first[target] = min(first[target], first[source])
    return first


def topic_map(conn: sqlite3.Connection, track_id: int) -> dict:
    """repo.topic_map for the round pathway: every code of the final codebook
    with how many answers carry it, over all the rounds, and from which round
    it was applied."""
    final = repo.latest_published(conn, track_id)
    result = agreed(conn, track_id)
    on: dict[tuple[str, str], list[int]] = {}
    for item_id, (codes, _, _) in result["items"].items():
        for pair in codes:
            on.setdefault(pair, []).append(item_id)
    first = since(conn, track_id)
    in_theme = {(r["dimension_key"], r["code_key"]): r["theme_id"] for r in conn.execute("SELECT * FROM theme_code WHERE track_id = ?", (track_id,))}
    texts = _answers(conn, track_id, {i for ids in on.values() for i in ids[:2]})
    codes = [
        {
            "dimension": d["key"], "dimension_name": d["name"], "part": d["part"], "key": c["key"], "label": c["label"], "definition": c["definition"],
            "n": len(on.get((d["key"], c["key"]), [])), "examples": [texts.get(i, "") for i in on.get((d["key"], c["key"]), [])[:2]],
            "items": on.get((d["key"], c["key"]), []), "theme_id": in_theme.get((d["key"], c["key"])),
            "since": first.get((d["key"], c["key"]), 1),
        }
        for d in (repo.version_tree(conn, final["id"]) if final else []) for c in d["codes"]
    ]
    return {"codes": sorted(codes, key=lambda c: -c["n"]), "total": len(result["items"]),
            **{k: len(result[k]) for k in ("unresolved", "uncoded")}}


# ------------------------------------------------------------- where things are


def step(conn: sqlite3.Connection, track_id: int, k: int) -> str:
    """Where round k is: "code", "reconcile", "revise" or "done"."""
    deck = round_deck(conn, track_id, k)
    if not deck or deck["status"] == "open":
        return "code"
    if any(s["consensus"] is None for s in splits(conn, deck)):
        return "reconcile"
    return "done" if repo.latest_published(conn, track_id)["n"] > deck["version_n"] else "revise"


def overview(conn: sqlite3.Connection, track_id: int) -> dict:
    """The lead's strip: one entry per round, and the codebook's versions."""
    study = _study(conn, track_id)
    people = repo.roster(conn, track_id, active_only=True)
    marks = repo.stage_marks(conn, track_id)
    versions = [v for v in repo.versions(conn, track_id)][::-1]
    out = []
    if not study.suggest:
        one = round_items(conn, track_id, 1)
        batch = meeting(conn, track_id)
        read = [len({i["id"] for i in one} & repo.seen_ids(conn, track_id, p["id"])) for p in people]
        out.append({
            "k": 1, "size": len(one), "state": "done" if 4 in marks else "here",
            "read": all(n >= len(one) for n in read) if people else False,
            "recorded": len(recorded(conn, batch["id"])) if batch else 0, "meeting": batch,
            "step": "read" if 1 not in marks else "meeting",
        })
    # Where a round is drawn as it is dealt, one not dealt yet has no cards:
    # what it would get is its share of the pool as the pool stands.
    undealt = [k for k in range(stages.first_round(study), study.rounds + 1) if not round_deck(conn, track_id, k)]
    shares = dict(zip(undealt, sizes(len(pool(conn, track_id)), len(undealt)))) if study.suggest and undealt else {}
    for k in range(stages.first_round(study), study.rounds + 1):
        deck = round_deck(conn, track_id, k)
        n = stages.round_number(study, k)
        entry = {
            "k": k, "size": shares.get(k, len(round_items(conn, track_id, k))), "deck": deck, "n": n,
            "under": k - stages.first_round(study) + 1,  # the version it is coded under, if each round revises once
        }
        if deck:
            entry["coders"] = repo.batch_coders(conn, deck["id"])
            entry["size"] = len(repo.batch_items(conn, deck["id"]))
        if deck and deck["status"] == "closed":
            by_item = coded(conn, deck["id"])
            cards = splits(conn, deck)
            entry.update(
                alike=sum(1 for codes in by_item.values() if len({frozenset(s) for s in codes.values()}) == 1 and len(codes) > 1),
                coded_by_all=len(by_item), splits=len(cards), settled=sum(1 for s in cards if s["consensus"] is not None),
                gave=next((v for v in versions if v["n"] == deck["version_n"] + 1), None),
            )
        entry["step"] = step(conn, track_id, k)
        entry["state"] = "done" if n in marks else "here" if repo.is_open(conn, track_id, n) else "ahead"
        out.append(entry)
    return {"rounds": out, "versions": versions, "agreed": len(agreed(conn, track_id)["items"]),
            "total": sum(r["size"] for r in out), "latest": repo.latest_published(conn, track_id), "draft": repo.draft(conn, track_id)}
