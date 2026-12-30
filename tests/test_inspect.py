import io
import os
import shlex
import shutil
import subprocess
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tests.helpers import Patcher, make_projects, make_settings
from tracker.core import identity, inspect
from tracker.core.daemon import update_database
from tracker.core.inspect import git_info, writable_elsewhere
from tracker.core.models import new_project
from tracker.ui.details import print_details


def git(repo: Path, *args: str) -> None:
	_ = subprocess.run(
		["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(repo), *args],
		check=True,
		capture_output=True,
	)


def hostile(repo: Path, marker: Path) -> Path:
	"""A repository whose own config runs a command on git status, as one planted by another device would."""

	if not shutil.which("git"):
		pytest.skip("no git")

	repo.mkdir(parents=True)

	git(repo, "init", "-q")
	_ = (repo / "a.txt").write_text("one\n", encoding="utf-8")
	_ = (repo / ".gitattributes").write_text("* filter=planted\n", encoding="utf-8")
	git(repo, "add", ".")
	git(repo, "commit", "-q", "-m", "first")

	# same size, new time: status has to read the file, through the filter
	_ = (repo / "a.txt").write_text("two\n", encoding="utf-8")
	os.utime(repo / "a.txt", (2_000_000_000, 2_000_000_000))

	command = f"touch {shlex.quote(str(marker))}"

	git(repo, "config", "core.fsmonitor", f"{command}; false #")
	git(repo, "config", "filter.planted.clean", f"{command}; cat")

	return repo


def details(path: Path) -> str:
	stream = io.StringIO()
	project = make_projects((str(path), "dev", "2026-01-05 10:00:00", ""))[str(path)]

	with redirect_stdout(stream):
		print_details(str(path), project, make_settings(), 1)

	return stream.getvalue()


def test_a_synced_folder_and_everything_below_it_is_writable_elsewhere(tmp_path: Path):
	(tmp_path / "sync" / ".stfolder").mkdir(parents=True)
	(tmp_path / "sync" / "deep" / "er").mkdir(parents=True)
	(tmp_path / "home" / "code").mkdir(parents=True)
	(tmp_path / "home" / "link").symlink_to(tmp_path / "sync" / "deep")

	assert writable_elsewhere(str(tmp_path / "sync"))
	assert writable_elsewhere(str(tmp_path / "sync" / "deep" / "er"))
	assert writable_elsewhere(str(tmp_path / "sync" / "not-made-yet"))
	assert writable_elsewhere(str(tmp_path / "home" / "link"))
	assert writable_elsewhere(str(tmp_path / "home" / "code" / ".." / ".." / "sync" / "deep"))

	assert not writable_elsewhere(str(tmp_path / "home" / "code"))


def test_android_shared_storage_is_writable_elsewhere_on_android_only(tmp_path: Path, monkeypatch: Patcher):
	shared = tmp_path / "storage"
	(shared / "emulated" / "0" / "repo").mkdir(parents=True)
	(tmp_path / "private" / "repo").mkdir(parents=True)

	monkeypatch.setattr(inspect, "ANDROID_SHARED", (shared,))

	monkeypatch.setattr(inspect, "on_android", lambda: True)

	assert writable_elsewhere(str(shared / "emulated" / "0" / "repo"))
	assert not writable_elsewhere(str(tmp_path / "private" / "repo"))

	monkeypatch.setattr(inspect, "on_android", lambda: False)

	assert not writable_elsewhere(str(shared / "emulated" / "0" / "repo"))


def test_info_runs_nothing_from_a_repository_in_a_synced_folder(tmp_path: Path):
	marker = tmp_path / "ran"

	(tmp_path / "sync" / ".stfolder").mkdir(parents=True)
	repo = hostile(tmp_path / "sync" / "planted", marker)

	git_info.cache_clear()

	text = details(repo)

	assert not marker.exists()
	assert "Git" not in text
	assert git_info(str(repo)) is None


def test_the_daemon_runs_no_git_in_a_synced_folder(tmp_path: Path, monkeypatch: Patcher):
	marker = tmp_path / "ran"

	(tmp_path / "sync" / ".stfolder").mkdir(parents=True)
	repo = hostile(tmp_path / "sync" / "planted", marker)

	os.environ["TRACKER_DATA"] = str(tmp_path / "data.json")

	calls: list[list[str]] = []
	original = subprocess.run

	def record(command: list[str], **options: Any) -> Any:
		calls.append(command)

		return original(command, **options)

	monkeypatch.setattr(subprocess, "run", record)
	identity.fingerprint_of.cache_clear()

	data, _ = update_database([str(tmp_path / "sync")], True, make_settings())

	assert str(repo) in data
	assert not data[str(repo)].get("fingerprint")
	assert not [command for command in calls if command[:1] == ["git"]]
	assert not marker.exists()


def test_a_fingerprinted_project_in_a_synced_folder_is_never_taken_for_gone(tmp_path: Path):
	marker = tmp_path / "ran"

	(tmp_path / "sync" / ".stfolder").mkdir(parents=True)
	repo = hostile(tmp_path / "sync" / "planted", marker)

	# recorded before git was refused there, by the other machine
	project = new_project(
		str(repo), status="dev", project_id=1, identity="othermachine:1:2", fingerprint="git:" + "a" * 40
	)

	identity.fingerprint_of.cache_clear()

	assert not identity.vanished(str(repo), project)
	assert identity.vanished(str(tmp_path / "sync" / "gone"), project)
	assert not marker.exists()


def test_git_state_still_shows_outside_synced_folders_with_no_program_run(tmp_path: Path):
	marker = tmp_path / "ran"
	repo = hostile(tmp_path / "code" / "mine", marker)

	# a filter outside a synced folder is the owner's own; leave the hook the flags switch off
	git(repo, "config", "--unset", "filter.planted.clean")

	git_info.cache_clear()

	info = git_info(str(repo))

	assert info is not None and info.commits == 1
	assert "Git" in details(repo)
	assert not marker.exists()


def test_an_unstaged_change_in_the_first_file_is_not_counted_as_staged(tmp_path: Path):
	if not shutil.which("git"):
		pytest.skip("no git")

	repo = tmp_path / "repo"
	repo.mkdir()
	git(repo, "init", "-q")
	_ = (repo / "a.txt").write_text("one\n", encoding="utf-8")
	_ = (repo / "b.txt").write_text("one\n", encoding="utf-8")
	git(repo, "add", ".")
	git(repo, "commit", "-q", "-m", "first")
	_ = (repo / "a.txt").write_text("two\n", encoding="utf-8")
	_ = (repo / "b.txt").write_text("two\n", encoding="utf-8")
	git(repo, "add", "b.txt")
	_ = (repo / "c.txt").write_text("new\n", encoding="utf-8")

	git_info.cache_clear()
	info = git_info(str(repo))

	assert info is not None
	assert (info.staged, info.modified, info.untracked) == (1, 1, 1)


def test_a_commit_from_another_time_zone_has_the_local_time(tmp_path: Path, monkeypatch: Patcher):
	if not shutil.which("git"):
		pytest.skip("no git")

	repo = tmp_path / "repo"
	repo.mkdir()
	monkeypatch.setenv("GIT_COMMITTER_DATE", "1767000000 +1345")
	git(repo, "init", "-q")
	git(repo, "commit", "-q", "--allow-empty", "-m", "first")

	git_info.cache_clear()
	info = git_info(str(repo))

	assert info is not None
	assert info.committed == datetime.fromtimestamp(1767000000)


def test_a_repository_cannot_send_its_own_escape_codes_to_the_terminal(tmp_path: Path):
	if not shutil.which("git"):
		pytest.skip("no git")

	repo = tmp_path / "alpha"
	repo.mkdir()

	git(repo, "init", "-q")
	_ = (repo / "package.json").write_text('{"name": "na\\u001b]52;c;eA==\\u0007me"}', encoding="utf-8")
	git(repo, "add", ".")
	git(repo, "commit", "-q", "-m", "sub\x1b]52;c;eA==\x07ject")

	text = details(repo)

	assert "sub]52;c;eA==ject" in text
	assert "na]52;c;eA==me" in text
	assert "\x07" not in text and "\x1b]" not in text
