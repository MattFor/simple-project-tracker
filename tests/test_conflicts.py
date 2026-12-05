import json
import os
from pathlib import Path
from typing import Any

from tests.helpers import make_settings
from tracker.core.conflicts import fold_conflicts
from tracker.core.daemon import update_database
from tracker.core.models import Projects, new_project, normalise, set_field
from tracker.core.storage import load_data, save_data

ALPHA = "/home/user/code/alpha"


def database(tmp_path: Path, **fields: Any) -> Projects:
	os.environ["TRACKER_DATA"] = str(tmp_path / "data.json")

	project = new_project(ALPHA, status="shelf", last_touched="2026-12-01 10:00:00", note="mine", project_id=1)
	project.update(fields)  # pyright: ignore[reportCallIssue, reportArgumentType]

	data: Projects = {ALPHA: project}

	assert save_data(data, make_settings())

	return load_data(make_settings())


def conflict(tmp_path: Path, name: str = "20261205-113022-ABCDEFG", **fields: Any) -> Path:
	entry = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))[ALPHA] | fields
	path = tmp_path / f"data.sync-conflict-{name}.json"

	_ = path.write_text(json.dumps({ALPHA: entry}), encoding="utf-8")

	return path


def test_stamps_from_both_sides_merge_and_the_copy_is_resolved(tmp_path: Path):
	data = database(tmp_path, seen=["pc"], uses=2, first_seen="2026-11-01 09:00:00")
	copy = conflict(
		tmp_path, last_touched="2026-12-04 08:00:00", seen=["laptop"], uses=5, first_seen="2026-10-01 09:00:00"
	)

	folded = fold_conflicts(data, make_settings())

	assert folded.resolved == [copy] and not folded.kept and folded.changed
	assert data[ALPHA]["last_touched"] == "2026-12-04 08:00:00"
	assert data[ALPHA].get("seen") == ["laptop", "pc"]
	assert data[ALPHA].get("uses") == 5
	assert data[ALPHA].get("first_seen") == "2026-10-01 09:00:00"


def test_an_unknown_time_never_beats_a_date(tmp_path: Path):
	data = database(tmp_path)
	_ = conflict(tmp_path, last_touched="unknown")

	_ = fold_conflicts(data, make_settings())

	assert data[ALPHA]["last_touched"] == "2026-12-01 10:00:00"


def test_the_later_stamped_edit_wins_on_either_side(tmp_path: Path):
	data = database(tmp_path, edited={"note": "2026-12-05 10:00:00"})
	_ = conflict(tmp_path, note="theirs, later", status="blocked", edited={"note": "2026-12-05 11:00:00"})

	folded = fold_conflicts(data, make_settings())

	assert data[ALPHA].get("note") == "theirs, later"
	# the copy's status was never stamped, ours is no automatic label: a person decides
	assert data[ALPHA]["status"] == "shelf"
	assert folded.kept and folded.kept[0][1] == ["alpha"]

	data = database(tmp_path, edited={"note": "2026-12-05 12:00:00"})
	_ = conflict(tmp_path, note="theirs, older", edited={"note": "2026-12-05 11:00:00"})

	folded = fold_conflicts(data, make_settings())

	assert data[ALPHA].get("note") == "mine" and not folded.kept


def test_two_automatic_labels_are_left_to_the_next_scan(tmp_path: Path):
	settings = make_settings()
	default = str(settings["projects"]["default_status"])

	data = database(tmp_path, status=default)
	_ = conflict(tmp_path, status="unknown")

	folded = fold_conflicts(data, settings)

	assert not folded.kept and data[ALPHA]["status"] == default


def test_a_copy_with_an_entry_the_database_lacks_is_kept(tmp_path: Path):
	data = database(tmp_path)
	copy = conflict(tmp_path)
	entries = json.loads(copy.read_text(encoding="utf-8"))
	entries["/home/user/code/beta"] = dict(entries[ALPHA], path="/home/user/code/beta", id=2)
	_ = copy.write_text(json.dumps(entries), encoding="utf-8")

	folded = fold_conflicts(data, make_settings())

	assert folded.kept == [(copy, ["beta"])] and "/home/user/code/beta" not in data


def test_the_daemon_removes_a_resolved_copy_after_saving_and_keeps_the_rest(tmp_path: Path):
	_ = database(tmp_path)
	resolved = conflict(tmp_path, last_touched="2026-12-04 08:00:00")
	kept = conflict(tmp_path, name="20261205-113321-ABCDEFG", archived=True)
	unreadable = tmp_path / "data.sync-conflict-20261205-113421-ABCDEFG.json"
	_ = unreadable.write_text("{", encoding="utf-8")

	_, result = update_database([], False, make_settings())

	assert not resolved.exists() and kept.exists() and unreadable.exists()
	assert result.folded == [resolved.name]
	assert [name for name, _ in result.kept] == [kept.name, unreadable.name]
	assert load_data(make_settings())[ALPHA]["last_touched"] == "2026-12-04 08:00:00"


def test_editing_a_status_or_note_stamps_it_and_bad_stamps_are_dropped():
	project = new_project(ALPHA, status="shelf")

	set_field(project, "note", "new")

	assert set(project.get("edited", {})) == {"note"}

	entries: dict[str, Any] = {ALPHA: dict(project, edited="not a table")}

	assert normalise(entries)[ALPHA].get("edited") == {}
