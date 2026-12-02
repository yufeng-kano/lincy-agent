"""Fetch Gmail messages into a numbered list for classification.

Usage:
  uv run python fetch.py JOB_DIR --after "YYYY-MM-DD HH:MM" [--query "in:inbox"]
  uv run python fetch.py JOB_DIR --query "in:inbox older_than:1d"

Writes JOB_DIR/messages.tsv (one row per message, numbered from 1 in date
order, with a body excerpt) and JOB_DIR/brief.txt (header line plus one
"no. date | from | subject" line per message, meant to be pasted verbatim).
Read-only: only `messages list` and `messages get` are called.
"""

import argparse
import base64
import html
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

# Keep __pycache__ out of the synced kernel skill directory.
sys.dont_write_bytecode = True
from gmail_common import (  # noqa: E402
    MESSAGES_FIELDS, THREADS, gws, job_dir_arg, message_params, write_tsv,
)

FROM_MAX = 60
SUBJECT_MAX = 120


def parse_after(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        sys.exit(f"--after must look like 'YYYY-MM-DD HH:MM', got: {value}")
    return moment if moment.tzinfo else moment.astimezone()


def list_ids(query: str, limit: int) -> list[str]:
    ids: list[str] = []
    token = None
    while True:
        params = {"userId": "me", "q": query, "maxResults": 100}
        if token:
            params["pageToken"] = token
        res = gws(["gmail", "users", "messages", "list", "--params", json.dumps(params)])
        ids += [m["id"] for m in res.get("messages") or []]
        if len(ids) > limit:
            sys.exit(f"more than {limit} messages match '{query}'; use a later --after or raise --max")
        token = res.get("nextPageToken")
        if not token:
            return ids


def decode_part(part: dict) -> str:
    data = (part.get("body") or {}).get("data")
    if not data:
        return ""
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def find_text(payload: dict, mime: str) -> str:
    if payload.get("mimeType") == mime:
        return decode_part(payload)
    for part in payload.get("parts") or []:
        text = find_text(part, mime)
        if text:
            return text
    return ""


def body_excerpt(msg: dict, limit: int) -> str:
    payload = msg.get("payload") or {}
    text = find_text(payload, "text/plain")
    if not text:
        raw_html = find_text(payload, "text/html")
        raw_html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw_html)
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw_html))
    text = text or html.unescape(msg.get("snippet") or "")
    return clean(text)[:limit]


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def fetch_one(gmail_id: str, body_chars: int) -> dict:
    msg = gws(["gmail", "users", "messages", "get", "--params",
               message_params(gmail_id, format="full")])
    headers = {h["name"].lower(): h["value"] for h in (msg.get("payload") or {}).get("headers") or []}
    sent = datetime.fromtimestamp(int(msg["internalDate"]) / 1000).astimezone()
    return {
        "_ts": sent.timestamp(),
        "message_id": headers.get("message-id", "").strip().strip("<>"),
        "gmail_id": gmail_id,
        "date": sent.strftime("%Y-%m-%d %H:%M"),
        "from": clean(headers.get("from", ""))[:FROM_MAX],
        "subject": clean(headers.get("subject", ""))[:SUBJECT_MAX],
        "labels": ",".join(msg.get("labelIds") or []),
        "body": body_excerpt(msg, body_chars),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("job_dir", type=job_dir_arg)
    parser.add_argument("--after", type=parse_after, help="local time of the previous cutoff")
    parser.add_argument("--query", default="in:inbox", help="Gmail search query (default: in:inbox)")
    parser.add_argument("--body-chars", type=int, default=400)
    parser.add_argument("--max", type=int, default=300)
    args = parser.parse_args()

    job_dir = args.job_dir
    if (job_dir / "messages.tsv").exists():
        # Numbers in decisions.tsv refer to this file; refetching could renumber.
        sys.exit(f"{job_dir}/messages.tsv already exists; use a new job dir")
    job_dir.mkdir(parents=True, exist_ok=True)

    fetched_at = datetime.now().astimezone()
    query = args.query
    if args.after:
        query = f"{query} after:{int(args.after.timestamp())}"

    ids = list_ids(query, args.max)
    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        rows = list(pool.map(lambda gid: fetch_one(gid, args.body_chars), ids))
    rows.sort(key=lambda r: r.pop("_ts"))
    for no, row in enumerate(rows, start=1):
        row["no"] = str(no)

    write_tsv(job_dir / "messages.tsv", MESSAGES_FIELDS, rows)
    after_text = args.after.strftime("%Y-%m-%d %H:%M") if args.after else "-"
    lines = [
        f"fetched_at={fetched_at:%Y-%m-%d %H:%M} after={after_text} "
        f"query={args.query} count={len(rows)}"
    ]
    lines += [f"{r['no']}. {r['date'][5:]} | {r['from']} | {r['subject']}" for r in rows]
    brief = "\n".join(lines) + "\n"
    (job_dir / "brief.txt").write_text(brief, encoding="utf-8")
    print(brief, end="")


if __name__ == "__main__":
    main()
