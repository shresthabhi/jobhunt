from datetime import date

from jobhunt.adapters import eightfold
from jobhunt.adapters.base import parse_date


def test_eightfold_zero_posted_ts_is_unknown_not_1970():
    # Infineon's Eightfold board sent postedTs 0; it was stored as 1970-01-01
    assert eightfold._epoch_s(0) == ("0", None)
    assert eightfold._epoch_s("0") == ("0", None)
    assert eightfold._epoch_s(-5) == ("-5", None)
    assert eightfold._epoch_s(1795419048) == ("1795419048", date(2026, 11, 23))
    assert eightfold._epoch_s(None) == (None, None)


def test_epoch_ms_zero_is_unknown():
    assert parse_date(0, epoch_ms=True) is None
    assert parse_date("0", epoch_ms=True) is None
    assert parse_date(1795419048000, epoch_ms=True) == date(2026, 11, 23)
