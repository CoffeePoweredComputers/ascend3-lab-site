"""python3 -m unittest discover reading-bot/tests  (no Discord, no network)"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import messages  # noqa: E402

PAPER = {"id": 1, "title": "A [made-up] study", "authors": "Doe", "year": 2024, "venue": "X", "doi": "10.5555/1", "url": "https://doi.org/10.5555/1"}
LINK = "https://ascend3.cs.vt.edu/tools/reading/entry/7"


def event(discord_id="111", note=""):
    return {"id": 9, "type": "member.tagged", "data": {
        "entry_id": 7, "by": {"id": 1, "name": "student1", "discord_id": None},
        "tagged": {"id": 2, "name": "student2", "discord_id": discord_id},
        "paper": PAPER, "note": note, "link": LINK}}


class Tagged(unittest.TestCase):
    def test_mentions_the_tagged_person_and_links_the_paper(self):
        text = messages.tagged(event())
        self.assertIn("<@111>", text)
        self.assertIn("(<https://doi.org/10.5555/1>)", text)
        self.assertIn(LINK, text)
        self.assertNotIn("[made-up]", text)  # brackets would break the link

    def test_unlinked_person_is_named_and_told_how_to_link(self):
        text = messages.tagged(event(discord_id=None))
        self.assertIn("**student2**", text)
        self.assertIn("Settings", text)

    def test_paper_without_url_links_the_entry(self):
        e = event()
        e["data"]["paper"] = {**PAPER, "url": None}
        self.assertIn(f"(<{LINK}>)", messages.tagged(e))

    def test_long_note_stays_under_the_limit(self):
        self.assertLess(len(messages.tagged(event(note="x" * 5000))), 2000)


class Queries(unittest.TestCase):
    def row(self, i, rank):
        return {"rank": rank, "member": {"id": i, "name": f"student{i}", "discord_id": None}, "points": 40, "papers": 2,
                "goal": 2, "goal_met": True, "streak_weeks": 3, "weeks_met": 5, "feet": 1200, "peak": None}

    def test_board_fits_with_many_people(self):
        answer = {"period": "week", "week": "2026-12-07", "lab_papers": 9, "lab_feet": 9000, "lab_peak": {"name": "Mount Rogers", "feet": 5729},
                  "rows": [self.row(i, i) for i in range(200)], "unranked": [self.row(999, None)]}
        text = messages.board(answer)
        self.assertLess(len(text), 2000)
        self.assertIn("more", text)

    def test_find_member_by_discord_id(self):
        people = [{"id": 1, "discord_id": None}, {"id": 2, "discord_id": "222"}]
        self.assertEqual(messages.find_member(people, 222)["id"], 2)
        self.assertIsNone(messages.find_member(people, 333))

    def test_stats_and_empty_lists(self):
        m = {"name": "student1", "feet": 1200, "peak": None, "next_peak": {"name": "Hill", "feet": 1500}, "goal": 2,
             "papers_this_week": 1, "goal_met": False, "streak_weeks": 0, "weeks_met": 0, "points": 120, "freeze_available": True, "tagged": []}
        self.assertIn("300 ft to go", messages.stats(m))
        self.assertIn("Nothing waiting", messages.waiting(m))
        self.assertIn("No must-reads", messages.mustreads({"mustreads": []}))


if __name__ == "__main__":
    unittest.main()
