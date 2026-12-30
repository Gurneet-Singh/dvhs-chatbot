"""Reads the school's online calendar, which has events such as prom and graduation.

The calendar is downloaded at most once an hour. If it can't be reached, the
last downloaded copy is used.
"""

import json
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events
import requests

from database import DATA_FOLDER
from schedules import fall_year, full_date, year_name

CALENDAR_PAGE = "https://dvhs.srvusd.net/Calendar/index.html"
SAVED_COPY = DATA_FOLDER / "events.json"
MAX_AGE_SECONDS = 3600
SCHOOL_TIME = ZoneInfo("America/Los_Angeles")

# Calendar entries that say which bell schedule a day uses, and the ordinary ones among them.
DAILY_SCHEDULE = re.compile(r"(bell|block|rally) sched|block (wed|thur)|finals", re.I)
NORMAL_DAY = re.compile(r"^(Monday Bell|Tues/Fri Bell|Wed Block|Thursday Block) Schedule$", re.I)


def today():
    return datetime.now(SCHOOL_TIME).date()


def get_events(year):
    """Return a school year's events as text, split into past and upcoming."""
    past, upcoming = [], []
    for event in load_events():
        if (year_name(fall_year(date.fromisoformat(event["first"]))) != year
                or DAILY_SCHEDULE.search(event["name"])):
            continue
        is_over = date.fromisoformat(event["last"]) < today()
        (past if is_over else upcoming).append(describe(event))
    past_text = "\n".join(past) or "Nothing listed."
    upcoming_text = "\n".join(upcoming) or "Nothing listed yet."
    return (f"DVHS online calendar, {year} school year. Today is {full_date(today())}.\n\n"
            f"ALREADY HAPPENED:\n{past_text}\n\n"
            f"TODAY OR COMING UP:\n{upcoming_text}")


def get_daily_schedules():
    """Return the bell schedule for each day in the next three weeks, and later unusual days."""
    lines = []
    for event in load_events():
        first = date.fromisoformat(event["first"])
        if first < today() or not DAILY_SCHEDULE.search(event["name"]):
            continue
        if first <= today() + timedelta(days=21) or not NORMAL_DAY.match(event["name"]):
            lines.append(describe(event))
    return "\n".join(lines)


def describe(event):
    first, last = date.fromisoformat(event["first"]), date.fromisoformat(event["last"])
    when = full_date(first)
    if last > first:
        when += f" to {full_date(last)}"
    if event["time"]:
        when += f", {event['time']}"
    place = f" (at {event['place']})" if event["place"] else ""
    return f"- {when}: {event['name']}{place}"


def load_events():
    saved = json.loads(SAVED_COPY.read_text(encoding="utf-8")) if SAVED_COPY.exists() else None
    if saved and time.time() - saved["checked"] < MAX_AGE_SECONDS:
        return saved["events"]
    try:
        events = download_events()
    except (requests.RequestException, ValueError):
        if not saved:
            raise
        events = saved["events"]
    DATA_FOLDER.mkdir(exist_ok=True)
    SAVED_COPY.write_text(json.dumps({"checked": time.time(), "events": events}), encoding="utf-8")
    return events


def download_events():
    """Download two past and two future years of events from the school's Google calendars."""
    page = requests.get(CALENDAR_PAGE, timeout=15)
    page.raise_for_status()
    calendar_ids = set(re.findall(r"data-gcalendarid='([^']+@group\.calendar\.google\.com)'", page.text))
    start = today().replace(month=7, day=1) - timedelta(days=730)
    end = start + timedelta(days=1460)

    events = {}  # Keyed by date and name, because the calendars repeat each other.
    for calendar_id in sorted(calendar_ids):
        response = requests.get(
            f"https://calendar.google.com/calendar/ical/{quote(calendar_id)}/public/basic.ics", timeout=15)
        response.raise_for_status()
        calendar = icalendar.Calendar.from_ical(response.content)
        for entry in recurring_ical_events.of(calendar).between(start, end):
            event = read_event(entry)
            events[event["first"], event["name"].lower()] = event
    if not events:
        raise ValueError("The school's calendar page has no events")
    return sorted(events.values(), key=lambda event: (event["first"], event["name"]))


def read_event(entry):
    first = entry["DTSTART"].dt
    last = entry["DTEND"].dt if "DTEND" in entry else first
    hours = ""
    if isinstance(first, datetime):
        first, last = first.astimezone(SCHOOL_TIME), last.astimezone(SCHOOL_TIME)
        hours = clock_time(first)
        if last > first:
            hours += f" to {clock_time(last)}"
        first, last = first.date(), last.date()
    else:
        last = max(first, last - timedelta(days=1))  # All-day events store the day after they end.
    return {
        "name": single_line(entry.get("SUMMARY", "Untitled")),
        "place": single_line(entry.get("LOCATION", "")),
        "first": first.isoformat(),
        "last": last.isoformat(),
        "time": hours,
    }


def single_line(text):
    return " ".join(str(text).split())


def clock_time(moment):
    return f"{moment.hour % 12 or 12}:{moment:%M %p}"
