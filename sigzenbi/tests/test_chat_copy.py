"""The readable copy of a user's own chats, kept on THIS site (owner 2026-12-11): Central stores
only the hidden copy ([name], [figure], no rows); the customer's own server puts the user's real
words and figures back when they reopen a chat."""
import json
import unittest

import frappe

from sigzenbi.API import chat_copy as CC

USER = "zz.copy.user@example.com"
OTHER = "zz.copy.other@example.com"


def _plan(title):
	return {"type": "dashboard_plan", "turn_id": "t1", "title": title, "version": 1,
	        "panels": [{"title": "Total Overdue Receivable"}]}


class TestRestorePure(unittest.TestCase):
	"""No database: the merge of Central's hidden events with the site's readable copy."""

	def copies(self):
		return {"t1": {"question": "Build a receivables dashboard",
		               "events": [dict(_plan("Receivables Dashboard"), build={"x": 1})]}}

	def test_typed_question_comes_back(self):
		ev = [{"type": "user", "turn_id": "t1", "text": "Build a [name] dashboard"}]
		self.assertEqual(CC.restore_events(ev, self.copies())[0]["text"], "Build a receivables dashboard")

	def test_hidden_words_in_an_answer_come_back(self):
		ev = [{"type": "user", "turn_id": "t1", "text": "Build a [name] dashboard"},
		      dict(_plan("[name] Dashboard"), panels=[{"title": "Total Overdue [name]"}]),
		      {"type": "cost", "turn_id": "t1", "credits": 5}]
		out = CC.restore_events(ev, self.copies())
		self.assertEqual(out[1]["title"], "Receivables Dashboard")
		self.assertEqual(out[1]["panels"][0]["title"], "Total Overdue Receivable")
		self.assertEqual(out[2], {"type": "cost", "turn_id": "t1", "credits": 5})

	def test_central_controls_win(self):
		# Central took an old plan's buttons away: the copy must not bring them back
		ev = [dict(_plan("[name] Dashboard"))]
		self.assertNotIn("build", CC.restore_events(ev, self.copies())[0])

	def test_dropped_figures_come_back(self):
		ev = [{"type": "query_preview", "turn_id": "t2", "rows_dropped": True, "rows": [], "columns": [],
		       "matched": "Matched: Sales by [name]"}]
		copies = {"t2": {"question": "q", "events": [{"type": "query_preview", "rows_dropped": False,
		                                              "rows": [["Products", 8.82]], "columns": ["item_group", "value"],
		                                              "matched": "Matched: Sales by item group"}]}}
		out = CC.restore_events(ev, copies)[0]
		self.assertFalse(out["rows_dropped"])
		self.assertEqual(out["rows"], [["Products", 8.82]])
		self.assertEqual(out["columns"], ["item_group", "value"])
		self.assertEqual(out["matched"], "Matched: Sales by item group")

	def test_no_copy_or_other_shape_leaves_central_as_is(self):
		ev = [{"type": "user", "turn_id": "t9", "text": "a [name]"},
		      {"type": "query_preview", "turn_id": "t1", "matched": "[name]"}]   # copy has a plan here
		self.assertEqual(CC.restore_events(json.loads(json.dumps(ev)), self.copies()), ev)

	def test_title_restored_only_when_hidden(self):
		self.assertEqual(CC.restore_title("Build a [name] dashboard", "Build a receivables dashboard"),
		                 "Build a receivables dashboard")
		self.assertEqual(CC.restore_title("Renamed by me", "Build a receivables dashboard"), "Renamed by me")
		self.assertEqual(CC.restore_title("Build a [name] dashboard", None), "Build a [name] dashboard")


class TestStoredCopy(unittest.TestCase):
	"""On the site's database, per user."""

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("SigzenBI Chat Copy", {"chat_user": ("in", [USER, OTHER])})

	tearDown = setUp

	def test_question_then_answer_then_restore(self):
		CC.save_question(USER, "c1", "t1", "Build a receivables dashboard")
		CC.save_answer(USER, "c1", "t1", [_plan("Receivables Dashboard")])
		got = CC.restore_chat(USER, {"chat_id": "c1", "title": "Build a [name] dashboard", "events": [
			{"type": "user", "turn_id": "t1", "text": "Build a [name] dashboard"}, _plan("[name] Dashboard")]})
		self.assertEqual(got["title"], "Build a receivables dashboard")
		self.assertEqual(got["events"][0]["text"], "Build a receivables dashboard")
		self.assertEqual(got["events"][1]["title"], "Receivables Dashboard")

	def test_other_users_copy_is_never_used(self):
		CC.save_question(OTHER, "c1", "t1", "Secret words")
		got = CC.restore_chat(USER, {"chat_id": "c1", "title": "[name]", "events": [
			{"type": "user", "turn_id": "t1", "text": "[name]"}]})
		self.assertEqual(got["events"][0]["text"], "[name]")

	def test_list_titles(self):
		CC.save_question(USER, "c1", "t1", "Build a receivables dashboard")
		got = CC.restore_list(USER, {"chats": [{"chat_id": "c1", "title": "Build a [name] dashboard"},
		                                        {"chat_id": "c2", "title": "Other [name]"}]})
		self.assertEqual([c["title"] for c in got["chats"]], ["Build a receivables dashboard", "Other [name]"])

	def test_forget_chat(self):
		CC.save_question(USER, "c1", "t1", "x")
		CC.forget_chat(USER, "c1")
		self.assertFalse(frappe.db.exists("SigzenBI Chat Copy", {"chat_user": USER}))

	def test_old_copies_deleted_after_90_days(self):
		CC.save_question(USER, "c1", "t1", "x")
		frappe.db.set_value("SigzenBI Chat Copy", {"turn_id": "t1"}, "creation", "2020-01-01 00:00:00",
		                    update_modified=False)
		from sigzenbi.sigzenbi.doctype.sigzenbi_chat_copy.sigzenbi_chat_copy import SigzenBIChatCopy
		SigzenBIChatCopy.clear_old_logs(days=90)
		self.assertFalse(frappe.db.exists("SigzenBI Chat Copy", {"turn_id": "t1"}))

	def test_failed_save_never_breaks_the_chat(self):
		# a copy is a convenience: a broken payload must not raise into the user's chat
		CC.save_answer(USER, "c1", "t1", object())
