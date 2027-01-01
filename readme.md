# Website QA Reporter

A Python command line tool that tests a web page with Playwright, uses Gemini to spot UI glitches and functional bugs, and saves a Markdown report or files a GitHub Issue.

## Features

- Loads a page in headless Chromium and takes a full-page screenshot
- Collects console errors and failed page resources
- Checks up to 100 links on the page for 4xx and 5xx responses
- Sends the screenshot and logs to the Gemini API for analysis
- Saves a Markdown report and can open it as a GitHub Issue

## Requirements

- Python 3.10 or newer
- A Gemini API key
- A GitHub token with "Issues: read and write" (only for `--post-issue`)

## Installation

1. Create and activate a virtual environment

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
```

2. Install the dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

3. Create your `.env` file

```bash
cp .env.example .env           # Windows: copy .env.example .env
```

## Configuration

| Variable | Description |
|---|---|
| `GEMINI_API_KEY` | Required |
| `GITHUB_TOKEN` | Required only with `--post-issue` |
| `GEMINI_MODEL` | Optional, defaults to `gemini-3.8-flash` |

## Usage

Save a report locally:

```bash
python main.py --url <page-url>
```

Save a report and file a GitHub Issue:

```bash
python main.py --url <page-url> --repo <owner>/<repo> --post-issue
```

| Option | Description |
|---|---|
| `--url` | Page to test (required) |
| `--repo` | GitHub repository as `owner/repo` |
| `--post-issue` | File the report as an Issue (needs `--repo`) |
| `--timeout` | Page load timeout in seconds (default 30) |

## Output

- `reports/` holds the Markdown reports
- `screenshots/` holds the full-page PNG screenshots

Exit code 0 means success. A non-zero code means the run failed or was stopped. If the Gemini analysis fails, a report with the technical findings is still saved, but no Issue is filed.

## Project Structure

| File | Purpose |
|---|---|
| `main.py` | Command line interface |
| `src/crawler.py` | Page loading, error capture, link checks, screenshot |
| `src/analyzer.py` | Gemini analysis |
| `src/reporter.py` | Markdown report and GitHub Issue |
| `requirements.txt` | Dependencies |
| `.env.example` | Sample configuration |

## Limitations

- Tests one page per run and does not crawl the whole site
- Only the first 9,600 pixels of page height are sent to Gemini
- The screenshot is not attached to the GitHub Issue
- AI findings can be wrong, so confirm them before acting

## Privacy

Screenshots and logs are sent to Google. Common secret parameters in URLs are redacted, but check reports for private data before posting to a public repository.
