import random

import pytest

from promise_ref.areas import Area, AreaTree, InvalidAreaTree
from promise_ref.countries.brazil import Brazil
from promise_ref.country import UnknownPostalCode, resolve
from promise_ref.postal import (
    ALPHABET,
    BASE,
    InvalidPostalCode,
    PostalRange,
    alphanumeric_key,
    alphanumeric_prefix_range,
)

from . import fixtures as fx


class TestBrazilPostalCodes:
    @pytest.mark.parametrize("raw", ["01310-100", "01310100", "01.310-100", " 01310 100 "])
    def test_normalize_accepts_common_forms(self, raw):
        assert Brazil().normalize(raw) == "01310100"

    @pytest.mark.parametrize("raw", ["1310-100", "013101000", "0131O100", ""])
    def test_normalize_rejects_malformed(self, raw):
        with pytest.raises(InvalidPostalCode):
            Brazil().normalize(raw)

    def test_encode_drops_leading_zeros_and_keeps_order(self):
        br = Brazil()
        assert br.encode("01310100") == 1_310_100
        assert br.encode("01310100") < br.encode("13010000") < br.encode("69000000")

    def test_resolve(self):
        t = fx.tree()
        assert resolve(Brazil(), t, "01310-100") == (1_310_100, fx.SAO_PAULO)
        assert resolve(Brazil(), t, "13010-000") == (13_010_000, fx.CAMPINAS)

    def test_resolve_unknown_code_is_an_error(self):
        with pytest.raises(UnknownPostalCode):
            resolve(Brazil(), fx.tree(), "99999-999")

    def test_range_boundaries_are_inclusive(self):
        t = fx.tree()
        assert t.leaf_for_key(1_000_000) == fx.SAO_PAULO
        assert t.leaf_for_key(5_999_999) == fx.SAO_PAULO
        assert t.leaf_for_key(999_999) is None
        assert t.leaf_for_key(6_000_000) is None


class TestAlphanumericKeys:
    def test_order_matches_string_order_and_keys_are_unique(self):
        rng = random.Random(7)
        codes = {
            "".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 7)))
            for _ in range(5000)
        }
        # Include codes that only differ by trailing zeros, the case base 36 got wrong.
        codes |= {"W1", "W10", "W100", "W1A", "A", "A0", "Z", "ZZZZZZZ"}
        by_string = sorted(codes)
        by_key = sorted(codes, key=lambda c: alphanumeric_key(c, 7))
        assert by_key == by_string
        assert len({alphanumeric_key(c, 7) for c in codes}) == len(codes)

    def test_prefix_range_covers_exactly_the_codes_with_that_prefix(self):
        rng = random.Random(11)
        r = alphanumeric_prefix_range("W1", 7)
        for _ in range(5000):
            code = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 7)))
            assert (alphanumeric_key(code, 7) in r) == code.startswith("W1")

    def test_uk_style_parts_padded_to_fixed_width_keep_the_hierarchy(self):
        # An adapter that pads the outward code to 4 before the inward code:
        # every W1 code falls in the W1 outward range, and no W10 code does.
        def uk(outward: str, inward: str) -> int:
            return alphanumeric_key(outward, 4) * BASE**3 + alphanumeric_key(inward, 3)

        w1 = PostalRange(uk("W1", "000"), uk("W1", "ZZZ"))
        assert uk("W1", "1AA") in w1
        assert uk("W10", "1AA") not in w1
        assert uk("W1", "ZZZ") < uk("W10", "000")

    def test_rejects_symbols_outside_the_alphabet(self):
        with pytest.raises(InvalidPostalCode):
            alphanumeric_key("ab1", 7)


class TestAreaTree:
    def test_time_zone_is_inherited_and_can_be_overridden(self):
        t = fx.tree()
        assert t.time_zone(fx.SAO_PAULO).key == "America/Sao_Paulo"
        assert t.time_zone(fx.MANAUS).key == "America/Manaus"
        assert t.time_zone(fx.NORONHA).key == "America/Noronha"

    def test_overlapping_ranges_are_rejected(self):
        t = AreaTree()
        t.add(Area("BR", None, "America/Sao_Paulo"))
        t.add(Area("SP", "BR"))
        t.add(Area(fx.SAO_PAULO, "SP", postal_ranges=(PostalRange(1, 10),)))
        t.add(Area(fx.CAMPINAS, "SP", postal_ranges=(PostalRange(10, 20),)))
        with pytest.raises(InvalidAreaTree, match="overlap"):
            t.validate()

    def test_ranges_on_a_non_leaf_are_rejected(self):
        t = AreaTree()
        t.add(Area("BR", None, "America/Sao_Paulo"))
        t.add(Area("SP", "BR", postal_ranges=(PostalRange(1, 10),)))
        t.add(Area(fx.SAO_PAULO, "SP"))
        with pytest.raises(InvalidAreaTree, match="non-leaf"):
            t.validate()

    def test_leaf_without_time_zone_is_rejected(self):
        t = AreaTree()
        t.add(Area("BR", None))
        t.add(Area("SP", "BR"))
        with pytest.raises(InvalidAreaTree, match="time zone"):
            t.validate()

    def test_brazil_checks_municipality_belongs_to_its_state(self):
        t = AreaTree()
        t.add(Area("BR", None))
        t.add(Area("AM", "BR", "America/Manaus"))
        t.add(Area(fx.SAO_PAULO, "AM"))  # São Paulo's IBGE code starts with 35 (SP)
        t.validate()
        with pytest.raises(InvalidAreaTree, match="not in state"):
            Brazil().validate_areas(t)
