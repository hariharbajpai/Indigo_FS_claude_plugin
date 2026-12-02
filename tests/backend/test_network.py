"""The task network: results flow along `needs`, departments ask each other, one agent for small requests, not_found."""
import sqlite3
import unittest

from test_checker import KbBase
from test_loop import Base

from backend.fsa import loop as loopmod
from backend.fsa.db import Database
from backend.fsa.loop import AGENT_TYPES
from backend.fsa.store import Conflict, Invalid


class NetworkTests(Base):
    """Engine first, then Crew builds on Engine's result."""

    def setUp(self):
        super().setUp()
        self.w.submit_work_request("Engine aur crew dono check karo")
        [c] = self.run_one("chief")
        self.chief = c["activation_id"]

    def plan(self, tasks):
        r = self.o.tool_submit_brief(self.chief, "WR-1", "Plan", ["g"], tasks)
        self.o.activation_done(self.chief, "")
        self.clear_checker()
        return r

    def chain(self):
        self.plan([{"title": "Engine defects", "dept": "engine-maintenance"},
                   {"title": "Crew actions", "dept": "crew-training", "needs": ["1"]}])

    def heads(self):
        return {a["description"].split(" (")[0]: a for a in self.o.next_work().get("activations", [])}

    def test_results_flow_to_the_task_that_needs_them(self):
        self.chain()
        self.assertEqual(self.s.get_task("TK-2")["needs"], ["TK-1"])
        h = self.heads()
        self.assertEqual(list(h), ["Asha Verma"])  # Crew waits for Engine
        asha = h["Asha Verma"]["activation_id"]
        self.o.tool_update_task(asha, "TK-1", "in_progress", "go")
        self.o.tool_update_task(asha, "TK-1", "done", "Three blade defects on engine 2 [Engine Manual §1.1]")
        self.o.activation_done(asha, "")
        h = self.heads()
        self.assertEqual(list(h), ["Kabir Singh"])
        self.assertIn("Input for TK-2 from TK-1", h["Kabir Singh"]["prompt"])
        self.assertIn("Three blade defects on engine 2", h["Kabir Singh"]["prompt"])
        kabir = h["Kabir Singh"]["activation_id"]
        self.o.tool_update_task(kabir, "TK-2", "done", "Briefing needed")
        self.o.activation_done(kabir, "")
        [c] = self.run_one("chief")  # the last results come back to the Chief, who merges them
        self.assertIn("compare the departments' results", c["prompt"])
        self.assertEqual(len([m for m in self.s.list_messages(kind="assign")]), 2)  # each task started once

    def test_a_waiting_task_cannot_be_started_or_seen_early(self):
        self.chain()
        kabir = self.s.get_agent(self.kabir["id"])
        self.o.activation_done(self.heads()["Asha Verma"]["activation_id"], "")
        self.s.add_message("chief", kabir["id"], "Question?", work_request_id="WR-1")
        act = self.heads()["Kabir Singh"]
        self.assertNotIn("TK-2 [", act["prompt"])
        for call in (lambda: self.o.tool_update_task(act["activation_id"], "TK-2", "in_progress", "x"),
                     lambda: self.o.tool_hire(act["activation_id"], "Ravi", "Analyst", "help", "TK-2")):
            with self.assertRaises(Conflict) as e:
                call()
            self.assertIn("waits for TK-1", str(e.exception))

    def test_a_department_block_holds_the_next_task_but_the_chiefs_stop_releases_it(self):
        self.chain()
        asha = self.heads()["Asha Verma"]["activation_id"]
        self.o.tool_update_task(asha, "TK-1", "blocked", "need data")
        self.o.activation_done(asha, "")
        [c] = self.run_one("chief")  # the Chief is woken; Crew still waits
        self.o.tool_submit_brief(c["activation_id"], "WR-1", "Plan 2", change_note="No engine data", block_task_ids=[])
        self.o.activation_done(c["activation_id"], "")
        self.assertEqual(self.heads(), {})
        self.s.set_task_status("TK-1", "in_progress", "data came")
        self.s.set_task_status("TK-1", "blocked", "Dropped", author="chief")
        act = self.heads()["Kabir Singh"]
        self.assertIn("NOT AVAILABLE, stopped (Dropped)", act["prompt"])

    def test_bad_needs_are_refused(self):
        for needs in (["2"], ["1"], ["TK-99"], ["0"], ["x"]):  # later, itself, unknown: never a circle
            with self.assertRaises(Invalid):
                self.o.tool_submit_brief(self.chief, "WR-1", "Plan", [], [
                    {"title": "A", "dept": "engine-maintenance", "needs": needs}])
        self.assertEqual(self.s.list_tasks(), [])

    def test_departments_talk_directly_with_a_cap(self):
        self.plan([{"title": "Engine", "dept": "engine-maintenance"}, {"title": "Crew", "dept": "crew-training"}])
        h = self.heads()
        asha, kabir = h["Asha Verma"]["activation_id"], h["Kabir Singh"]["activation_id"]
        for _ in range(loopmod.PEER_CAP // 2):
            self.o.tool_send_message(asha, "crew-training", "How many crew are affected?", "TK-1")
            self.o.tool_send_message(kabir, "engine-maintenance", "Four [Crew Manual §1.1]", "TK-2")
        with self.assertRaises(Conflict):
            self.o.tool_send_message(asha, "crew-training", "And again?", "TK-1")
        self.o.tool_send_message(asha, "chief", "Still open: crew count")  # the Chief can always be reached

    def test_an_answer_that_never_comes_does_not_stall_the_request(self):
        self.plan([{"title": "Engine", "dept": "engine-maintenance"}, {"title": "Crew", "dept": "crew-training"}])
        h = self.heads()
        asha, kabir = h["Asha Verma"]["activation_id"], h["Kabir Singh"]["activation_id"]
        self.o.tool_update_task(asha, "TK-1", "in_progress", "asked Crew")
        self.o.tool_send_message(asha, "crew-training", "How many?", "TK-1")
        self.o.activation_done(asha, "")
        self.o.tool_update_task(kabir, "TK-2", "done", "ok")
        self.o.activation_done(kabir, "")
        self.o.activation_done(self.heads()["Kabir Singh"]["activation_id"], "ignored the question")
        act = self.heads()["Asha Verma"]
        self.assertIn("no answer is on its way", act["prompt"])
        self.o.activation_done(act["activation_id"], "")
        self.assertEqual(self.o.next_work()["status"], "finished")  # woken once, never in a loop

    def test_an_older_database_gets_the_needs_column(self):
        path = self.tmp.name + "/old.db"
        Database(path).close()
        c = sqlite3.connect(path)
        c.execute("ALTER TABLE tasks DROP COLUMN needs")
        c.execute("INSERT INTO tasks(title,dept,created_at,updated_at) VALUES('T','d','x','x')")
        c.commit()
        c.close()
        db = Database(path)
        self.addCleanup(db.close)
        self.assertEqual(db.one("SELECT needs FROM tasks")["needs"], "[]")


class SearchTests(KbBase):
    def setUp(self):
        super().setUp()
        self.act = self.s.list_activations()[0]["id"]

    def head(self):
        self.clear_checker()
        h = next(a for a in self.o.next_work()["activations"] if "Kabir" in a["description"])
        return h["activation_id"]

    def test_found_and_not_found(self):
        h = self.head()
        r = self.o.tool_search(h, "recurrent training ka record kab review hota hai")  # Hinglish filler does not count
        self.assertIn("Recurrent training", r["results"][0]["section"])
        self.assertNotIn("not_found", r)
        r = self.o.tool_search(h, "volcanic ash training procedure")  # one word of four matches: not about it
        self.assertIn("web search", r["not_found"])
        self.assertNotIn("elsewhere", r)

    def test_another_departments_manual_is_pointed_out(self):
        r = self.o.tool_search(self.head(), "borescope inspections hot section")
        self.assertEqual(r["elsewhere"][0]["dept"], "engine-maintenance")

    def test_quick_look_for_a_small_request(self):
        self.o.activation_done(self.act, "")
        self.w.submit_work_request("Borescope inspection interval kya hai?")
        c = next(a for a in self.o.next_work()["activations"] if a["agent"] == AGENT_TYPES["chief"])
        self.assertIn("Quick look in the manuals", c["prompt"])
        self.assertIn("400 flight hours", c["prompt"])  # the answer is there before any search
        self.assertIn("one agent, you alone", c["prompt"])

    def test_quick_look_says_so_when_nothing_matches(self):
        self.w.submit_work_request("Volcanic ash contingency kya hai?")
        c = next(a for a in self.o.next_work()["activations"] if a["agent"] == AGENT_TYPES["chief"])
        self.assertIn("nothing clearly matches", c["prompt"])

    def test_no_coverage_sends_the_department_to_the_web(self):
        self.clear_checker()
        h = next(a for a in self.o.next_work()["activations"] if "Kabir" in a["description"])
        self.assertIn("go straight to Web search", h["prompt"])

    def test_long_document_lists_are_cut(self):
        self.kb.list_docs = lambda d: [f"doc-{i}" for i in range(40)]
        self.assertTrue(self.o._docs("x").endswith("doc-11 and 28 more"))


if __name__ == "__main__":
    unittest.main()
