#!/usr/bin/env bash
# Local kind rollout + rollback check for the web deployment through Nginx.
set -euo pipefail
NAMESPACE=reviewlens
DEPLOYMENT=web
BASE_URL="${K8S_BASE_URL:-http://127.0.0.1:18080}"

wait_http() {
  for _ in $(seq 1 25); do
    if curl -fsS -o /dev/null "$BASE_URL/login" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  echo "http_check_failed" >&2
  return 1
}

revision_before=$(kubectl -n "$NAMESPACE" rollout history "deployment/$DEPLOYMENT" | awk 'NF && $1 ~ /^[0-9]+$/ {last=$1} END {print last}')
kubectl -n "$NAMESPACE" set env "deployment/$DEPLOYMENT" APP_RELEASE=v2
kubectl -n "$NAMESPACE" rollout status "deployment/$DEPLOYMENT" --timeout=120s
test "$(kubectl -n "$NAMESPACE" get deployment "$DEPLOYMENT" -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="APP_RELEASE")].value}')" = "v2"
wait_http

kubectl -n "$NAMESPACE" rollout undo "deployment/$DEPLOYMENT"
kubectl -n "$NAMESPACE" rollout status "deployment/$DEPLOYMENT" --timeout=120s
test -z "$(kubectl -n "$NAMESPACE" get deployment "$DEPLOYMENT" -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="APP_RELEASE")].value}')"
wait_http
kubectl -n "$NAMESPACE" rollout history "deployment/$DEPLOYMENT"
echo "rollout_rollback_ok (previous_revision=$revision_before)"
