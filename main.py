import argparse
import os
import sys

from dotenv import load_dotenv

from src.analyzer import DEFAULT_MODEL, AnalysisError, analyze
from src.crawler import CrawlError, crawl, normalize_url
from src.reporter import REPO_PATTERN, ReportError, build_report, post_issue, save_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Autonomous website QA and bug reporter")
    parser.add_argument("--url", required=True, help="page to test")
    parser.add_argument("--repo", help="GitHub repository as owner/repo")
    parser.add_argument("--post-issue", action="store_true", help="file the report as a GitHub issue")
    parser.add_argument("--timeout", type=int, default=30, help="page load timeout in seconds")
    args = parser.parse_args()

    if args.post_issue and not args.repo:
        parser.error("--post-issue requires --repo")
    if args.repo and not REPO_PATTERN.match(args.repo):
        parser.error("--repo must be in owner/repo form")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    return args


def fail(message: str) -> int:
    print(f"Error: {message}", file=sys.stderr)
    return 1


def run() -> int:
    args = parse_args()
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY")
    token = os.getenv("GITHUB_TOKEN")
    model = os.getenv("GEMINI_MODEL") or DEFAULT_MODEL

    if not api_key:
        return fail("GEMINI_API_KEY is not set. Add it to .env")
    if args.post_issue and not token:
        return fail("GITHUB_TOKEN is not set. Add it to .env")

    try:
        url = normalize_url(args.url)
        print(f"Crawling {url}")
        result = crawl(url, timeout=args.timeout)
    except CrawlError as exc:
        return fail(str(exc))

    print(
        f"Found {len(result.console_errors)} console errors, "
        f"{len(result.failed_resources)} failed resources, "
        f"{len(result.broken_links)} broken links"
    )

    print(f"Analyzing with {model}")
    analysis = None
    try:
        analysis = analyze(result, api_key, model)
    except AnalysisError as exc:
        fail(str(exc))

    report = build_report(result, analysis)
    try:
        path = save_report(report, url)
        print(f"Report saved to {path}")
        if analysis is None:
            return 1
        if args.post_issue:
            title = f"[QA] {analysis.overall_severity} severity: {result.title or url}"
            print(f"Issue created: {post_issue(args.repo, title, report, token)}")
    except ReportError as exc:
        return fail(str(exc))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except KeyboardInterrupt:
        sys.exit(130)
