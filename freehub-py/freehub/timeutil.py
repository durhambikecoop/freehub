"""Time zones and date/time formatting, matching the legacy Rails 2.3 behavior."""
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import g

UTC = timezone.utc
DEFAULT_TIMEZONE = "Pacific Time (US & Canada)"

# ActiveSupport::TimeZone::MAPPING (Rails 2.3), in Rails' own order.
ZONES = [
    ("International Date Line West", "Pacific/Midway"),
    ("Midway Island", "Pacific/Midway"),
    ("Samoa", "Pacific/Pago_Pago"),
    ("Hawaii", "Pacific/Honolulu"),
    ("Alaska", "America/Juneau"),
    ("Pacific Time (US & Canada)", "America/Los_Angeles"),
    ("Tijuana", "America/Tijuana"),
    ("Mountain Time (US & Canada)", "America/Denver"),
    ("Arizona", "America/Phoenix"),
    ("Chihuahua", "America/Chihuahua"),
    ("Mazatlan", "America/Mazatlan"),
    ("Central Time (US & Canada)", "America/Chicago"),
    ("Saskatchewan", "America/Regina"),
    ("Guadalajara", "America/Mexico_City"),
    ("Mexico City", "America/Mexico_City"),
    ("Monterrey", "America/Monterrey"),
    ("Central America", "America/Guatemala"),
    ("Eastern Time (US & Canada)", "America/New_York"),
    ("Indiana (East)", "America/Indiana/Indianapolis"),
    ("Bogota", "America/Bogota"),
    ("Lima", "America/Lima"),
    ("Quito", "America/Lima"),
    ("Atlantic Time (Canada)", "America/Halifax"),
    ("Caracas", "America/Caracas"),
    ("La Paz", "America/La_Paz"),
    ("Santiago", "America/Santiago"),
    ("Newfoundland", "America/St_Johns"),
    ("Brasilia", "America/Sao_Paulo"),
    ("Buenos Aires", "America/Argentina/Buenos_Aires"),
    ("Georgetown", "America/Argentina/San_Juan"),
    ("Greenland", "America/Godthab"),
    ("Mid-Atlantic", "Atlantic/South_Georgia"),
    ("Azores", "Atlantic/Azores"),
    ("Cape Verde Is.", "Atlantic/Cape_Verde"),
    ("Dublin", "Europe/Dublin"),
    ("Edinburgh", "Europe/Dublin"),
    ("Lisbon", "Europe/Lisbon"),
    ("London", "Europe/London"),
    ("Casablanca", "Africa/Casablanca"),
    ("Monrovia", "Africa/Monrovia"),
    ("UTC", "Etc/UTC"),
    ("Belgrade", "Europe/Belgrade"),
    ("Bratislava", "Europe/Bratislava"),
    ("Budapest", "Europe/Budapest"),
    ("Ljubljana", "Europe/Ljubljana"),
    ("Prague", "Europe/Prague"),
    ("Sarajevo", "Europe/Sarajevo"),
    ("Skopje", "Europe/Skopje"),
    ("Warsaw", "Europe/Warsaw"),
    ("Zagreb", "Europe/Zagreb"),
    ("Brussels", "Europe/Brussels"),
    ("Copenhagen", "Europe/Copenhagen"),
    ("Madrid", "Europe/Madrid"),
    ("Paris", "Europe/Paris"),
    ("Amsterdam", "Europe/Amsterdam"),
    ("Berlin", "Europe/Berlin"),
    ("Bern", "Europe/Berlin"),
    ("Rome", "Europe/Rome"),
    ("Stockholm", "Europe/Stockholm"),
    ("Vienna", "Europe/Vienna"),
    ("West Central Africa", "Africa/Algiers"),
    ("Bucharest", "Europe/Bucharest"),
    ("Cairo", "Africa/Cairo"),
    ("Helsinki", "Europe/Helsinki"),
    ("Kyiv", "Europe/Kiev"),
    ("Riga", "Europe/Riga"),
    ("Sofia", "Europe/Sofia"),
    ("Tallinn", "Europe/Tallinn"),
    ("Vilnius", "Europe/Vilnius"),
    ("Athens", "Europe/Athens"),
    ("Istanbul", "Europe/Istanbul"),
    ("Minsk", "Europe/Minsk"),
    ("Jerusalem", "Asia/Jerusalem"),
    ("Harare", "Africa/Harare"),
    ("Pretoria", "Africa/Johannesburg"),
    ("Moscow", "Europe/Moscow"),
    ("St. Petersburg", "Europe/Moscow"),
    ("Volgograd", "Europe/Moscow"),
    ("Kuwait", "Asia/Kuwait"),
    ("Riyadh", "Asia/Riyadh"),
    ("Nairobi", "Africa/Nairobi"),
    ("Baghdad", "Asia/Baghdad"),
    ("Tehran", "Asia/Tehran"),
    ("Abu Dhabi", "Asia/Muscat"),
    ("Muscat", "Asia/Muscat"),
    ("Baku", "Asia/Baku"),
    ("Tbilisi", "Asia/Tbilisi"),
    ("Yerevan", "Asia/Yerevan"),
    ("Kabul", "Asia/Kabul"),
    ("Ekaterinburg", "Asia/Yekaterinburg"),
    ("Islamabad", "Asia/Karachi"),
    ("Karachi", "Asia/Karachi"),
    ("Tashkent", "Asia/Tashkent"),
    ("Chennai", "Asia/Kolkata"),
    ("Kolkata", "Asia/Kolkata"),
    ("Mumbai", "Asia/Kolkata"),
    ("New Delhi", "Asia/Kolkata"),
    ("Kathmandu", "Asia/Kathmandu"),
    ("Astana", "Asia/Dhaka"),
    ("Dhaka", "Asia/Dhaka"),
    ("Sri Jayawardenepura", "Asia/Colombo"),
    ("Almaty", "Asia/Almaty"),
    ("Novosibirsk", "Asia/Novosibirsk"),
    ("Rangoon", "Asia/Yangon"),
    ("Bangkok", "Asia/Bangkok"),
    ("Hanoi", "Asia/Bangkok"),
    ("Jakarta", "Asia/Jakarta"),
    ("Krasnoyarsk", "Asia/Krasnoyarsk"),
    ("Beijing", "Asia/Shanghai"),
    ("Chongqing", "Asia/Chongqing"),
    ("Hong Kong", "Asia/Hong_Kong"),
    ("Urumqi", "Asia/Urumqi"),
    ("Kuala Lumpur", "Asia/Kuala_Lumpur"),
    ("Singapore", "Asia/Singapore"),
    ("Taipei", "Asia/Taipei"),
    ("Perth", "Australia/Perth"),
    ("Irkutsk", "Asia/Irkutsk"),
    ("Ulaan Bataar", "Asia/Ulaanbaatar"),
    ("Seoul", "Asia/Seoul"),
    ("Osaka", "Asia/Tokyo"),
    ("Sapporo", "Asia/Tokyo"),
    ("Tokyo", "Asia/Tokyo"),
    ("Yakutsk", "Asia/Yakutsk"),
    ("Darwin", "Australia/Darwin"),
    ("Adelaide", "Australia/Adelaide"),
    ("Canberra", "Australia/Melbourne"),
    ("Melbourne", "Australia/Melbourne"),
    ("Sydney", "Australia/Sydney"),
    ("Brisbane", "Australia/Brisbane"),
    ("Hobart", "Australia/Hobart"),
    ("Vladivostok", "Asia/Vladivostok"),
    ("Guam", "Pacific/Guam"),
    ("Port Moresby", "Pacific/Port_Moresby"),
    ("Magadan", "Asia/Magadan"),
    ("Solomon Is.", "Asia/Magadan"),
    ("New Caledonia", "Pacific/Noumea"),
    ("Fiji", "Pacific/Fiji"),
    ("Kamchatka", "Asia/Kamchatka"),
    ("Marshall Is.", "Pacific/Majuro"),
    ("Auckland", "Pacific/Auckland"),
    ("Wellington", "Pacific/Auckland"),
    ("Nuku'alofa", "Pacific/Tongatapu"),
]
ZONE_MAP = dict(ZONES)
US_ZONE_NAMES = ["Hawaii", "Alaska", "Pacific Time (US & Canada)", "Arizona",
                 "Mountain Time (US & Canada)", "Central Time (US & Canada)",
                 "Eastern Time (US & Canada)", "Indiana (East)"]


def _std_offset(name):
    """Base (non-DST) UTC offset in seconds, as Rails 2.3 displayed it."""
    tz = ZoneInfo(ZONE_MAP[name])
    now = datetime.now(UTC).astimezone(tz)
    return int((now.utcoffset() - (now.dst() or timedelta(0))).total_seconds())


def formatted_offset(seconds):
    sign = "-" if seconds < 0 else "+"
    seconds = abs(seconds)
    return f"{sign}{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}"


def zone_label(name):
    return f"(GMT{formatted_offset(_std_offset(name))}) {name}"


def _sorted(names):
    return sorted(names, key=lambda n: (_std_offset(n), n))


def all_zone_names():
    return _sorted([n for n, _ in ZONES])


def us_zone_names():
    return _sorted(US_ZONE_NAMES)


def zone():
    """The current request's ZoneInfo (organization's timezone or the default)."""
    name = getattr(g, "timezone_name", None) or DEFAULT_TIMEZONE
    return ZoneInfo(ZONE_MAP.get(name, ZONE_MAP[DEFAULT_TIMEZONE]))


def zone_name():
    return getattr(g, "timezone_name", None) or DEFAULT_TIMEZONE


def utcnow():
    """Naive UTC 'now', truncated to seconds, as stored in the database."""
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def now_local():
    return datetime.now(UTC).astimezone(zone())


def today():
    """Time.zone.today: today's date in the organization's timezone."""
    return now_local().date()


def server_today():
    """Date.today on the legacy server, which ran in UTC."""
    return datetime.now(UTC).date()


def to_local(dt):
    """Naive-UTC datetime from the DB -> aware local datetime."""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC).astimezone(zone())


def local_to_utc(dt):
    """Naive local datetime -> naive UTC datetime for the DB."""
    return dt.replace(tzinfo=zone()).astimezone(UTC).replace(tzinfo=None)


def local_midnight_utc(d):
    """UTC instant (naive) of local midnight starting date d."""
    return local_to_utc(datetime(d.year, d.month, d.day))


def utc_midnight(d):
    return datetime(d.year, d.month, d.day)


# ---------------------------------------------------------------- formatting
# The helpers accept DB datetimes (naive UTC) and convert to local time, like a
# Rails TimeWithZone would. Dates are formatted as-is.

def _localize(value):
    if isinstance(value, datetime):
        return to_local(value) if value.tzinfo is None else value
    return value


def time_short(dt):
    if dt is None:
        return None
    dt = _localize(dt)
    return dt.strftime("%I:%M %p").lstrip("0").lower()


def datetime_short(dt):
    if dt is None:
        return None
    return _localize(dt).strftime("%Y-%m-%d %H:%M")


def date_long(d):
    if d is None:
        return None
    return _localize(d).strftime("%a %b %d %Y")


def datetime_long(dt):
    if dt is None:
        return None
    return f"{date_long(dt)} {time_short(dt)}"


def date_short(d):
    if d is None:
        return None
    return _localize(d).strftime("%d-%b-%y")


def date_db(d):
    if d is None:
        return None
    return d.strftime("%Y-%m-%d")


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def distance_of_time_in_words(from_time, to_time):
    """distance_of_time_in_words (include_seconds = false), as the live server renders it.

    The deployed site uses the Rails 3.2 rules (e.g. '8 days', 'over 1 year'), not
    Rails 2.3's, so those are reproduced here.
    """
    from calendar import isleap
    if from_time > to_time:
        from_time, to_time = to_time, from_time
    minutes = ruby_round((to_time - from_time).total_seconds() / 60.0)
    if minutes <= 1:
        return "less than a minute" if minutes == 0 else "1 minute"
    if minutes <= 44:
        return f"{minutes} minutes"
    if minutes <= 89:
        return "about 1 hour"
    if minutes <= 1439:
        return f"about {_plural(ruby_round(minutes / 60.0), 'hour')}"
    if minutes <= 2519:
        return "1 day"
    if minutes <= 43199:
        return _plural(ruby_round(minutes / 1440.0), "day")
    if minutes <= 86399:
        return "about 1 month"
    if minutes <= 525599:
        return _plural(ruby_round(minutes / 43200.0), "month")
    fyear = from_time.year + (1 if from_time.month >= 3 else 0)
    tyear = to_time.year - (1 if to_time.month < 3 else 0)
    leap_years = 0 if fyear > tyear else sum(1 for y in range(fyear, tyear + 1) if isleap(y))
    minutes -= leap_years * 1440
    years, remainder = divmod(minutes, 525600)
    if remainder < 131400:
        return f"about {_plural(years, 'year')}"
    if remainder < 394200:
        return f"over {_plural(years, 'year')}"
    return f"almost {_plural(years + 1, 'year')}"


def time_ago_in_words(dt):
    if dt is None:
        return None
    return distance_of_time_in_words(dt, utcnow())


def ruby_round(x, digits=0):
    """Round half away from zero, like Ruby's Float#round."""
    from decimal import ROUND_HALF_UP, Decimal
    q = Decimal(1).scaleb(-digits)
    r = Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP)
    return int(r) if digits == 0 else float(r)


# ------------------------------------------------------------------- parsing

_DT_RE = re.compile(
    r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})"
    r"(?:[ T]+(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*([AaPp][Mm])?)?\s*$")
_US_RE = re.compile(
    r"^\s*(\d{1,2})/(\d{1,2})/(\d{4})"
    r"(?:\s+(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*([AaPp][Mm])?)?\s*$")


def _parse_parts(s):
    m = _DT_RE.match(s)
    if m:
        y, mo, d, h, mi, sec, ampm = m.groups()
    else:
        m = _US_RE.match(s)
        if not m:
            return None
        mo, d, y, h, mi, sec, ampm = m.groups()
    try:
        hour = int(h) if h else 0
        if ampm:
            pm = ampm.lower() == "pm"
            if pm and hour < 12:
                hour += 12
            if not pm and hour == 12:
                hour = 0
        return datetime(int(y), int(mo), int(d), hour, int(mi or 0), int(sec or 0))
    except ValueError:
        return None


def parse_local_datetime(value):
    """Parse a form datetime (local time) -> naive UTC datetime, or None."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    parsed = _parse_parts(s)
    return local_to_utc(parsed) if parsed else None


def parse_date(value):
    if value is None:
        return None
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    parsed = _parse_parts(s)
    return parsed.date() if parsed else None


def calendar_value(value, with_time=False):
    """Format a value for a calendar_date_select field (format :hyphen_ampm)."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    if with_time and isinstance(value, datetime):
        return _localize(value).strftime("%Y-%m-%d %I:%M %p")
    if isinstance(value, datetime):
        value = _localize(value).date()
    return value.strftime("%Y-%m-%d")
