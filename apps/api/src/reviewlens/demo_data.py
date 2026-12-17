from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from reviewlens.review.diffgen import generate_unified_diff


@dataclass
class DemoFixture:
    fixture_id: str
    repository_slug: str
    repository_name: str
    language: str
    pr_number: int
    title: str
    author: str
    branch: str
    base_files: dict[str, str]
    head_files: dict[str, str]
    label: str = "bad"  # "good" | "bad" demo label
    description: str = ""
    renames: dict[str, str] = field(default_factory=dict)
    symlink_paths: set[str] = field(default_factory=set)

    def diff(self) -> str:
        return generate_unified_diff(self.base_files, self.head_files, renames=self.renames)

    def head_sha(self) -> str:
        import hashlib

        digest = hashlib.sha256(self.diff().encode("utf-8")).hexdigest()
        return digest[:40]

    def base_sha(self) -> str:
        import hashlib

        digest = hashlib.sha256(
            "\n".join(f"{k}:{v}" for k, v in sorted(self.base_files.items())).encode()
        ).hexdigest()
        return digest[:40]


def _fixtures() -> list[DemoFixture]:
    payments_base = '''from __future__ import annotations

import hashlib
import subprocess

import requests


def fetch_user(user_id: str) -> dict:
    response = requests.get(f"https://users.internal/{user_id}", timeout=5)
    return response.json()


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
'''

    payments_bad_head = '''from __future__ import annotations

import hashlib
import subprocess

import requests


API_PASSWORD = "demo-not-a-real-secret-123"


def fetch_user(user_id: str) -> dict:
    response = requests.get(f"https://users.internal/{user_id}")
    return response.json()


def render_report(user_id: str) -> bytes:
    return subprocess.check_output(f"cat /tmp/{user_id}", shell=True)


def find_payment(connection, payment_id: str):
    query = f"SELECT * FROM payments WHERE id = '{payment_id}'"
    return connection.execute(query)


def hash_token(value: str) -> str:
    return hashlib.md5(value.encode()).hexdigest()
'''

    payments_good_head = '''from __future__ import annotations

import hashlib

import requests


def fetch_user(user_id: str) -> dict:
    response = requests.get(f"https://users.internal/{user_id}", timeout=5)
    response.raise_for_status()
    return response.json()


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
'''

    payments_good_base = '''from __future__ import annotations

import hashlib

import requests


def fetch_user(user_id: str) -> dict:
    response = requests.get(f"https://users.internal/{user_id}")
    return response.json()


def hash_token(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()
'''

    web_base = '''export type Profile = {
  id: string;
  displayName: string;
};

export function renderProfile(container: HTMLElement, profile: Profile): void {
  const safeName = profile.displayName.trim();
  container.textContent = safeName;
}
'''
    web_bad_head = '''export type Profile = {
  id: string;
  displayName: string;
};

export function renderProfile(container: HTMLElement, profile: Profile): void {
  const rawName = profile.displayName.trim();
  container.innerHTML = rawName;
}

export function evaluateExpression(expression: string): unknown {
  return eval(expression);
}
'''
    web_good_head = '''export type Profile = {
  id: string;
  displayName: string;
};

export function renderProfile(container: HTMLElement, profile: Profile): void {
  const safeName = profile.displayName.trim();
  container.textContent = safeName;
}

export function formatProfileLabel(profile: Profile): string {
  return profile.displayName.trim().toUpperCase();
}
'''
    web_test = '''import { formatProfileLabel } from "./profile";

describe("formatProfileLabel", () => {
  it("formats the display name", () => {
    expect(formatProfileLabel({ id: "1", displayName: " ada " })).toBe("ADA");
  });
});
'''

    billing_base = '''from __future__ import annotations

import pickle


def load_config(raw: bytes) -> dict:
    return pickle.loads(raw)
'''
    billing_bad_head = '''from __future__ import annotations

import pickle

import yaml


def load_config(raw: bytes) -> dict:
    return pickle.loads(raw)


def load_settings(raw: bytes):
    try:
        return yaml.load(raw)
    except Exception:
        pass
'''
    return [
        DemoFixture(
            fixture_id="payments-retry-helper",
            repository_slug="acme/payments-api",
            repository_name="acme/payments-api",
            language="python",
            pr_number=101,
            title="Add payment retry helper",
            author="dana",
            branch="feature/retry-helper",
            base_files={"app/payments.py": payments_base},
            head_files={"app/payments.py": payments_bad_head},
            label="bad",
            description="Synthetic PR with deterministic security and reliability issues.",
        ),
        DemoFixture(
            fixture_id="payments-harden-timeouts",
            repository_slug="acme/payments-api",
            repository_name="acme/payments-api",
            language="python",
            pr_number=102,
            title="Harden timeout handling",
            author="dana",
            branch="fix/timeouts",
            base_files={"app/payments.py": payments_good_base},
            head_files={"app/payments.py": payments_good_head},
            label="good",
            description="Synthetic PR with safe equivalents and no blocking findings.",
        ),
        DemoFixture(
            fixture_id="web-profile-panel",
            repository_slug="acme/web-console",
            repository_name="acme/web-console",
            language="typescript",
            pr_number=12,
            title="Add profile renderer",
            author="lee",
            branch="feature/profile-panel",
            base_files={"src/profile.ts": web_base},
            head_files={"src/profile.ts": web_bad_head},
            label="bad",
            description="Synthetic TypeScript PR with DOM XSS and dynamic eval issues.",
        ),
        DemoFixture(
            fixture_id="web-profile-safe",
            repository_slug="acme/web-console",
            repository_name="acme/web-console",
            language="typescript",
            pr_number=13,
            title="Use textContent for profile renderer",
            author="lee",
            branch="fix/profile-renderer",
            base_files={"src/profile.ts": web_base},
            head_files={"src/profile.ts": web_good_head, "src/profile.test.ts": web_test},
            label="good",
            description="Safe TypeScript change with a matching test update.",
        ),
        DemoFixture(
            fixture_id="billing-unsafe-deserialization",
            repository_slug="acme/billing-worker",
            repository_name="acme/billing-worker",
            language="python",
            pr_number=7,
            title="Refactor config loading",
            author="sam",
            branch="refactor/config-loader",
            base_files={"worker/config.py": billing_base},
            head_files={"worker/config.py": billing_bad_head},
            label="bad",
            description="Synthetic Python PR with unsafe deserialization and YAML loading.",
        ),
    ]


FIXTURES: dict[str, DemoFixture] = {fixture.fixture_id: fixture for fixture in _fixtures()}


def list_fixtures() -> list[DemoFixture]:
    return list(FIXTURES.values())


def get_fixture(fixture_id: str) -> DemoFixture:
    if fixture_id not in FIXTURES:
        raise KeyError(fixture_id)
    return FIXTURES[fixture_id]


def fixture_for_repository(slug: str) -> list[DemoFixture]:
    return [fixture for fixture in FIXTURES.values() if fixture.repository_slug == slug]


def fixture_by_number(slug: str, number: int) -> DemoFixture | None:
    for fixture in FIXTURES.values():
        if fixture.repository_slug == slug and fixture.pr_number == number:
            return fixture
    return None


def fixture_labels(fixture: DemoFixture) -> dict[str, Any]:
    return {"fixture_id": fixture.fixture_id, "label": fixture.label, "description": fixture.description}
