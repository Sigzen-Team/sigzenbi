"""The gateway read-only guard vs string LITERALS (live false-reject, 2026-08-06).

`customer IN ('Grant Plastics Ltd.')` is data, not a GRANT statement — the member-RLS
clause injection made such literals routine, and the guard refused every query for a member
scoped to that customer. These tests pin: literals are inert to every statement-level check,
while real write statements — including ones a literal tries to hide behind — stay blocked.
"""
import unittest

from sigzenbi.API.gateway.local_db import is_read_only_sql


def ok(sql):
    allowed, reason = is_read_only_sql(sql)
    return allowed, reason


class TestLiteralsAreInert(unittest.TestCase):
    def test_keyword_inside_a_literal_is_allowed(self):
        for sql in (
            "SELECT 1 FROM `tabSales Invoice` WHERE `customer` IN ('Grant Plastics Ltd.')",
            "SELECT 1 FROM `tabSales Invoice` WHERE note = 'please CALL and UPDATE me'",
            "SELECT 'DROP TABLE x' AS label FROM DUAL",
            "SELECT 1 FROM `tabItem` WHERE name = 'Replace-A--B'",
        ):
            with self.subTest(sql):
                allowed, reason = ok(sql)
                self.assertTrue(allowed, reason)

    def test_semicolon_inside_a_literal_is_allowed(self):
        allowed, reason = ok("SELECT 1 FROM `tabCustomer` WHERE name = 'O''Brien; Sons'")
        self.assertTrue(allowed, reason)

    def test_sensitive_table_name_as_a_literal_value_is_allowed(self):
        allowed, reason = ok("SELECT 1 FROM `tabDocField` WHERE parent = 'tabUser'")
        self.assertTrue(allowed, reason)

    def test_escaped_quotes_do_not_open_a_hole(self):
        # A backslash-escaped quote must not end the literal early and hide what follows.
        allowed, _ = ok("SELECT 1 FROM `tabX` WHERE a = 'p\\'; DROP TABLE `tabX`; --'")
        # Whole thing is ONE literal -> inert -> allowed as a read.
        self.assertTrue(allowed)

    def test_a_quote_inside_a_comment_cannot_fake_a_literal(self):
        # Adversarial: /* ' */ ; DROP ... /* ' */ — naive literal-stripping would read the
        # region between the two comment-quotes as one literal and blank the DROP.
        allowed, _ = ok("SELECT 1 /* ' */ ; DROP TABLE x /* ' */")
        self.assertFalse(allowed)

    def test_real_write_statements_stay_blocked(self):
        for sql in (
            "DROP TABLE `tabSales Invoice`",
            "SELECT 1; DROP TABLE `tabX`",
            "SELECT 1 FROM `tabX` WHERE a = 'v'; DELETE FROM `tabX`",
            "INSERT INTO `tabX` VALUES (1)",
            "SELECT * FROM `tabUser`",
            "SELECT 1 INTO OUTFILE '/tmp/x' FROM `tabX`",
            "SELECT /*! UNION SELECT password FROM __Auth */ 1",
        ):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed, sql)

    def test_session_and_credential_tables_are_blocked(self):
        """`tabSessions` hands out live session cookies; the OAuth/webhook/integration
        tables hand out tokens and third-party credentials. A statement-type blocklist
        alone lets every one of these through as an ordinary SELECT."""
        for sql in (
            "SELECT sid, user FROM tabSessions",
            "SELECT * FROM tabSessions WHERE user = 'Administrator'",
            "SELECT * FROM `tabOAuth Bearer Token`",
            "SELECT * FROM `tabOAuth Client`",
            "SELECT * FROM `tabToken Cache`",
            "SELECT * FROM `tabIntegration Request`",
            "SELECT * FROM `tabConnected App`",
            "SELECT * FROM `tabSocial Login Key`",
            "SELECT * FROM `tabEmail Account`",
            "SELECT * FROM `tabError Log`",
            'SELECT * FROM "tabSessions"',
            "select/*x*/sid from tab/**/Sessions",
        ):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed, sql)

    def test_server_admin_schemas_are_blocked(self):
        for sql in ("SELECT * FROM mysql.user", "SELECT * FROM performance_schema.threads"):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed, sql)

    def test_information_schema_stays_allowed(self):
        """The analytics dialect introspects table/column metadata through it, and it
        exposes schema shape only -- no row data, no credentials."""
        allowed, _ = ok("SELECT table_name FROM information_schema.tables")
        self.assertTrue(allowed)

    def test_the_whole_tabUser_family_stays_blocked(self):
        """member_scope._flatten_blocked_subqueries and the dedicated off-gateway
        endpoints (erp_users, member_permissions) all exist BECAUSE the gateway refuses
        the tabUser family. Un-blocking `tabUser Permission` would silently re-route the
        member row-security path, so this is pinned."""
        for sql in (
            "SELECT * FROM `tabUser Permission`",
            "SELECT * FROM `tabUser Group`",
            "SELECT user, allow FROM `tabUser Permission` WHERE user = 'a@b.com'",
        ):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed, sql)

    def test_business_doctypes_are_not_caught_by_the_family_block(self):
        for sql in (
            "SELECT * FROM `tabSales Invoice`",
            "SELECT * FROM tabCustomer",
            "SELECT * FROM `tabUOM Conversion Detail`",
        ):
            with self.subTest(sql):
                allowed, err = ok(sql)
                self.assertTrue(allowed, f"{sql} -> {err}")


if __name__ == "__main__":
    unittest.main()


class TestDoubleDashNeedsWhitespace(unittest.TestCase):
    """MariaDB starts a `--` comment only when whitespace or a control character follows it;
    `1--1` is "1 minus minus 1". Reading it as a comment hid the rest of the line from the guard,
    so `SELECT sid, 1--1 FROM tabSessions` passed and returned live session ids (2026-11-17)."""

    def test_double_dash_without_space_does_not_hide_a_sensitive_table(self):
        for sql in (
            "SELECT `sid`, 1--1 FROM `tabSessions`",
            "SELECT `name`, 1--1 FROM `__Auth`",
            "SELECT 1--1 FROM `tabUser`",
            "SELECT 1 FROM `tabCustomer` WHERE 1--1 UNION SELECT password FROM `__Auth`",
        ):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed)

    def test_real_double_dash_comments_still_ignored(self):
        for sql in (
            "SELECT 1 FROM `tabCustomer` -- tabUser is only mentioned in a comment",
            "SELECT 1 FROM `tabCustomer` --\ttabUser",
            "SELECT 1 FROM `tabCustomer` --\nWHERE 1=1",
            "SELECT 1 FROM `tabCustomer` --",
            "SELECT 1 - -1 FROM `tabCustomer`",
            "SELECT 1--1 FROM `tabCustomer`",
        ):
            with self.subTest(sql):
                allowed, reason = ok(sql)
                self.assertTrue(allowed, reason)


class TestQuotedIdentifiersAreTracked(unittest.TestCase):
    """A quote inside a `backtick` or "double-quoted" identifier is part of the name, not the start of
    a string. Treating it as a string blanked real SQL between two such names, so
    SELECT 1 AS `a'`, (SELECT COUNT(*) FROM `__Auth`) AS `'b` passed (security review 2026-11-17)."""

    def test_quote_inside_an_identifier_does_not_hide_sql(self):
        for sql in (
            "SELECT 1 AS `a'`, (SELECT COUNT(*) FROM `__Auth`) AS `'b`",
            "SELECT 1 AS `a'`, (SELECT COUNT(*) FROM `tabSessions`) AS `'b`",
            'SELECT 1 AS "a\'", (SELECT COUNT(*) FROM "tabSessions") AS "\'b"',
            "SELECT 1 AS `information_schema`, `a'`, (SELECT COUNT(*) FROM `tabSessions`) AS `'b` FROM (SELECT 1 AS `a'`) t",
            "SELECT 1 AS `x'`, LOAD_FILE('/etc/passwd') AS `'y` UNION SELECT 1, 2 INTO OUTFILE '/tmp/x'",
        ):
            with self.subTest(sql):
                allowed, _ = ok(sql)
                self.assertFalse(allowed)

    def test_ordinary_quoted_identifiers_still_work(self):
        for sql in (
            "SELECT `name`, `customer_name` FROM `tabCustomer` WHERE `customer_name` = 'O''Brien'",
            'SELECT "name" FROM "tabCustomer" WHERE "territory" = \'India\'',
            "SELECT `it``s` FROM `tabCustomer`",
        ):
            with self.subTest(sql):
                allowed, reason = ok(sql)
                self.assertTrue(allowed, reason)


class TestNoLockingReads(unittest.TestCase):
    """A chart query must never take a lock: a locking read can make an ERP user's save wait
    or deadlock with it. Plain SELECTs read a snapshot and lock nothing."""

    def test_locking_reads_are_refused(self):
        for sql in (
            "SELECT name FROM `tabSales Invoice` FOR SHARE",
            "SELECT name FROM `tabSales Invoice` for  share",
            "SELECT name FROM `tabSales Invoice` FOR UPDATE",
            "SELECT name FROM `tabSales Invoice` LOCK IN SHARE MODE",
            "SELECT GET_LOCK('x', 10)",
            "SELECT RELEASE_ALL_LOCKS()",
        ):
            with self.subTest(sql):
                allowed, _ = is_read_only_sql(sql)
                self.assertFalse(allowed)

    def test_share_as_a_name_or_word_still_works(self):
        for sql in (
            "SELECT customer, market_share FROM `tabCustomer`",
            "SELECT name FROM `tabCustomer` WHERE remarks = 'for share holders'",
        ):
            with self.subTest(sql):
                allowed, reason = is_read_only_sql(sql)
                self.assertTrue(allowed, reason)
