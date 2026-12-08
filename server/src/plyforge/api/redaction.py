"""Shared display rules for values redacted in Public view responses."""

import re
import uuid


def short_commit_ref(ref: str, sha: str) -> str:
    """Shorten a Revision entered as a commit hash, keeping named refs as entered."""
    branch = re.split(r"[~^:]|@\{", ref, maxsplit=1)[0]
    short = sha[:8]
    if not branch or (len(branch) > len(short) and re.fullmatch(r"[a-fA-F0-9]+", branch)):
        return short
    return branch


def public_worker_name(owner: str, worker_id: uuid.UUID) -> str:
    return f"{owner} · {str(worker_id)[:8]}"
