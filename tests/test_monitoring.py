import pytest

from backend.database import initialize_catalogue, open_database
from backend.monitoring import change_diff, recent_changes, review_change, save_observation, status_rows


def test_change_is_recorded_once_and_remains_private_until_review(tmp_path):
    engine = open_database(f"sqlite:///{(tmp_path / 'monitor.sqlite3').as_posix()}")
    try:
        initialize_catalogue(engine)
        slug = "pmuy"
        first = {"schemeContent": {"benefits": ["first"]}, "eligibilityCriteria": {}}
        same = {"eligibilityCriteria": {}, "schemeContent": {"benefits": ["first"]}}
        updated = {"schemeContent": {"benefits": ["second"]}, "eligibilityCriteria": {}}
        save_observation(engine, slug, first, None)
        save_observation(engine, slug, same, None)
        save_observation(engine, slug, None, "HTTP 503")
        assert recent_changes(engine) == []
        assert status_rows(engine)[0]["error"] == "HTTP 503"

        save_observation(engine, slug, updated, None)
        save_observation(engine, slug, updated, None)
        pending = recent_changes(engine, "pending")
        assert len(pending) == 1
        assert recent_changes(engine, "confirmed") == []
        assert status_rows(engine)[0]["error"] is None

        change_id = pending[0]["id"]
        diff = change_diff(engine, change_id)
        assert 'first' in diff and 'second' in diff
        review_change(engine, change_id, "confirmed", "The source now uses different benefit wording.")
        assert recent_changes(engine, "confirmed")[0]["id"] == change_id
        with pytest.raises(ValueError, match="already been reviewed"):
            review_change(engine, change_id, "dismissed", "Duplicate")
    finally:
        engine.dispose()
