# SigzenBI Client

The SigzenBI client agent — a Frappe app you install on your own ERPNext bench to get
dashboards and plain-English answers from your ERPNext data.

## What it does

SigzenBI is a hosted analytics service for ERPNext. This app is the piece that runs on
**your** server. It:

- registers your site with the SigzenBI hub and keeps its credentials in sync,
- serves the SigzenBI portal (dashboards, team management, billing, AI chat) on your own
  domain, so your users never leave your site,
- runs analytics queries **locally, read-only, against your own database** and returns only
  the result sets to the hub, which draws the charts — your database is never exposed to
  the internet and no database password is sent to the hub (see "How your data is handled").

## Requirements

- Frappe Framework v15 or v16, with ERPNext installed
- Python 3.10+
- MariaDB 10.6+
- A SigzenBI account (sign up at <https://sigzenbi.com>)

## Install

```bash
cd ~/frappe-bench
bench get-app sigzenbi https://github.com/Sigzen-Team/sigzenbi.git
bench --site your-site.com install-app sigzenbi
```

> The explicit `sigzenbi` argument is required: the repository is named `sigzenbi`
> but the Frappe app inside it is `sigzenbi`, and bench needs the app's real name to
> place it at `apps/sigzenbi`. Omitting it clones to the wrong directory and the
> install fails.

Then open **`https://your-site.com/portal/signup`** in a browser and follow the steps —
create your account, then register your database. That is the whole setup.

Installing the app already points it at the SigzenBI hub and provisions a `SELECT`-only
database user (`sigzen_ro_<db_name>`, one per site) for the query gateway to run as. If your bench does not permit
that grant, installation still succeeds and the gateway falls back to the site's own
database user — provision it manually to keep that layer of defence:

```bash
bench --site your-site.com execute sigzenbi.install.setup_readonly_db.run
```

Check the agent's health at any time:

```bash
bench --site your-site.com execute sigzenbi.install.selfcheck.run
```

## Configuration

Set per site in `sites/<site>/site_config.json`:

| Key | Purpose |
|---|---|
| `sigzenbi_central_url` | SigzenBI hub URL (defaults to the hosted service) |
| `sigzenbi_analytics_url` | Analytics URL (defaults to the hosted service) |
| `sigzen_local_db_*` | Read-only DB user the query gateway connects as |

## How your data is handled

Queries run on your own bench, read-only, against your own database. The hub sends the SQL
for a chart and receives the result rows back to draw it, so chart results do reach the
SigzenBI hub. The hub cannot connect to your database.

What reaches the SigzenBI hub, and for how long:

- **Chart results.** The rows a chart needs pass through the hub to be drawn. The hub keeps
  them in a cache for up to 24 hours, so a dashboard opens faster the next time. Each user has
  their own cached copy, and a change in their ERPNext permissions stops the old copy from being
  used. "Refresh data" on a dashboard reads your ERPNext again. Dashboards are not pre-loaded.
- **Your users and their permissions.** Who may see which dashboard, and the ERPNext
  permission rules the hub needs to limit each member's charts to what they may see.
- **Field and table names** of your ERPNext (not their contents). The AI chat also sees these
  names, to plan a query.
- **AI chat.** The AI never receives result rows. In the chat and the dashboard builder,
  names from your data are replaced by placeholders before a question reaches the AI. The hub keeps a chat's figures for at most
  1 hour; after that the history keeps only the shape of each answer, with names
  masked. Chats and AI logs are deleted after 90 days.
- **No database password.** Registration sends only the read-only database user's name; the
  hub uses its own token to reach this app's gateway.

Each user sees only the records their own ERPNext permissions allow, HR and payroll included.
Your admin can set the most rows one query may return (SigzenBI Subscription Settings,
"Data Limits"; 50,000 by default).

The gateway enforces read-only access in software *and* through a
`SELECT`-only database user, and refuses queries against Frappe's authentication, session,
and credential tables.

## Security

Please report vulnerabilities privately — see [SECURITY.md](sigzenbi/docs/SECURITY.md).

## Contributing

Issues and pull requests are welcome. Please read the **Design notes for reviewers** in
[SECURITY.md](sigzenbi/docs/SECURITY.md) first — they describe the trust model and
the invariants that must hold, particularly around authentication.

## License

GNU General Public License v3.0 — see [license.txt](license.txt).
