"""Tests for benchmarks/exp56r_deleaked/scrub.py full-tree and diff modes."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

PKG = Path(__file__).resolve().parents[1]
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

import scrub  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
    )


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.name", "Test Author")
    _git(repo, "config", "user.email", "test" + "@" + "example.invalid")
    return repo


def _commit_file(repo: Path, rel: str, content: str) -> Path:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", f"add {rel}")
    return target


def test_clean_tree_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    at_domain = "@" + "example.com"
    _commit_file(
        repo,
        "README.md",
        f"Clean documentation.\nPlaceholder /home/<user> is allowed.\n{at_domain}\n",
    )
    _commit_file(repo, "src/app.py", "def add(a, b):\n    return a + b\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo)])
    out = capsys.readouterr().out

    assert rc == 0
    assert "scrub_status=CLEAN" in out.splitlines()


def test_tracked_home_path_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    leaked_home = "/home/" + "alice/work/repo"
    _commit_file(repo, "notes.txt", f"line one\npath = {leaked_home}\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo), "--full-tree"])
    out = capsys.readouterr().out

    assert rc == 1
    assert "notes.txt:2: home_path" in out.splitlines()
    assert "scrub_status=DIRTY" in out.splitlines()
    assert "scrub_status=CLEAN" not in out


def test_tracked_tilde_path_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    leaked_tilde = "~" + "/.cache/private"
    _commit_file(repo, "paths.txt", f"{leaked_tilde}\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo)])
    out = capsys.readouterr().out

    assert rc == 1
    assert "paths.txt:1: tilde_path" in out.splitlines()
    assert "scrub_status=DIRTY" in out.splitlines()


def test_tracked_local_username_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    fake_user = "jdoe_workstation"
    monkeypatch.setenv("USER", fake_user)
    _commit_file(repo, "log.txt", f"ok line\nowner={fake_user}\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo)])
    out = capsys.readouterr().out

    assert rc == 1
    assert "log.txt:2: local_username" in out.splitlines()
    assert "scrub_status=DIRTY" in out.splitlines()


def test_tracked_email_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _init_repo(tmp_path)
    leaked_email = "alice" + "@" + "example.com"
    _commit_file(repo, "sub/contact.txt", f"first\nsecond\ncontact: {leaked_email}\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo)])
    out = capsys.readouterr().out

    assert rc == 1
    assert "sub/contact.txt:3: email" in out.splitlines()
    assert "scrub_status=DIRTY" in out.splitlines()


def test_untracked_files_are_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_repo(tmp_path)
    fake_user = "jdoe_workstation"
    monkeypatch.setenv("USER", fake_user)
    _commit_file(repo, "clean.txt", "nothing private here\n")

    leaked = "\n".join(
        [
            "/home/" + "alice/secret",
            "~" + "/.ssh/id_rsa",
            fake_user,
            "alice" + "@" + "example.com",
        ]
    )
    (repo / "untracked.txt").write_text(leaked + "\n", encoding="utf-8")

    rc = scrub.main(["scrub.py", "--repo", str(repo)])
    out = capsys.readouterr().out

    assert rc == 0
    assert out.splitlines() == ["scrub_status=CLEAN"]


def test_diff_mode_handles_column0_markers_without_false_positives(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A line starting with '@' + 'example.com' has no local part and is NOT an email.
    # In unified diff format, '+' and '-' column-0 markers must be stripped so
    # leading markers before an '@' domain are not misread as email addresses.
    at_domain = "@" + "example.com"
    removed_email = "old" + at_domain
    diff_text = "\n".join(
        [
            "diff --git a/doc.txt b/doc.txt",
            "index 1111111..2222222 100644",
            "--- a/doc.txt",
            "+++ b/doc.txt",
            "@@ -1,3 +1,3 @@",
            f" {at_domain}",
            f"-{removed_email}",
            f"-{at_domain}",
            f"+{at_domain}",
            " clean context line",
        ]
    )
    diff_file = tmp_path / "clean.diff"
    diff_file.write_text(diff_text + "\n", encoding="utf-8")

    rc = scrub.main(["scrub.py", "--diff-file", str(diff_file)])
    out = capsys.readouterr().out

    assert rc == 0
    assert "scrub_diff_status=CLEAN" in out.splitlines()
    assert "scrub_status=CLEAN" not in out


def test_diff_mode_flags_added_and_context_leaks_with_line_numbers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    leaked_email = "bob" + "@" + "example.com"
    leaked_tilde = "~" + "/private/key"
    leaked_home = "/home/" + "bob/src"
    diff_text = "\n".join(
        [
            "diff --git a/cfg.txt b/cfg.txt",
            "index 1111111..2222222 100644",
            "--- a/cfg.txt",
            "+++ b/cfg.txt",
            "@@ -10,3 +10,5 @@",
            f" {leaked_home}",
            "-removed line",
            f"+{leaked_tilde}",
            f"+{leaked_email}",
            " trailing clean line",
        ]
    )
    diff_file = tmp_path / "dirty.diff"
    diff_file.write_text(diff_text + "\n", encoding="utf-8")

    rc = scrub.main(["scrub.py", "--diff-file", str(diff_file)])
    lines = capsys.readouterr().out.splitlines()

    assert rc == 1
    assert "cfg.txt:10: home_path" in lines
    assert "cfg.txt:11: tilde_path" in lines
    assert "cfg.txt:12: email" in lines
    assert "scrub_diff_status=DIRTY" in lines


def test_git_diff_cli_mode_against_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    target = _commit_file(repo, "app.py", "x = 1\n")
    leaked_home = "/home/" + "carol/data"
    target.write_text(f"x = 1\npath = '{leaked_home}'\n", encoding="utf-8")

    rc = scrub.main(["scrub.py", "--repo", str(repo), "--diff"])
    lines = capsys.readouterr().out.splitlines()

    assert rc == 1
    assert "app.py:2: home_path" in lines
    assert "scrub_diff_status=DIRTY" in lines


def test_allowlist_suppresses_only_listed_rule_and_can_be_disabled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _init_repo(tmp_path)
    leaked_tilde = "~" + "/starship/engine"
    leaked_home = "/home/" + "alice/private"
    allow_rel = "benchmarks/exp62_external_yardstick/cases.jsonl"
    _commit_file(repo, allow_rel, f"ok {leaked_tilde}\n")

    rc = scrub.main(["scrub.py", "--repo", str(repo), "--full-tree"])
    out = capsys.readouterr().out
    assert rc == 0
    assert out.splitlines() == ["scrub_status=CLEAN"]

    # Disabling the allowlist surfaces the underlying finding.
    rc_no = scrub.main(["scrub.py", "--repo", str(repo), "--full-tree", "--no-allowlist"])
    out_no = capsys.readouterr().out.splitlines()
    assert rc_no == 1
    assert f"{allow_rel}:1: tilde_path" in out_no
    assert "scrub_status=DIRTY" in out_no

    # A non-allowlisted rule on the same file still fails even with allowlist enabled.
    _commit_file(repo, allow_rel, f"ok {leaked_tilde}\nbad {leaked_home}\n")
    rc_other = scrub.main(["scrub.py", "--repo", str(repo), "--full-tree"])
    out_other = capsys.readouterr().out.splitlines()
    assert rc_other == 1
    assert f"{allow_rel}:2: home_path" in out_other
    assert f"{allow_rel}:1: tilde_path" not in out_other
    assert "scrub_status=DIRTY" in out_other
