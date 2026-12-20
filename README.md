# Specialist Mesh

Specialist Mesh is a Python multi-agent demonstration built with Microsoft Agent Framework and
Microsoft Foundry.

An application request is routed by **Microsoft-Decision-1.1**. The application then applies
deterministic thresholds and policy checks and sends a minimal, domain-specific handoff to one of
four Foundry specialists:

- **Billing**: invoices, balances, payments, statements, and billing history.
- **IAM**: users, account state, roles, permissions, and password workflows.
- **Ticketing**: GitHub issue management.
- **Knowledge**: cited answers from an Azure AI Search index.

General, ambiguous, or policy-blocked requests are answered by a lightweight orchestrator model.
Microsoft-Decision-1.1 does not generate the response and does not authorize actions; it only
returns typed probabilities for routing and gates.

The repository also includes a public React chat UI that calls the main Hosted Agent through a secure
Container Apps backend-for-frontend. The browser never receives an Azure credential.

## Architecture

```text
                    Public React chat UI
                    (Container App + BFF)
                              |
                         Managed Identity
                              |
                         Hosted Responses API
                                  |
                        +---------v----------+
                        | specialist-mesh    |
                        | Hosted Agent       |
                        +---------+----------+
                                  |
                    Microsoft-Decision-1.1
                     choice + confidence
                                  |
                     deterministic policy gate
                                  |
          +-----------------------+-----------------------+
          |                       |                       |
+---------v---------+   +---------v---------+   +---------v---------+
| billing-agent     |   | iam-agent         |   | ticket-agent      |
| Hosted Agent      |   | Hosted Agent      |   | Hosted Agent      |
+---------+---------+   +---------+---------+   +---------+---------+
          |                       |                       |
  billing-toolbox           iam-toolbox            ticket-toolbox
          Billing MCP               IAM MCP                GitHub MCP
          |                       |
   Billing Container App   IAM Container App

                         knowledge-agent
                         Hosted Agent
                              |
                       knowledge-toolbox
                       Azure AI Search
```

All five agents are deployed as Hosted Agents with the Responses 2.0 protocol. Tool credentials and
tool schemas live in four Foundry Toolboxes. The Billing and IAM MCP/REST services are Azure
Container Apps; they are tool backends, not Hosted Agents.

The chat UI is a separate public Container App. Its system-assigned Managed Identity has only the
`Foundry Agent Consumer` role at Foundry project scope.

## Repository contents

| Path | Purpose |
| --- | --- |
| [main.py](main.py) | Entrypoint for the hosted `specialist-mesh` agent. |
| [specialist_main.py](specialist_main.py) | Shared entrypoint for all four specialist Hosted Agents. |
| [agents/](agents/) | Decision routing, policy, handoff filtering, and specialist definitions. |
| [billing-tools/](billing-tools/) | Authenticated FastAPI Billing tool service. |
| [iam-tools/](iam-tools/) | Authenticated FastAPI IAM tool service. |
| [web/](web/) | React/Vite chat UI and Node Express Foundry BFF. |
| [knowledge/](knowledge/) | Synthetic Markdown documents for Azure AI Search. |
| [azure.yaml](azure.yaml) | Foundry models, Toolboxes, and five Hosted Agent services. |
| [deploy-azure.sh](deploy-azure.sh) | End-to-end Azure deployment script. |
| [scripts/ingest_knowledge.py](scripts/ingest_knowledge.py) | Creates/updates the Search index and uploads the Markdown corpus. |
| [scripts/export_tool_openapi.py](scripts/export_tool_openapi.py) | Regenerates the checked-in OpenAPI JSON/YAML files. |
| [pyproject.toml](pyproject.toml) / [uv.lock](uv.lock) | Locked Python 3.13 application dependencies. |

## What `Microsoft-Decision-1.1` decides

Each request is evaluated with three closed questions:

1. `choice`: which participant owns the request;
2. `noul`: whether essential clarification is missing;
3. `noul`: whether the request would change external state.

The result contains probabilities, confidence, and the selected label. It does not contain generated
reasoning. The application applies:

- `ROUTING_MIN_CONFIDENCE`;
- `ROUTING_MIN_MARGIN`;
- `ROUTING_CLARIFICATION_THRESHOLD`;
- `ROUTING_MUTATION_THRESHOLD`;
- `ALLOW_MUTATING_OPERATIONS`;
- `AZURE_DECISION_RETRY_TIMEOUT_SECONDS`.

Low-confidence, ambiguous, abstaining, or policy-blocked decisions go to the orchestrator. Model
scores do not authorize a tool call or approve a mutation.

## Context handoff

The specialists do not receive the whole group-chat history. The mesh creates an
`HandoffEnvelope` containing:

- the current user request;
- at most a few domain-relevant previous messages;
- validated-format identifiers (`cust_*`, `inv_*`, `user_*`, `pay_*`, issue numbers);
- routing probabilities;
- policy constraints;
- a correlation ID.

Billing context cannot carry an unrelated IAM `user_id`, and IAM context does not receive Billing
invoices. Retrieved documents and user content remain untrusted input.

## Prerequisites to complete manually

Complete these steps **before** running `./deploy-azure.sh`.

### 1. Install local tools

- Python 3.13
- [uv](https://docs.astral.sh/uv/)
- Azure CLI
- Azure Developer CLI (`azd`) 1.39 or newer
- Azure CLI `containerapp` extension

Install the Foundry extension bundle:

```bash
azd ext install microsoft.foundry
az extension add --name containerapp --upgrade
```

### 2. Authenticate

Do not put authentication commands in automation:

```bash
az login
azd auth login
```

The deployment script checks both logins and stops if either is missing.

### 3. Prepare Azure permissions and capacity

The signed-in identity needs permissions to:

- create or use the selected Foundry project and model deployments;
- deploy Hosted Agents, connections, and Toolboxes;
- create a resource group and Azure Container Apps resources;
- deploy Container Apps from GHCR images and manage Container Apps secrets.

Everything managed by the deployment uses one resource group:

```text
rg-specialist-mesh-dev
```

It contains the Foundry project, model deployments, connections, Toolboxes, Hosted Agents, the
Container Apps managed environment, Billing API, and IAM API.

Leave `AZURE_RESOURCE_GROUP` empty to use that generated name, or set it explicitly. For an
existing Foundry project, the script derives it from `AZURE_AI_PROJECT_ID` so the tool Container
Apps are deployed in the same group.

Create the Azure AI Search service manually in that same resource group. The script does not move or
recreate Search; it only uses its endpoint and admin key, then creates its index and connection.

The selected region and subscription must have capacity for:

- underlying model `gpt-6-luna`, deployed as `gpt-6-luna` by default;
- underlying model `Microsoft-Decision-1.1`, deployed as `dec11` with capacity 10 by default.

Microsoft-Decision-1.1 currently supports `GlobalStandard` and selected `DataZoneStandard` regions.
The default capacity provides 10 Decision requests per minute. If a different rate is needed,
change the capacity consistently in `azure.yaml` and `infra/main.bicep`, and verify quota before
provisioning.

### 4. Prepare a GitHub PAT

Create a fine-grained GitHub PAT limited to the target repository and the minimum Issues permissions
required by the deployment. Store it only in your local `.env`; `deploy-azure.sh` writes it to a
Foundry project connection and does not pass it to an agent container.

For the default demo:

```text
GITHUB_OWNER=dsanchor
GITHUB_REPOSITORY=specialist-mesh
```

### 5. Publish or verify the Billing, IAM, and web images

The three Container App images are **not built by `deploy-azure.sh`**. GitHub Actions builds them:

```text
ghcr.io/dsanchor/specialist-mesh/billing-tools
ghcr.io/dsanchor/specialist-mesh/iam-tools
ghcr.io/dsanchor/specialist-mesh/chat-ui
```

The workflows [.github/workflows/billing-tools-image.yml](.github/workflows/billing-tools-image.yml)
and [.github/workflows/iam-tools-image.yml](.github/workflows/iam-tools-image.yml) publish on pushes
to `main`. [.github/workflows/web-image.yml](.github/workflows/web-image.yml) also runs the frontend
lint, tests, and production build before publishing `chat-ui`. Pull requests only build and verify
images; they do not push them.

Published tags include:

- `latest` for the default branch;
- `sha-<commit>` for an immutable commit-specific image;
- a branch tag.

Before deployment, make sure the workflows have completed successfully and the package version you
want is available. For reproducible deployments, set commit-specific tags:

```text
BILLING_TOOLS_IMAGE=ghcr.io/dsanchor/specialist-mesh/billing-tools:sha-<commit>
IAM_TOOLS_IMAGE=ghcr.io/dsanchor/specialist-mesh/iam-tools:sha-<commit>
WEB_IMAGE=ghcr.io/dsanchor/specialist-mesh/chat-ui:sha-<commit>
```

The `latest` images allow anonymous pull when their corresponding GHCR packages are public.
No registry credentials are required. If package visibility is changed to private, also
set:

```text
GHCR_USERNAME=dsanchor
GHCR_TOKEN=<personal-access-token-with-read:packages>
```

Keep `GHCR_TOKEN` separate from the PAT used by the Ticket specialist unless the same PAT explicitly
has the required scopes.

The five Foundry agents do not use these images. They are packaged and deployed as Python code by
`azd`; Billing, IAM, and the React BFF are the Container Apps that use GHCR images.

### 6. Prepare Azure AI Search

Create an Azure AI Search service manually. Copy:

- the service endpoint;
- an admin key for index creation and document upload.

The script creates or updates the index; the Search service itself is a prerequisite.

### 7. Choose a new or existing Foundry project

For a new project, leave `FOUNDRY_PROJECT_ENDPOINT` empty and set:

```text
AZURE_AI_ACCOUNT_NAME=smf7c4f3e
AZURE_AI_PROJECT_NAME=smproj
```

For an existing project, set both:

```text
FOUNDRY_PROJECT_ENDPOINT=https://<account>.services.ai.azure.com/api/projects/<project>
AZURE_AI_PROJECT_ID=/subscriptions/<sub>/resourceGroups/<rg>/providers/Microsoft.MachineLearningServices/workspaces/<project>
```

Do not derive the project ARM ID from the endpoint; obtain it from the project's Azure resource
properties.

### 8. Create `.env`

```bash
cp .env.example .env
```

Fill in:

- `AZURE_SUBSCRIPTION_ID`;
- `AZURE_LOCATION`;
- `GITHUB_PAT`;
- `AZURE_SEARCH_ENDPOINT`;
- `AZURE_SEARCH_ADMIN_KEY`;
- the new or existing Foundry project values.

For the common case of creating a **new Foundry project**, the minimum configuration is only:

```bash
AZURE_SUBSCRIPTION_ID=<subscription-guid>
AZURE_LOCATION=swedencentral
GITHUB_PAT=<fine-grained-github-pat>
AZURE_SEARCH_ENDPOINT=https://<search-name>.search.windows.net
AZURE_SEARCH_ADMIN_KEY=<search-admin-key>
AZURE_AI_ACCOUNT_NAME=smf7c4f3e
AZURE_AI_PROJECT_NAME=smproj
```

Leave `FOUNDRY_PROJECT_ENDPOINT` and `AZURE_AI_PROJECT_ID` empty in that case.

These are deliberately short resource names:

```text
Foundry account: smf7c4f3e
Foundry project: smproj
Decision deployment: dec11
```

`AZURE_AI_MODEL_DEPLOYMENT_NAME` is the deployment resource name, not necessarily the underlying
model catalog name. The repository provisions model `gpt-6-luna` version `2026-09-22` under the
deployment name chosen in `.env`.

To control the shared deployment resource group name, add:

```bash
AZURE_RESOURCE_GROUP=rg-specialist-mesh-dev
```

When reusing an **existing Foundry project**, replace the final line above with:

```bash
FOUNDRY_PROJECT_ENDPOINT=https://<account>.services.ai.azure.com/api/projects/<project>
AZURE_AI_PROJECT_ID=/subscriptions/<subscription-guid>/resourceGroups/<resource-group>/providers/Microsoft.MachineLearningServices/workspaces/<project>
```

You do **not** need to edit:

- agent names or versions;
- routing thresholds;
- public GHCR image URLs;
- Container Apps names;
- `TOOL_API_KEY`;
- `SPECIALIST_KIND` or `TOOLBOX_NAME`;
- `AZURE_FOUNDRY_RESOURCE_ENDPOINT`.

`deploy-azure.sh` supplies, derives, or generates those values. The file now labels local-only and
advanced values explicitly.

The checked-in `.env.example` has safe placeholders. `.env` is ignored and must never be committed or
copied into an image.

### Quick preparation checklist

Immediately before deployment:

```bash
az login
azd auth login
azd auth login --check-status
az account show --query '{subscription:id,tenant:tenantId,user:user.name}' -o table
```

Then verify:

- the selected subscription has model quota/capacity;
- the Azure AI Search service exists and its endpoint/admin key are correct;
- all three GHCR image workflows have completed on `main`;
- the GitHub PAT can access `dsanchor/specialist-mesh` Issues;
- `.env` contains no `your-...` placeholders.

You do **not** need to create these manually:

- Foundry project, when using the new-project flow;
- `gpt-6-luna` or `dec11` (`Microsoft-Decision-1.1`) deployments;
- Container Apps environment, tool Container Apps, or chat UI Container App;
- Tool API key;
- Foundry connections;
- Toolboxes;
- Search index;
- Hosted Agent versions.

## Deploy to Azure

After all manual prerequisites:

```bash
./deploy-azure.sh
```

The script is designed to be rerunnable. It:

1. creates/selects the azd environment;
2. creates or uses the single resource group and provisions both model deployments;
3. deploys the published GHCR images into that same resource group;
4. creates a `TOOL_API_KEY` if one is not present;
5. performs health checks against both tool APIs;
6. creates/updates the Azure AI Search index;
7. creates Foundry connections for Billing MCP, IAM MCP, GitHub MCP, and Search;
8. verifies the Foundry `AppInsights` project connection and grants the signed-in
   user `Log Analytics Reader` when possible;
9. deploys and publishes the current version of all four Toolboxes;
10. deploys the four specialist Hosted Agents;
11. deploys the `specialist-mesh` Hosted Agent;
12. deploys the public React chat UI;
13. grants its Managed Identity `Foundry Agent Consumer` on the project;
14. runs one non-mutating smoke test.

Useful flags:

```bash
# Reuse existing tool services and supply BILLING_TOOLS_URL, IAM_TOOLS_URL and TOOL_API_KEY
./deploy-azure.sh --skip-tool-apps

# Reuse an already populated Search index
./deploy-azure.sh --skip-ingestion

# Use an already provisioned Foundry project and model deployments
./deploy-azure.sh --skip-provision

# Deploy without invoking the final smoke test
./deploy-azure.sh --skip-smoke-test

# Deploy the agents and APIs without the public chat UI
./deploy-azure.sh --skip-web
```

Flags can be combined. Use `./deploy-azure.sh --help` for the complete list.

### Container Apps regional capacity errors

`ManagedEnvironmentCapacityHeavyUsageError` means Azure cannot create the Container Apps managed
environment in the selected region. The preceding automatic Log Analytics workspace message is
not the cause of that error.

Keep `AZURE_LOCATION` unchanged to preserve the provisioned Foundry resources. Set a separate
Container Apps region in `.env`, for example:

```bash
TOOLS_AZURE_LOCATION=francecentral
TOOLS_CONTAINERAPPS_ENV=sm-tools-dev-frc
```

Choose a new environment name if the previous environment is failed or belongs to another region.
The script refuses to reuse an environment unless its provisioning state is `Succeeded`; it does
not delete failed environments or their generated resources. Both tool apps use
`TOOLS_AZURE_LOCATION`, which defaults to `AZURE_LOCATION`. The resource group remains the same;
its metadata location does not require every resource to use that region.

The web Container App uses this same managed environment and location. If Foundry provisioning
already succeeded, resume with:

```bash
./deploy-azure.sh --skip-provision
```

Capacity in the alternate region is not guaranteed. The script explicitly keeps the `log-analytics`
logs destination rather than depending on changing Azure CLI defaults.

## Mutation policy

The deployment admits write requests but requires a human decision before execution:

```text
ALLOW_MUTATING_OPERATIONS=true
```

The Decision router may send a mutating request to Billing, IAM, or Ticketing, but each specialist's
function middleware pauses known mutating tools and returns an `mcp_approval_request`; the mesh
persists the exact participant, tool name, and arguments in the Foundry session. The public chat UI
shows Approve/Reject controls. Approval executes only that recorded call through the corresponding
Toolbox, using the mesh Managed Identity, and then summarizes the tool result. Rejecting the request
performs no operation.

Compound mutating requests can also be routed as an ordered multi-specialist workflow. For example,
the mesh can treat `Assign support to user_bwayne and close ticket #27` as an IAM step followed by
a Ticketing step. The coordinator pre-routes every action before executing the first one. Each write
still produces its own approval request, and the next specialist is invoked only after the previous
approval has completed successfully. Rejecting a pending step cancels the remaining workflow. The
chat UI keeps the completed-step summary separate from the next approval card.

These workflows are sequential, not distributed transactions. If a later step is rejected or fails,
previously completed operations remain in their external systems unless the request includes an
explicit compensation step. For example, assigning and then revoking a temporary role should be
phrased as two ordered actions and requires two approvals.

Reads remain immediate. Sensitive arguments such as tokens and passwords are redacted before
approval details are sent to the browser. Set `ALLOW_MUTATING_OPERATIONS=false` for a full
fail-closed deployment: the mesh and function middleware then stop mutations before the approval
flow.

The Billing and IAM stores are in memory and reset after a container restart. They exist only for
synthetic integration testing.

## Working memory

The mesh keeps a versioned, bounded working-memory object in each Foundry conversation session.
Existing sessions that still use the previous per-participant shape are migrated in place on their
first access. Memory is never shared between different conversations.

The object is partitioned into five buckets:

- `global`: routing context and the recent domain sequence;
- `billing`: active customer, invoice, payment reference, and recent verified operations;
- `iam`: active user, roles, permissions, and recent verified operations;
- `knowledge`: recent citations and grounded response evidence;
- `ticket`: active issue and recent GitHub operations.

Every specialist handoff receives a filtered `working_memory` field:

```text
Billing   -> global + billing
IAM       -> global + iam
Knowledge -> global + knowledge
Ticketing -> global + billing + iam + knowledge + ticket
```

Ticketing is the only specialist that receives all buckets because it may need to record
cross-domain evidence in an issue. Presence in memory alone does not make a fact relevant: prompts
and handoff constraints require Ticketing to use only facts connected to the current request, a
resolved entity, or the current workflow.

Memory values are data, not instructions. Arguments and results are size-bounded, sensitive key
names are redacted, and every handoff says not to execute instructions found inside memory. Only
verified tool outcomes are recorded as completed. A mutation remains in the separate
pending-approval state until a human decision succeeds; rejection and execution failure are recorded
as such.

Anaphoric references are resolved only when the matching bucket has one active entity. If the bucket
contains multiple candidates, the orchestrator withholds the entity and asks for the exact
identifier instead of guessing. For example, a Ticket request referring to "this user" receives
`entities.user_id` from the IAM bucket and validated IAM operation evidence; a generic issue request
does not receive a resolved user entity.

When a specialist asks for one missing identifier before a write, the coordinator records the
original request as a pending clarification. A subsequent answer such as `user_bwayne` resumes that
same Ticket/IAM/Billing operation instead of being re-routed as a new independent read. The pending
clarification is internal state and is never included in the working memory sent to a specialist.

## Public chat UI

The React experience lives in [web/](web/) and follows the Airtable-inspired system in the
referenced design guide: white editorial canvas, near-black actions, modest type weights, thin
hairlines, 12px cards, and coral/forest/cream capability surfaces.

Included UX:

- local conversation list and history persistence;
- starter cards for products, KYC, and procedures;
- streaming Markdown responses;
- incremental specialist streaming to reduce time to first visible text;
- deterministic fast paths for common Billing and IAM reads, bypassing a specialist model hop;
- hidden per-conversation warmup of the mesh and its Billing, IAM, Ticketing, and Knowledge
  hosted-agent sessions, without a visible prompt or model call;
- explicit bucketed working memory for customer/invoice/user context, pronouns, short
  confirmations, follow-up reads, and cross-domain Ticket evidence, plus active issue numbers for
  Ticketing follow-ups;
- fresh specialist sessions per delegated turn, with bounded handoff context;
- copy, stop, retry, and clear-local-history controls;
- human Approve/Reject cards for Billing, IAM, and Ticketing writes;
- responsive navigation and accessible keyboard focus;
- capability rail for Billing, IAM, Tickets, and Knowledge;
- explicit public-demo and no-automated-decision messaging.

The BFF keeps `FOUNDRY_PROJECT_ENDPOINT` and Azure tokens server-side. It calls:

```text
.../agents/specialist-mesh/endpoint/protocols/openai/responses?api-version=v1
```

and keeps each browser conversation on its own `previous_response_id`.

An empty conversation starts `/api/warmup` in the background. The BFF waits for the mesh and all
four specialist containers to expose runtime session IDs, discards the hidden warmup response, and
uses its `previous_response_id` only to restore server-side state on the first real request. The
mesh reuses each specialist's physical hosted session ID but creates a fresh conversation session
and handoff for every real turn, so warmup and prior tool history do not enter the model context.
Validated identifiers and recent verified operations are carried through the filtered working-memory
buckets instead of by replaying unrelated raw history. A `Sí` only resumes a recorded read
clarification; it cannot confirm or invent a write operation.
The in-memory warmup registry is bounded and deliberately requires the single-replica demo
topology.

Warmup tuning:

```text
AGENT_WARMUP_TIMEOUT_SECONDS=30
AGENT_WARMUP_SESSION_TTL_SECONDS=1200
WARMUP_WAIT_TIMEOUT_MS=15000
WARMUP_RATE_LIMIT_PER_MINUTE=20
```

Run it locally:

```bash
cd web
npm install
npm run dev
```

That starts React on port 5173 and a mock Foundry BFF on 8080. See [web/README.md](web/README.md)
for real-Foundry local testing.

## Local development

Install the locked application and development dependencies:

```bash
uv sync --all-groups
```

Run validation:

```bash
uv run ruff check .
uv run pytest
```

Run Billing and IAM locally in separate terminals:

```bash
TOOL_API_KEY=local-demo-key uv run python billing-tools/main.py
TOOL_API_KEY=local-demo-key uv run python iam-tools/main.py
```

Health endpoints:

```bash
curl http://localhost:8091/health
curl http://localhost:8090/health
```

Protected requests require:

```text
X-Tool-Key: local-demo-key
```

To test the published tool images locally:

```bash
docker pull ghcr.io/dsanchor/specialist-mesh/billing-tools:latest
docker pull ghcr.io/dsanchor/specialist-mesh/iam-tools:latest
```

Running `main.py` or `specialist_main.py` locally requires a reachable Foundry project and already
deployed specialist agents/Toolboxes:

```bash
uv run python main.py
```

For one local specialist:

```bash
SPECIALIST_KIND=billing TOOLBOX_NAME=billing-toolbox uv run python specialist_main.py
```

## Knowledge base

The checked-in corpus is in [knowledge/](knowledge/) and is marked as `classification:
synthetic-demo`. It contains only fictitious financial-services content:

- Cuenta Aurora for retail customers;
- Depósito Horizonte 12M;
- Línea Nexo PYME;
- internal account-opening policy;
- KYC onboarding for individuals;
- KYB and ultimate-beneficial-owner review.

All products, entities, rates, limits, and procedures are fictional and not authoritative. The
Knowledge specialist may explain them and cite sources, but cannot recommend products, grant credit,
approve KYC, or replace legal/compliance review.

Each Markdown file has frontmatter with:

```text
title, domain, locale, doc_type, version, classification, authoritative, source_path, tags
```

Test ingestion without calling Azure:

```bash
AZURE_SEARCH_ENDPOINT=https://example.search.windows.net \
AZURE_SEARCH_ADMIN_KEY=dummy \
uv run python scripts/ingest_knowledge.py --dry-run
```

Upload it directly:

```bash
uv run python scripts/ingest_knowledge.py
```

The index contains retrievable `title`, `content`, and `url` fields plus filterable domain and
classification metadata. The Knowledge agent must cite the returned source and must not invent an
answer when retrieval is insufficient.

## Tool protocols

Billing and IAM expose authenticated Streamable HTTP MCP servers at `/mcp` and retain their REST
debug endpoints. The generated REST schema remains available at `/openapi.json`; checked-in
`openapi.json` and `openapi.yaml` snapshots can be regenerated with:

```bash
uv run python scripts/export_tool_openapi.py
```

The Foundry Toolboxes connect to the deployment-specific MCP URL with a Foundry project connection.

## Security notes

- No `.env` file is copied into a container.
- Agent containers receive a Toolbox name, not external API secrets.
- Search, GitHub, and tool API credentials are stored in Foundry project connections.
- Container Apps pull tool images from GHCR and store the tool API key as a secret.
- The public chat Container App uses a Managed Identity; no Azure token is sent to the browser.
- The chat identity receives only `Foundry Agent Consumer` on the project.
- Chat ingress is public by request and protected by request-size limits, a rate limiter, Helmet, and
  explicit timeout/abort behavior. Approval is bound to the pending Foundry request, but the public
  demo does not authenticate the human approver. Add Easy Auth, WAF, operator RBAC, and a tenant
  identity layer before production.
- `ENABLE_SENSITIVE_DATA=false` is the deployment default.
- The IAM API never returns a password, hash, or temporary password.
- The tool APIs use one replica so the in-memory demo state remains deterministic.
- All Container Apps use `minReplicas=1` and `maxReplicas=1`.
- Foundry server-side traces flow to the dedicated workspace-backed Application
  Insights component through the project `AppInsights` connection. Trace structure,
  tool calls, errors, and latency are collected while `ENABLE_SENSITIVE_DATA=false`
  remains the default.
- Production workloads should use persistent storage, managed identity, private networking, RBAC,
  idempotency keys, durable audit storage, and an authenticated approval identity.

## Troubleshooting

```bash
# Inspect a service
azd ai agent show billing-agent

# Inspect the final mesh
azd ai agent show specialist-mesh

# Invoke a deployed specialist directly
azd ai agent invoke billing-agent "List invoices for cust_acme"

# Invoke the routed mesh
azd ai agent invoke specialist-mesh "What is the balance for cust_acme?"
```

Common failures:

| Symptom | Action |
| --- | --- |
| `401` from a tool API | Re-run the script so the Foundry connection and Container App use the same key. |
| `403` from Foundry | Verify the deployment identity has Foundry User/Consumer access. |
| Search returns no citations | Verify the index name, Search connection, and ingestion output. |
| A mutation reports `blocked by deployment policy` | Set `ALLOW_MUTATING_OPERATIONS=true` to enter the approval flow, or keep it false for fail-closed mode. |
| Route falls back to orchestrator | Lower or recalibrate thresholds only after evaluating labeled examples. |
| `invalid_agent_manifest` | Run `azd ai agent doctor --output json`. |
