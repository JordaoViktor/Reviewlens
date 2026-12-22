# Publication / Owner Approval Checklist

Nothing in Phase 7 publishes externally, comments on other repositories, or triggers paid services.
The branch was pushed to the owner's repository only after explicit request; portfolio publication and
any GitHub review/inline publication require separate owner approval.

## Prepared artifacts

- Portfolio index: `docs/portfolio/README.md`
- Evidence matrix: `docs/portfolio/EVIDENCE-MATRIX.md`
- Quickstarts: `docs/portfolio/QUICKSTARTS.md`
- Demo script: `docs/portfolio/DEMO-SCRIPT.md`
- Real local screenshots: `docs/screenshots/portfolio-*.png`, `docs/screenshots/observability-*.png`
- Phase runbooks: `docs/engineering-lab/{PLAN,INVENTORY,BACKLOG,STATUS,VERIFICATION,LLMOPS,MLOPS,AIOPS,KUBERNETES,RUNBOOK-github-read-only,RELEASE-ROLLBACK}.md`

## Owner review checklist before making the repo/portfolio public

- [ ] Confirm repository visibility and license/third-party notice obligations.
- [ ] Confirm no secrets/private URLs/demo credentials in commits or docs (local demo credentials are
      clearly marked local-only; real `.env` is ignored).
- [ ] Review `EVIDENCE-MATRIX.md` wording: no unverified live GitHub/Ollama/AIOps Compose claims are
      presented as passed.
- [ ] Decide whether to include the optional Ollama real-model comparison and live GitHub read-only
      review records (requires owner credentials/setup).
- [ ] Approve publication of screenshots (they contain synthetic local demo data only).
- [ ] For GitHub publication on selected repositories: separate explicit authorization required;
      publishing default is `PUBLISHING_ENABLED=false` and demo mode never publishes.

## Draft PR / portfolio summary (for owner use)

Title: `ReviewLens AI Engineering Lab: read-only GitHub, observability, LLMOps, MLOps, AIOps, local K8s`

Summary: extends the local-first ReviewLens review platform through phases 0–7 with verified local
evidence: baseline audit; GitHub read-only integration (mock/contract verified, live blocked on
credentials); Compose observability/logs with real alerts/traces/searchable redacted logs; versioned
prompt/evaluation LLMOps; advisory MLflow-backed MLOps with manual promotion/rollback; bounded AIOps
incident copilot with evidence validation/operator approval; local kind/Nginx/Terraform study with
rollout/rollback; portfolio docs/screenshots. No cloud/paid infrastructure created. Tests: 156 backend,
16 frontend, 3 E2E; migration cycles; eval/AIOps invariants passed.

## Not done without further approval

- No publication to any GitHub repository, no comments on PRs, no push of documentation externally.
- No paid model calls, cloud provisioning or remote Terraform apply.
- No auto-merge/auto-remediation actions.
