"""Summary report (VisitsSummary), counted by local date.

Compared with the legacy report, two bugs are fixed:
  * visits are grouped by the shop's local date (the old query grouped by UTC date,
    so evening visits on the US east coast landed on the next day), and
  * counts are summed (the old code overwrote the volunteer/member/patron counts
    when one day had more than one matching group of visits).
The chart, formerly a Google Image Charts URL (a service shut down in 2019), is
drawn as inline SVG with the same size, colors and legend.
"""
from datetime import timedelta

from markupsafe import Markup, escape

from . import models as m
from .timeutil import date_short


class VisitsDay:
    def __init__(self, date):
        self.date = date
        self.staff = self.member = self.volunteer = self.patron = 0

    def add_visit(self, staff, member, volunteer):
        if staff:
            if volunteer:
                self.staff += 1
            else:
                self.member += 1  # count non-volunteering staff as members
        elif volunteer:
            self.volunteer += 1
        elif member:
            self.member += 1
        else:
            self.patron += 1

    @property
    def total(self):
        return self.staff + self.member + self.volunteer + self.patron

    def add_values(self, day):
        self.staff += day.staff
        self.volunteer += day.volunteer
        self.member += day.member
        self.patron += day.patron


class VisitsWeek:
    def __init__(self, date):
        # Sunday-based weeks; Python's weekday() is Monday=0
        self.start = date - timedelta(days=(date.weekday() + 1) % 7)
        self.days = [None] * 7
        self.total_day = VisitsDay(None)

    def contains(self, date):
        return self.start <= date < self.start + timedelta(days=7)

    def add_day(self, day):
        if not self.contains(day.date):
            return
        self.days[(day.date.weekday() + 1) % 7] = day
        self.total_day.add_values(day)


class VisitsSummary:
    def __init__(self, organization, from_date=None, to_date=None):
        self.organization = organization
        self.from_date, self.to_date = from_date, to_date
        self._days = None
        self._weeks = None

    def summarize_days(self):
        by_date = {}
        for local_date, staff, member, volunteer in m.summary_rows(self.organization, self.from_date, self.to_date):
            day = by_date.get(local_date)
            if day is None:
                day = by_date[local_date] = VisitsDay(local_date)
            day.add_visit(staff, member, volunteer)
        return [by_date[d] for d in sorted(by_date)]

    def fill_empty_days(self, days):
        if not days:
            return []
        start = self.from_date or days[0].date
        end = self.to_date or days[-1].date
        filled = []
        if days[0].date > start:
            filled.append(VisitsDay(start))
        for day in days:
            while filled and filled[-1].date + timedelta(days=1) < day.date:
                filled.append(VisitsDay(filled[-1].date + timedelta(days=1)))
            filled.append(day)
        while filled[-1].date + timedelta(days=1) < end:
            filled.append(VisitsDay(filled[-1].date + timedelta(days=1)))
        return filled

    @property
    def days(self):
        if self._days is None:
            self._days = self.fill_empty_days(self.summarize_days())
        return self._days

    @property
    def weeks(self):
        if self._weeks is None:
            weeks, week = [], None
            for day in self.days:
                if week is None or not week.contains(day.date):
                    week = VisitsWeek(day.date)
                    weeks.append(week)
                week.add_day(day)
            self._weeks = weeks
        return self._weeks


SERIES = [("Total", "74A3FB", "total"), ("Staff", "F9B639", "staff"), ("Volunteer", "A3FB74", "volunteer"),
          ("Member", "FB8974", "member"), ("Patron", "CC74FB", "patron")]


def chart_svg(weeks, width=840, height=120):
    """Line chart of weekly totals, laid out like the old Google chart (legend on the right)."""
    if not weeks:
        return Markup("")
    legend_w, axis_h, pad = 80, 16, 4
    plot_w, plot_h = width - legend_w - pad * 2, height - axis_h - pad * 2
    values = {key: [getattr(w.total_day, key) for w in weeks] for _, _, key in SERIES}
    top = max(max(v) for v in values.values()) or 1
    n = len(weeks)

    def x(i):
        return pad + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)

    def y(v):
        return pad + plot_h - plot_h * v / top

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}" style="display:block" role="img" aria-label="Visits by week">',
             f'<rect width="{width}" height="{height}" fill="#fff"/>',
             f'<line x1="{pad}" y1="{pad + plot_h}" x2="{pad + plot_w}" y2="{pad + plot_h}" stroke="#666"/>']
    for label, color, key in SERIES:
        pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(values[key]))
        parts.append(f'<polyline fill="none" stroke="#{color}" stroke-width="2" points="{pts}"/>')
    ty = height - 3
    parts.append(f'<text x="{pad}" y="{ty}" font-size="11" font-family="Arial,sans-serif" fill="#666">'
                 f'{escape(date_short(weeks[0].start))}</text>')
    parts.append(f'<text x="{pad + plot_w}" y="{ty}" font-size="11" font-family="Arial,sans-serif" fill="#666" '
                 f'text-anchor="end">{escape(date_short(weeks[-1].start))}</text>')
    lx = width - legend_w + 6
    for i, (label, color, _) in enumerate(SERIES):
        ly = pad + 14 + i * 16
        parts.append(f'<rect x="{lx}" y="{ly - 8}" width="10" height="8" fill="#{color}"/>')
        parts.append(f'<text x="{lx + 14}" y="{ly}" font-size="11" font-family="Arial,sans-serif" fill="#333">'
                     f'{label}</text>')
    parts.append("</svg>")
    return Markup("".join(parts))
