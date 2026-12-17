from __future__ import annotations

from reviewlens.domain.enums import ACTIVE_RUN_STATUSES, FindingDecision, FindingStatus, Role, RunStatus

ALLOWED_RUN_TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.QUEUED: {RunStatus.FETCHING, RunStatus.CANCELLED, RunStatus.SUPERSEDED, RunStatus.FAILED},
    RunStatus.FETCHING: {
        RunStatus.SCANNING,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.SUPERSEDED,
        RunStatus.QUEUED,
    },
    RunStatus.SCANNING: {
        RunStatus.AI_REVIEW,
        RunStatus.VALIDATING,
        RunStatus.PARTIAL,
        RunStatus.COMPLETED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.SUPERSEDED,
        RunStatus.QUEUED,
    },
    RunStatus.AI_REVIEW: {
        RunStatus.VALIDATING,
        RunStatus.PARTIAL,
        RunStatus.COMPLETED,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.SUPERSEDED,
        RunStatus.QUEUED,
    },
    RunStatus.VALIDATING: {
        RunStatus.COMPLETED,
        RunStatus.PARTIAL,
        RunStatus.FAILED,
        RunStatus.CANCELLED,
        RunStatus.SUPERSEDED,
        RunStatus.QUEUED,
    },
    RunStatus.COMPLETED: set(),
    RunStatus.PARTIAL: set(),
    RunStatus.FAILED: set(),
    RunStatus.CANCELLED: set(),
    RunStatus.SUPERSEDED: set(),
}


def can_transition(current: RunStatus, target: RunStatus) -> bool:
    return target in ALLOWED_RUN_TRANSITIONS.get(current, set())


def transition(current: RunStatus, target: RunStatus) -> RunStatus:
    if not can_transition(current, target):
        raise ValueError(f"invalid run transition {current} -> {target}")
    return target


def role_rank(role: Role) -> int:
    return {Role.VIEWER: 1, Role.MAINTAINER: 2, Role.OWNER: 3}[role]


def has_role(role: Role, minimum: Role) -> bool:
    return role_rank(role) >= role_rank(minimum)


def can_view(role: Role) -> bool:
    return has_role(role, Role.VIEWER)


def can_review(role: Role) -> bool:
    return has_role(role, Role.MAINTAINER)


def can_manage_repository(role: Role) -> bool:
    return has_role(role, Role.MAINTAINER)


def can_publish(role: Role) -> bool:
    return has_role(role, Role.MAINTAINER)


def can_manage_policy(role: Role) -> bool:
    return role is Role.OWNER


def can_manage_installations(role: Role) -> bool:
    return role is Role.OWNER


def is_active_run(status: RunStatus) -> bool:
    return status in ACTIVE_RUN_STATUSES


def finding_status_for(decision: FindingDecision) -> FindingStatus:
    return {
        FindingDecision.ACCEPT: FindingStatus.ACCEPTED,
        FindingDecision.DISMISS: FindingStatus.DISMISSED,
        FindingDecision.FALSE_POSITIVE: FindingStatus.FALSE_POSITIVE,
    }[decision]
