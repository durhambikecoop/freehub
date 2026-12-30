"""Path helpers mirroring the legacy Rails named routes (config/routes.rb)."""
from urllib.parse import quote

from .helpers import with_query
from .timeutil import today


def _key(org):
    return quote(org["key"] if isinstance(org, dict) else org, safe="")


def root_path():
    return "/"


def organizations_path():
    return "/organizations"


def new_organization_path():
    return "/organizations/new"


def organization_path(org):
    return f"/{_key(org)}"


def edit_organization_path(org):
    return f"/{_key(org)}/edit"


def people_path(org):
    return f"/{_key(org)}/people"


def new_person_path(org):
    return f"/{_key(org)}/people/new"


def person_path(org, pid):
    return f"/{_key(org)}/people/{pid}"


def edit_person_path(org, pid):
    return f"/{_key(org)}/people/{pid}/edit"


def auto_complete_path(org):
    return f"/{_key(org)}/people/auto_complete_for_person_full_name"


def _nested(kind):
    def collection(org, pid, **q):
        return with_query(f"/{_key(org)}/people/{pid}/{kind}", q)

    def new(org, pid, **q):
        return with_query(f"/{_key(org)}/people/{pid}/{kind}/new", q)

    def member(org, pid, id, **q):
        return with_query(f"/{_key(org)}/people/{pid}/{kind}/{id}", q)

    def edit(org, pid, id, **q):
        return with_query(f"/{_key(org)}/people/{pid}/{kind}/{id}/edit", q)

    return collection, new, member, edit


visits_path, new_visit_path, visit_path, edit_visit_path = _nested("visits")
services_path, new_service_path, service_path, edit_service_path = _nested("services")
notes_path, new_note_path, note_path, edit_note_path = _nested("notes")


def sign_in_visit_path(org, pid, id, **q):
    return with_query(f"/{_key(org)}/people/{pid}/visits/{id}/sign_in", q)


def sign_out_visit_path(org, pid, id, **q):
    return with_query(f"/{_key(org)}/people/{pid}/visits/{id}/sign_out", q)


def taggings_path(org, pid):
    return f"/{_key(org)}/people/{pid}/taggings"


def tagging_path(org, pid, id):
    return f"/{_key(org)}/people/{pid}/taggings/{id}"


def tag_path(org, id):
    return f"/{_key(org)}/tags/{id}"


def day_visits_path(org, d):
    return f"/{_key(org)}/visits/{d.year}/{d.month}/{d.day}"


def today_visits_path(org):
    return day_visits_path(org, today())


def reports_path(org):
    return f"/{_key(org)}/reports"


def report_path(org, action, **q):
    return with_query(f"/{_key(org)}/reports/{action}", q)


def users_path():
    return "/users"


def new_user_path():
    return "/users/new"


def user_path(uid):
    return f"/users/{uid}"


def edit_user_path(uid):
    return f"/users/{uid}/edit"


def user_tier_path(uid):
    return f"/users/{uid}/tier"


def user_access_path(uid):
    return f"/users/{uid}/access"


def session_path():
    return "/session"


def new_session_path():
    return "/session/new"


def forgot_path():
    return "/forgot"


def reset_path(code):
    return f"/reset/{quote(code or '', safe='')}"


URLS = {name: obj for name, obj in list(globals().items())
        if callable(obj) and name.endswith("_path")}
