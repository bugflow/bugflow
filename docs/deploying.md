# Deploying a server

## What a deployment is

A deployment is one server on one host: the programs of this
repository, and the Postgres, Temporal and model proxy they run on,
brought up together by Docker Compose.

| Service | Is | Needs before it starts |
|---|---|---|
| `postgres` | The database: the journal, the policy deployments and Temporal's own records | Its settings |
| `temporal` | The workflow engine | `postgres` healthy |
| `temporal-ui` | The workflow console | `temporal` healthy |
| `litellm` | The proxy models are called through | Its settings |
| `migrate` | `bugflow migrate`, which brings the database up to date and exits | `postgres` healthy |
| `worker` | `bugflow worker`, which reviews pull requests | `temporal`, `postgres` and `litellm` healthy, `migrate` finished |
| `ingress` | The server that receives a forge's webhooks | `temporal` and `postgres` healthy, `migrate` finished |
| `api` | The API for policy deployment and authorised evaluation reads | `postgres` healthy, `migrate` finished, an identity provider in its settings |
| `archive` | The archive host, which keeps the archives scopes seal to it. Started only when asked for | `postgres` healthy, `migrate` finished, an identity provider, a client and a bucket in its settings |
| `poller` | `bugflow poll`, which stands in for webhooks. Started only when asked for | `ingress` healthy |
| `webhooks` | `bugflow webhooks`, which registers webhooks and exits. Run only when asked for | `migrate` finished |

Three kinds of file make a deployment:

- `deployments/{environment}/docker-compose.yml`, the composition, and
  the `.env` beside it, which names the client, the solution and the
  environment.
- `deployments/env/*.env.j2`, a template of each service's settings.
  A deployer renders them into `env/` at the root of the repository,
  one file for each service. The composition reads them from there.
- `Dockerfile`, which builds the one image every program runs from,
  and `litellm/config.yaml`, the proxy's list of model roles, with
  `litellm/tokenomic_callback.py` beside it, which the composition
  mounts into the proxy.

`deployments/example/` is the composition this repository is tested
against.

## A local run

    make env
    make up

`make env` copies `.env.example` to `.env`, generates a Postgres
password, a webhook secret and a proxy key in it, and renders the
templates from it into `env/`. Fill in the rest of `.env` and run
`make env` again to render the change. `make up` creates the edge
network if the host has none and brings the composition up. `make
down` stops it and keeps the database.

No service publishes a port on the host. To call one, run the call in
a container:

    docker compose -f deployments/example/docker-compose.yml \
        exec ingress python -c \
        "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/healthz').read())"

## A deployment of your own

1. Copy `deployments/example/` to `deployments/{environment}/`, where
   `{environment}` is your name for the host or the stage.
2. In its `.env`, set `CLIENT` to your organisation, `ENVIRONMENT` to
   the directory's name, and `SOLUTION` to the name the compose
   project, the edge network and the aliases take. Keep `SOLUTION` as
   `bugflow` unless two servers share a host.
3. Render the templates into `env/` with your values. Any Jinja
   renderer will do if it stops on a variable with no value: Ansible's
   `template` module does, and so does
   `deployments/scripts/render_env.py`, which reads a file of
   `name=value` lines.
4. Create the edge network: `docker network create bugflow-edge`.
5. Bring the composition up:

       docker compose -f deployments/{environment}/docker-compose.yml up -d --build

The tests under `deployments/tests/` read every composition under
`deployments/`, so a copy is held to the same rules as the example.

## The settings

A deployer supplies the variables that begin `bugflow_`, and the
secrets, which begin `vault_bugflow_`. A hosting platform supplies the
four that begin `project_`. A deployer with no such platform supplies
those too.

A variable with no default and no "not written" in its description is
required: a render without it fails and names it.

The Postgres password is written into a database address, so it must
hold only letters, digits, `-`, `.`, `_` and `~`.

### The database and the workflow engine

| Variable | Read by | Is |
|---|---|---|
| `bugflow_postgres_user` | `postgres`, `temporal`, and every program in its database address | The Postgres user |
| `vault_bugflow_postgres_password` | The same | That user's password. Postgres reads it only when it creates its data volume |
| `bugflow_database` | `postgres` and every program | The name of the database the programs keep their records in |
| `bugflow_database_scripts` | `migrate`, `archive` | The directories of this deployment's own database scripts, a branch of the package's, separated by whitespace: paths in the image, or package resources such as `their_package.migrations:versions`. Not written if empty, and then the package's scripts alone are run |
| `bugflow_temporal_namespace` | `worker`, `ingress`, `archive` | The Temporal namespace. Default `default` |
| `bugflow_temporal_task_queue` | `worker`, `ingress`, `archive` | The task queue the worker listens on. Default `bugflow` |
| `bugflow_temporal_ui_url` | `ingress` | The address people reach the workflow console at. Not written if empty |

### Tenants

A tenant is an area of responsibility with a review worker of its own
on the server, each in a Temporal namespace of its own (ADR 010). Each
tenant has a policy deployment in force of its own, sent by its own
binding's pipeline, and its worker reads it and the settings of the
gnomes it holds (ADR 011). A server with one tenant sets none of these.

| Variable | Read by | Is |
|---|---|---|
| `bugflow_tenant` | `worker`, `ingress` | The tenant this worker reviews for, and the ingress's own tenant: lower case letters, digits and hyphens. Default `default` |
| `bugflow_tenants` | `ingress` | The other tenants a delivery reaches, each as `tenant=namespace/task-queue`, comma-separated: `brand=brand/bugflow-brand`. A delivery is handed to each tenant whose gnome judges the repository, in that tenant's namespace. Not written if empty |
| `bugflow_tenant_deployers` | `api` | The client that deploys each tenant's policies, as `tenant=client` pairs separated by commas, so one tenant's pipeline cannot put a deployment in force for another. A tenant not named takes any caller with `bugflow_policy_deployer_role`. Not written if empty |

A tenant's pipeline passes `--tenant` to `bugflow deploy-policies`. A
layer's name has one cadence on a server: a deployment that gives a
layer a cadence another tenant's deployment in force gives it otherwise
is refused. Two tenants may hold a reviewer of one id; each tenant's
setting of it names the tenant, and `bugflow set --tenant` says whose
setting is made where two hold the gnome (ADR 012).

### The forge

The repositories this server watches are not a variable: each a gnome
judges is watched, by `bugflow set` (ADR 008).

| Variable | Read by | Is |
|---|---|---|
| `bugflow_ingress_url` | `webhooks` | The public address a forge posts deliveries to. `bugflow webhooks` does not run without it |
| `vault_bugflow_webhook_secret` | `ingress`, `webhooks`, `poller` | What a forge signs its deliveries with |
| `vault_bugflow_webhook_secret_previous` | `ingress` | The previous secret, supplied only while the secret is rotated. Not written if empty |
| `bugflow_forge_app_id` | `worker`, `webhooks`, `poller` | The id of the GitHub App this server signs in to github.com as (ADR 009). GitHub attributes its comments, labels and statuses to the App's bot, `name[bot]`. The App's repository permissions are Contents read, Pull requests write, Issues write, Commit statuses write, Webhooks write and Metadata read. Not written if empty, and then the next two are not read |
| `vault_bugflow_forge_app_private_key` | `worker`, `webhooks`, `poller` | The App's private key, as the PEM GitHub generated, line breaks included. Required if `bugflow_forge_app_id` is given |
| `bugflow_forge_app_installations` | `worker`, `webhooks`, `poller` | The installation of the App on each owner it is installed on, as `owner=id` pairs separated by commas: `acme=12345678`. The id is the last part of the installation's address under the organisation's settings. A repository whose owner is named here is reached with a token minted for that installation, which lasts an hour and is minted again before it expires. Default empty |
| `vault_bugflow_forge_token` | `worker`, `webhooks`, `poller` | A personal access token pull requests are fetched and answered with where no App is installed on their owner: read pull requests and contents, write comments, labels and commit statuses, on the watched repositories alone. Registering webhooks also needs the right to administer a repository's hooks. GitHub attributes what it does to the person who minted it. Not written if empty |
| `vault_bugflow_forge_tokens_by_owner` | `worker`, `webhooks`, `poller` | A token for each owner that has its own, as `owner=token` pairs separated by commas: `initech=github_pat_...,acme=github_pat_...`. A repository whose owner is named here is reached with that token, before the App's, and the rest with `vault_bugflow_forge_token`. Needed where the watched repositories span organisations and the tokens are fine-grained, since such a token belongs to one organisation. Not written if empty |
| `bugflow_forgejo_url` | `worker`, `poller` | The address of a Forgejo whose pull requests are reviewed. Not written if empty |
| `vault_bugflow_forgejo_token` | `worker`, `poller` | A token for that Forgejo. Required if `bugflow_forgejo_url` is given |
| `bugflow_poll_interval_seconds` | `poller` | Seconds between polls. Default `60` |

### Applications

An application that is not a forge starts work in a tenant's worker by
a signed webhook to one of the tenant's sources,
`/hooks/{tenant}/{source}` on the ingress. The ingress checks the
signature by the Standard Webhooks scheme, and starts the workflow
`Receive` in the namespace and on the task queue the source names,
with the source's name, the delivery's headers and its body as text.
The run's id is `receive/{source}/{webhook-id}`, so a redelivery
starts nothing new (ADR 010).

| Variable | Read by | Is |
|---|---|---|
| `bugflow_hook_sources` | `ingress` | The sources, as `tenant/source=namespace/task-queue` separated by commas: `business-development/crm=business-development/crm-receive`. Not written if empty, and then the next two are not read |
| `vault_bugflow_hook_secrets` | `ingress` | Each source's secret, as `tenant/source=whsec_...` separated by commas. Every source needs one |
| `vault_bugflow_hook_secrets_previous` | `ingress` | A source's previous secret, in the same form, supplied only while it is rotated. Not written if empty |

### Models

| Variable | Read by | Is |
|---|---|---|
| `vault_bugflow_litellm_master_key` | `litellm`, `worker` | The key the proxy asks of a caller |
| `bugflow_small_model`, `bugflow_medium_model`, `bugflow_large_model` | `litellm` | The model that fills each role, as the proxy names models: a provider, a slash, and the provider's name for the model. Default empty, and the proxy does not publish a role with no model |
| `vault_bugflow_small_api_key`, `vault_bugflow_medium_api_key`, `vault_bugflow_large_api_key` | `litellm` | The key each role's model is called with. Default empty |
| `bugflow_model_class_small`, `bugflow_model_class_medium`, `bugflow_model_class_large` | `worker` | What each class of model asks the proxy for. Default the role of the class's own name |
| `bugflow_judge_model` | `worker` | One model for every class, overriding all of them. Not written if empty |
| `bugflow_judge_requests_per_second` | `worker` | Requests a second each judging queue allows, across every worker on it. Default `0.2` |
| `bugflow_judge_requests_per_second_small`, `bugflow_judge_requests_per_second_medium`, `bugflow_judge_requests_per_second_large` | `worker` | The same for one class of model. `0` is no limit. Not written if empty |
| `bugflow_tokenomic_s3_bucket` | `worker`, `litellm` | The bucket the content of every call to a model is kept in: the worker writes what it sent the proxy, what the proxy answered and a fact file of the call, and the proxy's callback writes what it sent the provider and what the provider answered. Not written if empty, and then the next four are not read |
| `bugflow_tokenomic_s3_endpoint` | `worker`, `litellm` | That bucket's S3 endpoint |
| `bugflow_tokenomic_s3_region` | `worker`, `litellm` | Its region. Default `us-east-1` |
| `vault_bugflow_tokenomic_s3_access_key`, `vault_bugflow_tokenomic_s3_secret_key` | `worker`, `litellm` | A key that reads and writes that bucket alone |

Once a policy deployment is in force that holds a policy for a model
to judge, the worker checks the proxy as it starts and does not start
until the proxy publishes all three roles. So each role needs a model
before the first deployment, even if two roles share one.

### Reviewing

| Variable | Read by | Is |
|---|---|---|
| `bugflow_periods_timezone` | `worker` | The time zone a calendar period starts and ends in, as an IANA name. Default `UTC` |
| `bugflow_discovery_owners` | `worker` | The owners on github.com whose repositories the worker lists once a day, comma-separated, keeping each that is new, renamed or archived. Default the owners `vault_bugflow_forge_tokens_by_owner` holds a token for and `bugflow_forge_app_installations` an installation on |
| `bugflow_discovery_interval_seconds` | `worker` | Seconds between those listings. `0` lists none. Default a day |
| `bugflow_review_agents` | `worker` | The reviewers this worker runs, by id, comma-separated. Not written if empty, and then every reviewer the deployment in force holds is run |
| `bugflow_policy_checks` | `worker`, `ingress`, `api`, `migrate` | The checks this server performs, comma-separated. Not written if not defined, and then they are the ones the package has. Defined and empty, a manifest naming a check is refused |
| `bugflow_review_runner` | `worker` | The runner reviews are dispatched to. The package has one, `managed`. Not written if empty, and then the next five are not read and nothing is dispatched |
| `bugflow_review_agent_model` | `worker` | The model a managed agent's sessions run, by its platform's name for it |
| `vault_bugflow_review_runner_api_key` | `worker` | The key sessions are started with. A key of its own, so that a spend limit on it does not cap the proxy |
| `vault_bugflow_review_repository_token` | `worker` | A token that can only read the watched repositories, which a session mounts them with. Never the forge token |
| `bugflow_review_completion_webhook` | `worker` | Any value says the runner's platform tells the ingress when a session stops. Not written if empty |
| `bugflow_forge_clone_url` | `worker` | The address a session clones repositories from. Not written if empty |
| `vault_bugflow_review_webhook_secret` | `ingress` | What the runner's platform signs its completion webhook with. Not written if empty, and then that route accepts nothing |

### The API

| Variable | Read by | Is |
|---|---|---|
| `bugflow_roles_claim` | `api`, `archive` | The claim of a token that lists a caller's roles |
| `bugflow_policy_deployer_role` | `api` | The role that may deploy policies |
| `project_oidc_issuer` | `api`, `archive` | The identity provider's address. Default empty |
| `project_oidc_audience` | `api`, `archive` | The audience a token must be addressed to. Default empty |
| `project_oidc_clients` | `api`, `archive` | The clients registered at the provider, by name. The API accepts tokens issued to the one named `policies-pipeline`, by its `client_id`, and to the one named `settings-page`, where there is one. Not written until `policies-pipeline` exists. The archive host accepts tokens issued to the one named `coding-agent`, unless `bugflow_archive_clients` is given |
| `project_build_sha` | `worker`, `ingress`, `api`, `migrate`, `archive` | The full git sha of the commit the image was built from, recorded with every journal entry. Not written if not defined |

| `bugflow_settings_role` | `api` | The role that may read and change what each gnome does on each repository. Not written if not defined, and then neither the settings routes nor their page is served |
| `bugflow_settings_client_id` | `api` | The public client the settings page signs a person in as, with authorisation code and PKCE, its redirect address the API's `/settings`. Default the client registered as `settings-page`, and not written if there is neither. Added to the clients the API accepts, unless `bugflow_api_clients` is given, and then it must be one of them |
| `bugflow_settings_scope` | `api` | The scopes the page asks for. Default `openid profile`. They must give a token for the audience that carries the person's roles: at Zitadel, add `urn:zitadel:iam:org:project:id:{project}:aud` and `urn:zitadel:iam:org:projects:roles` |
| `bugflow_pages_theme` | `api` | A stylesheet's path inside the container, which every page loads after its own, at `/theme.css`, so its rules override the pages'. The API does not start if it cannot read it. Not written if empty, and then the pages look as the package makes them |
| `bugflow_pages_brand` | `api` | The name each page's navigation begins with. Not written if empty, and then none |
| `bugflow_pages_icon` | `api` | An SVG file's path inside the container, which every page names as its icon, at `/icon.svg`. The API does not start if it cannot read it. Not written if empty, and then the pages name no icon |

The API does not start until its settings hold an issuer, an audience,
a client, a roles claim and a deployer role. Compose starts it again
until they do, so a first render made before the provider has
registered the client needs only a second render and `up`.

### The settings page

With a settings role and a client for the page, the API serves
`/settings`: a row for each repository the server knows of, from its
journal and from discovery, and a choice for each gnome of `off`,
`observe`, `advise` or `gate`, with its profile where it has more than
one. A repository no gnome has been set on is listed first. The page
signs the person in at the identity provider in the browser, and each
change is recorded with the person's id at the provider. A change that
would leave a watched repository with no boundary on a layer, declared
or by the layer's default, is refused. Setting a gnome there allows
nothing to spend: the repository is judged only once an allowance
covers it, as step 3 of "Before the first review" says.

While the person is signed in, each page's nav ends with their account:
their initials and name, from the ID token. It opens a panel that says
who the tokens name, when the access token expires and which roles this
server reads from it, as `GET /api/me` answers, which is where to look
when a page refuses someone. Its close button, top right, shuts it
without signing out. Its "Sign out" button forgets the tokens
and ends the person's session at the identity provider, which sends
them back to `/settings`, so the page's client needs `/settings`
registered as an address to return to after a sign-out as well as after
a sign-in. A person granted a role after signing in signs out and in
again to get a token that carries it. A theme places the account with
`nav .account`, styles its button as `.account-button` and its panel as
`.account-panel`; the panel is the body's, not the nav's.

### Archives

| Variable | Read by | Is |
|---|---|---|
| `bugflow_archive_clients` | `archive` | The clients a token may come from, comma-separated. The first is the one sealing tools are told to sign in as. Default the client registered as `coding-agent`, and not written if there is neither |
| `bugflow_archive_reader_role` | `archive` | The role that may read every ledger kept here. Default `bugflow-archive-reader` |
| `bugflow_archive_writer_role` | `archive` | The role that may also append. Default `bugflow-archive-writer` |
| `bugflow_archive_scopes` | `archive` | The scopes sealing tools are told to ask for, separated by spaces. Not written if empty, and then they ask for `openid` alone |
| `bugflow_archive_s3_bucket` | `archive`, `worker` | The bucket the archive host keeps what is sealed to it in. Not written if empty, and then the next six are not read, the host does not start and the worker indexes no archive |
| `bugflow_archive_s3_endpoint` | `archive`, `worker` | That bucket's S3 endpoint |
| `bugflow_archive_s3_region` | `archive`, `worker` | Its region. Default `us-east-1` |
| `vault_bugflow_archive_s3_access_key`, `vault_bugflow_archive_s3_secret_key` | `archive` | A key that reads and writes that bucket alone |
| `vault_bugflow_archive_reader_s3_access_key`, `vault_bugflow_archive_reader_s3_secret_key` | `worker` | A key that only reads that bucket |
| `bugflow_archive_max_upload_bytes` | `archive` | The largest append the host takes, in bytes. Not written if empty, and then it is 64 MiB |
| `bugflow_archive_protocols` | `archive` | The versions of the remote archive protocol the host serves, such as `1,2`. Not written if empty, and then every version it has |
| `bugflow_archive_retiring` | `archive` | The date after which a version stops being served, as `1=2027-01-31`. Not written if empty |

### Telemetry

| Variable | Read by | Is |
|---|---|---|
| `bugflow_otel_endpoint` | `worker`, `ingress`, `api`, `poller`, `migrate`, `archive`, `litellm` | The OTLP endpoint traces are sent to, such as `http://otel-collector:4317`. Given, the programs also write their log lines to stdout as JSON, with `level`, `msg`, `logger` and `timestamp`, and `trace_id` and `span_id` inside a trace. Not written if empty, and then nothing is exported and log lines are plain text |

A trace follows a delivery from the ingress into the workflow it
starts, and on through the worker's calls to the database, the forge
and the model proxy. Healthchecks are not traced. The model proxy
exports traces of its own only if `litellm/config.yaml` names the
`otel` callback, which the example's does not, and then to the same
endpoint, with each call's tokens and cost and never its content.

## The order

`migrate` runs first and exits. The worker, the ingress and the API
start only after it has finished without error, and none of them
changes the database's tables. Bringing a newer build up is the same
command as the first: Compose runs `migrate` again before it replaces
the programs.

## How policies reach a server

A server reviews under a policy deployment: the reviewers, policies
and doctrine of one commit of a policy repository, laid out as
[the policy package](policy-package.md) says. It holds none until it
is sent one.

A policy repository's pipeline sends one through the API:

    bugflow deploy-policies DIRECTORY --repository OWNER/NAME \
        --commit SHA --api URL

The pipeline signs in to the identity provider as a client with no
person behind it, with the four settings `bugflow deploy-policies
--help` names, and that client must hold the deployer role. With
`--check` the server parses the files and stores nothing, which is
what a pipeline runs on a pull request.

On the host, for a server no pipeline reaches yet:

    docker compose -f deployments/{environment}/docker-compose.yml \
        run --rm -v /path/to/policies:/policies:ro migrate \
        bugflow install-policies /policies \
        --repository OWNER/NAME --commit SHA

Either way the deployment is stored and put in force. The worker and
the ingress see that within a few seconds and stop, Compose starts
them again, and they read the new deployment as they start.

## A server with nothing installed

A server that was never sent a deployment starts all the same. The
ingress receives deliveries and hands them to Temporal. The worker says
`reviews nothing: no policy deployment is in force`, registers no
review workflow, and waits. Nothing is published to a pull request.
The first deployment put in force stops both, and they start again
reviewing under it.

## Before the first review

A policy deployment says how to review. Its binding's `standards.toml`
may also say which repositories are reviewed, what is published to
them, and what a review may spend, and the server applies that when
the deployment is put in force ([The policy
package](policy-package.md), "The binding"). An operator declares in
the database what the file does not say, once for each repository,
after the first deployment is in force, and may override what it says.

The commands below run on the host, in the `migrate` service's
container, which has the database's address:

    docker compose -f deployments/{environment}/docker-compose.yml \
        run --rm migrate bugflow declared

Each prints what the database holds afterwards. `OWNER/NAME` is a
repository on GitHub, and `forgejo:OWNER/NAME` is one on a Forgejo.

1. Say where each period begins.

       bugflow declare OWNER/NAME --layer pull-request --boundary 60s

   Once a deployment is in force, the worker does not start until
   every repository a gnome judges has a boundary on every layer the
   deployment holds, declared here or given by the layer's default.
   Each layer the server makes from `standards.toml` has one: `60s` on
   `pull-request`, and the `at` of its first periodic review on a
   layer a clock fires. A deployment in force sent before the server
   made the layers may hold one without a default. The worker says
   which boundaries are missing and stops, and Compose starts it again.

   For a layer an event fires, the boundary is the window a burst of
   deliveries settles in, in seconds: with `60s`, five pushes inside a
   minute are one review. A changed window applies to a pull request
   already being followed from its next delivery. For a layer a clock fires, it is where the
   period begins: `23:30`, `"SUN 23:30"`, `"1 23:30"` for a day of the
   month, or `"2026-09-01 09:00"`. A fortnight, a quarter and a year
   take only the last form. A boundary the layer's cadence in the
   deployment in force cannot take is refused, and so is a deployment
   that gives a layer a cadence a boundary declared on it cannot take.

2. Set each gnome on the repository.

       bugflow set OWNER/NAME GNOME BEHAVIOUR [--profile PROFILE]

   GNOME is a reviewer's id, and PROFILE one of the profiles the server
   made for it from the binding's `standards.toml`, `default` if left
   out. BEHAVIOUR is one of:

   - `off`: the gnome judges nothing. A gnome with no setting is off.
   - `observe`: its findings are recorded and nothing of it reaches the
     forge.
   - `advise`: its part of the comment and its commit status are
     written to the pull request. Its status never fails.
   - `gate`: the same, and its commit status fails on a `fail` verdict.

   The label is written while any gnome advises or gates. The gnomes at
   `gate` decide it; where none gates, the gnomes at `advise` do.
   `bugflow settings` prints what is set. A worker with no forge token
   does not start while a gnome advises or gates on a repository.

   A server upgraded from a release before ADR 008 runs that release's
   `bugflow settle` before this one, whose database script stops on a
   repository that declared policies and has no setting. Its binding
   drops `declarations.toml` while the server still runs that release,
   which keeps the declarations it holds when the file is absent; this
   release refuses a deployment that carries the file. Going back to
   that release finds its declarations empty, so nothing is judged
   until they are declared again.

3. Say what may be spent.

       bugflow allow OWNER/NAME --usd 2 --no-turn-limit

   An allowance is bound to a repository, a layer and a reviewer. Leave
   one out and it covers any. `OWNER/*` in place of a repository binds
   it to every repository of that owner, and an allowance per a cadence
   then counts what they spent together. Every allowance that covers a
   run applies to it, and the run gets the lowest figure of each
   resource. `--per` names the cadence the allowance is counted per.
   Without it the allowance is per `event`, which is one run.

   Nothing spends until an allowance allows it. The judge judges a pull
   request only if an allowance per `event` covers it: one bound to the
   repository, to its owner or to every repository, and to no layer and
   no reviewer. Without one, each policy the judge answers is reported
   as unanswered; a check needs no allowance and still runs. The lowest
   money limit among those allowances is the most one evaluation may
   spend. Once the evaluation has spent it, the policies not yet judged
   are reported as unanswered too.

   A reviewer dispatched to a runner is held the same way. On a pull
   request it is dispatched only if an allowance per `event` covers it:
   one bound to the repository, to its owner or to every repository, to
   that reviewer or to any, and to no layer. An allowance that names a
   layer does not cover a pull request's reviewer. A reviewer on a layer
   a clock fires is covered by an allowance that names that layer or
   none.

   An allowance per `event` with no repository covers every
   repository, including one first switched on from the settings
   page. One for `OWNER/*` covers every repository of that owner,
   quoted so that the shell does not expand the `*`:

       bugflow allow --usd 2 --no-turn-limit
       bugflow allow 'example/*' --usd 5 --no-turn-limit

   An allowance per a cadence a clock fires, such as `--per weekly`,
   refuses a dispatch once the scope has spent it in the current
   period. It is counted from a boundary: the repository's own if the
   allowance names one repository and one layer of that cadence,
   and otherwise this server's, which `bugflow cadence weekly
   --boundary "MON 00:00"` declares. With no boundary to count from, it
   refuses every dispatch it covers.

   An example with invented figures:

       bugflow allow example/repository --usd 2 --no-turn-limit
       bugflow allow example/repository --agent security --usd 1 --turns 40

   The judge stops when one evaluation of a pull request of
   `example/repository` has spent $2. The reviewer `security` is
   covered by both allowances, so each of its runs gets $1 and 40
   turns. Any other dispatched reviewer is covered by the first alone,
   and gets $2 and no limit on turns.

   `bugflow revoke OWNER/NAME --per event` removes an allowance. That
   is not the same as allowing zero, which refuses everything.

   Each change to an allowance, to a boundary of a repository or of
   this server, and to a withheld share is recorded in the policy
   journal with what it replaced and who made it, so the setting in
   force at a past evaluation can be read back. A call that changes
   nothing records nothing.

4. Bind a ledger, if this server keeps archives.

       bugflow declare OWNER/NAME --archive LEDGER
       bugflow declare OWNER/NAME --archive LEDGER --scope docs

   The archive host keeps the archive of a ledger only once an
   operator has bound it to a repository, and to a scope within it
   when the archive is a scope's own. `LEDGER` is the ledger's id, the
   UUID its events carry. Binding it again to the same place changes
   nothing. Binding it to another place moves it, and the command says
   where it was. Each binding is recorded in the journal.

5. Read it back.

       bugflow declared
       bugflow declared OWNER/NAME

   The first prints every declaration, every allowance and every
   ledger bound. The second prints what bears on one repository.

## How webhooks are registered

For repositories on github.com, run on the host:

    docker compose -f deployments/{environment}/docker-compose.yml \
        --profile webhooks run --rm webhooks

It registers a webhook on each repository on github.com that a gnome
judges, pointing at `/webhooks/github` under `bugflow_ingress_url` and
signed with the webhook secret. It changes nothing where the forge
already agrees, so it can be run on every deploy.

When the server moves to a new public address, change
`bugflow_ingress_url`, deploy, and run the registration above, which
adds a webhook for the new address. It matches webhooks by their exact
address, so the one for the old address stays and the forge goes on
posting to it. Delete it with:

    docker compose -f deployments/{environment}/docker-compose.yml \
        --profile webhooks run --rm --no-deps webhooks \
        bugflow prune-webhooks OLD_INGRESS_URL --dry-run

which lists what it would delete, then the same without `--dry-run`. It
deletes only a webhook whose address is exactly `/webhooks/github`
under OLD_INGRESS_URL, and refuses when OLD_INGRESS_URL is the
address the server answers on now.

For a repository on a Forgejo, add the webhook by hand in the
repository's settings: the address is `/webhooks/forgejo` under the
ingress's public address, and the secret is the same one.

Where a forge cannot reach the ingress, as on a laptop, the poller
stands in for the webhooks:

    docker compose -f deployments/{environment}/docker-compose.yml \
        --profile polling up -d poller

## What the composition leaves to the host

- **TLS and routing.** No service publishes a port. The host runs a
  proxy, joins it to the edge network, `{SOLUTION}-edge`, and routes a
  host name to each alias on port 8000: `{SOLUTION}-ingress` and
  `{SOLUTION}-api`. The proxy holds the certificates.
- **A login in front of the workflow console.** `{SOLUTION}-temporal-ui`
  listens on port 8080 and authenticates nobody. Route to it only
  behind a login, or not at all.
- **The edge network.** It is external to the composition, so the host
  creates it before the first `up`.
- **An identity provider for the API.** The API checks every caller's
  token itself, against the provider's published keys, so the proxy
  routes to it with no login in front. The provider needs a client for
  the policy pipeline, of the kind that signs in with no person behind
  it, holding the deployer role, with access tokens that are JWTs and
  carry the roles claim.
- **Backups.** Everything the server keeps is in the `pgdata` volume,
  unless a bucket is named for the content of model calls.

### Evaluation readers

The API also serves [recorded evaluation reads](evaluation-history.md).
These optional template inputs configure access:

| Variable | Is |
|---|---|
| `bugflow_api_clients` | Comma-separated accepted API client IDs; overrides the policy-pipeline client fallback |
| `bugflow_evaluation_admin_role` | The IDP role allowed to read all evaluations; omitted, no role grants it |
| `bugflow_evaluation_identities` | A JSON string listing issuer, subject and approved commit-email aliases; omitted, no contributor aliases are configured |

Supply actual IDP subject identifiers, not display names or login emails.
Manage aliases as access grants. Render changed settings and recreate the API
container for them to take effect. This does not change the IDP's role assignments
or invalidate tokens already issued by it.

### MCP evaluation tools

The optional `mcp` profile runs an authenticated HTTP client of the API.
[Reading evaluations through MCP](evaluation-mcp.md) describes its tools,
token exchange and provider setup. It has no database configuration.

| Variable | Is |
|---|---|
| `bugflow_mcp_issuer` | The exact trusted IDP issuer |
| `bugflow_mcp_audience` | The audience for incoming MCP tokens |
| `bugflow_mcp_clients` | Comma-separated coding-agent client IDs |
| `bugflow_mcp_roles_claim` | The role claim in provider tokens |
| `bugflow_mcp_exchange_client_id` | The confidential token-exchange client |
| `vault_bugflow_mcp_exchange_client_secret` | That client's secret |
| `bugflow_mcp_api_audience` | The API audience, distinct from the MCP audience |
| `bugflow_mcp_api_url` | The API origin; default `http://api:8000` |
| `bugflow_mcp_public_url` | The public HTTPS origin, without `/mcp` |

Apart from the API origin, defaults are empty. The MCP server refuses to start
until each setting is supplied. The default composition does not start MCP.
