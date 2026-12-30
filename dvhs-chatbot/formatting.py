"""Cleans up the model's answers: links, weekdays and suggested questions."""

import re
from datetime import date
from functools import lru_cache
from urllib.parse import unquote, urlsplit

import requests

from events import today
from schedules import MONTHS, date_in_school_year, fall_year

SCHOOL_SITES = {
    "dvhs.srvusd.net": "DVHS website",
    "www.srvusd.net": "district website",
}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)|(https?://[^\s<>()\[\]|]+)")
WEB_ADDRESS = re.compile(r"(https?://\S+|(www\.)?[\w-]+(\.[\w-]+)*\.(net|com|org|edu|gov|us)(/\S*)?)", re.I)
LEFTOVER_LABEL = re.compile(r"[ \t]*[\[(]S\d+(?:[,; ]+S\d+)*[\])]")
# OpenAI's web search adds codes like "citeturn0search0", sometimes inside private-use characters.
CITATION_CODE = re.compile(r"\ue200.*?(\ue201|$)|cite(turn\d+[a-z]+\d+)+|[\ue000-\uf8ff]", re.S)
NEXT_LINE = re.compile(r"^[ \t]*\**NEXT:\**(.*)", re.M | re.S)
DATE = re.compile(
    r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)([a-z]*)(\.?,? | ?\| ?)"
    r"((Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})\b(?:,? (20\d\d))?)")


def format_answer(raw, found, finished=True, cited=()):
    """Return (text, follow_ups).

    found holds the search results that labels like S1 refer to, and cited the
    addresses from web search. Links stay plain text until the answer is
    finished, because checking them takes time.
    """
    text, follow_ups = split_follow_ups(CITATION_CODE.sub("", raw))
    if not finished:
        text = hide_unfinished(text)
    text = LINK.sub(lambda match: format_link(match, found, finished, cited), text)
    text = LEFTOVER_LABEL.sub("", text)
    text = re.sub(r"(?<=\S) {2,}(?=\S)", " ", text)
    return fix_weekdays(text).strip(), follow_ups


def split_follow_ups(text):
    """Separate the answer from its last line, "NEXT: question? | question?"."""
    match = NEXT_LINE.search(text)
    if not match:
        return text, []
    questions = [question.strip(" *-") for question in match[1].strip().split("\n")[0].split("|")]
    return text[:match.start()], [question for question in questions if question][:3]


def hide_unfinished(text):
    """Hide a half-written link, label or NEXT line while the answer is arriving."""
    text = re.sub(r"\[[^\]\n]*(\]?|\]\([^)\n]*)$", "", text)
    text = re.sub(r"[ \t]*[\[(](S[\d,; S]*)?$", "", text)
    text = re.sub(r"\n[ \t]*\**(N|NE|NEX|NEXT)?\**$", "", text)
    text = re.sub(r"https?:\S*$", "", text)
    if text.rsplit("\n", 1)[-1].count("**") % 2:
        text += "**"
    return text


def format_link(match, found, finished, cited):
    name, target, bare_url = match.groups()
    punctuation = ""
    if bare_url:
        target = bare_url.rstrip(".,;:!?*")
        punctuation = bare_url[len(target):]

    url = resolve_target(target, found)
    if not url:
        return name
    if not name or WEB_ADDRESS.fullmatch(name.strip()):
        name = page_name(url, found)
    if finished and is_good_link(url, found, cited):
        url = url.replace("(", "%28").replace(")", "%29")
        return f"[{name}]({url}){punctuation}"
    return name + punctuation


def resolve_target(target, found):
    """Return the address for a link target, which can be a label like S1, or None."""
    label = re.fullmatch(r"S(\d+)", target)
    if label:
        number = int(label[1])
        return found[number - 1]["url"] if 1 <= number <= len(found) else None
    if target.startswith(("https://", "http://", "mailto:", "tel:")):
        return re.sub(r"[?&]utm_source=openai$", "", target)
    return None


def is_good_link(url, found, cited):
    """Check that a link is real, because the model sometimes makes one up."""
    if url.startswith(("mailto:", "tel:")):
        return True
    if urlsplit(url).netloc.lower() in SCHOOL_SITES:
        return page_works(url)
    return url in cited or any(url == result["url"] or f"({url})" in result["text"] for result in found)


@lru_cache(maxsize=500)
def page_works(url):
    try:
        with requests.get(url, timeout=5, stream=True) as response:
            return response.ok
    except requests.RequestException:
        return False


def page_name(url, found):
    """Return a readable name for a page, from its title or its address."""
    for result in found:
        if result["url"] == url:
            title = re.sub(r" \(from: .*\)$", "", result["title"])
            return title.replace("[", "(").replace("]", ")")
    address = urlsplit(url)
    site = address.netloc.lower()
    if site.endswith("google.com"):
        return "linked file"
    steps = [step for step in unquote(address.path).split("/") if step and not step.startswith("index.")]
    if not steps:
        return SCHOOL_SITES.get(site, site)
    name = re.sub(r"\.\w{2,4}$", "", steps[-1])
    return re.sub(r"[-_\s\[\]]+", " ", name).strip() or "this page"


def fix_weekdays(text):
    """Correct weekdays that don't match their dates, which models often get wrong."""
    years_mentioned = {int(year) for year in re.findall(r"\b20\d\d\b", text)}

    def fix(match):
        weekday, rest, gap, day_text, month, day, year = match.groups()
        month, day = [name[:3] for name in MONTHS].index(month) + 1, int(day)
        try:
            if year:
                correct = weekday_name(date(int(year), month, day))
                accepted = {correct}
            else:
                correct = weekday_name(date_in_school_year(fall_year(today()), month, day))
                # The date may belong to another year that the answer mentions.
                accepted = {correct} | {weekday_name(date(other, month, day)) for other in years_mentioned}
        except ValueError:  # Not a real date, such as February 30.
            return match[0]
        if weekday in {name[:3] for name in accepted}:
            return match[0]
        is_short = weekday + rest not in WEEKDAYS
        return f"{correct[:3] if is_short else correct}{gap}{day_text}"

    return DATE.sub(fix, text)


def weekday_name(day):
    return WEEKDAYS[day.weekday()]
