"""Made-up readers and papers for looking at the tool on a developer's machine.

    READING_DATA_DIR=./data python -m reading.seed [--reset]

Three readers who joined at different times, six weeks of reading, must-reads,
tags and a recommendation or two, so every page has something on it. Every
person here is invented, on a reserved example domain, and every paper is
invented too, under the 10.5555 DOI prefix that is set aside for examples:
nothing real belongs anywhere near this file.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta

from reading import config, db, repo, weeks
from reading.auth import User

STUDENT1 = "student1@example.edu"
STUDENT2 = "student2@example.edu"
STUDENT3 = "student3@example.edu"

TOPICS = [
    "Novices Debugging with Print Statements", "Help-Seeking in Large Programming Courses", "Parsons Problems at Scale",
    "Misconceptions about Reference Semantics", "Office Hours Queues and Who Waits", "Worked Examples for Recursion",
    "Reading Compiler Errors Aloud", "Pair Programming in the First Year", "Autograder Feedback and Persistence",
    "Tracing Tables on Paper", "Students Explaining Code to Peers", "Planning Before Typing",
    "Metacognitive Prompts in Labs", "Test-First Habits of Beginners", "Self-Explanation and Loops",
    "Syntax Errors Over a Semester", "Program Decomposition Sketches", "Belonging in Introductory Computing",
    "Subgoal Labels in Video Lectures", "Rubber-Duck Debugging Revisited", "Code Reading Before Code Writing",
    "Peer Instruction for Data Structures", "Mental Models of the Call Stack", "Late Days and Deadline Behaviour",
]
VENUES = ["Synthetic Symposium on Computing Education", "Invented Conference on Learning to Program", "Made-Up Journal of CS Education"]

# Papers logged per week, oldest week first, ending with this week.
PLAN = {
    STUDENT2: (3, [3, 4, 3, 5, 3, 2]),  # (goal, a count per week)
    STUDENT1: (2, [2, 2, 0, 2, 3, 1]),  # one missed week: the monthly freeze, or a broken streak
    STUDENT3: (1, [1, 0, 0]),           # joined later
}


def _paper(n: int) -> dict:
    return {
        "title": f"{TOPICS[n]}: A Synthetic Study",
        "authors": f"A. Placeholder, B. Example, C. Sample{n}",
        "year": str(2019 + n % 6),
        "venue": VENUES[n % len(VENUES)],
        "doi": f"10.5555/reading.{n + 1:04d}",
        "url": f"https://doi.org/10.5555/reading.{n + 1:04d}",
    }


def _reflection(who: str, n: int) -> dict:
    topic = TOPICS[n].lower()
    return {
        "note": "Seeded entry." if n % 3 else f"Worth it for anyone working on {topic}.",
        "r_claim": f"({who}, seeded) The paper claims that {topic} can be studied in an ordinary course, and backs it with a made-up "
                   f"semester of observations and a small interview set that never existed outside this seed script.",
        "r_critique": "The sample is one invented course at one invented university, the measures are self-reported, and there is "
                      "no comparison group, so the size of the effect is anyone's guess.",
        "r_use": f"It suggests a cheap pilot for my own work: log what students do around {topic} for two weeks before designing anything.",
        "genai": "used" if n % 4 == 3 else "none",
        "genai_note": "Asked for a summary first." if n % 4 == 3 else "",
    }


def run() -> None:
    db.init()
    clock = weeks.now  # the entries are written into the past by moving the clock
    real_now = clock()
    this = weeks.week_of(real_now)
    try:
        with db.db() as conn:
            if conn.execute("SELECT 1 FROM member").fetchone():
                print("Already seeded. Run with --reset to start over.")
                return
            ids: dict[str, int] = {}
            read: dict[str, int] = {STUDENT2: 0, STUDENT1: 0, STUDENT3: 5}  # where each starts in the list
            longest = max(len(counts) for _, counts in PLAN.values())
            for back in range(longest - 1, -1, -1):
                week = weeks.shift(this, -back)
                monday = datetime.fromisoformat(week + "T09:00:00").replace(tzinfo=weeks.EASTERN)
                # In order through the week: student2 reads first, so the
                # others can read what student2 pointed them at.
                for day, email in enumerate(PLAN):
                    goal, counts = PLAN[email]
                    if back >= len(counts):
                        continue
                    user = User(email, "")
                    if email not in ids:
                        weeks.now = lambda at=monday: at
                        ids[email] = repo.join(conn, user, {"goal": str(goal)})
                    user.member = repo.member(conn, ids[email])
                    for k in range(counts[len(counts) - 1 - back]):
                        at = monday + timedelta(days=day, hours=3 * k)
                        # This week's are all in the past, however early in the week it is.
                        weeks.now = lambda at=min(at, real_now - timedelta(minutes=30 - 5 * day - k)): at
                        n = read[email]
                        read[email] += 1
                        form = {**_paper(n), **_reflection(email.split("@")[0], n)}
                        if email == STUDENT2 and n % 3 == 0:
                            form["must_read"] = "1"
                        if email == STUDENT2 and n % 4 == 1 and STUDENT1 in ids:
                            form["tag"] = [str(ids[STUDENT1])]
                        repo.log(conn, user, form)
            # Something waiting on student3's front page.
            last = conn.execute("SELECT id FROM entry WHERE member_id = ? ORDER BY id DESC LIMIT 1", (ids[STUDENT2],)).fetchone()
            conn.execute("INSERT INTO tag (entry_id, tagged_member_id, created_at) VALUES (?, ?, ?)", (last["id"], ids[STUDENT3], weeks.stamp()))
    finally:
        weeks.now = clock
    print(f"Seeded {config.db_path()}. Sign in as pi@example.edu, student1@example.edu, student2@example.edu or student3@example.edu.")


if __name__ == "__main__":
    if "--reset" in sys.argv[1:]:
        for name in ("reading.db", "reading.db-wal", "reading.db-shm"):
            (config.data_dir() / name).unlink(missing_ok=True)
    run()
