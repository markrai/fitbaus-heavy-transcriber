import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import sys
import subprocess

from abs_auth import authenticate
from heavy import MAX_BOOK_MS, ROOT, SourceError, TranscriberServer, valid_bearer
from transcriber.contract import AudioIdentity

from epub_enrichment import DIGEST, MAX_ARTIFACT_BYTES, canonical

from .notation_artifact import SCHEMA, MAX_CUES, MAX_TRANSCRIPT_BYTES, profile_valid, retained_windows


def link_like(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def read_candidate(root, candidate_id):
    if not isinstance(candidate_id, str) or not DIGEST.fullmatch(candidate_id):
        raise ValueError("Invalid notation candidate ID")
    directory = Path(root) / "notation"
    path = directory / (candidate_id + ".json")
    if any(link_like(part) for part in (path, directory, Path(root))) or not path.is_file():
        raise ValueError("Notation candidate unavailable")
    with path.open("rb") as stream:
        raw = stream.read(MAX_ARTIFACT_BYTES + 1)
    if len(raw) > MAX_ARTIFACT_BYTES or hashlib.sha256(raw).hexdigest() != candidate_id:
        raise ValueError("Notation candidate digest or size mismatch")
    value = json.loads(raw)
    if (canonical(value) != raw or value["schema"] != SCHEMA
            or any(value[key] is not False for key in ("edition_verified", "render_qualified", "playback_qualified"))):
        raise ValueError("Unsupported notation candidate")
    return raw, value


def verify_retained(root, value):
    identity = value["identity"]
    source = AudioIdentity(identity["source_id"], identity["item_id"], identity["audio_revision"])
    profile, duration = identity["profile"], identity["duration_ms"]
    if not profile_valid(profile) or type(duration) is not int or not 0 < duration <= MAX_BOOK_MS:
        raise ValueError("Invalid retained notation identity")
    digest = hashlib.sha256()
    windows = []
    total = cues = 0
    for window in retained_windows(root, source, profile, duration):
        raw = canonical(window.to_json())
        total += len(raw) + 1
        cues += len(window.cues)
        if total > MAX_TRANSCRIPT_BYTES or cues > MAX_CUES:
            raise ValueError("Retained notation transcript exceeds limit")
        digest.update(raw + b"\n")
        windows.append({"start_ms": window.start_ms, "end_ms": window.end_ms,
                        "sha256": hashlib.sha256(raw).hexdigest(), "cue_count": len(window.cues)})
    if windows != value["source_windows"] or digest.hexdigest() != identity["transcript_sha256"]:
        raise ValueError("Notation candidate no longer matches retained checkpoints")


def publish(root, candidate_id, server, token):
    if not valid_bearer(token):
        raise ValueError("Invalid Audiobookshelf access token")
    raw, value = read_candidate(root, candidate_id)
    verify_retained(root, value)
    if value["policy"]["renderer"]["worker_sha256"] == "09e1d15b6b528a5c1163c40b77e55decf4275596bfa0a59d3c05124489c03c80":
        raise ValueError("Obsolete notation renderer; regenerate candidate")
    image_formulas = {}
    for row in value["annotations"]:
        if image_formulas.setdefault(row["png_sha256"], row["latex"]) != row["latex"]:
            raise ValueError("Ambiguous notation image identity; regenerate candidate")
    count = value["summary"]["candidate_count"]
    if type(count) is not int or not 0 <= count <= 2048 or count != len(value["annotations"]):
        raise ValueError("Invalid notation annotation count")
    return server.stage_notation(token, candidate_id, raw, value["identity"], count)


def read_token():
    token = sys.stdin.readline(8194).rstrip("\r\n")
    if not valid_bearer(token):
        raise ValueError("Invalid Audiobookshelf access token")
    return token


def publish_authenticated(root, candidate_id, server, address):
    _, value = read_candidate(root, candidate_id)
    identity = value["identity"]
    config = server.configuration()
    if identity["source_id"] != config["source_id"] or identity["profile"] != config["profile"]:
        raise ValueError("Candidate does not match configured source or profile")
    if not sys.stdin.isatty():
        raise ValueError("Use --token-stdin for noninteractive credentials")
    if address.startswith("http://"):
        print("Audiobookshelf credentials travel over unencrypted HTTP; use only a trusted LAN.")
        if input("Continue? [y/N]: ").strip().lower() != "y":
            raise ValueError("Audiobookshelf login cancelled")
    library = authenticate(address, config["source_id"])

    def transfer(token):
        current = library.source.manifest(identity["item_id"], token)
        expected = AudioIdentity(identity["source_id"], identity["item_id"], identity["audio_revision"])
        if current.identity != expected or current.duration_ms != identity["duration_ms"]:
            raise ValueError("Audio revision changed; prepare a new notation candidate")
        return publish(root, candidate_id, server, token)

    return library.authorized(transfer)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Stage an existing notation candidate on the authenticated server")
    parser.add_argument("candidate_id")
    parser.add_argument("--work-dir", type=Path, default=ROOT / "work")
    parser.add_argument("--ssh-host", default=os.environ.get("FITBAUS_SSH_HOST"))
    parser.add_argument("--remote-dir", default=os.environ.get("FITBAUS_REMOTE_DIR"))
    parser.add_argument("--abs-url", default=os.environ.get("FITBAUS_ABS_URL"),
                        help="Audiobookshelf base URL (or FITBAUS_ABS_URL)")
    parser.add_argument("--token-stdin", action="store_true")
    args = parser.parse_args(argv)
    if not args.ssh_host or not args.remote_dir:
        parser.error("Configure --ssh-host and --remote-dir or the FITBAUS environment variables")
    if not args.token_stdin and not args.abs_url:
        parser.error("Configure --abs-url or FITBAUS_ABS_URL, or use --token-stdin")
    try:
        server = TranscriberServer(args.ssh_host, args.remote_dir)
        if args.token_stdin:
            result = publish(args.work_dir, args.candidate_id, server, read_token())
        else:
            result = publish_authenticated(args.work_dir, args.candidate_id, server, args.abs_url)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, RecursionError,
            EOFError, KeyboardInterrupt, getpass.GetPassWarning, SourceError, subprocess.TimeoutExpired):
        print("Notation staging failed: check candidate, retained checkpoints, source access, SSH and server version",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
