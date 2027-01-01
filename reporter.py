import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import requests

from src.analyzer import Analysis, Finding
from src.crawler import CrawlResult

GITHUB_API = "https://api.github.com"
GITHUB_BODY_LIMIT = 65_536
REPO_PATTERN = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")


class ReportError(Exception):
    pass


def _clean(text: str) -> str:
    # Page and model text must not ping GitHub users or inject HTML into the issue
    text = " ".join(str(text).split())
    return text.replace("<", "&lt;").replace("@", "@\u200b")


def _code_block(lines: list[str]) -> str:
    if not lines:
        return "None detected."
    body = "\n".join(" ".join(line.split()).replace("```", "'''") for line in lines[:50])
    if len(lines) > 50:
        body += f"\n... {len(lines) - 50} more"
    return f"```text\n{body}\n```"


def _findings(items: list[Finding]) -> str:
    if not items:
        return "None detected."
    return "\n".join(
        f"- **[{f.severity}] {_clean(f.title)}** ({_clean(f.location)}): {_clean(f.description)}"
        for f in items
    )


def _links(result: CrawlResult) -> str:
    lines = [f"- `{link.status}` {_clean(link.url)}" for link in result.broken_links]
    text = "\n".join(lines) or "None detected."
    if result.unverified_links:
        text += "\n\nCould not be verified (blocked, rate-limited or unreachable):\n\n"
        text += "\n".join(
            f"- `{link.status or link.reason}` {_clean(link.url)}"
            for link in result.unverified_links
        )
    checked = f"\n\nChecked {result.links_checked} links."
    if result.links_skipped:
        checked += f" {result.links_skipped} over the limit were skipped."
    return text + checked


def build_report(result: CrawlResult, analysis: Analysis | None) -> str:
    sections = [
        f"# QA Report: {_clean(result.title) or result.final_url}",
        f"- URL: {_clean(result.final_url)}\n"
        f"- HTTP status: {result.status or 'unknown'}\n"
        f"- Generated: {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}\n"
        f"- Severity: {analysis.overall_severity if analysis else 'Not assessed'}",
        "## Summary",
        _clean(analysis.summary)
        if analysis
        else "AI analysis was unavailable. Only technical findings are listed.",
    ]
    if analysis:
        sections += [
            "## UI Glitches",
            _findings(analysis.ui_glitches),
            "## Functional Bugs",
            _findings(analysis.functional_bugs),
        ]
    sections += [
        "## Broken Links",
        _links(result),
        "## Failed Resources",
        _code_block(result.failed_resources),
        "## Console Errors",
        _code_block(result.console_errors),
    ]
    return "\n\n".join(sections) + "\n"


def save_report(markdown: str, url: str, report_dir: Path = Path("reports")) -> Path:
    host = re.sub(r"[^\w.-]", "_", urlsplit(url).hostname or "site")
    path = report_dir / f"{host}-{datetime.now():%Y%m%d-%H%M%S}.md"
    try:
        report_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(markdown, encoding="utf-8")
    except OSError as exc:
        raise ReportError(f"Could not save the report: {exc}") from exc
    return path


def post_issue(repo: str, title: str, body: str, token: str) -> str:
    if not REPO_PATTERN.match(repo):
        raise ReportError(f"Repository must be in owner/repo form, got: {repo}")
    if len(body) > GITHUB_BODY_LIMIT:
        notice = "\n\n(truncated; see the local report)"
        body = body[: GITHUB_BODY_LIMIT - len(notice)] + notice

    try:
        response = requests.post(
            f"{GITHUB_API}/repos/{repo}/issues",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"title": title[:256], "body": body},
            timeout=30,
        )
    except requests.Timeout as exc:
        # Not retried: the issue may already exist
        raise ReportError("GitHub request timed out. Check the repository before retrying.") from exc
    except requests.RequestException as exc:
        raise ReportError(f"Could not reach GitHub: {exc}") from exc

    if response.status_code != 201:
        hints = {
            401: "invalid or expired token",
            403: "token lacks permission or rate limit reached",
            404: "repository not found or token has no access",
            410: "issues are disabled on this repository",
            422: "GitHub rejected the issue content",
        }
        hint = hints.get(response.status_code, response.reason)
        raise ReportError(f"GitHub returned {response.status_code}: {hint}")
    return response.json()["html_url"]
