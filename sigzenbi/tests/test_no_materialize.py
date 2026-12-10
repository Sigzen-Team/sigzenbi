"""No hourly pre-load of chart results (FR-BPRV-004)."""
import unittest

import frappe


class TestNoMaterialize(unittest.TestCase):
	def test_no_scheduled_materialize(self):
		from sigzenbi import hooks
		jobs = repr(getattr(hooks, "scheduler_events", {}))
		self.assertNotIn("materialize", jobs)

	def test_no_materialize_job_left(self):
		from sigzenbi.API.gateway import poll_jobs
		self.assertFalse(hasattr(poll_jobs, "run_materialize"))
		self.assertFalse(hasattr(poll_jobs, "materialize_all_clients"))

	def test_trigger_refresh_queues_nothing(self):
		import inspect
		from sigzenbi.API.gateway import execute_query
		self.assertNotIn("run_materialize", inspect.getsource(execute_query))
