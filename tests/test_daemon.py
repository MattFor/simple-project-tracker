import io
import os
import shutil
import signal
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

from tests.helpers import Patcher, make_settings
from tracker.core import identity
from tracker.core.daemon import merge_scan, run, update_database
from tracker.core.discovery import find_projects
from tracker.core.models import Project, Projects, archive, new_project


def build(root: Path, *names: str) -> None:
	for name in names:
		(root / name / ".git").mkdir(parents=True)
		_ = (root / name / "main.py").write_text("print()\n")


def test_a_scan_refreshes_timestamps_without_touching_edits(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()

	found = find_projects(str(tmp_path), settings)

	data: Projects = {}

	_ = merge_scan(data, [tmp_path], found, True, settings)

	alpha = str(tmp_path / "alpha")

	data[alpha]["status"] = "shelf"
	data[alpha]["note"] = "mine"

	result = merge_scan(data, [tmp_path], found, True, settings)

	assert not result.added and not result.removed
	assert not result.changed
	assert data[alpha]["status"] == "shelf"
	assert data[alpha].get("note") == "mine"


def test_a_scan_never_moves_last_touched_back(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	alpha = str(tmp_path / "alpha")
	scanned = data[alpha]["last_touched"]

	# another machine saw a newer file in it
	data[alpha]["last_touched"] = "2999-01-01 00:00:00"

	_ = merge_scan(data, [tmp_path], found, True, settings)
	result = merge_scan(data, [tmp_path], found, True, settings)

	assert data[alpha]["last_touched"] == "2999-01-01 00:00:00"
	assert not result.changed

	data[alpha]["last_touched"] = "unknown"

	_ = merge_scan(data, [tmp_path], found, True, settings)

	assert data[alpha]["last_touched"] == scanned


def test_a_rescan_into_the_database_never_moves_last_touched_back(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	alpha = str(tmp_path / "alpha")

	data = find_projects(str(tmp_path), settings)
	data[alpha]["last_touched"] = "2999-01-01 00:00:00"

	_ = find_projects(str(tmp_path), settings, data)

	assert data[alpha]["last_touched"] == "2999-01-01 00:00:00"


def test_a_scan_never_resurrects_what_the_database_no_longer_has(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	alpha = str(tmp_path / "alpha")

	data[alpha]["note"] = "written before the removal"

	del data[alpha]

	result = merge_scan(data, [tmp_path], found, True, settings)

	assert result.added == [alpha]
	assert data[alpha].get("note", "") == ""


def test_a_vanished_project_is_archived_once(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	result = merge_scan(data, [tmp_path], {}, True, settings)

	alpha = str(tmp_path / "alpha")

	assert result.changed
	assert result.removed == [alpha]
	assert data[alpha].get("archived") is True

	result = merge_scan(data, [tmp_path], {}, True, settings)

	assert not result.removed
	assert not result.changed


def test_an_excluded_project_is_left_alone_by_the_daemon(tmp_path: Path):
	settings = make_settings(scan__exclude=[str(tmp_path / "alpha")])

	alpha = str(tmp_path / "alpha")

	data: Projects = {alpha: new_project(alpha, status="shelf", project_id=1)}

	result = merge_scan(data, [tmp_path], {}, True, settings)

	assert not result.changed and not result.added and not result.removed
	assert alpha in data


def test_a_scan_labels_only_what_it_scanned(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings(projects__auto_status=True)

	outside = "/code/outside"

	data: Projects = {outside: new_project(outside, status="unknown", project_id=9)}

	_ = merge_scan(data, [tmp_path], find_projects(str(tmp_path), settings), True, settings)

	alpha = str(tmp_path / "alpha")

	assert data[alpha]["status"] == "dev"
	assert data[outside]["status"] == "unknown"


def test_the_stray_hunt_only_looks_at_this_user():
	import os
	import subprocess

	from tracker.core.daemon import find_stray_daemons

	if sys.platform == "win32":
		assert find_stray_daemons() == []  # no pgrep there
		return

	calls: list[list[str]] = []

	original = subprocess.run

	def record(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
		calls.append(command)

		return original(["true"], capture_output=True, text=True, check=False)

	subprocess.run = record

	try:
		_ = find_stray_daemons()
	finally:
		subprocess.run = original

	assert calls and calls[0][:3] == ["pgrep", "-u", str(os.getuid())]


#
# An umbrella repository must not override the scan
#


def test_a_repository_at_the_scan_root_does_not_hide_what_is_under_it(tmp_path: Path):
	build(tmp_path, "alpha", "beta")

	settings = make_settings(scan__stop_at_project=True)

	assert len(find_projects(str(tmp_path), settings)) == 2

	(tmp_path / ".git").mkdir()

	found = find_projects(str(tmp_path), settings)

	assert str(tmp_path / "alpha") in found
	assert str(tmp_path / "beta") in found


def test_stopping_at_a_project_still_skips_a_repository_nested_inside_one(
	tmp_path: Path,
):
	build(tmp_path, "alpha")

	(tmp_path / "alpha" / "lib" / "vendored" / ".git").mkdir(parents=True)
	(tmp_path / ".git").mkdir()

	found = find_projects(str(tmp_path), make_settings(scan__stop_at_project=True))

	assert str(tmp_path / "alpha") in found
	assert str(tmp_path / "alpha" / "lib" / "vendored") not in found


def test_a_rescan_restores_a_project_that_was_wrongly_marked_deleted(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	data = find_projects(str(tmp_path), settings)

	alpha = str(tmp_path / "alpha")

	data[alpha]["note"] = "mine"
	archive(data[alpha], "2026-08-24 18:21:30")

	assert data[alpha].get("archived") is True

	_ = find_projects(str(tmp_path), settings, data)

	assert data[alpha].get("archived") is False
	assert data[alpha].get("note") == "mine"


#
# The brake on a scan that loses everything at once
#


def test_a_scan_that_loses_almost_everything_is_refused(tmp_path: Path):
	names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta")

	build(tmp_path, *names)

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	result = merge_scan(data, [tmp_path], {}, True, settings)

	assert result.removed == []
	assert len(result.blocked) == len(names)
	assert not any(project.get("archived", False) for project in data.values())
	assert all("[DELETED]" not in project.get("note", "") for project in data.values())


def test_losing_a_believable_share_of_the_projects_still_archives_them(tmp_path: Path):
	names = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta")

	build(tmp_path, *names)

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	survivors = [str(tmp_path / name) for name in names[:5]]
	kept = {path: found[path] for path in survivors}

	result = merge_scan(data, [tmp_path], kept, True, settings)

	assert len(result.removed) == 3
	assert not result.blocked
	assert not data[survivors[0]].get("archived", False)
	assert data[str(tmp_path / names[-1])].get("archived") is True


def test_a_single_deletion_is_never_blocked_however_small_the_database(
	tmp_path: Path,
):
	build(tmp_path, "alpha", "beta")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	alpha = str(tmp_path / "alpha")
	result = merge_scan(data, [tmp_path], {alpha: found[alpha]}, True, settings)

	assert result.removed == [str(tmp_path / "beta")]
	assert not result.blocked


def test_the_brake_can_be_lifted(tmp_path: Path):
	build(tmp_path, "alpha", "beta", "gamma", "delta")

	settings = make_settings(scan__vanish_limit=100)
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}
	_ = merge_scan(data, [tmp_path], found, True, settings)

	result = merge_scan(data, [tmp_path], {}, True, settings)

	assert len(result.removed) == 4
	assert not result.blocked


#
# A database two machines share
#


def elsewhere(*projects: Project) -> None:
	for project in projects:
		project["seen"] = ["someothermachine"]


def test_a_project_only_the_other_machine_has_is_left_alone(tmp_path: Path):
	build(tmp_path, "alpha")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	only_there = str(tmp_path / "beta")

	data: Projects = {only_there: new_project(only_there, status="dev", note="theirs", project_id=2)}

	elsewhere(data[only_there])

	result = merge_scan(data, [tmp_path], found, True, settings)

	assert not result.removed
	assert not data[only_there].get("archived", False)
	assert data[only_there].get("note") == "theirs"


def test_losing_a_project_the_other_machine_still_has_does_not_bury_it(
	tmp_path: Path,
):
	build(tmp_path, "alpha", "beta")

	settings = make_settings()
	found = find_projects(str(tmp_path), settings)

	data: Projects = {}

	_ = merge_scan(data, [tmp_path], found, True, settings)

	beta = str(tmp_path / "beta")

	data[beta]["seen"] = sorted([*data[beta].get("seen", []), "someothermachine"])

	shutil.rmtree(tmp_path / "beta")

	result = merge_scan(data, [tmp_path], find_projects(str(tmp_path), settings), True, settings)

	assert not result.removed
	assert not data[beta].get("archived", False)
	assert data[beta].get("seen") == ["someothermachine"]


def test_the_last_machine_to_lose_it_is_the_one_that_buries_it(tmp_path: Path):
	build(tmp_path, "alpha", "beta")

	settings = make_settings(scan__vanish_limit=100)

	data: Projects = {}

	_ = merge_scan(data, [tmp_path], find_projects(str(tmp_path), settings), True, settings)

	beta = str(tmp_path / "beta")

	shutil.rmtree(tmp_path / "beta")

	result = merge_scan(data, [tmp_path], find_projects(str(tmp_path), settings), True, settings)

	assert result.removed == [beta]
	assert data[beta].get("archived")


def test_two_daemons_on_one_database_stop_saving_once_they_agree(tmp_path: Path):
	build(tmp_path / "code", "alpha")

	database = tmp_path / "data.json"
	alpha = tmp_path / "code" / "alpha" / "main.py"

	os.environ["TRACKER_DATA"] = str(database)

	def scan(machine: str, touched: int) -> None:
		os.environ["XDG_STATE_HOME"] = str(tmp_path / machine)
		identity.machine_id.cache_clear()

		# each machine sees its own file times
		os.utime(alpha, (touched, touched))

		_ = update_database([str(tmp_path / "code")], True, make_settings())

	try:
		scan("pc", 1_760_000_000)
		scan("laptop", 1_750_000_000)

		saved = database.stat()

		for _ in range(3):
			scan("pc", 1_760_000_000)
			scan("laptop", 1_750_000_000)

		after = database.stat()
	finally:
		identity.machine_id.cache_clear()

	assert (after.st_ino, after.st_mtime_ns) == (saved.st_ino, saved.st_mtime_ns)


def test_the_daemon_outlives_a_database_it_cannot_read(tmp_path: Path, monkeypatch: Patcher):
	database = tmp_path / "data.json"
	database.mkdir()

	os.environ["TRACKER_DATA"] = str(database)
	os.environ["XDG_STATE_HOME"] = str(tmp_path / "state")

	def stop(_: float) -> None:
		raise KeyboardInterrupt

	# The nap after the first scan
	monkeypatch.setattr(time, "sleep", stop)

	handlers = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
	said = io.StringIO()

	try:
		with redirect_stdout(said):
			assert run(make_settings(daemon__paths=[str(tmp_path / "code")])) == 0
	finally:
		for number, handler in handlers.items():
			_ = signal.signal(number, handler)

	assert "trying again on the next scan" in said.getvalue()
	assert sorted(path.name for path in tmp_path.glob("data.json*")) == ["data.json", "data.json.lock"]
