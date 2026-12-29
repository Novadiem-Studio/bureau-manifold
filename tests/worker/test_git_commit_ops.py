"""Per-commit git reads for `bureau-lite` coverage, against scratch repos (run-local C1a-2).

`list_commits`, `capture_commit_diff`, `read_file_at` and `read_base_tip_file` run real git in
`tmp_path`; nothing here reaches a network or a provider.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bureau.exceptions import InvalidRequestError
from bureau.rules.risk_surfaces import classify_risk_surfaces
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
    with_file = _commit(repo, "add context file")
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
    with pytest.raises(InvalidRequestError):
        manager.read_file_at(target, sha=with_file, path=CONTEXT_PATH, max_bytes=len(text))
    with pytest.raises(InvalidRequestError):
        manager.read_file_at(target, sha=with_file, path="docs", max_bytes=size)
    with pytest.raises(InvalidRequestError):
        manager.read_file_at(target, sha=with_file, path="binary.md", max_bytes=size)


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
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=str(repo),
        input=b"create table t (id int);\n",
        check=True,
        capture_output=True,
    ).stdout.strip()
    subprocess.run(
        [
            "git",
            "update-index",
            "--add",
            "--cacheinfo",
            b"100644," + blob + b",migrations/caf\xe9.sql",
        ],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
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
