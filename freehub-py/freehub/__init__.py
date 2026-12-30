"""Freehub: member and visit tracking for community bike shops.

A Python/Flask rewrite of the legacy Rails 2.3 application, running on the same database.
"""
import io
import os
from datetime import timedelta
from urllib.parse import parse_qs

from flask import Flask, abort, g, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import safe_join

from . import auth, models, urls
from .db import make_engine

HERE = os.path.dirname(os.path.abspath(__file__))


class MethodOverrideMiddleware:
    """Rails-style `_method` form parameter (PUT/DELETE via POST)."""

    def __init__(self, app):
        self.app = app

    def __call__(self, environ, start_response):
        if environ.get("REQUEST_METHOD") == "POST" and \
                environ.get("CONTENT_TYPE", "").startswith("application/x-www-form-urlencoded"):
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            body = environ["wsgi.input"].read(length) if length else b""
            environ["wsgi.input"] = io.BytesIO(body)
            values = parse_qs(body.decode("utf-8", "replace")).get("_method")
            if values and values[0].upper() in ("PUT", "DELETE"):
                environ["REQUEST_METHOD"] = values[0].upper()
        q = parse_qs(environ.get("QUERY_STRING", "")).get("_method")
        if environ.get("REQUEST_METHOD") == "POST" and q and q[0].upper() in ("PUT", "DELETE"):
            environ["REQUEST_METHOD"] = q[0].upper()
        return self.app(environ, start_response)


def create_app(config=None):
    app = Flask(__name__, static_folder=None, template_folder=os.path.join(HERE, "templates"))
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE_URL=os.environ.get("DATABASE_URL",
                                    "sqlite:///" + os.path.join(HERE, "..", "instance", "freehub.sqlite3")),
        SITE_URL=os.environ.get("SITE_URL", "http://localhost:3000"),
        PUBLIC_DIR=os.environ.get("PUBLIC_DIR", os.path.join(HERE, "..", "public")),
        MAIL_FROM=os.environ.get("MAIL_FROM", "freehub@bikekitchen.org"),
        MAIL_TRANSPORT=os.environ.get("MAIL_TRANSPORT", "log"),
        SENDMAIL_PATH=os.environ.get("SENDMAIL_PATH", "/usr/sbin/sendmail"),
        SMTP_HOST=os.environ.get("SMTP_HOST", "localhost"),
        SMTP_PORT=os.environ.get("SMTP_PORT", "25"),
        SMTP_USER=os.environ.get("SMTP_USER", ""),
        SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD", ""),
        SMTP_STARTTLS=os.environ.get("SMTP_STARTTLS", "") not in ("", "0", "false"),
        SESSION_COOKIE_NAME="_freehub_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "") not in ("", "0", "false"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
    )
    if config:
        app.config.update(config)

    app.url_map.strict_slashes = False
    app.wsgi_app = MethodOverrideMiddleware(app.wsgi_app)
    app.extensions["engine"] = make_engine(app.config["DATABASE_URL"])

    from .views import register_views
    register_views(app)

    @app.before_request
    def serve_public_files():
        # Like Rails, files under public/ take precedence over routes.
        if request.method in ("GET", "HEAD") and request.path != "/":
            path = safe_join(app.config["PUBLIC_DIR"], request.path.lstrip("/"))
            if path and os.path.isfile(path):
                g.static = True
                return send_from_directory(app.config["PUBLIC_DIR"], request.path.lstrip("/"), max_age=3600)

    @app.before_request
    def pipeline():
        if g.get("static"):
            return None
        g.conn = app.extensions["engine"].connect()
        g.conn.begin()
        auth.load_flash()
        csrf_ok = auth.verify_csrf()
        if csrf_ok:
            auth.load_current_user()
        else:
            g.current_user = None
            g.set_auth_cookie = "delete"

        view = app.view_functions.get(request.endpoint)
        args = request.view_args or {}
        g.organization = None
        g.person = None
        g.timezone_name = None
        if "organization_key" in args:
            g.organization = models.organization_by_key(args["organization_key"])
        if g.organization:
            g.timezone_name = g.organization.timezone
        if view is not None and not getattr(view, "public", False) and not auth.logged_in():
            return auth.access_denied()
        user = g.get("current_user")
        if view is not None and user and models.must_change_password(user):
            controller, action = (request.endpoint.split(".") + ["", ""])[:2]
            own_account = controller == "users" and action in ("edit", "update") and args.get("id") == user.id
            if not own_account and controller != "sessions":
                auth.flash("Please choose a new password before you continue.")
                return redirect(urls.edit_user_path(user.id))
        if "person_id" in args:
            if g.organization is None:
                return auth.permission_denied()
            g.person = models.find_person(args["person_id"], g.organization)
            if g.person is None:
                abort(404)
        return None

    @app.after_request
    def finish(response):
        if g.get("static"):
            return response
        auth.save_flash(response)
        auth.apply_auth_cookie(response)
        return response

    @app.teardown_request
    def close_db(exc):
        conn = g.pop("conn", None)
        if conn is None:
            return
        try:
            if exc is None and conn.in_transaction():
                conn.commit()
            elif conn.in_transaction():
                conn.rollback()
        finally:
            conn.close()

    def public_page(name, status):
        path = os.path.join(app.config["PUBLIC_DIR"], name)
        with open(path, encoding="utf-8") as f:
            return f.read(), status, {"Content-Type": "text/html; charset=utf-8"}

    @app.errorhandler(404)
    def not_found(e):
        return public_page("404.html", 404)

    @app.errorhandler(422)
    def unprocessable(e):
        return public_page("422.html", 422)

    @app.errorhandler(Exception)
    def server_error(e):
        if isinstance(e, HTTPException):
            return e
        conn = g.get("conn")
        if conn is not None and conn.in_transaction():
            conn.rollback()
        app.logger.exception("Unhandled error")
        if app.debug or app.testing:
            raise e
        return public_page("500.html", 500)

    return app
