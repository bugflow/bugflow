"""The reviewers a program runs with come from the deployment in force,
parsed with the checks this server has."""

from dataclasses import replace

import pytest

from bugflow.apps.shared.policies import (
    deployed_reviewers,
    reviewers_in_force,
    tenants_in_force,
)
from bugflow.method.domain.errors import (
    PolicyDeploymentError,
    ReviewAgentError,
)
from bugflow.method.domain.models.periodic_brief import OPENING
from bugflow.method.domain.models.policy_deployment import (
    DeployedFile,
    PolicyDeployment,
)
from bugflow.method.infrastructure.in_memory_policy_deployments import (
    InMemoryPolicyDeployments,
)
from bugflow.method.tests.policy_files import (
    DOCTRINE,
    EDITED,
    MANIFEST,
    READ,
)

REPOSITORY = "example-org/pull-request-policies"


def deployment(
    files: dict[str, str] | None = None, commit: str = "c1"
) -> PolicyDeployment:
    return PolicyDeployment(
        repository=REPOSITORY,
        commit=commit,
        files=tuple(
            DeployedFile(path=path, text=text)
            for path, text in (READ if files is None else files).items()
        ),
    )


def in_force(files: dict[str, str] | None = None) -> InMemoryPolicyDeployments:
    deployments = InMemoryPolicyDeployments()
    deployments.deploy(deployment(files))
    return deployments


def test_a_server_never_sent_a_deployment_has_no_reviewers() -> None:
    assert reviewers_in_force(InMemoryPolicyDeployments(), ()) is None


def test_the_reviewers_are_those_of_the_deployment_in_force() -> None:
    reviewers = reviewers_in_force(in_force(), ())
    assert reviewers is not None
    assert set(reviewers.agents) == {"prose"}
    assert set(reviewers.policies["prose"]) == {"P-01"}
    assert "pull-request" in reviewers.layers
    assert reviewers.doctrine["prose"].text == DOCTRINE
    assert reviewers.doctrine_of("prose").load().text == DOCTRINE
    assert (
        reviewers.deployed_from.repository,
        reviewers.deployed_from.commit,
    ) == (REPOSITORY, "c1")
    assert reviewers.deployed_from.content_hash == deployment().content_hash


def test_the_editor_is_the_deployments_or_none() -> None:
    assert reviewers_in_force(in_force(), ()).editor is None  # type: ignore[union-attr]
    reviewers = reviewers_in_force(in_force(READ | EDITED), ())
    assert reviewers is not None
    assert reviewers.editor is not None
    assert reviewers.editor.model_class == "medium"
    assert len(reviewers.editor.examples) == 2


def test_a_reviewer_with_no_doctrine_files_cites_an_empty_one() -> None:
    without = {p: t for p, t in READ.items() if "doctrine" not in p}
    reviewers = reviewers_in_force(in_force(without), ())
    assert reviewers is not None
    assert reviewers.doctrine == {}
    assert reviewers.doctrine_of("prose").load().text == ""


def test_names_narrow_the_reviewers_to_those_named() -> None:
    reviewers = reviewers_in_force(in_force(), (), names=("prose",))
    assert reviewers is not None
    assert set(reviewers.agents) == {"prose"}
    with pytest.raises(ReviewAgentError, match="not installed: other"):
        reviewers_in_force(in_force(), (), names=("other",))


def test_the_reviewers_are_the_tenants_own() -> None:
    """Each tenant's reviewers come from its own deployment in force,
    and every tenant's are read together for the programs that serve
    them all (ADR 011)."""
    deployments = InMemoryPolicyDeployments()
    deployments.deploy(deployment())
    site = {
        path.replace("prose", "site"): text.replace("prose", "site")
        for path, text in READ.items()
    }
    deployments.deploy(replace(deployment(site, "c2"), tenant="brand"))
    ours = reviewers_in_force(deployments, ())
    theirs = reviewers_in_force(deployments, (), tenant="brand")
    assert ours is not None and set(ours.agents) == {"prose"}
    assert theirs is not None and set(theirs.agents) == {"site"}
    assert theirs.tenant == "brand"
    assert theirs.held == frozenset({"site"})
    assert reviewers_in_force(deployments, (), tenant="nobody") is None

    everyone = tenants_in_force(deployments, ())
    assert list(everyone.by_tenant) == ["brand", "default"]
    assert everyone.gnomes == {
        "prose": ("default", "prose"),
        "brand/site": ("brand", "site"),
    }
    assert everyone.holders == {
        "prose": ("default",),
        "site": ("brand",),
    }
    assert set(everyone.profiles) == {"prose", "brand/site"}
    assert set(everyone.agents) == {"prose", "brand/site"}
    assert everyone.profiles_of("brand") == {"site": ("default",)}
    assert everyone.profiles_of("nobody") == {}
    assert set(everyone.layers) == {"pull-request"}
    assert set(everyone.layers_of("brand")) == {"pull-request"}
    assert everyone.layers_of("nobody") == {}
    assert {t: d.commit for t, d in everyone.deployed.items()} == {
        "default": "c1",
        "brand": "c2",
    }
    assert tenants_in_force(InMemoryPolicyDeployments(), ()).by_tenant == {}


def test_a_manifest_naming_a_check_the_server_lacks_is_refused() -> None:
    checked = READ | {
        "prose/reviewer.md": MANIFEST.replace(
            "policies: P-01\n", "policies: P-01\nchecks: em-dash P-01 EX-1\n"
        )
    }
    with pytest.raises(PolicyDeploymentError, match="em-dash"):
        reviewers_in_force(in_force(checked), ())
    reviewers = reviewers_in_force(in_force(checked), ("em-dash",))
    assert reviewers is not None
    assert reviewers.agents["prose"].checks[0].check == "em-dash"


def test_a_gnome_two_tenants_hold_is_named_for_each() -> None:
    """Two tenants may hold a gnome of one id (ADR 012); the default
    tenant's keeps the id and the other's is named ``tenant/id``."""
    deployments = InMemoryPolicyDeployments()
    deployments.deploy(deployment())
    deployments.deploy(replace(deployment(READ, "c2"), tenant="brand"))
    everyone = tenants_in_force(deployments, ())
    assert everyone.holders == {"prose": ("brand", "default")}
    assert everyone.tenants_of("prose") == ("brand", "default")
    assert everyone.tenants_of("site") == ()
    assert set(everyone.gnomes) == {"prose", "brand/prose"}


PERIODIC_TOPOLOGY = """\
[process.review-documents]
subject = "range"
gnome = "prose"

[layer.weekly]
cadence = "weekly"
processes = ["review-documents"]
"""


def test_the_reviewers_in_force_write_a_gnomes_periodic_brief() -> None:
    held = deployed_reviewers(
        PolicyDeployment(
            repository="example-org/pull-request-policies",
            commit="c1",
            files=tuple(
                DeployedFile(path=path, text=text)
                for path, text in (
                    READ
                    | {
                        "pace-layers.toml": PERIODIC_TOPOLOGY,
                        "prose/periodic.md": "Read docs/ only.\n",
                    }
                ).items()
            ),
        ),
        checks=(),
    )
    brief = held.brief_of("prose")
    assert brief.startswith(OPENING)
    assert "Read docs/ only." in brief
    assert "## P-01: The description says what changed" in brief
