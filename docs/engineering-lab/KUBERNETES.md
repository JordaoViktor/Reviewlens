# Phase 6 — Local Kubernetes, Nginx and Terraform runbook

All work is local-only. No cloud cluster, paid service, remote registry, DNS or billable infrastructure
was provisioned. Terraform targets only the local kind cluster.

## Local kind cluster and images

```bash
make k8s-cluster    # kind cluster "reviewlens" (kindest/node:v1.37.0), host 18080 -> NodePort 30080
make k8s-images     # build api/web/scanner and tag dispatcher/worker, then kind load into cluster
make k8s-deploy     # kustomize apply + wait for migrate/seed jobs + rollout status
bash scripts/k8s-rollout-check.sh
make k8s-down       # delete the local kind cluster (keeps Docker images)
```

Tools installed locally for this phase: `kind 0.33.0`, `helm 4.3.3` (available; manifests use
kustomize, no Helm chart), `terraform 1.17.3` (HashiCorp tap), existing `kubectl`.

## Manifests (`infra/k8s/base`, kustomize)

- Namespace `reviewlens` with Pod Security baseline enforce / restricted audit+warn.
- Workloads: PostgreSQL and Redis (local emptyDir ephemeral data), scanner, migrate + seed Jobs, API,
  dispatcher, worker, web and Nginx. Non-root users, dropped capabilities, `allowPrivilegeEscalation:
  false`, RuntimeDefault seccomp for app workloads, read-only root filesystems with bounded tmp
  emptyDir mounts, requests/limits, startup/readiness/liveness probes (API `/readyz`/`/healthz`,
  web `/login`, scanner `/healthz`, Nginx `/nginx-health`).
- `wait-for-schema` init containers on API/dispatcher/worker/seed wait for the Alembic revision table so
  pods do not crash-loop during first start; migrate/seed are one-shot Jobs.
- NetworkPolicies: default-deny ingress/egress, DNS allow to kube-system only, Postgres access only from
  app/migrate/seed pods, Redis only from app workers/API, scanner ingress only from worker, app egress
  only to Postgres/Redis/scanner/API, edge ingress only from Nginx. Scanner has no external/API egress.
- Local demo credentials are in `secret-local.yaml` and clearly marked local kind demo only; replace
  them in any non-local environment.

## Nginx reverse proxy

`nginxinc/nginx-unprivileged:1.27-alpine` (non-root uid 101, read-only rootfs, capDrop ALL) listens on
8080 and exposes NodePort 30080 -> kind host port 18080:
- `/api/` and `/webhooks/` -> `api:8000` with client body cap 2 MiB, timeouts and forwarded headers.
- `/healthz` and `/readyz` -> `api:8000`.
- `/` -> `web:3000`.
- Adds `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and
  `server_tokens off`.
- `/metrics` is not exposed through Nginx (kept internal).

## Terraform local study target (`infra/terraform/kind`)

```bash
make tf-validate
cd infra/terraform/kind && terraform plan -out=tfplan && terraform apply tfplan
```

Provider `hashicorp/kubernetes ~> 2.35` (downloaded from registry; lockfile committed) targeting
`kind-reviewlens` context. Resources are deliberately minimal and local: a dedicated namespace
`reviewlens-terraform-demo`, a ConfigMap documenting the scope, and a ResourceQuota. There is no cloud
provider, no backend remote state, no credentials requirement and no paid resource. State is local and
git-ignored.

## Runtime verification (2026-12-22)

| Check | Result |
|---|---|
| Kind cluster + images | `kind create cluster` created `kind-reviewlens` (v1.37.0); `kind load` loaded 5 images |
| Manifest apply / jobs | Namespace, services, deployments, jobs, network policies applied; migrate Job completed (`upgrade -> 665a4898622a -> 9b2f4c7e1a10 -> c4e8a1f2b7d9`); seed Job completed (3 repos, 5 PRs) |
| Pods healthy | api, web, scanner, worker, dispatcher, nginx, postgres, redis all Running/Ready; jobs Completed |
| NetworkPolicy startup bug found/fixed | initial default-deny egress blocked migrate/seed from Postgres; added migrate/seed to app-egress and added wait-for-schema initContainers |
| Nginx routing | `GET http://127.0.0.1:18080/healthz` 200 JSON via API proxy; `/login` 200 HTML via web proxy; `/api/v1/me` unauth 401; security headers observed |
| Full review through Nginx + K8s | Login `demo@reviewlens.local`/seed password via Nginx; review request 202; worker + scanner Job completed (`completed`, gate `fail`, 6 findings, 4 AI agents completed) |
| Scanner isolation | From scanner pod: external `https://example.com` egress timed out/blocked; `http://api:8000/healthz` blocked; read-only rootfs/capDrop/no-new-privs confirmed |
| Rollout + rollback | `scripts/k8s-rollout-check.sh`: set `APP_RELEASE=v2`, rollout succeeded; `rollout undo`, rollout succeeded, env removed, Nginx `/login` 200 after rollback; revisions 4/5 recorded (earlier manual run 2/3) |
| Terraform | `init/auth/validate/fmt -check` clean; `plan` 3 to add; `apply` created namespace, ConfigMap, ResourceQuota; `terraform output` returned local-only scope; follow-up `plan -detailed-exitcode` exit 0 (no diff) |

## Limitations

- Local single-node kind; no cloud/high availability, no ingress controller/TLS/cert-manager, no
  persistent database storage (emptyDir) and local demo secrets only.
- Images are loaded from local Docker builds (`phase6` tags); no registry push or signed supply chain.
- Kubernetes manifests are kustomize-based; Helm was installed but no chart is maintained in this phase.
- The local kind cluster remains running on this machine for inspection (`make k8s-down` to delete);
  Terraform study namespace/resources remain in that local cluster.
