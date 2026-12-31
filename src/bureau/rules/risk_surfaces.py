"""Deterministic risk-surface classifier for changed paths and unified diffs (S1..S5).

Also the pure per-commit scan: project risk tags parsed from a `json risk_tags` fence in
`project-context.md`, matched against a commit's changed paths beside the S1..S5 classifier.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase

from markdown_it import MarkdownIt

from bureau.exceptions import InvalidRequestError
from bureau.models import SurfaceCode

_S1_PATH_RE = re.compile(
    r"(^|/)(migrations?|schema|alembic|prisma|db)(/|\.|$)", re.IGNORECASE | re.MULTILINE
)
_S1_DIFF_RE = re.compile(
    r"^\+.*\b(alter\s+table|drop\s+table|create\s+table|delete\s+from|truncate\s+table)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S2_PATH_RE = re.compile(
    r"(^|/)(billing|payments?|stripe|invoices?|ledger|wallet|orders?)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S2_DIFF_RE = re.compile(
    r"^\+.*\b(stripe|payment_intent|charge|refund|invoice|decimal\.Decimal)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S3_PATH_RE = re.compile(
    r"(^|/)(auth|oauth|jwt|permissions?|rbac|acl|session|security|crypto)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S3_DIFF_RE = re.compile(
    r"^\+.*\b(jwt\.decode|verify_signature|row_level_security|authorization|bearer)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S4_PATH_RE = re.compile(
    r"(^|/)(\.github/workflows|deploy|terraform|pulumi|docker|systemd|webhook)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S4_DIFF_RE = re.compile(
    r"^\+.*\b(gh\s+pr\s+merge|kubectl\s+apply|terraform\s+apply|send_email)\b",
    re.IGNORECASE | re.MULTILINE,
)

_S5_PATH_RE = re.compile(
    r"(^|/)(worker|queue|leases?|locks?|concurrency|scheduler)(/|\.|$)",
    re.IGNORECASE | re.MULTILINE,
)
_S5_DIFF_RE = re.compile(
    r"^\+.*\b(skip\s+locked|pg_advisory_lock|asyncio\.Lock|threading\.Lock|Semaphore)\b",
    re.IGNORECASE | re.MULTILINE,
)


def classify_risk_surfaces(
    changed_paths: Sequence[str],
    diff_text: str = "",
) -> tuple[SurfaceCode, ...]:
    """Classify touched risk surfaces S1..S5 deterministically from paths + added diff lines."""
    surfaces: set[SurfaceCode] = set()
    joined_paths = "\n".join(changed_paths)

    if _S1_PATH_RE.search(joined_paths) or _S1_DIFF_RE.search(diff_text):
        surfaces.add("S1")
    if _S2_PATH_RE.search(joined_paths) or _S2_DIFF_RE.search(diff_text):
        surfaces.add("S2")
    if _S3_PATH_RE.search(joined_paths) or _S3_DIFF_RE.search(diff_text):
        surfaces.add("S3")
    if _S4_PATH_RE.search(joined_paths) or _S4_DIFF_RE.search(diff_text):
        surfaces.add("S4")
    if _S5_PATH_RE.search(joined_paths) or _S5_DIFF_RE.search(diff_text):
        surfaces.add("S5")

    return tuple(sorted(surfaces))


RISK_TAGS_PATH = "project-context.md"
RISK_TAGS_INFO = "json risk_tags"
MAX_RISK_TAGS_BYTES = 262_144
MAX_RISK_TAGS = 64
MAX_TAG_PATHS = 64
RISK_TAG_LEVEL = "review"

_TAG_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
_COMMIT_SHA_RE = re.compile(r"[0-9a-f]{40}")
_TAG_KEYS = frozenset({"id", "level", "paths"})
# A fence whose info string mentions risk tags in any spelling but is not exactly
# RISK_TAGS_INFO is a typo of the block, refused rather than read as "no block".
_NEAR_MISS_INFO_RE = re.compile(r"risk[\s_-]*tags?", re.IGNORECASE)
_PARSER = MarkdownIt("commonmark")


@dataclass(frozen=True)
class RiskTag:
    id: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class CommitRisk:
    commit_sha: str
    surfaces: tuple[SurfaceCode, ...]
    risk_tags: tuple[str, ...]

    @property
    def flagged(self) -> bool:
        return bool(self.surfaces or self.risk_tags)


def _refuse(reason: str) -> InvalidRequestError:
    # Fixed text only: the block is repository content, never echoed back.
    return InvalidRequestError(f"invalid risk_tags block: {reason}")


def _parse_tag(raw: object) -> RiskTag:
    if not isinstance(raw, dict) or set(raw) != _TAG_KEYS:
        raise _refuse("each tag must be an object with exactly id, level and paths")
    tag_id = raw["id"]
    if not isinstance(tag_id, str) or _TAG_ID_RE.fullmatch(tag_id) is None:
        raise _refuse("tag id must match ^[a-z0-9][a-z0-9_-]{0,62}$")
    if raw["level"] != RISK_TAG_LEVEL:
        raise _refuse('tag level must be "review"')
    paths = raw["paths"]
    if not isinstance(paths, list) or not paths:
        raise _refuse("tag paths must be a non-empty list")
    if len(paths) > MAX_TAG_PATHS:
        raise _refuse(f"a tag may list at most {MAX_TAG_PATHS} paths")
    if not all(isinstance(path, str) and path for path in paths):
        raise _refuse("every tag path must be a non-empty string")
    if any(path.startswith("./") for path in paths):
        raise _refuse('a tag path must not start with "./"')
    if any("[" in path or "]" in path for path in paths):
        raise _refuse("a tag path must not contain [ or ]")
    return RiskTag(id=tag_id, paths=tuple(paths))


class _DuplicateKeyError(Exception):
    pass


def _refuse_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj: dict[str, object] = {}
    for key, value in pairs:
        if key in obj:
            raise _DuplicateKeyError
        obj[key] = value
    return obj


def parse_risk_tags(text: str) -> tuple[RiskTag, ...]:
    """Tags of the single `json risk_tags` fence in `text`, in file order; `()` when none.

    Every malformed input raises `InvalidRequestError`: a malformed block refuses the run rather
    than silently dropping tags. That includes a duplicate JSON key at any level and a fence
    whose info string names risk tags without being exactly `json risk_tags`."""
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise _refuse("text is not valid UTF-8") from exc
    if size > MAX_RISK_TAGS_BYTES:
        raise _refuse(f"text is over {MAX_RISK_TAGS_BYTES} bytes")
    fences = []
    for tok in _PARSER.parse(text):
        if tok.type != "fence":
            continue
        info = tok.info.strip()
        if info == RISK_TAGS_INFO:
            fences.append(tok)
        elif _NEAR_MISS_INFO_RE.search(info):
            raise _refuse('fence info string must be exactly "json risk_tags"')
    if not fences:
        return ()
    if len(fences) > 1:
        raise _refuse("more than one block")
    try:
        doc = json.loads(fences[0].content, object_pairs_hook=_refuse_duplicate_keys)
    except _DuplicateKeyError as exc:
        raise _refuse("duplicate JSON key") from exc
    except (ValueError, RecursionError) as exc:
        raise _refuse("block is not valid JSON") from exc
    if not isinstance(doc, dict) or set(doc) != {"tags"} or not isinstance(doc["tags"], list):
        raise _refuse('block must be an object with exactly one key, "tags", holding a list')
    raw_tags: list[object] = doc["tags"]
    if len(raw_tags) > MAX_RISK_TAGS:
        raise _refuse(f"at most {MAX_RISK_TAGS} tags")
    tags = tuple(_parse_tag(raw) for raw in raw_tags)
    if len({tag.id for tag in tags}) != len(tags):
        raise _refuse("duplicate tag id")
    return tags


def match_risk_tags(changed_paths: Sequence[str], tags: Sequence[RiskTag]) -> tuple[str, ...]:
    """Sorted ids of the tags with a glob matching any changed path (`fnmatchcase`, so `*`
    also crosses `/`). Changed paths are repo-relative with no `./` prefix, and `[...]` would be a
    character class, so `parse_risk_tags` refuses any tag path that starts with `./` or holds
    `[` or `]` (a Next.js `web/app/[id]/**` cannot be written as a tag)."""
    return tuple(
        sorted(
            {
                tag.id
                for tag in tags
                if any(fnmatchcase(path, glob) for path in changed_paths for glob in tag.paths)
            }
        )
    )


def scan_commit(
    commit_sha: str,
    changed_paths: Sequence[str],
    diff_text: str,
    tags: Sequence[RiskTag],
) -> CommitRisk:
    """One commit's S1..S5 codes and matching project tags. `changed_paths` is the
    `--no-renames` name list, so a rename carries both its old and new path."""
    if _COMMIT_SHA_RE.fullmatch(commit_sha) is None:
        raise InvalidRequestError("commit SHA must be 40 lowercase hex characters")
    return CommitRisk(
        commit_sha=commit_sha,
        surfaces=classify_risk_surfaces(changed_paths, diff_text),
        risk_tags=match_risk_tags(changed_paths, tags),
    )
