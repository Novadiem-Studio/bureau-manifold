"""GitHub / Git delivery transport seam enforcing merge-commit-only merges (FR-8, AC-3).

Squash and rebase merges are unconditionally refused in code (`enforce_merge_commit_only`).
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Protocol

from bureau.exceptions import BureauError, InvalidRequestError


class DeliveryError(BureauError):
    code = "delivery_error"


def enforce_merge_commit_only(merge_method: str) -> None:
    """Standing house rule: never squash-merge or rebase-merge."""
    if merge_method != "merge":
        raise InvalidRequestError(
            f"merge_method {merge_method!r} is forbidden;"
            " only 'merge' (--merge / --no-ff) is allowed"
        )


class DeliveryTransport(Protocol):
    def ensure_issue(self, *, github_repo: str, title: str, body: str) -> int: ...

    def open_draft_pr(
        self,
        *,
        github_repo: str,
        base_branch: str,
        head_branch: str,
        title: str,
        issue_number: int,
    ) -> int: ...

    def merge_pr(
        self,
        *,
        github_repo: str,
        pr_number: int,
        head_sha: str,
        merge_method: str = "merge",
    ) -> str: ...


_TRAILING_NUMBER_RE = re.compile(r"/(\d+)\s*$")


class GhCliDeliveryTransport:
    """Production GitHub adapter backed by `gh` CLI (`--merge` strictly enforced)."""

    def __init__(self, *, gh_bin: str = "gh") -> None:
        self._gh_bin = gh_bin

    def _gh(self, args: list[str], *, timeout_seconds: float = 120.0) -> str:
        env = {**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"}
        try:
            proc = subprocess.run(
                [self._gh_bin, *args],
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise DeliveryError(f"gh {' '.join(args[:3])} timed out") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()
            raise DeliveryError(f"gh {' '.join(args[:3])} failed: {detail}")
        return proc.stdout.strip()

    def ensure_issue(self, *, github_repo: str, title: str, body: str) -> int:
        out = self._gh(
            [
                "issue",
                "create",
                "--repo",
                github_repo,
                "--title",
                title,
                "--body",
                body,
            ]
        )
        match = _TRAILING_NUMBER_RE.search(out)
        if match is None:
            raise DeliveryError(f"could not parse issue number from gh output: {out!r}")
        return int(match.group(1))

    def open_draft_pr(
        self,
        *,
        github_repo: str,
        base_branch: str,
        head_branch: str,
        title: str,
        issue_number: int,
    ) -> int:
        body = f"Closes #{issue_number}\n\nAutomated draft PR opened by The Bureau: Manifold."
        out = self._gh(
            [
                "pr",
                "create",
                "--repo",
                github_repo,
                "--base",
                base_branch,
                "--head",
                head_branch,
                "--draft",
                "--title",
                title,
                "--body",
                body,
            ]
        )
        match = _TRAILING_NUMBER_RE.search(out)
        if match is None:
            raise DeliveryError(f"could not parse PR number from gh output: {out!r}")
        return int(match.group(1))

    def merge_pr(
        self,
        *,
        github_repo: str,
        pr_number: int,
        head_sha: str,
        merge_method: str = "merge",
    ) -> str:
        enforce_merge_commit_only(merge_method)
        self._gh(["pr", "ready", str(pr_number), "--repo", github_repo])
        self._gh(
            [
                "pr",
                "merge",
                str(pr_number),
                "--repo",
                github_repo,
                "--merge",
                "--match-head-commit",
                head_sha,
            ]
        )
        return head_sha


class LocalBareRepoDeliveryTransport:
    """Deterministic local Git bare-remote delivery adapter for offline integration testing.

    Performs a real `git merge --no-ff` merge commit onto `base_branch` in a temporary clone and
    pushes it to the bare origin repository, enforcing `head_sha` and `merge_method == 'merge'`.
    """

    def __init__(self, repo_paths: dict[str, Path]) -> None:
        self._repo_paths = repo_paths
        self._next_issue = 1
        self._next_pr = 1
        self._prs: dict[int, tuple[str, str, str]] = {}
        self.merged_prs: list[tuple[int, str, str]] = []

    def ensure_issue(self, *, github_repo: str, title: str, body: str) -> int:
        _ = (github_repo, title, body)
        num = self._next_issue
        self._next_issue += 1
        return num

    def open_draft_pr(
        self,
        *,
        github_repo: str,
        base_branch: str,
        head_branch: str,
        title: str,
        issue_number: int,
    ) -> int:
        _ = (title, issue_number)
        num = self._next_pr
        self._next_pr += 1
        self._prs[num] = (github_repo, base_branch, head_branch)
        return num

    def merge_pr(
        self,
        *,
        github_repo: str,
        pr_number: int,
        head_sha: str,
        merge_method: str = "merge",
    ) -> str:
        enforce_merge_commit_only(merge_method)
        pr_info = self._prs.get(pr_number)
        if pr_info is None or pr_info[0] != github_repo:
            raise DeliveryError(f"unknown PR #{pr_number} for {github_repo}")
        _, base_branch, head_branch = pr_info
        bare_repo = self._repo_paths[github_repo]

        with tempfile.TemporaryDirectory(prefix="bureau-merge-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            subprocess.run(
                ["git", "clone", str(bare_repo), str(tmp_path / "clone")],
                check=True,
                capture_output=True,
                text=True,
            )
            clone_dir = tmp_path / "clone"
            subprocess.run(
                ["git", "config", "user.name", "Bureau Merger"],
                cwd=str(clone_dir),
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.email", "merger@bureau.invalid"],
                cwd=str(clone_dir),
                check=True,
            )
            subprocess.run(
                ["git", "fetch", "origin", head_branch],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            )
            remote_head = subprocess.run(
                ["git", "rev-parse", "FETCH_HEAD"],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            if remote_head != head_sha:
                raise DeliveryError(
                    f"remote PR head {remote_head} does not match approved HEAD {head_sha}"
                )
            subprocess.run(
                ["git", "checkout", base_branch],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [
                    "git",
                    "merge",
                    "--no-ff",
                    "-m",
                    f"Merge pull request #{pr_number} ({head_branch})",
                    head_sha,
                ],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            )
            merge_sha = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            subprocess.run(
                ["git", "push", "origin", f"HEAD:refs/heads/{base_branch}"],
                cwd=str(clone_dir),
                check=True,
                capture_output=True,
                text=True,
            )
        self.merged_prs.append((pr_number, merge_method, merge_sha))
        return merge_sha
