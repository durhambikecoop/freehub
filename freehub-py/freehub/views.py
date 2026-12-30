"""Controllers, ported one-for-one from app/controllers/*.rb."""
from datetime import date, timedelta

from flask import Response, abort, g, redirect, render_template, request, session
from markupsafe import Markup

from . import auth, mail
from . import models as m
from . import urls as u
from .auth import flash, permit, public
from .helpers import HELPERS, nested_params
from .textutil import blank, csv_line, ruby_str
from .timeutil import (
    date_db, parse_date, parse_local_datetime, server_today, to_local, today, utcnow, zone_name,
)

ROUTES = []


def route(rule, controller, action, methods=("GET",)):
    def deco(fn):
        ROUTES.append((rule, list(methods), fn, controller, action))
        return fn
    return deco


def register_views(app):
    for rule, methods, fn, controller, action in ROUTES:
        def make(fn=fn, controller=controller, action=action):
            def view(**kwargs):
                g.controller, g.action = controller, action
                return fn(**kwargs)
            view.public = getattr(fn, "public", False)
            return view
        endpoint = f"{controller}.{action}.{rule}.{'-'.join(methods)}"
        app.add_url_rule(rule, endpoint, make(), methods=methods)

    app.jinja_env.globals.update(HELPERS)
    app.jinja_env.globals.update(u.URLS)
    app.jinja_env.globals.update(
        m=m, g=g, logged_in=auth.logged_in, is_member=auth.is_member, is_admin=auth.is_admin,
        zone_name=zone_name, today=today, server_today=server_today, utcnow=utcnow,
        user_home_path=user_home_path, notable_link=notable_link, user_link=user_link,
        userstamp_labeled_values=userstamp_labeled_values, ruby_str=ruby_str,
        default_title=default_title, timedelta=timedelta,
        service_type_choices=[(st.name, st.id) for st in m.SERVICE_TYPES],
    )
    app.jinja_env.filters["bool"] = lambda v: bool(v)
    from . import timeutil
    for name in ("time_short", "datetime_short", "datetime_long", "date_long", "date_short",
                 "date_db", "time_ago_in_words", "ruby_round"):
        app.jinja_env.globals[name] = getattr(timeutil, name)
    app.jinja_env.trim_blocks = True
    app.jinja_env.lstrip_blocks = True


SINGULAR = {"organizations": "Organization", "people": "Person", "visits": "Visit", "services": "Service",
            "notes": "Note", "sessions": "Session", "users": "User", "reports": "Report", "tags": "Tag",
            "taggings": "Tagging"}


def default_title():
    """Layout title when there's no person or organization: 'Session New' etc."""
    action = " ".join(w.capitalize() for w in g.get("action", "").split("_"))
    return f"{SINGULAR.get(g.get('controller'), '')} {action}"


def render(template, **ctx):
    ctx.setdefault("organization", g.get("organization"))
    ctx.setdefault("person", g.get("person"))
    return render_template(template, **ctx)


# ------------------------------------------------------------- view helpers

def user_home_path(user):
    org = m.user_organization(user)
    return u.organization_path(org) if org else u.user_path(user.id)


def user_link(user_id):
    user = m.find_user(user_id) if user_id else None
    if not user:
        return None
    return HELPERS["link_to"](user.login, u.user_path(user.id))


def userstamp_labeled_values(record):
    lv = HELPERS["labeled_value"]
    from .timeutil import datetime_short
    created = Markup(f"{HELPERS['h'](datetime_short(record.created_at))} by {user_link(record.created_by_id) or ''}")
    updated = Markup(f"{HELPERS['h'](datetime_short(record.updated_at))} by {user_link(record.updated_by_id) or ''}")
    return Markup(lv("Created", created) + lv("Updated", updated))


def notable_label(r):
    from .timeutil import date_long
    if r is None:
        return None
    if r["_type"] == "Visit":
        return f"Visit on {date_long(r.arrived_at) or ''}"
    if r["_type"] == "Person":
        return f"Person named {r.full_name}"
    if r["_type"] == "Service":
        return f"{m.service_type_name(r.service_type_id)} ending {date_long(r.end_date) or ''}"
    return None


def notable_link(note):
    r = m.notable_record(note)
    if r is None:
        return None
    org, person = g.organization, g.person
    link_to = HELPERS["link_to"]
    if r["_type"] == "Visit":
        return link_to(notable_label(r), u.visit_path(org, person.id, r.id))
    if r["_type"] == "Person":
        return link_to(notable_label(r), u.person_path(org, r.id))
    if r["_type"] == "Service":
        return link_to(notable_label(r), u.service_path(org, person.id, r.id))
    return None


def form_dict(name):
    """params[name] from a POSTed form, as a plain dict ('person[first_name]' -> first_name)."""
    out = {}
    prefix = name + "["
    for key in request.form.keys():
        if key.startswith(prefix) and key.endswith("]"):
            out[key[len(prefix):-1]] = request.form.getlist(key)[-1]
    return out


def has_form(name):
    prefix = name + "["
    return any(k.startswith(prefix) for k in request.form.keys())


def destination(default):
    dest = request.values.get("destination")
    if dest and dest.startswith("/") and not dest.startswith("//"):
        return dest
    return default


# ------------------------------------------------------------ organizations

@route("/", "organizations", "index")
@route("/organizations", "organizations", "index")
@public
def organizations_index():
    orgs = m.all_organizations()
    rows = []
    for org in orgs:
        active = m.organization_active(org)
        visits_count = m.organization_visits_count(org)
        if len(orgs) > 4 and (not active or visits_count < 10):
            continue
        rows.append({"org": org, "last_visit": m.organization_last_visit(org),
                     "member_count": m.organization_member_count(org)})
    return render("organizations/index.html", rows=rows)


@route("/organizations/new", "organizations", "new")
@permit("admin")
def organizations_new():
    return render("organizations/new.html", org=m.organization_attrs({}), user=m.Record(),
                  org_errors=None, user_errors=None, organization=None)


@route("/organizations", "organizations", "create", methods=["POST"])
@permit("admin")
def organizations_create():
    org = m.organization_attrs(form_dict("organization"))
    user = m.user_attrs(form_dict("user"))
    org_errors = m.validate_organization(org)
    user_errors = m.validate_user(user) if not org_errors else None
    if not org_errors and not user_errors:
        org["id"] = m.insert_organization(org)
        password = user.get("password")
        m.save_user(user)
        mail.signup_notification(user, password)
        m.grant_role(user.id, m.MANAGER, org.id)
        m.set_must_change_password(user.id, True)
        flash("Organization was successfully created.")
        return redirect(u.organization_path(org))
    return render("organizations/new.html", org=org, user=user, org_errors=org_errors,
                  user_errors=user_errors, organization=None)


def _org_from_id(id):
    org = m.organization_by_id(id)
    if org is None:
        abort(404)
    g.organization = org
    g.timezone_name = org.timezone
    return org


@route("/<organization_key>", "organizations", "show")
@route("/organizations/<int:id>", "organizations", "show")
@public
def organizations_show(organization_key=None, id=None):
    if id is not None:
        _org_from_id(id)
    return _organizations_show()


@permit("member")
def _organizations_show():
    return render("organizations/show.html")


@route("/<organization_key>/edit", "organizations", "edit")
@route("/organizations/<int:id>/edit", "organizations", "edit")
def organizations_edit(organization_key=None, id=None):
    if id is not None:
        _org_from_id(id)
    return _organizations_edit()


@permit("admin")
def _organizations_edit():
    return render("organizations/edit.html", org=g.organization, errors=None)


@route("/<organization_key>", "organizations", "update", methods=["PUT"])
@route("/organizations/<int:id>", "organizations", "update", methods=["PUT"])
def organizations_update(organization_key=None, id=None):
    if id is not None:
        _org_from_id(id)
    return _organizations_update()


@permit("admin")
def _organizations_update():
    org = m.organization_attrs(form_dict("organization"), g.organization)
    errors = m.validate_organization(org, existing_id=org.id)
    if errors:
        return render("organizations/edit.html", org=org, errors=errors)
    m.update_organization(org.id, org)
    flash("Organization was successfully updated.")
    return redirect(u.organization_path(org))


@route("/<organization_key>", "organizations", "destroy", methods=["DELETE"])
@route("/organizations/<int:id>", "organizations", "destroy", methods=["DELETE"])
def organizations_destroy(organization_key=None, id=None):
    if id is not None:
        _org_from_id(id)
    return _organizations_destroy()


@permit("admin")
def _organizations_destroy():
    if g.organization is None:
        abort(404)
    m.destroy_organization(g.organization)
    flash("Organization was successfully removed.")
    return redirect(u.organizations_path())


# ------------------------------------------------------------------- people

def _person_or_404(id):
    person = m.find_person(id, g.organization)
    if person is None:
        abort(404)
    g.person = person
    return person


@route("/<organization_key>/people/<int:id>", "people", "show")
@permit("member")
def people_show(organization_key, id):
    person = _person_or_404(id)
    services = m.person_services(person.id)
    visits = m.paginate(m.person_visits_stmt(person.id), 1, 5)
    visit_notes = m.notes_for("Visit", [v.id for v in visits])
    recent_services = m.paginate(m.person_services_stmt(person.id), 1, 5)
    service_notes = m.notes_for("Service", [s.id for s in recent_services])
    vh, ph = m.volunteer_hours(person.id), m.project_hours(person.id)
    return render("people/show.html",
                  person_type=m.person_type(person, services),
                  membership=m.person_membership(person.id, services),
                  volunteer_hours=vh, project_hours=ph,
                  volunteer_avg=m.monthly_average(vh), project_avg=m.monthly_average(ph),
                  visits=visits, visit_notes=visit_notes,
                  services=recent_services, service_notes=service_notes,
                  notes=m.notes_for_person(person.id, limit=3),
                  notes_count=m.count_notes_for_person(person.id),
                  since=server_today() - timedelta(days=365))


@route("/<organization_key>/people/new", "people", "new")
@permit("member")
def people_new(organization_key):
    return render("people/new.html", record=m.new_person(), errors=None)


@route("/<organization_key>/people", "people", "create", methods=["POST"])
@permit("member")
def people_create(organization_key):
    base = m.new_person()
    base["organization_id"] = g.organization.id
    person = m.person_attrs(form_dict("person"), base)
    errors = m.save_person(person)
    if errors:
        return render("people/new.html", record=person, errors=errors)
    if request.form.get("membership"):
        m.save_service(m.Record(m.new_service(), service_type_id="MEMBERSHIP", paid=True), person)
    if request.form.get("eab"):
        m.save_service(m.Record(m.new_service(), service_type_id="EAB", paid=True), person)
    if request.form.get("visiting"):
        m.save_visit(m.new_visit(), person)
    flash("Person was successfully created.")
    if request.form.get("visiting"):
        return redirect(u.today_visits_path(g.organization))
    return redirect(u.person_path(g.organization, person.id))


@route("/<organization_key>/people/<int:id>/edit", "people", "edit")
@permit("member")
def people_edit(organization_key, id):
    person = _person_or_404(id)
    return render("people/edit.html", record=person, errors=None)


@route("/<organization_key>/people/<int:id>", "people", "update", methods=["PUT"])
@permit("member")
def people_update(organization_key, id):
    original = _person_or_404(id)
    person = m.person_attrs(form_dict("person"), original)
    errors = m.save_person(person)
    if errors:
        return render("people/edit.html", record=person, errors=errors)
    flash("Person was successfully updated.")
    return redirect(u.person_path(g.organization, id))


@route("/<organization_key>/people/<int:id>", "people", "destroy", methods=["DELETE"])
@permit("member")
def people_destroy(organization_key, id):
    _person_or_404(id)
    m.destroy_person(id)
    flash("Person was successfully removed.")
    return redirect(u.organization_path(g.organization))


@route("/<organization_key>/people/auto_complete_for_person_full_name", "people", "auto_complete")
@permit("member")
def people_auto_complete(organization_key):
    name = request.args.get("person[full_name]", "")
    stmt = m.people_for_org_stmt(g.organization).where(
        m.func.lower(m.t.people.c.full_name).like(f"%{name.lower()}%"))
    items = m.paginate(stmt, 1, 15)
    h, org = HELPERS["h"], g.organization
    lis = []
    for p in items:
        li = f'<li class="person" url="{u.person_path(org, p.id)}">{h(p.full_name)}</li>'
        if li not in lis:
            lis.append(li)
    lis.append(f'<li class="add" url="{u.new_person_path(org)}"><b>Add Person</b></li>')
    return "<ul>" + "".join(lis) + "</ul>"


# ------------------------------------------------------------------ visits

def _visit_or_404(id):
    visit = m.find_visit(id, g.person.id)
    if visit is None:
        abort(404)
    return visit


@route("/<organization_key>/people/<int:person_id>/visits", "visits", "index")
@permit("member")
def visits_index(organization_key, person_id):
    page, size = m.page_args(request.args)
    visits = m.paginate(m.person_visits_stmt(person_id), page, 20)
    return render("visits/index.html", visits=visits, notes=m.notes_for("Visit", [v.id for v in visits]))


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>", "visits", "show")
@permit("member")
def visits_show(organization_key, person_id, id):
    visit = _visit_or_404(id)
    return render("visits/show.html", visit=visit, note=m.note_for("Visit", visit.id))


@route("/<organization_key>/people/<int:person_id>/visits/new", "visits", "new")
@permit("member")
def visits_new(organization_key, person_id):
    return render("visits/new.html", visit=m.new_visit(), note=None, errors=None)


@route("/<organization_key>/people/<int:person_id>/visits", "visits", "create", methods=["POST"])
@permit("member")
def visits_create(organization_key, person_id):
    visit = m.visit_attrs(form_dict("visit"), m.new_visit(arrived_at=None, volunteer=None), creating=True)
    note_text = form_dict("note").get("text") if has_form("note") else None
    errors = m.save_visit(visit, g.person)
    if errors:
        return render("visits/new.html", visit=visit, note={"text": note_text}, errors=errors)
    if note_text:
        m.insert_note("Visit", visit.id, note_text)
    flash(f"Visit for {g.person.full_name} was successfully created.")
    return redirect(destination(u.visits_path(g.organization, person_id)))


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>/edit", "visits", "edit")
@permit("member")
def visits_edit(organization_key, person_id, id):
    visit = _visit_or_404(id)
    return render("visits/edit.html", visit=visit, note=m.note_for("Visit", visit.id), errors=None)


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>", "visits", "update", methods=["PUT"])
@permit("member")
def visits_update(organization_key, person_id, id):
    visit = m.visit_attrs(form_dict("visit"), _visit_or_404(id))
    if has_form("note"):
        m.replace_note("Visit", visit.id, form_dict("note").get("text"))
    errors = m.save_visit(visit, g.person)
    if errors:
        return render("visits/edit.html", visit=visit, note=m.note_for("Visit", visit.id), errors=errors)
    flash(f"Visit for {g.person.full_name} was successfully updated.")
    return redirect(destination(u.visit_path(g.organization, person_id, id)))


def _sign(id, field, verb):
    visit = _visit_or_404(id)
    time = request.values.get("time")
    visit[field] = parse_local_datetime(time) if time else utcnow()
    visit = m.visit_attrs(form_dict("visit"), visit)
    errors = m.save_visit(visit, g.person)
    if errors:
        return render("visits/edit.html", visit=visit, note=m.note_for("Visit", visit.id), errors=errors)
    flash(f"{g.person.full_name} was successfully signed {verb}.")
    return redirect(destination(u.visit_path(g.organization, g.person.id, id)))


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>/sign_in", "visits", "sign_in", methods=["PUT"])
@permit("member")
def visits_sign_in(organization_key, person_id, id):
    return _sign(id, "start_at", "in")


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>/sign_out", "visits", "sign_out", methods=["PUT"])
@permit("member")
def visits_sign_out(organization_key, person_id, id):
    return _sign(id, "end_at", "out")


@route("/<organization_key>/people/<int:person_id>/visits/<int:id>", "visits", "destroy", methods=["DELETE"])
@permit("member")
def visits_destroy(organization_key, person_id, id):
    _visit_or_404(id)
    m.destroy_visit(id)
    flash(f"Visit for {g.person.full_name} was successfully removed.")
    return redirect(destination(u.visits_path(g.organization, person_id)))


@route("/<organization_key>/visits/<int:year>/<int:month>/<int:day>", "visits", "day")
@permit("member")
def visits_day(organization_key, year, month, day):
    try:
        the_day = date(year, month, day)
    except ValueError:
        abort(404)
    visits = m.recs(g.conn.execute(m.visits_for_org_stmt(g.organization, the_day, the_day + timedelta(days=1))))
    people = m.people_by_id([v.person_id for v in visits])
    services = {pid: m.person_services(pid) for pid in people}
    types = {pid: m.person_type(p, services[pid]) for pid, p in people.items()}
    groups = {"volunteers": [v for v in visits if v.volunteer], "patrons": [v for v in visits if not v.volunteer]}
    return render("visits/day.html", day=the_day, visits=visits, groups=groups, people=people,
                  person_types=types, notes=m.notes_for("Visit", [v.id for v in visits]),
                  is_today=the_day == today())


# ---------------------------------------------------------------- services

def _service_or_404(id):
    s = m.find_service(id, g.person.id)
    if s is None:
        abort(404)
    return s


@route("/<organization_key>/people/<int:person_id>/services", "services", "index")
@permit("member")
def services_index(organization_key, person_id):
    page, _ = m.page_args(request.args)
    services = m.paginate(m.person_services_stmt(person_id), page, 20)
    return render("services/index.html", services=services, notes=m.notes_for("Service", [s.id for s in services]))


@route("/<organization_key>/people/<int:person_id>/services/<int:id>", "services", "show")
@permit("member")
def services_show(organization_key, person_id, id):
    s = _service_or_404(id)
    return render("services/show.html", service=s, note=m.note_for("Service", s.id))


@route("/<organization_key>/people/<int:person_id>/services/new", "services", "new")
@permit("member")
def services_new(organization_key, person_id):
    return render("services/new.html", service=m.new_service(), note=None, errors=None)


@route("/<organization_key>/people/<int:person_id>/services", "services", "create", methods=["POST"])
@permit("member")
def services_create(organization_key, person_id):
    base = m.Record(id=None, start_date=None, end_date=None, paid=False, volunteered=False, service_type_id=None)
    s = m.service_attrs(form_dict("service"), base, creating=True)
    note_text = form_dict("note").get("text") if has_form("note") else None
    errors = m.save_service(s, g.person)
    if errors:
        return render("services/new.html", service=s, note={"text": note_text}, errors=errors)
    if note_text:
        m.insert_note("Service", s.id, note_text)
    flash("Service was successfully created.")
    return redirect(u.person_path(g.organization, person_id))


@route("/<organization_key>/people/<int:person_id>/services/<int:id>/edit", "services", "edit")
@permit("admin")
def services_edit(organization_key, person_id, id):
    s = _service_or_404(id)
    return render("services/edit.html", service=s, note=m.note_for("Service", s.id), errors=None)


@route("/<organization_key>/people/<int:person_id>/services/<int:id>", "services", "update", methods=["PUT"])
@permit("admin")
def services_update(organization_key, person_id, id):
    s = m.service_attrs(form_dict("service"), _service_or_404(id))
    if has_form("note"):
        m.replace_note("Service", s.id, form_dict("note").get("text"))
    errors = m.save_service(s, g.person)
    if errors:
        return render("services/edit.html", service=s, note=m.note_for("Service", s.id), errors=errors)
    flash("Service was successfully updated.")
    return redirect(u.service_path(g.organization, person_id, id))


@route("/<organization_key>/people/<int:person_id>/services/<int:id>", "services", "destroy", methods=["DELETE"])
@permit("admin")
def services_destroy(organization_key, person_id, id):
    _service_or_404(id)
    m.destroy_service(id)
    flash("Service was successfully removed.")
    return redirect(u.services_path(g.organization, person_id))


# ------------------------------------------------------------------- notes

def _note_or_404(id):
    n = m.find_note(id, g.person.id)
    if n is None:
        abort(404)
    return n


@route("/<organization_key>/people/<int:person_id>/notes", "notes", "index")
@permit("member")
def notes_index(organization_key, person_id):
    return render("notes/index.html", notes=m.notes_for_person(person_id))


@route("/<organization_key>/people/<int:person_id>/notes/<int:id>", "notes", "show")
@permit("member")
def notes_show(organization_key, person_id, id):
    return render("notes/show.html", note=_note_or_404(id))


@route("/<organization_key>/people/<int:person_id>/notes/new", "notes", "new")
@permit("member")
def notes_new(organization_key, person_id):
    return render("notes/new.html", note=m.Record(id=None, text=None), errors=None)


@route("/<organization_key>/people/<int:person_id>/notes", "notes", "create", methods=["POST"])
@permit("member")
def notes_create(organization_key, person_id):
    text = form_dict("note").get("text")
    m.insert_note("Person", person_id, text)
    flash("Note was successfully created.")
    return redirect(u.notes_path(g.organization, person_id))


@route("/<organization_key>/people/<int:person_id>/notes/<int:id>/edit", "notes", "edit")
@permit("admin")
def notes_edit(organization_key, person_id, id):
    return render("notes/edit.html", note=_note_or_404(id), errors=None)


@route("/<organization_key>/people/<int:person_id>/notes/<int:id>", "notes", "update", methods=["PUT"])
@permit("admin")
def notes_update(organization_key, person_id, id):
    note = _note_or_404(id)
    if has_form("note"):
        m.update_note_text(note.id, form_dict("note").get("text"))
    flash("Note was successfully updated.")
    return redirect(u.note_path(g.organization, person_id, id))


@route("/<organization_key>/people/<int:person_id>/notes/<int:id>", "notes", "destroy", methods=["DELETE"])
@permit("admin")
def notes_destroy(organization_key, person_id, id):
    _note_or_404(id)
    m.destroy_note(id)
    flash("Note was successfully removed.")
    return redirect(u.notes_path(g.organization, person_id))


# ------------------------------------------------------------ tags/taggings

def _taggings_partial():
    return render("taggings/_index.html", tag_person=g.person)


@route("/<organization_key>/people/<int:person_id>/taggings", "taggings", "index")
@permit("member")
def taggings_index(organization_key, person_id):
    return _taggings_partial()


@route("/<organization_key>/people/<int:person_id>/taggings", "taggings", "create", methods=["POST"])
@permit("member")
def taggings_create(organization_key, person_id):
    m.add_tag(person_id, request.form.get("id"))
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return _taggings_partial()
    return redirect(u.person_path(g.organization, person_id))


@route("/<organization_key>/people/<int:person_id>/taggings/<int:id>", "taggings", "destroy", methods=["DELETE"])
@permit("member")
def taggings_destroy(organization_key, person_id, id):
    m.remove_tagging(person_id, id)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return _taggings_partial()
    return redirect(u.person_path(g.organization, person_id))


@route("/<organization_key>/tags/<int:id>", "tags", "show")
@permit("member")
def tags_show(organization_key, id):
    tag = m.find_tag(id)
    if tag is None:
        abort(404)
    page, size = m.page_args(request.args)
    people = m.paginate(m.people_tagged_stmt(g.organization, tag.name), page, size)
    info = {}
    for p in people:
        services = m.person_services(p.id)
        info[p.id] = {"last_visit": m.person_last_visit(p.id), "type": m.person_type(p, services),
                      "membership": m.person_membership(p.id, services)}
    return render("tags/show.html", tag=tag, people=people, info=info,
                  all_tags=m.organization_tags(g.organization))


# ----------------------------------------------------------------- reports

def _csv_response(filename, lines):
    body = "\n".join(lines)
    resp = Response(body, mimetype="text/csv")
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _wants_csv(fmt):
    return fmt == "csv" or request.args.get("format") == "csv"


@route("/<organization_key>/reports", "reports", "index")
@route("/<organization_key>/reports/index", "reports", "index")
@permit("member")
def reports_index(organization_key):
    return render("reports/index.html")


def _drop_empty(d):
    return {k: v for k, v in d.items() if v is not None and not (hasattr(v, "__len__") and len(v) == 0)}


@route("/<organization_key>/reports/visits", "reports", "visits")
@route("/<organization_key>/reports/visits.<fmt>", "reports", "visits")
@permit("member")
def reports_visits(organization_key, fmt=None):
    params = nested_params(request.args, "report")
    if params is not None:
        report = _drop_empty({"after": params.get("after"), "before": params.get("before")})
    else:
        report = {"after": server_today(), "before": server_today() + timedelta(days=1)}
    stmt = m.report_visits_stmt(g.organization, parse_date(report.get("after")), parse_date(report.get("before")))
    org = g.organization
    if _wants_csv(fmt):
        visits = m.recs(g.conn.execute(stmt))
        people = m.people_by_id([v.person_id for v in visits])
        notes = m.notes_for("Visit", [v.id for v in visits])
        lines = [csv_line(["person_id", "first_name", "last_name", "email", "email_opt_out", "phone",
                           "postal_code", "arrived_at", "start_at", "end_at", "staff", "member", "volunteer", "note"])]
        for v in visits:
            p = people.get(v.person_id) or m.Record()
            note = notes.get(v.id)
            lines.append(csv_line([
                p.id, p.first_name, p.last_name, p.email, p.email_opt_out, p.phone, p.postal_code,
                to_local(v.arrived_at).strftime("%Y-%m-%d %H:%M") if v.arrived_at else None,
                to_local(v.start_at).strftime("%H:%M") if v.start_at else None,
                to_local(v.end_at).strftime("%H:%M") if v.end_at else None,
                bool(v.staff), bool(v.member), bool(v.volunteer), note.text if note else None]))
        return _csv_response(f"{org.key}_visits_{ruby_str(report.get('after'))}_{ruby_str(report.get('before'))}.csv",
                             lines)
    page, size = m.page_args(request.args)
    visits = m.paginate(stmt, page, size)
    return render("reports/visits.html", report=report, visits=visits, params=params,
                  people=m.people_by_id([v.person_id for v in visits]),
                  notes=m.notes_for("Visit", [v.id for v in visits]))


@route("/<organization_key>/reports/services", "reports", "services")
@route("/<organization_key>/reports/services.<fmt>", "reports", "services")
@permit("member")
def reports_services(organization_key, fmt=None):
    params = nested_params(request.args, "report")
    if params is not None:
        types = params.get("for_service_types") or []
        if isinstance(types, str):
            types = [types]
        report = _drop_empty({"end_after": params.get("end_after"), "end_before": params.get("end_before"),
                              "for_service_types": types})
    else:
        d = today()
        first = d.replace(day=1)
        next_first = (first + timedelta(days=32)).replace(day=1)
        report = {"end_after": first, "end_before": next_first,
                  "for_service_types": [st.id for st in m.SERVICE_TYPES]}
    stmt = m.report_services_stmt(g.organization, parse_date(report.get("end_after")),
                                  parse_date(report.get("end_before")), report.get("for_service_types"))
    org = g.organization
    if _wants_csv(fmt):
        services = m.recs(g.conn.execute(stmt))
        people = m.people_by_id([s.person_id for s in services])
        notes = m.notes_for("Service", [s.id for s in services])
        lines = [csv_line(["first_name", "last_name", "email", "email_opt_out", "phone", "postal_code",
                           "service_type_id", "start_date", "end_date", "volunteered", "paid", "note"])]
        for s in services:
            p = people.get(s.person_id) or m.Record()
            note = notes.get(s.id)
            lines.append(csv_line([p.first_name, p.last_name, p.email, p.email_opt_out, p.phone, p.postal_code,
                                   s.service_type_id, date_db(s.start_date), date_db(s.end_date),
                                   s.volunteered, s.paid, note.text if note else None]))
        return _csv_response(f"{org.key}_services_{ruby_str(report.get('end_after'))}_"
                             f"{ruby_str(report.get('end_before'))}.csv", lines)
    page, size = m.page_args(request.args)
    services = m.paginate(stmt, page, size)
    return render("reports/services.html", report=report, services=services, params=params,
                  service_types=m.SERVICE_TYPES,
                  people=m.people_by_id([s.person_id for s in services]),
                  notes=m.notes_for("Service", [s.id for s in services]))


@route("/<organization_key>/reports/people", "reports", "people")
@route("/<organization_key>/reports/people.<fmt>", "reports", "people")
@permit("member")
def reports_people(organization_key, fmt=None):
    params = nested_params(request.args, "report")
    if params is not None:
        report = {k: params.get(k) for k in ("matching_name", "is_staff", "after", "before")}
        if report.get("matching_name") and len(report["matching_name"]) < 3:
            report.pop("matching_name")
        if report.get("is_staff") == "all":
            report.pop("is_staff")
        report = _drop_empty(report)
    else:
        report = {"after": server_today(), "before": server_today() + timedelta(days=1)}
    stmt = m.report_people_stmt(g.organization, parse_date(report.get("after")), parse_date(report.get("before")),
                                report.get("matching_name"), report.get("is_staff"))
    org = g.organization
    if _wants_csv(fmt):
        people = m.recs(g.conn.execute(stmt))
        lines = [csv_line(["first_name", "last_name", "staff", "email", "email_opt_out", "phone", "postal_code",
                           "street1", "street2", "city", "state", "postal_code", "country", "yob", "created_at",
                           "membership_expires_on"])]
        for p in people:
            membership = m.person_membership(p.id)
            tags = ", ".join(sorted(t.name for t in m.person_tags(p.id)))
            # Matches the legacy export exactly: the "yob" column holds the person's tags.
            lines.append(csv_line([p.first_name, p.last_name, p.staff, p.email, p.email_opt_out, p.phone,
                                   p.postal_code, p.street1, p.street2, p.city, p.state, p.postal_code, p.country,
                                   tags, p.created_at.strftime("%Y-%m-%d %H:%M:%S") if p.created_at else None,
                                   date_db(membership.end_date) if membership else None]))
        return _csv_response(f"{org.key}_people_{ruby_str(report.get('after'))}_{ruby_str(report.get('before'))}.csv",
                             lines)
    page, size = m.page_args(request.args)
    people = m.paginate(stmt, page, size)
    return render("reports/people.html", report=report, people=people, params=params)


@route("/<organization_key>/reports/summary", "reports", "summary")
@permit("member")
def reports_summary(organization_key):
    from .summary import VisitsSummary, chart_svg
    params = nested_params(request.args, "criteria")
    if params is None:
        criteria = {"from": date(today().year, 1, 1)}
    else:
        criteria = _drop_empty({"from": params.get("from"), "to": params.get("to")})
    report = VisitsSummary(g.organization, parse_date(criteria.get("from")), parse_date(criteria.get("to")))
    return render("reports/summary.html", criteria=criteria, report=report,
                  chart=chart_svg(report.weeks) if report.days else None)


# ----------------------------------------------------------------- sessions

@route("/session/new", "sessions", "new")
@public
def sessions_new():
    return render("sessions/new.html")


@route("/session", "sessions", "create", methods=["POST"])
@public
def sessions_create():
    user = m.authenticate(request.form.get("login"), request.form.get("password"))
    auth.set_current_user(user)
    if user:
        if request.form.get("remember_me") == "1":
            token, expires = m.remember_me(user)
            g.set_auth_cookie = (token, expires)
        flash("Logged in successfully")
        if m.must_change_password(user):
            return redirect(u.edit_user_path(user.id))
        return auth.redirect_back_or_default(user_home_path(user))
    flash("Log in failed")
    return render("sessions/new.html")


@route("/session", "sessions", "destroy", methods=["DELETE"])
@public
def sessions_destroy():
    if auth.logged_in():
        m.forget_me(g.current_user)
    g.set_auth_cookie = "delete"
    session.clear()
    g.current_user = None
    flash("You have been logged out.")
    return auth.redirect_back_or_default("/")


# -------------------------------------------------------------------- users

def _resolve_user(id):
    user = m.find_user(id)
    if user is None:
        abort(404)
    g.user = user
    g.organization = m.user_organization(user)
    if g.organization:
        g.timezone_name = g.organization.timezone
    return user


def _tier_choices():
    return [(label, value) for label, value in m.TIERS]


def _org_choices():
    return [(org.name, org.id) for org in m.all_organizations()]


@route("/users", "users", "index")
@permit("admin")
def users_index():
    users = m.all_users()
    rows = [{"user": user, "tier": m.user_tier(user), "org": m.user_organization(user)} for user in users]
    return render("users/index.html", rows=rows, users=users, tier_choices=_tier_choices(),
                  org_choices=_org_choices())


def _new_user_form(user, errors):
    return render("users/new.html", user=user, errors=errors, tier_choices=_tier_choices(),
                  org_choices=_org_choices())


@route("/users/new", "users", "new")
@permit("admin")
def users_new():
    orgs = m.all_organizations()
    return _new_user_form(m.Record(tier=m.MANAGER, organization_id=orgs[0].id if orgs else None), None)


@route("/users", "users", "create", methods=["POST"])
@permit("admin")
def users_create():
    form = form_dict("user")
    user = m.user_attrs(form)
    tier = form.get("tier") if form.get("tier") in (m.ADMIN, m.MANAGER) else m.MANAGER
    org = m.organization_by_id(form.get("organization_id"))
    user.update(tier=tier, organization_id=org.id if org else None)
    errors = m.save_user(user)
    if not errors and org is None:
        errors.add("organization_id", "can't be blank")
    if errors:
        return _new_user_form(user, errors)
    mail.signup_notification(user, user.get("password"))
    m.set_user_tier(user.id, tier, org.id)
    m.set_must_change_password(user.id, True)
    flash("User was successfully created.")
    return redirect(u.users_path())


@route("/users/<int:id>/tier", "users", "tier", methods=["PUT"])
@permit("admin")
def users_tier(id):
    user = _resolve_user(id)
    form = form_dict("user")
    tier = form.get("tier")
    org = m.user_organization(user) or m.organization_by_id(form.get("organization_id"))
    if user.id == g.current_user.id:
        flash("You can't change your own access.")
    elif tier not in (m.ADMIN, m.MANAGER) or org is None:
        flash("Choose a tier and an organization.")
    else:
        m.set_user_tier(user.id, tier, org.id)
        flash(f"{user.login} is now {dict((v, k) for k, v in m.TIERS)[tier].lower()}.")
    return redirect(u.users_path())


@route("/users/<int:id>/access", "users", "remove_access", methods=["DELETE"])
@permit("admin")
def users_remove_access(id):
    user = _resolve_user(id)
    if user.id == g.current_user.id:
        flash("You can't remove your own access.")
    else:
        m.remove_access(user.id)
        flash(f"{user.login} no longer has access.")
    return redirect(u.users_path())


@route("/users/<int:id>", "users", "show")
def users_show(id):
    return render("users/show.html", user=_resolve_user(id))


@route("/users/<int:id>/edit", "users", "edit")
def users_edit(id):
    _resolve_user(id)
    return _users_edit()


@permit("owner")
def _users_edit():
    return render("users/edit.html", user=g.user, errors=None)


@route("/users/<int:id>", "users", "update", methods=["PUT"])
def users_update(id):
    _resolve_user(id)
    return _users_update()


@permit("owner")
def _users_update():
    user = m.user_attrs(form_dict("user"), g.user)
    must_change = m.must_change_password(g.user) and g.user.id == g.current_user.id
    if must_change and blank(user.get("password")):
        errors = m.validate_user(user)
        errors.add("password", "must be changed before you continue")
    else:
        errors = m.save_user(user)
    if errors:
        return render("users/edit.html", user=user, errors=errors)
    if must_change:
        m.set_must_change_password(user.id, False)
    flash("User was successfully updated.")
    return redirect(u.user_path(user.id))


@route("/users/<int:id>", "users", "destroy", methods=["DELETE"])
def users_destroy(id):
    _resolve_user(id)
    return _users_destroy()


@permit("owner")
def _users_destroy():
    m.destroy_user(g.user.id)
    return redirect(u.users_path())


@route("/activate/<activation_code>", "users", "activate")
@public
def users_activate(activation_code):
    user = m.find_user_by(activation_code=activation_code) if not blank(activation_code) else None
    auth.set_current_user(user)
    if user and user.activation_code is not None:
        m.update_user_columns(user.id, activated_at=utcnow(), activation_code=None)
        mail.activation(user)
        flash("Signup complete!")
        return redirect(user_home_path(user))
    return redirect(u.root_path())


@route("/forgot", "users", "forgot", methods=["GET", "POST"])
@public
def users_forgot():
    if request.method == "POST":
        email = form_dict("user").get("email") or ""
        user = m.find_user_by(email=email)
        if user:
            code = m.random_code()
            m.update_user_columns(user.id, reset_code=code)
            user.reset_code = code
            mail.forgot_password(user)
            flash(f"Reset code sent to {user.email}")
            return redirect(u.new_session_path())
        flash(f"{email} does not exist in system")
        return render("users/forgot.html", user=m.Record(email=email))
    return render("users/forgot.html", user=m.Record())


@route("/reset/<reset_code>", "users", "reset", methods=["GET", "POST"])
@public
def users_reset(reset_code):
    user = m.find_user_by(reset_code=reset_code)
    if user is None:
        abort(404)
    if request.method == "POST":
        form = form_dict("user")
        data = m.user_attrs({"password": form.get("password", ""),
                             "password_confirmation": form.get("password_confirmation", "")}, user)
        errors = m.save_user(data)
        if errors:
            return render("users/reset.html", user=user, errors=errors, reset_code=reset_code)
        m.update_user_columns(user.id, reset_code=None)
        m.set_must_change_password(user.id, False)
        mail.reset_password(user)
        auth.set_current_user(m.find_user(user.id))
        flash(f"Password reset successfully for {user.email}")
        return redirect(u.user_path(user.id))
    return render("users/reset.html", user=user, errors=None, reset_code=reset_code)
