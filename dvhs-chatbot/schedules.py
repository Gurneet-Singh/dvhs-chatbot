"""Turns the bell schedule and district calendar PDFs into plain lists.

Both PDFs put tables side by side, so extracting their text mixes the columns
together. This uses the position of each word to keep the tables apart.
"""

import io
import re
from datetime import date, datetime

import pdfplumber

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
TIME = r"\d{1,2}:\d{2} [AP]M"
PERIOD_NAMES = {"Stu Support": "Student Support", "B Period": "Period B", "B": "Period B"}
MIN_FINAL_MINUTES = 100  # Shorter periods on a finals day are regular classes.


def fall_year(day):
    """Return the year a day's school year began. A new one starts in July."""
    return day.year if day.month >= 7 else day.year - 1


def year_name(fall):
    """Turn 2026 into "2026-27"."""
    return f"{fall}-{(fall + 1) % 100:02}"


def full_date(day):
    return f"{day:%A}, {MONTHS[day.month - 1]} {day.day}, {day.year}"


def date_in_school_year(fall, month, day):
    return date(fall if month >= 7 else fall + 1, month, day)


def read_schedule_pdf(content):
    """Return the text of each table or calendar, or [] if the PDF isn't a schedule."""
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        text = pdf.pages[0].extract_text() or ""
        years = re.search(r"(20\d\d)\s*[-–]\s*(?:20)?(\d\d)", text)
        if not years or len(pdf.pages) > 5:
            return []
        fall = int(years[1])
        if "INSTRUCTIONAL CALENDAR" in text.upper():
            return read_calendar(pdf.pages[0], fall)
        if "Passing" in text:
            return [table for page in pdf.pages for table in read_bell_tables(page, fall)]
    return []


def group_lines(words):
    """Join words at the same height into lines of text, from top to bottom."""
    lines = []
    for word in sorted(words, key=lambda word: (word["top"], word["x0"])):
        if lines and abs(lines[-1][0]["top"] - word["top"]) < 4:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [" ".join(word["text"] for word in sorted(line, key=lambda word: word["x0"]))
            for line in lines]


def read_calendar(page, fall):
    words = page.extract_words()
    headings = [word for word in words if word["text"].isupper() and word["text"].capitalize() in MONTHS]
    if len(headings) != 12:
        return []

    # July to December run down the left half of the page, January to June down the right.
    middle = page.width / 2
    left = [heading for heading in headings if heading["x0"] <= middle]
    right = [heading for heading in headings if heading["x0"] > middle]
    # The month grids on the right start with an "S" for Sunday, just past the left half's text.
    left_edge_of_grids = min(word["x0"] for word in words
                             if word["text"] == "S" and word["x0"] > middle - 25)

    entries = []
    for column, right_edge in ((left, left_edge_of_grids), (right, page.width)):
        column.sort(key=lambda heading: heading["top"])
        tops = [heading["top"] for heading in column]
        tallest = max(below - above for above, below in zip(tops, tops[1:]))
        for heading, bottom in zip(column, tops[1:] + [tops[-1] + tallest]):
            month_words = [word for word in words
                           if heading["x0"] - 4 <= word["x0"] < right_edge - 4
                           and heading["top"] + 4 < word["top"] < bottom - 4]
            month = MONTHS.index(heading["text"].capitalize()) + 1
            entries += read_month(month_words, fall, month)
    entries.sort(key=lambda entry: entry[0])
    lines = "\n".join(f"- {text}" for _, text in entries)
    return [f"San Ramon Valley Unified School District calendar for the {year_name(fall)} "
            f"school year. It covers all schools. TK-8 items don't apply to DVHS.\n{lines}"]


def read_month(words, fall, month):
    """Return a (first date, text) pair for each entry listed under a month."""
    items = []
    for line in group_lines(words):
        line = re.sub(r"\d+ (New )?(Students|Teachers)\b( /)?", "", line).strip()
        if re.match(r"(TBD|\d{1,2}([-/]\d{1,2})*) ", line):
            items.append(line)
        elif line and items:
            items[-1] += " " + line  # A long entry that wrapped onto another line.

    entries = []
    for item in items:
        days, name = item.split(" ", 1)
        if "final" in name.lower():
            name += " (first semester)" if month >= 7 else " (second semester)"
        if days == "TBD":
            first = date_in_school_year(fall, month, 1)
            when = f"{MONTHS[month - 1]} {first.year}, day to be decided"
        else:
            dates = [date_in_school_year(fall, month, int(day)) for day in re.findall(r"\d+", days)]
            first = dates[0]
            when = (" and " if "/" in days else " to ").join(map(full_date, dates))
        entries.append((first, f"{when}: {name}"))
    return entries


def read_bell_tables(page, fall):
    """Return the text of each bell schedule on a page."""
    words = page.extract_words()
    headings = [word for word in words if word["text"] in ("Grades", "Grade")]
    if not headings:
        return []

    centers = []
    for heading in sorted(headings, key=lambda word: word["x0"]):
        if not centers or heading["x0"] + 25 - centers[-1] > 60:
            centers.append(heading["x0"] + 25)
    edges = [0, *((a + b) / 2 for a, b in zip(centers, centers[1:])), page.width]

    tables = []
    for heading in sorted(headings, key=lambda word: (round(word["top"] / 20), word["x0"])):
        column = min(range(len(centers)), key=lambda i: abs(centers[i] - heading["x0"] - 25))
        in_column = [word for word in words
                     if edges[column] <= (word["x0"] + word["x1"]) / 2 < edges[column + 1]]
        top = heading["top"]
        bottom = min((word["top"] for word in headings if word in in_column and word["top"] > top + 20),
                     default=page.height)
        above = group_lines(word for word in in_column if top - 45 < word["top"] < top - 4)
        below = group_lines(word for word in in_column if top + 4 < word["top"] < bottom)
        table = describe_bell_table(above, below, fall)
        if table:
            tables.append(table)
    return tables


def describe_bell_table(above, below, fall):
    """Combine the title and dates above a table with the periods in it."""
    titles = [line for line in above
              if not re.search(TIME, line) and not re.match(r"[\d/, ]+$|Dougherty|20\d\d|TBD", line)]
    days = [line for line in above
            if line == "TBD" or ("/" in line and re.match(r"[\d/, ]+$|TBD", line))]
    periods = []
    for line in below:
        match = re.match(rf"(.+?) ({TIME}) ({TIME})$", line)
        if match:
            name, start, end = match.groups()
            name = f"Period {name}" if re.fullmatch(r"\d", name) else PERIOD_NAMES.get(name, name)
            periods.append(f"{name}: {start} to {end}")
    if not titles or not periods:
        return None

    lines = [f"DVHS bell schedule {year_name(fall)}: {titles[-1]}"]
    if days and days[-1] == "TBD":
        lines.append("Dates: to be decided")
    elif days:
        dates = [full_date(date_in_school_year(fall, int(month), int(day)))
                 for month, day in re.findall(r"(\d+)/(\d+)", days[-1])]
        lines.append(f"Used on: {'; '.join(dates)}")
    return "\n".join(lines + periods)


def use_dvhs_finals(sections, year):
    """Put DVHS's own finals dates first and drop the district's.

    The district calendar covers every school, and its finals can start before
    DVHS's. In 2027 it says May 27, but DVHS has regular classes until June 1.
    """
    finals = read_finals(sections, year)
    if not finals:
        note = "It covers all schools. DVHS hasn't posted its own finals dates for this year."
        return [{**section, "text": section["text"].replace("It covers all schools.", note)}
                for section in sections]

    bell_schedule = next(section for section in sections if is_bell_schedule(section))
    summary = {"url": bell_schedule["url"], "title": f"DVHS finals {year}", "text": describe_finals(finals)}
    others = [section if is_bell_schedule(section) else
              {**section, "text": re.sub(r"(?mi)^- .*\bfinal.*\n?", "", section["text"])}
              for section in sections]
    return [summary, *others]


def is_bell_schedule(section):
    return section["text"].startswith("DVHS bell schedule")


def read_finals(sections, year):
    """Return {date: [(period, start, end), ...]} from the finals bell schedules."""
    finals = {}
    for section in sections:
        text = section["text"]
        title, dates = text.split("\n")[:2] if "\n" in text else (text, "")
        if not title.startswith(f"DVHS bell schedule {year}: ") or "final" not in title.lower():
            continue
        exams = [exam for exam in re.findall(rf"(?m)^(?:Final )?(Period \w): ({TIME}) to ({TIME})$", text)
                 if minutes_between(exam[1], exam[2]) >= MIN_FINAL_MINUTES]
        for day in re.findall(r"\w+, (\w+ \d+, \d{4})", dates):
            finals[datetime.strptime(day, "%B %d, %Y").date()] = exams
    return finals


def describe_finals(finals):
    semesters = {
        "First": sorted(day for day in finals if day.month >= 7),
        "Second": sorted(day for day in finals if day.month < 7),
    }
    tables = []
    for name, days in semesters.items():
        if not days:
            continue
        rows = [f"| {day:%A}, {MONTHS[day.month - 1]} {day.day} | {period} | {start} to {end} |"
                for day in days for period, start, end in finals[day]]
        tables.append("\n".join([
            f"{name} semester finals at DVHS are {full_date(days[0])} to {full_date(days[-1])}.",
            "| Day | Final | Time |",
            "|---|---|---|",
            *rows,
        ]))
    return "\n\n".join(tables)


def minutes_between(start, end):
    start, end = (datetime.strptime(clock, "%I:%M %p") for clock in (start, end))
    return (end - start).seconds // 60
