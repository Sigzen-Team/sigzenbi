"""A stopping poll loop starts its replacement at once; the replacement waits for the old lock."""
import threading
import time
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from sigzenbi.API.gateway import poll_jobs

NAME = "zz-handover-test"


class TestPollLoopHandover(IntegrationTestCase):
    def test_waits_for_lock_then_takes_it(self):
        held = poll_jobs._acquire_singleton_lock(NAME)
        self.assertIsNotNone(held)
        threading.Timer(1.5, held.close).start()
        t = time.monotonic()
        got = poll_jobs._acquire_singleton_lock(NAME, wait_s=10)
        self.assertIsNotNone(got)
        self.assertGreaterEqual(time.monotonic() - t, 1)
        got.close()

    def test_gives_up_after_wait(self):
        held = poll_jobs._acquire_singleton_lock(NAME)
        try:
            self.assertIsNone(poll_jobs._acquire_singleton_lock(NAME, wait_s=1))
        finally:
            held.close()

    def test_no_wait_by_default(self):
        held = poll_jobs._acquire_singleton_lock(NAME)
        try:
            t = time.monotonic()
            self.assertIsNone(poll_jobs._acquire_singleton_lock(NAME))
            self.assertLess(time.monotonic() - t, 0.5)
        finally:
            held.close()

    def test_clean_stop_starts_replacement(self):
        def stop_at_once(client_name, heartbeat_key, slots, pool, stopping):
            stopping.set()

        with patch.object(poll_jobs, "_listen", side_effect=stop_at_once), \
             patch.object(poll_jobs, "_reenqueue") as respawn, \
             patch.object(poll_jobs, "_client_name", return_value=NAME):
            frappe.flags.in_background_job = False
            poll_jobs.poll_and_execute_jobs(NAME)
        respawn.assert_called_once_with(client_name=NAME)
