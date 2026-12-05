"""Folds the conflict copies a sync tool leaves beside the database back into it.

When two machines save the synced database at once, Syncthing keeps the losing side as
data.sync-conflict-<date>-<time>-<device>.json. Only what can be proved is merged: the newest
last_touched and last_used, the oldest first_seen, the most uses, every machine in seen, and a
status or note whose edit stamp is newer. Automatic labels are left to the next scan. A copy with
anything else (an entry the database lacks, an edit with no stamp, an archive change) stays for a
person to compare; its provable parts are still merged.
"""

import copy
from dataclasses import dataclass, field
from pathlib import Path

from tracker.config.settings import Settings
from tracker.core.labels import managed_statuses
from tracker.core.models import Project, Projects, normalise
from tracker.core.storage import data_path, local
from tracker.util.files import read_json
from tracker.util.text import earliest, latest

MERGED = ("last_touched", "last_used", "first_seen", "uses", "seen", "status", "note", "edited")
# Each machine sets these again on its next scan.
RESCANNED = ("id", "path", "identity", "fingerprint")


@dataclass
class Folded:
	changed: bool = False
	resolved: list[Path] = field(default_factory=list)
	kept: list[tuple[Path, list[str]]] = field(default_factory=list)


def conflict_copies(database: Path) -> list[Path]:
	return sorted(database.parent.glob(f"{database.stem}.sync-conflict-*{database.suffix}"))


def fold(ours: Project, theirs: Project, settings: Settings) -> bool:
	"""Merges theirs into ours. False when theirs differs in a way only a person can settle."""

	shown: str = settings["display"]["time_format"]
	stamped: str = settings["daemon"]["timestamp_format"]

	for name in ("last_touched", "last_used"):
		if when := latest(ours.get(name), theirs.get(name), shown):
			ours[name] = when

	if first := earliest(ours.get("first_seen"), theirs.get("first_seen"), stamped):
		ours["first_seen"] = first

	if "uses" in ours or "uses" in theirs:
		ours["uses"] = max(ours.get("uses", 0), theirs.get("uses", 0))

	if "seen" in ours or "seen" in theirs:
		ours["seen"] = sorted({*ours.get("seen", []), *theirs.get("seen", [])})

	settled = True
	managed = managed_statuses(settings)
	edited = dict(ours.get("edited") or {})
	other_edited = theirs.get("edited") or {}

	for name in ("status", "note"):
		mine, other = str(ours.get(name, "")), str(theirs.get(name, ""))
		# EDIT_STAMP sorts as text
		when_mine, when_other = edited.get(name, ""), other_edited.get(name, "")
		automatic = name == "status" and mine.lower() in managed and other.lower() in managed

		if when_other > when_mine:
			ours[name] = other
			edited[name] = when_other
		elif mine != other and when_mine == when_other and not automatic:
			# nobody stamped it later; two automatic labels are left to the next scan
			settled = False

	if edited:
		ours["edited"] = edited

	for name in set(ours) | set(theirs):
		if name not in MERGED and name not in RESCANNED and ours.get(name) != theirs.get(name):
			settled = False

	return settled


def fold_conflicts(data: Projects, settings: Settings) -> Folded:
	"""Merges every conflict copy of the database into data. The caller saves, then removes the resolved copies."""

	folded = Folded()
	before = copy.deepcopy(data)

	for path in conflict_copies(data_path(settings)):
		raw, error = read_json(path)

		if error is not None:
			folded.kept.append((path, [f"unreadable ({error})"]))
			continue

		unsettled: list[str] = []

		for key, theirs in local(normalise(raw), settings).items():
			ours = data.get(key)

			if ours is None or not fold(ours, theirs, settings):
				unsettled.append(Path(key).name)

		if unsettled:
			folded.kept.append((path, unsettled))
		else:
			folded.resolved.append(path)

	folded.changed = data != before

	return folded
