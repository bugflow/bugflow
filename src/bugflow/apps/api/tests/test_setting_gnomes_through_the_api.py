"""Tests of the settings routes and the page (ADR 008), over in-memory
stores."""

from bugflow.apps.api.tests.doubles import (
    ADMINISTRATOR,
    DEPLOYER,
    READER,
    Server,
    bearer,
)
from bugflow.forge.domain.models.forge_repository import ListedRepository
from bugflow.method.domain.models.policy_deployment import (
    DeployedFile,
    PolicyDeployment,
)
from bugflow.method.tests.policy_files import IN_FORCE, READ
from bugflow.review.domain.models.gnome_setting import GnomeSetting
from bugflow.review.domain.models.layer_boundary import LayerBoundary

REPOSITORY = "example-org/pull-request-policies"
WIDGETS = "/api/settings/github/example-org/widgets/prose"


def deployed(
    server: Server, files: dict[str, str] = READ, tenant: str = "default"
) -> None:
    answered = server.client.post(
        "/api/policy-deployments",
        json={
            "repository": REPOSITORY,
            "commit": "c1",
            "files": [{"path": p, "text": t} for p, t in files.items()],
            "tenant": tenant,
        },
        headers=bearer(DEPLOYER),
    )
    assert answered.status_code == 200, answered.text


def bounded(server: Server) -> None:
    server.boundaries.declare(
        LayerBoundary(
            forge="github",
            repo="example-org/widgets",
            layer="pull-request",
            boundary="60s",
        )
    )


def test_the_settings_need_the_role() -> None:
    server = Server()
    assert server.client.get("/api/settings").status_code == 401
    assert (
        server.client.get("/api/settings", headers=bearer(READER)).status_code
        == 403
    )


def test_every_known_repository_is_listed_with_each_gnomes_profiles() -> None:
    server = Server()
    deployed(server)
    server.repositories.keep(
        ListedRepository(
            forge="github",
            name="example-org/widgets",
            forge_key="1",
            private=True,
        )
    )
    answered = server.client.get(
        "/api/settings", headers=bearer(ADMINISTRATOR)
    )
    assert answered.status_code == 200
    held = answered.json()
    assert held["profiles"] == {"prose": ["default"]}
    assert held["repositories"] == [
        {
            "forge": "github",
            "name": "example-org/widgets",
            "archived": False,
            "private": True,
            "gnomes": {},
        }
    ]


def test_each_gnome_says_what_it_reads_runs_and_judges_by() -> None:
    """So that the page can say what a column is, without the person
    opening the binding, and where the profiles are defined."""
    server = Server()
    deployed(server)
    held = server.client.get(
        "/api/settings", headers=bearer(ADMINISTRATOR)
    ).json()
    (prose,) = held["gnomes"].values()
    assert prose["summary"]
    assert prose["runs"] == ["evaluate-pull-request, each pull request"]
    assert set(prose["profiles"]) == {"default"}
    assert set(prose["policies"]) <= set(prose["profiles"]["default"])
    assert prose["tenant"] == "default"
    assert held["deployments"] == [
        {"repository": REPOSITORY, "commit": "c1", "tenant": "default"}
    ]


def test_every_tenants_gnomes_are_listed_with_whose_each_is() -> None:
    """One page sets every tenant's gnomes (ADR 011), each under the
    tenant whose deployment holds it, by qualified name, since two
    tenants may hold a gnome of one id (ADR 012)."""
    server = Server()
    deployed(server)
    deployed(server, tenant="brand")
    held = server.client.get(
        "/api/settings", headers=bearer(ADMINISTRATOR)
    ).json()
    theirs = "brand/prose"
    assert set(held["profiles"]) == {"prose", theirs}
    assert held["gnomes"]["prose"]["tenant"] == "default"
    assert (
        held["gnomes"][theirs]["tenant"],
        held["gnomes"][theirs]["gnome"],
    ) == (
        "brand",
        "prose",
    )
    assert held["gnomes"][theirs]["runs"] == [
        "evaluate-pull-request, each pull request"
    ]
    assert [one["tenant"] for one in held["deployments"]] == [
        "brand",
        "default",
    ]
    # A gnome two tenants hold is set for the tenant the body names.
    unnamed = server.client.put(
        WIDGETS, json={"behaviour": "observe"}, headers=bearer(ADMINISTRATOR)
    )
    assert unnamed.status_code == 422
    assert "name the tenant" in unnamed.json()["detail"]
    for tenant in ("default", "brand"):
        answered = server.client.put(
            WIDGETS,
            json={"behaviour": "advise", "tenant": tenant},
            headers=bearer(ADMINISTRATOR),
        )
        assert answered.status_code == 200, answered.text
    assert set(answered.json()["gnomes"]) == {"prose", theirs}
    assert [one.tenant for one in server.settings.settings()] == [
        "brand",
        "default",
    ]


def test_the_boundary_a_setting_needs_is_on_its_own_tenants_layer() -> None:
    """The server names each layer it makes for its cadence, so only a
    deployment in force sent before ADR 013, whose pace-layers.toml
    named its own layers, gives a tenant a layer another lacks."""
    server = Server()
    deployed(server)
    site = IN_FORCE | {
        "pace-layers.toml": IN_FORCE["pace-layers.toml"].replace(
            "pull-request", "site-pull-request"
        )
    }
    server.deployments.deploy(
        PolicyDeployment(
            repository=REPOSITORY,
            commit="c1",
            files=tuple(
                DeployedFile(path=path, text=text)
                for path, text in site.items()
            ),
            tenant="brand",
        )
    )
    refused = server.client.put(
        WIDGETS,
        json={"behaviour": "observe", "tenant": "brand"},
        headers=bearer(ADMINISTRATOR),
    )
    assert refused.status_code == 409
    assert "site-pull-request" in refused.text
    server.boundaries.declare(
        LayerBoundary(
            forge="github",
            repo="example-org/widgets",
            layer="site-pull-request",
            boundary="60s",
        )
    )
    answered = server.client.put(
        WIDGETS,
        json={"behaviour": "observe", "tenant": "brand"},
        headers=bearer(ADMINISTRATOR),
    )
    assert answered.status_code == 200, answered.text


def test_a_gnome_is_set_and_recorded_as_set_by_the_caller() -> None:
    server = Server()
    deployed(server)
    bounded(server)

    answered = server.client.put(
        WIDGETS, json={"behaviour": "advise"}, headers=bearer(ADMINISTRATOR)
    )

    assert answered.status_code == 200
    prose = answered.json()["gnomes"]["prose"]
    assert (prose["behaviour"], prose["profile"]) == ("advise", "default")
    assert prose["set_by"] == "machine-user-1"
    assert server.journal.entries[-1].event_type == "gnome.set"


def test_a_repository_a_worker_could_not_watch_is_refused() -> None:
    """With no boundary on a layer and no default, a worker watching the
    repository would not start, so the setting is refused before it is
    made. The server gives each layer it makes from standards.toml a
    default, so only a deployment in force sent before ADR 013, whose
    pace-layers.toml named none, has a layer without one."""
    server = Server()
    server.deployments.deploy(
        PolicyDeployment(
            repository=REPOSITORY,
            commit="c1",
            files=tuple(
                DeployedFile(path=path, text=text)
                for path, text in IN_FORCE.items()
            ),
        )
    )

    answered = server.client.put(
        WIDGETS, json={"behaviour": "observe"}, headers=bearer(ADMINISTRATOR)
    )

    assert answered.status_code == 409
    assert "has no boundary on" in answered.json()["detail"]
    assert server.settings.settings() == ()


def test_a_layers_default_boundary_lets_the_gnome_be_set() -> None:
    """The server makes the pull request layer from standards.toml with
    a default boundary."""
    server = Server()
    deployed(server)
    answered = server.client.put(
        WIDGETS, json={"behaviour": "observe"}, headers=bearer(ADMINISTRATOR)
    )
    assert answered.status_code == 200


def test_a_gnome_or_profile_not_in_force_is_refused() -> None:
    server = Server()
    deployed(server)
    bounded(server)
    for path, body in (
        (WIDGETS.replace("prose", "other"), {"behaviour": "observe"}),
        (WIDGETS, {"behaviour": "observe", "profile": "strict"}),
    ):
        answered = server.client.put(
            path, json=body, headers=bearer(ADMINISTRATOR)
        )
        assert answered.status_code == 422


def test_a_gnome_may_be_switched_off_with_nothing_in_force() -> None:
    server = Server()
    answered = server.client.put(
        WIDGETS, json={"behaviour": "off"}, headers=bearer(ADMINISTRATOR)
    )
    assert answered.status_code == 200
    assert answered.json()["gnomes"]["prose"]["behaviour"] == "off"


def test_the_page_and_where_it_signs_in_need_no_token() -> None:
    server = Server()
    page = server.client.get("/settings")
    assert page.status_code == 200
    assert "<title>Gnome settings</title>" in page.text
    assert server.client.get("/settings/config").json() == {
        "issuer": "https://issuer.example",
        "client_id": "settings-page",
        "scope": "openid profile",
    }


def test_the_settings_page_signs_in_with_the_shared_script() -> None:
    server = Server()
    page = server.client.get("/settings")
    assert '<script src="sign-in.js"></script>' in page.text
    assert "async function signIn()" not in page.text
    script = server.client.get("/sign-in.js")
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert "async function signIn()" in script.text


def test_the_shared_script_offers_an_account_with_a_sign_out() -> None:
    script = Server().client.get("/sign-in.js").text
    assert "function showAccount()" in script
    assert '"api/me"' in script
    assert "async function signOut()" in script
    assert "end_session_endpoint" in script
    assert "post_logout_redirect_uri: redirectUri()" in script


def test_a_repository_this_server_does_not_read_is_refused() -> None:
    server = Server()
    for path in (
        "/api/settings/gitlab/example-org/widgets/prose",
        "/api/settings/github/example-org/wid%20gets/prose",
    ):
        answered = server.client.put(
            path, json={"behaviour": "off"}, headers=bearer(ADMINISTRATOR)
        )
        assert answered.status_code == 422
    assert server.settings.settings() == ()


def test_a_gnome_set_to_a_profile_that_is_gone_takes_the_default() -> None:
    """The page offers no profile where a gnome has one, so a gnome kept
    at a profile no longer deployed is set to the default."""
    server = Server()
    deployed(server)
    bounded(server)
    server.settings.save(
        GnomeSetting(
            forge="github",
            repo="example-org/widgets",
            gnome="prose",
            behaviour="off",
            profile="strict",
        )
    )

    answered = server.client.put(
        WIDGETS, json={"behaviour": "observe"}, headers=bearer(ADMINISTRATOR)
    )

    assert answered.status_code == 200
    assert answered.json()["gnomes"]["prose"]["profile"] == "default"


def test_a_setting_that_differs_from_the_standards_says_what_they_give() -> (
    None
):
    server = Server()
    files = READ | {
        "standards.toml": (
            '[repository."example-org/widgets"]\n'
            'gnomes = ["prose"]\n'
            'strictness = "advise"\n'
        )
    }
    deployed(server, files)
    bounded(server)

    off = server.client.put(
        WIDGETS, json={"behaviour": "off"}, headers=bearer(ADMINISTRATOR)
    )
    advise = server.client.put(
        WIDGETS, json={"behaviour": "advise"}, headers=bearer(ADMINISTRATOR)
    )

    assert off.json()["gnomes"]["prose"]["standards"] == "advise default"
    assert advise.json()["gnomes"]["prose"]["standards"] is None
