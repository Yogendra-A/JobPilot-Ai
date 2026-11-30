from backend.app.config import Settings


def test_missing_token_is_allowed() -> None:
    settings = Settings(_env_file=None, freehire_token=None)
    assert settings.freehire_mcp_url.endswith("/api/v1/mcp")


def test_preferences_validate() -> None:
    from backend.app.search_preferences import SearchPreferences

    prefs = SearchPreferences()
    assert prefs.posted_within_hours == 72
    assert "Python" in prefs.skills
