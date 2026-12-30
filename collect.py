"""Collects the school's information into the database. Run it with: python collect.py

It reads the DVHS website, a few district pages, and the documents they link to.
Stop the chatbot first, and run this again whenever you want fresh information.
A readable copy of everything is kept in school_data/text.
"""

import json
import re
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser

import requests

import database
from readers import Skip, clean_url, document_url, fetch, fingerprint, read_document, read_page, session

TEXT_FOLDER = database.DATA_FOLDER / "text"
INDEX_FILE = database.DATA_FOLDER / "index.json"  # Remembers what was saved last time.
INDEX_VERSION = 2  # Raise this after changing how files are read, so they're all read again.
MAX_PAGES = 600

START_PAGE = "https://dvhs.srvusd.net/"
DISTRICT = "https://www.srvusd.net"
SCHEDULE_PAGES = [  # These link to the bell schedule and the district calendars.
    f"{DISTRICT}/Students-and-Families/Academic-Information/Bell-Schedules/High-School-Bell-Schedules/",
    f"{DISTRICT}/District/Instructional-Calendar",
]
DISTRICT_PAGES = [
    *SCHEDULE_PAGES,
    f"{DISTRICT}/School-Safety/Concerns-and-Complaints/Bullying-Harassment-Discrimination/",
    f"{DISTRICT}/School-Safety/Concerns-and-Complaints/Title-IX/",
    f"{DISTRICT}/School-Safety/Concerns-and-Complaints/Uniform-Complaints/",
]

# District pages also link to other schools' files.
OTHER_SCHOOLS = re.compile(
    r"(?i:california high|monte vista|san ramon valley high|del amigo|transition)|\bSITES\b")
# Years of old newsletters and minutes would crowd better answers out of the search results.
SKIP_FILES_FROM = re.compile(r"Newsletters|Booster Board|NCAA|Collegiate Sports|FREE Webinars", re.I)


def is_school_page(url):
    address = urlsplit(url)
    return (address.netloc.lower() == urlsplit(START_PAGE).netloc
            and not address.path.startswith("/documents/")
            and re.search(r"(/|\.html?|/[^./]*)$", address.path) is not None)


@lru_cache
def robots_rules(site):
    rules = RobotFileParser()
    try:
        response = session.get(f"https://{site}/robots.txt", timeout=30)
        rules.parse(response.text.splitlines() if response.ok else [])
    except requests.RequestException:
        rules.parse([])
    return rules


def crawl():
    """Read every page. Return (pages, documents, failed).

    documents maps each download address to details of the link that led to it.
    """
    queue = deque([START_PAGE, *DISTRICT_PAGES])
    seen = set(queue)
    pages, documents, failed = {}, {}, set()
    pages_read = 0
    while queue and pages_read < MAX_PAGES:
        url = queue.popleft()
        if not robots_rules(urlsplit(url).netloc).can_fetch(session.headers["User-Agent"], url):
            continue
        pages_read += 1
        print(f"  Page {pages_read} ({len(queue)} waiting): {url}")
        try:
            final_url, content_type, content = fetch(url)
        except Skip as reason:
            print(f"    Skipped: {reason}")
            continue
        except requests.RequestException as error:
            print(f"    Failed: {type(error).__name__}")
            failed.add(url)
            continue
        if content_type != "text/html":
            continue

        title, text, links, main_links = read_page(content, final_url)
        if text and all(text != page["text"] for page in pages.values()):
            pages[url] = {"title": title, "text": text}

        on_school_site = is_school_page(url)
        if not on_school_site:
            links = [(link, label) for link, label in main_links
                     if not OTHER_SCHOOLS.search(f"{label} {unquote(link)}")]
        for link, label in links:
            download = document_url(link)
            if download:
                if not SKIP_FILES_FROM.search(title):
                    documents.setdefault(download, {
                        "url": link,
                        "title": f"{label or 'Linked file'} (from: {title})",
                        "is_schedule": url in SCHEDULE_PAGES,
                    })
            elif on_school_site and is_school_page(link) and clean_url(link) not in seen:
                seen.add(clean_url(link))
                queue.append(clean_url(link))
    if queue:
        print(f"  Stopped at {MAX_PAGES} pages. Raise MAX_PAGES to read more.")
        failed.update(queue)
    return pages, documents, failed


def read_documents(documents, saved_files):
    """Read the linked files. Return (files, failed)."""
    files, failed = {}, set()

    def read(item):
        download, document = item
        url, title = document["url"], document["title"]
        try:
            text, file_hash = read_document(download, saved_files.get(url, {}).get("hash"))
        except Skip as reason:
            print(f"  Skipped file: {title}: {reason}")
        except Exception as error:  # One bad file shouldn't stop the rest.
            print(f"  Failed file: {title}: {type(error).__name__}")
            failed.add(url)
        else:
            files[url] = {**document, "text": text, "hash": file_hash}
            print(f"  Read file: {title}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(read, documents.items()))
    return files, failed


def save_changes(index, found):
    """Save new and changed text. Return how many pages and files that was."""
    saved_files, changed = index["files"], 0
    for url, item in found.items():
        if not item["text"]:  # Empty, or a file that hasn't changed.
            continue
        content = f"{item['title']}\nSource: {url}\n\n{item['text']}\n"
        content_hash = fingerprint(content.encode())
        old = saved_files.get(url)
        if old and old["content_hash"] == content_hash:
            continue

        name = file_name(url, item["title"])
        database.save(url, item["title"], item["text"], item.get("is_schedule", False))
        if old:
            (TEXT_FOLDER / old["name"]).unlink(missing_ok=True)
        (TEXT_FOLDER / name).write_text(content, encoding="utf-8")
        saved_files[url] = {"name": name, "content_hash": content_hash, "hash": item.get("hash")}
        write_index(index)
        changed += 1
        print(f"  Saved {changed}: {item['title']}")
    return changed


def remove_missing(index, found):
    """Remove saved pages and files that are no longer on the website."""
    for url in [url for url in index["files"] if url not in found]:
        old = index["files"].pop(url)
        print(f"  Removing {old['name']}")
        database.remove(url)
        (TEXT_FOLDER / old["name"]).unlink(missing_ok=True)
        write_index(index)


def file_name(url, title):
    words = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60]
    return f"{words or 'page'}-{fingerprint(url.encode())[:8]}.txt"


def read_index():
    if not INDEX_FILE.exists() or database.get_collection().count() == 0:
        return {"files": {}, "version": INDEX_VERSION}
    index = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    if index.get("version") != INDEX_VERSION:
        for file in index["files"].values():
            file["hash"] = None
        index["version"] = INDEX_VERSION
    return index


def write_index(index):
    INDEX_FILE.write_text(json.dumps(index, indent=2), encoding="utf-8")


def main():
    TEXT_FOLDER.mkdir(parents=True, exist_ok=True)
    index = read_index()

    print("Reading the school's pages...")
    pages, documents, failed_pages = crawl()
    if START_PAGE not in pages:
        raise SystemExit("Couldn't read the DVHS home page, so nothing was changed. Try again later.")
    print(f"Reading {len(documents)} linked files...")
    files, failed_files = read_documents(documents, index["files"])

    print("Saving what's new...")
    found = pages | files
    failed = failed_pages | failed_files
    changed = save_changes(index, found)
    if not failed:  # After an error, a missing page may still exist.
        remove_missing(index, found)
    print(f"Done. {len(index['files'])} pages and files ready, {changed} new or changed, "
          f"{len(failed)} had errors. You can start the chatbot now.")


if __name__ == "__main__":
    main()
