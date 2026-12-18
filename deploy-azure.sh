#!/usr/bin/env bash

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-${ROOT_DIR}/.env}"
SKIP_TOOL_APPS=false
SKIP_INGESTION=false
SKIP_PROVISION=false
SKIP_SMOKE_TEST=false
SKIP_WEB=false

usage() {
  cat <<'EOF'
Usage: ./deploy-azure.sh [options]

Options:
  --env-file PATH       Load deployment configuration from PATH. Default: .env
  --skip-tool-apps      Reuse BILLING_TOOLS_URL and IAM_TOOLS_URL instead of deploying GHCR images.
  --skip-ingestion      Reuse the existing Azure AI Search index without uploading knowledge/Markdown.
  --skip-provision      Skip azd provision when the Foundry project and model deployments already exist.
  --skip-smoke-test     Do not invoke the deployed mesh after deployment.
  --skip-web            Do not deploy the public React chat UI Container App.
  -h, --help            Show this help.
EOF
}

while (($#)); do
  case "$1" in
    --env-file)
      [[ $# -ge 2 ]] || { echo "Missing path after --env-file." >&2; exit 2; }
      ENV_FILE="$2"
      shift 2
      ;;
    --skip-tool-apps)
      SKIP_TOOL_APPS=true
      shift
      ;;
    --skip-ingestion)
      SKIP_INGESTION=true
      shift
      ;;
    --skip-provision)
      SKIP_PROVISION=true
      shift
      ;;
    --skip-smoke-test)
      SKIP_SMOKE_TEST=true
      shift
      ;;
    --skip-web)
      SKIP_WEB=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

cd "$ROOT_DIR"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE. Copy .env.example to .env and edit it first." >&2
  exit 2
fi

# The file is user-controlled deployment configuration, not agent input.
# shellcheck disable=SC1090
set -a
source "$ENV_FILE"
set +a

log() {
  printf '\n[deploy] %s\n' "$*"
}

fail() {
  echo "[deploy] ERROR: $*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command not found: $1"
}

require_value() {
  local name="$1"
  local value="${!name:-}"
  [[ -n "$value" ]] || fail "$name is required in $ENV_FILE."
  case "$value" in
    *your-*)
      fail "$name still contains an example placeholder."
      ;;
  esac
}

azd_foundry() {
  AZURE_DEV_USER_AGENT=microsoft_foundry_skill azd "$@"
}

get_azd_value() {
  azd_foundry env get-value "$1" 2>/dev/null || true
}

for command in az azd curl python3.13; do
  require_command "$command"
done

require_value AZD_ENV_NAME
require_value AZURE_SUBSCRIPTION_ID
require_value AZURE_LOCATION
require_value GITHUB_PAT
require_value AZURE_SEARCH_ENDPOINT
require_value AZURE_SEARCH_INDEX_NAME

az account show --output none 2>/dev/null || \
  fail "Azure CLI is not authenticated. Run 'az login' manually and retry."
azd_foundry auth login --check-status --no-prompt >/dev/null 2>&1 || \
  fail "Azure Developer CLI is not authenticated. Run 'azd auth login' manually and retry."

az account set --subscription "$AZURE_SUBSCRIPTION_ID"

if azd_foundry env select "$AZD_ENV_NAME" --no-prompt >/dev/null 2>&1; then
  log "Selected azd environment $AZD_ENV_NAME."
else
  log "Creating azd environment $AZD_ENV_NAME."
  azd_foundry env new "$AZD_ENV_NAME" \
    --subscription "$AZURE_SUBSCRIPTION_ID" \
    --location "$AZURE_LOCATION" \
    --no-prompt
fi

ENV_SUFFIX="$(
  printf '%s' "${AZD_ENV_NAME}" \
    | tr '[:upper:]_' '[:lower:]-' \
    | sed -E 's/[^a-z0-9-]+/-/g; s/^-+//; s/-+$//; s/--+/-/g' \
    | cut -c1-12
)"
ENV_SUFFIX="${ENV_SUFFIX:-dev}"

log "Writing non-secret deployment configuration to the azd environment."
azd_foundry env set AZURE_SUBSCRIPTION_ID "$AZURE_SUBSCRIPTION_ID"
azd_foundry env set AZURE_LOCATION "$AZURE_LOCATION"
azd_foundry env set AZURE_SEARCH_INDEX_NAME "$AZURE_SEARCH_INDEX_NAME"
azd_foundry env set GITHUB_OWNER "${GITHUB_OWNER:-dsanchor}"
azd_foundry env set GITHUB_REPOSITORY "${GITHUB_REPOSITORY:-specialist-mesh}"
BILLING_TOOLS_IMAGE="${BILLING_TOOLS_IMAGE:-ghcr.io/${GITHUB_OWNER:-dsanchor}/${GITHUB_REPOSITORY:-specialist-mesh}/billing-tools:latest}"
IAM_TOOLS_IMAGE="${IAM_TOOLS_IMAGE:-ghcr.io/${GITHUB_OWNER:-dsanchor}/${GITHUB_REPOSITORY:-specialist-mesh}/iam-tools:latest}"
WEB_IMAGE="${WEB_IMAGE:-ghcr.io/${GITHUB_OWNER:-dsanchor}/${GITHUB_REPOSITORY:-specialist-mesh}/chat-ui:latest}"
azd_foundry env set AZURE_AI_MODEL_DEPLOYMENT_NAME \
  "${AZURE_AI_MODEL_DEPLOYMENT_NAME:-gpt-6-luna}"
azd_foundry env set AZURE_DECISION_DEPLOYMENT_NAME \
  "${AZURE_DECISION_DEPLOYMENT_NAME:-dec11}"
azd_foundry env set ROUTING_MIN_CONFIDENCE "${ROUTING_MIN_CONFIDENCE:-0.55}"
azd_foundry env set ROUTING_MIN_MARGIN "${ROUTING_MIN_MARGIN:-0.15}"
azd_foundry env set ROUTING_CLARIFICATION_THRESHOLD \
  "${ROUTING_CLARIFICATION_THRESHOLD:-0.60}"
azd_foundry env set ROUTING_MUTATION_THRESHOLD \
  "${ROUTING_MUTATION_THRESHOLD:-0.65}"
azd_foundry env set ROUTING_MAX_CONTEXT_MESSAGES \
  "${ROUTING_MAX_CONTEXT_MESSAGES:-6}"
azd_foundry env set AZURE_DECISION_TIMEOUT_SECONDS \
  "${AZURE_DECISION_TIMEOUT_SECONDS:-30}"
azd_foundry env set AZURE_DECISION_RETRY_TIMEOUT_SECONDS \
  "${AZURE_DECISION_RETRY_TIMEOUT_SECONDS:-90}"
azd_foundry env set ALLOW_MUTATING_OPERATIONS \
  "${ALLOW_MUTATING_OPERATIONS:-true}"

if [[ -n "${FOUNDRY_PROJECT_ENDPOINT:-}" ]]; then
  require_value AZURE_AI_PROJECT_ID
  if [[ -z "${AZURE_RESOURCE_GROUP:-}" && "$AZURE_AI_PROJECT_ID" =~ /resourceGroups/([^/]+)/ ]]; then
    AZURE_RESOURCE_GROUP="${BASH_REMATCH[1]}"
  fi
  [[ -n "${AZURE_RESOURCE_GROUP:-}" ]] || \
    fail "Could not determine the existing Foundry resource group from AZURE_AI_PROJECT_ID."
  azd_foundry env set FOUNDRY_PROJECT_ENDPOINT "$FOUNDRY_PROJECT_ENDPOINT"
  azd_foundry env set AZURE_AI_PROJECT_ID "$AZURE_AI_PROJECT_ID"
  azd_foundry env set AZURE_RESOURCE_GROUP "$AZURE_RESOURCE_GROUP"
else
  require_value AZURE_AI_PROJECT_NAME
  require_value AZURE_AI_ACCOUNT_NAME
  AZURE_RESOURCE_GROUP="${AZURE_RESOURCE_GROUP:-rg-specialist-mesh-${ENV_SUFFIX}}"
  azd_foundry env set AZURE_RESOURCE_GROUP "$AZURE_RESOURCE_GROUP"
  azd_foundry env set AZURE_AI_ACCOUNT_NAME "$AZURE_AI_ACCOUNT_NAME"
  azd_foundry env set AZURE_AI_PROJECT_NAME "$AZURE_AI_PROJECT_NAME"
fi

# azd resolves all hosted service blocks while provisioning. Use temporary values for
# the external tool services; the script replaces them before the toolbox deployment.
azd_foundry env set BILLING_TOOLS_URL "${BILLING_TOOLS_URL:-https://placeholder.invalid}"
azd_foundry env set IAM_TOOLS_URL "${IAM_TOOLS_URL:-https://placeholder.invalid}"
azd_foundry env set AZURE_FOUNDRY_RESOURCE_ENDPOINT \
  "${AZURE_FOUNDRY_RESOURCE_ENDPOINT:-https://placeholder.invalid}"

if [[ "$SKIP_PROVISION" == false ]]; then
  log "Provisioning the Foundry project and model deployments."
  azd_foundry provision --no-prompt
fi

FOUNDRY_PROJECT_ENDPOINT="$(get_azd_value FOUNDRY_PROJECT_ENDPOINT)"
[[ -n "$FOUNDRY_PROJECT_ENDPOINT" ]] || \
  fail "FOUNDRY_PROJECT_ENDPOINT was not produced by azd. Check azd provision output."

if [[ "$FOUNDRY_PROJECT_ENDPOINT" == *"/api/projects/"* ]]; then
  AZURE_FOUNDRY_RESOURCE_ENDPOINT="${FOUNDRY_PROJECT_ENDPOINT%%/api/projects/*}"
else
  require_value AZURE_FOUNDRY_RESOURCE_ENDPOINT
fi
azd_foundry env set AZURE_FOUNDRY_RESOURCE_ENDPOINT \
  "$AZURE_FOUNDRY_RESOURCE_ENDPOINT"

APPLICATION_INSIGHTS_RESOURCE_ID="$(
  get_azd_value AZURE_APPLICATION_INSIGHTS_RESOURCE_ID
)"
if [[ "$APPLICATION_INSIGHTS_RESOURCE_ID" == \
  /subscriptions/*/providers/Microsoft.Insights/components/* ]]; then
  APPLICATION_INSIGHTS_CONNECTION_NAME="$(
    get_azd_value AZURE_AI_PROJECT_APPINSIGHTS_CONNECTION_NAME
  )"
  [[ -n "$APPLICATION_INSIGHTS_CONNECTION_NAME" ]] || \
    fail "AZURE_AI_PROJECT_APPINSIGHTS_CONNECTION_NAME was not produced by azd."
  azd_foundry ai connection show "$APPLICATION_INSIGHTS_CONNECTION_NAME" \
    --project-endpoint "$FOUNDRY_PROJECT_ENDPOINT" \
    --output json >/dev/null

  VIEWER_OBJECT_ID="${APPLICATION_INSIGHTS_VIEWER_OBJECT_ID:-}"
  if [[ -z "$VIEWER_OBJECT_ID" ]]; then
    VIEWER_OBJECT_ID="$(az ad signed-in-user show \
      --query id \
      --output tsv 2>/dev/null || true)"
  fi
  if [[ -n "$VIEWER_OBJECT_ID" ]]; then
    assignment_count="$(az role assignment list \
      --assignee "$VIEWER_OBJECT_ID" \
      --scope "$APPLICATION_INSIGHTS_RESOURCE_ID" \
      --role "Log Analytics Reader" \
      --query 'length(@)' \
      --output tsv)"
    if [[ "$assignment_count" -eq 0 ]]; then
      az role assignment create \
        --assignee-object-id "$VIEWER_OBJECT_ID" \
        --assignee-principal-type User \
        --role "Log Analytics Reader" \
        --scope "$APPLICATION_INSIGHTS_RESOURCE_ID" \
        --output none
      log "Granted Log Analytics Reader to the current user on Application Insights."
    fi
  else
    log "Application Insights viewer RBAC was not changed; no user principal was available."
  fi
else
  log "Application Insights was not provisioned in this deployment."
fi

if [[ -z "${TOOL_API_KEY:-}" || "${TOOL_API_KEY:-}" == "replace-with-a-long-random-value" ]]; then
  TOOL_API_KEY="$(get_azd_value TOOL_API_KEY)"
fi
if [[ -z "$TOOL_API_KEY" ]]; then
  [[ "$SKIP_TOOL_APPS" == false ]] || \
    fail "TOOL_API_KEY is required when --skip-tool-apps is used."
  TOOL_API_KEY="$(python3.13 -c 'import secrets; print(secrets.token_urlsafe(40))')"
  azd_foundry env set TOOL_API_KEY "$TOOL_API_KEY"
  log "Generated and stored a tool API key in the azd environment."
fi

if [[ "$SKIP_TOOL_APPS" == false ]]; then
  require_command curl
  TOOLS_RESOURCE_GROUP="$AZURE_RESOURCE_GROUP"
  TOOLS_AZURE_LOCATION="${TOOLS_AZURE_LOCATION:-$AZURE_LOCATION}"
  TOOLS_CONTAINERAPPS_ENV="${TOOLS_CONTAINERAPPS_ENV:-sm-tools-${ENV_SUFFIX}}"
  BILLING_TOOLS_APP_NAME="${BILLING_TOOLS_APP_NAME:-sm-billing-${ENV_SUFFIX}}"
  IAM_TOOLS_APP_NAME="${IAM_TOOLS_APP_NAME:-sm-iam-${ENV_SUFFIX}}"

  log "Preparing Container Apps environment $TOOLS_CONTAINERAPPS_ENV in $TOOLS_AZURE_LOCATION."
  az provider register --namespace Microsoft.App --wait --only-show-errors
  az provider register --namespace Microsoft.OperationalInsights --wait --only-show-errors
  az group create \
    --name "$TOOLS_RESOURCE_GROUP" \
    --location "$AZURE_LOCATION" \
    --output none
  if TOOLS_ENV_STATE="$(az containerapp env show \
    --name "$TOOLS_CONTAINERAPPS_ENV" \
    --resource-group "$TOOLS_RESOURCE_GROUP" \
    --query properties.provisioningState \
    --output tsv 2>/dev/null)"; then
    [[ "$TOOLS_ENV_STATE" == "Succeeded" ]] || \
      fail "Container Apps environment $TOOLS_CONTAINERAPPS_ENV is in state '$TOOLS_ENV_STATE'. Set TOOLS_CONTAINERAPPS_ENV to a new name and TOOLS_AZURE_LOCATION to a region with capacity. No existing environment was deleted."
  else
    az containerapp env create \
      --name "$TOOLS_CONTAINERAPPS_ENV" \
      --resource-group "$TOOLS_RESOURCE_GROUP" \
      --location "$TOOLS_AZURE_LOCATION" \
      --logs-destination log-analytics \
      --output none || \
      fail "Could not create Container Apps environment $TOOLS_CONTAINERAPPS_ENV in $TOOLS_AZURE_LOCATION. If Azure reports regional capacity exhaustion, choose another TOOLS_AZURE_LOCATION and a new TOOLS_CONTAINERAPPS_ENV name; keep AZURE_LOCATION unchanged for Foundry."
  fi

  deploy_tool_app() {
    local app_name="$1"
    local image="$2"
    local port="$3"
    local registry_args=()

    if [[ -n "${GHCR_TOKEN:-}" ]]; then
      require_value GHCR_USERNAME
      registry_args+=(
        --registry-server ghcr.io
        --registry-username "$GHCR_USERNAME"
        --registry-password "$GHCR_TOKEN"
      )
    fi

    log "Deploying $app_name from $image."
    az containerapp up \
      --name "$app_name" \
      --resource-group "$TOOLS_RESOURCE_GROUP" \
      --location "$TOOLS_AZURE_LOCATION" \
      --environment "$TOOLS_CONTAINERAPPS_ENV" \
      --image "$image" \
      "${registry_args[@]}" \
      --ingress external \
      --target-port "$port"

    az containerapp secret set \
      --name "$app_name" \
      --resource-group "$TOOLS_RESOURCE_GROUP" \
      --secrets "tool-api-key=${TOOL_API_KEY}" \
      --output none
    az containerapp update \
      --name "$app_name" \
      --resource-group "$TOOLS_RESOURCE_GROUP" \
      --set-env-vars "TOOL_API_KEY=secretref:tool-api-key" \
      --min-replicas 1 \
      --max-replicas 1 \
      --output none
  }

  deploy_tool_app "$BILLING_TOOLS_APP_NAME" "$BILLING_TOOLS_IMAGE" 8091
  deploy_tool_app "$IAM_TOOLS_APP_NAME" "$IAM_TOOLS_IMAGE" 8090

  BILLING_FQDN="$(az containerapp show \
    --name "$BILLING_TOOLS_APP_NAME" \
    --resource-group "$TOOLS_RESOURCE_GROUP" \
    --query properties.configuration.ingress.fqdn \
    --output tsv)"
  IAM_FQDN="$(az containerapp show \
    --name "$IAM_TOOLS_APP_NAME" \
    --resource-group "$TOOLS_RESOURCE_GROUP" \
    --query properties.configuration.ingress.fqdn \
    --output tsv)"
  BILLING_TOOLS_URL="https://${BILLING_FQDN}"
  IAM_TOOLS_URL="https://${IAM_FQDN}"

  for check in \
    "${BILLING_TOOLS_URL}/health" \
    "${IAM_TOOLS_URL}/health"; do
    healthy=false
    for _ in $(seq 1 30); do
      if curl --fail --silent --show-error "$check" >/dev/null; then
        healthy=true
        break
      fi
      sleep 5
    done
    [[ "$healthy" == true ]] || fail "Health check failed for $check."
  done
else
  require_value BILLING_TOOLS_URL
  require_value IAM_TOOLS_URL
fi

azd_foundry env set BILLING_TOOLS_URL "$BILLING_TOOLS_URL"
azd_foundry env set IAM_TOOLS_URL "$IAM_TOOLS_URL"

if [[ "$SKIP_INGESTION" == false ]]; then
  require_value AZURE_SEARCH_ADMIN_KEY
  log "Creating/updating the knowledge index and uploading synthetic Markdown."
  AZURE_SEARCH_ENDPOINT="$AZURE_SEARCH_ENDPOINT" \
    AZURE_SEARCH_ADMIN_KEY="$AZURE_SEARCH_ADMIN_KEY" \
    AZURE_SEARCH_INDEX_NAME="$AZURE_SEARCH_INDEX_NAME" \
    KNOWLEDGE_SOURCE_BASE_URL="${KNOWLEDGE_SOURCE_BASE_URL:-https://github.com/dsanchor/specialist-mesh/blob/main}" \
    python3.13 scripts/ingest_knowledge.py
fi

log "Creating or refreshing Foundry project connections."
azd_foundry ai connection create billing-api-connection \
  --kind remote-tool \
  --target "${BILLING_TOOLS_URL%/}/mcp" \
  --auth-type custom-keys \
  --custom-key "X-Tool-Key=${TOOL_API_KEY}" \
  --project-endpoint "$FOUNDRY_PROJECT_ENDPOINT" \
  --force \
  --no-prompt \
  --output json >/dev/null
azd_foundry ai connection create iam-api-connection \
  --kind remote-tool \
  --target "${IAM_TOOLS_URL%/}/mcp" \
  --auth-type custom-keys \
  --custom-key "X-Tool-Key=${TOOL_API_KEY}" \
  --project-endpoint "$FOUNDRY_PROJECT_ENDPOINT" \
  --force \
  --no-prompt \
  --output json >/dev/null
azd_foundry ai connection create github-mcp-connection \
  --kind remote-tool \
  --target https://api.githubcopilot.com/mcp/x/issues \
  --auth-type custom-keys \
  --custom-key "Authorization=Bearer ${GITHUB_PAT}" \
  --project-endpoint "$FOUNDRY_PROJECT_ENDPOINT" \
  --force \
  --no-prompt \
  --output json >/dev/null

SEARCH_ADMIN_KEY="${AZURE_SEARCH_ADMIN_KEY:-}"
[[ -n "$SEARCH_ADMIN_KEY" ]] || \
  fail "AZURE_SEARCH_ADMIN_KEY is required to create the Foundry Search connection."
azd_foundry ai connection create knowledge-search-connection \
  --kind cognitive-search \
  --target "${AZURE_SEARCH_ENDPOINT%/}/" \
  --auth-type api-key \
  --key "$SEARCH_ADMIN_KEY" \
  --project-endpoint "$FOUNDRY_PROJECT_ENDPOINT" \
  --force \
  --no-prompt \
  --output json >/dev/null

log "Deploying Toolboxes."
for service in billing-toolbox iam-toolbox ticket-toolbox knowledge-toolbox; do
  azd_foundry deploy "$service" --no-prompt
  toolbox_version="$(
    azd_foundry ai toolbox versions list "$service" --output json \
      | python3.13 -c \
        'import json,sys; versions=json.load(sys.stdin).get("versions", []); print(max((item["version"] for item in versions), key=int, default=""))'
  )"
  [[ -n "$toolbox_version" ]] || \
    fail "Could not determine the deployed version for $service."
  azd_foundry ai toolbox publish "$service" "$toolbox_version" --no-prompt
done

log "Deploying specialist Hosted Agents."
for service in billing-agent iam-agent ticket-agent knowledge-agent; do
  azd_foundry deploy "$service" --no-prompt
done

log "Deploying the decision-routed mesh Hosted Agent."
azd_foundry deploy specialist-mesh --no-prompt

grant_hosted_agent_runtime_access() {
  local project_id="$1"
  local account_id="${project_id%%/projects/*}"
  local role_granted=false

  log "Ensuring Hosted Agent runtime access to Foundry models and provider endpoints."
  for service in billing-agent iam-agent ticket-agent knowledge-agent specialist-mesh; do
    principal_id="$(
      azd_foundry ai agent show "$service" --output json \
        | python3.13 -c \
          'import json,sys; print(json.load(sys.stdin).get("instance_identity", {}).get("principal_id", ""))'
    )"
    [[ -n "$principal_id" ]] || fail "Could not resolve the identity for $service."

    assignment_count="$(az role assignment list \
      --assignee "$principal_id" \
      --scope "$account_id" \
      --role "Foundry User" \
      --query 'length(@)' \
      --output tsv)"
    if [[ "$assignment_count" -eq 0 ]]; then
      az role assignment create \
        --assignee-object-id "$principal_id" \
        --assignee-principal-type ServicePrincipal \
        --role "Foundry User" \
        --scope "$account_id" \
        --output none
      role_granted=true
      log "Granted Foundry User to $service at account scope."
    fi
  done

  if [[ "$role_granted" == true ]]; then
    log "Waiting for Foundry runtime RBAC propagation."
    sleep 60
  fi
}

grant_hosted_agent_runtime_access "$(get_azd_value AZURE_AI_PROJECT_ID)"

if [[ "$SKIP_WEB" == false ]]; then
  WEB_APP_NAME="${WEB_APP_NAME:-sm-chat-${ENV_SUFFIX}}"
  TOOLS_AZURE_LOCATION="${TOOLS_AZURE_LOCATION:-$AZURE_LOCATION}"
  TOOLS_CONTAINERAPPS_ENV="${TOOLS_CONTAINERAPPS_ENV:-sm-tools-${ENV_SUFFIX}}"
  registry_args=()
  if [[ -n "${GHCR_TOKEN:-}" ]]; then
    require_value GHCR_USERNAME
    registry_args+=(
      --registry-server ghcr.io
      --registry-username "$GHCR_USERNAME"
      --registry-password "$GHCR_TOKEN"
    )
  fi

  az provider register --namespace Microsoft.App --wait --only-show-errors
  az provider register --namespace Microsoft.OperationalInsights --wait --only-show-errors
  az group create \
    --name "$AZURE_RESOURCE_GROUP" \
    --location "$AZURE_LOCATION" \
    --output none
  if WEB_TOOLS_ENV_STATE="$(az containerapp env show \
    --name "$TOOLS_CONTAINERAPPS_ENV" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --query properties.provisioningState \
    --output tsv 2>/dev/null)"; then
    [[ "$WEB_TOOLS_ENV_STATE" == "Succeeded" ]] || \
      fail "Container Apps environment $TOOLS_CONTAINERAPPS_ENV is in state '$WEB_TOOLS_ENV_STATE'."
  else
    az containerapp env create \
      --name "$TOOLS_CONTAINERAPPS_ENV" \
      --resource-group "$AZURE_RESOURCE_GROUP" \
      --location "$TOOLS_AZURE_LOCATION" \
      --logs-destination log-analytics \
      --output none
  fi

  log "Deploying the public React chat UI from $WEB_IMAGE."
  az containerapp up \
    --name "$WEB_APP_NAME" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --location "$TOOLS_AZURE_LOCATION" \
    --environment "$TOOLS_CONTAINERAPPS_ENV" \
    --image "$WEB_IMAGE" \
    "${registry_args[@]}" \
    --ingress external \
    --target-port 8080

  az containerapp identity assign \
    --name "$WEB_APP_NAME" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --system-assigned \
    --output none
  az containerapp update \
    --name "$WEB_APP_NAME" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --set-env-vars \
      "FOUNDRY_PROJECT_ENDPOINT=$FOUNDRY_PROJECT_ENDPOINT" \
      "ORCHESTRATOR_AGENT_NAME=specialist-mesh" \
      "MOCK_AGENT=false" \
      "PORT=8080" \
      "CHAT_RATE_LIMIT_PER_MINUTE=${CHAT_RATE_LIMIT_PER_MINUTE:-30}" \
      "WARMUP_WAIT_TIMEOUT_MS=${WARMUP_WAIT_TIMEOUT_MS:-15000}" \
      "WARMUP_RATE_LIMIT_PER_MINUTE=${WARMUP_RATE_LIMIT_PER_MINUTE:-20}" \
    --min-replicas 1 \
    --max-replicas 1 \
    --output none

  WEB_PRINCIPAL_ID="$(az containerapp show \
    --name "$WEB_APP_NAME" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --query identity.principalId \
    --output tsv)"
  AZURE_AI_PROJECT_ID="$(get_azd_value AZURE_AI_PROJECT_ID)"
  [[ -n "$WEB_PRINCIPAL_ID" && -n "$AZURE_AI_PROJECT_ID" ]] || \
    fail "Could not resolve the web app Managed Identity or Foundry project resource ID."

  assignment_count="$(az role assignment list \
    --assignee "$WEB_PRINCIPAL_ID" \
    --scope "$AZURE_AI_PROJECT_ID" \
    --role "Foundry Agent Consumer" \
    --query 'length(@)' \
    --output tsv)"
  if [[ "$assignment_count" -eq 0 ]]; then
    az role assignment create \
      --assignee-object-id "$WEB_PRINCIPAL_ID" \
      --assignee-principal-type ServicePrincipal \
      --role "Foundry Agent Consumer" \
      --scope "$AZURE_AI_PROJECT_ID" \
      --output none
  fi

  WEB_FQDN="$(az containerapp show \
    --name "$WEB_APP_NAME" \
    --resource-group "$AZURE_RESOURCE_GROUP" \
    --query properties.configuration.ingress.fqdn \
    --output tsv)"
  WEB_URL="https://${WEB_FQDN}"
  healthy=false
  for _ in $(seq 1 30); do
    if curl --fail --silent --show-error "${WEB_URL}/healthz" >/dev/null; then
      healthy=true
      break
    fi
    sleep 5
  done
  [[ "$healthy" == true ]] || fail "Health check failed for ${WEB_URL}/healthz."
fi

for service in billing-agent iam-agent ticket-agent knowledge-agent specialist-mesh; do
  azd_foundry ai agent show "$service" --output json \
    | python3.13 -c \
      'import json,sys; data=json.load(sys.stdin); print(sys.argv[1], data.get("status", "unknown"))' \
      "$service"
done

if [[ "$SKIP_SMOKE_TEST" == false ]]; then
  log "Running a non-mutating mesh smoke test."
  azd_foundry ai agent invoke specialist-mesh \
    "Hello. What services can Specialist Mesh help with?"
fi

log "Deployment completed."
printf 'Foundry project: %s\n' "$FOUNDRY_PROJECT_ENDPOINT"
printf 'Resource group:  %s\n' "$AZURE_RESOURCE_GROUP"
printf 'Billing image:   %s\n' "$BILLING_TOOLS_IMAGE"
printf 'Billing tools:   %s\n' "$BILLING_TOOLS_URL"
printf 'IAM image:       %s\n' "$IAM_TOOLS_IMAGE"
printf 'IAM tools:       %s\n' "$IAM_TOOLS_URL"
if [[ "$APPLICATION_INSIGHTS_RESOURCE_ID" == \
  /subscriptions/*/providers/Microsoft.Insights/components/* ]]; then
  printf 'App Insights:    %s\n' "$APPLICATION_INSIGHTS_RESOURCE_ID"
fi
if [[ "$SKIP_WEB" == false ]]; then
  printf 'Web image:       %s\n' "$WEB_IMAGE"
  printf 'Web URL:         %s\n' "$WEB_URL"
fi
