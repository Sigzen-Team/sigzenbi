import frappe
from frappe.model.document import Document


class SigzenBIChatCopy(Document):
	@staticmethod
	def clear_old_logs(days=90):
		"""Log Settings hook: the copy lives as long as the chat on the SigzenBI server (90 days)."""
		from frappe.query_builder import Interval
		from frappe.query_builder.functions import Now

		copy = frappe.qb.DocType("SigzenBI Chat Copy")
		frappe.db.delete(copy, filters=(copy.creation < (Now() - Interval(days=days))))
