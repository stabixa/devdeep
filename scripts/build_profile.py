#!/usr/bin/env python3
"""Build a local focus profile from your own agent chat history, so devdeep leans toward what you work on.

    python scripts/build_profile.py                       # scan known agent history folders
    python scripts/build_profile.py --history "~/logs/**/*.jsonl" --dry-run

The profile holds only pack names, weights and subreddit names. Prompts, project names and file paths
never leave the history files, and the profile itself stays on this machine (default
~/.config/devdeep/profile.json, or the path in DEVDEEP_PROFILE). Standard library only.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devdeep_sources as ds  # noqa: E402

DEFAULT_GLOBS = [
    "~/.claude/projects/*/*.jsonl",        # Claude Code
    "~/.codex/sessions/**/*.jsonl",        # Codex CLI
    "~/.gemini/tmp/*/chats/*.json",        # Gemini CLI
    "~/.local/share/opencode/storage/message/**/*.json",  # opencode (JSON store)
]
OPENCODE_DB = "~/.local/share/opencode/opencode.db"         # opencode (SQLite store)
MIN_HITS = 2          # distinct pack keywords a session must mention to count for that pack
MIN_WEIGHT = 0.08     # share of sessions a pack needs to become a focus pack
MAX_FOCUS = 8
MAX_FILE_BYTES = 40_000_000


def user_texts(node: Any) -> Iterator[str]:
    """Yield the text of every user-authored message found anywhere in a parsed JSON value."""
    if isinstance(node, list):
        for x in node:
            yield from user_texts(x)
    elif isinstance(node, dict):
        if node.get("isMeta") or node.get("isSidechain"):
            return
        if node.get("role") == "user":
            content = node.get("content") if "content" in node else node.get("text") or node.get("parts")
            for text in _flatten(content):
                if text and not text.lstrip().startswith(("<", "This session is being continued")):
                    yield text
            return
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from user_texts(v)


def _flatten(content: Any) -> Iterator[str]:
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                yield part
            elif isinstance(part, dict) and part.get("type") in (None, "text", "input_text") and isinstance(part.get("text"), str):
                yield part["text"]


def session_text(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    chunks: list[str] = []
    if path.suffix == ".jsonl":
        for line in raw.splitlines():
            if '"user"' not in line:
                continue
            try:
                chunks.extend(user_texts(json.loads(line)))
            except ValueError:
                continue
    else:
        try:
            chunks.extend(user_texts(json.loads(raw)))
        except ValueError:
            return ""
    return " ".join(chunks).lower()


def opencode_db_texts(db: str = OPENCODE_DB) -> list[str]:
    """One lower-cased string of user prompts per session in opencode's SQLite store, opened read-only."""
    path = Path(db).expanduser()
    if not path.is_file():
        return []
    by_session: dict[str, list[str]] = {}
    try:
        con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            for sid, data in con.execute("SELECT session_id, data FROM session_message WHERE type = 'user'"):
                text = json.loads(data).get("text")
                if isinstance(text, str):
                    by_session.setdefault(sid, []).append(text)
        finally:
            con.close()
    except (sqlite3.Error, ValueError, AttributeError):
        return []
    return [" ".join(parts).lower() for parts in by_session.values()]


def build(paths: list[Path], texts: list[str] | None = None) -> dict[str, Any]:
    packs = {k: v for k, v in ds.load_registry(profile={})["packs"].items() if v["kw"]}
    counts = dict.fromkeys(packs, 0)
    sessions = 0
    for text in [session_text(p) for p in paths] + (texts or []):
        if not text:
            continue
        sessions += 1
        padded = " " + " ".join(text.split()) + " "
        for name, pack in packs.items():
            if sum(1 for kw in pack["kw"] if ds._kw_in(kw, padded)) >= MIN_HITS:
                counts[name] += 1
    weights = {k: round(c / sessions, 3) for k, c in counts.items() if sessions and c}
    focus = [k for k in sorted(weights, key=lambda k: -weights[k]) if weights[k] >= MIN_WEIGHT][:MAX_FOCUS]
    return {"focus_packs": focus, "pack_weights": weights, "subreddits": ds.subreddits_for(focus + ["general"], {}, 8),
            "sessions_scanned": sessions, "generated": time.strftime("%Y-%m-%d")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--history", action="append", default=[], help="extra glob of chat-history files (repeatable)")
    ap.add_argument("--out", default="", help="profile path (default: DEVDEEP_PROFILE or ~/.config/devdeep/profile.json)")
    ap.add_argument("--dry-run", action="store_true", help="print the profile without writing it")
    args = ap.parse_args()

    files: list[Path] = []
    for pattern in DEFAULT_GLOBS + args.history:
        files.extend(Path(f) for f in glob.glob(os.path.expanduser(pattern), recursive=True))
    files = sorted({f for f in files if f.is_file()})
    db_texts = opencode_db_texts()
    if not files and not db_texts:
        print("No chat history found. Pass --history with a glob of your agent's session files.", file=sys.stderr)
        return 1

    profile = build(files, db_texts)
    out = Path(args.out).expanduser() if args.out else ds.profile_path()
    if out.exists():  # keep hand-written additions
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
            if "extra_sites" in old:
                profile["extra_sites"] = old["extra_sites"]
        except ValueError:
            pass
    print(json.dumps(profile, indent=2))
    if not args.dry_run:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
