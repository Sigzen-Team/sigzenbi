"""Shared gateway library switch: ON by default (never-saved settings), stored 0 = OFF, DB error = OFF."""

import unittest
from unittest import mock

from sigzenbi.API.gateway import shared_library


class TestSwitchDefault(unittest.TestCase):
	def _enabled(self, **sql):
		from frappe.utils import cint

		with mock.patch.object(shared_library, "frappe") as fake:
			fake.db.sql = mock.Mock(**sql)
			fake.utils.cint = cint
			return shared_library.enabled()

	def test_no_settings_row_is_on(self):
		self.assertTrue(self._enabled(return_value=()))

	def test_stored_values(self):
		self.assertTrue(self._enabled(return_value=(("1",),)))
		self.assertFalse(self._enabled(return_value=(("0",),)))

	def test_db_error_falls_back_to_builtin(self):
		self.assertFalse(self._enabled(side_effect=Exception("no db")))
