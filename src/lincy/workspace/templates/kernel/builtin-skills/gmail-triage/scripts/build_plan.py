"""Turn numbered decisions into plan.tsv; the model never copies Message-IDs.

Usage:
  uv run python build_plan.py JOB_DIR --actions PATH

Inputs:
  JOB_DIR/messages.tsv   written by fetch.py
  JOB_DIR/decisions.tsv  written by the classifier, one line per message:
                         no  action  important  unsure  reason
                         (tab or space separated; header line optional;
                         important / unsure are 0 or 1)
  PATH                   action table: the ```gmail-actions fenced block of a
                         markdown file, or a plain file with the same lines:
                         code  add_labels  remove_labels
                         (comma lists, "-" for none, "TRASH" alone in
                         add_labels means move to trash; "#" starts a comment)

Writes JOB_DIR/plan.tsv only when every check passes; otherwise lists every
problem and exits non-zero. Prints action counts and the important / unsure
messages with their sender and subject taken from messages.tsv.
"""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

# Keep __pycache__ out of the synced kernel skill directory.
sys.dont_write_bytecode = True
from gmail_common import MESSAGES_FIELDS, PLAN_FIELDS, job_dir_arg, read_tsv, write_tsv  # noqa: E402

_FENCE = re.compile(r"^```gmail-actions[ \t]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
_LABEL = re.compile(r"^[A-Za-z0-9_]+$")


def load_actions(path: Path) -> dict[str, tuple[list[str], list[str]]]:
    text = path.read_text(encoding="utf-8")
    match = _FENCE.search(text)
    if match is None and path.suffix == ".md":
        sys.exit(f"{path}: no ```gmail-actions block found")
    body = match.group(1) if match else text

    actions: dict[str, tuple[list[str], list[str]]] = {}
    errors = []
    for line in body.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 3:
            errors.append(f"action line needs 3 fields (code add remove): {line}")
            continue
        code, add, remove = parts
        add_labels = [] if add == "-" else add.split(",")
        remove_labels = [] if remove == "-" else remove.split(",")
        if code in actions:
            errors.append(f"duplicate action code {code}")
        if not all(_LABEL.match(label) for label in add_labels + remove_labels):
            errors.append(f"bad label name in: {line}")
        if "TRASH" in remove_labels or ("TRASH" in add_labels and len(add_labels) > 1):
            errors.append(f"TRASH must stand alone in add_labels: {line}")
        actions[code] = (add_labels, remove_labels)
    if errors:
        sys.exit("\n".join(errors))
    if not actions:
        sys.exit(f"{path}: action table is empty")
    return actions


def load_decisions(path: Path) -> list[list[str]]:
    if not path.exists():
        sys.exit(f"missing {path}")
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 4)
        if parts[0] == "no":
            continue  # header
        rows.append(parts + [""] * (5 - len(parts)))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("job_dir", type=job_dir_arg)
    parser.add_argument("--actions", type=Path, required=True)
    args = parser.parse_args()

    messages = {r["no"]: r for r in read_tsv(args.job_dir / "messages.tsv", MESSAGES_FIELDS)}
    actions = load_actions(args.actions)
    decisions = load_decisions(args.job_dir / "decisions.tsv")

    errors = []
    seen: dict[str, list[str]] = {}
    for no, action, important, unsure, reason in decisions:
        if no not in messages:
            errors.append(f"no {no}: not in messages.tsv")
            continue
        if no in seen:
            errors.append(f"no {no}: listed more than once")
            continue
        if action not in actions:
            errors.append(f"no {no}: unknown action {action}")
        if important not in ("0", "1") or unsure not in ("0", "1"):
            errors.append(f"no {no}: important and unsure must be 0 or 1")
        if unsure == "1" and actions.get(action) != ([], []):
            errors.append(f"no {no}: unsure messages must use a no-op action")
        seen[no] = [action, important, unsure, reason]
    missing = [no for no in messages if no not in seen]
    if missing:
        errors.append(f"no decision for: {', '.join(missing)}")
    if errors:
        sys.exit("plan.tsv not written:\n" + "\n".join(errors))

    plan = []
    for no, msg in messages.items():
        action, _, _, reason = seen[no]
        add_labels, remove_labels = actions[action]
        plan.append({
            "no": no,
            "message_id": msg["message_id"],
            "gmail_id": msg["gmail_id"],
            "action": action,
            "add_labels": ",".join(add_labels),
            "remove_labels": ",".join(remove_labels),
            "note": reason,
        })
    write_tsv(args.job_dir / "plan.tsv", PLAN_FIELDS, plan)

    counts = Counter(row["action"] for row in plan)
    print(f"plan rows={len(plan)} " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for title, index in (("important", 1), ("unsure", 2)):
        picked = [no for no in messages if seen[no][index] == "1"]
        print(f"{title}: {len(picked)}")
        for no in picked:
            msg = messages[no]
            print(f"  {no}. {msg['date'][5:]} | {msg['from']} | {msg['subject']} -- {seen[no][3]}")


if __name__ == "__main__":
    main()
