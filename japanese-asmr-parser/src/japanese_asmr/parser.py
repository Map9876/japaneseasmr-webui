"""Parser for japaneseasmr.com pages."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .exceptions import AudioNotFoundError, PageParseError

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "accept-language": "en-US,en;q=0.9,ja;q=0.8",
    "cache-control": "no-cache",
    "pragma": "no-cache",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "same-origin",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "referer": "https://japaneseasmr.com/",
}

RJ_PATTERN = re.compile(r"(RJ\d{6,10})", re.IGNORECASE)


@dataclass
class Chapter:
    """A single chapter/track with start time and title."""
    title: str
    start_time: str  # e.g. "00:13:29"
    start_seconds: float  # e.g. 809.0


@dataclass
class AsmrPage:
    """Parsed data from a japaneseasmr.com page."""

    url: str
    title: str
    rj_number: Optional[str]
    audio_urls: list[str]
    image_url: Optional[str]
    description: str = ""
    chapters: list[Chapter] = field(default_factory=list)
    cv: str = ""


def _resolve_url(base: str, src: str) -> str:
    """Resolve a possibly-relative URL against the base."""
    if src.startswith(("http://", "https://")):
        return src
    return urljoin(base, src)


def extract_rj_number(text: str) -> Optional[str]:
    """Extract the first RJ number from text."""
    match = RJ_PATTERN.search(text)
    return match.group(1).upper() if match else None


def _time_to_seconds(time_str: str) -> float:
    """Convert 'HH:MM:SS' or 'MM:SS' to seconds."""
    parts = time_str.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    elif len(parts) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    return 0.0


CF_WORKERS_PROXY = "https://c.map987.dpdns.org/"


def _fetch_via_cf_workers(url: str, timeout: float = 30.0) -> str:
    """Fetch a page through Cloudflare Workers proxy to bypass CF challenges."""
    from urllib.parse import quote
    import httpx as _httpx
    try:
        proxy_url = CF_WORKERS_PROXY + quote(url, safe="")
        r = _httpx.get(proxy_url, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        logger.info(f"CF Workers proxy succeeded for {url[:80]}")
        return r.text
    except Exception as e:
        logger.debug(f"CF Workers proxy failed: {e}")
    return ""


def _fetch_via_flaresolverr(url: str, timeout: float = 60.0) -> str:
    """Fetch a page through FlareSolverr to bypass Cloudflare challenges."""
    import httpx as _httpx
    try:
        r = _httpx.post("http://localhost:8191/v1", json={
            "cmd": "request.get",
            "url": url,
            "maxTimeout": int(timeout * 1000),
        }, timeout=timeout + 30)
        data = r.json()
        if data.get("status") == "ok":
            return data["solution"]["response"]
    except Exception as e:
        logger.debug(f"FlareSolverr failed: {e}")
    return ""


def parse_page(url: str, *, timeout: float = 30.0) -> AsmrPage:
    """Fetch and parse a japaneseasmr.com page.

    Args:
        url: Full URL of the page to parse.
        timeout: HTTP request timeout in seconds.

    Returns:
        AsmrPage with extracted metadata.

    Raises:
        PageParseError: If the page cannot be fetched or parsed.
        AudioNotFoundError: If no audio sources are found.
    """
    headers = {**DEFAULT_HEADERS, "referer": url}
    html = ""

    try:
        with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout) as client:
            resp = client.get(url)
            resp.raise_for_status()
            html = resp.text
    except httpx.HTTPError as e:
        # If direct request fails (e.g. Cloudflare 403), try CF Workers proxy first
        logger.info(f"Direct request failed ({e}), trying CF Workers proxy...")
        html = _fetch_via_cf_workers(url, timeout=timeout)
        if not html:
            # Fall back to FlareSolverr
            logger.info("CF Workers proxy failed, trying FlareSolverr...")
            html = _fetch_via_flaresolverr(url, timeout=timeout * 2)
        if not html:
            raise PageParseError(f"Failed to fetch {url}: {e}") from e

    soup = BeautifulSoup(html, "html.parser")
    return _parse_soup(url, soup)


def parse_html(html: str, url: str = "") -> AsmrPage:
    """Parse already-fetched HTML content.

    Useful when combined with playwright for JS-rendered pages.
    """
    soup = BeautifulSoup(html, "html.parser")
    return _parse_soup(url, soup)


def _parse_soup(url: str, soup: BeautifulSoup) -> AsmrPage:
    """Extract data from parsed BeautifulSoup object."""
    # --- Title ---
    title_tag = soup.find("title")
    raw_title = title_tag.get_text(strip=True) if title_tag else "Unknown"
    title = raw_title.replace(" – Japanese ASMR", "").strip()

    # --- RJ number (from title, page text, or meta) ---
    rj_number = extract_rj_number(title)
    if not rj_number:
        rj_number = extract_rj_number(soup.get_text())

    # --- Audio sources ---
    # Only extract from main player (.cleanPlayer), ignoring ads:
    #   - .video-thumb-wrapper / .exo-native-widget-item → ad thumbnails
    #   - .abVRI0ae / .lMTOUcMn / .exo_wrapper → ad popups
    #   - .cleanPlayer → the actual content player
    #   - .audio_main → audio player (secondary)
    audio_urls: list[str] = []

    # 1) Primary: <source> inside .cleanPlayer (HLS m3u8 or direct media)
    for tag in soup.select(".cleanPlayer source"):
        src = tag.get("src", "")
        if src and not src.startswith("blob:"):
            audio_urls.append(_resolve_url(url, src))

    # 2) Secondary: <source> inside .audio_main
    for tag in soup.select(".audio_main source"):
        src = tag.get("src", "")
        if src and not src.startswith("blob:"):
            audio_urls.append(_resolve_url(url, src))

    # 3) Tertiary: <audio>/<video> with src directly inside .cleanPlayer or .audio_main
    for tag in soup.select(".cleanPlayer audio[src], .cleanPlayer video[src], "
                           ".audio_main audio[src], .audio_main video[src]"):
        src = tag.get("src", "")
        if src and not src.startswith("blob:"):
            audio_urls.append(_resolve_url(url, src))

    # 4) Fallback: regex scan raw HTML for m3u8/mp3/m4a URLs (only if nothing found)
    if not audio_urls:
        media_pattern = re.compile(r'https?://[^\s"\'<>]+\.(?:m3u8|mp3|m4a|ogg|wav)(?=[\s"\'<>\)]|$)', re.I)
        seen = set()
        for match in media_pattern.finditer(str(soup)):
            u = match.group(0)
            if u not in seen:
                seen.add(u)
                audio_urls.append(u)

    # 5) Fallback: <a> links to audio files
    if not audio_urls:
        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            if href.endswith((".mp3", ".m4a")):
                audio_urls.append(_resolve_url(url, href))

    if not audio_urls:
        raise AudioNotFoundError(f"No audio sources found at {url}")

    # Deduplicate while preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for u in audio_urls:
        if u not in seen:
            seen.add(u)
            unique.append(u)
    audio_urls = unique

    # --- Cover image ---
    image_url: Optional[str] = None

    # Strategy 1: fotorama gallery (main cover is typically last or second-to-last)
    fotorama_imgs = [img for img in soup.select("img.fotorama__img")
                     if not (img.get("src") or "").startswith("data:")]
    if len(fotorama_imgs) > 1:
        image_url = _resolve_url(url, fotorama_imgs[-2].get("src", ""))
    elif fotorama_imgs:
        image_url = _resolve_url(url, fotorama_imgs[0].get("src", ""))

    # Strategy 2: main cover in entry-content (img.lazy with aligncenter, skip unrelated)
    skip_classes = {"custom-logo", "avatar", "crp_thumb", "photo"}
    if not image_url:
        for img in soup.select("img.lazy"):
            classes = set(img.get("class", []))
            if classes & skip_classes:
                continue
            src = img.get("data-src") or img.get("src", "")
            if src and not src.startswith("data:") and "logo" not in src.lower():
                image_url = _resolve_url(url, src)
                break

    # Strategy 3: og:image meta tag
    if not image_url:
        og_img = soup.select_one('meta[property="og:image"]')
        if og_img and og_img.get("content"):
            image_url = og_img["content"]

    # --- Description ---
    description = ""
    desc_el = soup.select_one(".entry-content") or soup.select_one("article .content")
    if desc_el:
        description = desc_el.get_text(strip=True)

    # --- CV info ---
    cv = ""
    page_text = soup.get_text()
    cv_match = re.search(r'CV:\s*([^\n<]+)', page_text)
    if cv_match:
        cv = cv_match.group(1).strip()

    # --- Chapters (from chapter_list table) ---
    chapters: list[Chapter] = []
    seen_times: set[str] = set()
    for td_time in soup.select("td.chapter_list.start_time"):
        time_text = td_time.get_text(strip=True)
        if not time_text or time_text in seen_times:
            continue
        seen_times.add(time_text)
        # Find sibling td with title
        row = td_time.parent
        title_td = row.select_one("td.chapter_list.chapter_title") if row else None
        if not title_td:
            continue
        ch_title = title_td.get_text(strip=True)
        if ch_title == "トラックリスト":
            continue
        chapters.append(Chapter(
            title=ch_title,
            start_time=time_text,
            start_seconds=_time_to_seconds(time_text),
        ))

    logger.info(
        "Parsed %s: title=%r, rj=%s, audios=%d, image=%s, chapters=%d",
        url, title, rj_number, len(audio_urls),
        "yes" if image_url else "no", len(chapters),
    )

    return AsmrPage(
        url=url,
        title=title,
        rj_number=rj_number,
        audio_urls=audio_urls,
        image_url=image_url,
        description=description,
        chapters=chapters,
        cv=cv,
    )
