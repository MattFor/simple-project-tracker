import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from tracker.util.files import load_toml
from tracker.util.text import printable

GIT_TIMEOUT = 5

# Syncthing keeps this in the root of every folder it shares
SYNC_MARKERS = (".stfolder",)

# Android's shared storage, which every app with storage access can write
ANDROID_SHARED = (Path("/storage"), Path("/sdcard"), Path("/mnt"))

# Repository config that names a program these read-only commands would run
SAFE_CONFIG = ("core.fsmonitor=false", "core.hooksPath=/dev/null", "log.showSignature=false")


#
# Trust
#


def on_android() -> bool:
	return sys.platform == "android" or bool(os.environ.get("ANDROID_ROOT"))


def writable_elsewhere(path: str) -> bool:
	"""Another device or app can write here, so its git config could run anything."""

	try:
		resolved = Path(os.path.expanduser(path)).resolve()
	except (OSError, RuntimeError):
		return True

	if on_android() and any(resolved.is_relative_to(root) for root in ANDROID_SHARED):
		return True

	return any((directory / marker).exists() for directory in (resolved, *resolved.parents) for marker in SYNC_MARKERS)


#
# Git
#


@dataclass
class GitInfo:
	branch: str = ""
	remote: str = ""
	commit: str = ""
	subject: str = ""
	committed: datetime | None = None
	commits: int = 0
	modified: int = 0
	untracked: int = 0
	staged: int = 0
	detached: bool = False

	@property
	def clean(self) -> bool:
		return not (self.modified or self.untracked or self.staged)


def git_output(path: str, *arguments: str) -> str | None:
	if writable_elsewhere(path):
		return None

	options = [part for setting in SAFE_CONFIG for part in ("-c", setting)]

	try:
		result = subprocess.run(
			["git", "--no-optional-locks", *options, "-C", path, *arguments],
			capture_output=True,
			encoding="utf-8",
			errors="replace",
			timeout=GIT_TIMEOUT,
			check=False,
		)
	except (OSError, subprocess.SubprocessError):
		return None

	if result.returncode != 0:
		return None

	return result.stdout.strip()


@lru_cache(maxsize=256)
def git_info(path: str) -> GitInfo | None:
	if not shutil.which("git") or not os.path.isdir(path):
		return None

	if git_output(path, "rev-parse", "--is-inside-work-tree") != "true":
		return None

	info = GitInfo()

	branch = git_output(path, "branch", "--show-current") or ""

	if not branch:
		branch = git_output(path, "rev-parse", "--abbrev-ref", "HEAD") or ""

	if branch == "HEAD":
		info.detached = True
		branch = git_output(path, "rev-parse", "--short", "HEAD") or "detached"

	info.branch = branch

	info.remote = printable(git_output(path, "remote", "get-url", "origin") or "")

	last = git_output(path, "log", "-1", "--format=%h%x1f%s%x1f%cI")

	if last:
		parts = last.split("\x1f")

		if len(parts) == 3:
			info.commit, info.subject, stamp = parts[0], printable(parts[1]), parts[2]

			try:
				info.committed = datetime.fromisoformat(stamp).astimezone().replace(tzinfo=None)
			except ValueError:
				info.committed = None

	count = git_output(path, "rev-list", "--count", "HEAD")

	if count and count.isdigit():
		info.commits = int(count)

	# v2 marks a clean column with ".", so the strip in git_output cannot shift the first line
	status = git_output(path, "status", "--porcelain=v2")

	if status:
		for line in status.splitlines():
			if line.startswith("?"):
				info.untracked += 1
				continue

			if line[:1] not in ("1", "2", "u"):
				continue

			if line[2:3] != ".":
				info.staged += 1

			if line[3:4] != ".":
				info.modified += 1

	return info


@dataclass
class Branch:
	name: str
	commit: str
	subject: str
	committed: datetime | None = None


@lru_cache(maxsize=256)
def git_branches(path: str, *, remote: bool = False) -> tuple[Branch, ...]:
	listed = git_output(
		path,
		"for-each-ref",
		"--sort=-committerdate",
		# Not last, strip() would take an empty one for whitespace
		"--format=%(refname:short)%1f%(symref)%1f%(objectname:short)%1f%(subject)%1f%(committerdate:iso-strict)",
		"refs/heads",
		*(["refs/remotes"] if remote else []),
	)
	branches: list[Branch] = []

	for line in (listed or "").splitlines():
		parts = line.split("\x1f")

		# origin/HEAD only points at another branch
		if len(parts) != 5 or parts[1]:
			continue

		name, _, commit, subject, stamp = parts

		try:
			committed = datetime.fromisoformat(stamp).astimezone().replace(tzinfo=None)
		except ValueError:
			committed = None

		branches.append(Branch(name, commit, printable(subject), committed))

	return tuple(branches)


#
# Manifests
#


@dataclass
class Manifest:
	language: str
	source: str
	name: str = ""
	version: str = ""

	def __post_init__(self) -> None:
		self.source, self.name, self.version = map(printable, (self.source, self.name, self.version))


def _read(path: Path, limit: int = 200_000) -> str:
	try:
		return path.read_text(encoding="utf-8", errors="replace")[:limit]
	except OSError:
		return ""


def _search(path: Path, pattern: str) -> str:
	match = re.search(pattern, _read(path), re.MULTILINE)

	return match.group(1).strip() if match else ""


def _python(root: Path) -> Manifest | None:
	pyproject = root / "pyproject.toml"

	if pyproject.is_file():
		data = load_toml(pyproject) or {}

		project = data.get("project")
		tool = data.get("tool")
		poetry = tool.get("poetry") if isinstance(tool, dict) else None

		if not isinstance(project, dict):
			project = {}

		if not isinstance(poetry, dict):
			poetry = {}

		return Manifest(
			language="Python",
			source="pyproject.toml",
			name=str(project.get("name") or poetry.get("name") or ""),
			version=str(project.get("version") or poetry.get("version") or ""),
		)

	for candidate, pattern in (
		("setup.py", r"version\s*=\s*[\"']([^\"']+)[\"']"),
		("setup.cfg", r"^version\s*=\s*(.+)$"),
	):
		path = root / candidate

		if path.is_file():
			return Manifest("Python", candidate, version=_search(path, pattern))

	if (root / "requirements.txt").is_file():
		return Manifest("Python", "requirements.txt")

	return None


def _javascript(root: Path) -> Manifest | None:
	package = root / "package.json"

	if not package.is_file():
		return None

	language = "TypeScript" if (root / "tsconfig.json").is_file() else "JavaScript"

	try:
		data = json.loads(_read(package))
	except (json.JSONDecodeError, ValueError):
		data = {}

	if not isinstance(data, dict):
		data = {}

	return Manifest(
		language=language,
		source="package.json",
		name=str(data.get("name") or ""),
		version=str(data.get("version") or ""),
	)


def _rust(root: Path) -> Manifest | None:
	cargo = root / "Cargo.toml"

	if not cargo.is_file():
		return None

	data = load_toml(cargo) or {}
	package = data.get("package")

	if not isinstance(package, dict):
		package = {}

	return Manifest(
		language="Rust",
		source="Cargo.toml",
		name=str(package.get("name") or ""),
		version=str(package.get("version") or ""),
	)


_SIMPLE: tuple[tuple[str, str, str], ...] = (
	("go.mod", "Go", r"^module\s+(\S+)"),
	("composer.json", "PHP", r"\"version\"\s*:\s*\"([^\"]+)\""),
	("pubspec.yaml", "Dart", r"^version:\s*(\S+)"),
	("mix.exs", "Elixir", r"version:\s*\"([^\"]+)\""),
	("pom.xml", "Java", r"<version>([^<]+)</version>"),
	("build.gradle", "Java", r"^version\s*=?\s*[\"']([^\"']+)[\"']"),
	("build.gradle.kts", "Kotlin", r"^version\s*=\s*[\"']([^\"']+)[\"']"),
	("CMakeLists.txt", "C/C++", r"project\s*\([^)]*VERSION\s+([0-9][^\s)]*)"),
	("Gemfile", "Ruby", r"^ruby\s+[\"']([^\"']+)[\"']"),
	("deno.json", "TypeScript", r"\"version\"\s*:\s*\"([^\"]+)\""),
	("Package.swift", "Swift", ""),
	("Makefile", "Make", ""),
)


@lru_cache(maxsize=512)
def detect_manifest(path: str) -> Manifest | None:
	root = Path(path)

	if not root.is_dir():
		return None

	for detector in (_python, _javascript, _rust):
		manifest = detector(root)

		if manifest is not None:
			return manifest

	for filename, language, pattern in _SIMPLE:
		candidate = root / filename

		if candidate.is_file():
			version = _search(candidate, pattern) if pattern else ""

			if filename == "go.mod":
				return Manifest(language, filename, name=version)

			return Manifest(language, filename, version=version)

	for candidate in root.glob("*.csproj"):
		return Manifest(
			"C#",
			candidate.name,
			version=_search(candidate, r"<Version>([^<]+)</Version>"),
		)

	for candidate in root.glob("*.gemspec"):
		return Manifest(
			"Ruby",
			candidate.name,
			version=_search(candidate, r"version\s*=\s*[\"']([^\"']+)[\"']"),
		)

	return None


#
# Disk usage
#


_LANGUAGE_BY_EXTENSION = {
	".py": "Python",
	".rs": "Rust",
	".go": "Go",
	".js": "JavaScript",
	".mjs": "JavaScript",
	".ts": "TypeScript",
	".tsx": "TypeScript",
	".jsx": "JavaScript",
	".c": "C",
	".h": "C",
	".cpp": "C++",
	".cc": "C++",
	".hpp": "C++",
	".cs": "C#",
	".java": "Java",
	".kt": "Kotlin",
	".rb": "Ruby",
	".php": "PHP",
	".swift": "Swift",
	".sh": "Shell",
	".bash": "Shell",
	".zsh": "Shell",
	".lua": "Lua",
	".ex": "Elixir",
	".exs": "Elixir",
	".dart": "Dart",
	".html": "HTML",
	".css": "CSS",
	".scss": "CSS",
	".vue": "Vue",
	".md": "Markdown",
	".toml": "TOML",
	".json": "JSON",
}


@dataclass
class Usage:
	files: int = 0
	directories: int = 0
	size: int = 0
	languages: dict[str, int] = field(default_factory=dict)

	@property
	def top_language(self) -> str:
		if not self.languages:
			return ""

		skip = {"Markdown", "JSON", "TOML"}

		ranked = sorted(self.languages.items(), key=lambda item: -item[1])

		for language, _ in ranked:
			if language not in skip:
				return language

		return ranked[0][0]


def disk_usage(path: str, ignore: Iterable[str] = ()) -> Usage:
	usage = Usage()
	skip = set(ignore)

	stack = [path]

	while stack:
		current = stack.pop()

		try:
			entries = list(os.scandir(current))
		except OSError:
			continue

		for entry in entries:
			try:
				if entry.is_dir(follow_symlinks=False):
					usage.directories += 1

					if entry.name not in skip:
						stack.append(entry.path)

					continue

				usage.files += 1
				usage.size += entry.stat(follow_symlinks=False).st_size

			except OSError:
				continue

			language = _LANGUAGE_BY_EXTENSION.get(Path(entry.name).suffix.lower())

			if language:
				usage.languages[language] = usage.languages.get(language, 0) + 1

	return usage
