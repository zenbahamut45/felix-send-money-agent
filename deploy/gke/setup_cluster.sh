#!/usr/bin/env bash
# One-time, idempotent GKE bootstrap for self-hosted Langfuse.
#
# Creates: a zonal Standard cluster (1x e2-standard-4) with Workload Identity,
# a least-privilege node service account, a global static IP for the HTTPS
# Ingress, and the `langfuse-judge` service account (Vertex AI only) that the
# in-cluster vertex-proxy uses through Workload Identity. No JSON keys.
#
# Usage:  PROJECT_ID=... ./deploy/gke/setup_cluster.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
ZONE="${ZONE:-us-central1-a}"
CLUSTER="${CLUSTER:-langfuse}"
MACHINE="${MACHINE:-e2-standard-4}"
NAMESPACE="${NAMESPACE:-langfuse}"

SA_NODES="gke-nodes@${PROJECT_ID}.iam.gserviceaccount.com"
SA_JUDGE="langfuse-judge@${PROJECT_ID}.iam.gserviceaccount.com"

say() { printf '\n==> %s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }
bind_project() { gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$1" --role "$2" --condition None --quiet >/dev/null; echo "  $1 -> $2"; }

say "Enabling APIs"
gcloud services enable --project "$PROJECT_ID" container.googleapis.com compute.googleapis.com

say "Service accounts"
exists gcloud iam service-accounts describe "$SA_NODES" --project "$PROJECT_ID" ||
  gcloud iam service-accounts create gke-nodes --display-name "GKE node SA (least privilege)" --project "$PROJECT_ID"
exists gcloud iam service-accounts describe "$SA_JUDGE" --project "$PROJECT_ID" ||
  gcloud iam service-accounts create langfuse-judge --display-name "Langfuse LLM-as-judge (Vertex AI)" --project "$PROJECT_ID"
for role in roles/logging.logWriter roles/monitoring.metricWriter roles/monitoring.viewer \
            roles/stackdriver.resourceMetadata.writer roles/artifactregistry.reader; do
  bind_project "$SA_NODES" "$role"
done
bind_project "$SA_JUDGE" roles/aiplatform.user

say "Static IP for the Ingress"
exists gcloud compute addresses describe langfuse-ip --global --project "$PROJECT_ID" ||
  gcloud compute addresses create langfuse-ip --global --project "$PROJECT_ID"
IP="$(gcloud compute addresses describe langfuse-ip --global --project "$PROJECT_ID" --format='value(address)')"

say "GKE cluster $CLUSTER ($ZONE, 1x $MACHINE)"
exists gcloud container clusters describe "$CLUSTER" --zone "$ZONE" --project "$PROJECT_ID" ||
  gcloud container clusters create "$CLUSTER" --project "$PROJECT_ID" --zone "$ZONE" \
    --num-nodes 1 --machine-type "$MACHINE" --disk-type pd-balanced --disk-size 100 \
    --service-account "$SA_NODES" --workload-pool "${PROJECT_ID}.svc.id.goog" \
    --release-channel regular --enable-ip-alias --enable-shielded-nodes \
    --addons HttpLoadBalancing
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE" --project "$PROJECT_ID"

say "Workload Identity: KSA ${NAMESPACE}/vertex-proxy -> $SA_JUDGE"
gcloud iam service-accounts add-iam-policy-binding "$SA_JUDGE" --project "$PROJECT_ID" \
  --role roles/iam.workloadIdentityUser \
  --member "serviceAccount:${PROJECT_ID}.svc.id.goog[${NAMESPACE}/vertex-proxy]" --quiet >/dev/null

say "Done"
echo "  Static IP:     $IP"
echo "  Langfuse host: langfuse.${IP//./-}.sslip.io"
