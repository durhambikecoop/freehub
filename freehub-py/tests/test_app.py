"""End-to-end tests against a temporary copy of the dev database.

    python -m unittest discover -s tests -v

Requires instance/freehub.sqlite3 (see scripts/import_mysql_dump.py).
"""
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)

from freehub import create_app  # noqa: E402
from freehub import models as m  # noqa: E402
from freehub.textutil import csv_line, titleize  # noqa: E402
from freehub.timeutil import distance_of_time_in_words  # noqa: E402

SOURCE_DB = os.path.join(ROOT, "instance", "freehub.sqlite3")
MANAGER = 1  # dbc
PERSON = 12445  # a person with plenty of visits, services and notes in the dump


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not os.path.exists(SOURCE_DB):
            raise unittest.SkipTest("instance/freehub.sqlite3 not found")
        cls.tmp = tempfile.mkdtemp()
        db = os.path.join(cls.tmp, "test.sqlite3")
        # sqlite3's backup API includes changes still in the WAL file of a running dev server
        import sqlite3
        src, dst = sqlite3.connect(SOURCE_DB), sqlite3.connect(db)
        src.backup(dst)
        src.close()
        dst.close()
        cls.app = create_app({"TESTING": True, "DATABASE_URL": "sqlite:///" + db})
        # User 1 (dbc) is a manager. Add a super admin.
        with cls.app.app_context():
            from flask import g
            g.conn = cls.app.extensions["engine"].connect()
            with g.conn.begin():
                data = m.user_attrs({"name": "Admin", "login": "testadmin", "email": "admin@example.test",
                                     "password": "secret12", "password_confirmation": "secret12"})
                assert not m.save_user(data)
                m.update_user_columns(data.id, activated_at=datetime(2020, 1, 1), activation_code=None)
                m.set_user_tier(data.id, m.ADMIN, m.organization_by_key("dbc").id)
                cls.admin_id = data.id
            g.conn.close()

    @classmethod
    def tearDownClass(cls):
        cls.app.extensions["engine"].dispose()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.c = self.app.test_client()

    def login(self, user_id=None):
        user_id = self.admin_id if user_id is None else user_id
        with self.c.session_transaction() as s:
            s["user_id"] = user_id
            s["_csrf_token"] = "tok"

    def post(self, url, data, method=None, **kw):
        data = dict(data, authenticity_token="tok")
        if method:
            data["_method"] = method
        return self.c.post(url, data=data, **kw)

    def text(self, resp):
        return resp.get_data(as_text=True)


class UnitTests(unittest.TestCase):
    def test_titleize_matches_rails(self):
        self.assertEqual(titleize("john"), "John")
        self.assertEqual(titleize("mary jane"), "Mary Jane")
        self.assertEqual(titleize("McDonald"), "Mc Donald")
        self.assertEqual(titleize("smith-jones"), "Smith Jones")
        self.assertEqual(titleize("o'brien"), "O'brien")
        self.assertEqual(titleize("123 main st"), "123 Main St")

    def test_csv_like_ruby18(self):
        self.assertEqual(csv_line(["a", None, "", True, 'x,"y"']), 'a,,"",true,"x,""y"""')

    def test_time_ago(self):
        now = datetime(2026, 12, 30, 16, 0)
        self.assertEqual(distance_of_time_in_words(datetime(2026, 12, 22, 20, 25), now), "8 days")
        self.assertEqual(distance_of_time_in_words(datetime(2025, 4, 14, 16, 15), now), "over 1 year")
        self.assertEqual(distance_of_time_in_words(datetime(2026, 11, 3, 20, 51), now), "about 1 month")
        self.assertEqual(distance_of_time_in_words(datetime(2026, 12, 29, 21, 18), now), "about 19 hours")


class AuthTests(Base):
    def test_login_required_redirects(self):
        r = self.c.get(f"/dbc/people/{PERSON}")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/session/new"))

    def test_public_pages(self):
        for url in ["/", "/session/new", "/forgot"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertNotIn("Sign up now", self.text(self.c.get("/")))

    def test_sign_up_pages_need_super_admin(self):
        for url in ["/organizations/new", "/users/new"]:
            r = self.c.get(url)
            self.assertTrue(r.headers["Location"].endswith("/session/new"), url)
        self.login(MANAGER)
        for url in ["/organizations/new", "/users/new", "/users"]:
            r = self.c.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("Permission denied", self.text(self.c.get("/session/new")))
        self.login()
        for url in ["/organizations/new", "/users/new", "/users"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)

    def test_password_login_and_legacy_hash(self):
        with self.app.app_context():
            from flask import g
            g.conn = self.app.extensions["engine"].connect()
            with g.conn.begin():
                data = m.user_attrs({"name": "T", "login": "tester1", "email": "t1@example.test",
                                     "password": "secret12", "password_confirmation": "secret12"})
                self.assertFalse(m.save_user(data))
                m.update_user_columns(data.id, activated_at=datetime(2020, 1, 1), activation_code=None)
                user = m.find_user(data.id)
                # restful_authentication hash format
                self.assertEqual(user.crypted_password, m.encrypt("secret12", user.salt))
            g.conn.close()
        self.c.get("/session/new")
        with self.c.session_transaction() as s:
            s["_csrf_token"] = "tok"
        r = self.post("/session", {"login": "tester1", "password": "wrong"})
        self.assertIn("Log in failed", self.text(r))
        r = self.post("/session", {"login": "tester1", "password": "secret12"})
        self.assertEqual(r.status_code, 302)

    def test_csrf_failure_logs_out(self):
        self.login()
        r = self.c.post("/dbc/people", data={"person[first_name]": "X", "authenticity_token": "bad"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/session/new"))


class PageTests(Base):
    def test_person_page(self):
        self.login()
        t = self.text(self.c.get(f"/dbc/people/{PERSON}"))
        self.assertIn("<title>Rick Steeves on Freehub</title>", t)
        self.assertIn("Membership expires 10-Feb-27", t)
        self.assertIn("See All 9 Services with Details", t)
        self.assertRegex(t, r"See All \d+ Notes\.")
        self.assertNotIn("<!DOCTYPE", t)

    def test_day_page(self):
        self.login()
        t = self.text(self.c.get("/dbc/visits/2026/1/4"))
        self.assertIn("40 visitors.", t)
        self.assertIn("13 Projects", t)
        self.assertIn("27 Volunteering", t)

    def test_summary_counts_by_local_day(self):
        self.login()
        t = self.text(self.c.get("/dbc/reports/summary"))
        row = re.search(r"Sun Jan 04 2026</a>\s*</td>((?:\s*<td>\s*\d+\s*</td>){5})", t)
        self.assertIsNotNone(row)
        self.assertEqual(re.findall(r"\d+", row.group(1)), ["0", "27", "12", "1", "40"])
        self.assertIn("<svg", t)

    def test_services_report_default(self):
        self.login()
        t = self.text(self.c.get("/dbc/reports/services"))
        self.assertIn("services shown.", t)

    def test_people_report_and_pagination(self):
        self.login()
        r = self.c.get("/dbc/reports/people?report%5Bafter%5D=&report%5Bbefore%5D=&report%5Bis_staff%5D=all")
        t = self.text(r)
        self.assertIn("20 of", t)
        self.assertIn("paginating_links", t)
        self.assertIn("page=2", t)

    def test_csv_exports(self):
        self.login()
        r = self.c.get("/dbc/reports/visits?report%5Bafter%5D=2026-01-04&report%5Bbefore%5D=2026-01-05&format=csv")
        self.assertEqual(r.mimetype, "text/csv")
        self.assertIn('filename="dbc_visits_2026-01-04_2026-01-05.csv"', r.headers["Content-Disposition"])
        import csv, io
        rows = list(csv.reader(io.StringIO(self.text(r))))
        lines = self.text(r).split("\n")
        self.assertEqual(lines[0], "person_id,first_name,last_name,email,email_opt_out,phone,postal_code,"
                                   "arrived_at,start_at,end_at,staff,member,volunteer,note")
        self.assertEqual(len(rows), 41)  # header + 40 visits (some notes span lines)
        r = self.c.get("/dbc/reports/people.csv?report%5Bmatching_name%5D=steeves")
        self.assertIn("first_name,last_name,staff,email", self.text(r))
        r = self.c.get("/dbc/reports/services?format=csv")
        self.assertTrue(self.text(r).startswith("first_name,last_name,email,email_opt_out,phone,postal_code,"
                                                "service_type_id,start_date,end_date,volunteered,paid,note"))

    def test_autocomplete(self):
        self.login()
        t = self.text(self.c.get("/dbc/people/auto_complete_for_person_full_name?person%5Bfull_name%5D=steeves"))
        self.assertIn(f'url="/dbc/people/{PERSON}"', t)
        self.assertIn("<b>Add Person</b>", t)

    def test_unknown_person_is_404(self):
        self.login()
        self.assertEqual(self.c.get("/dbc/people/999999").status_code, 404)

    def test_static_files(self):
        for url in ("/stylesheets/application.css", "/javascripts/prototype.js"):
            r = self.c.get(url)
            self.assertEqual(r.status_code, 200)
            r.close()


class WriteTests(Base):
    def test_person_lifecycle(self):
        self.login()
        r = self.post("/dbc/people", {"person[first_name]": "", "person[yob]": "abc"})
        t = self.text(r)
        self.assertIn("2 errors prohibited this person from being saved", t)
        self.assertIn("First name can&#39;t be blank", t)
        self.assertIn("Yob is not a number", t)
        self.assertIn('<div class="fieldWithErrors"><input', t)

        r = self.post("/dbc/people", {"person[first_name]": " jane ", "person[last_name]": "van der berg",
                                      "person[email]": "Jane@Example.TEST", "person[state]": "nc",
                                      "person[city]": "durham", "person[yob]": "1990",
                                      "person[email_opt_out]": "0", "person[country]": "US"})
        self.assertEqual(r.status_code, 302)
        pid = int(r.headers["Location"].rsplit("/", 1)[1])
        t = self.text(self.c.get(f"/dbc/people/{pid}"))
        self.assertIn("Jane van der Berg", t)
        self.assertIn("jane@example.test", t)
        self.assertIn("Person was successfully created.", t)

        r = self.post("/dbc/people", {"person[first_name]": "Dup", "person[email]": "JANE@example.test"})
        self.assertIn("Email has already been taken", self.text(r))

        r = self.post(f"/dbc/people/{pid}/services", {"service[service_type_id]": "MEMBERSHIP",
                                                       "service[start_date]": "2026-01-01",
                                                       "service[end_date]": "2027-01-01",
                                                       "service[paid]": "1", "note[text]": "paid cash"})
        self.assertEqual(r.status_code, 302)
        t = self.text(self.c.get(f"/dbc/people/{pid}"))
        self.assertIn("Member", t)
        self.assertIn("paid cash", t)

        r = self.post(f"/dbc/people/{pid}/visits", {"visit[volunteer]": "true", "note[text]": "",
                                                     "destination": "/dbc/visits/2026/1/1"})
        self.assertEqual(r.headers["Location"], "/dbc/visits/2026/1/1")

        r = self.post(f"/dbc/people/{pid}/notes", {"note[text]": "hello\nworld"})
        self.assertEqual(r.status_code, 302)
        t = self.text(self.c.get(f"/dbc/people/{pid}/notes"))
        self.assertIn("hello<br>world", t)
        self.assertIn("Person named Jane van der Berg", t)

        r = self.post(f"/dbc/people/{pid}", {"person[first_name]": "Janet"}, method="put")
        self.assertEqual(r.status_code, 302)
        self.assertIn("Janet van der Berg", self.text(self.c.get(f"/dbc/people/{pid}")))

        r = self.post(f"/dbc/people/{pid}", {}, method="delete")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.c.get(f"/dbc/people/{pid}").status_code, 404)

    def test_visit_sign_in_out_and_duration(self):
        self.login()
        r = self.post(f"/dbc/people/{PERSON}/visits", {"visit[volunteer]": "false"})
        vid = None
        t = self.text(self.c.get(f"/dbc/people/{PERSON}/visits"))
        vid = int(re.search(rf"/dbc/people/{PERSON}/visits/(\d+)/edit", t).group(1))
        self.post(f"/dbc/people/{PERSON}/visits/{vid}/sign_in", {"time": "2026-06-01 10:00 AM"}, method="put")
        self.post(f"/dbc/people/{PERSON}/visits/{vid}/sign_out", {"time": "2026-06-01 12:30 PM"}, method="put")
        t = self.text(self.c.get(f"/dbc/people/{PERSON}/visits/{vid}/edit"))
        self.assertIn('value="2026-06-01 10:00 AM"', t)
        self.assertIn('value="2026-06-01 12:30 PM"', t)
        with self.app.app_context():
            from flask import g
            g.conn = self.app.extensions["engine"].connect()
            v = m.find_visit(vid, PERSON)
            g.conn.close()
        self.assertEqual(v.duration, 9000.0)
        self.assertEqual(v.start_at, datetime(2026, 6, 1, 14, 0))  # stored in UTC (EDT +4)

    def test_organization_signup_validation(self):
        self.login()
        r = self.post("/organizations", {"organization[name]": "ab", "organization[key]": "dbc",
                                         "organization[timezone]": "Eastern Time (US & Canada)"})
        t = self.text(r)
        self.assertIn("Name is too short (minimum is 3 characters)", t)
        self.assertIn("Key has already been taken", t)

    def test_tag_add_and_remove(self):
        self.login()
        r = self.post(f"/dbc/people/{PERSON}/taggings", {"id": "key holder"},
                      headers={"X-Requested-With": "XMLHttpRequest"})
        t = self.text(r)
        self.assertIn('class="tags_control"', t)
        tid = re.search(rf"/dbc/people/{PERSON}/taggings/(\d+)", t).group(1)
        r = self.post(f"/dbc/people/{PERSON}/taggings/{tid}", {}, method="delete",
                      headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertNotIn(f"/taggings/{tid}", self.text(r))


class TierTests(Base):
    def test_manager_permissions(self):
        self.login(MANAGER)
        allowed = [f"/dbc/people/{PERSON}", "/dbc/people/new", "/dbc/reports", "/dbc/reports/summary",
                   f"/dbc/people/{PERSON}/services", f"/dbc/people/{PERSON}/services/new",
                   f"/dbc/people/{PERSON}/notes/new", "/dbc/visits/2026/1/4", "/dbc"]
        for url in allowed:
            self.assertEqual(self.c.get(url).status_code, 200, url)
        t = self.text(self.c.get(f"/dbc/people/{PERSON}/services"))
        service_id = re.search(rf"/dbc/people/{PERSON}/services/(\d+)", t).group(1)
        self.assertNotIn(f"/services/{service_id}/edit", t)
        note_t = self.text(self.c.get(f"/dbc/people/{PERSON}/notes"))
        note_id = re.search(rf"/dbc/people/{PERSON}/notes/(\d+)", note_t).group(1)
        self.assertNotIn(f"/notes/{note_id}/edit", note_t)
        self.assertNotIn(">Settings<", self.text(self.c.get("/dbc")))
        for url in ["/dbc/edit", f"/dbc/people/{PERSON}/services/{service_id}/edit",
                    f"/dbc/people/{PERSON}/notes/{note_id}/edit"]:
            self.assertEqual(self.c.get(url).status_code, 302, url)
        r = self.post(f"/dbc/people/{PERSON}/notes/{note_id}", {}, method="delete")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.c.get(f"/dbc/people/{PERSON}/notes/{note_id}").status_code, 200)  # not deleted
        # a manager can delete a person
        r = self.post("/dbc/people", {"person[first_name]": "Temp"})
        pid = int(r.headers["Location"].rsplit("/", 1)[1])
        self.post(f"/dbc/people/{pid}", {}, method="delete")
        self.assertEqual(self.c.get(f"/dbc/people/{pid}").status_code, 404)

    def test_super_admin_permissions(self):
        self.login()
        self.assertIn(">Settings<", self.text(self.c.get("/dbc")))
        self.assertIn("Manage users", self.text(self.c.get("/dbc/edit")))
        t = self.text(self.c.get(f"/dbc/people/{PERSON}/services"))
        self.assertIn("/edit", t)

    def test_add_user_and_first_login(self):
        self.login()
        r = self.post("/users", {"user[name]": "Desk Person", "user[login]": "deskperson",
                                 "user[email]": "desk@example.test", "user[password]": "start123",
                                 "user[password_confirmation]": "start123", "user[tier]": "manager",
                                 "user[organization_id]": "1"})
        self.assertEqual(r.headers["Location"], "/users")
        t = self.text(self.c.get("/users"))
        self.assertIn("User was successfully created.", t)
        with self.app.app_context():
            from flask import g
            g.conn = self.app.extensions["engine"].connect()
            with g.conn.begin():
                user = m.find_user_by(login="deskperson")
                self.assertEqual(m.user_tier(user), m.MANAGER)
                self.assertTrue(m.must_change_password(user))
                m.update_user_columns(user.id, activated_at=datetime(2020, 1, 1), activation_code=None)
            g.conn.close()
        # the admin is still logged in as themselves
        self.assertIn("Listing users", self.text(self.c.get("/users")))

        c = self.app.test_client()
        c.get("/session/new")
        with c.session_transaction() as s:
            s["_csrf_token"] = "tok"
        r = c.post("/session", data={"login": "deskperson", "password": "start123", "authenticity_token": "tok"})
        self.assertEqual(r.headers["Location"], f"/users/{user.id}/edit")
        r = c.get(f"/dbc/people/{PERSON}")
        self.assertEqual(r.headers["Location"], f"/users/{user.id}/edit")
        r = c.post(f"/users/{user.id}", data={"_method": "put", "authenticity_token": "tok",
                                               "user[name]": "Desk Person"})
        self.assertIn("Password must be changed before you continue", c.get(f"/users/{user.id}/edit").get_data(as_text=True)
                      if r.status_code == 302 else r.get_data(as_text=True))
        r = c.post(f"/users/{user.id}", data={"_method": "put", "authenticity_token": "tok",
                                               "user[password]": "mine4567", "user[password_confirmation]": "mine4567"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get(f"/dbc/people/{PERSON}").status_code, 200)

    def test_change_tier_and_remove_access(self):
        self.login()
        r = self.post("/users", {"user[name]": "Tier Person", "user[login]": "tierperson",
                                 "user[email]": "tier@example.test", "user[password]": "start123",
                                 "user[password_confirmation]": "start123", "user[tier]": "manager",
                                 "user[organization_id]": "1"})
        with self.app.app_context():
            from flask import g
            g.conn = self.app.extensions["engine"].connect()
            uid = m.find_user_by(login="tierperson").id
            g.conn.close()

        def tier():
            with self.app.app_context():
                from flask import g
                g.conn = self.app.extensions["engine"].connect()
                result = m.user_tier(m.find_user(uid))
                g.conn.close()
                return result
        self.post(f"/users/{uid}/tier", {"user[tier]": "admin"}, method="put")
        self.assertEqual(tier(), m.ADMIN)
        self.post(f"/users/{uid}/tier", {"user[tier]": "manager"}, method="put")
        self.assertEqual(tier(), m.MANAGER)
        self.post(f"/users/{uid}/access", {}, method="delete")
        self.assertIsNone(tier())
        self.post(f"/users/{uid}/tier", {"user[tier]": "manager", "user[organization_id]": "1"}, method="put")
        self.assertEqual(tier(), m.MANAGER)
        # a super admin can't demote or remove themselves
        self.post(f"/users/{self.admin_id}/tier", {"user[tier]": "manager"}, method="put")
        self.post(f"/users/{self.admin_id}/access", {}, method="delete")
        self.assertIn("Listing users", self.text(self.c.get("/users")))


if __name__ == "__main__":
    unittest.main()
