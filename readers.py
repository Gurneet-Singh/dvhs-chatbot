"""Downloads web pages, Google Docs and PDFs, and turns them into plain text."""

import hashlib
import io
import logging
import re
import time
from urllib.parse import unquote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

from schedules import read_schedule_pdf

MAX_FILE_BYTES = 20_000_000
MAX_LAYOUT_PDF_PAGES = 12  # Longer PDFs, like the handbook, are mostly plain text.
PAUSE_SECONDS = 0.3  # Go easy on the school's website.

logging.getLogger("pypdf").setLevel(logging.CRITICAL)  # It warns about PDFs it can still read.

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; school-info-collector/1.0)"


class Skip(Exception):
    """Raised when a page or file can't be used."""


def fetch(url):
    """Download a URL and return (final URL, content type, content)."""
    time.sleep(PAUSE_SECONDS)
    with session.get(url, timeout=30, stream=True) as response:
        if response.status_code in (401, 403, 404, 410):
            raise Skip(f"not available ({response.status_code})")
        response.raise_for_status()
        if "accounts.google.com" in response.url:
            raise Skip("needs a Google sign-in")
        content = b""
        for chunk in response.iter_content(65536):
            content += chunk
            if len(content) > MAX_FILE_BYTES:
                raise Skip("file is too big")
        content_type = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        return response.url, content_type, content


def fingerprint(content):
    return hashlib.sha256(content).hexdigest()


def clean_url(url):
    """Give each page a single spelling, so it isn't read twice."""
    address = urlsplit(url)
    path = re.sub(r"/index\.html?$", "/", address.path) or "/"
    return f"https://{address.netloc.lower()}{path}"


def read_page(html, url):
    """Return (title, text, links, main_links) for a web page.

    main_links leaves out the menus, which are the same on every page.
    """
    soup = BeautifulSoup(html, "html.parser")
    base = soup.find("base", href=True)
    base_url = urljoin(url, base["href"]) if base else url
    title = soup.title.get_text(" ", strip=True) if soup.title else url
    title = re.sub(r"^(Dougherty|San Ramon) Valley [\w ]+ - ", "", title)
    links = find_links(soup, base_url)

    for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "form"]):
        tag.decompose()
    main = soup.find("main") or soup.find(id=re.compile("^(main|content)", re.I)) or soup.body or soup
    for tag in main.find_all(class_=re.compile("breadcrumb", re.I)):
        if not tag.decomposed:  # It may have been inside another breadcrumb.
            tag.decompose()
    main_links = find_links(main, base_url)
    return title, page_text(main, url, base_url), links, main_links


def find_links(element, base_url):
    """Return (address, link text) for every web link in part of a page."""
    links = []
    for link in element.find_all("a", href=True):
        try:
            address = urljoin(base_url, link["href"].strip())
            is_web_link = urlsplit(address).scheme in ("http", "https")
        except ValueError:  # A badly typed address.
            continue
        if is_web_link:
            links.append((address, link.get_text(" ", strip=True)))
    return links


def page_text(main, url, base_url):
    """Return a page's text, keeping its links, table rows and email addresses."""
    for link in main.find_all("a", href=True):
        label = link.get_text(" ", strip=True)
        try:
            address = urljoin(base_url, link["href"].strip())
            is_other_page = address.startswith("http") and clean_url(address) != clean_url(url)
        except ValueError:
            continue
        if label and is_other_page:
            link.string = f"[{label}]({address.replace(' ', '%20').replace(')', '%29')})"
    for row in main.find_all("tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
        row.replace_with("\n" + " | ".join(cells) + "\n")
    for link in main.find_all("a", href=re.compile("^mailto:")):
        email = unquote(link["href"].removeprefix("mailto:").split("?")[0])
        if email and email not in link.get_text():
            link.append(f" ({email})")
    for tag in main.find_all(["p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    # The quick links repeated on every page all end in "arrow", the name of their icon.
    return re.sub(r"(?m)^\[[^\]\n]*\barrow\]\(\S+\)$\n?", "", tidy(main.get_text()))


def document_url(url):
    """Return the download address of a linked Google file or PDF, or None for other links."""
    address = urlsplit(url)
    if address.netloc == "docs.google.com":
        return google_export_url(url)
    if address.netloc == "drive.google.com":
        file_id = google_file_id(url)
        if file_id and "/folders/" not in address.path:
            return f"https://drive.google.com/uc?export=download&id={file_id}"
        return None
    return url if address.path.lower().endswith(".pdf") else None


def google_file_id(url):
    match = re.search(r"/d/([\w-]{20,})", urlsplit(url).path) or re.search(r"[?&]id=([\w-]{20,})", url)
    return match[1] if match else None


def google_export_url(url):
    path = urlsplit(url).path
    if "/d/e/" in path:  # Published to the web, so it's already a readable page.
        return url if path.startswith("/document/") else None
    file_id = google_file_id(url)
    if not file_id:
        return None
    if "/document/" in path:
        return f"https://docs.google.com/document/d/{file_id}/export?format=md"
    if "/spreadsheets/" in path:
        tab = re.search(r"gid=(\d+)", url)
        tab_option = f"&gid={tab[1]}" if tab else ""
        return f"https://docs.google.com/spreadsheets/d/{file_id}/export?format=csv{tab_option}"
    if "/presentation/" in path:
        return f"https://docs.google.com/presentation/d/{file_id}/export/pdf"
    return None


def read_document(url, old_hash=None):
    """Return (text, hash) for a linked file. The text is None if the hash hasn't changed."""
    final_url, content_type, content = fetch(url)
    new_hash = fingerprint(content)
    if new_hash == old_hash:
        return None, new_hash
    if content.startswith(b"%PDF"):
        text = read_pdf(content)
    elif "/export" in url and content_type != "text/html":
        text = content.decode("utf-8-sig", "replace")
        text = tidy(re.sub(r"^\[[^\]]+\]:\s*<?data:.*$", "", text, flags=re.M))  # Embedded pictures.
    elif content_type == "text/html" and "/pub" in urlsplit(final_url).path:
        _, text, _, _ = read_page(content, final_url)
    else:
        raise Skip("not a public document or PDF")
    return text, new_hash


def read_pdf(content):
    """Return a PDF's text. Each page ends with \\f if its layout was kept."""
    try:
        tables = read_schedule_pdf(content)
    except Exception:  # Any PDF can end up here, so fall back to reading it as text.
        tables = []
    if tables:
        return "\f".join(tables) + "\f"

    pages = PdfReader(io.BytesIO(content)).pages
    if len(pages) > MAX_LAYOUT_PDF_PAGES:
        return tidy("\n".join(page.extract_text() or "" for page in pages))
    texts = []
    for page in pages:
        text = fix_characters(page.extract_text(extraction_mode="layout") or "")
        texts.append("\n".join(line.rstrip() for line in text.splitlines() if line.strip()))
    return "\f".join(texts) + "\f" if any(texts) else ""


def fix_characters(text):
    """Replace broken characters, found in some PDFs, that can't be saved as UTF-8."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def tidy(text):
    lines = (re.sub(r"[ \t\xa0]+", " ", line).strip() for line in fix_characters(text).splitlines())
    return "\n".join(line for line in lines if line)
