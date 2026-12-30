"""String helpers that reproduce Rails 2.3 / Ruby 1.8 behavior."""
import re


def _ascii_lower(s):
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in s)


def _ascii_upper(s):
    return "".join(chr(ord(c) - 32) if "a" <= c <= "z" else c for c in s)


def ruby_downcase(s):
    return _ascii_lower(s)


def ruby_upcase(s):
    return _ascii_upper(s)


def ruby_capitalize(s):
    return _ascii_upper(s[:1]) + _ascii_lower(s[1:]) if s else s


def underscore(word):
    word = word.replace("::", "/")
    word = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", word)
    word = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", word)
    return _ascii_lower(word.replace("-", "_"))


def humanize(word):
    word = re.sub(r"_id$", "", word)
    return ruby_capitalize(word.replace("_", " "))


def titleize(word):
    """ActiveSupport 2.3 String#titleize, quirks included.

    'mcdonald' -> 'Mcdonald', 'McDonald' -> 'Mc Donald', 'smith-jones' -> 'Smith Jones'
    """
    return re.sub(r"\b('?[a-z])", lambda m: ruby_capitalize(m.group(1)),
                  humanize(underscore(word)))


def blank(value):
    return value is None or (isinstance(value, str) and value.strip() == "")


def ruby_str(value):
    """Ruby's to_s for values shown in templates: true/false/nil -> 'true'/'false'/''."""
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def csv_field(value):
    """Ruby 1.8 CSV.generate_line field encoding."""
    if value is None:
        return ""
    if value is True:
        return "true"
    if value is False:
        return "false"
    s = str(value)
    if s == "":
        return '""'
    if any(c in s for c in ',"\r\n'):
        return '"' + s.replace('"', '""') + '"'
    return s


def csv_line(values):
    """Ruby 1.8 CSV.generate_line: no trailing newline."""
    return ",".join(csv_field(v) for v in values)
