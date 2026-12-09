"""Shared gateway check coverage: every company-table read goes through it (also with bound parameters, also when the
word information_schema appears); metadata (SHOW / DESCRIBE / information_schema-only SELECTs) stays on the built-in
check. Pure: the real shared `sql` module, a fake allow-list."""

import importlib
import unittest
from unittest import mock

from sigzenbi.API.gateway import shared_library as sl

ALLOWED = {"tabCustomer", "tabSales Invoice"}


class TestSharedCheckCoverage(unittest.TestCase):
	def setUp(self):
		sql_mod = importlib.import_module("sigzen_gateway.sql")
		scope = mock.Mock(allowed_tables=mock.Mock(return_value=ALLOWED))
		p = mock.patch.object(sl, "_module", side_effect=lambda n: {"sql": sql_mod, "scope": scope}[n])
		p.start()
		self.addCleanup(p.stop)

	def check(self, sql, params=None):
		return sl.check_sql(sql, params, "db1")

	def test_company_read_with_params_is_checked(self):
		sql = "SELECT name FROM `tabCustomer` WHERE name = %s"
		self.assertEqual(self.check(sql, ["x' OR 1=1 -- "]), (sql, None, True))  # the original runs, bound by the driver
		sql = "SELECT name FROM `tabCustomer` WHERE name IN %(names)s AND creation > %(d)s"
		self.assertEqual(self.check(sql, {"names": ("a", "b"), "d": "2026-01-01"}), (sql, None, True))

	def test_params_no_longer_skip_the_check(self):
		_, err, used = self.check("SELECT name FROM `tabUser` WHERE name = %s", ["a"])
		self.assertTrue(used and err and "sensitive_table" in err)
		_, err, used = self.check("SELECT name FROM `tabItem` WHERE name = %(n)s", {"n": "a"})
		self.assertTrue(used and "table_not_allowed" in err)

	def test_the_word_information_schema_does_not_skip_it(self):
		_, err, used = self.check("SELECT name AS information_schema FROM `tabItem`")
		self.assertTrue(used and "table_not_allowed" in err)
		_, err, used = self.check("SELECT c.name FROM `tabCustomer` c JOIN information_schema.tables t ON t.TABLE_NAME = c.name")
		self.assertTrue(used and "other_schema" in err)
		_, err, used = self.check("SELECT TABLE_NAME FROM information_schema.tables WHERE TABLE_NAME IN (SELECT name FROM `tabItem`)")
		self.assertTrue(used and err)

	def test_metadata_stays_on_the_builtin_check(self):
		for sql, params in (
			("SHOW FULL TABLES", None), ("SHOW VARIABLES LIKE %s", ["sql_mode"]), ("DESCRIBE `tabCustomer`", None),
			("EXPLAIN SELECT name FROM `tabCustomer`", None),
			("SELECT TABLE_NAME, TABLE_ROWS FROM information_schema.tables WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME LIKE 'tab%'", None),
			("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = %(table)s",
				{"table": "tabCustomer"}),
			("SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE='SEQUENCE' AND TABLE_SCHEMA=%(s)s", {"s": "db1"}),
		):
			self.assertEqual(self.check(sql, params), (sql, None, False), sql)

	def test_other_sessions_queries_are_never_shown(self):  # their text can hold other users' values
		for sql in ("SHOW PROCESSLIST", "show full processlist", "SELECT INFO FROM information_schema.PROCESSLIST",
				"SELECT * FROM INFORMATION_SCHEMA.processlist WHERE ID > 0"):
			sql_out, err, used = self.check(sql)
			self.assertIsNone(sql_out, sql)
			self.assertTrue(used and "processlist" in err, sql)

	def test_mismatched_params_are_left_to_the_driver(self):
		sql = "SELECT name FROM `tabCustomer` WHERE name = %(n)s"
		self.assertEqual(self.check(sql, {"other": 1}), (sql, None, False))

	def test_plain_company_read_unchanged(self):
		sql = "SELECT name FROM `tabCustomer` LIMIT 5"
		self.assertEqual(self.check(sql), (sql, None, True))


if __name__ == "__main__":
	unittest.main()
