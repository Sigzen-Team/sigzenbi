"""Switch: SigzenBI Subscription Settings "Use shared gateway library" (SigzenAI Sprint 02 task 2.2; founder 2026-11-02).

ON (default since 2026-12-08; a site that never saved the settings counts as ON): the SQL check and the member row-security composition come from the shared `sigzen_gateway`
library (the same code SigzenAI runs), after the built-in check, for every SELECT / WITH that reads a table of the company
database (with or without bound parameters). BI keeps its own connection, time cap, full result sets and error text.
Metadata statements stay on the built-in check only (see `check_sql`).
OFF: the built-in gateway code below runs exactly as before.
ON but the library is missing: the built-in path runs and an Error Log is written; a query never
fails because of the switch. The flag is read on every query, so turning it off is the rollback.
"""

import importlib

import frappe

_missing_logged = False
# The switch is hidden and can be changed without the form (a server command writes the row directly),
# so a change is noticed where it is read, on the next query, and written to the Error Log (owner 2026-12-11).
LAST_SEEN_KEY = "sigzenbi:gateway_switch_last_seen"
SWITCH_LOG_TITLE = "SigzenBI gateway switch"


def enabled():
	try:
		# get_single_value reads a missing row as 0; a missing row means "never saved" -> default ON
		row = frappe.db.sql("SELECT value FROM `tabSingles` WHERE doctype = %s AND field = %s",
							("SigzenBI Subscription Settings", "use_shared_gateway_library"))
		on = True if not row else bool(frappe.utils.cint(row[0][0]))
	except Exception:
		return False  # DB not reachable / not migrated -> built-in path (= OFF)
	_note_change(on)
	return on


def _note_change(on):
	"""One Error Log line when the switch differs from what the last query saw (or is OFF when first
	seen). Never fails a query."""
	try:
		cache = frappe.cache()
		last = cache.get_value(LAST_SEEN_KEY)
		now = "ON" if on else "OFF"
		if last == now or (last is None and on):
			if last is None:
				cache.set_value(LAST_SEEN_KEY, now)
			return
		cache.set_value(LAST_SEEN_KEY, now)
		by = frappe.db.sql("SELECT value FROM `tabSingles` WHERE doctype = %s AND field = 'modified_by'",
		                   ("SigzenBI Subscription Settings",))
		frappe.log_error(
			title=f"{SWITCH_LOG_TITLE} turned {now}",
			message=(f"'Use shared gateway library' is now {now} (was {last or 'not seen yet'}), noticed on a query at "
			         f"{frappe.utils.now()}. Settings last saved by: {by[0][0] if by else 'unknown'}. A change made by a "
			         "server command shows no user here; check the server's command history. OFF means the built-in "
			         "gateway check only (rollback); turn it back ON in the same way."),
		)
	except Exception:
		pass


def apply_from_central(value):
	"""Central sends this customer's guard setting with every poll answer ("guard": 1/0, set per customer
	in Central's Client Database Credential). Write it when it differs; one Error Log line per change.
	Anything else (old Central sends nothing) changes nothing. Never raises."""
	if value not in (0, 1, True, False):
		return
	try:
		on = bool(value)
		row = frappe.db.sql("SELECT value FROM `tabSingles` WHERE doctype = %s AND field = %s",
							("SigzenBI Subscription Settings", "use_shared_gateway_library"))
		if (True if not row else bool(frappe.utils.cint(row[0][0]))) == on:
			return
		frappe.db.set_single_value("SigzenBI Subscription Settings", "use_shared_gateway_library", int(on))
		frappe.db.commit()
		now = "ON" if on else "OFF"
		frappe.cache().set_value(LAST_SEEN_KEY, now)
		frappe.log_error(title=f"{SWITCH_LOG_TITLE} turned {now} by Sigzen Central",
		                 message=f"'Use shared gateway library' set to {now} from Sigzen Central at {frappe.utils.now()}.")
	except Exception:
		pass


def _module(name):
	global _missing_logged
	try:
		return importlib.import_module(f"sigzen_gateway.{name}")
	except ImportError:
		if not _missing_logged:
			_missing_logged = True
			frappe.log_error(
				title="Sigzen gateway: shared library is ON but sigzen_gateway is not installed",
				message="The built-in gateway code is used instead. Install sigzen_gateway or turn the switch off.",
			)
		return None


def check_sql(sql, params, db_name):
	"""Run after the built-in check passed. Returns (sql_to_run, error, used_library).

	Every SELECT / WITH that reads a company table goes through the shared check. The ORIGINAL sql runs, so answers
	are byte-identical to OFF: the library's re-render can change meaning in MariaDB (DIV, REGEXP, '\\0' escapes,
	UTC_DATE …; security review 2026-11-17). The shared check reads the SQL as MariaDB does (`--` without a space is
	minus-minus), and the built-in check, which tracks quoted identifiers and `--` the same way, has already passed.
	With bound parameters the check reads the statement the driver will run (values escaped in, as pymysql does);
	the driver still binds them itself.

	Built-in check only, so ON is never weaker than OFF: metadata the shared library does not parse or would refuse,
	none of it a company table's rows: SHOW / DESCRIBE / EXPLAIN (Superset's and SQLAlchemy's introspection) and a
	SELECT that reads only information_schema (refused there as another schema; its `DATABASE()` as a function).
	Any unexpected library error falls back to the built-in path (= OFF behaviour) with an Error Log."""
	from sigzenbi.API.gateway.local_db import _get_executable_sql

	head = _get_executable_sql(sql).upper()
	if "PROCESSLIST" in " ".join(head.split()):  # other sessions' query text: never shown, metadata or not
		return None, "This query was refused by the gateway (processlist).", True
	if not head.startswith(("SELECT", "WITH")):
		return sql, None, False
	sql_mod, scope_mod = _module("sql"), _module("scope")
	if not (sql_mod and scope_mod):
		return sql, None, False
	try:
		check = _as_run(sql, params) if params else sql
	except (TypeError, KeyError, ValueError):
		return sql, None, False  # placeholders and params do not match: the driver refuses it with its own error
	try:
		if _metadata_only(sql_mod, check):
			return sql, None, False
		sql_mod.validate(check, allowed_tables=scope_mod.allowed_tables(), db_name=db_name,
						 limit=None, ansi_quotes=True)
	except sql_mod.Refused as e:
		return None, f"This query was refused by the gateway ({e.code}).", True
	except Exception:
		_log_library_error("check_sql")
		return sql, None, False
	return sql, None, True


def _as_run(sql, params):
	"""The statement the driver runs: pymysql's own escaping of each value, `%s` / `%(name)s` filled by Python's %."""
	from pymysql.converters import escape_item

	def lit(v):
		return escape_item(v, "utf8mb4")

	if isinstance(params, dict):
		return sql % {k: lit(v) for k, v in params.items()}
	return sql % tuple(lit(v) for v in params)


def _metadata_only(sql_mod, sql):
	"""True when every table the query reads is in information_schema (CTE names and DUAL aside)."""
	try:
		tree = sql_mod.sqlglot.parse_one(sql_mod._mariadb_dashes(sql), read=sql_mod.MySQLAnsiQuotes)
	except Exception:
		return False  # validate() refuses what it cannot parse
	tables = [t for t in tree.find_all(sql_mod.exp.Table) if not (sql_mod._is_cte_ref(t) or sql_mod._is_dual(t))]
	return bool(tables) and all(not t.catalog and str(t.db).lower() == "information_schema" for t in tables)


def member_scope(doctypes, user):
	"""{doctype: {"clause", "fields"}} from the shared library, or None (= use the built-in code).
	Called inside get_member_scope while the session is already the member."""
	if not enabled():
		return None
	scope_mod = _module("scope")
	if not scope_mod:
		return None
	try:
		got = scope_mod.scope_for_tables([f"tab{d}" for d in doctypes], user)
		return {d: _builtin_field_set(d, got[f"tab{d}"]) for d in doctypes}
	except Exception:
		_log_library_error("member_scope")
		return None


def _builtin_field_set(doctype, entry):
	"""The same readable-field list the built-in code gives: the library also keeps the optional
	columns (_assign, _comments, _liked_by, _user_tags, _seen) that ERPNext's list view shows, but
	BI never exposed them to members, and ON must not widen what a member reads (review F1)."""
	from frappe.model import optional_fields

	if not entry.get("fields"):
		return entry
	valid = set(frappe.get_meta(doctype).get_valid_columns())
	fields = [f for f in entry["fields"] if f not in optional_fields or f in valid]
	return dict(entry, fields=fields)


def _log_library_error(where):
	frappe.log_error(title=f"Sigzen gateway: shared library error in {where}, built-in code used",
					 message=frappe.get_traceback())
