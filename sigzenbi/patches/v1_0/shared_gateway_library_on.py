import frappe


def execute():
	"""Shared gateway library ON by default. Boxes that saved the settings before
	stored the old default 0; turn it on once. Unticking it afterwards is the rollback."""
	frappe.db.set_single_value("SigzenBI Subscription Settings", "use_shared_gateway_library", 1)
