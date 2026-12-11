"""A change of the hidden "Use shared gateway library" switch is written to the Error Log (owner
2026-12-11), however it was changed: the form, the API or a server command."""
import unittest

import frappe

from sigzenbi.API.gateway import shared_library as SL

DT, FIELD = "SigzenBI Subscription Settings", "use_shared_gateway_library"


class TestSwitchLog(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.was = frappe.db.get_single_value(DT, FIELD)
		frappe.cache().delete_value(SL.LAST_SEEN_KEY)
		frappe.db.delete("Error Log", {"method": ("like", f"{SL.SWITCH_LOG_TITLE}%")})

	def tearDown(self):
		frappe.db.set_single_value(DT, FIELD, self.was)
		frappe.cache().delete_value(SL.LAST_SEEN_KEY)
		frappe.db.delete("Error Log", {"method": ("like", f"{SL.SWITCH_LOG_TITLE}%")})

	def logs(self):
		return frappe.get_all("Error Log", filters={"method": ("like", f"{SL.SWITCH_LOG_TITLE}%")}, pluck="method")

	def test_change_by_command_is_logged_once(self):
		frappe.db.set_single_value(DT, FIELD, 1)
		SL.enabled()
		self.assertEqual(self.logs(), [])            # first sight of ON: nothing to say
		frappe.db.set_single_value(DT, FIELD, 0)     # what a server command does
		SL.enabled()
		SL.enabled()
		self.assertEqual(len(self.logs()), 1)
		self.assertIn("OFF", self.logs()[0])
		frappe.db.set_single_value(DT, FIELD, 1)
		SL.enabled()
		self.assertEqual(len(self.logs()), 2)

	def test_off_at_first_sight_is_logged(self):
		frappe.db.set_single_value(DT, FIELD, 0)
		SL.enabled()
		self.assertEqual(len(self.logs()), 1)
