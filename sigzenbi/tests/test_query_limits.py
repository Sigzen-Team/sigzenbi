"""FR-BPRV-007 on the customer's own server: one query returns at most the row limit (50,000 default)."""
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from sigzenbi.API.gateway import local_db as L


class TestQueryLimits(FrappeTestCase):
	def _set(self, **values):
		# execute_read_query opens its own connection: settings are patched, never written
		p = patch.object(L, "_setting", side_effect=lambda f: values.get(f))
		p.start()
		self.addCleanup(p.stop)

	def test_rows_cut_at_limit(self):
		self._set(max_query_rows=3)
		ok, _c, rows, _e, _t = L.execute_read_query("SELECT name FROM `tabDocType` LIMIT 10")
		self.assertTrue(ok)
		self.assertEqual(len(rows), 3)

	def test_default_limit_is_50000(self):
		self._set(max_query_rows=0)
		self.assertEqual(L.row_limit(), 50000)

	def test_negative_limit_means_default(self):
		self._set(max_query_rows=-5)
		self.assertEqual(L.row_limit(), 50000)
