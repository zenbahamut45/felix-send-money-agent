#!/usr/bin/env bash
# Deploy (or upgrade) self-hosted Langfuse + the keyless Vertex judge proxy on GKE.
# Idempotent: safe to re-run. Requires: gcloud, kubectl, helm, docker, and a
# cluster created by deploy/gke/setup_cluster.sh.
#
# Usage:  PROJECT_ID=... ./deploy/gke/deploy_langfuse.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID}"
ZONE="${ZONE:-us-central1-a}"
CLUSTER="${CLUSTER:-langfuse}"
REGION="${REGION:-us-central1}"
NAMESPACE="${NAMESPACE:-langfuse}"
CHART_VERSION="${CHART_VERSION:-2.4.1}"
JUDGE_MODEL="${JUDGE_MODEL:-gemini-3.5-flash}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"

say() { printf '\n==> %s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

IP="$(gcloud compute addresses describe langfuse-ip --global --project "$PROJECT_ID" --format='value(address)')"
HOST="langfuse.${IP//./-}.sslip.io"
gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE" --project "$PROJECT_ID" >/dev/null 2>&1
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f - >/dev/null

say "Bootstrap secrets (Secret Manager: langfuse-gke-bootstrap)"
if ! exists gcloud secrets describe langfuse-gke-bootstrap --project "$PROJECT_ID"; then
  python3 - <<'EOF' | gcloud secrets create langfuse-gke-bootstrap --project "$PROJECT_ID" --data-file=- --replication-policy automatic >/dev/null
import json, secrets
print(json.dumps({
    "clickhouse-password": secrets.token_hex(16),
    "public-key": "pk-lf-" + secrets.token_hex(16),
    "secret-key": "sk-lf-" + secrets.token_hex(16),
    "admin-email": "admin@felix-demo.app",
    "admin-password": secrets.token_urlsafe(18),
    "viewer-email": "interviewer@felix-demo.app",
    "viewer-password": secrets.token_urlsafe(12),
    "proxy-token": secrets.token_hex(24),
}))
EOF
  echo "  created"
fi
BOOT="$(gcloud secrets versions access latest --secret langfuse-gke-bootstrap --project "$PROJECT_ID")"
get() { python3 -c "import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])" "$BOOT" "$1"; }
kubectl -n "$NAMESPACE" create secret generic langfuse-bootstrap \
  --from-literal=clickhouse-password="$(get clickhouse-password)" \
  --from-literal=public-key="$(get public-key)" --from-literal=secret-key="$(get secret-key)" \
  --from-literal=admin-email="$(get admin-email)" --from-literal=admin-password="$(get admin-password)" \
  --from-literal=proxy-token="$(get proxy-token)" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null

say "Vertex proxy image (linux/amd64)"
PROXY_IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/felix/vertex-proxy:$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo latest)"
gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet >/dev/null 2>&1
docker buildx build --platform linux/amd64 -t "$PROXY_IMAGE" --push "$ROOT/observability/vertex_proxy" >/dev/null
echo "  $PROXY_IMAGE"

say "ClickHouse, Vertex proxy, managed certificate, HTTPS redirect"
kubectl -n "$NAMESPACE" apply -f "$HERE/clickhouse.yaml" >/dev/null
export PROJECT_ID PROXY_IMAGE JUDGE_MODEL
envsubst '${PROJECT_ID} ${PROXY_IMAGE} ${JUDGE_MODEL}' < "$HERE/vertex-proxy.yaml" | kubectl -n "$NAMESPACE" apply -f - >/dev/null
kubectl -n "$NAMESPACE" apply -f - >/dev/null <<EOF
apiVersion: networking.gke.io/v1
kind: ManagedCertificate
metadata: {name: langfuse-cert}
spec: {domains: ["$HOST"]}
---
apiVersion: networking.gke.io/v1beta1
kind: FrontendConfig
metadata: {name: langfuse-https-redirect}
spec:
  redirectToHttps: {enabled: true, responseCodeName: MOVED_PERMANENTLY_DEFAULT}
EOF
kubectl -n "$NAMESPACE" rollout status statefulset/langfuse-clickhouse --timeout=5m

helm_upgrade() {  # $1 = signUpDisabled
  helm upgrade --install langfuse langfuse/langfuse --version "$CHART_VERSION" -n "$NAMESPACE" \
    -f "$HERE/values.yaml" \
    --set langfuse.nextauth.url="https://$HOST" \
    --set "langfuse.ingress.hosts[0].host=$HOST" \
    --set "langfuse.ingress.hosts[0].paths[0].path=/" \
    --set "langfuse.ingress.hosts[0].paths[0].pathType=Prefix" \
    --set langfuse.features.signUpDisabled="$1" \
    --wait --timeout 15m >/dev/null
}

say "Langfuse (chart $CHART_VERSION)"
helm repo add langfuse https://langfuse.github.io/langfuse-k8s >/dev/null 2>&1 || true
helm repo update langfuse >/dev/null
SIGNUP_DISABLED="$(helm get values langfuse -n "$NAMESPACE" -a -o json 2>/dev/null | python3 -c 'import json,sys; print(str(json.load(sys.stdin)["langfuse"]["features"]["signUpDisabled"]).lower())' 2>/dev/null || echo false)"
helm_upgrade "$SIGNUP_DISABLED"

say "Port-forward for in-cluster setup"
kubectl -n "$NAMESPACE" port-forward svc/langfuse-web 3001:3000 >/dev/null 2>&1 &
PF=$!; trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -sf localhost:3001/api/public/health >/dev/null && break; sleep 2; done

say "Shared viewer account"
if [ "$SIGNUP_DISABLED" != "true" ]; then
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST localhost:3001/api/auth/signup -H 'content-type: application/json' \
    -d "{\"name\":\"Interviewer\",\"email\":\"$(get viewer-email)\",\"password\":\"$(get viewer-password)\"}")
  echo "  sign-up: HTTP $code (422 = already exists)"
  helm_upgrade true
  echo "  public sign-up disabled"
else
  echo "  already created; sign-up stays disabled"
fi

say "LLM connection, evaluators and rule"
LANGFUSE_HOST=http://localhost:3001 LANGFUSE_PUBLIC_KEY="$(get public-key)" LANGFUSE_SECRET_KEY="$(get secret-key)" \
  VERTEX_PROXY_URL=http://vertex-proxy.langfuse.svc.cluster.local:8000/v1 VERTEX_PROXY_TOKEN="$(get proxy-token)" \
  LANGFUSE_PROJECT_ID=send-money-agent JUDGE_MODEL="$JUDGE_MODEL" \
  "$ROOT/.venv/bin/python" "$ROOT/observability/setup_langfuse.py" | sed 's/^/  /'

say "OTLP header secret for the Cloud Run agent (langfuse-otlp-headers)"
HEADERS="Authorization=Bearer%20$(get secret-key),langfuse-project-id=send-money-agent,x-langfuse-ingestion-version=4"
if exists gcloud secrets describe langfuse-otlp-headers --project "$PROJECT_ID"; then
  current="$(gcloud secrets versions access latest --secret langfuse-otlp-headers --project "$PROJECT_ID" 2>/dev/null || true)"
  [ "$current" = "$HEADERS" ] || printf '%s' "$HEADERS" | gcloud secrets versions add langfuse-otlp-headers --project "$PROJECT_ID" --data-file=- >/dev/null
else
  printf '%s' "$HEADERS" | gcloud secrets create langfuse-otlp-headers --project "$PROJECT_ID" --data-file=- --replication-policy automatic >/dev/null
fi
gcloud secrets add-iam-policy-binding langfuse-otlp-headers --project "$PROJECT_ID" \
  --member "serviceAccount:agent-api@${PROJECT_ID}.iam.gserviceaccount.com" --role roles/secretmanager.secretAccessor --quiet >/dev/null

say "Done"
echo "  Langfuse:  https://$HOST   (certificate: $(kubectl -n "$NAMESPACE" get managedcertificate langfuse-cert -o jsonpath='{.status.certificateStatus}'))"
echo "  OTLP:      https://$HOST/api/public/otel/v1/traces"
echo "  Logins:    gcloud secrets versions access latest --secret langfuse-gke-bootstrap --project $PROJECT_ID"
