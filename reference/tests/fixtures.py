"""A tiny Brazil used by the tests. CEP ranges are invented; IBGE codes and time zones are real."""

from datetime import date, time

from promise_ref.areas import Area, AreaTree
from promise_ref.calendar import Holidays
from promise_ref.countries.brazil import STATE_TIME_ZONES, Brazil
from promise_ref.model import MON_FRI, Location, Method, Service
from promise_ref.postal import PostalRange

SAO_PAULO = "3550308"
CAMPINAS = "3509502"
MANAUS = "1302603"
NORONHA = "2605459"  # Fernando de Noronha, PE, own time zone

# 2027 dates used below. 2027-03-08 is a Monday.
NATIONAL_HOLIDAY = date(2027, 4, 21)  # Wednesday
SP_STATE_HOLIDAY = date(2027, 7, 9)  # Friday
SAO_PAULO_HOLIDAY = date(2027, 1, 25)  # Monday, São Paulo city only


def tree() -> AreaTree:
    t = AreaTree()
    t.add(Area("BR", None))
    for uf in ("SP", "AM", "PE"):
        t.add(Area(uf, "BR", STATE_TIME_ZONES[uf]))
    t.add(Area(SAO_PAULO, "SP", postal_ranges=(PostalRange(1_000_000, 5_999_999),)))
    t.add(Area(CAMPINAS, "SP", postal_ranges=(PostalRange(13_000_000, 13_139_999),)))
    t.add(Area(MANAUS, "AM", postal_ranges=(PostalRange(69_000_000, 69_099_999),)))
    t.add(Area(NORONHA, "PE", "America/Noronha", (PostalRange(53_990_000, 53_999_999),)))
    t.validate()
    Brazil().validate_areas(t)
    return t


def holidays(t: AreaTree) -> Holidays:
    return Holidays(
        t,
        [
            (NATIONAL_HOLIDAY, "BR"),
            (SP_STATE_HOLIDAY, "SP"),
            (SAO_PAULO_HOLIDAY, SAO_PAULO),
        ],
    )


def location(area: str = SAO_PAULO, **kw) -> Location:
    defaults = dict(
        id="dc-1",
        kind="dc",
        area=area,
        working_weekdays=MON_FRI,
        cutoff=time(14, 0),
        handling_days=1,
    )
    return Location(**{**defaults, **kw})


def service(**kw) -> Service:
    defaults = dict(
        id="std-1",
        carrier="carrier-a",
        method=Method.STANDARD,
        working_weekdays=MON_FRI,
        cubic_divisor=6000,
        currency="BRL",
    )
    return Service(**{**defaults, **kw})
