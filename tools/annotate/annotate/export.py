"""Tidy CSVs for analysis outside the tool, zipped.

This is the one place the student keys (hash, homework, project) leave the
database, which is why only a lead can download it. People appear as their
coder code; no file contains an email address.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import zipfile

from annotate import repo, studies

ITEM_KEYS = "i.token, s.hash, s.homework, s.project"
ITEM_JOIN = "JOIN item i ON i.id = {on} JOIN source s ON s.id = i.source_id JOIN track t ON t.id = i.track_id"

QUERIES = {
    # coding_only = 1: a card nobody read in the first stage, only coded.
    "items.csv": f"""
        SELECT {ITEM_KEYS}, s.submission_id, i.raw_path IS NOT NULL AS has_diagram,
               (SELECT COALESCE(SUM(n_words), 0) FROM item_text x WHERE x.item_id = i.id AND x.hidden = 0) AS reflection_words,
               st.status, st.legible, st.off_task, st.pii_visible, st.low_content, st.rotation,
               st.crop_w IS NOT NULL AS cropped, st.note, i.coding_only
        FROM item_state st {ITEM_JOIN.format(on="st.item_id")}
        WHERE t.dataset_id = :dataset ORDER BY s.hash, s.homework
    """,
    # Every written part of every item, including the ones no page shows.
    "texts.csv": f"""
        SELECT {ITEM_KEYS}, x.part, x.hidden, x.text
        FROM item_text x {ITEM_JOIN.format(on="x.item_id")}
        WHERE t.dataset_id = :dataset ORDER BY s.hash, s.homework, x.ord, x.part
    """,
    # One row per code applied, from closed batches only: coding in an open
    # batch is blind, to leads as well. Consensus rows carry coder = CONSENSUS.
    "codes.csv": f"""
        SELECT {ITEM_KEYS}, CASE WHEN a.is_consensus = 1 THEN 'CONSENSUS' ELSE r.coder_code END AS coder,
               v.n AS codebook_version, d.part, d.key AS dimension, d.mode, c.key AS code,
               b.id AS batch_id, b.kind AS batch_kind, b.round_no
        FROM annotation an
        JOIN assignment a ON a.id = an.assignment_id
        JOIN code c ON c.id = an.code_id
        JOIN dimension d ON d.id = c.dimension_id
        JOIN batch b ON b.id = a.batch_id
        JOIN codebook_version v ON v.id = b.version_id
        LEFT JOIN roster r ON r.id = a.roster_id
        {ITEM_JOIN.format(on="a.item_id")}
        WHERE t.dataset_id = :dataset AND b.status = 'closed'
        ORDER BY b.id, i.token, coder, d.key, c.key
    """,
    # Who coded what. A done assignment with no codes.csv rows for a
    # multi-label dimension was coded "none apply" on that dimension.
    "assignments.csv": f"""
        SELECT {ITEM_KEYS}, CASE WHEN a.is_consensus = 1 THEN 'CONSENSUS' ELSE r.coder_code END AS coder,
               b.id AS batch_id, b.kind AS batch_kind, b.round_no, b.status AS batch_status, a.done_at
        FROM assignment a
        JOIN batch b ON b.id = a.batch_id
        LEFT JOIN roster r ON r.id = a.roster_id
        {ITEM_JOIN.format(on="a.item_id")}
        WHERE t.dataset_id = :dataset ORDER BY b.id, i.token, coder
    """,
    "memos.csv": """
        SELECT m.kind, r.coder_code AS coder, i.token, s.hash, s.homework, s.project,
               m.batch_id, m.code_key, m.part, m.body, m.created_at
        FROM memo m
        JOIN track t ON t.id = m.track_id
        JOIN roster r ON r.id = m.roster_id
        LEFT JOIN item i ON i.id = m.item_id
        LEFT JOIN source s ON s.id = i.source_id
        WHERE t.dataset_id = :dataset
          -- A jot on a card of a round still being coded is blind, to leads as well.
          AND NOT (m.kind = 'jotting' AND EXISTS (
              SELECT 1 FROM assignment a JOIN batch b ON b.id = a.batch_id
              WHERE a.item_id = m.item_id AND b.kind = 'round' AND b.status = 'open'))
          -- Where everything is read before any round (Study.suggest), so is a
          -- jot on any card whose round is not closed yet, dealt or not: the
          -- lead codes too, and would otherwise read the others' jots here.
          AND NOT (:all_read = 1 AND m.kind = 'jotting' AND m.item_id IS NOT NULL AND NOT EXISTS (
              SELECT 1 FROM assignment a JOIN batch b ON b.id = a.batch_id
              WHERE a.item_id = m.item_id AND b.kind = 'round' AND b.status = 'closed'))
        ORDER BY m.id
    """,
    # The cards and passages each person marked with Quote. Private in the
    # tool; the lead's export carries them, by coder code.
    "quotes.csv": f"""
        SELECT {ITEM_KEYS}, r.coder_code AS coder, q.passage, q.created_at
        FROM quote q
        JOIN roster r ON r.id = q.roster_id
        {ITEM_JOIN.format(on="q.item_id")}
        WHERE t.dataset_id = :dataset ORDER BY q.id
    """,
    # Every wording of every research question, oldest first. memos.csv has
    # each as first asked; the row with current = 1 is how it stands now.
    "questions.csv": """
        SELECT question, coder, body, set_aside, current, at FROM (
            SELECT m.id AS question, 0 AS step, r.coder_code AS coder, m.body, 0 AS set_aside,
                   NOT EXISTS (SELECT 1 FROM question_edit x WHERE x.memo_id = m.id) AS current,
                   m.created_at AS at, m.track_id
            FROM memo m JOIN roster r ON r.id = m.roster_id
            WHERE m.kind = 'rq'
            UNION ALL
            SELECT e.memo_id, e.id, r.coder_code, e.body, e.aside,
                   e.id = (SELECT MAX(x.id) FROM question_edit x WHERE x.memo_id = e.memo_id),
                   e.at, m.track_id
            FROM question_edit e JOIN memo m ON m.id = e.memo_id JOIN roster r ON r.id = e.roster_id
        ) q
        JOIN track t ON t.id = q.track_id
        WHERE t.dataset_id = :dataset ORDER BY question, step
    """,
    # Each person's own codes from open coding and what the merge made of
    # them. Held back, like codes.csv, until open coding is closed.
    "personal_codes.csv": """
        SELECT r.coder_code AS coder, p.id AS code_id, p.part, p.name, p.definition, p.origin,
               (SELECT COUNT(*) FROM pcode_use u WHERE u.pcode_id = p.id) AS cards,
               CASE WHEN p.dropped = 1 THEN 'dropped' ELSE COALESCE(m.name, '') END AS became
        FROM pcode p
        JOIN roster r ON r.id = p.roster_id
        JOIN track t ON t.id = p.track_id
        LEFT JOIN mcode m ON m.id = p.mcode_id
        WHERE t.dataset_id = :dataset AND p.status = 'own'
          AND p.track_id IN (SELECT track_id FROM batch WHERE kind = 'starter' AND status = 'closed')
        ORDER BY p.id
    """,
    "personal_code_cards.csv": f"""
        SELECT {ITEM_KEYS}, r.coder_code AS coder, p.id AS code_id
        FROM pcode_use u
        JOIN pcode p ON p.id = u.pcode_id
        JOIN roster r ON r.id = p.roster_id
        {ITEM_JOIN.format(on="u.item_id")}
        WHERE t.dataset_id = :dataset
          AND p.track_id IN (SELECT track_id FROM batch WHERE kind = 'starter' AND status = 'closed')
        ORDER BY p.id, i.token
    """,
    "agreement.csv": """
        SELECT b.id AS batch_id, b.round_no, b.title, v.n AS codebook_version,
               g.dimension_key AS dimension, g.code_key AS code, g.n_items, g.n_coders,
               g.pct, g.kappa, g.alpha, g.ac1, g.computed_at
        FROM agreement g
        JOIN batch b ON b.id = g.batch_id
        JOIN track t ON t.id = b.track_id
        LEFT JOIN codebook_version v ON v.id = b.version_id
        WHERE t.dataset_id = :dataset ORDER BY b.id, g.id
    """,
    # The team's themes, one row per code in each. A theme with no codes has one row.
    "themes.csv": """
        SELECT th.name AS theme, th.statement, tc.dimension_key AS dimension, tc.code_key AS code
        FROM theme th
        JOIN track t ON t.id = th.track_id
        LEFT JOIN theme_code tc ON tc.theme_id = th.id
        WHERE t.dataset_id = :dataset ORDER BY th.ord, th.id, tc.dimension_key, tc.code_key
    """,
    "codebook.csv": """
        SELECT v.n AS version, v.status, v.published_at, v.note,
               d.part, d.key AS dimension, d.name AS dimension_name, d.mode,
               c.key AS code, c.label, c.definition, c.include, c.exclude, c.example
        FROM code c
        JOIN dimension d ON d.id = c.dimension_id
        JOIN codebook_version v ON v.id = d.version_id
        JOIN track t ON t.id = v.track_id
        WHERE t.dataset_id = :dataset ORDER BY v.n, d.ord, c.ord
    """,
}


FINAL = "final_codes.csv"
FILES = [*QUERIES, FINAL]
# A study on the round pathway (Study.rounds) has two more.
ROUNDS, HISTORY = "rounds.csv", "code_history.csv"


def files(conn: sqlite3.Connection, dataset_id: int) -> list[str]:
    kind = conn.execute("SELECT kind FROM dataset WHERE id = ?", (dataset_id,)).fetchone()["kind"]
    return [*FILES, ROUNDS, HISTORY] if studies.get(kind).rounds else FILES


def table(conn: sqlite3.Connection, name: str, dataset_id: int) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    if name == FINAL:
        header, rows = final_codes(conn, dataset_id)
    elif name == ROUNDS:
        header, rows = round_codes(conn, dataset_id)
    elif name == HISTORY:
        header, rows = code_history(conn, dataset_id)
    else:
        kind = conn.execute("SELECT kind FROM dataset WHERE id = ?", (dataset_id,)).fetchone()["kind"]
        cursor = conn.execute(QUERIES[name], {"dataset": dataset_id, "all_read": int(bool(studies.get(kind).suggest))})
        header, rows = [column[0] for column in cursor.description], cursor
    writer.writerow(header)
    writer.writerows([_inert(cell) for cell in row] for row in rows)
    return out.getvalue()


def final_codes(conn: sqlite3.Connection, dataset_id: int) -> tuple[list[str], list[tuple]]:
    """What each item was finally coded as: one row per code on it, or one row
    with no code where nothing applied. `source` says how it was settled
    (see repo.final_codes). Held back until the final pass is closed."""
    header = ["token", "hash", "homework", "project", "codebook_version", "dimension", "code", "source"]
    rows = []
    for track in conn.execute("SELECT id FROM track WHERE dataset_id = ?", (dataset_id,)):
        if _rounds(conn, track["id"]):
            # The round pathway has no final pass: an answer's codes are its
            # agreed ones, carried to the latest version. Held back until the
            # final codebook is published.
            from annotate import rounds

            if not repo.is_open(conn, track["id"], 7):
                continue
            version = repo.latest_published(conn, track["id"])["n"]
            items = _item_keys(conn, track["id"])
            for item_id, (codes, source, _) in rounds.agreed(conn, track["id"])["items"].items():
                for dimension, code in sorted(codes) or [("", "")]:
                    rows.append((*items[item_id], version, dimension, code, source))
            continue
        deck = repo.production(conn, track["id"])
        if not deck or deck["status"] != "closed":
            continue
        version = conn.execute("SELECT n FROM codebook_version WHERE id = ?", (deck["version_id"],)).fetchone()["n"]
        keys = {c["id"]: (d["key"], c["key"]) for d in repo.version_tree(conn, deck["version_id"]) for c in d["codes"]}
        items = {r["id"]: tuple(r)[1:] for r in conn.execute(
            f"SELECT i.id, {ITEM_KEYS} FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ?", (track["id"],)
        )}
        for item_id, (codes, source) in repo.final_codes(conn, track["id"])["items"].items():
            for dimension, code in sorted(keys[c] for c in codes) or [("", "")]:
                rows.append((*items[item_id], version, dimension, code, source))
    return header, sorted(rows)


def _rounds(conn: sqlite3.Connection, track_id: int) -> bool:
    study = repo.study_of(conn, track_id)
    return bool(study and study.rounds)


def _item_keys(conn: sqlite3.Connection, track_id: int) -> dict[int, tuple]:
    return {r["id"]: tuple(r)[1:] for r in conn.execute(
        f"SELECT i.id, {ITEM_KEYS} FROM item i JOIN source s ON s.id = i.source_id WHERE i.track_id = ?", (track_id,)
    )}


def round_codes(conn: sqlite3.Connection, dataset_id: int) -> tuple[list[str], list[tuple]]:
    """One row per answer of a settled round: its round, the codebook version
    it was coded under, its agreed codes as they stand now and how they were
    settled, each person's blind codes (rounds 2 on, as ticked), the why
    given at reconcile, and everyone's jots. `hash` is the participant code,
    the join key to the survey. Codes are "code" keys joined by ";"; blind
    codes are "coder: code;code" joined by " | "."""
    from annotate import rounds

    header = ["token", "hash", "homework", "project", "round", "coded_under", "agreed_codes", "source", "blind_codes", "why", "jots"]
    rows = []
    for track in conn.execute("SELECT id FROM track WHERE dataset_id = ?", (dataset_id,)):
        if not _rounds(conn, track["id"]):
            continue
        tid = track["id"]
        items = _item_keys(conn, tid)
        result = rounds.agreed(conn, tid)["items"]
        decks = {b["round_no"]: b for b in conn.execute(
            "SELECT b.*, v.n AS version_n FROM batch b JOIN codebook_version v ON v.id = b.version_id"
            " WHERE b.track_id = ? AND b.kind IN ('meeting', 'round') AND b.status = 'closed'",
            (tid,),
        )}
        for item_id, (codes, source, k) in result.items():
            deck = decks[k]
            blind = rounds.coded(conn, deck["id"]).get(item_id, {}) if deck["kind"] == "round" else {}
            why = conn.execute(
                "SELECT why FROM assignment WHERE batch_id = ? AND item_id = ? AND is_consensus = 1", (deck["id"], item_id)
            ).fetchone()
            rows.append((
                *items[item_id], k, deck["version_n"], ";".join(sorted(c for _, c in codes)), source,
                " | ".join(f"{who}: " + ";".join(sorted(c.split("/", 1)[1] for c in ticked)) for who, ticked in sorted(blind.items())),
                why["why"] if why else "",
                " | ".join(f"{who}: {text}" for who, text in rounds.jots_on(conn, tid, item_id)),
            ))
    return header, sorted(rows, key=lambda r: (r[4], r[1] or "", r[0]))


def code_history(conn: sqlite3.Connection, dataset_id: int) -> tuple[list[str], list[tuple]]:
    """Every published version's changes, code by code: added, renamed,
    reworded, merged (into) and dropped. Version 1 lists its codes as added."""
    from annotate import rounds

    header = ["version", "published_at", "change", "code", "label", "was", "into"]
    rows = []
    for track in conn.execute("SELECT id FROM track WHERE dataset_id = ?", (dataset_id,)):
        if not _rounds(conn, track["id"]):
            continue
        for v in conn.execute(
            "SELECT * FROM codebook_version WHERE track_id = ? AND status = 'published' ORDER BY n", (track["id"],)
        ).fetchall():
            for x in rounds.changes(conn, track["id"], v["id"]):
                rows.append((v["n"], v["published_at"], x["change"], x["key"], x["label"], x.get("was", ""), x.get("into", "")))
    return header, rows


def _inert(cell):
    """Coders write some of these cells. A spreadsheet would run one that
    starts like a formula, so it gets a leading apostrophe."""
    if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + cell
    return cell


def bundle(conn: sqlite3.Connection, dataset_id: int) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in files(conn, dataset_id):
            archive.writestr(name, table(conn, name, dataset_id))
    return out.getvalue()
