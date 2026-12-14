"""#8: holidays for one year.

- National: the official fixed-date holidays plus Good Friday. Real.
- State: one invented date per state (real state holidays exist, but checking
  each one is not worth it for synthetic data; the data card says so).
- Municipal, invented: every municipality gets an anniversary (any day of the
  year) and, for 70%, a patron saint's day from a list of common feast days.
  Carnival (Monday and Tuesday) and Corpus Christi are not national holidays in
  Brazil but are declared by many municipalities; they are added to a share of
  them, more often in larger cities.

The spread matters: municipal holidays decide how many full zones there are
(docs/zones.md), so dates are spread over the whole year on purpose.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from .sources import Municipality

# Real feast days commonly kept as municipal holidays (day, month).
PATRON_SAINTS = [
    (20, 1),  # São Sebastião
    (2, 2),  # Nossa Senhora dos Navegantes / da Candelária
    (19, 3),  # São José
    (23, 4),  # São Jorge
    (13, 6),  # Santo Antônio
    (24, 6),  # São João
    (29, 6),  # São Pedro
    (26, 7),  # Sant'Ana
    (15, 8),  # Assunção de Nossa Senhora
    (16, 8),  # São Roque
    (29, 9),  # São Miguel
    (4, 10),  # São Francisco
    (8, 12),  # Nossa Senhora da Conceição
]


def easter(year: int) -> date:
    """Anonymous Gregorian algorithm."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7  # noqa: E741
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = (h + l - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def national(year: int) -> list[date]:
    fixed = [(1, 1), (21, 4), (1, 5), (7, 9), (12, 10), (2, 11), (15, 11), (20, 11), (25, 12)]
    return sorted([date(year, m, d) for d, m in fixed] + [easter(year) - timedelta(days=2)])


def generate_holidays(
    municipalities: list[Municipality], states: list[str], year: int, seed: int
) -> list[tuple[date, str]]:
    rng = random.Random(seed)
    out = [(d, "BR") for d in national(year)]
    taken = set(national(year))
    days_of_year = [date(year, 1, 1) + timedelta(days=i) for i in range((date(year + 1, 1, 1) - date(year, 1, 1)).days)]

    for uf in sorted(states):
        out.append((rng.choice([d for d in days_of_year if d not in taken]), uf))

    e = easter(year)
    carnival = [e - timedelta(days=48), e - timedelta(days=47)]
    corpus_christi = e + timedelta(days=60)
    for m in sorted(municipalities, key=lambda t: t.ibge_code):
        days = {rng.choice(days_of_year)}  # anniversary
        if rng.random() < 0.7:
            d, mo = rng.choice(PATRON_SAINTS)
            days.add(date(year, mo, d))
        big = (m.population or 0) >= 100_000 or m.capital
        if rng.random() < (0.8 if big else 0.4):
            days.update(carnival)
        if rng.random() < (0.7 if big else 0.3):
            days.add(corpus_christi)
        out += [(d, m.ibge_code) for d in sorted(days - taken)]
    return out
