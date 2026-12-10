"""get_local_site_db_config must be served BY THE CLIENT (2026-09-02).

The databasereg form fetches it on load; its Central default URL 500s on a client bench
('App sigzenbi_central is not installed'). It must (a) require an operator, (b) return
status success with no password at all."""

import frappe
from frappe.tests.utils import FrappeTestCase
from sigzenbi.www.databasereg import databasereg


class TestLocalDbConfig(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")

	def test_guest_is_refused(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			databasereg.get_local_site_db_config()

	def test_operator_gets_masked_config(self):
		frappe.set_user("Administrator")
		out = databasereg.get_local_site_db_config()
		self.assertEqual(out["status"], "success")
		self.assertNotIn("db_password", out)
		self.assertNotIn("api_secret", out)


class TestRegistrationSendsNoPassword(FrappeTestCase):
	"""Registration must never send this site's DB password to Central (FR-BPRV-003)."""

	def _register(self):
		from unittest.mock import patch
		sent = {}

		def fake_call(url, payload=None, **kw):
			sent.update(payload or {})
			return {"status": "error", "message": "test stub"}   # non-success: no local writes

		frappe.set_user("Administrator")
		with patch("sigzenbi.utils.call_central_api", side_effect=fake_call):
			databasereg.get_database_credentials(client_name="privacy-test", db_password="from-browser")
		return sent

	def test_registration_payload_has_no_password(self):
		from unittest.mock import patch
		with patch("sigzenbi.install.setup_readonly_db.ensure_ro_user", return_value="sigzen_ro_x"):
			sent = self._register()
		self.assertNotIn("db_password", sent)
		self.assertEqual(sent["db_user"], "sigzen_ro_x")
		self.assertNotIn(frappe.conf.db_password, sent.values())

	def test_registration_without_ro_user_still_sends_no_password(self):
		from unittest.mock import patch
		with patch("sigzenbi.install.setup_readonly_db.ensure_ro_user", return_value=None):
			sent = self._register()
		self.assertNotIn("db_password", sent)
		self.assertEqual(sent["db_user"], frappe.conf.db_name)
		self.assertEqual(sent["db_name"], frappe.conf.db_name)
