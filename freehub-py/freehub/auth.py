"""Authentication (restful_authentication), authorization (`permit`) and flash."""
import base64
import hmac
from datetime import timezone
from functools import wraps

from flask import g, jsonify, redirect, request, session

from . import models as m
from .timeutil import utcnow
from .urls import new_session_path

AUTH_COOKIE = "auth_token"


# --------------------------------------------------------------------- flash
# Rails flash semantics: a message set during request N is visible in request N
# (if it renders) and in request N+1, then discarded.

def load_flash():
    g.flash = dict(session.pop("flash", {}) or {})
    g.flash_next = {}


def flash(message, key="notice"):
    g.flash[key] = message
    g.flash_next[key] = message


def save_flash(response):
    if getattr(g, "flash_next", None):
        session["flash"] = g.flash_next
    return response


# --------------------------------------------------------------- current user

def set_current_user(user):
    g.current_user = user
    if user:
        session["user_id"] = user.id
    else:
        session.pop("user_id", None)


def load_current_user():
    g.current_user = None
    g.set_auth_cookie = None
    user = None
    if session.get("user_id"):
        user = m.find_user(session["user_id"])
    if user is None:
        user = _login_from_basic_auth()
    if user is None:
        user = _login_from_cookie()
    g.current_user = user
    if user:
        session["user_id"] = user.id


def _login_from_basic_auth():
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("basic "):
        return None
    try:
        login, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except Exception:
        return None
    return m.authenticate(login, password)


def _login_from_cookie():
    token = request.cookies.get(AUTH_COOKIE)
    if not token:
        return None
    user = m.find_user_by(remember_token=token)
    if user and user.remember_token_expires_at and utcnow() < user.remember_token_expires_at:
        token, expires = m.remember_me(user)
        g.set_auth_cookie = (token, expires)
        return user
    return None


def apply_auth_cookie(response):
    value = getattr(g, "set_auth_cookie", None)
    if value == "delete":
        response.delete_cookie(AUTH_COOKIE)
    elif value:
        token, expires = value
        response.set_cookie(AUTH_COOKIE, token, expires=expires.replace(tzinfo=timezone.utc), httponly=True)
    return response


def logged_in():
    return g.get("current_user") is not None


# ---------------------------------------------------------------------- csrf

def verify_csrf():
    """protect_from_forgery: on failure, reset the session (Rails 2.3.11+ behavior)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True
    expected = session.get("_csrf_token")
    sent = request.form.get("authenticity_token") or request.headers.get("X-CSRF-Token")
    if expected and sent and hmac.compare_digest(str(expected), str(sent)):
        return True
    session.clear()
    g.set_auth_cookie = "delete"
    return False


# ------------------------------------------------------------- authorization

def is_admin(user=None):
    return m.user_is_admin(user if user is not None else g.get("current_user"))


def is_member(org=None):
    """Manager or super admin access to the organization."""
    user = g.get("current_user")
    org = org if org is not None else g.get("organization")
    return bool(user) and (m.user_is_admin(user) or m.user_member_of(user, org))


def store_location():
    session["return_to"] = request.full_path.rstrip("?")


def access_denied():
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        resp = jsonify(error="authentication required")
        resp.status_code = 401
        resp.headers["WWW-Authenticate"] = 'Basic realm="Web Password"'
        return resp
    store_location()
    return redirect(new_session_path())


def permission_denied():
    if logged_in():
        flash("Permission denied. You cannot access the requested page.")
    else:
        flash("Login is required to access the requested page.")
    return redirect(new_session_path())


def redirect_back_or_default(default):
    target = session.pop("return_to", None) or default
    if not target.startswith("/") or target.startswith("//"):
        target = default
    return redirect(target)


# ----------------------------------------------------------------- decorators

def public(view):
    """skip_before_filter :login_required"""
    view.public = True
    return view


def permit(rule):
    """Who may use a view. Super admins may use every view; otherwise
    "member": manager of the request's organization, "owner": the user the URL is about,
    "admin": super admins only."""
    def decorate(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not _permitted(rule):
                return permission_denied()
            return view(*args, **kwargs)
        return wrapper
    return decorate


def _permitted(rule):
    user = g.get("current_user")
    if not user:
        return False
    if m.user_is_admin(user):
        return True
    if rule == "member":
        return m.user_member_of(user, g.get("organization"))
    if rule == "owner":
        target = g.get("user")
        return target is not None and target.id == user.id
    return False
