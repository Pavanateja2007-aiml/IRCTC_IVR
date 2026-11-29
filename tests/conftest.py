import pytest

import main


@pytest.fixture(autouse=True)
def isolated_bookings(tmp_path, monkeypatch):
    """Keep tests from changing real booking data."""
    monkeypatch.setattr(main, "BOOKING_FILE", tmp_path / "bookings.json")
    monkeypatch.setattr(main, "bookings", {})
