"""The work loop (backend/fsa/loop.py): who wakes, parallel runs, permissions, budget, agent tools."""
import os
import tempfile
import unittest

from helpers import HAS_PDFTOTEXT, pdf

from backend.fsa import loop as loopmod
from backend.fsa.kb_bridge import KbBridge
from backend.fsa.loop import AGENT_TYPES, Office
from backend.fsa.store import Conflict, Invalid, Store
from backend.fsa.workflow import Workflow


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store(os.path.join(self.tmp.name, "fsa.db"))
        self.addCleanup(self.s.close)
        self.kb = KbBridge(os.path.join(self.tmp.name, "kb"))
        self.w = Workflow(self.s, agent_mode=True)
        self.o = Office(self.s, self.w, self.kb)
        self.eng, self.asha = self.s.create_department("Engine Maintenance", "Asha Verma")
        self.crew, self.kabir = self.s.create_department("Crew Training", "Kabir Singh")

    def run_one(self, expect_agent):
        nw = self.o.next_work()
        self.assertEqual(nw["status"], "work", nw)
        agents = [a["agent"] for a in nw["activations"]]
        self.assertIn(AGENT_TYPES[expect_agent], agents)
        return nw["activations"]

    def clear_checker(self):
        """Run the File Checker for every task waiting for a pack (these tests ingest no manuals: coverage none)."""
        nw = self.o.next_work()
        self.assertEqual(nw["status"], "work", nw)
        [ck] = [a for a in nw["activations"] if a["agent"] == AGENT_TYPES["checker"]]
        waiting = [t["id"] for t in self.s.tasks_awaiting_pack()]
        self.o.tool_submit_source_pack(ck["activation_id"], [
            {"task_id": t, "coverage": "none", "issues": ["no manuals loaded in this test"]} for t in waiting])
        self.o.activation_done(ck["activation_id"], "packs done")

    def brief(self, aid, wid="WR-1"):
        return self.o.tool_submit_brief(aid, wid, "Plan", ["g"], [
            {"title": "Engine backlog", "dept": "engine-maintenance", "acceptance": "list"},
            {"title": "Crew records", "dept": "crew-training", "acceptance": "list"}])


class WakeTests(Base):
    def test_no_run_before_work_and_welcome_notes_do_not_wake(self):
        nw = self.o.next_work()
        self.assertEqual(nw["status"], "no_run")
        self.assertIn("/flight-safety-agents:work", nw["message"])

    def test_no_run_without_departments(self):
        s = Store(os.path.join(self.tmp.name, "empty.db"))
        self.addCleanup(s.close)
        o = Office(s, Workflow(s, agent_mode=True), self.kb)
        self.assertIn("add-dept", o.next_work()["message"])

    def test_chief_then_heads_in_parallel_then_review(self):
        self.w.submit_work_request("Engine aur crew dono check karo")
        [chief] = self.run_one("chief")
        self.assertIn("## New messages (1)", chief["prompt"])
        self.assertIn(chief["activation_id"], chief["prompt"])
        self.assertEqual(self.o.next_work()["status"], "busy")  # nobody else has work yet
        r = self.brief(chief["activation_id"])
        self.assertEqual([t["id"] for t in r["tasks_created"]], ["TK-1", "TK-2"])
        self.o.activation_done(chief["activation_id"], "briefed")
        nw = self.o.next_work()  # the File Checker comes first: the departments wait for their source packs
        self.assertEqual([a["agent"] for a in nw["activations"]], [AGENT_TYPES["checker"]])
        self.assertIn("TK-1", nw["activations"][0]["prompt"])
        self.assertIn("TK-2", nw["activations"][0]["prompt"])
        self.assertEqual(self.s.list_messages(kind="assign"), [])
        ck = nw["activations"][0]
        self.o.tool_submit_source_pack(ck["activation_id"], [
            {"task_id": t, "coverage": "none", "issues": ["no manuals loaded in this test"]} for t in ("TK-1", "TK-2")])
        self.o.activation_done(ck["activation_id"], "packs done")
        nw = self.o.next_work()
        self.assertEqual(sorted(a["agent"] for a in nw["activations"]), [AGENT_TYPES["head"]] * 2)
        acts = {a["prompt"].split("(agent id \"")[1].split('"')[0]: a for a in nw["activations"]}
        h1, h2 = acts[self.asha["id"]], acts[self.kabir["id"]]
        self.assertIn("TK-1", h1["prompt"])
        self.assertNotIn("TK-2 [", h1["prompt"])  # a Head sees its own department's tasks
        self.o.tool_update_task(h1["activation_id"], "TK-1", "done", "3 items")
        self.o.tool_update_task(h2["activation_id"], "TK-2", "in_progress", "start")
        self.o.tool_update_task(h2["activation_id"], "TK-2", "done", "ok")
        for a in (h1, h2):
            self.o.activation_done(a["activation_id"], "ok")
        [c] = self.run_one("chief")
        self.assertIn("review", c["prompt"])
        self.o.tool_report(c["activation_id"], "WR-1", "All done.")
        self.o.activation_done(c["activation_id"], "reported")
        fin = self.o.next_work()
        self.assertEqual(fin["status"], "finished")
        self.assertTrue(any("All done." in m for m in fin["ownerMessages"]))
        self.assertEqual(self.o.next_work()["ownerMessages"], [])  # each Owner message is reported once
        self.assertEqual(self.s.get_work_request("WR-1")["status"], "Done")

    def test_small_request_answered_without_brief(self):
        self.w.submit_work_request("Engine manual me borescope interval kya hai?")
        [c] = self.run_one("chief")
        self.assertIn("1a. Small", c["prompt"])
        self.o.tool_report(c["activation_id"], "WR-1", "Every 500 hours (Engine Manual rev 3, §4.2, p.12).")
        self.o.activation_done(c["activation_id"], "answered")
        self.assertIsNone(self.s.get_brief("WR-1"))
        self.assertEqual(self.s.get_work_request("WR-1")["status"], "Done")  # one Chief run, no checker or Heads
        fin = self.o.next_work()
        self.assertEqual(fin["status"], "finished")
        self.assertEqual(fin["message"], "All work requests are done.")
        # a big request: an early report does not close it, its tasks do
        self.w.submit_work_request("Engine aur crew dono check karo")
        [c] = self.run_one("chief")
        self.brief(c["activation_id"], "WR-2")
        self.o.tool_report(c["activation_id"], "WR-2", "Started.")
        self.assertEqual(self.s.get_work_request("WR-2")["status"], "Briefed")

    def test_status_messages_do_not_wake_the_chief_but_blocked_does(self):
        self.w.submit_work_request("x")
        [c] = self.run_one("chief")
        self.brief(c["activation_id"])
        self.o.activation_done(c["activation_id"], "")
        self.clear_checker()
        heads = self.o.next_work()["activations"]
        h = next(a for a in heads if "Asha" in a["description"])
        self.o.tool_update_task(h["activation_id"], "TK-1", "in_progress", "go")
        for a in heads:
            self.o.activation_done(a["activation_id"], "")
        self.assertEqual(self.o.next_work()["status"], "finished")  # in_progress woke no one
        h = self.s.get_agent(self.asha["id"])
        self.w.update_task("TK-1", "blocked", "need data", author=h["id"])
        [c2] = self.run_one("chief")
        self.assertIn("blocked", c2["prompt"])

    def test_parallel_cap(self):
        for i in range(6):
            self.s.create_department(f"Dept {i}", f"Head {i}")
        self.w.submit_work_request("everything")
        [c] = self.run_one("chief")
        tasks = [{"title": f"t{d['id']}", "dept": d["id"]} for d in self.s.list_departments()]
        self.o.tool_submit_brief(c["activation_id"], "WR-1", "all", [], tasks)
        self.o.activation_done(c["activation_id"], "")
        self.clear_checker()
        nw = self.o.next_work()
        self.assertEqual(len(nw["activations"]), loopmod.MAX_PARALLEL)
        self.assertEqual(self.o.next_work()["status"], "busy")
        for a in nw["activations"]:
            self.o.activation_done(a["activation_id"], "")
        self.assertEqual(len(self.o.next_work()["activations"]), 8 - loopmod.MAX_PARALLEL)

    def test_reset_running_hands_messages_back(self):
        self.w.submit_work_request("x")
        [c] = self.run_one("chief")
        self.assertEqual(self.o.next_work()["status"], "busy")
        nw = self.o.next_work(reset_running=True)
        self.assertEqual(nw["status"], "work")
        self.assertIn("## New messages (1)", nw["activations"][0]["prompt"])
        self.assertEqual(self.s.get_activation(c["activation_id"])["status"], "cancelled")
        with self.assertRaises(Conflict):
            self.o.tool_send_message(c["activation_id"], "owner", "late")

    def test_budget_pauses_and_owner_message_resumes(self):
        old = loopmod.BUDGET
        loopmod.BUDGET = 2
        self.addCleanup(setattr, loopmod, "BUDGET", old)
        self.w.submit_work_request("x")
        [c] = self.run_one("chief")  # run 1
        self.o.tool_send_message(c["activation_id"], self.asha["id"], "ping")
        self.o.activation_done(c["activation_id"], "")
        [h] = self.run_one("head")  # run 2: the budget is used up
        self.o.tool_send_message(h["activation_id"], "chief", "pong")
        self.o.activation_done(h["activation_id"], "")
        fin = self.o.next_work()  # the Chief has a message, but the team pauses
        self.assertEqual(fin["status"], "finished")
        self.assertEqual(fin["waitingFor"], "owner")
        self.assertTrue(any("paused" in m for m in fin["ownerMessages"]))
        self.w.send_instruction("chief", "continue", "WR-1")
        self.assertEqual(self.o.next_work()["status"], "work")


class PermissionTests(Base):
    def setUp(self):
        super().setUp()
        self.w.submit_work_request("x")
        [c] = self.run_one("chief")
        self.chief = c["activation_id"]
        self.brief(self.chief)
        self.o.activation_done(self.chief, "")
        self.clear_checker()
        acts = self.o.next_work()["activations"]
        self.h_eng = next(a for a in acts if "Asha" in a["description"])["activation_id"]
        self.h_crew = next(a for a in acts if "Kabir" in a["description"])["activation_id"]

    def test_role_limits(self):
        with self.assertRaises(Conflict):
            self.o.tool_submit_brief(self.h_eng, "WR-1", "x")
        with self.assertRaises(Conflict):
            self.o.tool_update_task(self.h_eng, "TK-2", "done", "not mine")
        with self.assertRaises(Conflict):
            self.o.tool_hire(self.h_eng, "R", "analyst", "why", "TK-2")
        with self.assertRaises(Invalid):
            self.o.tool_update_task(self.h_eng, "TK-1", "finished", "bad status")
        with self.assertRaises(Invalid):
            self.o.tool_send_message(self.h_eng, self.asha["id"], "me")
        with self.assertRaises(Invalid):
            self.o.tool_send_message(self.h_eng, "nobody", "x")
        with self.assertRaises(Conflict):
            self.o.tool_send_message("act-unknown", "owner", "x")

    def test_hire_assign_and_specialist(self):
        r = self.o.tool_hire(self.h_eng, "Ravi", "Reliability analyst", "backlog", "TK-1")
        self.assertEqual(r["assigned"], "TK-1")
        self.o.activation_done(self.h_eng, "")
        self.o.activation_done(self.h_crew, "")
        [sp] = self.o.next_work()["activations"]
        self.assertEqual(sp["agent"], AGENT_TYPES["hired"])
        self.assertIn("Assigned TK-1", sp["prompt"])
        with self.assertRaises(Conflict):
            self.o.tool_update_task(sp["activation_id"], "TK-2", "done", "not assigned")
        with self.assertRaises(Conflict):
            self.o.tool_hire(sp["activation_id"], "X", "y", "z")
        self.o.tool_update_task(sp["activation_id"], "TK-1", "done", "3 overdue")
        self.assertEqual(self.s.get_task("TK-1")["status"], "done")

    def test_chief_replan_blocks_and_adds(self):
        self.o.activation_done(self.h_eng, "")
        self.o.activation_done(self.h_crew, "")
        self.w.send_instruction("chief", "Crew training chhodo, sirf engine")
        [c] = self.run_one("chief")
        r = self.o.tool_submit_brief(c["activation_id"], "WR-1", "Engine only", change_note="Owner: engine only",
                                     block_task_ids=["TK-2"])
        self.assertEqual((r["brief_version"], r["blocked"]), (2, ["TK-2"]))
        self.assertEqual(self.s.get_task("TK-2")["status"], "blocked")
        with self.assertRaises(Invalid):
            self.o.tool_submit_brief(c["activation_id"], "WR-1", "x", tasks=[{"title": "t", "dept": "nope"}])
        with self.assertRaises(Invalid):
            self.o.tool_submit_brief(c["activation_id"], "WR-1", "x", block_task_ids=["TK-99"])

    def test_no_department_fits_asks_owner(self):
        wr = self.w.submit_work_request("Bird strike wildlife review")
        self.o.activation_done(self.h_eng, "")
        self.o.activation_done(self.h_crew, "")
        [c] = self.run_one("chief")
        r = self.o.tool_submit_brief(c["activation_id"], wr["id"], "No wildlife department",
                                     question="Which department should handle wildlife? Send its PDFs and Head name.")
        self.assertEqual(r["tasks_created"], [])
        self.assertTrue(self.s.get_brief(wr["id"])["needs_department"])
        self.o.activation_done(c["activation_id"], "")
        fin = self.o.next_work()
        self.assertEqual(fin["waitingFor"], "owner")


@unittest.skipUnless(HAS_PDFTOTEXT, "kb.py needs pdftotext (or pypdf/PyMuPDF)")
class KnowledgeToolTests(Base):
    def test_search_read_and_save(self):
        self.kb.ingest("engine-maintenance", [("engine.pdf", pdf("e"))])
        self.w.submit_work_request("x")
        [c] = self.run_one("chief")
        self.assertIn("engine", c["prompt"])  # the Chief sees each department's documents
        hits = self.o.tool_search(c["activation_id"], "hazard identification")["results"]
        self.assertTrue(hits and hits[0]["dept"] == "engine-maintenance")
        sec = self.o.tool_read(c["activation_id"], hits[0]["file"])
        self.assertIn("Hazard", sec["text"])
        with self.assertRaises(Invalid):
            self.o.tool_read(c["activation_id"], "/etc/passwd")
        self.brief(c["activation_id"])
        p = self.o.tool_save_output(c["activation_id"], "WR-1", "plan", "# Plan")["path"]
        self.assertTrue(p.endswith(os.path.join("_outputs", "WR-1", "WR-1-plan.md")))
        self.o.activation_done(c["activation_id"], "")
        self.clear_checker()
        h = next(a for a in self.o.next_work()["activations"] if "Kabir" in a["description"])
        self.assertEqual(self.o.tool_search(h["activation_id"], "hazard identification")["results"], [])
        with self.assertRaises(Conflict):
            self.o.tool_save_output(h["activation_id"], "TK-1", "x", "not my task")
        out = self.o.tool_save_output(h["activation_id"], "TK-2", "Crew records", "# Result\nok")["path"]
        self.assertTrue(os.path.isfile(out))
        self.assertIn("TK-2-Crew-records.md", out)


if __name__ == "__main__":
    unittest.main()


class DeliverableTests(Base):
    """Owner asks for a PPT -> Chief lists it -> teams write content -> Chief builds the file -> report with path."""

    DECK = {"slides": [{"title": "Engine findings", "bullets": ["Backlog of 3 items"]},
                       {"title": "Crew findings", "table": {"columns": ["Item", "Status"], "rows": [["Records", "OK"]]}}]}

    def test_ppt_flow(self):
        self.w.submit_work_request("Engine aur crew hazard review ki PPT bana do safety board ke liye")
        [c] = self.run_one("chief")
        self.assertIn("suggest a file: PPT (pptx)", c["prompt"])
        r = self.o.tool_submit_brief(c["activation_id"], "WR-1", "Hazard review deck", ["Board-ready slides"], [
            {"title": "Engine slide content", "dept": "engine-maintenance"},
            {"title": "Crew slide content", "dept": "crew-training"}],
            deliverables=[{"format": "ppt", "title": "Hazard Review for the Safety Board"}])
        self.assertEqual(r["deliverables"], [{"format": "pptx", "title": "Hazard Review for the Safety Board"}])
        self.o.activation_done(c["activation_id"], "")
        self.clear_checker()
        heads = self.o.next_work()["activations"]
        for h in heads:
            self.assertIn('Deliverables: PPT "Hazard Review for the Safety Board" (not built yet)', h["prompt"])
            tid = "TK-1" if "Asha" in h["description"] else "TK-2"
            self.o.tool_update_task(h["activation_id"], tid, "done", "content ready")
            self.o.activation_done(h["activation_id"], "")
        [c2] = self.run_one("chief")
        self.assertIn("build it with build_file", c2["prompt"])
        with self.assertRaises(Invalid) as e:
            self.o.tool_report(c2["activation_id"], "WR-1", "Done.")
        self.assertIn("PPT", str(e.exception))
        f = self.o.tool_build_file(c2["activation_id"], "WR-1", "pptx", "Hazard Review for the Safety Board",
                                   self.DECK, ["Engine manual §3, p.4"])
        self.assertTrue(f["path"].endswith(os.path.join("_outputs", "WR-1", "Hazard-Review-for-the-Safety-Board.pptx")))
        self.assertTrue(os.path.isfile(f["path"]))
        self.assertEqual(f["slides"], 4)
        rep = self.o.tool_report(c2["activation_id"], "WR-1", "Deck ready.")
        self.assertEqual(rep["files"], [f["path"]])
        body = self.s.list_messages(kind="report")[-1]["body"]
        self.assertIn("Files:\n- Hazard Review for the Safety Board (PPT): " + f["path"], body)
        self.o.activation_done(c2["activation_id"], "")
        fin = self.o.next_work()
        self.assertTrue(any(f["path"] in m for m in fin["ownerMessages"]))
        detail = self.w.request_detail("WR-1")
        self.assertEqual([x["format"] for x in detail["files"]], ["pptx"])
        # the brief keeps its deliverables on a re-plan that does not mention them
        self.w.send_instruction("chief", "Ek Word summary bhi chahiye")
        [c3] = self.run_one("chief")
        r = self.o.tool_submit_brief(c3["activation_id"], "WR-1", "Deck plus summary", change_note="Add Word summary",
                                     deliverables=[{"format": "pptx", "title": "Hazard Review for the Safety Board"},
                                                   {"format": "docx", "title": "Summary"}])
        self.assertEqual(len(r["deliverables"]), 2)
        with self.assertRaises(Invalid):
            self.o.tool_report(c3["activation_id"], "WR-1", "x")
        self.o.tool_report(c3["activation_id"], "WR-1", "Deck only.", missing_reason="Owner cancelled the summary")
        self.assertIn("Not delivered: Owner cancelled", self.s.list_messages(kind="report")[-1]["body"])

    def test_heads_and_specialists_build_for_their_own_tasks(self):
        self.w.submit_work_request("Findings ka Excel do")
        [c] = self.run_one("chief")
        self.brief(c["activation_id"])
        self.o.activation_done(c["activation_id"], "")
        self.clear_checker()
        acts = self.o.next_work()["activations"]
        h = next(a for a in acts if "Asha" in a["description"])["activation_id"]
        sheet = {"sheets": [{"name": "Findings", "columns": ["ID", "Finding"], "rows": [["F-1", "Backlog"]]}]}
        f = self.o.tool_build_file(h, "TK-1", "excel", "Engine findings", sheet)
        self.assertTrue(f["path"].endswith("TK-1-Engine-findings.xlsx"))
        with self.assertRaises(Conflict):
            self.o.tool_build_file(h, "TK-2", "xlsx", "Not mine", sheet)
        with self.assertRaises(Conflict):
            self.o.tool_build_file(h, "WR-1", "xlsx", "Request level", sheet)
        with self.assertRaises(Invalid):
            self.o.tool_build_file(h, "TK-1", "csv", "x", sheet)
        with self.assertRaises(Invalid):
            self.w.submit_brief("WR-1", "x", deliverables=[{"format": "pdf"}])
        self.assertEqual(len(self.s.list_files("WR-1")), 1)
        again = self.o.tool_build_file(h, "TK-1", "xlsx", "Engine findings", sheet)  # rebuilding replaces it
        self.assertEqual(again["file_id"], f["file_id"])
        self.assertEqual(len(self.s.list_files("WR-1")), 1)

    def test_wanted_formats(self):
        self.assertEqual(loopmod.wanted_formats("SRB ke liye slides aur ek Excel sheet"), ["pptx", "xlsx"])
        self.assertEqual(loopmod.wanted_formats("Word document chahiye"), ["docx"])
        self.assertEqual(loopmod.wanted_formats("hazard log check karo"), [])


class RenameTests(Base):
    def test_rename_chief_reaches_prompts_status_and_history(self):
        from backend.fsa.services import rename
        self.w.submit_work_request("x")
        r = rename(self.s, "chief", "Arjun Mehta")
        self.assertEqual((r["kind"], r["old"], r["new"]), ("agent", "Dhruv Rebbapragada", "Arjun Mehta"))
        [c] = self.run_one("chief")
        self.assertTrue(c["prompt"].startswith("You are Arjun Mehta, Chief of Flight Safety"))
        self.assertIn("Arjun Mehta (Chief of Flight Safety)", c["description"])
        self.assertIn("renamed Dhruv Rebbapragada to Arjun Mehta", c["prompt"])  # the note reaches him
        self.brief(c["activation_id"])
        self.o.activation_done(c["activation_id"], "")
        h = self.o.next_work()["activations"][0]
        self.assertIn("- Arjun Mehta, Chief of Flight Safety", h["prompt"])
        self.assertNotIn("Dhruv", h["prompt"])
        self.assertTrue(all(m["sender_name"] != "Dhruv Rebbapragada" for m in self.s.list_messages()))

    def test_find_by_name_part_id_and_department(self):
        from backend.fsa.services import rename
        self.assertEqual(rename(self.s, "asha", "Asha Rao")["new"], "Asha Rao")  # unique part of a name
        self.assertEqual(rename(self.s, self.kabir["id"], "Kabir S.")["old"], "Kabir Singh")
        d = rename(self.s, "Crew Training", "Cabin & Crew Training")
        self.assertEqual((d["kind"], d["id"]), ("department", "crew-training"))  # id and KB folder stay
        self.assertEqual(self.s.get_agent(self.kabir["id"])["role"], "Vertical Head, Cabin & Crew Training")
        self.assertEqual(rename(self.s, "Chief of Flight Safety", "Dhruv R.")["new"], "Dhruv R.")
        with self.assertRaises(Invalid) as e:
            rename(self.s, "nobody", "X")
        self.assertIn("Current names", str(e.exception))
        self.s.create_department("Ops", "Asha Kumar")
        with self.assertRaises(Invalid) as e:
            rename(self.s, "Asha", "Y")
        self.assertIn("matches several", str(e.exception))

    def test_rules(self):
        with self.assertRaises(Conflict):
            self.s.rename_agent(self.asha["id"], "kabir singh")  # taken (case-insensitive)
        for bad in ("", "   ", "Owner", "x" * 81):
            with self.assertRaises(Invalid):
                self.s.rename_agent(self.asha["id"], bad)
        with self.assertRaises(Conflict):
            self.s.rename_department("engine-maintenance", "crew training")
        self.assertEqual(self.s.rename_agent(self.asha["id"], "  Asha   Verma  ")["name"], "Asha Verma")  # no-op
        self.s.retire_department("crew-training")
        with self.assertRaises(Conflict):
            self.s.rename_agent(self.kabir["id"], "New")
        events = [e["type"] for e in self.s.list_events()]
        self.assertNotIn("agent.renamed", events)
        self.s.rename_agent("chief", "Arjun")
        self.assertIn("agent.renamed", [e["type"] for e in self.s.list_events()])


class WebAndImageTests(Base):
    def test_web_sources_are_listed_in_the_owner_report(self):
        self.w.submit_work_request("ICAO ka unstable approach definition kya hai?")
        [c] = self.run_one("chief")
        self.assertIn("Web search:", c["prompt"])
        aid = c["activation_id"]
        for bad in ("", "icao.int/page", "javascript:alert(1)", "https://x y"):
            with self.assertRaises(Invalid):
                self.o.tool_record_web_source(aid, "WR-1", bad, "ICAO page")
        with self.assertRaises(Invalid):
            self.o.tool_record_web_source(aid, "WR-1", "https://www.icao.int/a", "  ")
        url = "https://www.icao.int/safety/a"
        self.o.tool_record_web_source(aid, "WR-1", url, "ICAO stabilised approach", "the definition")
        self.o.tool_record_web_source(aid, "WR-1", url, "ICAO stabilised approach", "again")  # one entry per page
        self.o.tool_report(aid, "WR-1", "Not in the manuals; ICAO says ... [Web: ICAO stabilised approach, " + url + "]")
        [rep] = self.s.list_messages(kind="report")
        self.assertIn("Web search was used", rep["body"])
        self.assertEqual(rep["body"].count(url), 2)  # the agent's citation plus the one listed line
        self.assertIn("used for: the definition", rep["body"])

    def test_heads_record_for_their_own_tasks_and_the_checker_cannot(self):
        self.w.submit_work_request("Engine aur crew dono check karo")
        [c] = self.run_one("chief")
        self.brief(c["activation_id"])
        self.o.activation_done(c["activation_id"], "briefed")
        nw = self.o.next_work()
        [ck] = nw["activations"]
        self.assertNotIn("Web search:", ck["prompt"])
        with self.assertRaises(Conflict):
            self.o.tool_record_web_source(ck["activation_id"], "TK-1", "https://faa.gov/a", "FAA")
        self.o.tool_submit_source_pack(ck["activation_id"], [
            {"task_id": t, "coverage": "none", "issues": ["no manuals"]} for t in ("TK-1", "TK-2")])
        self.o.activation_done(ck["activation_id"], "packs done")
        acts = {a["prompt"].split("(agent id \"")[1].split('"')[0]: a for a in self.o.next_work()["activations"]}
        h1 = acts[self.asha["id"]]["activation_id"]
        with self.assertRaises(Conflict):
            self.o.tool_record_web_source(h1, "TK-2", "https://faa.gov/a", "FAA")  # another department's task
        with self.assertRaises(Conflict):
            self.o.tool_record_web_source(h1, "WR-1", "https://faa.gov/a", "FAA")  # only the Chief uses the WR id
        self.o.tool_record_web_source(h1, "TK-1", "https://faa.gov/a", "FAA AC 120-71")
        [src] = self.s.list_web_sources("WR-1")
        self.assertEqual((src["task_id"], src["agent_name"]), ("TK-1", "Asha Verma"))

    def test_owner_images_reach_every_prompt(self):
        from backend.fsa.mcp_server import Company
        png = os.path.join(self.tmp.name, "bird strike photo.png")
        with open(png, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nfake")
        txt = os.path.join(self.tmp.name, "notes.txt")
        open(txt, "w").write("x")
        co = Company(kb_root=os.path.join(self.tmp.name, "kb2"), db_path=os.path.join(self.tmp.name, "co.db"))
        co.office.store.create_department("Engine Maintenance", "Asha Verma")
        for bad in ([txt], [png, os.path.join(self.tmp.name, "missing.png")]):
            with self.assertRaises(Invalid):
                co.submit_work("Is photo ko dekho", images=bad)
        self.assertEqual(co.office.store.list_work_requests(), [])  # nothing created, nothing copied
        self.assertFalse(os.path.exists(os.path.join(co.kb.root, "_inputs")))
        wr = co.submit_work("Is photo ko dekho", images=[png])["work_request"]
        [copy] = os.listdir(os.path.join(co.kb.root, "_inputs"))
        self.assertTrue(copy.endswith("-bird-strike-photo.png"))
        path = os.path.join(co.kb.root, "_inputs", copy)
        self.assertIn(path, wr["text"])
        [c] = co.office.next_work()["activations"]
        self.assertIn(path, c["prompt"])
        self.assertIn("Read tool", c["prompt"])
        co.owner_instruction("Yeh bhi dekho", images=[png])  # same picture: same copy, no duplicate
        self.assertEqual(len(os.listdir(os.path.join(co.kb.root, "_inputs"))), 1)
        co.office.store.close()
