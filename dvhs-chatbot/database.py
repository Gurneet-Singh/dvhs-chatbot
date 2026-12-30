"""Stores and searches the school's information with Chroma.

Chroma compares meanings, not only words, so "when does school start" can find
"Period 1: 8:30 AM". To try a search: python database.py "dress code"
"""

import re
import sys
from functools import lru_cache
from pathlib import Path

import chromadb
from chromadb.config import Settings

from schedules import use_dvhs_finals

DATA_FOLDER = Path(__file__).resolve().parent / "school_data"

# Searching small pieces is more precise, but the model needs the text around a
# match, so each piece is stored with the longer section it came from.
SECTION_LENGTH = 3500
PIECE_LENGTH = 700  # Chroma's default model only reads about 1,000 characters.


@lru_cache
def get_collection():
    client = chromadb.PersistentClient(
        path=str(DATA_FOLDER / "chroma"), settings=Settings(anonymized_telemetry=False))
    return client.get_or_create_collection("school_info", metadata={"hnsw:space": "cosine"})


def save(url, title, text, is_schedule=False):
    """Add a page or file, replacing any older copy of it."""
    pieces, details = [], []
    for number, section in enumerate(split_sections(text)):
        words = re.sub(r"\]\(\S+\)", "", section)  # Link addresses only add noise to a search.
        for piece in split(" ".join(words.split()), PIECE_LENGTH, " "):
            pieces.append(f"{title}\n{piece}")
            details.append({"url": url, "title": title, "section": number, "text": section,
                            "is_schedule": is_schedule})
    ids = [f"{url}#{number}" for number in range(len(pieces))]

    remove(url)
    for start in range(0, len(ids), 100):
        batch = slice(start, start + 100)
        get_collection().add(ids=ids[batch], documents=pieces[batch], metadatas=details[batch])


def remove(url):
    get_collection().delete(where={"url": url})


def search(question, count=6):
    """Return the best matching sections, each with a url, title and text."""
    # Several pieces can come from one section, so ask for more than needed.
    # Schedules are left out because get_schedules returns them whole.
    matches = get_collection().query(
        query_texts=[question], n_results=count * 4, where={"is_schedule": False})
    sections = {}
    for match in matches["metadatas"][0]:
        sections.setdefault((match["url"], match["section"]), match)
    return list(sections.values())[:count]


def get_schedules(year):
    """Return the bell schedule and the district calendar for a year like "2026-27"."""
    matches = get_collection().get(where={"is_schedule": True})
    sections = {(match["url"], match["section"]): match for match in matches["metadatas"]}
    # Calendar titles include the year. The bell schedule's title doesn't.
    wanted = [section for _, section in sorted(sections.items(), key=lambda item: item[0])
              if year in section["title"] or "Calendar" not in section["title"]]
    return use_dvhs_finals(wanted, year)


def split_sections(text):
    """Split text into sections. PDF pages, which end with \\f, are kept whole."""
    if "\f" in text:
        return [page for page in text.split("\f") if page.strip()]
    return split(text, SECTION_LENGTH, "\n")


def split(text, length, separator):
    """Split text at separators into parts of up to about the given length."""
    parts, current = [], ""
    for item in text.split(separator):
        while len(item) > length:
            parts += [current, item[:length]]
            current, item = "", item[length:]
        if len(current) + len(item) > length:
            parts.append(current)
            current = ""
        current += item + separator
    parts.append(current)
    return [part.strip() for part in parts if part.strip()]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit('Add something to search for: python database.py "dress code"')
    print(f"The database holds {get_collection().count()} pieces of text.")
    for result in search(" ".join(sys.argv[1:])):
        print(f"\n=== {result['title']}\n{result['url']}\n{result['text'][:500]}")
