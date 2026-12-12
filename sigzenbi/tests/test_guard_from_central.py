"""Central sets the customer's data guard (owner 2026-12-11): a poll answer carrying "guard" writes the
hidden switch, once per change, with one Error Log line naming Sigzen Central."""
import frappe
from frappe.tests.utils import FrappeTestCase

from sigzenbi.API.gateway import shared_library as SL

DT, F = "SigzenBI Subscription Settings", "use_shared_gateway_library"


class TestGuardFromCentral(FrappeTestCase):
	def setUp(self):
		frappe.db.set_single_value(DT, F, 1)
		frappe.cache().set_value(SL.LAST_SEEN_KEY, "ON")

	def tearDown(self):
		frappe.db.set_single_value(DT, F, 1)
		frappe.cache().delete_value(SL.LAST_SEEN_KEY)

	def _logs(self):
		return frappe.db.count("Error Log", {"method": ["like", f"{SL.SWITCH_LOG_TITLE}%Central%"]})

	def test_central_turns_guard_off_and_on(self):
		before = self._logs()
		SL.apply_from_central(0)
		self.assertFalse(SL.enabled())
		SL.apply_from_central(0)                      # same value again: no second log
		self.assertEqual(self._logs(), before + 1)
		SL.apply_from_central(1)
		self.assertTrue(SL.enabled())
		self.assertEqual(self._logs(), before + 2)

	def test_missing_or_bad_value_changes_nothing(self):
		for v in (None, "", "x", 5):
			SL.apply_from_central(v)
		self.assertTrue(SL.enabled())

	def test_switch_is_hidden_on_the_form(self):
		f = frappe.get_meta(DT).get_field(F)
		self.assertTrue(f.hidden)
