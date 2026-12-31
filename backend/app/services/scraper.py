import logging
import re
import socket
from ipaddress import IPv4Address, IPv6Address, ip_address
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

try:
    from curl_cffi import CurlOpt
    from curl_cffi import requests as cffi_requests

    _HAS_CURL_CFFI = True
except ImportError:
    _HAS_CURL_CFFI = False

from app.schemas import ImportIngredientGroup, ImportResult

logger = logging.getLogger(__name__)

_MAX_REDIRECTS = 5


def _is_public_address(addr: IPv4Address | IPv6Address) -> bool:
    """True when *addr* is reachable on the public internet (SSRF protection)."""
    if isinstance(addr, IPv6Address):
        # IPv4 addresses embedded in IPv6 must be judged by the IPv4 part.
        embedded = addr.ipv4_mapped or addr.sixtofour
        if embedded:
            return _is_public_address(embedded)
    return addr.is_global and not addr.is_multicast


def _validate_url(url: str) -> tuple[str, str]:
    """Check that *url* is http(s) and resolves to public addresses only.

    Returns the normalised URL and a curl ``RESOLVE`` entry that pins the host
    to the checked addresses, so a second DNS lookup cannot return others.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Only http/https URLs are allowed")
    if not parsed.hostname:
        raise ValueError("Invalid URL: missing hostname")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii")
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise ValueError(f"Could not resolve hostname: {parsed.hostname}") from e

    addresses = list(dict.fromkeys(ip_address(info[4][0]) for info in infos))
    for addr in addresses:
        if not _is_public_address(addr):
            raise ValueError(f"Requests to private/internal addresses are not allowed: {addr}")

    # Rebuild the authority from the checked host, so the HTTP client cannot
    # read a different host out of an ambiguous URL.
    netloc = f"[{hostname}]" if ":" in hostname else hostname
    pinned = ",".join(f"[{a}]" if a.version == 6 else str(a) for a in addresses)
    return (
        parsed._replace(netloc=f"{netloc}:{port}" if parsed.port else netloc).geturl(),
        f"{netloc}:{port}:{pinned}",
    )


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _parse_duration_iso(value: str) -> Optional[int]:
    """Parse an ISO 8601 duration string (e.g. 'PT30M', 'PT1H15M', 'P1DT2H') into minutes."""
    if not value:
        return None
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value, re.IGNORECASE)
    if not m:
        return None
    days = int(m.group(1) or 0)
    hours = int(m.group(2) or 0)
    minutes = int(m.group(3) or 0)
    seconds = int(m.group(4) or 0)
    total = days * 24 * 60 + hours * 60 + minutes + seconds // 60
    return total if total > 0 else None


def _detect_ingredients(lines: list[str]) -> list[str]:
    """
    Heuristic: lines with amounts/units are likely ingredients.
    """
    amount_pattern = re.compile(
        r"(\d+[\.,]?\d*\s*(g|kg|ml|l|cl|tl|el|tbsp|tsp|cup|oz|lb|prise|bunch|piece|stk|stück|pkg|pck)?)",
        re.IGNORECASE,
    )
    result = []
    for line in lines:
        stripped = line.strip()
        if not stripped or len(stripped) < 3:
            continue
        if amount_pattern.search(stripped):
            result.append(stripped)
    return result


def _detect_steps(lines: list[str]) -> list[str]:
    """
    Heuristic: numbered lines or longer instruction lines are steps.
    """
    step_pattern = re.compile(r"^(\d+[\.\):]?\s+|schritt\s+\d+|step\s+\d+)", re.IGNORECASE)
    result = []
    for line in lines:
        stripped = line.strip()
        if not stripped or len(stripped) < 15:
            continue
        if step_pattern.match(stripped) or len(stripped) > 40:
            result.append(re.sub(r"^\d+[\.\):\s]+", "", stripped).strip())
    return result


def _extract_ingredient_groups_from_jsonld(data: dict) -> list[ImportIngredientGroup]:
    """
    Attempt to extract grouped ingredients from a JSON-LD Recipe node.

    Some sites annotate ingredient sections using ``@type: HowToSection`` inside
    ``recipeIngredient`` or embed groups as separate schema objects.  We also look
    for a top-level list of named sections.
    """
    groups: list[ImportIngredientGroup] = []
    raw = data.get("recipeIngredient")

    # Case 1: recipeIngredient is a list of HowToSection / ItemList objects
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("@type") in ("HowToSection", "ItemList"):
                name = _clean_text(item.get("name", "Zutaten"))
                items = item.get("itemListElement") or item.get("recipeIngredient") or []
                ing_list = []
                for el in items:
                    if isinstance(el, str):
                        ing_list.append(_clean_text(el))
                    elif isinstance(el, dict):
                        ing_list.append(_clean_text(el.get("text") or el.get("name") or ""))
                if ing_list:
                    groups.append(ImportIngredientGroup(name=name, ingredients=ing_list))

    return groups


def _http_get(url: str, resolve: Optional[str] = None, follow_redirects: bool = False):
    """Send one GET request, imitating a browser to get past bot detection."""
    if _HAS_CURL_CFFI:
        # curl_cffi impersonates Chrome's TLS stack (JA3/ALPN/HTTP2 settings).
        options = {CurlOpt.RESOLVE: [resolve]} if resolve else {}
        with cffi_requests.Session(curl_options=options) as session:
            return session.get(
                url,
                impersonate="chrome124",
                headers={"Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7"},
                timeout=15,
                allow_redirects=follow_redirects,
            )
    # Without curl_cffi the checked address cannot be pinned.
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
    }
    return requests.get(url, headers=headers, timeout=15, allow_redirects=follow_redirects)


def _fetch_html(url: str, check_ssrf: bool = True) -> str:
    """Fetch the raw HTML of *url* with SSRF protection and bot-detection bypass."""
    if check_ssrf:
        # Follow redirects by hand: every hop has to pass the address check.
        for _ in range(_MAX_REDIRECTS + 1):
            url, resolve = _validate_url(url)
            resp = _http_get(url, resolve=resolve)
            location = resp.headers.get("Location")
            if resp.status_code not in (301, 302, 303, 307, 308) or not location:
                break
            url = urljoin(url, location)
        else:
            raise ValueError("Too many redirects")
    else:
        # Even without full SSRF protection, still require http/https.
        if urlparse(url).scheme not in ("http", "https"):
            raise ValueError("Only http/https URLs are allowed")
        resp = _http_get(url, follow_redirects=True)
    resp.raise_for_status()
    content_length = resp.headers.get("Content-Length")
    if content_length and int(content_length) > 5 * 1024 * 1024:
        raise ValueError("Response is too large")
    body = resp.content
    if len(body) > 5 * 1024 * 1024:
        raise ValueError("Response is too large")
    return body.decode(resp.encoding or "utf-8", errors="replace")


def _is_recipe_type(atype: object) -> bool:
    """Return True when *atype* represents a Recipe schema type.

    Handles both string and list forms, e.g. ``"Recipe"`` or
    ``["Recipe", "https://schema.org/Recipe"]``.
    """
    if isinstance(atype, str):
        return atype.lower() == "recipe"
    if isinstance(atype, list):
        return any(isinstance(t, str) and t.lower() == "recipe" for t in atype)
    return False


def _extract_page_text(soup: BeautifulSoup) -> str:
    """Return a compact, clean plain-text representation of the page.

    Strips empty lines and deduplicates consecutive whitespace so the result
    is suitable for passing directly to an AI text model.
    """
    lines = [line.strip() for line in soup.get_text(separator="\n").splitlines()]
    return "\n".join(line for line in lines if line)


def _parse_recipe_from_soup(soup: BeautifulSoup, url: str) -> ImportResult:
    """Extract structured recipe data from an already-parsed BeautifulSoup object."""
    import json

    # Title
    title: Optional[str] = None
    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        title = _clean_text(og_title["content"])
    if not title and soup.title:
        title = _clean_text(soup.title.text)

    # Description
    description: Optional[str] = None
    og_desc = soup.find("meta", property="og:description")
    if og_desc and og_desc.get("content"):
        description = _clean_text(og_desc["content"])

    # Image
    image_url: Optional[str] = None
    og_img = soup.find("meta", property="og:image")
    if og_img and og_img.get("content"):
        image_url = og_img["content"]

    ingredients: list[str] = []
    ingredient_groups: list[ImportIngredientGroup] = []
    steps: list[str] = []
    tags: list[str] = []
    prep_time: Optional[int] = None
    cook_time: Optional[int] = None
    servings: Optional[int] = None

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            # Unwrap top-level list
            if isinstance(data, list):
                data = next(
                    (d for d in data if isinstance(d, dict) and _is_recipe_type(d.get("@type"))),
                    {},
                )
            if not isinstance(data, dict):
                continue
            # Check @type – support both string and list forms
            if not _is_recipe_type(data.get("@type")):
                # Try @graph
                graph = data.get("@graph", [])
                data = next(
                    (d for d in graph if isinstance(d, dict) and _is_recipe_type(d.get("@type"))),
                    {},
                )
                if not data:
                    continue

            if data.get("recipeIngredient"):
                raw_ings = data["recipeIngredient"]
                groups = _extract_ingredient_groups_from_jsonld(data)
                if groups:
                    ingredient_groups = groups
                else:
                    ingredients = [
                        _clean_text(i) for i in raw_ings if isinstance(i, str)
                    ]

            if data.get("recipeInstructions"):
                raw = data["recipeInstructions"]
                if isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, str):
                            steps.append(_clean_text(item))
                        elif isinstance(item, dict):
                            item_type = item.get("@type", "")
                            if item_type == "HowToSection":
                                for sub in item.get("itemListElement", []):
                                    if isinstance(sub, str):
                                        steps.append(_clean_text(sub))
                                    elif isinstance(sub, dict):
                                        steps.append(_clean_text(sub.get("text", "")))
                            else:
                                steps.append(_clean_text(item.get("text", "")))
                elif isinstance(raw, str):
                    steps = [_clean_text(s) for s in raw.split("\n") if s.strip()]

            if data.get("keywords"):
                kw = data["keywords"]
                tags = [t.strip() for t in (kw.split(",") if isinstance(kw, str) else kw)]
            if data.get("name") and not title:
                title = _clean_text(data["name"])

            if data.get("prepTime"):
                prep_time = _parse_duration_iso(data["prepTime"])
            if data.get("cookTime"):
                cook_time = _parse_duration_iso(data["cookTime"])
            if data.get("recipeYield"):
                raw_yield = data["recipeYield"]
                if isinstance(raw_yield, list):
                    raw_yield = raw_yield[0] if raw_yield else ""
                m = re.search(r"\d+", str(raw_yield))
                if m:
                    servings = int(m.group())

            # Stop at the first valid Recipe node found
            break
        except Exception as exc:
            # Malformed JSON-LD: try the next block, then the text heuristics.
            logger.debug("Skipping unusable JSON-LD block: %s", exc)

    # Fallback: heuristic text extraction
    if not ingredients and not ingredient_groups:
        text_lines = [line for line in soup.get_text(separator="\n").splitlines() if line.strip()]
        ingredients = _detect_ingredients(text_lines)[:20]
    if not steps:
        text_lines = [line for line in soup.get_text(separator="\n").splitlines() if line.strip()]
        steps = _detect_steps(text_lines)[:15]

    return ImportResult(
        title=title,
        description=description,
        image_url=image_url,
        source_url=url,
        ingredients=ingredients,
        ingredient_groups=ingredient_groups,
        steps=steps,
        tags=tags,
        prep_time=prep_time,
        cook_time=cook_time,
        servings=servings,
    )


def scrape_url(url: str, check_ssrf: bool = True) -> ImportResult:
    """Scrape a recipe website and extract structured data."""
    html = _fetch_html(url, check_ssrf)
    soup = BeautifulSoup(html, "lxml")
    return _parse_recipe_from_soup(soup, url)


def scrape_url_with_text(url: str, check_ssrf: bool = True) -> tuple[ImportResult, str]:
    """Scrape a recipe website, returning the structured result and the raw page text.

    The raw page text is a clean, line-separated plain-text representation of
    the page suitable for passing to an AI text model as fallback when the
    structured extraction is incomplete.
    """
    html = _fetch_html(url, check_ssrf)
    soup = BeautifulSoup(html, "lxml")
    return _parse_recipe_from_soup(soup, url), _extract_page_text(soup)
