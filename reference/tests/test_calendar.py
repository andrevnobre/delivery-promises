from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from promise_ref.calendar import delivery_date, tier
from promise_ref.model import MON_SAT

from . import fixtures as fx

SP_TZ = ZoneInfo("America/Sao_Paulo")
UTC = ZoneInfo("UTC")


def at(y, m, d, hh, mm, tz=SP_TZ) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=tz)


@pytest.fixture
def cal():
    t = fx.tree()
    return t, fx.holidays(t)


def promise(cal, now, *, transit=2, dest=fx.CAMPINAS, loc=None, svc=None):
    t, h = cal
    d = delivery_date(now, loc or fx.location(), svc or fx.service(), transit, dest, h)
    return d, tier(now, d, dest, t)


class TestWorkedExample:
    """docs/domain.md, 'Worked example'."""

    def test_before_cutoff(self, cal):
        assert promise(cal, at(2027, 3, 8, 10, 0)) == (date(2027, 3, 11), 3)

    def test_at_cutoff_starts_next_business_day(self, cal):
        assert promise(cal, at(2027, 3, 8, 14, 0)) == (date(2027, 3, 12), 4)

    def test_one_minute_before_cutoff(self, cal):
        assert promise(cal, at(2027, 3, 8, 13, 59)) == (date(2027, 3, 11), 3)


class TestLocationAndCarrierCalendars:
    def test_location_works_saturday_carrier_does_not(self, cal):
        # Friday after cutoff: start Saturday (location works), ready Saturday,
        # carrier only collects Monday, one transit day → Tuesday.
        loc = fx.location(working_weekdays=MON_SAT, handling_days=0)
        assert promise(cal, at(2027, 3, 12, 15, 0), transit=1, loc=loc) == (date(2027, 3, 16), 4)

    def test_weekend_order_starts_monday(self, cal):
        # Sunday: start Monday, ready Tuesday, two transit days → Thursday.
        assert promise(cal, at(2027, 3, 7, 9, 0)) == (date(2027, 3, 11), 4)

    def test_same_day(self, cal):
        loc = fx.location(handling_days=0)
        assert promise(cal, at(2027, 3, 8, 9, 0), transit=0, loc=loc) == (date(2027, 3, 8), 0)


class TestHolidays:
    def test_national_holiday_during_transit(self, cal):
        # Monday 19 April, ready and dispatched Monday; Tuesday counts,
        # Wednesday 21 is national → Thursday.
        loc = fx.location(handling_days=0)
        assert promise(cal, at(2027, 4, 19, 10, 0), loc=loc) == (date(2027, 4, 22), 3)

    def test_state_holiday_at_origin_stops_handling_not_the_carrier(self, cal):
        # Origin in São Paulo state. Thursday 8 July; Friday 9 is a SP state holiday,
        # so ready Monday 12; the carrier only skips national holidays → Tuesday 13.
        assert promise(cal, at(2027, 7, 8, 10, 0), transit=1) == (date(2027, 7, 13), 5)

    def test_state_holiday_does_not_affect_origin_elsewhere(self, cal):
        loc = fx.location(area=fx.MANAUS)
        manaus_10am = datetime(2027, 7, 8, 10, 0, tzinfo=ZoneInfo("America/Manaus"))
        # Ready Friday 9 (not a holiday in AM), one transit day → Monday 12.
        # Destination Campinas (SP): Friday 9 isn't the last day, so it doesn't matter.
        assert promise(cal, manaus_10am, transit=1, loc=loc)[0] == date(2027, 7, 12)

    def test_holiday_at_destination_on_the_last_day(self, cal):
        # Friday 22 Jan, same-day handling, one transit day → Monday 25,
        # a São Paulo city holiday → Tuesday 26.
        loc = fx.location(area=fx.CAMPINAS, handling_days=0)
        now = at(2027, 1, 22, 10, 0)
        assert promise(cal, now, transit=1, dest=fx.SAO_PAULO, loc=loc)[0] == date(2027, 1, 26)
        # Same route to Campinas: no holiday there.
        assert promise(cal, now, transit=1, dest=fx.CAMPINAS, loc=loc)[0] == date(2027, 1, 25)

    def test_holiday_at_destination_before_the_last_day_does_not_delay(self, cal):
        # Two transit days: Monday 25 counts for the carrier, arrival Tuesday 26.
        loc = fx.location(area=fx.CAMPINAS, handling_days=0)
        assert promise(cal, at(2027, 1, 22, 10, 0), transit=2, dest=fx.SAO_PAULO, loc=loc)[0] == date(2027, 1, 26)

    def test_municipal_holiday_at_origin_stops_handling(self, cal):
        # Origin in São Paulo city on Monday 25 Jan: start day moves to Tuesday.
        assert promise(cal, at(2027, 1, 25, 9, 0), transit=1)[0] == date(2027, 1, 28)


class TestTimeZones:
    def test_cutoff_is_in_the_location_time_zone(self, cal):
        # 14:30 in São Paulo is 13:30 in Manaus: still before a Manaus DC's 14:00 cutoff.
        loc = fx.location(area=fx.MANAUS, handling_days=0)
        now = at(2027, 3, 8, 14, 30)
        assert promise(cal, now, transit=1, loc=loc)[0] == date(2027, 3, 9)

    def test_tier_counts_from_today_at_the_destination(self, cal):
        # 03:30 UTC on Tuesday 9 March: Monday 23:30 in Manaus (after cutoff → start Tuesday),
        # already Tuesday in São Paulo. Delivery Wednesday 10 is tier 1 for a shopper in Campinas.
        loc = fx.location(area=fx.MANAUS, handling_days=0)
        now = datetime(2027, 3, 9, 3, 30, tzinfo=UTC)
        assert promise(cal, now, transit=1, loc=loc) == (date(2027, 3, 10), 1)

    def test_naive_datetime_is_rejected(self, cal):
        with pytest.raises(ValueError):
            promise(cal, datetime(2027, 3, 8, 10, 0))


def test_tier_is_capped_at_ten(cal):
    assert promise(cal, at(2027, 3, 8, 10, 0), transit=15)[1] == 10
