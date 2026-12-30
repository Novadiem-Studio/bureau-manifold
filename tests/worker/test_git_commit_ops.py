"""Per-commit git reads for `bureau-lite` coverage, against scratch repos (run-local C1a-2),
and the `code-review` target diff in the bare mirror (run-local C2a).

`list_commits`, `capture_commit_diff`, `read_file_at`, `read_base_tip_file` and
`capture_target_diff` run real git in `tmp_path`; nothing here reaches a network or a provider.
"""

from __future__ import annotations

import hashlib
import locale
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.rules.risk_surfaces import classify_risk_surfaces, scan_commit
from bureau.worker.git_ops import GitOperationError, GitWorktreeManager

GITHUB_REPO = "acme-org/atlas-service"
CONTEXT_PATH = "project-context.md"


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
# patch, a `true` textconv blanks both sides, a `true` external diff prints nothing.
_DIFF_HIDERS = {
    "minus-diff": ("*.py -diff\n", {}),
    "textconv": ("*.py diff=hide\n", {"diff.hide.textconv": "true"}),
    "ext-diff": ("*.py diff=hide\n", {"diff.hide.command": "true"}),
}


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
    assert "+stripe.charge(amount)" in snap.diff_text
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
    # The premise: the attribute-honouring reader loses the lines.
    assert "+stripe.charge(amount)" not in manager.capture_diff(repo, base_sha=base).diff_text

    snap = manager.capture_range_diff(repo, base_sha=base, head_sha=head)

    assert (snap.base_sha, snap.head_sha) == (base, head)
    assert snap.changed_paths == (".gitattributes", "pay.py")
    assert "+import stripe\n" in snap.diff_text and "+stripe.charge(amount)\n" in snap.diff_text
    assert "GIT binary patch" not in snap.diff_text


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
    assert "+stripe.charge(amount)" in snap.diff_text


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
