from __future__ import annotations

import pytest

from reviewlens.config import Settings


def test_github_modes_and_allowlist_parsing() -> None:
    read_only = Settings(
        app_env="test",
        demo_mode=False,
        github_enabled=True,
        publishing_enabled=False,
        github_allowed_repositories="JordaoViktor/Gobench, JordaoViktor/documind-ai;duplicate/x",
    )
    assert read_only.github_mode == "github_read_only"
    assert read_only.github_allowed_repositories == [
        "jordaoviktor/gobench",
        "jordaoviktor/documind-ai",
        "duplicate/x",
    ]

    json_list = Settings(
        app_env="test",
        demo_mode=False,
        github_enabled=True,
        publishing_enabled=True,
        github_allowed_repositories='["Owner/Repo"]',
    )
    assert json_list.github_mode == "github_publish"
    assert json_list.github_allowlist == {"owner/repo"}

    assert Settings(app_env="test", demo_mode=True).github_mode == "demo"
    assert Settings(app_env="test", demo_mode=False).github_mode == "local"


def test_invalid_github_configuration_is_rejected() -> None:
    with pytest.raises(ValueError, match="PUBLISHING_ENABLED requires GITHUB_ENABLED"):
        Settings(app_env="test", demo_mode=False, github_enabled=False, publishing_enabled=True)
    with pytest.raises(ValueError, match="DEMO_MODE and GITHUB_ENABLED"):
        Settings(app_env="test", demo_mode=True, github_enabled=True)
    with pytest.raises(ValueError, match="owner/name"):
        Settings(
            app_env="test",
            demo_mode=False,
            github_enabled=True,
            github_allowed_repositories="not-a-slug",
        )
