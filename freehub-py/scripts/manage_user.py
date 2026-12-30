"""Create users, set passwords and change access from the command line.

    python scripts/manage_user.py create <login> <email> <org_key>           # activated manager of org
    python scripts/manage_user.py create <login> <email> <org_key> --admin   # activated super admin, home org org_key
    python scripts/manage_user.py password <login>                           # set a new password
    python scripts/manage_user.py admin <login>                              # make an existing user a super admin
    python scripts/manage_user.py manager <login>                            # take away super admin (manager stays)

Passwords are read from the FREEHUB_PASSWORD environment variable or prompted for. Users created here are
activated at once, get no email, and are not asked to change their password.
Uses DATABASE_URL like the app does.
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import g  # noqa: E402

from freehub import create_app, models as m  # noqa: E402
from freehub.timeutil import utcnow  # noqa: E402


def read_password():
    pw = os.environ.get("FREEHUB_PASSWORD")
    if pw:
        return pw
    pw = getpass.getpass("New password: ")
    if pw != getpass.getpass("Confirm password: "):
        sys.exit("Passwords do not match.")
    return pw


def find_user_or_exit(login):
    user = m.find_user_by(login=login)
    if not user:
        sys.exit(f"No user with login {login!r}")
    return user


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    app = create_app()
    with app.app_context():
        g.conn = app.extensions["engine"].connect()
        with g.conn.begin():
            cmd, args = argv[0], argv[1:]
            if cmd == "create" and len(args) in (3, 4) and (len(args) == 3 or args[3] == "--admin"):
                login, email, key = args[:3]
                tier = m.ADMIN if len(args) == 4 else m.MANAGER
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
                m.set_user_tier(user.id, tier, org.id)
                label = "super admin" if tier == m.ADMIN else "manager"
                print(f"Created {login} (id {user.id}), {label} of {org.name}")
            elif cmd == "password" and len(args) == 1:
                user = find_user_or_exit(args[0])
                pw = read_password()
                data = m.user_attrs({"password": pw, "password_confirmation": pw}, user)
                errors = m.save_user(data)
                if errors:
                    sys.exit("; ".join(errors.full_messages()))
                m.set_must_change_password(user.id, False)
                print(f"Password updated for {user.login}")
            elif cmd == "admin" and len(args) == 1:
                user = find_user_or_exit(args[0])
                m.grant_role(user.id, m.ADMIN)
                print(f"{user.login} is now a super admin")
            elif cmd == "manager" and len(args) == 1:
                user = find_user_or_exit(args[0])
                m.revoke_role(user.id, m.ADMIN)
                org = m.user_organization(user)
                where = f"manager of {org.name}" if org else "no longer a super admin, and has no organization"
                print(f"{user.login} is now {where}")
            else:
                sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
