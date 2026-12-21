import json
import os
import pickle
import threading
import time
from pathlib import Path
from typing import Any

from tests.helpers import SAMPLE, make_projects, make_settings
from tracker.core.discovery import find_projects, get_last_touched_date
from tracker.core.storage import Unreadable, data_path, load_data, locked, save_data
from tracker.core.todos import load_todos, new_todo, save_todos, todo_path
from tracker.core.undo import restore
from tracker.util.files import load_legacy_pkl, read_json, save_json


def with_data_file(path: Path):
	os.environ["TRACKER_DATA"] = str(path)


def test_save_and_load_round_trip(tmp_path: Path):
	with_data_file(tmp_path / "data.json")

	projects = make_projects(*SAMPLE)

	assert save_data(projects, make_settings())

	loaded = load_data(make_settings())

	assert set(loaded) == set(projects)
	assert loaded["/home/user/code/alpha"]["status"] == "current"
	assert json.loads((tmp_path / "data.json").read_text(encoding="utf-8")) == projects


def test_a_database_out_of_reach_is_left_alone(tmp_path: Path):
	# A folder in its place cannot be read, whoever runs the tests
	database = tmp_path / "data.json"
	database.mkdir()
	with_data_file(database)

	try:
		_ = load_data(make_settings())
	except Unreadable as error:
		assert str(database) in str(error)
	else:
		raise AssertionError("an unreadable database was taken for an empty one")

	assert [path.name for path in tmp_path.iterdir()] == ["data.json"]


def test_temporary_ids_are_never_written(tmp_path: Path):
	with_data_file(tmp_path / "data.json")

	projects = make_projects(*SAMPLE)

	legacy: dict[str, Any] = projects
	legacy["/home/user/code/alpha"]["tid"] = 7

	_ = save_data(projects, make_settings())

	stored, _ = read_json(tmp_path / "data.json")

	assert "tid" not in stored["/home/user/code/alpha"]


def test_a_missing_database_is_simply_empty(tmp_path: Path):
	with_data_file(tmp_path / "absent.json")

	assert load_data(make_settings()) == {}


def test_a_broken_database_is_moved_aside(tmp_path: Path):
	path = tmp_path / "data.json"
	_ = path.write_bytes(b"this is not JSON")

	with_data_file(path)

	assert load_data(make_settings()) == {}
	assert not path.exists()
	assert list(tmp_path.glob("data.json.corrupt-*"))


def test_writes_are_atomic(tmp_path: Path):
	path = tmp_path / "data.json"

	_ = save_json(path, {"a": 1})

	assert [entry.name for entry in tmp_path.iterdir()] == ["data.json"]


def test_writers_take_turns_and_lose_nothing(tmp_path: Path):
	os.environ["TRACKER_TODOS"] = str(tmp_path / "todos.json")
	settings = make_settings()

	def add(first: int) -> None:
		for number in range(first, first + 15):
			with locked(todo_path(settings)):
				todos = load_todos(settings)
				# Long enough for the other writer to load the same list, were it not waiting
				time.sleep(0.002)
				todos[str(number)] = new_todo(f"#{number}", status="todo", todo_id=number)
				_ = save_todos(todos, settings, undoable=False)

	writers = [threading.Thread(target=add, args=(first,)) for first in (1, 101)]

	for writer in writers:
		writer.start()

	for writer in writers:
		writer.join()

	assert len(load_todos(settings)) == 30
	assert (tmp_path / "todos.json.lock").read_bytes() == b""


def test_an_old_pickle_database_moves_to_json_once(tmp_path: Path):
	projects = make_projects(*SAMPLE)
	before = make_projects(*SAMPLE[:1])

	_ = (tmp_path / "data.pkl").write_bytes(pickle.dumps(projects))
	_ = (tmp_path / "data.pkl.undo").write_bytes(pickle.dumps(before))

	# Settings written before JSON still name the .pkl
	with_data_file(tmp_path / "data.pkl")
	settings = make_settings()

	assert data_path(settings) == tmp_path / "data.json"
	assert load_data(settings) == projects

	assert read_json(tmp_path / "data.json") == (projects, None)
	assert read_json(tmp_path / "data.json.undo") == (before, None)
	assert sorted(entry.name for entry in tmp_path.glob("*.pkl*")) == ["data.pkl.migrated", "data.pkl.undo.migrated"]

	# A pickle that turns up later is never read
	_ = (tmp_path / "data.pkl").write_bytes(b"not read")
	assert load_data(settings) == projects

	swapped = restore(settings)

	assert swapped is not None
	assert set(swapped[1]) == set(before)


def test_a_malicious_pickle_is_refused_without_running(tmp_path: Path):
	marker = tmp_path / "ran"

	class Exploit:
		def __reduce__(self) -> tuple[Any, ...]:
			return os.system, (f"touch {marker}",)  # pyright: ignore[reportDeprecated]

	legacy = tmp_path / "data.pkl"
	_ = legacy.write_bytes(pickle.dumps({"/x": Exploit()}))

	data, error = load_legacy_pkl(legacy)

	assert data is None
	assert error is not None and "refused" in error

	with_data_file(tmp_path / "data.json")

	assert load_data(make_settings()) == {}
	assert not marker.exists()
	assert legacy.is_file()
	assert not (tmp_path / "data.json").exists()


def build_tree(root: Path) -> None:
	for name in ("alpha", "beta"):
		project = root / name
		(project / ".git").mkdir(parents=True)
		_ = (project / "main.py").write_text("print()\n")

	nested = root / "beta" / "inner"
	(nested / ".git").mkdir(parents=True)

	plain = root / "not-a-project"
	plain.mkdir()
	_ = (plain / "file.txt").write_text("x")


def test_find_projects_detects_git_directories(tmp_path: Path):
	build_tree(tmp_path)

	found = find_projects(str(tmp_path), make_settings())

	assert {Path(path).name for path in found} == {"alpha", "beta"}


def test_find_projects_can_descend_into_projects(tmp_path: Path):
	build_tree(tmp_path)

	settings = make_settings(scan__stop_at_project=False)

	found = find_projects(str(tmp_path), settings)

	assert "inner" in {Path(path).name for path in found}


def test_find_projects_keeps_existing_entries(tmp_path: Path):
	build_tree(tmp_path)

	settings = make_settings()

	found = find_projects(str(tmp_path), settings)

	alpha = str(tmp_path / "alpha")
	found[alpha]["status"] = "current"
	found[alpha]["note"] = "keep me"

	again = find_projects(str(tmp_path), settings, found)

	assert again[alpha]["status"] == "current"
	assert again[alpha].get("note") == "keep me"


def test_last_touched_survives_a_broken_symlink(tmp_path: Path):
	_ = (tmp_path / "real.txt").write_text("x")
	(tmp_path / "broken").symlink_to(tmp_path / "missing.txt")

	assert get_last_touched_date(str(tmp_path)) is not None


def test_last_touched_skips_ignored_directories(tmp_path: Path):
	old = tmp_path / "src"
	old.mkdir()
	_ = (old / "a.py").write_text("x")
	os.utime(old / "a.py", (1_000_000, 1_000_000))

	noisy = tmp_path / "node_modules"
	noisy.mkdir()
	_ = (noisy / "b.js").write_text("x")

	skipped = get_last_touched_date(str(tmp_path), ["node_modules"])
	included = get_last_touched_date(str(tmp_path))

	assert skipped is not None and included is not None
	assert skipped < included


def test_excluded_projects_are_never_scanned(tmp_path: Path):
	build_tree(tmp_path)

	settings = make_settings(scan__exclude=[str(tmp_path / "alpha")])

	found = find_projects(str(tmp_path), settings)

	assert {Path(path).name for path in found} == {"beta"}


def test_exclusions_accept_globs_and_bare_names(tmp_path: Path):
	build_tree(tmp_path)

	by_name = find_projects(str(tmp_path), make_settings(scan__exclude=["alpha"]))
	by_glob = find_projects(str(tmp_path), make_settings(scan__exclude=["*a"]))

	assert {Path(path).name for path in by_name} == {"beta"}
	assert by_glob == {}
