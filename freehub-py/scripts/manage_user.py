"""Create a user or reset a password from the command line.

    python scripts/manage_user.py create <login> <email> <org_key>   # activated manager of org
    python scripts/manage_user.py password <login>                   # set a new password
    python scripts/manage_user.py admin <login>                      # grant the global admin role

Passwords are read from the FREEHUB_PASSWORD environment variable or prompted for.
Uses DATABASE_URL like the app does.
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import g  # noqa: E402
from sqlalchemy import insert, select  # noqa: E402

from freehub import create_app, models as m  # noqa: E402
from freehub import db as t  # noqa: E402
from freehub.timeutil import utcnow  # noqa: E402


def read_password():
    pw = os.environ.get("FREEHUB_PASSWORD")
    if pw:
        return pw
    pw = getpass.getpass("New password: ")
    if pw != getpass.getpass("Confirm password: "):
        sys.exit("Passwords do not match.")
    return pw


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    app = create_app()
    with app.app_context():
        g.conn = app.extensions["engine"].connect()
        with g.conn.begin():
            cmd = argv[0]
            if cmd == "create" and len(argv) == 4:
                login, email, key = argv[1:]
                org = m.organization_by_key(key)
                if not org:
                    sys.exit(f"No organization with key {key!r}")
                pw = read_password()
                user = m.user_attrs({"name": login, "login": login, "email": email,
                                     "password": pw, "password_confirmation": pw})
                errors = m.save_user(user)
                if errors:
                    sys.exit("; ".join(errors.full_messages()))
                m.update_user_columns(user.id, activated_at=utcnow(), activation_code=None)
                m.grant_manager(user.id, org.id)
                print(f"Created {login} (id {user.id}), manager of {org.name}")
            elif cmd == "password" and len(argv) == 2:
                user = m.find_user_by(login=argv[1])
                if not user:
                    sys.exit("No such user")
                pw = read_password()
                data = m.user_attrs({"password": pw, "password_confirmation": pw}, user)
                errors = m.save_user(data)
                if errors:
                    sys.exit("; ".join(errors.full_messages()))
                print(f"Password updated for {user.login}")
            elif cmd == "admin" and len(argv) == 2:
                user = m.find_user_by(login=argv[1])
                if not user:
                    sys.exit("No such user")
                r = t.roles
                role = g.conn.execute(select(r.c.id).where(r.c.name == "admin", r.c.authorizable_id.is_(None))).first()
                now = utcnow()
                role_id = role[0] if role else g.conn.execute(insert(r).values(
                    name="admin", created_at=now, updated_at=now)).inserted_primary_key[0]
                g.conn.execute(insert(t.roles_users).values(user_id=user.id, role_id=role_id,
                                                            created_at=now, updated_at=now))
                print(f"{user.login} is now an admin")
            else:
                sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
