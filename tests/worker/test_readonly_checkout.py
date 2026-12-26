"""`GitWorktreeManager.create_readonly_checkout` against a local bare repo (run-local D-4).

The planning producers read a detached checkout of the base branch; it creates no branch, no
commit and no push, and `remove_worktree` cleans it up.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from bureau.worker.git_ops import GitWorktreeManager

GITHUB_REPO = "acme-org/atlas-service"


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True
    ).stdout


def _init_bare_repo(tmp_path: Path) -> tuple[Path, str]:
    bare = tmp_path / "origin" / "atlas-service.git"
    bare.parent.mkdir(parents=True)
    _git(["init", "--bare", "--initial-branch=main", str(bare)], tmp_path)
    seed = tmp_path / "seed"
    _git(["clone", str(bare), str(seed)], tmp_path)
    _git(["config", "user.name", "Seed"], seed)
    _git(["config", "user.email", "seed@example.invalid"], seed)
    (seed / "README.md").write_text("# atlas\n", encoding="utf-8")
    _git(["add", "."], seed)
    _git(["commit", "-m", "seed"], seed)
    _git(["push", "origin", "HEAD:refs/heads/main"], seed)
    (seed / "NOTES.md").write_text("later\n", encoding="utf-8")
    _git(["add", "."], seed)
    _git(["commit", "-m", "feature work"], seed)
    _git(["push", "origin", "HEAD:refs/heads/feature"], seed)
    main_sha = _git(["rev-parse", "origin/main"], seed).strip()
    return bare, main_sha


def _manager(tmp_path: Path, bare: Path) -> GitWorktreeManager:
    return GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={GITHUB_REPO: str(bare)},
    )


def _refs(repo: Path) -> list[str]:
    return _git(["for-each-ref", "--format=%(refname) %(objectname)"], repo).splitlines()


def test_checkout_is_detached_at_the_base_and_adds_no_ref(tmp_path: Path) -> None:
    bare, main_sha = _init_bare_repo(tmp_path)
    manager = _manager(tmp_path, bare)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    mirror_refs_before = _refs(mirror)
    origin_refs_before = _refs(bare)

    path, base_sha = manager.create_readonly_checkout(
        github_repo=GITHUB_REPO, base_branch="main", run_slug="plan-run-1"
    )

    assert path == tmp_path / "worktrees" / "plan-run-1"
    assert base_sha == main_sha
    assert _git(["rev-parse", "HEAD"], path).strip() == main_sha
    # `symbolic-ref` fails on a detached HEAD.
    detached = subprocess.run(
        ["git", "symbolic-ref", "-q", "HEAD"], cwd=str(path), capture_output=True, check=False
    )
    assert detached.returncode != 0
    assert (path / "README.md").is_file()
    assert not (path / "NOTES.md").exists()
    assert _refs(mirror) == mirror_refs_before
    assert _refs(bare) == origin_refs_before
    assert manager.is_worktree_clean(path)


def test_checkout_replaces_a_stale_path_and_remove_worktree_cleans_it(tmp_path: Path) -> None:
    bare, main_sha = _init_bare_repo(tmp_path)
    manager = _manager(tmp_path, bare)

    first, _ = manager.create_readonly_checkout(
        github_repo=GITHUB_REPO, base_branch="main", run_slug="plan-run-2"
    )
    (first / "stale.txt").write_text("left behind\n", encoding="utf-8")

    second, base_sha = manager.create_readonly_checkout(
        github_repo=GITHUB_REPO, base_branch="main", run_slug="plan-run-2"
    )
    assert second == first
    assert base_sha == main_sha
    assert not (second / "stale.txt").exists()

    mirror = manager.ensure_mirror(GITHUB_REPO)
    resolved = str(second.resolve())
    assert resolved in _git(["worktree", "list", "--porcelain"], mirror)
    manager.remove_worktree(github_repo=GITHUB_REPO, worktree_path=second)

    assert not second.exists()
    assert resolved not in _git(["worktree", "list", "--porcelain"], mirror)
    assert not any(ref.startswith("refs/heads/") and "plan-run" in ref for ref in _refs(mirror))


def test_checkout_recreates_a_registered_worktree_whose_directory_is_gone(
    tmp_path: Path,
) -> None:
    bare, main_sha = _init_bare_repo(tmp_path)
    manager = _manager(tmp_path, bare)

    first, _ = manager.create_readonly_checkout(
        github_repo=GITHUB_REPO, base_branch="main", run_slug="plan-run-3"
    )
    # The directory goes, but the mirror still lists the worktree.
    shutil.rmtree(first)
    mirror = manager.ensure_mirror(GITHUB_REPO)
    assert str(first.resolve()) in _git(["worktree", "list", "--porcelain"], mirror)

    second, base_sha = manager.create_readonly_checkout(
        github_repo=GITHUB_REPO, base_branch="main", run_slug="plan-run-3"
    )
    assert second == first
    assert base_sha == main_sha
    assert _git(["rev-parse", "HEAD"], second).strip() == main_sha
    assert (second / "README.md").is_file()
