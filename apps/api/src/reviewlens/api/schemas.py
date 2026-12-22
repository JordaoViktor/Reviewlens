from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginRequest(StrictModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: str


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str


class MeResponse(BaseModel):
    user: UserOut
    active_workspace_id: uuid.UUID | None
    workspaces: list[WorkspaceOut]
    csrf_token: str | None
    demo_mode: bool
    github_mode: str
    capabilities: dict[str, bool]


class LoginResponse(MeResponse):
    pass


class WorkspaceSwitchRequest(StrictModel):
    workspace_id: uuid.UUID


class RepositorySettingsPatch(StrictModel):
    enabled: bool | None = None
    auto_review: bool | None = None
    notify_on_complete: bool | None = None
    publish_enabled: bool | None = None


class RepositoryOut(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    source: str
    connection_status: str
    language_mix: dict[str, Any]
    enabled: bool
    settings: dict[str, Any]
    installation_state: str | None
    policy_revision: int | None
    last_review: dict[str, Any] | None
    last_synced_at: datetime | None


class RepositoryListResponse(BaseModel):
    items: list[RepositoryOut]
    total: int
    page: int
    limit: int
    has_next: bool


class PullRequestOut(BaseModel):
    id: uuid.UUID
    repository_id: uuid.UUID
    number: int
    title: str
    author: str
    branch: str
    base_sha: str
    head_sha: str
    state: str
    is_draft: bool
    latest_review_id: uuid.UUID | None = None
    latest_review_status: str | None = None
    latest_gate_state: str | None = None
    finding_counts: dict[str, int] = Field(default_factory=dict)
    updated_at: datetime


class PullRequestListResponse(BaseModel):
    items: list[PullRequestOut]
    total: int
    page: int
    limit: int
    has_next: bool


class SyncResponse(BaseModel):
    repository_id: uuid.UUID
    pull_requests_seen: int
    updated: int
    skipped: int
    message: str


class GitHubInstallationOut(BaseModel):
    github_installation_id: int
    account_login: str
    state: str
    repository_count: int


class GitHubStatusResponse(BaseModel):
    mode: str
    github_enabled: bool
    publishing_enabled: bool
    read_only: bool
    allowlist_configured: bool
    allowed_repositories: list[str]
    repository_count: int
    installations: list[GitHubInstallationOut]


class GitHubSyncResponse(BaseModel):
    mode: str
    installations_seen: int
    installations_added: int
    installations_updated: int
    repositories_seen: int
    repositories_added: int
    repositories_updated: int
    skipped_not_allowed: int
    skipped_cross_workspace: int
    diagnostics: list[str] = Field(default_factory=list)


class DemoFileInput(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    content: str


class DemoImportRequest(StrictModel):
    repository_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    number: int | None = Field(default=None, ge=1, le=999999)
    diff: str = Field(min_length=1, max_length=5 * 1024 * 1024)
    base_files: list[DemoFileInput] = Field(default_factory=list, max_length=100)
    head_files: list[DemoFileInput] = Field(default_factory=list, max_length=100)
    author: str = Field(default="local-demo", max_length=120)
    branch: str = Field(default="local/import", max_length=200)

    @field_validator("base_files", "head_files")
    @classmethod
    def validate_total_size(cls, value: list[DemoFileInput]) -> list[DemoFileInput]:
        total = sum(len(item.content.encode("utf-8")) for item in value)
        if total > 25 * 1024 * 1024:
            raise ValueError("fixture files exceed 25 MiB bound")
        return value


class DemoImportResponse(BaseModel):
    repository_id: uuid.UUID
    pull_request_id: uuid.UUID
    review_run_id: uuid.UUID
    head_sha: str
    changed_files: int
    warnings: list[str] = Field(default_factory=list)


class ReviewRequestCreate(StrictModel):
    force_new: bool = False


class PullRequestRef(BaseModel):
    id: uuid.UUID
    number: int
    title: str
    author: str
    branch: str
    head_sha: str
    base_sha: str
    state: str


class RepositoryRef(BaseModel):
    id: uuid.UUID
    slug: str
    name: str
    source: str


class PreviousRunOut(BaseModel):
    id: uuid.UUID
    head_sha: str
    status: str
    attempt: int
    gate_state: str | None
    created_at: datetime
    completed_at: datetime | None


class ScannerRunOut(BaseModel):
    id: uuid.UUID
    adapter: str
    adapter_version: str
    status: str
    elapsed_ms: int
    error_code: str | None
    coverage: dict[str, Any]
    finding_count: int
    diagnostics: list[str]


class AgentRunOut(BaseModel):
    id: uuid.UUID
    agent: str
    status: str
    model: str
    model_digest: str
    prompt_version: str
    prompt_hash: str
    token_estimate: int
    input_token_estimate: int
    output_token_estimate: int
    schema_failure_count: int
    validation_error_count: int
    elapsed_ms: int
    candidate_count: int
    error_code: str | None


class ReviewRunOut(BaseModel):
    id: uuid.UUID
    repository_id: uuid.UUID
    pull_request_id: uuid.UUID
    head_sha: str
    base_sha: str
    status: str
    attempt: int
    source: str
    policy_id: uuid.UUID | None
    policy_digest: str
    analyzer_config_version: str
    gate_state: str | None
    gate_reason: str | None
    summary: str | None
    progress: dict[str, Any]
    coverage: dict[str, Any]
    error_code: str | None
    error_message: str | None
    stale: bool
    is_stale: bool
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    pull_request: PullRequestRef
    repository: RepositoryRef
    scanners: list[ScannerRunOut]
    agents: list[AgentRunOut]
    previous_runs: list[PreviousRunOut]


class ReviewRequestResponse(BaseModel):
    review_run_id: uuid.UUID
    status: str
    idempotent: bool
    head_sha: str


class ReviewFilesResponse(BaseModel):
    items: list[dict[str, Any]]
    total: int
    page: int
    limit: int
    has_next: bool


class ReviewFileDetailResponse(BaseModel):
    file_id: str
    path: str
    old_path: str | None
    new_path: str | None
    status: str
    language: str
    is_binary: bool
    is_truncated: bool
    additions: int
    deletions: int
    hunks: list[dict[str, Any]]
    new_content: str | None
    old_content: str | None
    content_truncated: bool


class FindingOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    fingerprint: str
    path: str
    symbol: str
    start_line: int
    end_line: int
    old_start_line: int | None
    old_end_line: int | None
    side: str
    category: str
    severity: str
    rule_id: str
    source: str
    sources: list[str]
    confidence: str
    title: str
    message: str
    evidence: str
    evidence_digest: str
    suggestion: str
    provenance: list[dict[str, Any]]
    status: str
    is_contextual: bool
    anchorable: bool
    created_at: datetime
    updated_at: datetime


class FindingListResponse(BaseModel):
    items: list[FindingOut]
    total: int
    page: int
    limit: int
    has_next: bool
    summary: dict[str, int]


class FindingDecisionRequest(StrictModel):
    decision: Literal["accept", "dismiss", "false_positive"]
    reason: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def require_reason(self) -> FindingDecisionRequest:
        if self.decision in {"dismiss", "false_positive"} and len(self.reason.strip()) < 3:
            raise ValueError("reason is required for dismiss and false_positive decisions")
        return self


class DecisionResponse(BaseModel):
    finding_id: uuid.UUID
    status: str
    run_gate_state: str | None
    run_gate_reason: str | None


class CancelResponse(BaseModel):
    review_run_id: uuid.UUID
    status: str


class PublicationPreviewRequest(StrictModel):
    fingerprints: list[str] | None = Field(default=None, max_length=200)
    include_summary: bool = True


class PreviewInlineComment(BaseModel):
    path: str
    line: int
    side: str
    body: str
    fingerprint: str


class PublicationPreviewOut(BaseModel):
    preview_token: str
    expires_at: int
    run_id: uuid.UUID
    head_sha: str
    repository_id: uuid.UUID
    repository_slug: str
    pull_request_number: int
    selected_fingerprints: list[str]
    selected_count: int
    inline_comments: list[PreviewInlineComment]
    inline_count: int
    summary_count: int
    summary_body: str
    destination: str
    warnings: list[str]
    demonstration_blocked: bool


class PublishRequest(StrictModel):
    preview_token: str = Field(min_length=10, max_length=4096)
    idempotency_key: str | None = Field(default=None, max_length=128)


class PublicationOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    state: str
    head_sha: str
    selected_fingerprints: list[str]
    idempotency_key: str
    preview_digest: str
    marker: str
    remote_review_id: str | None
    remote_url: str | None
    error_code: str | None
    error_message: str | None
    attempts: int
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None


class PublicationListResponse(BaseModel):
    items: list[PublicationOut]


def _default_languages() -> list[Literal["python", "javascript", "typescript", "go"]]:
    return ["python"]


class CustomRuleInput(StrictModel):
    id: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9][a-z0-9-]*$")
    pattern: str = Field(min_length=3, max_length=500)
    message: str = Field(min_length=3, max_length=300)
    title: str = Field(default="Custom policy rule", max_length=120)
    suggestion: str = Field(default="", max_length=300)
    languages: list[Literal["python", "javascript", "typescript", "go"]] = Field(
        default_factory=_default_languages, max_length=4
    )
    category: Literal["security", "reliability", "performance", "quality", "testing", "style"] = (
        "quality"
    )
    severity: Literal["critical", "high", "medium", "low", "info"] = "medium"


class PolicyPatch(StrictModel):
    required_scanners_by_language: dict[str, list[str]] | None = None
    blocking_severities: list[str] | None = None
    blocking_rule_ids: list[str] | None = None
    human_confirmed_ai_blocks: bool | None = None
    excluded_paths: list[str] | None = None
    severity_overrides: dict[str, str] | None = None
    max_inline_comments: int | None = Field(default=None, ge=0, le=50)
    ai_enabled: bool | None = None
    custom_rules: list[CustomRuleInput] | None = Field(default=None, max_length=20)
    retention_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("blocking_severities")
    @classmethod
    def valid_blocking(cls, value: list[str] | None) -> list[str] | None:
        allowed = {"critical", "high", "medium", "low", "info"}
        if value is not None and any(v not in allowed for v in value):
            raise ValueError("invalid blocking severity")
        return value

    @field_validator("severity_overrides")
    @classmethod
    def valid_overrides(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        allowed = {"critical", "high", "medium", "low", "info"}
        if value is not None:
            if len(value) > 200:
                raise ValueError("too many severity overrides")
            if any(v not in allowed for v in value.values()):
                raise ValueError("invalid override severity")
        return value

    @field_validator("excluded_paths")
    @classmethod
    def valid_exclusions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) > 50:
            raise ValueError("too many excluded paths")
        for pattern in value:
            if len(pattern) > 200 or "\x00" in pattern or ".." in pattern:
                raise ValueError("invalid exclusion pattern")
        return value

    @field_validator("required_scanners_by_language")
    @classmethod
    def valid_required(cls, value: dict[str, list[str]] | None) -> dict[str, list[str]] | None:
        if value is None:
            return None
        allowed_languages = {"python", "javascript", "typescript", "go"}
        allowed_adapters = {
            "python_ast",
            "js_basic",
            "secrets_builtin",
            "ruff",
            "bandit",
            "semgrep",
            "eslint",
            "gitleaks",
        }
        for language, adapters in value.items():
            if language not in allowed_languages:
                raise ValueError("unsupported language in policy")
            if len(adapters) > 10 or any(a not in allowed_adapters for a in adapters):
                raise ValueError("unsupported scanner adapter in policy")
        return value


class PolicyOut(BaseModel):
    repository_id: uuid.UUID
    revision: int
    policy: dict[str, Any]
    digest: str
    created_by: uuid.UUID | None
    created_at: datetime


class AnalyticsOverview(BaseModel):
    generated_at: datetime
    demo_mode: bool
    totals: dict[str, int]
    findings_by_severity: dict[str, int]
    gate_states: dict[str, int]
    review_duration_ms: dict[str, float | int | None]
    scanner_availability: list[dict[str, Any]]
    llm_availability: dict[str, Any]
    coverage: dict[str, Any]
    recent_reviews: list[dict[str, Any]]


class EvaluationOut(BaseModel):
    id: uuid.UUID
    dataset_version: str
    fixture_set_digest: str
    model_provider: str
    model_name: str
    config: dict[str, Any]
    metrics: dict[str, Any]
    status: str
    created_at: datetime
    synthetic: bool = True


class EvaluationListResponse(BaseModel):
    items: list[EvaluationOut]


class EvaluationRunRequest(StrictModel):
    dataset_version: Literal["v1", "v2"] = "v2"
    prompt_version: Literal["v1", "v2"] = "v2"
    provider: Literal["fake"] = "fake"
    max_cases: int | None = Field(default=None, ge=1, le=50)


class AIOpsAlertIngestResponse(BaseModel):
    status: str
    alerts_processed: int
    incidents_created: int
    incidents_updated: int
    conflicts: int
    incident_ids: list[str]


class AIOpsIncidentListResponse(BaseModel):
    items: list[dict[str, Any]]


class AIOpsIncidentDetail(BaseModel):
    id: uuid.UUID
    title: str
    service: str
    severity: str
    status: str
    dedupe_key: str
    alert_count: int
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    labels: dict[str, Any]
    annotations: dict[str, Any]
    analysis_meta: dict[str, Any]
    approval_state: str
    alerts: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    hypotheses: list[dict[str, Any]]
    limitations: list[str]
    ai_status: str
    ai_reason: str
    telemetry_status: str
    approval_required: bool
    auto_remediation: bool


class AIOpsAnalyzeRequest(StrictModel):
    window_minutes: int = Field(default=30, ge=1, le=360)
    use_ai: bool = True


class AIOpsHypothesisDecisionRequest(StrictModel):
    decision: Literal["approve", "dismiss"]
    reason: str = Field(default="", max_length=500)


class WebhookResponse(BaseModel):
    status: str
    detail: str
    review_run_id: uuid.UUID | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    dependencies: dict[str, Any] | None = None


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    error: ErrorBody
