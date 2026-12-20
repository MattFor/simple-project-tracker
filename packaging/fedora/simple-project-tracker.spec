Name:           simple-project-tracker
Version:        1.4.4
Release:        1%{?dist}
Summary:        Command-line tracker for your projects, their status and notes

License:        MIT
URL:            https://github.com/MattFor/simple-project-tracker
Source0:        %{url}/archive/refs/tags/v%{version}.tar.gz#/%{name}-%{version}.tar.gz

BuildArch:      noarch

BuildRequires:  python3-devel
BuildRequires:  python3-pytest
Recommends:     git

%description
Simple Project Tracker finds the projects under your folders and keeps a status,
a note and a last touched time for each one. It has a todo list, a background
daemon that keeps the database current, and a browser for the terminal.

%prep
%autosetup -n %{name}-%{version}

%generate_buildrequires
%pyproject_buildrequires

%build
%pyproject_wheel

%install
%pyproject_install
%pyproject_save_files tracker

install -Dpm 644 man/tracker.1 %{buildroot}%{_mandir}/man1/tracker.1
ln -s tracker.1 %{buildroot}%{_mandir}/man1/t.1
install -Dpm 644 tracker/share/completion.bash %{buildroot}%{bash_completions_dir}/tracker
ln -s tracker %{buildroot}%{bash_completions_dir}/t
install -Dpm 644 tracker/share/completion.fish %{buildroot}%{fish_completions_dir}/tracker.fish

%check
%pytest

%files -f %{pyproject_files}
%license LICENSE
%doc README.md
%{_bindir}/tracker
%{_bindir}/t
%{_mandir}/man1/tracker.1*
%{_mandir}/man1/t.1*
%{bash_completions_dir}/tracker
%{bash_completions_dir}/t
%{fish_completions_dir}/tracker.fish

%changelog
* Sun Dec 20 2026 MattFor <mattfor@relaxy.xyz> - 1.5.0-1
- First COPR build; later versions follow the upstream changelog
