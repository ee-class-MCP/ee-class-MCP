"""Capture real ee-class pages as anonymized HTML fixtures for unit tests.

Usage (credentials are read from .env, never passed on the command line):

    uv run python scripts/capture_fixtures.py /dashboard --redact "王小明"
    uv run python scripts/capture_fixtures.py /dashboard /dashboard/latestEvent --redact "王小明"
    uv run python scripts/capture_fixtures.py /dashboard --redact "王小明" --offline  # no login

``--redact`` is required: pass every form of your name that ee-class shows. For every path
it writes:
- tests/fixtures/raw/<name>.html  -> the untouched page (gitignored, never commit it)
- tests/fixtures/<name>.html      -> the anonymized copy, only if no known secret remains

Anonymization only covers the patterns listed in this file (session tokens, e-mail, phone,
student ID, the ``--redact`` names, discussion authors and titles, level and points).
Other people's names elsewhere on a page are NOT detected, so always read the anonymized
file before committing it.
"""

import argparse
import asyncio
import re
import sys
from collections.abc import Callable
from pathlib import Path

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import EeClassClient, EeClassClientError
from eeclass_mcp.config import Settings
from eeclass_mcp.logging_config import setup_logging

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

# Replacement values follow tests/fixtures/README.md (#2) so every fixture looks alike.
STUDENT_ID_PLACEHOLDER = "100000000"
PHONE_PLACEHOLDER = "0900000000"
HASH_PLACEHOLDER = "0000000000000000"

# Per-session tokens, contact details and IDs that identify the user.
# Replacements use \g<1> because a bare \1 followed by digits (e.g. \1000...) is read as
# an octal escape.
_TOKEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # ajaxAuth=xxx in URLs, "ajaxAuth":"xxx" / ajaxAuth: 'xxx' in inline JS
    (re.compile(r"(ajaxAuth[\"']?\s*[=:]\s*[\"']?)[^\"'&\s<>,;)]+"), r"\g<1>REDACTED"),
    # ?auth=xxx / &auth=xxx download tokens
    (re.compile(r"([?&](?:amp;)?auth=)[^\"'&\s<>]+"), r"\g<1>REDACTED"),
    # <input name="anticsrf" value="xxx"> in either attribute order, and JSON forms
    (re.compile(r"(name=[\"']anticsrf[\"'][^>]*?value=[\"'])[^\"']*"), r"\g<1>REDACTED"),
    (
        re.compile(r"(value=[\"'])[^\"']*([\"'][^>]*?name=[\"']anticsrf[\"'])"),
        r"\g<1>REDACTED\g<2>",
    ),
    (re.compile(r"([\"']?anticsrf[\"']?\s*[=:]\s*[\"'])[^\"']*"), r"\g<1>REDACTED"),
    (re.compile(r"(PHPSESSID[\"']?\s*[=:]\s*[\"']?)[^\"'&\s<>;]+"), r"\g<1>REDACTED"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "redacted@example.com"),
    (re.compile(r"\b09\d{8}\b"), PHONE_PLACEHOLDER),
    # userId=123 / "poster":123 / ouid: '123' in URLs and inline JS
    (re.compile(r"((?:userId|poster|ouid)[\"']?\s*[=:]\s*[\"']?)\d+"), r"\g<1>0"),
    # Per-file hashes in /download/<hash> and /sysdata/.../<hash>
    (
        re.compile(r"(/(?:download|sysdata)/(?:[^\"'\s<>?]*/)?)[0-9a-f]{16,}"),
        rf"\g<1>{HASH_PLACEHOLDER}",
    ),
    # Level and badge points on the dashboard sidebar ("等級 7", "7537 分")
    (re.compile(r"等級\s*\d+"), "等級 0"),
    (re.compile(r"\d+(\s*分\s*<span[^>]*fa-chevron-right)"), r"0\g<1>"),
]

# Other students' names: "(王小明)" author tags in discussion / event lists
_AUTHOR_TAG = re.compile(
    r"(<div\s+class=[\"']icon pull-right[\"']\s*>\s*<span[^>]*fs-hint[^>]*>)\([^)<]*\)(</span>)"
)
# User-written discussion titles (may mention classmates by name)
_DISCUSSION_TITLE = re.compile(
    r"(<a\s+href=[\"']/course/courseDiscuss/\d+[\"'](?:(?!</a>).)*?"
    r"<span\s+class=[\"']\s*text\s*[\"']\s*>)[^<]*(</span>)",
    re.DOTALL,
)


class CaptureError(Exception):
    """Raised before any file is written when the requested capture is unsafe."""


def fixture_name(path: str) -> str:
    """'/dashboard/latestEvent' -> 'dashboard_latestEvent'. The query string is ignored."""
    name = re.sub(r"[^\w]+", "_", path.split("?", 1)[0].strip("/")).strip("_")
    return name or "index"


def check_unique_names(paths: list[str]) -> dict[str, str]:
    """Map each path to its fixture name, refusing two paths that share one.

    The query string is not part of the name (#2's fixtures already rely on that), so
    e.g. ``/bulletin/content/?id=1`` and ``?id=2`` would overwrite each other.
    """
    names: dict[str, str] = {}
    for path in paths:
        name = fixture_name(path)
        if name in names.values():
            other = next(p for p, n in names.items() if n == name)
            raise CaptureError(
                f"{other!r} and {path!r} both map to {name}.html; capture them in separate runs."
            )
        names[path] = name
    return names


def anonymize(html: str, student_id: str, names: list[str]) -> str:
    """Replace tokens, contact details, the student ID, and the known names.

    The user's own names (``--redact``) become 使用者01, 使用者02... and discussion author
    tags continue the numbering. Discussion titles become 測試討論 N.
    """
    for pattern, repl in _TOKEN_PATTERNS:
        html = pattern.sub(repl, html)
    if student_id:
        html = html.replace(student_id, STUDENT_ID_PLACEHOLDER)

    # Longest first so "王小明" is replaced before a substring like "小明".
    unique_names = sorted({n for n in names if n}, key=len, reverse=True)
    for i, name in enumerate(unique_names, start=1):
        html = html.replace(name, f"使用者{i:02d}")

    counter = iter(range(len(unique_names) + 1, 10_000))
    html = _AUTHOR_TAG.sub(lambda m: f"{m[1]}(使用者{next(counter):02d}){m[2]}", html)
    titles = iter(range(1, 10_000))
    return _DISCUSSION_TITLE.sub(lambda m: f"{m[1]}測試討論 {next(titles)}{m[2]}", html)


def find_leaks(html: str, secrets: list[str]) -> list[str]:
    """Return the secrets (student ID, names) that are still present in ``html``."""
    return [s for s in secrets if s and s in html]


def _default_client(settings: Settings) -> EeClassClient:
    return HttpxEeClassClient(settings, PlaywrightAuthProvider(settings))


async def capture(
    paths: list[str],
    names: list[str],
    *,
    offline: bool,
    settings: Settings | None = None,
    fixture_dir: Path = FIXTURE_DIR,
    client_factory: Callable[[Settings], EeClassClient] = _default_client,
) -> int:
    """Capture (or, offline, re-read) each page and write its anonymized fixture.

    Fails closed: without ``names`` nothing is captured, and a page in which the student ID
    or a name is still found after anonymization is not written. Returns 1 if any page was
    withheld, else 0.
    """
    names = [n.strip() for n in names if n.strip()]
    if not names:
        raise CaptureError("Pass your name with --redact; it is not detected automatically.")
    fixture_names = check_unique_names(paths)

    settings = settings or Settings()
    student_id = settings.username.strip()
    raw_dir = fixture_dir / "raw"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    client = None if offline else client_factory(settings)
    withheld = 0
    try:
        for path, name in fixture_names.items():
            raw_path = raw_dir / f"{name}.html"
            if client is None:
                html = raw_path.read_text(encoding="utf-8")
            else:
                html = await client.get_html(path)
                raw_path.write_text(html, encoding="utf-8")

            clean = anonymize(html, student_id, names)
            if leaks := find_leaks(clean, [student_id, *names]):
                withheld += 1
                print(f"{path}: NOT written, {len(leaks)} secret(s) still present")
                continue
            (fixture_dir / f"{name}.html").write_text(clean, encoding="utf-8")
            print(f"{path} -> {fixture_dir.name}/{name}.html ({len(clean)} chars) [ok]")
    finally:
        if client is not None:
            await client.close()
    return 1 if withheld else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", help="ee-class paths, e.g. /dashboard")
    parser.add_argument(
        "--redact",
        action="append",
        required=True,
        metavar="NAME",
        help="your name as ee-class shows it (required); repeat for other spellings",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="re-anonymize the saved tests/fixtures/raw/ copies instead of logging in",
    )
    args = parser.parse_args()
    settings = Settings()
    setup_logging(settings.log_level)
    try:
        code = asyncio.run(
            capture(args.paths, args.redact, offline=args.offline, settings=settings)
        )
    except (CaptureError, EeClassClientError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(code)


if __name__ == "__main__":
    main()
