"""Answers questions by letting an OpenAI model search the school's information."""

import json
import os
from pathlib import Path

import requests
from openai import OpenAI

import database
import events
from formatting import SCHOOL_SITES, format_answer
from schedules import fall_year, full_date, year_name

DEFAULT_MODEL = "gpt-5.4-mini"
MAX_SEARCH_ROUNDS = 4
INSTRUCTIONS = Path(__file__).with_name("instructions.txt").read_text(encoding="utf-8")

SCHOOL_YEAR = {"school_year": 'The school year, such as "2026-27".'}


def function_tool(name, description, parameters):
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {key: {"type": "string", "description": about}
                           for key, about in parameters.items()},
            "required": list(parameters),
            "additionalProperties": False,
        },
    }


TOOLS = [
    function_tool(
        "search_school_info",
        "Search the school's saved pages, student handbook, bell schedules and calendar.",
        {"query": "What to look for, in a few plain words."}),
    function_tool(
        "get_schedules",
        "Get the DVHS bell schedules (class, lunch and finals times), which schedule each "
        "coming day uses, and the district calendar for a school year: finals, holidays, "
        "breaks, semesters, first and last day of school.",
        SCHOOL_YEAR),
    function_tool(
        "get_events",
        "Get every event on the school's online calendar for a school year: graduation, "
        "prom, homecoming, dances, rallies, spirit weeks, concerts, testing, meetings.",
        SCHOOL_YEAR),
    {"type": "web_search", "filters": {"allowed_domains": list(SCHOOL_SITES)}},
]

STATUS = {
    "search_school_info": "Looking through school pages",
    "get_schedules": "Checking the bell schedule",
    "get_events": "Checking the school calendar",
}


def get_reply(messages):
    """Yield the reply to a list of {"role", "content"} messages as it's written.

    Yields {"status": ...} while searching, {"text": ...} with the answer so far,
    and finally {"done": True, "text": ..., "follow_ups": [...]}.
    """
    client = OpenAI(timeout=90)
    conversation = list(messages)
    found = []  # Every search result so far. The model refers to the first one as S1.
    yield {"status": "Thinking"}

    for rounds_left in range(MAX_SEARCH_ROUNDS, -1, -1):
        response = yield from stream_response(client, conversation, found, can_search=rounds_left > 0)
        calls = [item for item in response.output if item.type == "function_call"]
        if not calls:
            break
        conversation += response.output
        for call in calls:
            yield {"status": STATUS.get(call.name, "Searching")}
            conversation.append({
                "type": "function_call_output",
                "call_id": call.call_id,
                "output": run_tool(call.name, json.loads(call.arguments), found),
            })

    text, follow_ups = format_answer(response.output_text, found, cited=cited_urls(response))
    yield {"done": True, "text": text, "follow_ups": follow_ups}


def stream_response(client, conversation, found, can_search):
    """Yield updates from one OpenAI request, then return the complete response."""
    stream = client.responses.create(
        model=os.getenv("OPENAI_MODEL") or DEFAULT_MODEL,
        instructions=build_instructions(),
        input=conversation,
        tools=TOOLS,
        tool_choice="auto" if can_search else "none",
        store=False,  # Don't keep people's conversations in the OpenAI account.
        include=["reasoning.encrypted_content"],  # Needed between rounds when store is False.
        stream=True,
    )
    raw = ""
    for event in stream:
        if event.type == "response.output_text.delta":
            raw += event.delta
            text, _ = format_answer(raw, found, finished=False)
            if text:
                yield {"text": text}
        elif event.type == "response.web_search_call.in_progress":
            yield {"status": "Searching the school website"}
        elif event.type in ("response.completed", "response.incomplete"):
            return event.response
    raise RuntimeError("OpenAI stopped before finishing the answer")


def build_instructions():
    today = events.today()
    return INSTRUCTIONS.format(
        today=full_date(today),
        this_year=year_name(fall_year(today)),
        next_year=year_name(fall_year(today) + 1))


def run_tool(name, arguments, found):
    """Run a search the model asked for, add its results to found and return them as text."""
    if name == "get_schedules":
        results = database.get_schedules(arguments["school_year"])
        results.append(calendar_result("Bell schedule for each coming day", events.get_daily_schedules))
    elif name == "get_events":
        results = [calendar_result("DVHS online calendar",
                                   lambda: events.get_events(arguments["school_year"]))]
    else:
        results = database.search(arguments["query"])

    texts = []
    for result in results:
        if result not in found:
            found.append(result)
        number = found.index(result) + 1
        texts.append(f"[S{number}] {result['title']}\n{result['url']}\n{result['text']}")
    return "\n\n---\n\n".join(texts) or "No results."


def calendar_result(title, get_text):
    try:
        text = get_text()
    except (requests.RequestException, ValueError):
        text = "The school's online calendar couldn't be reached just now."
    return {"url": events.CALENDAR_PAGE, "title": title, "text": text}


def cited_urls(response):
    """Return the addresses OpenAI's web search cited in the answer."""
    return {note.url
            for item in response.output if item.type == "message"
            for part in item.content
            for note in getattr(part, "annotations", None) or []
            if note.type == "url_citation"}
