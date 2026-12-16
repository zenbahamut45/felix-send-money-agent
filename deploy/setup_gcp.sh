#!/usr/bin/env bash
# One-time, idempotent GCP bootstrap for CI/CD.
#
# Creates: APIs, an Artifact Registry repo, three least-privilege service
# accounts, a Workload Identity Federation pool/provider trusted ONLY for this
# GitHub repo (no JSON keys anywhere), and the UI passcode secret.
#
# Usage:  PROJECT_ID=... GITHUB_REPO=owner/name ./deploy/setup_gcp.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
GITHUB_REPO="${GITHUB_REPO:?set GITHUB_REPO (owner/name)}"
REGION="${REGION:-us-central1}"
AR_REPO="${AR_REPO:-felix}"
POOL="github"
PROVIDER="github-oidc"

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
SA_API="agent-api@${PROJECT_ID}.iam.gserviceaccount.com"        # runs the ADK agent, calls Vertex
SA_UI="streamlit-ui@${PROJECT_ID}.iam.gserviceaccount.com"      # runs the UI, may invoke agent-api
SA_DEPLOY="github-deployer@${PROJECT_ID}.iam.gserviceaccount.com" # used by GitHub Actions

say() { printf '\n==> %s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

say "Enabling APIs"
gcloud services enable --project "$PROJECT_ID" \
  run.googleapis.com artifactregistry.googleapis.com aiplatform.googleapis.com \
  iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com \
  secretmanager.googleapis.com cloudresourcemanager.googleapis.com

say "Artifact Registry repo: $AR_REPO ($REGION)"
exists gcloud artifacts repositories describe "$AR_REPO" --location "$REGION" --project "$PROJECT_ID" ||
  gcloud artifacts repositories create "$AR_REPO" --repository-format docker \
    --location "$REGION" --project "$PROJECT_ID" --description "Felix Send Money Agent images"

say "Service accounts"
for sa in agent-api:"Agent API runtime" streamlit-ui:"Streamlit UI runtime" github-deployer:"GitHub Actions deployer"; do
  id="${sa%%:*}"; name="${sa#*:}"
  exists gcloud iam service-accounts describe "${id}@${PROJECT_ID}.iam.gserviceaccount.com" --project "$PROJECT_ID" ||
    gcloud iam service-accounts create "$id" --display-name "$name" --project "$PROJECT_ID"
done

bind_project() { gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$1" --role "$2" --condition None --quiet >/dev/null; echo "  $1 -> $2"; }

say "Project roles"
bind_project "$SA_API" roles/aiplatform.user           # call Gemini on Vertex AI
bind_project "$SA_DEPLOY" roles/run.admin              # deploy services, set invoker IAM
bind_project "$SA_DEPLOY" roles/artifactregistry.writer
bind_project "$SA_DEPLOY" roles/aiplatform.user        # optional live tests in CI

say "Deployer may act as the two runtime service accounts"
for sa in "$SA_API" "$SA_UI"; do
  gcloud iam service-accounts add-iam-policy-binding "$sa" --project "$PROJECT_ID" \
    --member "serviceAccount:$SA_DEPLOY" --role roles/iam.serviceAccountUser --quiet >/dev/null
done

say "Workload Identity Federation (GitHub OIDC -> $SA_DEPLOY, repo $GITHUB_REPO only)"
exists gcloud iam workload-identity-pools describe "$POOL" --location global --project "$PROJECT_ID" ||
  gcloud iam workload-identity-pools create "$POOL" --location global --project "$PROJECT_ID" --display-name "GitHub Actions"
exists gcloud iam workload-identity-pools providers describe "$PROVIDER" --workload-identity-pool "$POOL" --location global --project "$PROJECT_ID" ||
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" --project "$PROJECT_ID" \
    --location global --workload-identity-pool "$POOL" --display-name "GitHub OIDC" \
    --issuer-uri "https://token.actions.githubusercontent.com" \
    --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
    --attribute-condition "assertion.repository == '${GITHUB_REPO}'"
gcloud iam service-accounts add-iam-policy-binding "$SA_DEPLOY" --project "$PROJECT_ID" \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/attribute.repository/${GITHUB_REPO}" \
  --quiet >/dev/null

say "UI passcode secret (app-passcode)"
if ! exists gcloud secrets describe app-passcode --project "$PROJECT_ID"; then
  passcode="felix-$(openssl rand -hex 3)"
  printf '%s' "$passcode" | gcloud secrets create app-passcode --project "$PROJECT_ID" --data-file=- --replication-policy automatic
fi
gcloud secrets add-iam-policy-binding app-passcode --project "$PROJECT_ID" \
  --member "serviceAccount:$SA_UI" --role roles/secretmanager.secretAccessor --quiet >/dev/null

say "Done. Values for .github/workflows/ci-cd.yml:"
echo "  WIF_PROVIDER: projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/providers/${PROVIDER}"
echo "  DEPLOY_SA:    ${SA_DEPLOY}"
echo "Read the UI passcode with:"
echo "  gcloud secrets versions access latest --secret app-passcode --project ${PROJECT_ID}"
