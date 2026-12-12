import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import frappe

READ_ONLY_PREFIXES = ("SELECT", "SHOW", "DESCRIBE", "DESC", "EXPLAIN", "WITH")

# Write operations that must never be executed through the analytics gateway.
BLOCKED_KEYWORDS = re.compile(
	r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|GRANT|REVOKE"
	r"|CALL|EXEC|EXECUTE|LOAD|LOCK|UNLOCK|MERGE|IMPORT)\b",
	re.IGNORECASE,
)

# SELECT ... INTO OUTFILE/DUMPFILE writes files to the DB server — block it explicitly.
_INTO_FILE_RE = re.compile(r"\bINTO\s+(OUTFILE|DUMPFILE)\b", re.IGNORECASE)

# A chart query must never take a lock: a locking read (FOR SHARE) or a named lock can make an
# ERP user's save wait or deadlock with it. FOR UPDATE / LOCK IN SHARE MODE already hit
# BLOCKED_KEYWORDS (UPDATE, LOCK); plain SELECTs read a snapshot and lock no rows.
_LOCKING_RE = re.compile(
	r"\bFOR\s+SHARE\b|\b(GET_LOCK|RELEASE_LOCK|RELEASE_ALL_LOCKS|IS_FREE_LOCK|IS_USED_LOCK)\b", re.IGNORECASE)

# This gateway is meant for BI/analytics queries against business doctypes — it has no
# legitimate reason to read Frappe's own auth/credential/session tables. A read-only
# statement blocklist alone still allows e.g. `SELECT * FROM __Auth` (password hashes),
# `SELECT * FROM tabUser` (API keys), `tabSingles` (encrypted settings) or
# `SELECT sid FROM tabSessions` (live session cookies — a session-hijack primitive).
# Block these regardless of statement type.
#
# Matching is done on EXTRACTED IDENTIFIERS, not a substring regex, so a name containing a
# space (which SQL requires to be quoted) can be listed exactly. The old `\btabUser\b`
# alternation could not express those at all.
#
# The whole `tabUser*` family stays blocked, via _SENSITIVE_PREFIXES rather than by
# accident. The previous regex blocked `tabUser Permission` and `tabUser Group` as a side
# effect of `\b` treating a space as a word boundary, and two things now DEPEND on that:
# member_scope._flatten_blocked_subqueries resolves `IN (SELECT ... FROM \`tabUser
# Permission\`)` into literal IN-lists precisely because the gateway would refuse it, and
# erp_users.py / member_permissions.py exist as dedicated off-gateway endpoints for the
# same reason. Making the match "precise" here would silently change the member row-security
# path, so the family block is now stated on purpose instead of inherited from a quirk.
_SENSITIVE_TABLES = (
	"__Auth",
	"tabUser",
	"tabSingles",
	"tabSessions",
	"tabOAuth Bearer Token",
	"tabOAuth Authorization Code",
	"tabOAuth Client",
	"tabToken Cache",
	"tabConnected App",
	"tabSocial Login Key",
	"tabWebhook",
	"tabWebhook Request Log",
	"tabIntegration Request",
	"tabEmail Account",
	"tabError Log",
	"tabAccess Log",
	# SigzenBI's own credential table (audit 2026-10-30 S1): api_key / central_api_key are plain
	# Data. Founder decision 2026-10-31: ONLY this one is added (mirrors Central).
	"tabSigzenBI Client Credential",
)
_SENSITIVE_LOWER = frozenset(t.lower() for t in _SENSITIVE_TABLES)

# Identifier prefixes blocked as a family (see the note above).
_SENSITIVE_PREFIXES = ("tabuser",)

# Quoted identifiers are captured WHOLE (so `tabUser Permission` is one name, not two);
# bare identifiers can never contain a space, so a plain word token is enough for them.
_IDENT_RE = re.compile(r'`([^`]*)`|"([^"]*)"|([A-Za-z_][A-Za-z0-9_]*)')


def _identifiers(sql):
	for m in _IDENT_RE.finditer(sql):
		yield m.group(1) or m.group(2) or m.group(3) or ""


def _is_sensitive_identifier(ident):
	low = ident.lower()
	return low in _SENSITIVE_LOWER or low.startswith(_SENSITIVE_PREFIXES)


def _sensitive_table_used(sql):
	return any(_is_sensitive_identifier(ident) for ident in _identifiers(sql))


# Cross-schema reads. The gateway serves ONE schema (this site's own); a qualified
# reference to a server-admin schema is never a BI query. `information_schema` is
# deliberately NOT blocked — the analytics dialect introspects table/column metadata
# through it, and it exposes schema shape only, no row data or credentials.
_ADMIN_SCHEMA_RE = re.compile(r"\b(mysql|performance_schema|sys)\s*\.", re.IGNORECASE)

# Per-query time limit (seconds) so a holder of a valid gateway secret can't tie up the
# database with SLEEP()/BENCHMARK()/expensive scans — a statement-type blocklist can't
# enumerate every CPU/lock-exhausting function name, so this is enforced at the
# connection/session level instead.
#
# MariaDB's MAX_STATEMENT_TIME is in SECONDS. This used to be sent as seconds*1000, so the
# intended 25 s was really ~7 hours (audit 2026-10-30, S2), and charts that legitimately take
# 40-100 s on a big ERPNext only worked because of that bug. The limit is now just under how long
# Central itself waits for an answer (`sigzen_gateway_query_timeout_s`, 280 s in production as of
# 2026-11-02): past that nobody receives the result, so the database should stop working on it.
# site_config `sigzen_query_timeout_s` overrides it.
DEFAULT_QUERY_TIMEOUT_SECONDS = 270


def _query_timeout_seconds():
	try:
		return max(1, int(frappe.conf.get("sigzen_query_timeout_s") or DEFAULT_QUERY_TIMEOUT_SECONDS))
	except (TypeError, ValueError):
		return DEFAULT_QUERY_TIMEOUT_SECONDS




def _scannable_sql(sql):
	"""One left-to-right pass that strips comments AND blanks single-quoted string literals.

	The two must be handled TOGETHER: regex passes in either order corrupt each other — a
	comment-strip first breaks a literal like 'Replace-A--B' at the --, and a literal-strip
	first lets a quote inside /* */ open a fake literal that swallows real SQL. A literal is
	inert data, so `customer IN ('Grant Plastics Ltd.')` must not trip \bGRANT\b (live
	false-reject, 2026-08-06 member-RLS e2e: every query for a member scoped to that customer
	was refused). Handles both MySQL escapes ('' doubling and backslash). Backtick and
	double-quoted IDENTIFIERS stay in place — the sensitive-table check must still see them,
	and a write statement cannot hide inside a string literal (the server reads it as data).
	"""
	out = []
	i, n = 0, len(sql)
	while i < n:
		c = sql[i]
		if c in "`\"":
			# A quoted IDENTIFIER (backticks; double quotes under ANSI_QUOTES) is kept as written and
			# skipped whole: a ' inside it is part of the name, not the start of a string. Treating it
			# as one blanked real SQL between two such names (security review 2026-11-17).
			j = i + 1
			while j < n:
				if sql[j] == c:
					if j + 1 < n and sql[j + 1] == c:
						j += 2
						continue
					break
				j += 1
			out.append(sql[i : j + 1])
			i = j + 1
			continue
		if c == "'":
			i += 1
			while i < n:
				if sql[i] == "\\" and i + 1 < n:
					i += 2
					continue
				if sql[i] == "'":
					if i + 1 < n and sql[i + 1] == "'":
						i += 2
						continue
					i += 1
					break
				i += 1
			out.append("'?'")
			continue
		# MariaDB: `--` starts a comment only when whitespace/control follows (or at the end);
		# `1--1` is "1 minus minus 1" and the rest of the line still runs.
		if (sql[i:i + 2] == "--" and (i + 2 >= n or sql[i + 2] <= " ")) or c == "#":
			j = sql.find("\n", i)
			i = n if j == -1 else j
			continue
		if sql[i:i + 2] == "/*":
			j = sql.find("*/", i + 2)
			i = n if j == -1 else j + 2
			continue
		out.append(c)
		i += 1
	return "".join(out)


def _get_executable_sql(sql):
	# Comments and string literals handled in ONE pass (see _scannable_sql), then the
	# wrapper characters stripped as before.
	return _scannable_sql(sql).strip(" \t\n\r()[]")


def is_read_only_sql(sql):
	if not sql or not isinstance(sql, str):
		return False, "sql must be a non-empty string."

	cleaned = sql.strip()
	if not cleaned:
		return False, "sql must be a non-empty string."

	# MariaDB executable comments /*!...*/ run on the server but vanish from the
	# comment-stripped string checked below - a hidden UNION SELECT FROM `__Auth`
	# would pass every check yet execute. Reject outright (matches Central guard).
	if "/*!" in cleaned:
		return False, "Executable SQL comments are not allowed."

	executable_sql = _get_executable_sql(cleaned)
	if not executable_sql:
		return False, "sql must contain an executable query."

	if not executable_sql.upper().startswith(READ_ONLY_PREFIXES):
		return False, "Only read-only queries (SELECT, SHOW, DESCRIBE, EXPLAIN, WITH) are allowed."

	# executable_sql already has comments stripped and string LITERALS blanked (one lexer
	# pass), so data values cannot trip any of the statement-level checks below.
	# Block multiple statements — a trailing semicolon is fine, an embedded one is not.
	if ";" in executable_sql.rstrip().rstrip(";"):
		return False, "Multiple SQL statements are not allowed."

	if BLOCKED_KEYWORDS.search(executable_sql):
		return False, "Only read-only queries are allowed."

	if _INTO_FILE_RE.search(executable_sql):
		return False, "SELECT INTO OUTFILE/DUMPFILE is not allowed."

	if _LOCKING_RE.search(executable_sql):
		return False, "Locking reads are not allowed."

	if _sensitive_table_used(executable_sql):
		return False, "Querying Frappe's core auth/settings tables through this gateway is not allowed."

	if _ADMIN_SCHEMA_RE.search(executable_sql):
		return False, "Querying server administration schemas through this gateway is not allowed."

	return True, None


def _use_custom_connection():
	return bool(frappe.conf.get("sigzen_local_db_host") or frappe.conf.get("sigzen_local_db_name"))


def get_db_config():
	"""Build connection settings from site_config overrides or the Frappe site database."""
	if _use_custom_connection():
		return {
			"host": frappe.conf.get("sigzen_local_db_host") or "127.0.0.1",
			"port": int(frappe.conf.get("sigzen_local_db_port") or 3306),
			"database": frappe.conf.get("sigzen_local_db_name") or frappe.conf.db_name,
			"user": frappe.conf.get("sigzen_local_db_user") or frappe.conf.db_name,
			"password": frappe.conf.get("sigzen_local_db_password") or frappe.conf.db_password,
		}

	return {
		"use_frappe_db": True,
		"database": frappe.conf.db_name,
	}


def _to_json_safe(val):
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, timedelta):
        # MySQL TIME columns come back from MySQLdb as timedelta, and json.dumps cannot
        # encode one. This was not a cosmetic bug: the query SUCCEEDED, then the result
        # POST to Central raised inside requests' encoder, so the client never submitted
        # anything and Central sat out its full timeout. `SELECT *` on any doctype with a
        # Time field (Sales Order among them) looked like "0 rows / hangs" to the customer.
        # str(timedelta) renders "1 day, 2:00:00" past 24h; TIME is a clock/duration, so
        # emit [-]HH:MM:SS instead.
        total = int(val.total_seconds())
        sign = "-" if total < 0 else ""
        total = abs(total)
        return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if val is None or isinstance(val, (str, int, float, bool)):
        return val
    # Catch-all, deliberately last. Any type we have not thought of would otherwise raise
    # in the encoder AFTER a successful query and hang the gateway exactly as timedelta
    # did. A stringified cell is always better than a query that never returns.
    return str(val)


def _sanitize_rows(rows):
    return [[_to_json_safe(cell) for cell in row] for row in rows]


def _normalize_params(params):
	if params is None or params == "":
		return {}
	if isinstance(params, str):
		import json

		params = json.loads(params)
	if isinstance(params, (list, tuple)):
		return list(params)
	if isinstance(params, dict):
		return params
	raise ValueError("params must be a dict, list, or JSON-encoded string.")


SETTINGS = "SigzenBI Subscription Settings"
# FR-BPRV-007: what the admin switch blocks, by ERPNext module, so a new HR DocType is covered too
ADMIN_BLOCKED_MODULES = ("HR", "Payroll", "Contacts")
DEFAULT_ROW_LIMIT = 50000      # owner 2026-12-11 (spec FR-BPRV-007); a setting overrides it
_BLOCKED_KEY = "sigzenbi:admin_blocked_tables"
_BLOCKED_TTL = 300             # seconds; a new DocType or a switch change counts within 5 minutes


def _setting(field):
	return frappe.db.get_single_value(SETTINGS, field)


def forget_limits():
	frappe.cache().delete_value(_BLOCKED_KEY)


def _admin_blocked_tables():
	tables = frappe.cache().get_value(_BLOCKED_KEY)
	if tables is None:
		tables = ["tab" + n.lower() for n in frappe.get_all(
			"DocType", {"module": ["in", ADMIN_BLOCKED_MODULES]}, pluck="name")]
		frappe.cache().set_value(_BLOCKED_KEY, tables, expires_in_sec=_BLOCKED_TTL)
	return set(tables)


def blocked_by_admin(sql):
	"""An error text when the admin blocked HR/payroll/contact data and `sql` reads it, else None.
	Off by default (owner 2026-12-11): nothing changes until an admin ticks the box."""
	if not frappe.utils.cint(_setting("block_hr_data")):
		return None
	blocked = _admin_blocked_tables()
	# the lexed text: a quote inside a string or comment must not hide a table name
	if any(ident.lower() in blocked for ident in _identifiers(_scannable_sql(sql))):
		return "This data (HR, payroll or contacts) is blocked by your admin in SigzenBI settings."
	return None


def row_limit():
	n = frappe.utils.cint(_setting("max_query_rows"))
	return n if n > 0 else DEFAULT_ROW_LIMIT


def _cut(result):
	"""A result over the row limit keeps its first rows (FR-BPRV-007), never fails the chart."""
	ok, columns, rows, err, typed = result
	limit = row_limit()
	if ok and len(rows) > limit:
		frappe.logger("sigzenbi_gateway").warning({"event": "rows_cut", "rows": len(rows), "limit": limit})
		rows = rows[:limit]
	return ok, columns, rows, err, typed


def execute_read_query(sql, params=None):
	"""
	Execute a read-only SQL query against the local analytics database.
	Returns (success, columns, rows, error_message, columns_typed).
	"""
	ok, err = is_read_only_sql(sql)
	if not ok:
		return False, [], [], err, []
	err = blocked_by_admin(sql)
	if err:
		return False, [], [], err, []

	try:
		query_params = _normalize_params(params)
	except ValueError as exc:
		return False, [], [], str(exc), []

	config = get_db_config()
	from sigzenbi.API.gateway import shared_library

	if shared_library.enabled():
		shared_sql, shared_err, _used = shared_library.check_sql(sql, query_params, config.get("database"))
		if shared_err:
			return False, [], [], shared_err, []
		sql = shared_sql

	# ponytail: the frappe path fetches all, then cuts; a LIMIT pushed into the SQL would spare it too
	if config.get("use_frappe_db"):
		return _cut(_execute_via_frappe(sql, query_params))

	return _cut(_execute_via_pymysql(sql, query_params, config))


def _execute_via_frappe(sql, query_params):
	try:
		frappe.connect()
		# Enable ANSI_QUOTES to support SQL compiled with ANSI double-quoted identifiers
		frappe.db.sql("SET @@session.sql_mode = CONCAT_WS(',', @@session.sql_mode, 'ANSI_QUOTES')")
		# Cap execution time so a holder of a valid gateway secret can't hold the
		# database with SLEEP()/BENCHMARK()/an expensive scan — MariaDB-native.
		frappe.db.sql(f"SET SESSION MAX_STATEMENT_TIME={_query_timeout_seconds()}")
		if query_params:
			rows = frappe.db.sql(sql, query_params, as_dict=False)
		else:
			rows = frappe.db.sql(sql, as_dict=False)
		_desc = frappe.db._cursor.description or []
		columns = [d[0] for d in _desc]
		columns_typed = [{"name": d[0], "type_code": d[1]} for d in _desc]
		return True, columns, _sanitize_rows(rows), None, columns_typed
	except Exception as exc:
		frappe.log_error(title="Sigzen Gateway SQL Error", message=frappe.get_traceback())
		return False, [], [], str(exc), []


def _execute_via_pymysql(sql, query_params, config):
	try:
		import pymysql
	except ImportError:
		return False, [], [], "pymysql is required for custom local database connections.", []

	connection = None
	try:
		connection = pymysql.connect(
			host=config["host"],
			port=config["port"],
			user=config["user"],
			password=config["password"],
			database=config["database"],
			charset="utf8mb4",
			cursorclass=pymysql.cursors.Cursor,
		)
		with connection.cursor() as cursor:
			# Enable ANSI_QUOTES to support SQL compiled with ANSI double-quoted identifiers
			cursor.execute("SET @@session.sql_mode = CONCAT_WS(',', @@session.sql_mode, 'ANSI_QUOTES')")
			# Cap execution time — see the matching comment in _execute_via_frappe.
			cursor.execute(f"SET SESSION MAX_STATEMENT_TIME={_query_timeout_seconds()}")
			cursor.execute(sql, query_params or None)
			rows = cursor.fetchmany(row_limit() + 1)   # never more than the limit into memory
			_desc = cursor.description or []
			columns = [d[0] for d in _desc]
			columns_typed = [{"name": d[0], "type_code": d[1]} for d in _desc]
		return True, columns, _sanitize_rows(rows), None, columns_typed
	except Exception as exc:
		frappe.log_error(title="Sigzen Gateway SQL Error", message=frappe.get_traceback())
		return False, [], [], str(exc), []
	finally:
		if connection:
			connection.close()
