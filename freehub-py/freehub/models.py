"""Domain logic, ported from the legacy ActiveRecord models.

Rows are returned as `Record`s (dicts with attribute access). All SQL is
SQLAlchemy Core, so it runs on both MySQL and SQLite.
"""
import hashlib
import random
import re
import time
from datetime import date, datetime, timedelta

from flask import g
from sqlalchemy import and_, delete, func, insert, or_, select, update

from . import db as t
from .textutil import blank, humanize, ruby_downcase, ruby_upcase, titleize
from .timeutil import (
    local_midnight_utc, ruby_round, server_today, to_local, today, utc_midnight,
    utcnow, ZONE_MAP,
)


class Record(dict):
    """A row with attribute access; missing attributes read as None."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            return None

    def __setattr__(self, name, value):
        self[name] = value

    @property
    def is_new(self):
        return self.get("id") is None


def rec(row):
    return Record(row._mapping) if row is not None else None


def recs(rows):
    return [Record(r._mapping) for r in rows]


def conn():
    return g.conn


def current_user_id():
    user = getattr(g, "current_user", None)
    return user.id if user else None


def to_bool(value):
    """ActiveRecord 2.3 boolean typecast."""
    if value is True or value == 1:
        return True
    if value is None:
        return None
    return bool(re.match(r"^(t|true|1)$", str(value), re.I))


def _blank_to_none(value):
    if value is None:
        return None
    if isinstance(value, str) and value == "":
        return None
    return value


class Errors:
    """Ordered validation errors, like ActiveRecord::Errors."""

    def __init__(self):
        self.items = []  # (attribute, message)

    def add(self, attr, message):
        self.items.append((attr, message))

    def on(self, attr):
        return [m for a, m in self.items if a == attr]

    def __bool__(self):
        return bool(self.items)

    def __len__(self):
        return len(self.items)

    def full_messages(self):
        out = []
        for attr, msg in self.items:
            out.append(msg if attr == "base" else f"{humanize(attr)} {msg}")
        return out


# --------------------------------------------------------------- pagination

class Page:
    """Equivalent of paginating_find's PagingEnumerator."""

    def __init__(self, items, page, size, total):
        self.items = items
        self.page = page
        self.page_size = size
        self.size = total
        self.first_page = 1
        if total == 0 or size == 0:
            self.page_count = 1
        else:
            q, r = divmod(total, size)
            self.page_count = q if r == 0 else q + 1
        self.last_page = self.page_count

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return len(self.items)

    @property
    def empty(self):
        return self.size == 0

    @property
    def next_page(self):
        return None if self.page >= self.page_count else self.page + 1

    @property
    def previous_page(self):
        return None if self.page == self.first_page else self.page - 1

    @property
    def has_next(self):
        return self.next_page is not None

    @property
    def has_previous(self):
        return self.previous_page is not None


def page_args(args, size=20):
    """Read ?page= and ?size= like acts_as_paginated's paginate(params)."""
    def to_i(v, default):
        try:
            return int(str(v).strip().split(".")[0])
        except (TypeError, ValueError):
            return default if v is None else 0
    page = to_i(args.get("page"), 1) if args.get("page") is not None else 1
    if page <= 0:
        page = 1
    if args.get("size") is not None:
        size = max(to_i(args.get("size"), size), 1)
    return page, size


def paginate(stmt, page=1, size=20):
    total = conn().execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar()
    items = recs(conn().execute(stmt.limit(size).offset((page - 1) * size)))
    return Page(items, page, size, total)


# ------------------------------------------------------------- service type

class ServiceType:
    def __init__(self, id, name, description):
        self.id, self.name, self.description = id, name, description


SERVICE_TYPES = [
    ServiceType("MEMBERSHIP", "Membership", "Membership for this shop."),
    ServiceType("EAB", "Earn a Bike/Digging Rights",
                "One of everything you can find in the shop to build or fix one bike."),
    ServiceType("CLASS", "Class", "Membership for this shop."),
]


def service_type(type_id):
    key = str(type_id or "").upper()
    for st in SERVICE_TYPES:
        if st.id == key:
            return st
    return None


def service_type_name(type_id):
    st = service_type(type_id)
    return st.name if st else ""


# ------------------------------------------------------------ organizations

def organization_by_key(key):
    if key is None:
        return None
    return rec(conn().execute(select(t.organizations).where(t.organizations.c.key == key)).first())


def organization_by_id(org_id):
    return rec(conn().execute(select(t.organizations).where(t.organizations.c.id == org_id)).first())


def all_organizations():
    return recs(conn().execute(select(t.organizations).order_by(t.organizations.c.name.asc())))


def organization_member_count(org):
    p, s = t.people, t.services
    stmt = (select(func.count()).select_from(s.join(p, s.c.person_id == p.c.id))
            .where(p.c.organization_id == org.id,
                   s.c.end_date > server_today() - timedelta(days=1),
                   s.c.service_type_id == "MEMBERSHIP"))
    return conn().execute(stmt).scalar()


def organization_visits_count(org):
    p, v = t.people, t.visits
    return conn().execute(select(func.count()).select_from(v.join(p, v.c.person_id == p.c.id))
                          .where(p.c.organization_id == org.id)).scalar()


def organization_last_visit(org):
    p, v = t.people, t.visits
    return rec(conn().execute(select(v).select_from(v.join(p, v.c.person_id == p.c.id))
                              .where(p.c.organization_id == org.id)
                              .order_by(v.c.arrived_at.desc()).limit(1)).first())


def organization_active(org):
    last = organization_last_visit(org)
    if not last or last.arrived_at is None:
        return False
    return last.arrived_at > utcnow() - timedelta(days=30)


def organization_tags(org):
    tg, tgs, p = t.tags, t.taggings, t.people
    stmt = (select(tg.c.id, tg.c.name).distinct()
            .select_from(tg.join(tgs, tgs.c.tag_id == tg.c.id).join(p, tgs.c.taggable_id == p.c.id))
            .where(tgs.c.taggable_type == "Person", tgs.c.context == "tags",
                   p.c.organization_id == org.id))
    rows = recs(conn().execute(stmt))
    return sorted(rows, key=lambda r: (r.name or "").lower())


def validate_organization(attrs, existing_id=None):
    e = Errors()
    for f in ("name", "key", "timezone"):
        if blank(attrs.get(f)):
            e.add(f, "can't be blank")
    name, key = attrs.get("name") or "", attrs.get("key") or ""
    if not e.on("name"):
        if len(name) < 3:
            e.add("name", "is too short (minimum is 3 characters)")
        elif len(name) > 40:
            e.add("name", "is too long (maximum is 40 characters)")
    if not e.on("key"):
        o = t.organizations
        stmt = select(o.c.id).where(o.c.key == key)
        if existing_id:
            stmt = stmt.where(o.c.id != existing_id)
        if conn().execute(stmt).first():
            e.add("key", "has already been taken")
    if not e.on("key"):
        if len(key) < 3:
            e.add("key", "is too short (minimum is 3 characters)")
        elif len(key) > 20:
            e.add("key", "is too long (maximum is 20 characters)")
    if not e.on("key") and not re.match(r"\A\w+\Z", key, re.ASCII):
        e.add("key", "is invalid")
    if not e.on("timezone") and attrs.get("timezone") not in ZONE_MAP:
        e.add("timezone", "is invalid")
    return e


ORG_FIELDS = ("name", "key", "timezone", "location")


def organization_attrs(form, base=None):
    data = Record(base or {"timezone": "Pacific Time (US & Canada)"})
    for f in ORG_FIELDS:
        if f in form:
            data[f] = form[f]
    return data


def insert_organization(data):
    now = utcnow()
    values = {f: data.get(f) for f in ORG_FIELDS}
    values.update(created_at=now, updated_at=now)
    return conn().execute(insert(t.organizations).values(**values)).inserted_primary_key[0]


def update_organization(org_id, data):
    values = {f: data.get(f) for f in ORG_FIELDS}
    values["updated_at"] = utcnow()
    conn().execute(update(t.organizations).where(t.organizations.c.id == org_id).values(**values))


def destroy_organization(org):
    for pid in conn().execute(select(t.people.c.id).where(t.people.c.organization_id == org.id)).scalars().all():
        destroy_person(pid)
    conn().execute(delete(t.organizations).where(t.organizations.c.id == org.id))


# ------------------------------------------------------------------- people

PERSON_FIELDS = ("first_name", "last_name", "street1", "street2", "city", "state",
                 "postal_code", "country", "email", "email_opt_out", "phone", "staff", "yob")


def find_person(person_id, org=None):
    try:
        pid = int(person_id)
    except (TypeError, ValueError):
        return None
    stmt = select(t.people).where(t.people.c.id == pid)
    if org is not None:
        stmt = stmt.where(t.people.c.organization_id == org.id)
    return rec(conn().execute(stmt).first())


def new_person():
    return Record(id=None, country="US", email_opt_out=False, staff=False)


def people_for_org_stmt(org):
    return (select(t.people).where(t.people.c.organization_id == org.id)
            .order_by(func.lower(t.people.c.full_name).asc(), t.people.c.id.asc()))


def person_attrs(form, base):
    """Mass-assign form values onto a person record (like update_attributes)."""
    data = Record(base)
    data["_yob_raw"] = base.get("yob")
    for f in PERSON_FIELDS:
        if f not in form:
            continue
        v = form[f]
        if f in ("email_opt_out", "staff"):
            data[f] = to_bool(v)
        elif f == "yob":
            data["_yob_raw"] = v
            s = str(v).strip() if v is not None else ""
            data[f] = int(s) if re.match(r"^[+-]?\d+$", s) else (None if s == "" else 0)
        else:
            data[f] = v
    return data


def validate_person(data):
    e = Errors()
    for f in ("first_name", "last_name", "email"):  # before_validation :trim_attributes
        if not blank(data.get(f)):
            data[f] = data[f].strip()
    if blank(data.get("first_name")):
        e.add("first_name", "can't be blank")
    if data.get("organization_id") is None:
        e.add("organization_id", "can't be blank")
    email = data.get("email")
    if not blank(email):
        p = t.people
        stmt = select(p.c.id).where(func.lower(p.c.email) == email.lower(),
                                    p.c.organization_id == data.get("organization_id"))
        if data.get("id"):
            stmt = stmt.where(p.c.id != data["id"])
        if conn().execute(stmt).first():
            e.add("email", "has already been taken")
    for f in ("first_name", "last_name", "street1", "street2", "city", "state", "postal_code", "country"):
        v = data.get(f)
        if not blank(v) and len(v) > 40:
            e.add(f, "is too long (maximum is 40 characters)")
    raw = data.get("_yob_raw")
    if raw is not None and str(raw) != "" and data.get("yob") is not None:
        s = str(raw).strip()
        year = date.today().year
        if not re.match(r"^[+-]?\d+$", s):
            e.add("yob", "is not a number")
        elif int(s) <= year - 100:
            e.add("yob", f"must be greater than {year - 100}")
        elif int(s) >= year + 1:
            e.add("yob", f"must be less than {year + 1}")
    return e


def _normalize_person(data):
    """before_save callbacks: titleize_name, update_full_name, titleize_address, downcase_email."""
    if not blank(data.get("first_name")):
        data["first_name"] = titleize(data["first_name"])
    if not blank(data.get("last_name")):
        parts = data["last_name"].split()
        parts.append(titleize(parts.pop()))
        data["last_name"] = " ".join(parts)
    data["full_name"] = " ".join(x for x in (data.get("first_name"), data.get("last_name")) if x)
    for f in ("street1", "street2", "city"):
        if not blank(data.get(f)):
            data[f] = titleize(data[f])
    st = data.get("state")
    if not blank(st) and st != titleize(st):
        data["state"] = ruby_upcase(st)
    if not blank(data.get("email")):
        data["email"] = ruby_downcase(data["email"])


def save_person(data):
    """Validate and save. Returns Errors (empty on success); sets data.id on create."""
    e = validate_person(data)
    if e:
        return e
    _normalize_person(data)
    values = {f: data.get(f) for f in PERSON_FIELDS}
    values["full_name"] = data["full_name"]
    now, uid = utcnow(), current_user_id()
    if data.get("id") is None:
        values.update(organization_id=data["organization_id"], created_at=now, updated_at=now,
                      created_by_id=uid, updated_by_id=uid)
        data["id"] = conn().execute(insert(t.people).values(**values)).inserted_primary_key[0]
    else:
        values.update(updated_at=now, updated_by_id=uid)
        conn().execute(update(t.people).where(t.people.c.id == data["id"]).values(**values))
    return e


def destroy_person(person_id):
    c = conn()
    v, s, n, tg = t.visits, t.services, t.notes, t.taggings
    visit_ids = select(v.c.id).where(v.c.person_id == person_id)
    service_ids = select(s.c.id).where(s.c.person_id == person_id)
    c.execute(delete(n).where(or_(
        and_(n.c.notable_type == "Visit", n.c.notable_id.in_(visit_ids)),
        and_(n.c.notable_type == "Service", n.c.notable_id.in_(service_ids)),
        and_(n.c.notable_type == "Person", n.c.notable_id == person_id))))
    c.execute(delete(v).where(v.c.person_id == person_id))
    c.execute(delete(s).where(s.c.person_id == person_id))
    c.execute(delete(tg).where(tg.c.taggable_type == "Person", tg.c.taggable_id == person_id))
    c.execute(delete(t.people).where(t.people.c.id == person_id))


def person_services(person_id):
    s = t.services
    rows = recs(conn().execute(select(s).where(s.c.person_id == person_id).order_by(s.c.id.asc())))
    # ORDER BY end_date DESC (NULLs last, ties in id order), as MySQL returned them
    rows.sort(key=lambda r: (r.end_date is None, -(r.end_date.toordinal() if r.end_date else 0)))
    return rows


def person_membership(person_id, services=None):
    """services.last(:membership): the membership with the latest end date."""
    for s in services if services is not None else person_services(person_id):
        if s.service_type_id == "MEMBERSHIP":
            return s
    return None


def service_current(s):
    d = today()
    return (s.start_date is None or d >= s.start_date) and (s.end_date is None or d <= s.end_date)


def person_is_member(person_id, services=None):
    m = person_membership(person_id, services)
    return m is not None and service_current(m)


def person_member_on(person_id, on_date):
    for s in person_services(person_id):
        if (s.service_type_id == "MEMBERSHIP"
                and (s.start_date is None or s.start_date <= on_date)
                and (s.end_date is None or s.end_date > on_date)):
            return True
    return False


def person_type(person, services=None):
    if person.staff:
        return "Staff"
    if person_is_member(person.id, services):
        return "Member"
    return "Patron"


def _hours(person_id, volunteer, from_date=None, to_date=None):
    d = server_today()
    from_date = from_date or d - timedelta(days=365)
    to_date = to_date or d + timedelta(days=1)
    v = t.visits
    total = conn().execute(select(func.sum(v.c.duration)).where(
        v.c.person_id == person_id, v.c.volunteer == volunteer,
        v.c.arrived_at >= local_midnight_utc(from_date),
        v.c.arrived_at < local_midnight_utc(to_date))).scalar() or 0
    if total > 0:
        return ruby_round(total / 3600, 2)
    return 0


def volunteer_hours(person_id):
    return _hours(person_id, True)


def project_hours(person_id):
    return _hours(person_id, False)


def monthly_average(hours):
    """(hours/12*10**2).round.to_f/10**2"""
    return ruby_round(hours / 12 * 100) / 100.0


def person_tags(person_id):
    tg, tgs = t.tags, t.taggings
    rows = recs(conn().execute(
        select(tg.c.id, tg.c.name).select_from(tg.join(tgs, tgs.c.tag_id == tg.c.id))
        .where(tgs.c.taggable_type == "Person", tgs.c.context == "tags",
               tgs.c.taggable_id == person_id)))
    return sorted(rows, key=lambda r: (r.name or "").lower())


def person_taggings(person_id):
    tg, tgs = t.tags, t.taggings
    rows = recs(conn().execute(
        select(tgs.c.id, tg.c.name.label("tag_name"))
        .select_from(tgs.join(tg, tgs.c.tag_id == tg.c.id))
        .where(tgs.c.taggable_type == "Person", tgs.c.context == "tags",
               tgs.c.taggable_id == person_id)))
    return sorted(rows, key=lambda r: (r.tag_name or "").lower())


def add_tag(person_id, name):
    name = (name or "").strip()
    if not name:
        return
    tg, tgs = t.tags, t.taggings
    tag = rec(conn().execute(select(tg).where(func.lower(tg.c.name) == name.lower())).first())
    tag_id = tag.id if tag else conn().execute(insert(tg).values(name=name)).inserted_primary_key[0]
    exists = conn().execute(select(tgs.c.id).where(
        tgs.c.tag_id == tag_id, tgs.c.taggable_id == person_id,
        tgs.c.taggable_type == "Person", tgs.c.context == "tags")).first()
    if not exists:
        conn().execute(insert(tgs).values(tag_id=tag_id, taggable_id=person_id, taggable_type="Person",
                                          context="tags", created_at=utcnow()))


def remove_tagging(person_id, tagging_id):
    tgs = t.taggings
    conn().execute(delete(tgs).where(tgs.c.id == tagging_id, tgs.c.taggable_id == person_id,
                                     tgs.c.taggable_type == "Person"))


def find_tag(tag_id):
    return rec(conn().execute(select(t.tags).where(t.tags.c.id == tag_id)).first())


def people_tagged_stmt(org, tag_name):
    tg, tgs, p = t.tags, t.taggings, t.people
    tagged = (select(tgs.c.taggable_id).select_from(tgs.join(tg, tgs.c.tag_id == tg.c.id))
              .where(tgs.c.taggable_type == "Person", tgs.c.context == "tags",
                     func.lower(tg.c.name) == tag_name.lower()))
    return people_for_org_stmt(org).where(p.c.id.in_(tagged))


def person_last_visit(person_id):
    v = t.visits
    return rec(conn().execute(select(v).where(v.c.person_id == person_id)
                              .order_by(v.c.arrived_at.desc()).limit(1)).first())


# ------------------------------------------------------------------- notes

def note_for(notable_type, notable_id):
    n = t.notes
    return rec(conn().execute(select(n).where(n.c.notable_type == notable_type, n.c.notable_id == notable_id)
                              .order_by(n.c.id.asc()).limit(1)).first())


def notes_for(notable_type, ids):
    """Map notable_id -> note (has_one) for a batch of ids."""
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    n = t.notes
    out = {}
    for r in recs(conn().execute(select(n).where(n.c.notable_type == notable_type, n.c.notable_id.in_(ids))
                                 .order_by(n.c.id.asc()))):
        out.setdefault(r.notable_id, r)
    return out


def replace_note(notable_type, notable_id, text):
    """has_one :note assignment: destroy the old note, keep the new one only if not empty."""
    n = t.notes
    conn().execute(delete(n).where(n.c.notable_type == notable_type, n.c.notable_id == notable_id))
    if text:
        insert_note(notable_type, notable_id, text)


def insert_note(notable_type, notable_id, text):
    now, uid = utcnow(), current_user_id()
    return conn().execute(insert(t.notes).values(
        text=text, notable_type=notable_type, notable_id=notable_id,
        created_at=now, updated_at=now, created_by_id=uid, updated_by_id=uid)).inserted_primary_key[0]


def _notes_for_person_where(person_id):
    n, s, v = t.notes, t.services, t.visits
    return or_(
        and_(n.c.notable_type == "Person", n.c.notable_id == person_id),
        and_(n.c.notable_type == "Service", n.c.notable_id.in_(select(s.c.id).where(s.c.person_id == person_id))),
        and_(n.c.notable_type == "Visit", n.c.notable_id.in_(select(v.c.id).where(v.c.person_id == person_id))))


def notes_for_person(person_id, limit=None):
    n = t.notes
    stmt = select(n).where(_notes_for_person_where(person_id)).order_by(n.c.created_at.desc(), n.c.id.asc())
    if limit:
        stmt = stmt.limit(limit)
    return recs(conn().execute(stmt))


def count_notes_for_person(person_id):
    return conn().execute(select(func.count()).select_from(t.notes).where(_notes_for_person_where(person_id))).scalar()


def find_note(note_id, person_id):
    """A note that belongs to this person (directly or via a visit or service)."""
    n = t.notes
    try:
        nid = int(note_id)
    except (TypeError, ValueError):
        return None
    return rec(conn().execute(select(n).where(n.c.id == nid, _notes_for_person_where(person_id))).first())


def notable_record(note):
    table = {"Person": t.people, "Visit": t.visits, "Service": t.services}.get(note.notable_type)
    if table is None:
        return None
    r = rec(conn().execute(select(table).where(table.c.id == note.notable_id)).first())
    if r is not None:
        r["_type"] = note.notable_type
    return r


def update_note_text(note_id, text):
    conn().execute(update(t.notes).where(t.notes.c.id == note_id)
                   .values(text=text, updated_at=utcnow(), updated_by_id=current_user_id()))


def destroy_note(note_id):
    conn().execute(delete(t.notes).where(t.notes.c.id == note_id))


# ------------------------------------------------------------------ visits

def find_visit(visit_id, person_id):
    v = t.visits
    try:
        vid = int(visit_id)
    except (TypeError, ValueError):
        return None
    return rec(conn().execute(select(v).where(v.c.id == vid, v.c.person_id == person_id)).first())


def person_visits_stmt(person_id):
    v = t.visits
    return select(v).where(v.c.person_id == person_id).order_by(v.c.arrived_at.desc(), v.c.id.asc())


def visits_for_org_stmt(org, after=None, before=None):
    """Visit.for_organization(org).after(date).before(date): local-day boundaries."""
    v, p = t.visits, t.people
    stmt = (select(v).select_from(v.join(p, v.c.person_id == p.c.id))
            .where(p.c.organization_id == org.id).order_by(v.c.arrived_at.desc(), v.c.id.asc()))
    if after is not None:
        stmt = stmt.where(v.c.arrived_at >= local_midnight_utc(after))
    if before is not None:
        stmt = stmt.where(v.c.arrived_at < local_midnight_utc(before))
    return stmt


def new_visit(**kw):
    data = Record(id=None, arrived_at=utcnow(), volunteer=False, start_at=None, end_at=None, duration=0.0)
    data.update(kw)
    return data


VISIT_DATETIMES = ("arrived_at", "start_at", "end_at")


def visit_attrs(form, base, creating=False):
    from .timeutil import parse_local_datetime
    data = Record(base)
    for f in VISIT_DATETIMES:
        if f in form:
            data[f] = parse_local_datetime(form[f])
    if "volunteer" in form:
        data["volunteer"] = to_bool(form["volunteer"])
    if creating:  # Visit#initialize: arrived_at ||= Time.now; volunteer ||= false
        if data.get("arrived_at") is None:
            data["arrived_at"] = utcnow()
        if not data.get("volunteer"):
            data["volunteer"] = False
    return data


def save_visit(data, person):
    e = Errors()
    if data.get("arrived_at") is None:
        e.add("arrived_at", "can't be blank")
    if e:
        return e
    data["staff"] = bool(person.staff)
    data["member"] = person_member_on(person.id, to_local(data["arrived_at"]).date())
    if data.get("start_at") and data.get("end_at"):
        data["duration"] = (data["end_at"] - data["start_at"]).total_seconds()
    values = {f: data.get(f) for f in ("arrived_at", "volunteer", "staff", "member", "start_at", "end_at", "duration")}
    now, uid = utcnow(), current_user_id()
    if data.get("id") is None:
        values.update(person_id=person.id, created_at=now, updated_at=now, created_by_id=uid, updated_by_id=uid)
        if values["duration"] is None:
            values["duration"] = 0.0
        data["id"] = conn().execute(insert(t.visits).values(**values)).inserted_primary_key[0]
    else:
        values.update(updated_at=now, updated_by_id=uid)
        conn().execute(update(t.visits).where(t.visits.c.id == data["id"]).values(**values))
    return e


def destroy_visit(visit_id):
    conn().execute(delete(t.notes).where(t.notes.c.notable_type == "Visit", t.notes.c.notable_id == visit_id))
    conn().execute(delete(t.visits).where(t.visits.c.id == visit_id))


def people_by_id(ids):
    ids = list({i for i in ids if i is not None})
    if not ids:
        return {}
    return {r.id: r for r in recs(conn().execute(select(t.people).where(t.people.c.id.in_(ids))))}


# ---------------------------------------------------------------- services

SERVICE_DATES = ("start_date", "end_date")


def find_service(service_id, person_id):
    s = t.services
    try:
        sid = int(service_id)
    except (TypeError, ValueError):
        return None
    return rec(conn().execute(select(s).where(s.c.id == sid, s.c.person_id == person_id)).first())


def person_services_stmt(person_id):
    s = t.services
    # MySQL sorts NULL end dates last in DESC order; emulate portably.
    return (select(s).where(s.c.person_id == person_id)
            .order_by(s.c.end_date.is_(None).asc(), s.c.end_date.desc(), s.c.id.asc()))


def _next_year(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, day=28)


def new_service():
    d = server_today()
    return Record(id=None, start_date=d, end_date=_next_year(d), paid=False, volunteered=False,
                  service_type_id=None)


def service_attrs(form, base, creating=False):
    from .timeutil import parse_date
    data = Record(base)
    for f in SERVICE_DATES:
        if f in form:
            data[f] = parse_date(form[f])
    for f in ("paid", "volunteered"):
        if f in form:
            data[f] = to_bool(form[f])
    if "service_type_id" in form:
        data["service_type_id"] = _blank_to_none(form["service_type_id"])
    if creating:  # Service#initialize defaults
        d = server_today()
        if data.get("start_date") is None:
            data["start_date"] = d
        if data.get("end_date") is None:
            data["end_date"] = _next_year(d)
    return data


def save_service(data, person):
    e = Errors()
    if blank(data.get("service_type_id")):
        e.add("service_type_id", "can't be blank")
    if e:
        return e
    values = {f: data.get(f) for f in ("start_date", "end_date", "paid", "volunteered", "service_type_id")}
    now, uid = utcnow(), current_user_id()
    if data.get("id") is None:
        values.update(person_id=person.id, created_at=now, updated_at=now, created_by_id=uid, updated_by_id=uid)
        data["id"] = conn().execute(insert(t.services).values(**values)).inserted_primary_key[0]
    else:
        values.update(updated_at=now, updated_by_id=uid)
        conn().execute(update(t.services).where(t.services.c.id == data["id"]).values(**values))
    return e


def destroy_service(service_id):
    conn().execute(delete(t.notes).where(t.notes.c.notable_type == "Service", t.notes.c.notable_id == service_id))
    conn().execute(delete(t.services).where(t.services.c.id == service_id))


# ------------------------------------------------------------------- users

def sha1(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def encrypt(password, salt):
    """restful_authentication's scheme: SHA1("--salt--password--")."""
    return sha1(f"--{salt}--{password}--")


def random_code():
    chars = list(time.strftime("%a %b %d %H:%M:%S %z %Y"))
    random.SystemRandom().shuffle(chars)
    return sha1("".join(chars) + str(random.SystemRandom().random()))


def find_user(user_id):
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    return rec(conn().execute(select(t.users).where(t.users.c.id == uid)).first())


def find_user_by(**kw):
    u = t.users
    stmt = select(u)
    for k, v in kw.items():
        stmt = stmt.where(u.c[k] == v)
    return rec(conn().execute(stmt.order_by(u.c.id.asc()).limit(1)).first())


def all_users():
    return recs(conn().execute(select(t.users).order_by(t.users.c.id.asc())))


def authenticate(login, password):
    u = t.users
    user = rec(conn().execute(select(u).where(u.c.login == login, u.c.activated_at.is_not(None))
                              .order_by(u.c.id.asc()).limit(1)).first())
    if user and user.crypted_password == encrypt(password or "", user.salt):
        return user
    return None


def user_roles(user_id):
    r, ru = t.roles, t.roles_users
    return recs(conn().execute(select(r).select_from(r.join(ru, ru.c.role_id == r.c.id)).where(ru.c.user_id == user_id)))


# Access tiers live in the existing roles / roles_users tables, as in the Rails app:
#   super admin  - the site-wide "admin" role (no organization)
#   manager      - the "manager" role of an organization (the Rails app's role, unchanged)
# "must_change_password" (no organization) marks a user who must choose a new password at their next login.
ADMIN = "admin"
MANAGER = "manager"
MUST_CHANGE_PASSWORD = "must_change_password"
TIERS = (("Manager", MANAGER), ("Super admin", ADMIN))


def _has_global_role(user, name):
    return bool(user) and any(r.name == name and r.authorizable_id is None for r in user_roles(user.id))


def user_is_admin(user):
    return _has_global_role(user, ADMIN)


def user_member_of(user, org):
    """Manager access to org: the manager role of that organization."""
    if not user or not org:
        return False
    return any(r.name == MANAGER and r.authorizable_type == "Organization" and r.authorizable_id == org.id
               for r in user_roles(user.id))


def user_organization(user):
    """The user's organization: the first one they are a manager of (is_manager_for_what.first)."""
    if not user:
        return None
    for r in user_roles(user.id):
        if r.name == MANAGER and r.authorizable_type == "Organization":
            org = organization_by_id(r.authorizable_id)
            if org:
                return org
    return None


def user_tier(user):
    """ADMIN, MANAGER, or None for an account with no access."""
    if user_is_admin(user):
        return ADMIN
    if user_organization(user):
        return MANAGER
    return None


def _role_id(name, org_id=None, create=True):
    r = t.roles
    stmt = select(r.c.id).where(r.c.name == name)
    if org_id is None:
        stmt = stmt.where(r.c.authorizable_id.is_(None))
    else:
        stmt = stmt.where(r.c.authorizable_type == "Organization", r.c.authorizable_id == org_id)
    row = conn().execute(stmt.order_by(r.c.id.asc()).limit(1)).first()
    if row or not create:
        return row[0] if row else None
    now = utcnow()
    return conn().execute(insert(r).values(
        name=name, authorizable_type="Organization" if org_id is not None else None,
        authorizable_id=org_id, created_at=now, updated_at=now)).inserted_primary_key[0]


def grant_role(user_id, name, org_id=None):
    """Give user_id the role (once)."""
    ru = t.roles_users
    role_id = _role_id(name, org_id)
    if conn().execute(select(ru.c.user_id).where(ru.c.user_id == user_id, ru.c.role_id == role_id)).first():
        return
    now = utcnow()
    conn().execute(insert(ru).values(user_id=user_id, role_id=role_id, created_at=now, updated_at=now))


def revoke_role(user_id, name, org_id=None):
    role_id = _role_id(name, org_id, create=False)
    if role_id is not None:
        ru = t.roles_users
        conn().execute(delete(ru).where(ru.c.user_id == user_id, ru.c.role_id == role_id))


def set_user_tier(user_id, tier, org_id):
    """Make the user a manager of org_id, plus super admin when tier is ADMIN."""
    user = find_user(user_id)
    if not user_member_of(user, organization_by_id(org_id)):
        grant_role(user_id, MANAGER, org_id)
    if tier == ADMIN:
        grant_role(user_id, ADMIN)
    else:
        revoke_role(user_id, ADMIN)


def remove_access(user_id):
    """Take away every tier: the site-wide admin role and all organization roles. The account stays."""
    r, ru = t.roles, t.roles_users
    role_ids = select(r.c.id).where(or_(and_(r.c.name == ADMIN, r.c.authorizable_id.is_(None)),
                                        and_(r.c.name == MANAGER, r.c.authorizable_type == "Organization")))
    conn().execute(delete(ru).where(ru.c.user_id == user_id, ru.c.role_id.in_(role_ids)))


def admin_count():
    r, ru = t.roles, t.roles_users
    return conn().execute(select(func.count(func.distinct(ru.c.user_id))).select_from(ru.join(r, ru.c.role_id == r.c.id))
                          .where(r.c.name == ADMIN, r.c.authorizable_id.is_(None))).scalar()


def must_change_password(user):
    return _has_global_role(user, MUST_CHANGE_PASSWORD)


def set_must_change_password(user_id, value):
    if value:
        grant_role(user_id, MUST_CHANGE_PASSWORD)
    else:
        revoke_role(user_id, MUST_CHANGE_PASSWORD)


USER_FIELDS = ("name", "login", "email", "password", "password_confirmation")


def user_attrs(form, base=None):
    data = Record(base or {})
    data["password"] = None
    data["password_confirmation"] = None
    for f in USER_FIELDS:  # attr_accessible
        if f in form:
            data[f] = form[f]
    return data


def validate_user(data):
    e = Errors()
    password, confirmation = data.get("password"), data.get("password_confirmation")
    password_required = blank(data.get("crypted_password")) or not blank(password) or bool(data.get("reset_code"))
    for f in ("name", "login", "email"):
        if blank(data.get(f)):
            e.add(f, "can't be blank")
    if password_required:
        if blank(password):
            e.add("password", "can't be blank")
        if blank(confirmation):
            e.add("password_confirmation", "can't be blank")
        plen = len(password or "")
        if plen < 4:
            e.add("password", "is too short (minimum is 4 characters)")
        elif plen > 40:
            e.add("password", "is too long (maximum is 40 characters)")
        if confirmation is not None and password != confirmation:
            e.add("password", "doesn't match confirmation")
    login, email = data.get("login") or "", data.get("email") or ""
    if not e.on("login"):
        if len(login) < 3:
            e.add("login", "is too short (minimum is 3 characters)")
        elif len(login) > 40:
            e.add("login", "is too long (maximum is 40 characters)")
    if not e.on("email"):
        if len(email) < 3:
            e.add("email", "is too short (minimum is 3 characters)")
        elif len(email) > 100:
            e.add("email", "is too long (maximum is 100 characters)")
    u = t.users
    for f in ("login", "email"):
        value = data.get(f)
        if value is None:
            continue
        stmt = select(u.c.id).where(func.lower(u.c[f]) == value.lower())
        if data.get("id"):
            stmt = stmt.where(u.c.id != data["id"])
        if conn().execute(stmt).first():
            e.add(f, "has already been taken")
    return e


def save_user(data):
    """Validate and save a user. Returns Errors. Sets data.id / activation_code on create."""
    e = validate_user(data)
    if e:
        return e
    now = utcnow()
    values = {f: data.get(f) for f in ("name", "login", "email")}
    if not blank(data.get("password")):
        if data.get("id") is None:
            data["salt"] = sha1(f"--{time.strftime('%a %b %d %H:%M:%S %z %Y')}--{data.get('login')}--")
        values["salt"] = data["salt"]
        values["crypted_password"] = encrypt(data["password"], data["salt"])
    if data.get("id") is None:
        data["activation_code"] = random_code()
        values.update(activation_code=data["activation_code"], created_at=now, updated_at=now)
        data["id"] = conn().execute(insert(t.users).values(**values)).inserted_primary_key[0]
    else:
        values["updated_at"] = now
        conn().execute(update(t.users).where(t.users.c.id == data["id"]).values(**values))
    return e


def update_user_columns(user_id, **values):
    values.setdefault("updated_at", utcnow())
    conn().execute(update(t.users).where(t.users.c.id == user_id).values(**values))


def remember_me(user):
    expires = utcnow() + timedelta(weeks=2)
    # Ruby's Time#to_s for a UTC time, as used in the original token
    token = encrypt(f"{user.email}--{expires.strftime('%a %b %d %H:%M:%S UTC %Y')}", user.salt)
    update_user_columns(user.id, remember_token=token, remember_token_expires_at=expires)
    user.remember_token, user.remember_token_expires_at = token, expires
    return token, expires


def forget_me(user):
    update_user_columns(user.id, remember_token=None, remember_token_expires_at=None)


def destroy_user(user_id):
    conn().execute(delete(t.roles_users).where(t.roles_users.c.user_id == user_id))
    conn().execute(delete(t.users).where(t.users.c.id == user_id))


# ----------------------------------------------------------------- reports

def report_visits_stmt(org, after=None, before=None):
    return visits_for_org_stmt(org, after, before)


def report_services_stmt(org, end_after=None, end_before=None, types=None):
    s, p = t.services, t.people
    stmt = (select(s).select_from(s.join(p, s.c.person_id == p.c.id))
            .where(p.c.organization_id == org.id).order_by(s.c.id.asc()))
    if end_after is not None:
        stmt = stmt.where(s.c.end_date > end_after)
    if end_before is not None:
        stmt = stmt.where(s.c.end_date < end_before)
    if types:
        stmt = stmt.where(s.c.service_type_id.in_(types))
    return stmt


def report_people_stmt(org, after=None, before=None, matching_name=None, is_staff=None):
    p = t.people
    stmt = people_for_org_stmt(org)
    if after is not None:  # people scopes compare against UTC midnight, as the legacy server did
        stmt = stmt.where(p.c.created_at >= utc_midnight(after))
    if before is not None:
        stmt = stmt.where(p.c.created_at < utc_midnight(before))
    if matching_name:
        stmt = stmt.where(func.lower(p.c.full_name).like(f"%{matching_name.lower()}%"))
    if is_staff is not None:
        stmt = stmt.where(p.c.staff == to_bool(is_staff))
    return stmt


def summary_rows(org, from_date=None, to_date=None):
    """(local_date, staff, member, volunteer) for each visit in range."""
    v, p = t.visits, t.people
    stmt = (select(v.c.arrived_at, v.c.staff, v.c.member, v.c.volunteer)
            .select_from(v.join(p, v.c.person_id == p.c.id))
            .where(p.c.organization_id == org.id, v.c.arrived_at.is_not(None)))
    if from_date is not None:
        stmt = stmt.where(v.c.arrived_at >= local_midnight_utc(from_date))
    if to_date is not None:
        stmt = stmt.where(v.c.arrived_at < local_midnight_utc(to_date))
    for row in conn().execute(stmt):
        yield to_local(row.arrived_at).date(), row.staff, row.member, row.volunteer
