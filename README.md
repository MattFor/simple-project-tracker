# Simple Project Tracker

[![CI](https://github.com/MattFor/simple-project-tracker/actions/workflows/ci.yml/badge.svg)](https://github.com/MattFor/simple-project-tracker/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/simple-project-tracker)](https://pypi.org/project/simple-project-tracker/)
[![Scoop](https://img.shields.io/scoop/v/simple-project-tracker?bucket=https%3A%2F%2Fgithub.com%2FMattFor%2Fscoop-bucket)](https://github.com/MattFor/scoop-bucket)
[![Release](https://img.shields.io/github/v/release/MattFor/simple-project-tracker)](https://github.com/MattFor/simple-project-tracker/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![|](https://img.shields.io/badge/-6e7681?style=flat)
[![Discord](https://img.shields.io/badge/Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/T2yNra8A9x)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/mattfor)

A simple, but very customisable tracker for projects, their states and notes on them.

![The browser in the terminal: a project goes from active to review, a new todo is linked to a project, its details open, a search leaves the web projects, and the new todo in the list is set to done](https://raw.githubusercontent.com/MattFor/simple-project-tracker/master/docs/images/showcase.gif)

**[tracker.mattfor.com](https://tracker.mattfor.com/)** runs the browser on sample projects, with the same keys.

Point it at a folder, and it finds the projects by itself. From then on it knows which one was touched last, what state
each is in and what is left to do.

## Features

- One list of all projects, newest work first. A daemon can keep the times up to date in the background.
- Statuses and notes in free words, with colours of their own. Any status works: `review`, `blocked`, `someday`.
- Todos that can point at a project with `@name`. The project then shows them too.
- `t check` shows the size, language, version and git state of a project, and its open todos.
- Short to type: `t 12 es blocked` edits a status, `t stable` lists every stable project, `t undo` takes it back.
- One database for several machines, in a Syncthing, Dropbox or git folder. Two saves that collide are merged.

## Install

```sh
pipx install simple-project-tracker               # or: uv tool install simple-project-tracker
brew install MattFor/tap/simple-project-tracker   # macOS, Linux
```

On Windows, with [Scoop](https://scoop.sh): `scoop bucket add mattfor https://github.com/MattFor/scoop-bucket`, then
`scoop install simple-project-tracker`. The
[latest release](https://github.com/MattFor/simple-project-tracker/releases/latest) has a `.deb`, an `.rpm` and a Windows
zip that needs no Python. A checkout has `./install.sh`. Python 3.11 or newer.

## Usage

```sh
t init ~/projects                            # find every project in a folder
t settings set output.browser true           # a bare t opens the browser, as in the picture
t weather-api st review                      # set the status of a project
t weather-api sn proofread sunday            # set its note
t td add write the changelog n @weather-api  # a todo about a project
t check weather-api                          # everything about one project
cd "$(t path weather-api)"                   # go there
```

The [guide](https://github.com/MattFor/simple-project-tracker/blob/master/docs/guide.md) has every command, the selectors, the settings and the set-up for several machines.

## Contributing

```sh
pip install -e . ruff basedpyright pytest   # editable install plus ruff, basedpyright, pytest
```

[CONTRIBUTING.md](CONTRIBUTING.md) has the format, lint, type and test commands CI runs.

## Disclosure

LLMs were used to:

- write tests
- write the man page
- write the help section
- check for critical issues and annotation errors

**HOWEVER**, the output was then manually reviewed and issues were fixed by a human.  
I wanted to get this project out asap as I really needed it :P

An LLM also wrote the handling of sync conflicts in 1.4.3 (`tracker/core/conflicts.py` and the daemon
changes around it). Its tests cover it.

## License

MIT, see [LICENSE](LICENSE). By [MattFor](https://github.com/MattFor).
