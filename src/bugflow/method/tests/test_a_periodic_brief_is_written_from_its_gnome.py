"""Tests of the brief a periodic review naming a gnome is given, and of
the deployment that holds such a review."""

import pytest

from bugflow.method.domain.errors import PolicyDeploymentError
from bugflow.method.domain.models.doctrine import Doctrine
from bugflow.method.domain.models.periodic_brief import (
    OPENING,
    periodic_brief,
)
from bugflow.method.domain.models.policy_deployment import (
    DeployedFile,
    PolicyDeployment,
)
from bugflow.method.infrastructure.policy_deployment_parsing import (
    parse_deployment,
)
from bugflow.method.infrastructure.policy_files import parse_policy
from bugflow.method.tests.policy_files import (
    DOCTRINE,
    POLICY,
    READ,
    STANDARDS,
)

#: The binding's standards, with a weekly review of each repository by
#: the prose gnome's doctrine.
REVIEWED = (
    STANDARDS
    + """
[periodic.review-documents]
gnome = "prose"
every = "weekly"
at = "SUN 23:30"
"""
)

PERIODIC = "Read every Markdown file under docs/.\n"


def deployment(files: dict[str, str]) -> PolicyDeployment:
    return PolicyDeployment(
        repository="example-org/pull-request-policies",
        commit="c1",
        files=tuple(
            DeployedFile(path=path, text=text) for path, text in files.items()
        ),
    )


def test_the_brief_is_the_opening_the_doctrine_then_the_policies() -> None:
    policy = parse_policy("P-01-example.md", POLICY)
    brief = periodic_brief(
        "prose", Doctrine(text=DOCTRINE), {"P-01": policy}, PERIODIC
    )
    assert brief == (
        f"{OPENING}\n\n"
        "Read every Markdown file under docs/.\n\n"
        "# The doctrine of the prose gnome\n\n"
        "**EX-1.** A description says what changed.\n\n"
        "# The policies\n\n"
        "## P-01: The description says what changed\n\n"
        "Judge whether the description says what changed.\n"
    )


def test_a_gnome_with_no_periodic_file_is_given_the_opening_alone() -> None:
    brief = periodic_brief("prose", Doctrine(text=DOCTRINE), {})
    assert brief.startswith(f"{OPENING}\n\n# The doctrine of the prose gnome")


def test_a_deployment_carries_each_reviewers_periodic_file() -> None:
    parsed = parse_deployment(
        deployment(
            READ | {"standards.toml": REVIEWED, "prose/periodic.md": PERIODIC}
        )
    )
    assert parsed.periodic == {"prose": PERIODIC}
    (held,) = parsed.layers["weekly"].processes
    assert held.gnome == "prose"


@pytest.mark.parametrize(
    ("files", "refusal"),
    [
        (
            {
                "standards.toml": REVIEWED.replace(
                    'gnome = "prose"', 'gnome = "security"'
                )
            },
            "names security, which is not a gnome of the binding",
        ),
        (
            {"standards.toml": REVIEWED, "prose/doctrine/01-voice.md": None},
            "names the gnome prose, which has no doctrine",
        ),
    ],
)
def test_a_review_naming_a_gnome_with_nothing_to_brief_from_is_refused(
    files: dict[str, str | None], refusal: str
) -> None:
    held = {
        path: text for path, text in (READ | files).items() if text is not None
    }
    with pytest.raises(PolicyDeploymentError, match=refusal):
        parse_deployment(deployment(held))
