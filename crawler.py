import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import urldefrag, urlsplit, urlunsplit

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

VIEWPORT = {"width": 1440, "height": 900}
MAX_LINKS = 100
LINK_TIMEOUT = 10
# These usually mean bot protection or a login wall, not a dead link
UNVERIFIABLE_STATUSES = {401, 403, 429, 999}
SENSITIVE_PARAM = re.compile(
    r"((?:token|key|secret|password|passwd|signature|sig|auth|session|code)[\w-]*=)[^&\s\"'#)]+",
    re.IGNORECASE,
)


class CrawlError(Exception):
    pass


@dataclass
class LinkIssue:
    url: str
    status: int | None
    reason: str


@dataclass
class CrawlResult:
    url: str
    final_url: str = ""
    title: str = ""
    status: int | None = None
    screenshot_path: Path | None = None
    console_errors: list[str] = field(default_factory=list)
    failed_resources: list[str] = field(default_factory=list)
    broken_links: list[LinkIssue] = field(default_factory=list)
    unverified_links: list[LinkIssue] = field(default_factory=list)
    links_checked: int = 0
    links_skipped: int = 0


def redact(text: str) -> str:
    return SENSITIVE_PARAM.sub(r"\1[redacted]", text)


def normalize_url(raw: str) -> str:
    url = raw.strip()
    if "://" not in url:
        url = f"https://{url}"
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError as exc:
        raise CrawlError(f"Invalid URL: {raw} ({exc})") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname or " " in parts.netloc:
        raise CrawlError(f"Invalid URL: {raw}")
    return urlunsplit(parts)


def _check_link(url: str, headers: dict) -> tuple[str, int | None, str]:
    try:
        response = requests.head(url, headers=headers, timeout=LINK_TIMEOUT, allow_redirects=True)
        # Many servers mishandle HEAD, so confirm any failure with GET
        if response.status_code >= 400:
            with requests.get(
                url, headers=headers, timeout=LINK_TIMEOUT, allow_redirects=True, stream=True
            ) as response:
                return url, response.status_code, response.reason
        return url, response.status_code, response.reason
    except requests.Timeout:
        return url, None, "Timed out"
    except requests.RequestException as exc:
        return url, None, type(exc).__name__


def _check_links(hrefs: list[str], user_agent: str, result: CrawlResult) -> None:
    links = list(
        dict.fromkeys(
            urldefrag(href).url for href in hrefs if href.startswith(("http://", "https://"))
        )
    )
    result.links_skipped = max(0, len(links) - MAX_LINKS)
    links = links[:MAX_LINKS]
    result.links_checked = len(links)
    headers = {"User-Agent": user_agent}

    with ThreadPoolExecutor(max_workers=8) as pool:
        for url, status, reason in pool.map(lambda link: _check_link(link, headers), links):
            if status is not None and status < 400:
                continue
            issue = LinkIssue(redact(url), status, reason)
            if status is None or status in UNVERIFIABLE_STATUSES:
                result.unverified_links.append(issue)
            else:
                result.broken_links.append(issue)


def _scroll_page(page) -> None:
    # Triggers lazy-loaded content; capped so infinite-scroll pages still finish
    for _ in range(30):
        at_bottom = page.evaluate(
            "() => { window.scrollBy(0, window.innerHeight);"
            " return window.scrollY + window.innerHeight >= document.documentElement.scrollHeight; }"
        )
        page.wait_for_timeout(150)
        if at_bottom:
            break
    page.evaluate("() => window.scrollTo(0, 0)")
    page.wait_for_timeout(300)


def crawl(url: str, screenshot_dir: Path = Path("screenshots"), timeout: int = 30) -> CrawlResult:
    url = normalize_url(url)
    result = CrawlResult(url=redact(url))

    def on_console(message):
        if message.type == "error":
            source = message.location.get("url", "")
            suffix = f" ({source})" if source else ""
            result.console_errors.append(redact(f"{message.text}{suffix}"))

    def on_response(response):
        if response.status >= 400:
            kind = response.request.resource_type
            result.failed_resources.append(redact(f"{response.status} {kind}: {response.url}"))

    def on_request_failed(request):
        failure = request.failure or "unknown error"
        # Aborts are normal when a page cancels its own requests
        if "ERR_ABORTED" not in failure:
            result.failed_resources.append(
                redact(f"{failure} {request.resource_type}: {request.url}")
            )

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport=VIEWPORT)
                page.on("console", on_console)
                page.on("pageerror", lambda err: result.console_errors.append(redact(f"Uncaught: {err}")))
                page.on("response", on_response)
                page.on("requestfailed", on_request_failed)

                response = page.goto(url, wait_until="load", timeout=timeout * 1000)
                try:
                    page.wait_for_load_state("networkidle", timeout=5000)
                except PlaywrightTimeout:
                    pass  # pages with polling or websockets never go idle

                _scroll_page(page)

                result.status = response.status if response else None
                result.final_url = redact(page.url)
                result.title = page.title()

                screenshot_dir.mkdir(parents=True, exist_ok=True)
                host = re.sub(r"[^\w.-]", "_", urlsplit(url).hostname)
                path = screenshot_dir / f"{host}-{datetime.now():%Y%m%d-%H%M%S}.png"
                page.screenshot(path=path, full_page=True, timeout=timeout * 1000)
                result.screenshot_path = path

                hrefs = page.eval_on_selector_all("a[href]", "els => els.map(a => a.href)")
                user_agent = page.evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
            finally:
                browser.close()
    except PlaywrightTimeout as exc:
        raise CrawlError(f"Timed out after {timeout}s while loading {url}") from exc
    except PlaywrightError as exc:
        if "Executable doesn't exist" in str(exc):
            raise CrawlError("Chromium is not installed. Run: playwright install chromium") from exc
        raise CrawlError(f"Could not load {url}: {str(exc).splitlines()[0]}") from exc

    _check_links(hrefs, user_agent, result)
    result.console_errors = list(dict.fromkeys(result.console_errors))
    result.failed_resources = list(dict.fromkeys(result.failed_resources))
    return result
