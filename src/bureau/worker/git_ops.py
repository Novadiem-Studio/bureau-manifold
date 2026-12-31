"""Isolated Git mirror, worktree, diff, backup-ref, and gate command helpers (FR-7, FR-8)."""

from __future__ import annotations

import hashlib
import locale
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from bureau.exceptions import BureauError, InvalidRequestError

DEFAULT_GATE_TIMEOUT_SECONDS = 300.0


class GitOperationError(BureauError):
    code = "git_error"


@dataclass(frozen=True)
class PreparedWorktree:
    worktree_path: Path
    branch: str
    base_sha: str
    head_sha: str


@dataclass(frozen=True)
class DiffSnapshot:
    base_sha: str
    head_sha: str
    diff_text: str
    diff_sha: str
    changed_paths: tuple[str, ...]


@dataclass(frozen=True)
class GateCommandResult:
    exit_code: int
    duration_ms: int
    log_text: str


SAFE_GATE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "USER", "LOGNAME")


def _scrubbed_gate_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build minimal gate environment so worker DB/API credentials never enter repo tests."""
    env = {k: os.environ[k] for k in SAFE_GATE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra_env:
        env.update(extra_env)
    return env


def _kill_pg(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return


def _text_mode_decode(data: bytes, *, errors: str = "strict") -> str:
    """Decode the way `subprocess.run(..., text=True)` does: default text encoding, then
    universal newlines (`\\r\\n` and a lone `\\r` both become `\\n`). Resolved per call."""
    encoding = "utf-8" if sys.flags.utf8_mode else locale.getencoding()
    return data.decode(encoding, errors).replace("\r\n", "\n").replace("\r", "\n")


# The raw diff reads (`_raw_diff_bytes`) behind the S1..S5 scan and the staged reviewer patches.
# Flags first, since a flag beats every config file: every line as text whatever
# `.gitattributes` or config says (`-diff`, `binary`, a textconv or external driver), no rename
# detection, no colour, every submodule change listed (`diff.ignoreSubmodules` or a committed
# `.gitmodules` `ignore = all` would drop a gitlink path from the names), full object names on
# every `index` line (`--binary` alone abbreviates a text file's to `core.abbrev` and spells out
# one a `binary` attribute marks, so either would change `diff_sha`), and git's default
# prefixes, context, hunk joining, algorithm and file order.
_RAW_DIFF_FLAGS = (
    "--text",
    "--full-index",
    "--no-textconv",
    "--no-ext-diff",
    "--no-renames",
    "--no-color",
    "--ignore-submodules=none",
    "--submodule=short",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--no-relative",
    "-U3",
    "--inter-hunk-context=0",
    "--diff-algorithm=myers",
    "--indent-heuristic",
    f"-O{os.devnull}",
)
# Command-line config, which outranks repo, worktree and included config, for the keys that
# shape the output and have no flag (and the colour keys again, behind `--no-color`).
_RAW_DIFF_CONFIG = (
    "color.ui=never",
    "color.diff=never",
    "diff.noprefix=false",
    "diff.mnemonicPrefix=false",
    "diff.relative=false",
    "diff.suppressBlankEmpty=false",
    "core.quotePath=true",
)
# Inherited environment that would feed config or diff options into the read.
_CONFIG_ENV_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
_CONFIG_ENV_KEYS = ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_DIFF_OPTS")
# Command-line config on every isolated read: commit parents come from the commit objects, not
# from `objects/info/commit-graph`, a cache file a coder can write (shared through the mirror
# like `refs/replace/*`) that `rev-list` and `<sha>^1` would otherwise trust for parent edges.
# `GIT_GRAFT_FILE` at the null device makes git (2.50) print a grafts-deprecation hint on stderr,
# which would lead every failure's error text; the advice key turns it off.
_ISOLATED_CONFIG = ("core.commitGraph=false", "advice.graftFileDeprecated=false")


def _isolated_env() -> dict[str, str]:
    """The process environment with no system or global config file, no config or diff options
    passed through the environment, and replace objects off.

    `refs/replace/*` is written from a linked worktree as easily as config and shared the same
    way, through the bare mirror: `git replace <risky blob> <benign blob>` would make every read
    of the risky blob return the benign one, and a replaced commit would rewrite the history
    `rev-list` walks and the parent `<sha>^1` names. `info/grafts` rewrites parents the same
    way (git still honours it), so `GIT_GRAFT_FILE` points at the null device. A `shallow` file
    is not overridden here: `list_commits` refuses a shallow repository, and a cut commit's
    `^1` fails on its own.

    With no global or system file, a host `safe.directory` entry is ignored too, so a mirror or
    worktree owned by another user makes these reads fail ("dubious ownership") rather than
    trust it. That fails closed on purpose: the worker creates and owns its mirrors and
    worktrees, so the ownership check never trips in normal use.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in _CONFIG_ENV_KEYS and not k.startswith(_CONFIG_ENV_PREFIXES)
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_GRAFT_FILE"] = os.devnull
    return env


def _isolated_git_bytes(args: list[str], *, cwd: Path) -> bytes:
    """`_git_bytes` under `_isolated_env`: for every read that feeds the risk scan, phase
    coverage, the context file or a stored review patch (commit lists, SHA resolution, blobs)."""
    return _git_bytes(args, cwd=cwd, config=_ISOLATED_CONFIG, env=_isolated_env())


def _isolated_git(args: list[str], *, cwd: Path) -> str:
    """`_isolated_git_bytes` decoded as `_git` decodes."""
    return _text_mode_decode(_isolated_git_bytes(args, cwd=cwd))


def _raw_diff_bytes(args: list[str], *, cwd: Path) -> bytes:
    """`git diff <args>` with every added or removed line and every changed path read the same
    way whatever the repo, the host or the coder configured.

    Invariant: these reads ignore system and global config (`GIT_CONFIG_NOSYSTEM`,
    `GIT_CONFIG_GLOBAL` at the null device) and replace objects (`_isolated_env`), and override
    repo config (a coder can write it from a linked worktree, it is shared through the bare
    mirror, and no diff or clean-tree check shows it) and the diff-shaping attributes (`-diff`,
    `binary`, a textconv or external driver, from `.gitattributes`, `core.attributesFile` or
    `info/attributes`) with `_RAW_DIFF_FLAGS` and `_RAW_DIFF_CONFIG`. No added or removed line
    and no changed path can be hidden or reshaped by any of them, and the file headers
    (`diff --git`, `index`, `---`/`+++`) do not move either.

    `diff_sha` is not proven stable under every config: the free text after a hunk's
    `@@ ... @@` still follows a repo's `diff.<driver>.xfuncname` (or `diff.default.xfuncname`)
    and so changes the patch text and its hash. No rule reads that text, and the `+` lines and
    paths the scan reads do not change. The keys and attributes the tests pin to the same
    `diff_sha` are the rows of `test_repo_config_cannot_reshape_a_raw_diff_read`.
    `--text` prints a real binary file's bytes as lines, which over-flags a binary on purpose:
    it fails safe.
    """
    return _git_bytes(
        ["diff", *_RAW_DIFF_FLAGS, *args],
        cwd=cwd,
        config=(*_ISOLATED_CONFIG, *_RAW_DIFF_CONFIG),
        env=_isolated_env(),
    )


def _storable_patch_text(data: bytes) -> str:
    """A raw patch as text that is staged for a reviewer and saved as an artifact: UTF-8 with
    `errors="replace"`, no newline translation, and NUL as U+FFFD. `--text` prints a real
    binary file's bytes as lines, and Postgres text cannot store NUL; the staged patch and the
    saved artifact must be the same text."""
    return data.decode("utf-8", errors="replace").replace("\0", "\ufffd")


def _git_bytes(
    args: list[str],
    *,
    cwd: Path | None = None,
    timeout_seconds: float = 120.0,
    config: tuple[str, ...] = (),
    env: dict[str, str] | None = None,
) -> bytes:
    """Run git and return raw stdout: no locale decoding and no newline translation.

    The failure detail is decoded with `errors="replace"`, so a failing command always raises
    `GitOperationError`, never `UnicodeDecodeError`. `config` entries go in as `-c` before
    `args`, and the error label names `args` only; `env` replaces the default environment
    (the process environment with prompts off).
    """
    if env is None:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    pins = [part for entry in config for part in ("-c", entry)]
    try:
        proc = subprocess.run(
            ["git", *pins, *args],
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitOperationError(f"git {' '.join(args[:3])} timed out") from exc
    if proc.returncode != 0:
        detail = _text_mode_decode(proc.stderr or proc.stdout, errors="replace").strip()
        raise GitOperationError(f"git {' '.join(args[:3])} failed: {detail}")
    return proc.stdout


def _git(args: list[str], *, cwd: Path | None = None, timeout_seconds: float = 120.0) -> str:
    """`_git_bytes` decoded as text mode would: strict, so undecodable stdout still raises."""
    out = _git_bytes(args, cwd=cwd, timeout_seconds=timeout_seconds)
    return _text_mode_decode(out)


class GitWorktreeManager:
    """Manages bare mirrors under `mirrors_root` and isolated per-run worktrees."""

    def __init__(
        self,
        *,
        mirrors_root: Path,
        worktrees_root: Path,
        repo_url_resolver: dict[str, str] | None = None,
    ) -> None:
        self._mirrors_root = mirrors_root
        self._worktrees_root = worktrees_root
        self._repo_url_resolver = repo_url_resolver or {}
        self._mirrors_root.mkdir(parents=True, exist_ok=True)
        self._worktrees_root.mkdir(parents=True, exist_ok=True)

    def resolve_remote_url(self, github_repo: str) -> str:
        if github_repo in self._repo_url_resolver:
            return self._repo_url_resolver[github_repo]
        return f"https://github.com/{github_repo}.git"

    def ensure_mirror(self, github_repo: str) -> Path:
        """Maintain a bare cache repo mapping remote branches to `refs/remotes/origin/*`.

        Using `--bare` with `refs/remotes/origin/*` rather than `--mirror` (`+refs/*:refs/*`)
        ensures `git fetch --prune origin` never tries to overwrite local `refs/heads/feat/*`
        branches checked out in sibling worktrees.
        """
        safe_name = github_repo.replace("/", "__") + ".git"
        mirror_path = self._mirrors_root / safe_name
        remote_url = self.resolve_remote_url(github_repo)
        if not mirror_path.exists():
            _git(["clone", "--bare", remote_url, str(mirror_path)])
            _git(
                ["config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"],
                cwd=mirror_path,
            )
        else:
            _git(["remote", "set-url", "origin", remote_url], cwd=mirror_path)
            _git(
                ["config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"],
                cwd=mirror_path,
            )
        _git(["fetch", "--prune", "origin"], cwd=mirror_path)
        return mirror_path

    def create_worktree(
        self,
        *,
        github_repo: str,
        base_branch: str,
        run_slug: str,
        issue_number: int,
    ) -> PreparedWorktree:
        mirror_path = self.ensure_mirror(github_repo)
        branch = f"feat/{issue_number}-{run_slug}"
        worktree_path = self._worktrees_root / run_slug
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
            _git(["worktree", "prune"], cwd=mirror_path)

        base_sha = _git(
            ["rev-parse", f"refs/remotes/origin/{base_branch}"], cwd=mirror_path
        ).strip()
        _git(["worktree", "add", "-B", branch, str(worktree_path), base_sha], cwd=mirror_path)
        _git(["config", "user.name", "Bureau Worker"], cwd=worktree_path)
        _git(["config", "user.email", "worker@bureau.invalid"], cwd=worktree_path)

        # Empty starting commit with [skip ci] so opening the draft PR does not burn CI minutes
        _git(
            ["commit", "--allow-empty", "-m", f"chore(run): start {run_slug} [skip ci]"],
            cwd=worktree_path,
        )
        head_sha = self.read_head_sha(worktree_path)
        return PreparedWorktree(
            worktree_path=worktree_path,
            branch=branch,
            base_sha=base_sha,
            head_sha=head_sha,
        )

    def create_readonly_checkout(
        self,
        *,
        github_repo: str,
        base_branch: str,
        run_slug: str,
    ) -> tuple[Path, str]:
        """Check out `base_branch` detached for planning producers: no branch, commit or push.

        `remove_worktree` cleans it up like any other worktree.
        """
        mirror_path = self.ensure_mirror(github_repo)
        worktree_path = self._worktrees_root / run_slug
        if worktree_path.exists():
            shutil.rmtree(worktree_path)
        # Unconditional: a registered worktree whose directory is already gone blocks `add`.
        _git(["worktree", "prune"], cwd=mirror_path)

        base_sha = _git(
            ["rev-parse", f"refs/remotes/origin/{base_branch}"], cwd=mirror_path
        ).strip()
        _git(["worktree", "add", "--detach", str(worktree_path), base_sha], cwd=mirror_path)
        return worktree_path, base_sha

    def read_head_sha(self, worktree_path: Path) -> str:
        return _git(["rev-parse", "HEAD"], cwd=worktree_path).strip()

    def is_worktree_clean(self, worktree_path: Path) -> bool:
        out = _git(["status", "--porcelain"], cwd=worktree_path)
        return out.strip() == ""

    def has_tracked_modifications(self, worktree_path: Path) -> bool:
        out = _git(["status", "--porcelain", "--untracked-files=no"], cwd=worktree_path)
        return out.strip() != ""

    def capture_diff(self, worktree_path: Path, *, base_sha: str) -> DiffSnapshot:
        head_sha = self.read_head_sha(worktree_path)
        diff_text = _git(["diff", "--binary", f"{base_sha}..{head_sha}"], cwd=worktree_path)
        names_raw = _git(["diff", "--name-only", f"{base_sha}..{head_sha}"], cwd=worktree_path)
        changed_paths = tuple(line for line in names_raw.splitlines() if line.strip())
        diff_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
        return DiffSnapshot(
            base_sha=base_sha,
            head_sha=head_sha,
            diff_text=diff_text,
            diff_sha=diff_sha,
            changed_paths=changed_paths,
        )

    def list_commits(self, worktree: Path, *, base_sha: str, head_sha: str) -> tuple[str, ...]:
        """Commits in `(base_sha, head_sha]`, oldest first: every parent before its children,
        whatever the commit dates say (`--topo-order`; the default walk follows dates).

        Refuses a shallow repository: a `shallow` file (written from a worktree, or left by a
        shallow fetch) makes the walk stop at the commits it names without an error, so the
        list would silently drop every commit beneath them."""
        shallow = _isolated_git(["rev-parse", "--is-shallow-repository"], cwd=worktree).strip()
        if shallow != "false":
            raise GitOperationError(f"git rev-list refused: shallow repository ({shallow})")
        out = _isolated_git(
            ["rev-list", "--topo-order", "--reverse", f"{base_sha}..{head_sha}"], cwd=worktree
        )
        return tuple(line.strip() for line in out.splitlines() if line.strip())

    def list_commit_parents(
        self, worktree: Path, *, base_sha: str, head_sha: str
    ) -> tuple[tuple[str, tuple[str, ...]], ...]:
        """`list_commits` with each commit's parents as its commit object names them (the
        isolated reader: no replace refs, grafts or commit-graph). Same order and the same
        shallow refusal; a root commit lists no parents."""
        shallow = _isolated_git(["rev-parse", "--is-shallow-repository"], cwd=worktree).strip()
        if shallow != "false":
            raise GitOperationError(f"git rev-list refused: shallow repository ({shallow})")
        out = _isolated_git(
            ["rev-list", "--topo-order", "--reverse", "--parents", f"{base_sha}..{head_sha}"],
            cwd=worktree,
        )
        listed: list[tuple[str, tuple[str, ...]]] = []
        for line in out.splitlines():
            fields = line.split()
            if fields:
                listed.append((fields[0], tuple(fields[1:])))
        return tuple(listed)

    def capture_commit_parent_diffs(
        self, worktree: Path, commit_sha: str
    ) -> tuple[DiffSnapshot, ...]:
        """The commit's diff against each of its parents, in parent order, each read as
        `capture_commit_diff` reads the first. A merge's first-parent diff alone hides what it
        brings in from another parent (with a first parent from old base history it is empty
        while the tree re-adds code base removed), so the scan reads every side. A root commit
        raises `GitOperationError`: it has no parent to diff against."""
        head_sha = _isolated_git(
            ["rev-parse", "--verify", f"{commit_sha}^{{commit}}"], cwd=worktree
        ).strip()
        fields = _isolated_git(["rev-list", "--parents", "-n", "1", head_sha], cwd=worktree).split()
        if len(fields) < 2 or fields[0] != head_sha:
            raise GitOperationError("git rev-list failed: commit has no parent to diff against")
        return tuple(self._commit_diff_against(worktree, parent, head_sha) for parent in fields[1:])

    def capture_commit_diff(self, worktree: Path, commit_sha: str) -> DiffSnapshot:
        """One commit's own diff against its first parent (a merge commit included).

        `--no-renames` on both calls, whatever the local git config says, so a rename lists both
        the old and the new path and each side is scanned.

        The patch and the names are read as bytes and decoded as UTF-8 with `errors="replace"`,
        with no newline translation. A commit holding non-UTF-8 text is still scanned rather than
        refused, and the decode can never unflag it: the S1..S5 keywords are ASCII, ASCII bytes
        always decode as themselves, and U+FFFD is not a word character, so no `\b` match is
        lost. Text mode would also turn a lone CR inside an added line into a new line without
        its leading `+`, hiding whatever follows from the diff rules. `replace` (not
        `surrogateescape`) keeps `diff_text` encodable, so `diff_sha` and later writes work.

        Both calls go through `_raw_diff_bytes`, which ignores diff attributes (git reads them
        from the checked-out tree) and every config file: a coder-committed `*.py -diff` (or a
        textconv or external diff driver), or a repo `color.diff=always` that puts an escape
        before every `+`, would otherwise hide every added line of an earlier commit from the
        S1..S5 content rules.
        """
        head_sha = _isolated_git(
            ["rev-parse", "--verify", f"{commit_sha}^{{commit}}"], cwd=worktree
        ).strip()
        base_sha = _isolated_git(["rev-parse", "--verify", f"{head_sha}^1"], cwd=worktree).strip()
        return self._commit_diff_against(worktree, base_sha, head_sha)

    def _commit_diff_against(self, worktree: Path, base_sha: str, head_sha: str) -> DiffSnapshot:
        """`base_sha..head_sha` (both resolved commit names) as `capture_commit_diff` reads it."""
        diff_text = _raw_diff_bytes(["--binary", base_sha, head_sha], cwd=worktree).decode(
            "utf-8", errors="replace"
        )
        # NUL-separated, so a path with unusual characters is not returned quoted.
        names_raw = _raw_diff_bytes(["--name-only", "-z", base_sha, head_sha], cwd=worktree)
        changed_paths = tuple(
            p.decode("utf-8", errors="replace") for p in names_raw.split(b"\0") if p
        )
        diff_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
        return DiffSnapshot(
            base_sha=base_sha,
            head_sha=head_sha,
            diff_text=diff_text,
            diff_sha=diff_sha,
            changed_paths=changed_paths,
        )

    def capture_range_diff(self, worktree: Path, *, base_sha: str, head_sha: str) -> DiffSnapshot:
        """The diff `base_sha..head_sha`, read the way `capture_commit_diff` reads one commit:
        `_raw_diff_bytes`, bytes decoded as UTF-8 with `errors="replace"`, no newline
        translation, NUL-separated names.

        This is the patch a cold reviewer reads, so a coder-committed `*.py -diff` (or a
        textconv or external diff driver) must not turn added lines into a base85 binary patch
        the reviewer cannot read. `--text` prints a real binary file's bytes as lines too, so a
        NUL becomes U+FFFD: Postgres text cannot store NUL, and the staged patch and the saved
        artifact must be the same text.
        """
        resolved: list[str] = []
        for sha in (base_sha, head_sha):
            out = _isolated_git(["rev-parse", "--verify", f"{sha}^{{commit}}"], cwd=worktree)
            resolved.append(out.strip())
        base, head = resolved
        diff_text = _storable_patch_text(_raw_diff_bytes(["--binary", base, head], cwd=worktree))
        names_raw = _raw_diff_bytes(["--name-only", "-z", base, head], cwd=worktree)
        changed_paths = tuple(
            p.decode("utf-8", errors="replace") for p in names_raw.split(b"\0") if p
        )
        diff_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
        return DiffSnapshot(
            base_sha=base,
            head_sha=head,
            diff_text=diff_text,
            diff_sha=diff_sha,
            changed_paths=changed_paths,
        )

    def read_file_at(self, repo_path: Path, *, sha: str, path: str, max_bytes: int) -> str | None:
        """The text of `path` at commit `sha` in a worktree or a bare mirror.

        `None` only when the commit has no such path; an unknown commit raises
        `GitOperationError`, so a bad SHA never reads as "file absent". Over `max_bytes`, or
        not UTF-8, raises `InvalidRequestError` with fixed text. The blob is read as bytes and
        decoded strictly as UTF-8 whatever the locale, with no newline translation.
        """
        commit = _isolated_git(
            ["rev-parse", "--verify", f"{sha}^{{commit}}"], cwd=repo_path
        ).strip()
        # Bytes, compared exactly: text mode would turn a CR in a name into a newline.
        listing = _isolated_git_bytes(
            ["--literal-pathspecs", "ls-tree", "-z", "--full-tree", commit, "--", path],
            cwd=repo_path,
        )
        wanted = path.encode("utf-8")
        entry: tuple[str, str] | None = None
        for record in listing.split(b"\0"):
            meta, sep, name = record.partition(b"\t")
            if sep and name == wanted:
                _mode, obj_type, obj_id = meta.decode("ascii").split(" ", 2)
                entry = (obj_type, obj_id)
        if entry is None:
            return None
        obj_type, obj_id = entry
        if obj_type != "blob":
            raise InvalidRequestError("path is not a file at that commit")
        size = int(_isolated_git(["cat-file", "-s", obj_id], cwd=repo_path).strip())
        if size > max_bytes:
            raise InvalidRequestError("file is larger than the read limit")
        blob = _isolated_git_bytes(["cat-file", "blob", obj_id], cwd=repo_path)
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InvalidRequestError("file is not valid UTF-8") from exc

    def read_base_tip_file(
        self, *, github_repo: str, base_branch: str, path: str, max_bytes: int
    ) -> tuple[str, str | None]:
        """Fetch the mirror, then read `path` at the base branch's origin tip: `(tip_sha, text)`.

        Reads only the bare mirror (no worktree, no write) and only the fully qualified
        `refs/remotes/origin/<base_branch>`: the clone-time `refs/heads/*` copies in the mirror
        are never updated by later fetches, so a bare branch name could resolve a stale tip.
        """
        mirror_path = self.ensure_mirror(github_repo)
        tip_sha = _isolated_git(
            ["rev-parse", "--verify", f"refs/remotes/origin/{base_branch}^{{commit}}"],
            cwd=mirror_path,
        ).strip()
        return tip_sha, self.read_file_at(mirror_path, sha=tip_sha, path=path, max_bytes=max_bytes)

    def capture_target_diff(
        self,
        *,
        github_repo: str,
        base_branch: str,
        target_branch: str | None,
        target_pr_number: int | None,
    ) -> DiffSnapshot:
        """A `code-review` target's diff from its merge base with the base branch, in the mirror.

        No worktree and no `refs/heads/*` write. Every ref is fully qualified: the clone-time
        `refs/heads/*` copies are never updated by later fetches, so a bare name could resolve
        a stale tip. A PR head is fetched to `refs/bureau/pr/<n>`, outside the
        `refs/remotes/origin/*` prefix that `ensure_mirror`'s `--prune` empties of unknown refs.
        `base_sha` is the merge base, `head_sha` the target tip. An empty diff is returned as
        is; refusing it is the caller's call. Decoded as `capture_commit_diff` does, so a
        non-UTF-8 target is reviewed rather than refused, and with `--no-renames` on both calls
        so a rename lists both paths and `diff_sha` does not depend on the host's `diff.renames`.
        The same `_raw_diff_bytes`, so neither the target's own diff attributes nor the mirror's
        config can hide or recolour its lines; the patch is saved, so a NUL becomes U+FFFD as
        in `capture_range_diff`.
        """
        if (target_branch is None) == (target_pr_number is None):
            raise InvalidRequestError("exactly one review target is required")
        mirror_path = self.ensure_mirror(github_repo)
        if target_pr_number is not None:
            if target_pr_number < 1:
                raise InvalidRequestError("target_pr_number must be a positive integer")
            target_ref = f"refs/bureau/pr/{target_pr_number}"
            _git(
                ["fetch", "origin", f"+refs/pull/{target_pr_number}/head:{target_ref}"],
                cwd=mirror_path,
            )
        else:
            target_ref = f"refs/remotes/origin/{target_branch}"
        base_tip = _isolated_git(
            ["rev-parse", "--verify", f"refs/remotes/origin/{base_branch}^{{commit}}"],
            cwd=mirror_path,
        ).strip()
        target_sha = _isolated_git(
            ["rev-parse", "--verify", f"{target_ref}^{{commit}}"], cwd=mirror_path
        ).strip()
        merge_base = _isolated_git(["merge-base", base_tip, target_sha], cwd=mirror_path).strip()
        diff_text = _storable_patch_text(
            _raw_diff_bytes(["--binary", merge_base, target_sha], cwd=mirror_path)
        )
        names_raw = _raw_diff_bytes(["--name-only", "-z", merge_base, target_sha], cwd=mirror_path)
        changed_paths = tuple(
            p.decode("utf-8", errors="replace") for p in names_raw.split(b"\0") if p
        )
        return DiffSnapshot(
            base_sha=merge_base,
            head_sha=target_sha,
            diff_text=diff_text,
            diff_sha=hashlib.sha256(diff_text.encode("utf-8")).hexdigest(),
            changed_paths=changed_paths,
        )

    def push_branch(self, worktree_path: Path, *, github_repo: str, branch: str) -> None:
        remote_url = self.resolve_remote_url(github_repo)
        _git(["push", remote_url, f"HEAD:refs/heads/{branch}"], cwd=worktree_path)

    def push_backup_ref(self, worktree_path: Path, *, github_repo: str, branch: str) -> None:
        remote_url = self.resolve_remote_url(github_repo)
        _git(["push", "--force", remote_url, f"HEAD:refs/backup/{branch}"], cwd=worktree_path)

    def delete_backup_ref(self, worktree_path: Path, *, github_repo: str, branch: str) -> None:
        remote_url = self.resolve_remote_url(github_repo)
        subprocess.run(
            ["git", "push", remote_url, f":refs/backup/{branch}"],
            cwd=str(worktree_path),
            capture_output=True,
            text=True,
            check=False,
        )

    def remove_worktree(self, *, github_repo: str, worktree_path: Path) -> None:
        safe_name = github_repo.replace("/", "__") + ".git"
        mirror_path = self._mirrors_root / safe_name
        if worktree_path.exists():
            shutil.rmtree(worktree_path, ignore_errors=True)
        if mirror_path.exists():
            subprocess.run(
                ["git", "worktree", "prune"],
                cwd=str(mirror_path),
                capture_output=True,
                text=True,
                check=False,
            )

    def run_gate_command(
        self,
        worktree_path: Path,
        command: str,
        *,
        timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS,
        extra_env: dict[str, str] | None = None,
    ) -> GateCommandResult:
        started = time.monotonic()
        env = _scrubbed_gate_env(extra_env)
        proc = subprocess.Popen(
            ["/bin/sh", "-c", command],
            cwd=str(worktree_path),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout_text, stderr_text = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            _kill_pg(proc.pid)
            proc.wait(timeout=5)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return GateCommandResult(
                exit_code=124,
                duration_ms=max(0, elapsed_ms),
                log_text=f"gate command timed out after {timeout_seconds}s",
            )
        except BaseException:
            _kill_pg(proc.pid)
            proc.wait(timeout=5)
            raise

        elapsed_ms = int((time.monotonic() - started) * 1000)
        combined_log = (stdout_text + ("\n" + stderr_text if stderr_text else "")).strip()
        return GateCommandResult(
            exit_code=proc.returncode,
            duration_ms=max(0, elapsed_ms),
            log_text=combined_log[:32000],
        )
