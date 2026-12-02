"""End-to-end tests for the builtin gmail-triage scripts against a fake gws."""

import base64
import csv
import json
import os
from importlib import resources
from pathlib import Path
import subprocess
import sys

import pytest

_SCRIPTS = (
    Path(str(resources.files("lincy.workspace")))
    / "templates" / "kernel" / "builtin-skills" / "gmail-triage" / "scripts"
)

# Fake gws: a JSON state file stands in for the mailbox. Mirrors the real CLI's
# behaviour that matters here: API errors are JSON on stdout with exit code 1.
_FAKE_GWS = r'''
import fcntl, json, os, re, sys
state_path = os.environ["FAKE_GWS_STATE"]
# The scripts call gws from 8 threads; serialize the read-modify-write.
lock = open(state_path + ".lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX)
state = json.load(open(state_path))
args = sys.argv[1:]
assert args[:3] == ["gmail", "users", "messages"], args
op = args[3]
params = json.loads(args[args.index("--params") + 1])
body = json.loads(args[args.index("--json") + 1]) if "--json" in args else {}
state.setdefault("calls", []).append(op)

def fail_404():
    print(json.dumps({"error": {"code": 404, "message": "Requested entity was not found."}}))
    json.dump(state, open(state_path, "w"))
    sys.exit(1)

if op == "list":
    q = params["q"]
    after = re.search(r"after:(\d+)", q)
    ids = [gid for gid, m in state["messages"].items()
           if ("in:inbox" not in q or "INBOX" in m["labelIds"])
           and (not after or int(m["internalDate"]) // 1000 > int(after.group(1)))]
    print(json.dumps({"messages": [{"id": gid} for gid in ids]}))
else:
    msg = state["messages"].get(params["id"])
    if msg is None:
        fail_404()
    if op == "get":
        print(json.dumps(msg if params.get("format") == "full"
                         else {"id": params["id"], "labelIds": msg["labelIds"]}))
    elif op == "modify":
        if any(value == [] for value in body.values()):
            sys.exit("empty label list in modify payload")
        labels = [l for l in msg["labelIds"] if l not in body.get("removeLabelIds", [])]
        msg["labelIds"] = labels + [l for l in body.get("addLabelIds", []) if l not in labels]
        print("{}")
    elif op == "trash":
        msg["labelIds"] = [l for l in msg["labelIds"] if l != "INBOX"] + ["TRASH"]
        print("{}")
    else:
        sys.exit(f"unsupported op {op}")
json.dump(state, open(state_path, "w"))
'''

_ACTIONS_MD = """# Mail rules

Some prose.

```gmail-actions
# code  add  remove
A  TRASH  -
B  Label_16  -
R  Label_14  Label_17
H  -  -
X  -  INBOX
```
"""


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _message(ts: int, sender: str, subject: str, msgid: str, payload_parts: list[dict],
             labels: list[str] | None = None) -> dict:
    return {
        "internalDate": str(ts * 1000),
        "labelIds": labels or ["INBOX", "UNREAD"],
        "snippet": "snippet text",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": sender},
                {"name": "Subject", "value": subject},
                {"name": "Message-ID", "value": f"<{msgid}>"},
            ],
            "parts": payload_parts,
        },
    }


@pytest.fixture
def mailbox(tmp_path: Path) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gws = bin_dir / "gws"
    gws.write_text(f"#!{sys.executable}\n{_FAKE_GWS}", encoding="utf-8")
    gws.chmod(0o755)
    state = tmp_path / "state.json"
    base = 1_800_000_000
    messages = {
        "g3": _message(base + 300, "Shop <shop@example.com>", "Sale\tnow",
                       "010101-shop@ses", [{"mimeType": "text/html",
                                            "body": {"data": _b64("<p>Big&amp;sale</p><style>x{}</style>")}}]),
        "g1": _message(base + 100, "Prof <prof@school.edu>", "HW3 due",
                       "hw3@school.edu", [{"mimeType": "text/plain",
                                           "body": {"data": _b64("HW3 is due\n\nFriday.")}}]),
        "g2": _message(base + 200, "Bank <noreply@bank>", "Statement",
                       "stmt@bank", [], labels=["INBOX", "Label_17"]),
        "old": _message(base - 1000, "Old <old@example.com>", "Old mail", "old@x", []),
    }
    state.write_text(json.dumps({"messages": messages}), encoding="utf-8")
    actions = tmp_path / "long-term-ops-mail.md"
    actions.write_text(_ACTIONS_MD, encoding="utf-8")
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
           "FAKE_GWS_STATE": str(state)}
    return {"env": env, "state": state, "actions": actions, "after": base, "job": tmp_path / "job"}


def _run(mailbox: dict, script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(_SCRIPTS / script), *args],
        capture_output=True, text=True, env=mailbox["env"], timeout=60,
    )


def _fetch(mailbox: dict) -> subprocess.CompletedProcess:
    from datetime import datetime
    after = datetime.fromtimestamp(mailbox["after"]).strftime("%Y-%m-%d %H:%M:%S")
    return _run(mailbox, "fetch.py", str(mailbox["job"]), "--after", after)


def _labels(mailbox: dict, gid: str) -> list[str]:
    return json.loads(mailbox["state"].read_text())["messages"][gid]["labelIds"]


def test_fetch_numbers_new_messages_in_date_order(mailbox):
    result = _fetch(mailbox)

    assert result.returncode == 0, result.stderr
    with (mailbox["job"] / "messages.tsv").open(newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    assert [(r["no"], r["gmail_id"]) for r in rows] == [("1", "g1"), ("2", "g2"), ("3", "g3")]
    assert rows[0]["message_id"] == "hw3@school.edu"
    assert rows[0]["body"] == "HW3 is due Friday."
    assert rows[1]["body"] == "snippet text"  # no text part: falls back to the snippet
    assert rows[2]["body"] == "Big&sale"  # html stripped, style dropped
    assert rows[2]["subject"] == "Sale now"  # tabs never reach the TSV
    brief = (mailbox["job"] / "brief.txt").read_text().splitlines()
    assert brief[0].startswith("fetched_at=") and brief[0].endswith("query=in:inbox count=3")
    assert brief[1].startswith("1. ") and brief[1].endswith("| Prof <prof@school.edu> | HW3 due")
    assert result.stdout.splitlines() == brief


def test_fetch_refuses_an_existing_job_dir(mailbox):
    assert _fetch(mailbox).returncode == 0
    again = _fetch(mailbox)
    assert again.returncode != 0
    assert "already exists" in again.stderr


def test_full_pipeline_applies_and_verifies(mailbox):
    assert _fetch(mailbox).returncode == 0
    (mailbox["job"] / "decisions.tsv").write_text(
        "no\taction\timportant\tunsure\treason\n"
        "1\tB\t1\t0\tHW3 due Friday\n"
        "2 R 0 0 statement already handled\n"  # spaces work too
        "3\tA\t0\t0\tpromo\n",
        encoding="utf-8",
    )

    plan = _run(mailbox, "build_plan.py", str(mailbox["job"]), "--actions", str(mailbox["actions"]))
    assert plan.returncode == 0, plan.stderr
    assert "plan rows=3 A=1 B=1 R=1" in plan.stdout
    assert "important: 1\n  1. " in plan.stdout and "HW3 due -- HW3 due Friday" in plan.stdout
    with (mailbox["job"] / "plan.tsv").open(newline="") as f:
        rows = {r["no"]: r for r in csv.DictReader(f, delimiter="\t")}
    assert rows["2"]["message_id"] == "stmt@bank"
    assert (rows["2"]["add_labels"], rows["2"]["remove_labels"]) == ("Label_14", "Label_17")

    applied = _run(mailbox, "apply.py", str(mailbox["job"]))
    assert applied.returncode == 0, applied.stderr
    assert applied.stdout.strip().endswith("applied=3 bad=0")
    assert "Label_16" in _labels(mailbox, "g1") and "INBOX" in _labels(mailbox, "g1")
    assert set(_labels(mailbox, "g2")) == {"INBOX", "Label_14"}
    assert "TRASH" in _labels(mailbox, "g3")
    assert "INBOX" in _labels(mailbox, "old")  # untouched

    verified = _run(mailbox, "verify.py", str(mailbox["job"]))
    assert verified.returncode == 0, verified.stderr
    last = "total=3 A=1 B=1 R=1 mismatches=0 notfound=0"
    assert verified.stdout.strip() == last
    assert (mailbox["job"] / "log.txt").read_text().splitlines()[-1] == last


def test_verify_reports_mismatch_and_notfound(mailbox):
    assert _fetch(mailbox).returncode == 0
    (mailbox["job"] / "decisions.tsv").write_text("1 B 0 0 x\n2 H 0 1 x\n3 H 0 0 x\n")
    assert _run(mailbox, "build_plan.py", str(mailbox["job"]),
                "--actions", str(mailbox["actions"])).returncode == 0
    state = json.loads(mailbox["state"].read_text())
    del state["messages"]["g3"]
    mailbox["state"].write_text(json.dumps(state))

    verified = _run(mailbox, "verify.py", str(mailbox["job"]))  # apply never ran

    assert verified.stdout.strip().splitlines()[-1] == "total=3 B=1 H=2 mismatches=1 notfound=1"
    applied = _run(mailbox, "apply.py", str(mailbox["job"]))
    assert "3\tg3\tH\tskip" in (mailbox["job"] / "apply_log.txt").read_text()
    assert applied.stdout.strip().endswith("applied=3 bad=0")


@pytest.mark.parametrize("decisions, expected", [
    ("1 B 0 0 x\n2 B 0 0 x\n", "no decision for: 3"),
    ("1 B 0 0 x\n1 A 0 0 x\n2 B 0 0 x\n3 A 0 0 x\n", "no 1: listed more than once"),
    ("1 B 0 0 x\n2 B 0 0 x\n3 A 0 0 x\n9 A 0 0 x\n", "no 9: not in messages.tsv"),
    ("1 Z 0 0 x\n2 B 0 0 x\n3 A 0 0 x\n", "no 1: unknown action Z"),
    ("1 B yes 0 x\n2 B 0 0 x\n3 A 0 0 x\n", "no 1: important and unsure must be 0 or 1"),
    ("1 A 0 1 x\n2 B 0 0 x\n3 A 0 0 x\n", "no 1: unsure messages must use a no-op action"),
])
def test_build_plan_rejects_bad_decisions(mailbox, decisions, expected):
    assert _fetch(mailbox).returncode == 0
    (mailbox["job"] / "decisions.tsv").write_text(decisions)

    result = _run(mailbox, "build_plan.py", str(mailbox["job"]), "--actions", str(mailbox["actions"]))

    assert result.returncode != 0
    assert expected in result.stderr
    assert not (mailbox["job"] / "plan.tsv").exists()


def test_build_plan_requires_the_fenced_action_table(mailbox, tmp_path):
    assert _fetch(mailbox).returncode == 0
    (mailbox["job"] / "decisions.tsv").write_text("1 B 0 0 x\n2 B 0 0 x\n3 A 0 0 x\n")
    no_table = tmp_path / "rules.md"
    no_table.write_text("# rules without a table\n")
    bad_table = tmp_path / "bad.md"
    bad_table.write_text("```gmail-actions\nA TRASH,Label_1 -\n```\n")

    missing = _run(mailbox, "build_plan.py", str(mailbox["job"]), "--actions", str(no_table))
    bad = _run(mailbox, "build_plan.py", str(mailbox["job"]), "--actions", str(bad_table))

    assert "no ```gmail-actions block" in missing.stderr
    assert "TRASH must stand alone" in bad.stderr


def test_scripts_reject_relative_job_dir(mailbox):
    result = _run(mailbox, "verify.py", "relative/job")
    assert result.returncode != 0
    assert "absolute path" in result.stderr
