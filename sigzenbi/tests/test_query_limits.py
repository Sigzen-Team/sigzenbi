"""FR-BPRV-007 on the customer's own server: an admin switch blocks HR, payroll and contact data
(readable by default, owner 2026-12-11), and one query returns at most the row limit (50,000 default)."""
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from sigzenbi.API.gateway import local_db as L

SETTINGS = "SigzenBI Subscription Settings"


class TestQueryLimits(FrappeTestCase):
	def _set(self, **values):
		# execute_read_query opens its own connection: settings are patched, never written
		p = patch.object(L, "_setting", side_effect=lambda f: values.get(f))
		p.start()
		self.addCleanup(p.stop)
		L.forget_limits()

	def tearDown(self):
		L.forget_limits()

	def test_hr_readable_by_default(self):
		self._set(block_hr_data=0)
		self.assertIsNone(L.blocked_by_admin("SELECT name FROM `tabContact`"))

	def test_switch_blocks_hr_payroll_contacts(self):
		self._set(block_hr_data=1)
		self.assertTrue(L.blocked_by_admin("SELECT name FROM `tabContact`"))
		self.assertTrue(L.blocked_by_admin("WITH x AS (SELECT * FROM tabContact) SELECT * FROM x"))
		self.assertIsNone(L.blocked_by_admin("SELECT name FROM `tabCustomer`"))

	def test_switch_refuses_the_query(self):
		self._set(block_hr_data=1)
		ok, _c, _r, err, _t = L.execute_read_query("SELECT name FROM `tabContact` LIMIT 1")
		self.assertFalse(ok)
		self.assertIn("admin", err)

	def test_rows_cut_at_limit(self):
		self._set(max_query_rows=3)
		ok, _c, rows, _e, _t = L.execute_read_query("SELECT name FROM `tabDocType` LIMIT 10")
		self.assertTrue(ok)
		self.assertEqual(len(rows), 3)

	def test_default_limit_is_50000(self):
		self._set(max_query_rows=0)
		self.assertEqual(L.row_limit(), 50000)

	def test_quote_or_comment_cannot_hide_a_blocked_table(self):
		self._set(block_hr_data=1)
		for sql in ("SELECT '`' AS a, name FROM tabContact WHERE 1 = '`'",
		            "SELECT /*`*/ name FROM tabContact /*`*/",
		            'SELECT "`" AS a, name FROM `tabContact` WHERE 1 = "`"'):
			with self.subTest(sql=sql):
				self.assertTrue(L.blocked_by_admin(sql))

	def test_negative_limit_means_default(self):
		self._set(max_query_rows=-5)
		self.assertEqual(L.row_limit(), 50000)

	def test_double_quoted_table_name_is_blocked(self):
		self._set(block_hr_data=1)
		self.assertTrue(L.blocked_by_admin('SELECT name FROM "tabContact"'))
