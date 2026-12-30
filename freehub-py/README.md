# Freehub (Python rewrite)

A ground-up rewrite of the Rails 2.3 Freehub app in Python 3 / Flask. It runs against the **same
MySQL database, unchanged**, keeps every URL, and reuses the original CSS, JavaScript and images, so
pages look and behave like the old site. Existing logins and passwords keep working.

## Run locally

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt          # Windows; use .venv/bin/python elsewhere
.venv/Scripts/python scripts/import_mysql_dump.py ../freehub_for_all_development.*.sql.gz instance/freehub.sqlite3
.venv/Scripts/python scripts/manage_user.py create <login> <email> dbc   # a local login for testing
PORT=3001 .venv/Scripts/python run.py                              # http://localhost:3001
```

Tests: `.venv/Scripts/python -m unittest discover -s tests -v` (they use a throwaway copy of the local DB).

## Deploy

[DEPLOY.md](DEPLOY.md) walks through setting up a new DigitalOcean droplet: MySQL, the app under systemd,
nginx in front (no Apache needed), HTTPS, backups and the cutover from the old server.

The app needs no schema changes or migrations to run on the old database. Everyone has to log in once after the
switch, because the session cookie format changed.

`scripts/manage_user.py` creates a manager (`create <login> <email> <org_key>`) or a super admin
(`create <login> <email> <org_key> --admin`), sets a password (`password <login>`), and changes an existing
user's access (`admin <login>`, `manager <login>`). Super admins can also do all of this from the Users page.

## Layout

| Path | What |
| --- | --- |
| `freehub/views.py` | Controllers, one-for-one with `app/controllers/*.rb` |
| `freehub/models.py` | Business rules from `app/models/*.rb` (validations, name normalization, memberships, hours) |
| `freehub/helpers.py` | Rails-compatible markup: form fields, `error_messages_for`, `:method` links, pagination, date picker |
| `freehub/templates/` | Jinja ports of the HAML views |
| `freehub/summary.py` | Summary report and its chart |
| `public/` | The original static assets, served as Rails served them |

## Deliberate differences from the old app

- **Summary report counts are fixed.** The old report grouped visits by UTC date and overwrote some
  counts, so it undercounted volunteers. For example, it shows 18 visits on Sun Jan 4 2026, while
  that day's visits page lists 40. The new report matches the daily visits pages.
- **The summary chart draws again.** It used Google Image Charts, which was shut down in 2019. It is now inline SVG.
- **Security fixes:** user-entered text is HTML-escaped. People, visits, services and notes can only be
  reached under their own organization's URLs. Report filters can no longer call arbitrary model
  methods. CSRF checks cover AJAX as well as forms.
- **Removed:** the `.xml` API responses and the Google Analytics (Universal Analytics) snippet, which stopped working in 2023.
- **Kept on purpose (legacy quirks):** pages have no DOCTYPE (the CSS relies on quirks mode). The people
  CSV's `yob` column contains the person's tags, as the old export did. The note edit button says "Create".
- Passwords still use the legacy salted-SHA1 scheme, so old and new apps can share the database.
  Upgrading to bcrypt is a sensible follow-up once the old app is retired.
