"""Tests of making a binding's standards (ADR 013): what its
``standards.toml`` makes of the gnomes it holds, which the server reads
the deployment with and applies."""

import tomllib
from pathlib import Path

import pytest

from bugflow.method.infrastructure.pace_layer_file import parse_topology
from bugflow.method.infrastructure.standards_file import (
    Allowance,
    Derived,
    StandardsError,
    derive,
    parse_standards,
    profile_name,
)

#: The policies of each gnome the binding holds, by its id: two gnomes,
#: and a periodic reviewer with none.
POLICIES = {
    "pull-request": ("CM-01", "ED-01", "SC-02"),
    "repository": ("CN-01", "CN-02", "CN-11"),
    "security": (),
}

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


GNOME_REVIEW = (
    '\n[periodic.read-the-documents]\ngnome = "repository"\n'
    'every = "weekly"\nat = "SUN 23:30"\nspend = "1 USD"\n'
)


def made(standards: str = STANDARDS) -> Derived:
    return derive(parse_standards(standards), POLICIES)


@pytest.mark.model(
    "Binding",
    "A gnome's leave_out in standards.toml takes policies out of its "
    "default profile, and a repository's makes a profile without them.",
)
def test_each_gnome_has_a_default_of_every_policy_not_left_out() -> None:
    profiles = tomllib.loads(made().profiles)

    assert profiles["profile"]["pull-request"]["default"] == {
        "policies": ["CM-01", "ED-01", "SC-02"]
    }
    assert profiles["profile"]["repository"]["default"] == {
        "policies": ["CN-01", "CN-02"]
    }


@pytest.mark.model(
    "Binding",
    "A gnome's leave_out in standards.toml takes policies out of its "
    "default profile, and a repository's makes a profile without them.",
)
def test_a_repositorys_leave_out_makes_a_profile_named_for_it() -> None:
    profiles = tomllib.loads(made().profiles)

    assert profiles["profile"]["pull-request"]["without-sc-02"] == {
        "policies": ["CM-01", "ED-01"]
    }
    # SC-02 is not the repository gnome's, so that gnome judges the
    # repository by its default.
    assert sorted(profiles["profile"]["repository"]) == ["default"]


def test_the_profile_name_lists_what_is_left_out() -> None:
    assert profile_name([]) == "default"
    assert profile_name(["SC-02", "CM-01"]) == "without-cm-01-sc-02"


@pytest.mark.model(
    "Binding",
    "standards.toml makes the pull request layer for the repositories it "
    "names, and a clock layer for each cadence its periodic reviews run at.",
)
def test_the_pace_layers_hold_the_pull_request_and_each_periodic_review() -> (
    None
):
    layers = parse_topology(Path("pace-layers.toml"), made().pace_layers)

    assert sorted(layers) == ["pull-request", "weekly"]
    assert [one.name for one in layers["weekly"].processes] == [
        "security-stocktake"
    ]
    assert layers["weekly"].default_boundary == "SUN 23:30"


def test_it_asks_for_each_setting_allowance_and_boundary() -> None:
    wanted = made().wanted

    assert wanted.settings == {
        ("example/handbook", "pull-request"): ("gate", "without-sc-02"),
        ("example/handbook", "repository"): ("gate", "default"),
        ("example/site", "pull-request"): ("advise", "default"),
        ("example/handbook", "security"): ("advise", "default"),
        ("example/site", "security"): ("advise", "default"),
    }
    assert wanted.allowances == (
        Allowance("example/handbook", "pull-request", "", "event", 0.5),
        Allowance("example/handbook", "weekly", "security", "weekly", 2.0),
        Allowance("example/site", "weekly", "security", "weekly", 2.0),
    )
    assert wanted.boundaries == {
        ("example/handbook", "weekly"): "SUN 23:30",
        ("example/site", "weekly"): "SUN 23:30",
    }


def test_a_periodic_review_at_another_time_declares_its_boundary() -> None:
    standards = STANDARDS + (
        '\n[periodic.zz-late]\nreviewer = "security"\n'
        'repositories = ["example/other"]\nevery = "weekly"\n'
        'at = "MON 06:00"\n'
    )

    assert made(standards).wanted.boundaries[("example/other", "weekly")] == (
        "MON 06:00"
    )


def test_a_periodic_review_may_name_a_gnome() -> None:
    text = made(STANDARDS + GNOME_REVIEW).pace_layers

    assert tomllib.loads(text)["process"]["read-the-documents"] == {
        "subject": "range",
        "gnome": "repository",
    }
    assert "weekly" in parse_topology(Path("pace-layers.toml"), text)


def test_a_gnomes_review_spends_where_the_gnome_is_set_above_off() -> None:
    """The review runs where the gnome is set, so it sets nothing of
    its own, and its allowance is made for each of those repositories."""
    standards = STANDARDS.replace(
        '[repository."example/site"]\ngnomes = ["pull-request"]\n',
        '[repository."example/site"]\n'
        'gnomes = ["pull-request", "repository"]\n'
        'strictness = "off"\n',
    )
    wanted = made(standards + GNOME_REVIEW).wanted

    assert [
        one.repository
        for one in wanted.allowances
        if one.agent == "repository"
    ] == ["example/handbook"]
    assert ("example/handbook", "read-the-documents") not in wanted.settings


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
    change: str, said: str
) -> None:
    with pytest.raises(StandardsError) as raised:
        made(change)

    assert said in str(raised.value)
