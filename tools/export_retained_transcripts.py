import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

SCHEMA = "fitbaus.stem.retained-transcripts/v1"
MAX_BYTES = 32 * 1024 * 1024
MAX_WINDOWS = 1200
MAX_SCOPES = 2048


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def scope_id(scope):
    return hashlib.sha256(canonical(scope)).hexdigest()


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def scopes(db, kind):
    if kind == "live":
        sql = """SELECT source_id,item_id,revision,profile,NULL AS parent_id,
                 NULL AS duration_ms,count(*) AS windows,sum(end_ms-start_ms) AS covered_ms
                 FROM jobs WHERE state='ready' GROUP BY source_id,item_id,revision,profile"""
    else:
        sql = """SELECT b.source_id,b.item_id,b.revision,b.profile,b.id AS parent_id,
                 b.duration_ms,count(*) AS windows,sum(w.end_ms-w.start_ms) AS covered_ms
                 FROM books b JOIN windows w ON w.parent_id=b.id
                 WHERE w.end_ms<=b.cursor_ms GROUP BY b.id"""
    result = []
    for row in db.execute(sql + " LIMIT ?", (MAX_SCOPES + 1,)):
        if len(result) >= MAX_SCOPES:
            raise ValueError("Too many retained scopes")
        scope = {key: row[key] for key in ("source_id", "item_id", "revision", "profile",
                                           "parent_id", "duration_ms")}
        scope["kind"] = kind
        result.append({"scope_id": scope_id(scope), "scope": scope,
                       "windows": row["windows"], "covered_ms": row["covered_ms"]})
    return sorted(result, key=lambda row: row["scope_id"])


def export(db, entry):
    scope = entry["scope"]
    if not 0 < entry["windows"] <= MAX_WINDOWS:
        raise ValueError("Window count exceeds export budget")
    if scope["kind"] == "live":
        sql = """SELECT start_ms,end_ms,result_bytes,result FROM jobs
                 WHERE state='ready' AND source_id=? AND item_id=? AND revision=? AND profile=?
                 ORDER BY start_ms"""
        args = tuple(scope[key] for key in ("source_id", "item_id", "revision", "profile"))
    else:
        sql = """SELECT w.start_ms,w.end_ms,w.result_bytes,w.result FROM windows w
                 JOIN books b ON b.id=w.parent_id WHERE b.id=? AND w.end_ms<=b.cursor_ms
                 ORDER BY w.start_ms"""
        args = (scope["parent_id"],)
    windows = []
    consumed = 0
    for row in db.execute(sql, args):
        if (type(row["result"]) is not str or not 0 < row["result_bytes"] <= 1024 * 1024
                or len(row["result"].encode("utf-8")) != row["result_bytes"]):
            raise ValueError("Invalid retained transcript size")
        consumed += row["result_bytes"]
        if consumed > MAX_BYTES or len(windows) >= MAX_WINDOWS:
            raise ValueError("Retained transcript export exceeds budget")
        value = json.loads(row["result"])
        if (value["coverage"] != {"start_ms": row["start_ms"], "end_ms": row["end_ms"]}
                or value["source_id"] != scope["source_id"] or value["item_id"] != scope["item_id"]
                or value["audio_revision"] != scope["revision"]):
            raise ValueError("Retained transcript identity mismatch")
        windows.append(value)
    if len(windows) != entry["windows"]:
        raise ValueError("Retained scope changed during export")
    pack = {"schema": SCHEMA, "scope": scope, "windows": windows}
    raw = canonical(pack)
    if len(raw) > MAX_BYTES:
        raise ValueError("Export exceeds byte budget")
    return raw


def run(data, selected=None):
    inventory = []
    result = None
    for kind, path in (("live", data / "queue" / "jobs.sqlite3"),
                       ("prepared", data / "background" / "background.sqlite3")):
        if not path.exists():
            continue
        with closing(connect(path)) as db:
            entries = scopes(db, kind)
            if selected is None:
                inventory.extend(entries)
            else:
                for entry in entries:
                    if entry["scope_id"] == selected:
                        if result is not None:
                            raise ValueError("Ambiguous retained scope")
                        result = export(db, entry)
    if selected is None:
        return canonical({"schema": SCHEMA, "scopes": inventory})
    if result is None:
        raise ValueError("Selected retained scope not found")
    return result


def main():
    parser = argparse.ArgumentParser(description="Read-only local administrator transcript export")
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inventory", action="store_true")
    mode.add_argument("--scope")
    args = parser.parse_args()
    if args.scope is not None and not re.fullmatch(r"[0-9a-f]{64}", args.scope):
        parser.error("Use an exact scope ID from inventory")
    try:
        sys.stdout.buffer.write(run(args.data_dir, args.scope) + b"\n")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        parser.exit(1, "Retained transcript export failed; check exact scope, database and size limits.\n")


if __name__ == "__main__":
    main()
