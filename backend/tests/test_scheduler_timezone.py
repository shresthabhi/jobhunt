"""The scheduler must start checking at once, whatever timezone the machine runs on."""

import threading
import time

import pytest

from jobhunt.api import scheduler


@pytest.mark.parametrize("machine_tz", ["UTC", "Asia/Kolkata", "America/New_York"])
def test_first_check_runs_at_startup(monkeypatch, machine_tz):
    # On the UTC server the first check was read as New York time and came 5 hours late.
    monkeypatch.setenv("TZ", machine_tz)
    time.tzset()
    ticked = threading.Event()
    monkeypatch.setattr(scheduler, "_make_tick", lambda queue, recovery: ticked.set)
    try:
        scheduler.start(queue=True, recovery=False)
        assert ticked.wait(3)
    finally:
        scheduler.stop()
        monkeypatch.undo()
        time.tzset()
