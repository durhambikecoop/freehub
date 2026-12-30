"""View helpers producing the same markup as the Rails 2.3 helpers they replace."""
import os
import re
from datetime import date, datetime
from urllib.parse import quote_plus

from flask import current_app, g, request, session
from markupsafe import Markup, escape

from .textutil import ruby_str
from .timeutil import (
    all_zone_names, calendar_value, server_today, today, us_zone_names, zone_label,
)


def h(value):
    return escape(ruby_str(value) if not isinstance(value, Markup) else value)


def _attrs(attrs):
    out = []
    for k, v in attrs.items():
        if v is None or v is False:
            continue
        k = k.rstrip("_").replace("_", "-") if k.endswith("_") else k
        if v is True:
            v = k
        out.append(f' {k}="{escape(str(v))}"')
    return "".join(out)


def tag(name, attrs=None, content=None):
    attrs = attrs or {}
    if content is None:
        return Markup(f"<{name}{_attrs(attrs)} />")
    return Markup(f"<{name}{_attrs(attrs)}>{h(content)}</{name}>")


# ---------------------------------------------------------------------- urls

def to_query(params, prefix=None):
    """Rails Hash#to_query (sorted keys, nested hashes and arrays)."""
    parts = []
    if isinstance(params, dict):
        for k in sorted(params, key=str):
            v = params[k]
            key = f"{prefix}[{k}]" if prefix else str(k)
            if v is None:
                continue
            parts.extend(to_query(v, key) if isinstance(v, (dict, list)) else
                         [f"{quote_plus(key)}={quote_plus(ruby_str(v))}"])
    elif isinstance(params, list):
        for v in params:
            parts.append(f"{quote_plus(prefix + '[]')}={quote_plus(ruby_str(v))}")
    return parts


def with_query(path, params=None):
    q = "&".join(to_query(params or {}))
    return f"{path}?{q}" if q else path


def nested_params(args, name):
    """Rebuild Rails' nested params[name] hash from flat 'name[key]' / 'name[key][]' args."""
    out = {}
    prefix = name + "["
    for key in args.keys():
        if not key.startswith(prefix):
            continue
        m = re.match(re.escape(name) + r"\[([^\]]*)\](\[\])?$", key)
        if not m:
            continue
        if m.group(2):
            out[m.group(1)] = args.getlist(key)
        else:
            out[m.group(1)] = args.getlist(key)[-1]
    return out if out else None


# -------------------------------------------------------------------- assets

def asset_url(path):
    """Rails asset path with ?mtime cache buster."""
    full = os.path.join(current_app.config["PUBLIC_DIR"], path.lstrip("/"))
    try:
        return f"{path}?{int(os.path.getmtime(full))}"
    except OSError:
        return path


def image_tag(src, **attrs):
    path = src if src.startswith("/") else f"/images/{src}"
    alt = attrs.pop("alt", os.path.splitext(os.path.basename(src))[0].capitalize())
    return tag("img", {"alt": alt, "src": asset_url(path), **attrs})


def stylesheet_link_tag(name):
    path = name if name.startswith("/") else f"/stylesheets/{name}.css"
    return Markup(f'<link href="{asset_url(path)}" media="screen" rel="stylesheet" type="text/css" />')


def javascript_include_tag(*names):
    out = []
    for name in names:
        if name.startswith("http"):
            src = name
        else:
            path = name if name.startswith("/") else f"/javascripts/{name}"
            if not path.endswith(".js"):
                path += ".js"
            src = asset_url(path)
        out.append(f'<script src="{src}" type="text/javascript"></script>')
    return Markup("\n".join(out))


def javascript_include_all():
    """javascript_include_tag :all (Rails 2.3 order: defaults first, then the rest)."""
    js_dir = os.path.join(current_app.config["PUBLIC_DIR"], "javascripts")
    files = sorted(f for f in os.listdir(js_dir) if f.endswith(".js"))
    defaults = [f for f in ("prototype.js", "effects.js", "dragdrop.js", "controls.js", "application.js") if f in files]
    ordered = defaults + [f for f in files if f not in defaults]
    return javascript_include_tag(*ordered)


# ---------------------------------------------------------------------- csrf

def csrf_token():
    import secrets
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)
    return session["_csrf_token"]


def csrf_meta_tag():
    return Markup(f'<meta name="csrf-param" content="authenticity_token"/>\n'
                  f'<meta name="csrf-token" content="{escape(csrf_token())}"/>')


# --------------------------------------------------------------------- links

def _method_js(method, confirm=None):
    js = ("var f = document.createElement('form'); f.style.display = 'none'; "
          "this.parentNode.appendChild(f); f.method = 'POST'; f.action = this.href;")
    if method.lower() != "post":
        js += ("var m = document.createElement('input'); m.setAttribute('type', 'hidden'); "
               f"m.setAttribute('name', '_method'); m.setAttribute('value', '{method.lower()}'); f.appendChild(m);")
    js += ("var s = document.createElement('input'); s.setAttribute('type', 'hidden'); "
           f"s.setAttribute('name', 'authenticity_token'); s.setAttribute('value', '{csrf_token()}'); "
           "f.appendChild(s);f.submit();")
    if confirm:
        return f"if (confirm('{_js_escape(confirm)}')) {{ {js} }};return false;"
    return js + "return false;"


def _js_escape(s):
    return s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n")


def link_to(text, url, confirm=None, method=None, **attrs):
    a = {"href": url}
    if method:
        a["onclick"] = _method_js(method, confirm)
    elif confirm:
        a["onclick"] = f"return confirm('{_js_escape(confirm)}');"
    a.update(attrs)
    return Markup(f"<a{_attrs(a)}>{h(text)}</a>")


def link_to_function(text, js, **attrs):
    a = {"href": "#"}
    a.update(attrs)
    a["onclick"] = f"{js}; return false;"
    return Markup(f"<a{_attrs(a)}>{h(text)}</a>")


def tab_item(label, path):
    selected = "selected" if request.path == path else ""
    return Markup(f"<li class='{selected}'><a href='{escape(path)}'>{h(label)}</a></li>")


def cycle(*values, name="default"):
    cycles = g.setdefault("_cycles", {})
    i = cycles.get(name, 0)
    cycles[name] = i + 1
    return values[i % len(values)]


# --------------------------------------------------------------------- forms

def form_tag(action, method="post", **attrs):
    method = method.lower()
    form_method = "get" if method == "get" else "post"
    head = f"<form{_attrs({'action': action, **attrs, 'method': form_method})}>"
    if method == "get":
        return Markup(head)
    hidden = ""
    if method not in ("get", "post"):
        hidden += f'<input name="_method" type="hidden" value="{method}" />'
    hidden += f'<input name="authenticity_token" type="hidden" value="{escape(csrf_token())}" />'
    return Markup(f'{head}<div style="margin:0;padding:0;display:inline">{hidden}</div>')


def form_for(object_name, record, action, method=None, **attrs):
    """form_for: class/id from the record ('new_person' / 'edit_person_5')."""
    if record is not None and not record.get("id"):
        attrs.setdefault("class_", f"new_{object_name}")
        attrs.setdefault("id", f"new_{object_name}")
        method = method or "post"
    elif record is not None:
        attrs.setdefault("class_", f"edit_{object_name}")
        attrs.setdefault("id", f"edit_{object_name}_{record['id']}")
        method = method or "put"
    if "class_" in attrs:
        attrs["class"] = attrs.pop("class_")
    return form_tag(action, method or "post", **attrs)


def _with_errors(html, errors, field):
    if errors is not None and errors.on(field):
        return Markup(f'<div class="fieldWithErrors">{html}</div>')
    return Markup(html)


def _value(record, field):
    if record is None:
        return None
    return record.get(field)


def text_field(obj, field, record=None, errors=None, **attrs):
    a = {"id": f"{obj}_{field}", "name": f"{obj}[{field}]", "size": 30, "type": "text"}
    v = _value(record, field)
    if v is not None:
        a["value"] = ruby_str(v)
    a.update(_fix(attrs))
    return _with_errors(f"<input{_attrs(a)} />", errors, field)


def password_field(obj, field, record=None, errors=None, **attrs):
    a = {"id": f"{obj}_{field}", "name": f"{obj}[{field}]", "size": 30, "type": "password"}
    a.update(_fix(attrs))
    return _with_errors(f"<input{_attrs(a)} />", errors, field)


def text_area(obj, field, record=None, errors=None, **attrs):
    a = {"cols": 40, "id": f"{obj}_{field}", "name": f"{obj}[{field}]", "rows": 20}
    a.update(_fix(attrs))
    content = escape(ruby_str(_value(record, field)))
    return _with_errors(f"<textarea{_attrs(a)}>{content}</textarea>", errors, field)


def check_box(obj, field, record=None, errors=None, **attrs):
    a = {"id": f"{obj}_{field}", "name": f"{obj}[{field}]", "type": "checkbox", "value": "1"}
    if _value(record, field):
        a["checked"] = "checked"
    a.update(_fix(attrs))
    html = f'<input name="{obj}[{field}]" type="hidden" value="0" /><input{_attrs(a)} />'
    return _with_errors(html, errors, field)


def radio_button(obj, field, value, record=None, errors=None, **attrs):
    sval = ruby_str(value)
    a = {"id": f"{obj}_{field}_{sval.lower()}", "name": f"{obj}[{field}]", "type": "radio", "value": sval}
    if ruby_str(_value(record, field)) == sval:
        a["checked"] = "checked"
    a.update(_fix(attrs))
    return _with_errors(f"<input{_attrs(a)} />", errors, field)


def select(obj, field, choices, record=None, errors=None):
    current = _value(record, field)
    opts = []
    for label, value in choices:
        sel = ' selected="selected"' if ruby_str(value) == ruby_str(current) else ""
        opts.append(f'<option value="{escape(value)}"{sel}>{escape(label)}</option>')
    html = f'<select id="{obj}_{field}" name="{obj}[{field}]">' + "\n".join(opts) + "</select>"
    return _with_errors(html, errors, field)


def time_zone_select(obj, field, record=None, errors=None):
    current = _value(record, field)
    if not current:
        current = "Pacific Time (US & Canada)"

    def options(names):
        out = []
        for n in names:
            sel = ' selected="selected"' if n == current else ""
            out.append(f'<option value="{escape(n)}"{sel}>{escape(zone_label(n))}</option>')
        return "\n".join(out)

    html = (f'<select id="{obj}_{field}" name="{obj}[{field}]">'
            + options(us_zone_names())
            + '<option value="" disabled="disabled">-------------</option>\n'
            + options(all_zone_names()) + "</select>")
    return _with_errors(html, errors, field)


def submit(obj, value):
    return Markup(f'<input id="{obj}_submit" name="commit" type="submit" value="{escape(value)}" />')


def sanitize_to_id(name):
    return re.sub(r"[^-a-zA-Z0-9:.]", "_", name.replace("]", ""))


def text_field_tag(name, value=None, **attrs):
    a = {"id": sanitize_to_id(name), "name": name, "type": "text"}
    if value is not None and value != "":
        a["value"] = ruby_str(value)
    a.update(_fix(attrs))
    return Markup(f"<input{_attrs(a)} />")


def password_field_tag(name, **attrs):
    a = {"id": sanitize_to_id(name), "name": name, "type": "password"}
    a.update(_fix(attrs))
    return Markup(f"<input{_attrs(a)} />")


def hidden_field_tag(name, value):
    return Markup(f'<input id="{sanitize_to_id(name)}" name="{name}" type="hidden" value="{escape(ruby_str(value))}" />')


def check_box_tag(name, value="1", checked=False, **attrs):
    a = {"id": sanitize_to_id(name), "name": name, "type": "checkbox", "value": ruby_str(value)}
    if checked:
        a["checked"] = "checked"
    a.update(_fix(attrs))
    return Markup(f"<input{_attrs(a)} />")


def radio_button_tag(name, value, checked=False):
    sval = ruby_str(value)
    a = {"id": f"{sanitize_to_id(name)}_{sanitize_to_id(sval).lower()}", "name": name, "type": "radio", "value": sval}
    if checked:
        a["checked"] = "checked"
    return Markup(f"<input{_attrs(a)} />")


def submit_tag(value):
    return Markup(f'<input name="commit" type="submit" value="{escape(value)}" />')


def _fix(attrs):
    out = {}
    for k, v in attrs.items():
        out["class" if k in ("class_", "cls") else k] = v
    return out


def calendar_date_select_tag(name, value=None, time=False, years_back=3, years_ahead=1):
    """calendar_date_select gem's tag, with format :hyphen_ampm."""
    y = today().year
    opts = (f"{{time:true, year_range:[{y - years_back}, {y + years_ahead}]}}" if time
            else f"{{year_range:[{y - years_back}, {y + years_ahead}]}}")
    field = (f'<input id="{escape(name)}" name="{escape(name)}" type="text" '
             f'value="{escape(calendar_value(value, time))}" />')
    img = (f'<img alt="Calendar" class="calendar_date_select_popup_icon" '
           f'onclick="new CalendarDateSelect( $(this).previous(), {opts} );" '
           f'src="{asset_url("/images/calendar_date_select/calendar.gif")}" '
           f'style="border:0px; cursor:pointer;" />')
    return Markup(f"{field} {img}")


def calendar_date_select_includes(style="silver"):
    return Markup("\n".join([
        javascript_include_tag("calendar_date_select/calendar_date_select.js"),
        javascript_include_tag("calendar_date_select/format_hyphen_ampm.js"),
        stylesheet_link_tag(f"calendar_date_select/{style}"),
    ]))


def error_messages_for(object_name, errors):
    if not errors:
        return Markup("")
    n = len(errors)
    header = f"{n} error{'s' if n != 1 else ''} prohibited this {object_name.replace('_', ' ')} from being saved"
    items = "".join(f"<li>{escape(m)}</li>" for m in errors.full_messages())
    return Markup(f'<div class="errorExplanation" id="errorExplanation"><h2>{escape(header)}</h2>'
                  f'<p>There were problems with the following fields:</p><ul>{items}</ul></div>')


def labeled_value(label, value):
    return Markup(f"<li>\n  <div class='label'>{h(label)}</div>\n  <div class='value'>{h(value)}</div>\n</li>\n")


def paginating_links(pager, base_path, params=None):
    """paginating_find's paginating_links (window_size 2, always show anchors)."""
    params = dict(params or {})

    def link(n):
        params["page"] = n
        return str(link_to(n, with_query(base_path, params)))

    window = [p for p in range(pager.page - 1, pager.page + 2) if pager.first_page <= p <= pager.last_page]
    html = ""
    if window and pager.first_page not in window:
        html += link(pager.first_page)
        if window[0] - 1 != pager.first_page:
            html += " ... "
        html += " "
    for p in window:
        html += str(p) if p == pager.page else link(p)
        html += " "
    if window and pager.last_page not in window:
        if window[-1] + 1 != pager.last_page:
            html += " ... "
        html += link(pager.last_page)
    return Markup(html)


def note_text(note):
    if not note:
        return None
    return Markup(str(escape(note.get("text") or "")).replace("\n", "<br>"))


HELPERS = {
    name: obj for name, obj in list(globals().items())
    if callable(obj) and not name.startswith("_") and name not in ("escape", "quote_plus", "Markup")
}
