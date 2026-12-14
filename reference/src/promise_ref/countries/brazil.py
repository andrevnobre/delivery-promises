"""Brazil: CEP, and an area tree of country > state (UF) > municipality (IBGE code)."""

from __future__ import annotations

import re

from ..areas import AreaTree, InvalidAreaTree
from ..postal import InvalidPostalCode, numeric_key

# First two digits of a municipality's IBGE code identify its state.
IBGE_STATE_CODES = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL",
    "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR",
    "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}  # fmt: skip

# Default time zone per state. A few municipalities differ (Fernando de Noronha
# in PE uses America/Noronha; the far west of AM uses America/Eirunepe) and set
# their own zone in the data, which overrides the state's.
STATE_TIME_ZONES = {
    "AC": "America/Rio_Branco", "AL": "America/Maceio", "AM": "America/Manaus",
    "AP": "America/Belem", "BA": "America/Bahia", "CE": "America/Fortaleza",
    "DF": "America/Sao_Paulo", "ES": "America/Sao_Paulo", "GO": "America/Sao_Paulo",
    "MA": "America/Fortaleza", "MG": "America/Sao_Paulo", "MS": "America/Campo_Grande",
    "MT": "America/Cuiaba", "PA": "America/Belem", "PB": "America/Fortaleza",
    "PE": "America/Recife", "PI": "America/Fortaleza", "PR": "America/Sao_Paulo",
    "RJ": "America/Sao_Paulo", "RN": "America/Fortaleza", "RO": "America/Porto_Velho",
    "RR": "America/Boa_Vista", "RS": "America/Sao_Paulo", "SC": "America/Sao_Paulo",
    "SE": "America/Maceio", "SP": "America/Sao_Paulo", "TO": "America/Araguaina",
}  # fmt: skip

_SEPARATORS = re.compile(r"[\s.\-]")


class Brazil:
    code = "BR"

    def normalize(self, raw: str) -> str:
        """'01310-100', '01.310-100' and '01310100' all become '01310100'."""
        digits = _SEPARATORS.sub("", raw)
        if len(digits) != 8 or not digits.isdigit():
            raise InvalidPostalCode(raw)
        return digits

    def encode(self, code: str) -> int:
        return numeric_key(code)

    def validate_areas(self, tree: AreaTree) -> None:
        if tree.root.id != self.code:
            raise InvalidAreaTree(f"root must be {self.code}, got {tree.root.id}")
        for area in tree.areas.values():
            depth = len(tree.ancestors_and_self(area.id)) - 1
            if depth == 1 and area.id not in STATE_TIME_ZONES:
                raise InvalidAreaTree(f"unknown state {area.id}")
            if depth == 2:
                if not (len(area.id) == 7 and area.id.isdigit()):
                    raise InvalidAreaTree(f"municipality id must be a 7-digit IBGE code: {area.id}")
                if IBGE_STATE_CODES.get(area.id[:2]) != area.parent:
                    raise InvalidAreaTree(f"municipality {area.id} is not in state {area.parent}")
            if depth > 2:
                raise InvalidAreaTree(f"{area.id}: Brazil has two levels below the country")
