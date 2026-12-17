from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from reviewlens.domain.enums import (
    FindingDecision,
    FindingStatus,
    GateState,
    Role,
    RunStatus,
)
from reviewlens.domain.policies import (
    can_manage_installations,
    can_manage_policy,
    can_manage_repository,
    can_publish,
    can_review,
    can_transition,
    can_view,
    finding_status_for,
    transition,
)
from reviewlens.infrastructure.security import (
    create_preview_token,
    derive_idempotency_key,
    hash_password,
    verify_password,
    verify_preview_token,
)


@pytest.mark.parametrize(
    ("current", "target", "allowed"),
    [
        (RunStatus.QUEUED, RunStatus.FETCHING, True),
        (RunStatus.QUEUED, RunStatus.CANCELLED, True),
        (RunStatus.FETCHING, RunStatus.SCANNING, True),
        (RunStatus.SCANNING, RunStatus.AI_REVIEW, True),
        (RunStatus.AI_REVIEW, RunStatus.VALIDATING, True),
        (RunStatus.VALIDATING, RunStatus.COMPLETED, True),
        (RunStatus.VALIDATING, RunStatus.PARTIAL, True),
        (RunStatus.COMPLETED, RunStatus.SCANNING, False),
        (RunStatus.CANCELLED, RunStatus.FETCHING, False),
        (RunStatus.FAILED, RunStatus.QUEUED, False),
        (RunStatus.SUPERSEDED, RunStatus.COMPLETED, False),
        (RunStatus.FETCHING, RunStatus.VALIDATING, False),
    ],
)
def test_run_state_transitions(current: RunStatus, target: RunStatus, allowed: bool) -> None:
    assert can_transition(current, target) is allowed
    if allowed:
        assert transition(current, target) is target
    else:
        with pytest.raises(ValueError):
            transition(current, target)


def test_role_permissions() -> None:
    assert can_view(Role.VIEWER)
    assert not can_review(Role.VIEWER)
    assert not can_manage_repository(Role.VIEWER)
    assert not can_publish(Role.VIEWER)
    assert can_review(Role.MAINTAINER)
    assert can_publish(Role.MAINTAINER)
    assert can_manage_repository(Role.MAINTAINER)
    assert not can_manage_policy(Role.MAINTAINER)
    assert not can_manage_installations(Role.MAINTAINER)
    assert can_manage_policy(Role.OWNER)
    assert can_manage_installations(Role.OWNER)


def test_finding_decisions_map_to_statuses() -> None:
    assert finding_status_for(FindingDecision.ACCEPT) is FindingStatus.ACCEPTED
    assert finding_status_for(FindingDecision.DISMISS) is FindingStatus.DISMISSED
    assert finding_status_for(FindingDecision.FALSE_POSITIVE) is FindingStatus.FALSE_POSITIVE


def test_argon2id_password_hashing() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "correct horse battery staple")
    assert not verify_password(hashed, "wrong password")
    assert not verify_password("not-a-hash", "whatever")


def test_idempotency_key_is_stable_and_order_sensitive_for_parts() -> None:
    a = derive_idempotency_key("review", "pr-1", "sha", "policy")
    b = derive_idempotency_key("review", "pr-1", "sha", "policy")
    c = derive_idempotency_key("review", "pr-2", "sha", "policy")
    assert a == b
    assert a != c


def test_preview_token_signature_expiry_and_tamper() -> None:
    key = "test-signing-key-0123456789"
    user_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    run_id = uuid.uuid4()
    fingerprints = ["fp-b", "fp-a"]
    token, payload = create_preview_token(
        key=key,
        user_id=user_id,
        workspace_id=workspace_id,
        run_id=run_id,
        head_sha="a" * 40,
        policy_digest="b" * 64,
        selected_fingerprints=fingerprints,
        ttl_seconds=60,
    )
    verified = verify_preview_token(token, key)
    assert verified is not None
    assert verified["run"] == str(run_id)
    assert verified["fps"] == ["fp-a", "fp-b"]
    assert payload["sel"] == verified["sel"]

    assert verify_preview_token(token + "x", key) is None
    assert verify_preview_token(token, "other-key") is None
    body, sig = token.split(".")
    tampered_body = body[:-2] + ("AA" if not body.endswith("AA") else "BB")
    assert verify_preview_token(f"{tampered_body}.{sig}", key) is None
    future = datetime.now(UTC) + timedelta(seconds=61)
    assert verify_preview_token(token, key, now=future) is None


def test_gate_state_enum_values() -> None:
    assert {s.value for s in GateState} == {"pass", "fail", "inconclusive"}
