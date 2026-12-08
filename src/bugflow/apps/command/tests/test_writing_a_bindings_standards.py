"""Tests of ``bugflow standards``: a binding's ``standards.toml`` makes
its profiles, its pace layers and the commands that set the database.

The binding is written to a temporary directory with two gnomes and a
periodic reviewer, so these pin the files written, the commands
printed, and what the command refuses.
"""

import io
import tomllib
from pathlib import Path

import pytest

from bugflow.apps.command.command import run
from bugflow.apps.command.standards import run_standards
from bugflow.method.infrastructure.pace_layer_file import read_topology
from bugflow.method.infrastructure.standards_file import profile_name

PR_GNOME = """\
agent_id: pull-request
summary: What a change says about itself
policies: CM-01, ED-01, SC-02
---
Prose.
"""

REPO_GNOME = """\
agent_id: repository
summary: The documents a repository keeps
policies: CN-01, CN-02, CN-11
---
Prose.
"""

STOCKTAKE = """\
agent_id: security
summary: What merged this week, read for security
runner: managed-agent
---
Read what merged.
"""

STANDARDS = """\
tenant = "docs-team"

[gnome.repository]
leave_out = ["CN-11"]

[repository."example/handbook"]
gnomes = ["pull-request", "repository"]
strictness = "gate"
leave_out = ["SC-02"]
spend_per_pull_request = "0.50 USD"

[repository."example/site"]
gnomes = ["pull-request"]

[periodic.security-stocktake]
reviewer = "security"
repositories = ["example/handbook", "example/site"]
every = "weekly"
at = "SUN 23:30"
spend = "2 USD"
"""


def _binding(root: Path, standards: str = STANDARDS) -> Path:
    for name, manifest, file in (
        ("pull-request", PR_GNOME, "manifest.md"),
        ("repository", REPO_GNOME, "manifest.md"),
        ("security", STOCKTAKE, "reviewer.md"),
    ):
        (root / name).mkdir()
        (root / name / file).write_text(manifest)
    (root / "standards.toml").write_text(standards)
    return root


def _standards(binding: Path, check: bool = False) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = run_standards(binding, check, out, err)
    return status, out.getvalue(), err.getvalue()


def test_each_gnome_has_a_default_of_every_policy_not_left_out(
    tmp_path: Path,
) -> None:
    _standards(_binding(tmp_path))

    profiles = tomllib.loads((tmp_path / "profiles.toml").read_text())
    assert profiles["profile"]["pull-request"]["default"] == {
        "policies": ["CM-01", "ED-01", "SC-02"]
    }
    assert profiles["profile"]["repository"]["default"] == {
        "policies": ["CN-01", "CN-02"]
    }


def test_a_repositorys_leave_out_makes_a_profile_named_for_it(
    tmp_path: Path,
) -> None:
    _standards(_binding(tmp_path))

    profiles = tomllib.loads((tmp_path / "profiles.toml").read_text())
    assert profiles["profile"]["pull-request"]["without-sc-02"] == {
        "policies": ["CM-01", "ED-01"]
    }
    # SC-02 is not the repository gnome's, so that gnome judges the
    # repository by its default.
    assert sorted(profiles["profile"]["repository"]) == ["default"]


def test_the_profile_name_lists_what_is_left_out() -> None:
    assert profile_name([]) == "default"
    assert profile_name(["SC-02", "CM-01"]) == "without-cm-01-sc-02"


def test_the_pace_layers_hold_the_pull_request_and_each_periodic_review(
    tmp_path: Path,
) -> None:
    _standards(_binding(tmp_path))

    layers = read_topology(tmp_path / "pace-layers.toml")
    assert sorted(layers) == ["pull-request", "weekly"]
    assert [one.name for one in layers["weekly"].processes] == [
        "security-stocktake"
    ]
    assert layers["weekly"].default_boundary == "SUN 23:30"


def test_it_prints_the_commands_that_set_the_database(tmp_path: Path) -> None:
    status, out, _ = _standards(_binding(tmp_path))

    assert status == 0
    assert out.splitlines() == [
        "bugflow set example/handbook pull-request gate --profile "
        "without-sc-02 --tenant docs-team",
        "bugflow set example/handbook repository gate --profile "
        "default --tenant docs-team",
        "bugflow set example/site pull-request advise --profile default "
        "--tenant docs-team",
        "bugflow set example/handbook security advise --profile default "
        "--tenant docs-team",
        "bugflow set example/site security advise --profile default "
        "--tenant docs-team",
        "bugflow allow example/handbook --layer pull-request --usd 0.5 "
        "--no-turn-limit",
        "bugflow allow example/handbook --layer weekly --agent security "
        "--usd 2 --no-turn-limit --per weekly",
        "bugflow allow example/site --layer weekly --agent security "
        "--usd 2 --no-turn-limit --per weekly",
        "bugflow declare example/handbook --layer weekly --boundary "
        "'SUN 23:30'",
        "bugflow declare example/site --layer weekly --boundary 'SUN 23:30'",
    ]


def test_a_periodic_review_at_another_time_declares_its_boundary(
    tmp_path: Path,
) -> None:
    standards = STANDARDS + (
        '\n[periodic.zz-late]\nreviewer = "security"\n'
        'repositories = ["example/other"]\nevery = "weekly"\n'
        'at = "MON 06:00"\n'
    )
    _, out, _ = _standards(_binding(tmp_path, standards))

    assert (
        "bugflow declare example/other --layer weekly --boundary "
        "'MON 06:00'" in out.splitlines()
    )


GNOME_REVIEW = (
    '\n[periodic.read-the-documents]\ngnome = "repository"\n'
    'every = "weekly"\nat = "SUN 23:30"\nspend = "1 USD"\n'
)


def test_a_periodic_review_may_name_a_gnome(tmp_path: Path) -> None:
    _standards(_binding(tmp_path, STANDARDS + GNOME_REVIEW))

    layers = tomllib.loads((tmp_path / "pace-layers.toml").read_text())
    assert layers["process"]["read-the-documents"] == {
        "subject": "range",
        "gnome": "repository",
    }
    assert "weekly" in read_topology(tmp_path / "pace-layers.toml")


def test_a_gnomes_review_spends_where_the_gnome_is_set_above_off(
    tmp_path: Path,
) -> None:
    """The review runs where the gnome is set, so it sets nothing of
    its own, and its allowance is made for each of those repositories."""
    standards = STANDARDS.replace(
        '[repository."example/site"]\ngnomes = ["pull-request"]\n',
        '[repository."example/site"]\n'
        'gnomes = ["pull-request", "repository"]\n'
        'strictness = "off"\n',
    )
    _, out, _ = _standards(_binding(tmp_path, standards + GNOME_REVIEW))

    review = [
        line for line in out.splitlines() if "--agent repository" in line
    ]
    assert review == [
        "bugflow allow example/handbook --layer weekly --agent repository "
        "--usd 1 --no-turn-limit --per weekly"
    ]
    assert not [
        line
        for line in out.splitlines()
        if line.startswith("bugflow set") and "read-the-documents" in line
    ]


def test_check_says_whether_the_files_are_what_the_standards_make(
    tmp_path: Path,
) -> None:
    binding = _binding(tmp_path)
    # A binding need not carry the files: the server makes them.
    assert _standards(binding, check=True) == (0, "", "")

    _standards(binding)
    assert _standards(binding, check=True) == (0, "", "")

    (binding / "profiles.toml").write_text("# edited by hand\n")
    status, _, err = _standards(binding, check=True)
    assert status == 1
    assert "profiles.toml is not what standards.toml makes" in err


def test_the_bugflow_command_runs_it(tmp_path: Path) -> None:
    binding = _binding(tmp_path)
    (binding / "profiles.toml").write_text("# edited by hand\n")

    assert run(["standards", str(binding), "--check"]) == 1


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (
            STANDARDS.replace('strictness = "gate"', 'strictness = "loud"'),
            "strictness is 'loud'",
        ),
        (
            STANDARDS.replace('"0.50 USD"', '"50c"'),
            "write an amount in dollars",
        ),
        (
            STANDARDS.replace(
                'leave_out = ["SC-02"]', 'leave_out = ["XX-01"]'
            ),
            "leaves out XX-01, which none of pull-request, repository holds",
        ),
        (
            STANDARDS.replace('"pull-request", "repository"', '"spelling"'),
            "names spelling, which no manifest",
        ),
        (
            STANDARDS.replace('every = "weekly"', 'every = "event"'),
            "every is 'event'",
        ),
        (
            STANDARDS
            + '\n[repository."example/x"]\ngnomes = ["pull-request"]\n'
            'behaviour = "gate"\n',
            "has behaviour, which it has no use for",
        ),
        (
            STANDARDS + '\n[periodic.zz]\nreviewer = "security"\n'
            'repositories = ["example/site"]\nevery = "weekly"\n'
            'at = "MON 06:00"\n',
            "one boundary for each repository",
        ),
        (
            STANDARDS.replace(
                'reviewer = "security"',
                'reviewer = "security"\ngnome = "repository"',
            ),
            "names a reviewer or a gnome, and not both",
        ),
        (
            STANDARDS.replace('reviewer = "security"', 'gnome = "repository"'),
            "runs where the gnome is set above off, so it has no repositories",
        ),
        (
            STANDARDS + '\n[periodic.zz]\ngnome = "security"\n'
            'every = "weekly"\nat = "SUN 23:30"\n',
            "names security, which is not a gnome of the binding",
        ),
        (
            STANDARDS + '\n[periodic.zz]\ngnome = "repository"\n'
            'every = "weekly"\nat = "MON 06:00"\n',
            "one boundary for each repository",
        ),
    ],
)
def test_it_refuses_standards_the_binding_cannot_meet(
    tmp_path: Path, change: str, said: str
) -> None:
    status, out, err = _standards(_binding(tmp_path, change))

    assert status == 2
    assert said in err
    assert out == ""
    assert not (tmp_path / "profiles.toml").exists()


def test_a_binding_without_standards_is_refused(tmp_path: Path) -> None:
    status, _, err = _standards(tmp_path)

    assert status == 2
    assert "holds no standards.toml" in err
