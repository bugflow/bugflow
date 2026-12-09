"""An example policy deployment for tests of the worker, with invented
names, and a helper that puts one in force in a database.

It holds two reviewers. ``prose`` is answered by the judge: it has one
policy with a text, and one a check answers. ``security`` is run by the
managed agent, once a week.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from bugflow.apps.shared.deploying import deploying_over
from bugflow.method.domain.models.policy_deployment import (
    DeployedFile,
    PolicyDeployment,
)
from bugflow.method.dtos.deploy_policies import (
    DeployPoliciesRequest,
    PolicyFile,
)
from bugflow.method.infrastructure.sqlalchemy_policy_deployments import (
    SqlAlchemyPolicyDeployments,
)
from bugflow.method.tests.policy_files import DOCTRINE, POLICY, REFERENCES
from bugflow.review.domain.models.gnome_setting import (
    Behaviour,
    GnomeSetting,
)
from bugflow.review.domain.values.checked_policy import CHECKS
from bugflow.review.infrastructure.sqlalchemy_gnome_settings import (
    SqlAlchemyGnomeSettings,
)

REPOSITORY = "example-org/pull-request-policies"

#: The repository the deployment declares it reviews, as the journal
#: names it and as a setting names it.
WIDGETS = ("github", "example-org/widgets")

PROSE = """\
agent_id: prose
summary: What a change says about itself
runner: judge
governs: yes
policies: P-01, P-09
checks: em-dash P-09 EX-21
---

Reads the title and the description.
"""

SECURITY = """\
agent_id: security
summary: Whether a change makes the system easier to attack
runner: managed-agent
governs: no
---

Reads the changes of a week for security.
"""

#: What the binding holds each repository to: prose judges each pull
#: request on ``WIDGETS``, and security reviews its week. The server
#: makes the pull request layer and the weekly layer from it, each with
#: a default boundary.
STANDARDS = """\
[repository."example-org/widgets"]
gnomes = ["prose"]
strictness = "observe"

[periodic.security-stocktake]
reviewer = "security"
repositories = ["example-org/widgets"]
every = "weekly"
at = "SUN 23:30"
strictness = "observe"
"""

#: The deployment's files, by path.
FILES = {
    "standards.toml": STANDARDS,
    "prose/reviewer.md": PROSE,
    f"{REFERENCES}/policies/P-01-example.md": POLICY,
    f"{REFERENCES}/doctrine/01-voice.md": DOCTRINE,
    "security/reviewer.md": SECURITY,
}

#: The same layers as a deployment in force sent before ADR 013 named
#: them, in a pace-layers.toml, without a default boundary.
TOPOLOGY = """\
[process.evaluate-pull-request]
subject = "pull request"
judges = true

[process.security-stocktake]
subject = "range"
reviewer = "security"

[layer.pull-request]
cadence = "event"
processes = ["evaluate-pull-request"]

[layer.weekly]
cadence = "weekly"
processes = ["security-stocktake"]
"""

#: The files of that deployment in force.
IN_FORCE = {
    path: text for path, text in FILES.items() if path != "standards.toml"
} | {"pace-layers.toml": TOPOLOGY}


def put_in_force(
    database_url: str,
    files: Mapping[str, str] = FILES,
    commit: str = "c" * 40,
    tenant: str = "default",
) -> None:
    """Store the files as a deployment in the database, put it in
    force for the tenant, and set both reviewers to observe ``WIDGETS``
    by their default profiles."""
    deploying_over(database_url, None, CHECKS).deploy.execute(
        DeployPoliciesRequest(
            repository=REPOSITORY,
            commit=commit,
            files=tuple(
                PolicyFile(path=path, text=text)
                for path, text in sorted(files.items())
            ),
            sent_by="a test",
            tenant=tenant,
        )
    )
    set_gnomes(database_url, "observe")


def kept_in_force(
    database_url: str, files: Mapping[str, str] = IN_FORCE
) -> None:
    """Put the files in force as a deployment sent before ADR 013 was:
    stored without the check a new deployment passes, which refuses a
    pace-layers.toml. Set both reviewers to observe ``WIDGETS``."""
    SqlAlchemyPolicyDeployments(database_url).deploy(
        PolicyDeployment(
            repository=REPOSITORY,
            commit="c" * 40,
            files=tuple(
                DeployedFile(path=path, text=text)
                for path, text in sorted(files.items())
            ),
        )
    )
    set_gnomes(database_url, "observe")


def set_gnomes(database_url: str, behaviour: Behaviour) -> None:
    """Set both reviewers on ``WIDGETS`` to the behaviour."""
    settings = SqlAlchemyGnomeSettings(database_url)
    for gnome in ("prose", "security"):
        settings.save(
            GnomeSetting(
                forge=WIDGETS[0],
                repo=WIDGETS[1],
                gnome=gnome,
                behaviour=behaviour,
                set_by="a test",
                set_at=datetime.now(UTC),
            )
        )
