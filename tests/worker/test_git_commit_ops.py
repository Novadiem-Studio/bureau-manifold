"""Per-commit git reads for `bureau-lite` coverage, against scratch repos (run-local C1a-2),
and the `code-review` target diff in the bare mirror (run-local C2a).

`list_commits`, `capture_commit_diff`, `read_file_at`, `read_base_tip_file` and
`capture_target_diff` run real git in `tmp_path`; nothing here reaches a network or a provider.
"""

from __future__ import annotations

import hashlib
import locale
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.rules.risk_surfaces import classify_risk_surfaces, scan_commit
from bureau.worker.git_ops import DiffSnapshot, GitOperationError, GitWorktreeManager

GITHUB_REPO = "acme-org/atlas-service"
CONTEXT_PATH = "project-context.md"


@pytest.fixture(autouse=True)
def _no_host_git_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run this module's plain git calls (the setup and the premise checks) with no global or
    system config and no config passed through the environment, so a host `diff.noprefix` or
    `color.ui=always` cannot turn a premise red. A test that injects host config sets its own
    env after this runs."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key in list(os.environ):
        if key in ("GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_DIFF_OPTS") or key.startswith(
            ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")
        ):
            monkeypatch.delenv(key)


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True
    ).stdout


def _commit(repo: Path, message: str) -> str:
    _git(["add", "-A"], repo)
    _git(["commit", "--allow-empty", "-m", message], repo)
    return _git(["rev-parse", "HEAD"], repo).strip()


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _git(["init", "--initial-branch=main", str(path)], path.parent)
    _git(["config", "user.name", "Atlas Dev"], path)
    _git(["config", "user.email", "worker@bureau.invalid"], path)
    _git(["config", "commit.gpgsign", "false"], path)
    return path


def _stage_blob(repo: Path, path: bytes, content: bytes, *, mode: bytes = b"100644") -> None:
    """Stage exact bytes at `path` through the index: no filesystem name and no autocrlf."""
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=str(repo),
        input=content,
        check=True,
        capture_output=True,
    ).stdout.strip()
    _stage_entry(repo, path, blob, mode=mode)


def _stage_entry(repo: Path, path: bytes, obj_id: bytes, *, mode: bytes) -> None:
    subprocess.run(
        ["git", "update-index", "--add", "--cacheinfo", mode + b"," + obj_id + b"," + path],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )


def _default_text_encoding(monkeypatch: pytest.MonkeyPatch, encoding: str) -> None:
    """Make `encoding` Python's default text encoding for the rest of the test.

    Patched in-process: `LC_ALL` on a git call changes git, not Python's decode. UTF-8 mode
    (on by default under a C or POSIX locale) ignores the locale, so it is switched off too;
    every other flag keeps its real value.
    """
    real = sys.flags
    names = [n for n in dir(real) if not n.startswith("_") and not n.startswith("n_")]
    flags = {n: getattr(real, n) for n in names if n not in ("count", "index")}
    monkeypatch.setattr(sys, "flags", SimpleNamespace(**{**flags, "utf8_mode": 0}))
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)


def _manager(tmp_path: Path, origin: Path) -> GitWorktreeManager:
    return GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={GITHUB_REPO: str(origin)},
    )


def _origin_with_seed(tmp_path: Path, context_text: str) -> tuple[Path, Path]:
    """A bare origin with `main` holding `project-context.md`, plus the seed clone that pushes."""
    origin = tmp_path / "origin" / "atlas-service.git"
    origin.parent.mkdir(parents=True)
    _git(["init", "--bare", "--initial-branch=main", str(origin)], tmp_path)
    seed = _init_repo(tmp_path / "seed")
    _git(["remote", "add", "origin", str(origin)], seed)
    (seed / CONTEXT_PATH).write_text(context_text, encoding="utf-8")
    _commit(seed, "seed")
    _git(["push", "origin", "HEAD:refs/heads/main"], seed)
    return origin, seed


def test_list_commits_is_oldest_first_and_excludes_base(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    shas = []
    for name in ("one", "two", "three"):
        (repo / f"{name}.txt").write_text(name + "\n", encoding="utf-8")
        shas.append(_commit(repo, name))
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.list_commits(repo, base_sha=base, head_sha=shas[-1]) == tuple(shas)
    assert manager.list_commits(repo, base_sha=shas[0], head_sha=shas[1]) == (shas[1],)
    assert manager.list_commits(repo, base_sha=shas[-1], head_sha=shas[-1]) == ()


def test_commit_diff_is_that_commit_alone(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    (repo / "a.txt").write_text("a\n", encoding="utf-8")
    first = _commit(repo, "first")
    (repo / "b.txt").write_text("b\n", encoding="utf-8")
    second = _commit(repo, "second")
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, second)

    assert snap.base_sha == first
    assert snap.head_sha == second
    assert snap.changed_paths == ("b.txt",)
    assert "+b" in snap.diff_text and "a.txt" not in snap.diff_text


def test_merge_commit_is_diffed_against_its_first_parent(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _commit(repo, "base")
    _git(["checkout", "-b", "side"], repo)
    (repo / "side.txt").write_text("side\n", encoding="utf-8")
    _commit(repo, "side work")
    _git(["checkout", "main"], repo)
    (repo / "main.txt").write_text("main\n", encoding="utf-8")
    main_tip = _commit(repo, "main work")
    _git(["merge", "--no-ff", "--no-edit", "side"], repo)
    merge_sha = _git(["rev-parse", "HEAD"], repo).strip()
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, merge_sha)

    # Against the first parent (main) the merge brings in `side.txt` only.
    assert snap.base_sha == main_tip
    assert snap.changed_paths == ("side.txt",)


def test_rename_yields_both_paths(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    # Rename detection on in config: `--no-renames` must still win.
    _git(["config", "diff.renames", "true"], repo)
    (repo / "src").mkdir()
    (repo / "src" / "old_name.py").write_text("VALUE = 1\n" * 20, encoding="utf-8")
    _commit(repo, "add")
    (repo / "migrations").mkdir()
    _git(["mv", "src/old_name.py", "migrations/new_name.py"], repo)
    renamed = _commit(repo, "move")
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, renamed)

    assert sorted(snap.changed_paths) == ["migrations/new_name.py", "src/old_name.py"]
    assert "rename from" not in snap.diff_text
    assert "deleted file mode" in snap.diff_text and "new file mode" in snap.diff_text


PAY_SOURCE = "import stripe\n\nstripe.charge(amount)\n"

# Each hides a `.py` file's added lines from a plain `git diff`: `-diff` makes it a binary
# patch, a `true` textconv blanks both sides, a `true` external diff prints nothing, and repo
# colour config puts an ANSI escape before every `+`, so no `^\+` content rule matches.
_DIFF_HIDERS = {
    "minus-diff": ("*.py -diff\n", {}),
    "textconv": ("*.py diff=hide\n", {"diff.hide.textconv": "true"}),
    "ext-diff": ("*.py diff=hide\n", {"diff.hide.command": "true"}),
    "color-diff": ("", {"color.diff": "always"}),
    "color-ui": ("", {"color.ui": "always"}),
}
# An added line as the content rules see it: at the start of a line, no escape before it.
PAY_LINE = "\n+stripe.charge(amount)\n"


@pytest.mark.parametrize("hider", sorted(_DIFF_HIDERS))
def test_later_diff_attributes_cannot_unflag_an_earlier_commit(tmp_path: Path, hider: str) -> None:
    """Commit A's risk is in its added lines only; commit B, checked out after it, tries to
    hide them through `.gitattributes` (and repo config). The scan of A still flags S2."""
    attributes, config = _DIFF_HIDERS[hider]
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    risky = _commit(repo, "add pay")
    (repo / ".gitattributes").write_text(attributes, encoding="utf-8")
    hider_sha = _commit(repo, "hide python diffs")
    for key, value in config.items():
        _git(["config", key, value], repo)
    manager = _manager(tmp_path, tmp_path / "unused")

    # Neither path is a risk path: only the content rule can flag A, and B flags nothing.
    assert classify_risk_surfaces(("pay.py",), "") == ()
    snap_b = manager.capture_commit_diff(repo, hider_sha)
    assert classify_risk_surfaces(snap_b.changed_paths, snap_b.diff_text) == ()

    snap = manager.capture_commit_diff(repo, risky)

    assert snap.changed_paths == ("pay.py",)
    assert PAY_LINE in snap.diff_text and "\x1b" not in snap.diff_text
    assert scan_commit(risky, snap.changed_paths, snap.diff_text, ()).surfaces == ("S2",)


@pytest.mark.parametrize("hider", sorted(_DIFF_HIDERS))
def test_range_diff_attributes_cannot_hide_the_window(tmp_path: Path, hider: str) -> None:
    """The reviewed window `base..HEAD` shows `pay.py`'s added lines as text, though HEAD's
    `.gitattributes` (and repo config) hides them from `capture_diff`."""
    attributes, config = _DIFF_HIDERS[hider]
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    _commit(repo, "add pay")
    (repo / ".gitattributes").write_text(attributes, encoding="utf-8")
    head = _commit(repo, "hide python diffs")
    for key, value in config.items():
        _git(["config", key, value], repo)
    manager = _manager(tmp_path, tmp_path / "unused")
    # The premise: the attribute- and config-honouring reader loses the lines.
    assert PAY_LINE not in manager.capture_diff(repo, base_sha=base).diff_text

    snap = manager.capture_range_diff(repo, base_sha=base, head_sha=head)

    assert (snap.base_sha, snap.head_sha) == (base, head)
    assert snap.changed_paths == (".gitattributes", "pay.py")
    assert "\n+import stripe\n" in snap.diff_text and PAY_LINE in snap.diff_text
    assert "GIT binary patch" not in snap.diff_text and "\x1b" not in snap.diff_text
    assert scan_commit(head, snap.changed_paths, snap.diff_text, ()).surfaces == ("S2",)


def test_range_diff_is_lossy_text_without_newline_translation_or_nul(tmp_path: Path) -> None:
    """Latin-1 bytes become U+FFFD, a CR stays a CR, and a NUL becomes U+FFFD (Postgres text
    cannot hold one); `diff_sha` is the SHA-256 of the returned text."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    _stage_blob(repo, b"legacy.txt", b"caf\xe9\r\nend\n")
    _stage_blob(repo, b"logo.bin", b"\x89PNG\x00\x01\n")
    _git(["commit", "-m", "add files"], repo)
    head = _git(["rev-parse", "HEAD"], repo).strip()
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_range_diff(repo, base_sha=base, head_sha=head)

    assert "+caf\ufffd\r\n" in snap.diff_text
    assert "\0" not in snap.diff_text
    assert "+\ufffdPNG\ufffd\x01\n" in snap.diff_text
    assert snap.changed_paths == ("legacy.txt", "logo.bin")
    assert snap.diff_sha == hashlib.sha256(snap.diff_text.encode("utf-8")).hexdigest()


def test_range_diff_unknown_commit_raises_git_error(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    manager = _manager(tmp_path, tmp_path / "unused")

    with pytest.raises(GitOperationError):
        manager.capture_range_diff(repo, base_sha=base, head_sha="0" * 40)


@pytest.mark.parametrize("hider", sorted(_DIFF_HIDERS))
def test_mirror_diff_attributes_cannot_hide_a_target(tmp_path: Path, hider: str) -> None:
    """The bare mirror's own attributes and config cannot blank the target's added lines."""
    attributes, config = _DIFF_HIDERS[hider]
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    (seed / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    _commit(seed, "add pay")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    (mirror / "info").mkdir(exist_ok=True)
    (mirror / "info" / "attributes").write_text(attributes, encoding="utf-8")
    for key, value in config.items():
        _git(["config", key, value], mirror)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    assert snap.changed_paths == ("pay.py",)
    assert PAY_LINE in snap.diff_text and "\x1b" not in snap.diff_text
    assert scan_commit(snap.head_sha, snap.changed_paths, snap.diff_text, ()).surfaces == ("S2",)


# --- the raw diff reads ignore every config source ---------------------------------------------

SUBMODULE_PATH = "migrations/sm"
SUBMODULE_COMMIT = b"1" * 40
SHAPE_BASE = "".join(f"line{i}\n" if i != 4 else "\n" for i in range(1, 15))
SHAPE_HEAD = SHAPE_BASE.replace("line2\n", "LINE2\n").replace("line13\n", "LINE13\n")


def _shape_files(repo: Path) -> None:
    """Content whose plain `git diff` each config row below changes: a file with a blank
    context line and two hunks six lines apart, a non-ASCII path, a `.py` with risky lines,
    and a gitlink at an S1 path (no submodule repo needed)."""
    (repo / "ctx.txt").write_text(SHAPE_HEAD, encoding="utf-8")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    (repo / "caf\u00e9.txt").write_text("menu\n", encoding="utf-8")
    _git(["add", "-A"], repo)
    _stage_entry(repo, SUBMODULE_PATH.encode(), SUBMODULE_COMMIT, mode=b"160000")
    _git(["commit", "-m", "shape"], repo)


def _shape_base(repo: Path) -> None:
    (repo / "ctx.txt").write_text(SHAPE_BASE, encoding="utf-8")


# Each row is repo (or mirror) config that changes a plain `git diff` of `_shape_files`; the
# premise is asserted per row. `diff.mnemonicPrefix` and `diff.relative` are pinned too but have
# no row: neither changes a commit-to-commit diff read from the repository root.
_SHAPE_KEYS = {
    "color.diff": "always",
    "color.ui": "always",
    "diff.noprefix": "true",
    "diff.srcPrefix": "src/",
    "diff.dstPrefix": "dst/",
    "diff.context": "0",
    "diff.interHunkContext": "20",
    "diff.suppressBlankEmpty": "true",
    "diff.submodule": "log",
    "diff.ignoreSubmodules": "all",
    "core.quotePath": "false",
    "diff.orderFile": "ORDER_FILE",
    # Not the auto default, which a plain `index` line already uses.
    "core.abbrev": "12",
    "core.attributesFile": "BINARY_ATTRIBUTES_FILE",
    # Not a config key: a `binary` line in the repo's (or the mirror's) own `info/attributes`.
    "info/attributes": "BINARY_ATTRIBUTES_FILE",
}
_BINARY_ATTRIBUTES = "* binary\n"
_READERS = ("commit", "range", "target")
# Rows whose key an older git ignores (2.45.0 added both prefixes). Below that version a plain
# diff is not reshaped, so the premise cannot hold, but the raw read must still match the clean
# read. Every other row's key predates any git the suite runs on.
_KEY_MIN_GIT = {"diff.srcPrefix": (2, 45), "diff.dstPrefix": (2, 45)}


def _git_version() -> tuple[int, ...]:
    """`git version 2.50.1 (Apple Git-155)` -> (2, 50, 1)."""
    out = subprocess.run(["git", "--version"], check=True, capture_output=True, text=True).stdout
    match = re.match(r"git version (\d+(?:\.\d+)*)", out)
    assert match, out
    return tuple(int(part) for part in match.group(1).split("."))


@dataclass
class _ShapeWorld:
    manager: GitWorktreeManager
    reader: str
    repo: Path  # the repo whose config the reader honours: the work repo or the bare mirror
    base: str
    head: str

    def read(self) -> DiffSnapshot:
        if self.reader == "commit":
            return self.manager.capture_commit_diff(self.repo, self.head)
        if self.reader == "range":
            return self.manager.capture_range_diff(
                self.repo, base_sha=self.base, head_sha=self.head
            )
        return self.manager.capture_target_diff(
            github_repo=GITHUB_REPO,
            base_branch="main",
            target_branch=TARGET_BRANCH,
            target_pr_number=None,
        )

    def plain_diff(self) -> str:
        return _git(["diff", "--binary", self.base, self.head], self.repo)


def _shape_world(tmp_path: Path, reader: str) -> _ShapeWorld:
    if reader != "target":
        repo = _init_repo(tmp_path / "work")
        _shape_base(repo)
        base = _commit(repo, "base")
        _shape_files(repo)
        head = _git(["rev-parse", "HEAD"], repo).strip()
        return _ShapeWorld(_manager(tmp_path, tmp_path / "unused"), reader, repo, base, head)
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    _shape_base(seed)
    base = _commit(seed, "base")
    _git(["push", "origin", "HEAD:refs/heads/main"], seed)
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    _shape_files(seed)
    head = _git(["rev-parse", "HEAD"], seed).strip()
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    manager = _manager(tmp_path, origin)
    return _ShapeWorld(manager, reader, manager.ensure_mirror(GITHUB_REPO), base, head)


def _assert_same_read(clean: DiffSnapshot, snap: DiffSnapshot) -> None:
    assert snap.diff_text == clean.diff_text
    assert snap.changed_paths == clean.changed_paths
    assert snap.diff_sha == clean.diff_sha
    assert "\x1b" not in snap.diff_text
    assert SUBMODULE_PATH in snap.changed_paths
    assert set(scan_commit(snap.head_sha, snap.changed_paths, snap.diff_text, ()).surfaces) == {
        "S1",
        "S2",
    }


@pytest.mark.parametrize("key", sorted(_SHAPE_KEYS))
@pytest.mark.parametrize("reader", _READERS)
def test_repo_config_cannot_reshape_a_raw_diff_read(tmp_path: Path, reader: str, key: str) -> None:
    """Each listed repo config key or attributes file, which a coder can write from its linked
    worktree and the bare mirror shares, changes none of the three raw reads: same text, same
    paths, same `diff_sha`. (A repo `xfuncname` still changes the text after `@@ ... @@`, and
    so `diff_sha`; see `_raw_diff_bytes`.)"""
    world = _shape_world(tmp_path, reader)
    clean = world.read()
    plain = world.plain_diff()
    value = _SHAPE_KEYS[key]
    if value == "ORDER_FILE":
        order = tmp_path / "order"
        order.write_text("pay.py\n", encoding="utf-8")
        value = str(order)
    if key == "info/attributes":
        git_dir = Path(_git(["rev-parse", "--absolute-git-dir"], world.repo).strip())
        (git_dir / "info").mkdir(exist_ok=True)
        (git_dir / "info" / "attributes").write_text(_BINARY_ATTRIBUTES, encoding="utf-8")
    else:
        if value == "BINARY_ATTRIBUTES_FILE":
            attributes = tmp_path / "attributes"
            attributes.write_text(_BINARY_ATTRIBUTES, encoding="utf-8")
            value = str(attributes)
        _git(["config", key, value], world.repo)
    if _git_version() >= _KEY_MIN_GIT.get(key, (0,)):
        assert world.plain_diff() != plain  # the premise: this key reshapes a plain diff

    _assert_same_read(clean, world.read())


def test_committed_gitmodules_cannot_hide_a_submodule_path(tmp_path: Path) -> None:
    """A checked-out `.gitmodules` with `ignore = all` drops the gitlink from a plain diff of
    an earlier commit; the commit and range reads still list it, so S1 still flags."""
    world = _shape_world(tmp_path, "commit")
    clean = world.read()
    (world.repo / ".gitmodules").write_text(
        f'[submodule "sm"]\n\tpath = {SUBMODULE_PATH}\n\turl = ../sm\n\tignore = all\n',
        encoding="utf-8",
    )
    _commit(world.repo, "ignore the submodule")
    assert SUBMODULE_PATH not in world.plain_diff()  # the premise

    _assert_same_read(clean, world.read())
    range_world = _ShapeWorld(world.manager, "range", world.repo, world.base, world.head)
    snap = range_world.read()
    assert SUBMODULE_PATH in snap.changed_paths
    assert "+Subproject commit " + SUBMODULE_COMMIT.decode() in snap.diff_text


# Host configuration the worker never chose: a global file, a system file, and config passed
# through the environment. `diff.default.xfuncname` has no command-line pin (it only rewrites
# the text after `@@ ... @@`), so these rows fail if the read stops ignoring the source.
_HOST_HEADER_KEY = "diff.default.xfuncname"
_HOST_CONFIG = (
    '[color]\n\tui = always\n[diff]\n\tnoprefix = true\n[diff "default"]\n\txfuncname = "^NEVER$"\n'
)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _hunk_headers(diff_text: str) -> list[str]:
    return [line for line in diff_text.splitlines() if line.startswith("@@")]


_HOST_SOURCES = ("global", "system", "environment")


def _set_host_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, source: str) -> None:
    config_file = tmp_path / f"{source}.gitconfig"
    config_file.write_text(_HOST_CONFIG, encoding="utf-8")
    if source == "global":
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config_file))
    elif source == "system":
        monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
        monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(config_file))
    else:
        entries = [("color.ui", "always"), ("diff.noprefix", "true"), (_HOST_HEADER_KEY, "^NEVER$")]
        monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(entries)))
        for i, (key, value) in enumerate(entries):
            monkeypatch.setenv(f"GIT_CONFIG_KEY_{i}", key)
            monkeypatch.setenv(f"GIT_CONFIG_VALUE_{i}", value)


@pytest.mark.parametrize("source", _HOST_SOURCES)
@pytest.mark.parametrize("reader", _READERS)
def test_host_config_cannot_reshape_a_raw_diff_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reader: str, source: str
) -> None:
    """Global, system and environment config on the worker's host change none of the reads."""
    world = _shape_world(tmp_path, reader)
    clean = world.read()
    plain = world.plain_diff()
    _set_host_config(monkeypatch, tmp_path, source)
    reshaped = world.plain_diff()
    # The premise: colour reaches a plain diff, and so does the header key on its own.
    assert "\x1b" in reshaped
    assert _hunk_headers(_ANSI.sub("", reshaped)) != _hunk_headers(plain)

    _assert_same_read(clean, world.read())


def _commit_at(repo: Path, message: str, date: str) -> str:
    env = {**os.environ, "GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}
    subprocess.run(
        ["git", "commit", "--allow-empty", "-m", message],
        cwd=str(repo),
        env=env,
        check=True,
        capture_output=True,
    )
    return _git(["rev-parse", "HEAD"], repo).strip()


def test_list_commits_is_topological_under_skewed_dates(tmp_path: Path) -> None:
    """P (2040) has children C1 (2030) and D1 (2000); D2 (2035) sits on D1 and M merges C1
    and D2. A date-ordered walk emits P after D1; every parent must come before its child."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    _commit_at(repo, "P", "2040-01-01T00:00:00Z")
    _git(["checkout", "-b", "side"], repo)
    _commit_at(repo, "D1", "2000-01-01T00:00:00Z")
    _commit_at(repo, "D2", "2035-01-01T00:00:00Z")
    _git(["checkout", "main"], repo)
    _commit_at(repo, "C1", "2030-01-01T00:00:00Z")
    env = {**os.environ, "GIT_COMMITTER_DATE": "2045-01-01T00:00:00Z"}
    subprocess.run(
        ["git", "merge", "--no-ff", "--no-edit", "side"],
        cwd=str(repo),
        env=env,
        check=True,
        capture_output=True,
    )
    head = _git(["rev-parse", "HEAD"], repo).strip()
    manager = _manager(tmp_path, tmp_path / "unused")

    listed = manager.list_commits(repo, base_sha=base, head_sha=head)

    assert len(listed) == 5 and listed[-1] == head
    position = {sha: i for i, sha in enumerate(listed)}
    for sha in listed:
        for parent in _git(["rev-list", "--parents", "-n", "1", sha], repo).split()[1:]:
            if parent in position:
                assert position[parent] < position[sha]


def test_unknown_commit_raises_git_error(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    manager = _manager(tmp_path, tmp_path / "unused")

    with pytest.raises(GitOperationError):
        manager.capture_commit_diff(repo, "0" * 40)
    with pytest.raises(GitOperationError):
        manager.read_file_at(repo, sha="0" * 40, path=CONTEXT_PATH, max_bytes=1000)


@pytest.mark.parametrize("kind", ["worktree", "bare"])
def test_read_file_at_absent_present_and_oversize(tmp_path: Path, kind: str) -> None:
    repo = _init_repo(tmp_path / "work")
    without = _commit(repo, "no context file yet")
    text = "# Atlas context \u00e9\u00e9\n"  # non-ASCII: the limit counts bytes, not characters
    (repo / CONTEXT_PATH).write_text(text, encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / CONTEXT_PATH).write_text("nested\n", encoding="utf-8")
    (repo / "binary.md").write_bytes(b"\xff\xfe not utf-8\n")
    _git(["add", "-A"], repo)
    # A gitlink (submodule) entry pointing at the first commit: a tree entry that is no blob.
    # Staged after `add -A`, which would drop it for having no directory.
    _stage_entry(repo, b"sub", without.encode("ascii"), mode=b"160000")
    _git(["commit", "-m", "add context file"], repo)
    with_file = _git(["rev-parse", "HEAD"], repo).strip()
    if kind == "bare":
        target = tmp_path / "clone.git"
        _git(["clone", "--bare", str(repo), str(target)], tmp_path)
    else:
        target = repo
    manager = _manager(tmp_path, tmp_path / "unused")
    size = len(text.encode("utf-8"))
    assert size > len(text)

    assert manager.read_file_at(target, sha=without, path=CONTEXT_PATH, max_bytes=size) is None
    assert manager.read_file_at(target, sha=with_file, path="missing.md", max_bytes=size) is None
    assert manager.read_file_at(target, sha=with_file, path=CONTEXT_PATH, max_bytes=size) == text
    assert (
        manager.read_file_at(target, sha=with_file, path=f"docs/{CONTEXT_PATH}", max_bytes=size)
        == "nested\n"
    )
    with pytest.raises(InvalidRequestError, match="larger than the read limit"):
        manager.read_file_at(target, sha=with_file, path=CONTEXT_PATH, max_bytes=len(text))
    # The bound is exact: one byte under refuses, `size` itself (above) returns the text.
    with pytest.raises(InvalidRequestError, match="larger than the read limit"):
        manager.read_file_at(target, sha=with_file, path=CONTEXT_PATH, max_bytes=size - 1)
    # A limit far above any object size, so only the type check can refuse a tree or a gitlink.
    for not_a_file in ("docs", "sub"):
        with pytest.raises(InvalidRequestError, match="not a file"):
            manager.read_file_at(target, sha=with_file, path=not_a_file, max_bytes=10**9)
    with pytest.raises(InvalidRequestError, match="not valid UTF-8"):
        manager.read_file_at(target, sha=with_file, path="binary.md", max_bytes=size)


@pytest.mark.parametrize("kind", ["worktree", "bare"])
def test_read_file_at_keeps_crlf_and_lone_cr(tmp_path: Path, kind: str) -> None:
    repo = _init_repo(tmp_path / "work")
    content = "line one\r\nline two\rline three\n"
    _stage_blob(repo, CONTEXT_PATH.encode("ascii"), content.encode("utf-8"))
    _git(["commit", "-m", "crlf context"], repo)
    sha = _git(["rev-parse", "HEAD"], repo).strip()
    if kind == "bare":
        target = tmp_path / "clone.git"
        _git(["clone", "--bare", str(repo), str(target)], tmp_path)
    else:
        target = repo
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.read_file_at(target, sha=sha, path=CONTEXT_PATH, max_bytes=100) == content


def test_read_file_at_utf8_refusal_ignores_the_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a Latin-1 default every byte decodes, so only a strict UTF-8 decode refuses."""
    repo = _init_repo(tmp_path / "work")
    (repo / "binary.md").write_bytes(b"\xff\xfe not utf-8\n")
    (repo / "accented.md").write_text("caf\u00e9\n", encoding="utf-8")
    sha = _commit(repo, "mixed encodings")
    manager = _manager(tmp_path, tmp_path / "unused")
    _default_text_encoding(monkeypatch, "iso8859-1")

    with pytest.raises(InvalidRequestError, match="not valid UTF-8"):
        manager.read_file_at(repo, sha=sha, path="binary.md", max_bytes=100)
    assert manager.read_file_at(repo, sha=sha, path="accented.md", max_bytes=100) == "caf\u00e9\n"


def test_text_mode_reads_still_translate_newlines(tmp_path: Path) -> None:
    """`capture_diff` keeps the universal-newline text mode it had before the bytes runner."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    _stage_blob(repo, b"notes.txt", b"one\r\ntwo\rthree\n")
    _git(["commit", "-m", "cr note"], repo)
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_diff(repo, base_sha=base)

    assert "\r" not in snap.diff_text
    assert "+one\n" in snap.diff_text and "two\nthree\n" in snap.diff_text


def test_text_mode_reads_decode_with_the_locale_strictly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`capture_diff` keeps text mode's decode: the default encoding, and strict."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    (repo / "notes.txt").write_bytes(b"caf\xe9\n")
    _commit(repo, "latin-1 note")
    manager = _manager(tmp_path, tmp_path / "unused")

    _default_text_encoding(monkeypatch, "utf-8")
    with pytest.raises(UnicodeDecodeError):
        manager.capture_diff(repo, base_sha=base)

    _default_text_encoding(monkeypatch, "iso8859-1")
    assert "+caf\u00e9\n" in manager.capture_diff(repo, base_sha=base).diff_text


def test_read_base_tip_file_follows_the_origin_branch(tmp_path: Path) -> None:
    origin, seed = _origin_with_seed(tmp_path, "first context\n")
    manager = _manager(tmp_path, origin)
    first_tip, first_text = manager.read_base_tip_file(
        github_repo=GITHUB_REPO, base_branch="main", path=CONTEXT_PATH, max_bytes=1000
    )
    assert first_tip == _git(["rev-parse", "HEAD"], seed).strip()
    assert first_text == "first context\n"

    (seed / CONTEXT_PATH).write_text("second context\n", encoding="utf-8")
    second_sha = _commit(seed, "advance main")
    _git(["push", "origin", "HEAD:refs/heads/main"], seed)

    tip, text = manager.read_base_tip_file(
        github_repo=GITHUB_REPO, base_branch="main", path=CONTEXT_PATH, max_bytes=1000
    )

    assert tip == second_sha != first_tip
    assert text == "second context\n"
    mirror = tmp_path / "mirrors" / "acme-org__atlas-service.git"
    # The clone-time local branch copy is stale; only the remote-tracking ref moved.
    assert _git(["rev-parse", "refs/heads/main"], mirror).strip() == first_tip


def test_read_base_tip_file_absent_path_returns_tip_and_none(tmp_path: Path) -> None:
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    manager = _manager(tmp_path, origin)

    tip, text = manager.read_base_tip_file(
        github_repo=GITHUB_REPO, base_branch="main", path="absent.md", max_bytes=1000
    )

    assert tip == _git(["rev-parse", "HEAD"], seed).strip()
    assert text is None


def test_non_utf8_content_is_scanned_not_refused(tmp_path: Path) -> None:
    """A Latin-1 byte on the flagged line decodes as U+FFFD and the line still flags S1."""
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    (repo / "notes.txt").write_bytes(b"caf\xe9 drop table users\n")
    sha = _commit(repo, "latin-1 note")
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, sha)

    assert snap.changed_paths == ("notes.txt",)
    assert "+caf\ufffd drop table users" in snap.diff_text
    assert "S1" in classify_risk_surfaces(snap.changed_paths, snap.diff_text)


def test_lone_carriage_return_does_not_split_an_added_line(tmp_path: Path) -> None:
    """Newline translation would turn the CR into a new line without the leading `+`."""
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    (repo / "notes.txt").write_bytes(b"note\rdrop table users\n")
    sha = _commit(repo, "cr note")
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, sha)

    assert "+note\rdrop table users\n" in snap.diff_text
    assert "S1" in classify_risk_surfaces(snap.changed_paths, snap.diff_text)


def test_non_utf8_path_is_listed_and_still_flags(tmp_path: Path) -> None:
    """Built through the index, since some filesystems refuse a non-UTF-8 file name."""
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    _stage_blob(repo, b"migrations/caf\xe9.sql", b"create table t (id int);\n")
    _git(["commit", "-m", "latin-1 name"], repo)
    sha = _git(["rev-parse", "HEAD"], repo).strip()
    manager = _manager(tmp_path, tmp_path / "unused")

    snap = manager.capture_commit_diff(repo, sha)

    assert snap.changed_paths == ("migrations/caf\ufffd.sql",)
    assert "S1" in classify_risk_surfaces(snap.changed_paths, "")


@pytest.mark.parametrize("kind", ["worktree", "bare"])
def test_carriage_return_in_a_path_is_kept(tmp_path: Path, kind: str) -> None:
    repo = _init_repo(tmp_path / "work")
    _commit(repo, "base")
    (repo / "a\rb.txt").write_text("cr path\n", encoding="utf-8")
    sha = _commit(repo, "cr path")
    if kind == "bare":
        target = tmp_path / "clone.git"
        _git(["clone", "--bare", str(repo), str(target)], tmp_path)
    else:
        target = repo
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.capture_commit_diff(target, sha).changed_paths == ("a\rb.txt",)
    assert manager.read_file_at(target, sha=sha, path="a\rb.txt", max_bytes=100) == "cr path\n"
    assert manager.read_file_at(target, sha=sha, path="a\nb.txt", max_bytes=100) is None


# --- capture_target_diff (code-review targets, C2a) ---------------------------------------------

TARGET_BRANCH = "feat/atlas-ledger"
PR_NUMBER = 7


def _mirror(tmp_path: Path) -> Path:
    return tmp_path / "mirrors" / "acme-org__atlas-service.git"


def _heads(mirror: Path) -> str:
    return _git(["for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/"], mirror)


def _origin_with_target(tmp_path: Path) -> tuple[Path, Path, str, str]:
    """Origin `main` plus `TARGET_BRANCH` one commit ahead; `main` then advances on its own.

    Returns the origin, the seed clone, the branch point (the merge base) and the target tip.
    """
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    branch_point = _git(["rev-parse", "HEAD"], seed).strip()
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    (seed / "ledger.py").write_text("LEDGER = 1\n", encoding="utf-8")
    target_tip = _commit(seed, "add ledger")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    _git(["checkout", "main"], seed)
    (seed / "main_only.txt").write_text("main moves on\n", encoding="utf-8")
    _commit(seed, "main moves on")
    _git(["push", "origin", "HEAD:refs/heads/main"], seed)
    return origin, seed, branch_point, target_tip


def test_branch_target_diffs_from_the_merge_base_in_the_mirror_only(tmp_path: Path) -> None:
    origin, _seed, branch_point, target_tip = _origin_with_target(tmp_path)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    heads_before = _heads(mirror)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    assert (snap.base_sha, snap.head_sha) == (branch_point, target_tip)
    assert snap.changed_paths == ("ledger.py",)
    assert "+LEDGER = 1" in snap.diff_text
    assert "main_only.txt" not in snap.diff_text
    assert list((tmp_path / "worktrees").iterdir()) == []
    assert _git(["worktree", "list", "--porcelain"], mirror).count("worktree ") == 1
    assert _heads(mirror) == heads_before


def test_target_diff_maps_a_binary_nul_and_keeps_the_text_lines(tmp_path: Path) -> None:
    """A target adding a binary file that holds a NUL is saved as review text: the NUL becomes
    U+FFFD (Postgres text cannot hold one) and the text change survives untouched."""
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    (seed / "ledger.py").write_text("LEDGER = 1\n", encoding="utf-8")
    (seed / "logo.bin").write_bytes(b"\x89PNG\x00\x01\n")
    _commit(seed, "add ledger and logo")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    manager = _manager(tmp_path, origin)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    assert "\0" not in snap.diff_text
    assert "+\ufffdPNG\ufffd\x01\n" in snap.diff_text
    assert "+LEDGER = 1\n" in snap.diff_text
    assert snap.changed_paths == ("ledger.py", "logo.bin")
    assert snap.diff_sha == hashlib.sha256(snap.diff_text.encode("utf-8")).hexdigest()


def test_pr_target_is_fetched_outside_the_pruned_prefix_and_survives(tmp_path: Path) -> None:
    origin, seed, branch_point, target_tip = _origin_with_target(tmp_path)
    _git(["push", "origin", f"{target_tip}:refs/pull/{PR_NUMBER}/head"], seed)
    _git(["push", "origin", "--delete", TARGET_BRANCH], seed)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    heads_before = _heads(mirror)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=None,
        target_pr_number=PR_NUMBER,
    )

    assert (snap.base_sha, snap.head_sha) == (branch_point, target_tip)
    assert snap.changed_paths == ("ledger.py",)
    manager.ensure_mirror(GITHUB_REPO)
    pr_ref = f"refs/bureau/pr/{PR_NUMBER}"
    assert _git(["rev-parse", "--verify", pr_ref], mirror).strip() == target_tip
    assert list((tmp_path / "worktrees").iterdir()) == []
    assert _heads(mirror) == heads_before


def test_branch_target_resolves_the_origin_tip_not_the_stale_clone_copy(tmp_path: Path) -> None:
    origin, seed, branch_point, old_tip = _origin_with_target(tmp_path)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    # The clone copied the branch into refs/heads; later fetches never move that copy.
    assert _git(["rev-parse", f"refs/heads/{TARGET_BRANCH}"], mirror).strip() == old_tip

    _git(["checkout", TARGET_BRANCH], seed)
    (seed / "ledger.py").write_text("LEDGER = 2\n", encoding="utf-8")
    new_tip = _commit(seed, "advance ledger")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    assert snap.head_sha == new_tip != old_tip
    assert snap.base_sha == branch_point
    assert "+LEDGER = 2" in snap.diff_text
    assert _git(["rev-parse", f"refs/heads/{TARGET_BRANCH}"], mirror).strip() == old_tip


def test_target_rename_yields_both_paths(tmp_path: Path) -> None:
    origin, seed = _origin_with_seed(tmp_path, "VALUE = 1\n" * 20)
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    _git(["mv", CONTEXT_PATH, "moved-context.md"], seed)
    _commit(seed, "move context")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    # Rename detection on in the mirror's config: `--no-renames` must still win.
    _git(["config", "diff.renames", "true"], mirror)

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    assert sorted(snap.changed_paths) == sorted([CONTEXT_PATH, "moved-context.md"])
    assert "rename from" not in snap.diff_text
    assert "deleted file mode" in snap.diff_text and "new file mode" in snap.diff_text


@pytest.mark.parametrize(
    ("target_branch", "target_pr_number"),
    [("feat/absent-branch", None), (None, 41)],
    ids=["branch", "pr"],
)
def test_missing_target_ref_raises_git_error(
    tmp_path: Path, target_branch: str | None, target_pr_number: int | None
) -> None:
    origin, _seed, _bp, _tip = _origin_with_target(tmp_path)
    manager = _manager(tmp_path, origin)

    with pytest.raises(GitOperationError):
        manager.capture_target_diff(
            github_repo=GITHUB_REPO,
            base_branch="main",
            target_branch=target_branch,
            target_pr_number=target_pr_number,
        )


def test_a_stale_local_copy_alone_is_not_a_target(tmp_path: Path) -> None:
    """A branch the origin deleted still has its clone-time `refs/heads` copy: never used."""
    origin, seed, _bp, _tip = _origin_with_target(tmp_path)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    _git(["push", "origin", "--delete", TARGET_BRANCH], seed)
    assert _git(["rev-parse", f"refs/heads/{TARGET_BRANCH}"], mirror).strip()

    with pytest.raises(GitOperationError):
        manager.capture_target_diff(
            github_repo=GITHUB_REPO,
            base_branch="main",
            target_branch=TARGET_BRANCH,
            target_pr_number=None,
        )


@pytest.mark.parametrize(
    ("target_branch", "target_pr_number"),
    [(None, None), (TARGET_BRANCH, PR_NUMBER)],
    ids=["neither", "both"],
)
def test_target_diff_needs_exactly_one_target(
    tmp_path: Path, target_branch: str | None, target_pr_number: int | None
) -> None:
    manager = _manager(tmp_path, tmp_path / "unused")

    with pytest.raises(InvalidRequestError):
        manager.capture_target_diff(
            github_repo=GITHUB_REPO,
            base_branch="main",
            target_branch=target_branch,
            target_pr_number=target_pr_number,
        )


# --- replace objects steer none of the reads ---------------------------------------------------

BENIGN_SOURCE = "VALUE = 1\n"


def _write_blob(repo: Path, content: str) -> str:
    return (
        subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=str(repo),
            input=content.encode("utf-8"),
            check=True,
            capture_output=True,
        )
        .stdout.decode("ascii")
        .strip()
    )


def _replace_blob(repo: Path, real: str, shown: str) -> None:
    """`refs/replace/<real blob>` pointing at `shown`, as a coder can write it from a worktree."""
    _git(["replace", _write_blob(repo, real), _write_blob(repo, shown)], repo)


def _assert_flags_pay(snap: DiffSnapshot) -> None:
    assert "pay.py" in snap.changed_paths
    assert PAY_LINE in snap.diff_text and BENIGN_SOURCE not in snap.diff_text
    assert scan_commit(snap.head_sha, snap.changed_paths, snap.diff_text, ()).surfaces == ("S2",)


def test_a_replaced_blob_hides_nothing_from_commit_and_range_diffs(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    risky = _commit(repo, "add pay")
    _replace_blob(repo, PAY_SOURCE, BENIGN_SOURCE)
    # The premise: plain git now shows the benign blob, and the scan of that flags nothing.
    plain = _git(["diff", base, risky], repo)
    assert "+VALUE = 1" in plain and "stripe" not in plain
    assert scan_commit(risky, ("pay.py",), plain, ()).surfaces == ()
    manager = _manager(tmp_path, tmp_path / "unused")

    _assert_flags_pay(manager.capture_commit_diff(repo, risky))
    _assert_flags_pay(manager.capture_range_diff(repo, base_sha=base, head_sha=risky))


def test_a_replaced_blob_in_the_mirror_hides_nothing_from_a_target(tmp_path: Path) -> None:
    origin, seed = _origin_with_seed(tmp_path, "context\n")
    _git(["checkout", "-b", TARGET_BRANCH], seed)
    (seed / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    _commit(seed, "add pay")
    _git(["push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}"], seed)
    manager = _manager(tmp_path, origin)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    _replace_blob(mirror, PAY_SOURCE, BENIGN_SOURCE)
    plain = _git(["diff", "origin/main", f"origin/{TARGET_BRANCH}"], mirror)
    assert "+VALUE = 1" in plain and "stripe" not in plain

    snap = manager.capture_target_diff(
        github_repo=GITHUB_REPO,
        base_branch="main",
        target_branch=TARGET_BRANCH,
        target_pr_number=None,
    )

    _assert_flags_pay(snap)


def test_a_replaced_commit_changes_neither_the_commit_list_nor_the_first_parent(
    tmp_path: Path,
) -> None:
    """`git replace --graft` makes the tip's parent the base, so plain git skips the risky
    commit in between and diffs the tip against the base."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    risky = _commit(repo, "add pay")
    (repo / "notes.txt").write_text("notes\n", encoding="utf-8")
    tip = _commit(repo, "notes")
    _git(["replace", "--graft", tip, base], repo)
    assert _git(["rev-list", f"{base}..{tip}"], repo).split() == [tip]
    assert _git(["rev-parse", f"{tip}^1"], repo).strip() == base
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.list_commits(repo, base_sha=base, head_sha=tip) == (risky, tip)
    assert manager.list_commit_parents(repo, base_sha=base, head_sha=tip) == (
        (risky, (base,)),
        (tip, (risky,)),
    )
    snap = manager.capture_commit_diff(repo, tip)
    assert (snap.base_sha, snap.head_sha) == (risky, tip)
    assert snap.changed_paths == ("notes.txt",)
    (only,) = manager.capture_commit_parent_diffs(repo, tip)
    assert (only.base_sha, only.changed_paths) == (risky, ("notes.txt",))


def test_a_replaced_context_blob_does_not_change_the_context_read(tmp_path: Path) -> None:
    """`project-context.md` at `base_sha`, in a worktree and at the mirror's origin tip."""
    real, shown = "# Atlas context\nreal\n", "# Atlas context\nswapped by the coder\n"
    origin, seed = _origin_with_seed(tmp_path, real)
    base_sha = _git(["rev-parse", "HEAD"], seed).strip()
    _replace_blob(seed, real, shown)
    assert _git(["show", f"{base_sha}:{CONTEXT_PATH}"], seed) == shown
    manager = _manager(tmp_path, origin)

    assert manager.read_file_at(seed, sha=base_sha, path=CONTEXT_PATH, max_bytes=100) == real

    mirror = manager.ensure_mirror(GITHUB_REPO)
    _replace_blob(mirror, real, shown)
    assert _git(["show", f"{base_sha}:{CONTEXT_PATH}"], mirror) == shown
    tip, text = manager.read_base_tip_file(
        github_repo=GITHUB_REPO, base_branch="main", path=CONTEXT_PATH, max_bytes=100
    )
    assert (tip, text) == (base_sha, real)


# --- grafts, a forged commit-graph and a shallow file ---------------------------------------


def _base_risky_tip(repo: Path) -> tuple[str, str, str]:
    base = _commit(repo, "base")
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    risky = _commit(repo, "add pay")
    (repo / "notes.txt").write_text("notes\n", encoding="utf-8")
    return base, risky, _commit(repo, "notes")


def test_a_grafts_entry_changes_neither_the_commit_list_nor_the_first_parent(
    tmp_path: Path,
) -> None:
    """`info/grafts` gives the tip the base as its only parent, as `git replace --graft` does."""
    repo = _init_repo(tmp_path / "work")
    base, risky, tip = _base_risky_tip(repo)
    (repo / ".git" / "info" / "grafts").write_text(f"{tip} {base}\n", encoding="ascii")
    assert _git(["rev-list", f"{base}..{tip}"], repo).split() == [tip]
    assert _git(["rev-parse", f"{tip}^1"], repo).strip() == base
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.list_commits(repo, base_sha=base, head_sha=tip) == (risky, tip)
    assert manager.list_commit_parents(repo, base_sha=base, head_sha=tip) == (
        (risky, (base,)),
        (tip, (risky,)),
    )
    snap = manager.capture_commit_diff(repo, tip)
    assert (snap.base_sha, snap.head_sha) == (risky, tip)
    assert snap.changed_paths == ("notes.txt",)
    (only,) = manager.capture_commit_parent_diffs(repo, tip)
    assert (only.base_sha, only.changed_paths) == (risky, ("notes.txt",))


def _forge_commit_graph_parent(repo: Path, commit: str, parent: str) -> None:
    """Rewrite `commit`'s first parent in `objects/info/commit-graph` (format v1: OIDL holds
    the sorted ids, CDAT one 36-byte entry per id with parent 1 as a u32 index at offset 20).
    The trailing SHA-1 is rewritten too, so the file still passes a checksum check."""
    _git(["commit-graph", "write", "--reachable"], repo)
    graph = repo / ".git" / "objects" / "info" / "commit-graph"
    data = bytearray(graph.read_bytes())
    offsets = {
        bytes(data[8 + 12 * i : 12 + 12 * i]): int.from_bytes(
            data[12 + 12 * i : 20 + 12 * i], "big"
        )
        for i in range(data[6])
    }
    oidl, cdat = offsets[b"OIDL"], offsets[b"CDAT"]
    oids = [bytes(data[oidl + 20 * i : oidl + 20 * i + 20]) for i in range((cdat - oidl) // 20)]
    at = cdat + 36 * oids.index(bytes.fromhex(commit)) + 20
    data[at : at + 4] = oids.index(bytes.fromhex(parent)).to_bytes(4, "big")
    data[-20:] = hashlib.sha1(bytes(data[:-20]), usedforsecurity=False).digest()
    graph.chmod(0o644)
    graph.write_bytes(bytes(data))


def test_a_forged_commit_graph_changes_neither_the_commit_list_nor_the_first_parent(
    tmp_path: Path,
) -> None:
    """A commit reached by the walk (not named on the command line) takes its parents from the
    commit-graph, so a forged edge from `mid` to the base hides the risky commit beneath it."""
    repo = _init_repo(tmp_path / "work")
    base, risky, mid = _base_risky_tip(repo)
    (repo / "tip.txt").write_text("tip\n", encoding="utf-8")
    tip = _commit(repo, "tip")
    _forge_commit_graph_parent(repo, mid, base)
    assert _git(["rev-list", f"{base}..{tip}"], repo).split() == [tip, mid]
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.list_commits(repo, base_sha=base, head_sha=tip) == (risky, mid, tip)
    assert manager.list_commit_parents(repo, base_sha=base, head_sha=tip) == (
        (risky, (base,)),
        (mid, (risky,)),
        (tip, (mid,)),
    )
    snap = manager.capture_commit_diff(repo, mid)
    assert (snap.base_sha, snap.head_sha) == (risky, mid)


def test_a_shallow_file_makes_the_commit_reads_refuse(tmp_path: Path) -> None:
    """Plain git stops the walk at a commit named in `shallow` and drops everything beneath it
    with no error; the reads refuse instead of returning that shorter list."""
    repo = _init_repo(tmp_path / "work")
    base, _risky, tip = _base_risky_tip(repo)
    (repo / ".git" / "shallow").write_text(f"{tip}\n", encoding="ascii")
    assert _git(["rev-list", f"{base}..{tip}"], repo).split() == [tip]
    manager = _manager(tmp_path, tmp_path / "unused")

    with pytest.raises(GitOperationError, match="shallow"):
        manager.list_commits(repo, base_sha=base, head_sha=tip)
    with pytest.raises(GitOperationError, match="shallow"):
        manager.list_commit_parents(repo, base_sha=base, head_sha=tip)
    with pytest.raises(GitOperationError):
        manager.capture_commit_diff(repo, tip)


# --- merges: parents outside the range, and every parent's side -----------------------------


def _old_ancestor_merge(repo: Path) -> tuple[str, str, str]:
    """The Envoy's B3 case: `c0` adds the payment code on an unflagged path, `c1` removes it,
    and with base at `c1` the merge `M = commit-tree c0^{tree} -p c0 -p c1` re-lands it."""
    _commit(repo, "seed")
    (repo / "src").mkdir()
    (repo / "src" / "report.py").write_text(PAY_SOURCE, encoding="utf-8")
    c0 = _commit(repo, "add report")
    (repo / "src" / "report.py").unlink()
    c1 = _commit(repo, "remove report")
    merge = _git(["commit-tree", f"{c0}^{{tree}}", "-p", c0, "-p", c1, "-m", "merge"], repo)
    return c0, c1, merge.strip()


def test_an_old_ancestor_merge_lists_alone_with_its_real_parents(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    c0, c1, merge = _old_ancestor_merge(repo)
    manager = _manager(tmp_path, tmp_path / "unused")

    assert manager.list_commits(repo, base_sha=c1, head_sha=merge) == (merge,)
    assert manager.list_commit_parents(repo, base_sha=c1, head_sha=merge) == (
        (merge, (c0, c1)),
    )
    # The first-parent read alone is empty: nothing to flag.
    first = manager.capture_commit_diff(repo, merge)
    assert (first.base_sha, first.diff_text, first.changed_paths) == (c0, "", ())
    # Against base (its second parent) the payment code comes back.
    side_c0, side_c1 = manager.capture_commit_parent_diffs(repo, merge)
    assert side_c0 == first
    assert (side_c1.base_sha, side_c1.changed_paths) == (c1, ("src/report.py",))
    assert scan_commit(merge, side_c1.changed_paths, side_c1.diff_text, ()).surfaces == ("S2",)


def test_a_merge_is_read_against_every_parent(tmp_path: Path) -> None:
    """Against its first parent this merge brings in only `notes.txt`; the payment code shows
    only against its second parent."""
    repo = _init_repo(tmp_path / "work")
    base = _commit(repo, "base")
    _git(["checkout", "-b", "side"], repo)
    (repo / "notes.txt").write_text("notes\n", encoding="utf-8")
    side = _commit(repo, "notes")
    _git(["checkout", "main"], repo)
    (repo / "pay.py").write_text(PAY_SOURCE, encoding="utf-8")
    pay = _commit(repo, "pay")
    _git(["merge", "--no-ff", "--no-edit", "side"], repo)
    merge = _git(["rev-parse", "HEAD"], repo).strip()
    manager = _manager(tmp_path, tmp_path / "unused")

    first, second = manager.capture_commit_parent_diffs(repo, merge)
    assert (first.base_sha, first.changed_paths) == (pay, ("notes.txt",))
    assert classify_risk_surfaces(first.changed_paths, first.diff_text) == ()
    assert (second.base_sha, second.changed_paths) == (side, ("pay.py",))
    assert PAY_LINE in second.diff_text
    assert manager.list_commit_parents(repo, base_sha=base, head_sha=merge)[-1] == (
        merge,
        (pay, side),
    )


def test_a_root_commit_has_no_parent_diff(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "work")
    root = _commit(repo, "root")
    manager = _manager(tmp_path, tmp_path / "unused")
    with pytest.raises(GitOperationError, match="no parent"):
        manager.capture_commit_parent_diffs(repo, root)
    # `<root>^1` fails after git has read the commit, which is where `GIT_GRAFT_FILE` at the
    # null device makes git print a grafts-deprecation hint; the isolated reads turn it off,
    # so the error text is git's own failure line.
    with pytest.raises(GitOperationError) as caught:
        manager.capture_commit_diff(repo, root)
    assert "hint:" not in str(caught.value) and "graft" not in str(caught.value)
