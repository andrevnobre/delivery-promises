"""Public source data, downloaded at generation time and never committed.

- Municipalities (IBGE code, name, state, coordinates, capital flag, time zone):
  kelvins/municipios-brasileiros, MIT licence, pinned to a commit and checked by hash.
- Population: IBGE, Censo Demográfico 2022, SIDRA table 4709, variable 93
  (resident population). IBGE data is public; the source must be cited as "IBGE".
- State CEP blocks: the public first-level CEP ranges per state, as coded in
  geobr's cep_to_state (IPEA, MIT licence). Small enough to live in this file.
"""

from __future__ import annotations

import csv
import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MUNICIPALITIES_URL = (
    "https://raw.githubusercontent.com/kelvins/municipios-brasileiros/"
    "503e2f70bbf1b4b7ec0b1f68b09086ccc38fe861/csv/municipios.csv"
)
MUNICIPALITIES_SHA256 = "22bd03d004361329f69ddfa3f6c99cd53012aa53972a172e10b141288ad0b1fe"
POPULATION_URL = (
    "https://servicodados.ibge.gov.br/api/v3/agregados/4709/periodos/2022/variaveis/93?localidades=N6%5Ball%5D"
)

STATE_CEP_BLOCKS: dict[str, list[tuple[int, int]]] = {
    "AC": [(69900000, 69999999)],
    "AL": [(57000000, 57999999)],
    "AM": [(69000000, 69299999), (69400000, 69899999)],
    "AP": [(68900000, 68999999)],
    "BA": [(40000000, 48999999)],
    "CE": [(60000000, 63999999)],
    "DF": [(70000000, 72799999), (73000000, 73699999)],
    "ES": [(29000000, 29999999)],
    "GO": [(72800000, 72999999), (73700000, 76799999)],
    "MA": [(65000000, 65999999)],
    "MG": [(30000000, 39999999)],
    "MS": [(79000000, 79999999)],
    "MT": [(78000000, 78899999)],
    "PA": [(66000000, 68899999)],
    "PB": [(58000000, 58999999)],
    "PE": [(50000000, 56999999)],
    "PI": [(64000000, 64999999)],
    "PR": [(80000000, 87999999)],
    "RJ": [(20000000, 28999999)],
    "RN": [(59000000, 59999999)],
    "RO": [(76800000, 76999999)],
    "RR": [(69300000, 69399999)],
    "RS": [(90000000, 99999999)],
    "SC": [(88000000, 89999999)],
    "SE": [(49000000, 49999999)],
    "SP": [(1000000, 19999999)],
    "TO": [(77000000, 77999999)],
}


@dataclass(frozen=True)
class Municipality:
    ibge_code: str
    name: str
    state: str  # UF
    lat: float
    lon: float
    capital: bool
    time_zone: str  # as given by the source; offsets matter, names are coarse
    population: int | None  # None: created after the 2022 census


class SourceChanged(RuntimeError):
    pass


def _download(url: str, dest: Path, attempts: int = 5) -> bytes:
    """Fetch once into dest. The IBGE API sometimes answers 403 to CI runners: retry with backoff."""
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "delivery-promises-generator"})
        for i in range(attempts):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 (fixed https URLs)
                    dest.write_bytes(resp.read())
                break
            except urllib.error.URLError:
                if i == attempts - 1:
                    raise
                time.sleep(2 ** (i + 1))
    return dest.read_bytes()


def load_municipalities(raw_dir: Path) -> list[Municipality]:
    """Downloads into raw_dir on first use, then reads the cached files."""
    from promise_ref.countries.brazil import IBGE_STATE_CODES

    data = _download(MUNICIPALITIES_URL, raw_dir / "municipios.csv")
    if hashlib.sha256(data).hexdigest() != MUNICIPALITIES_SHA256:
        raise SourceChanged("municipios.csv does not match the pinned hash")

    pop_doc = json.loads(_download(POPULATION_URL, raw_dir / "populacao-2022.json"))
    population = {s["localidade"]["id"]: int(s["serie"]["2022"]) for s in pop_doc[0]["resultados"][0]["series"]}
    if len(population) < 5500:
        raise SourceChanged(f"population source has only {len(population)} municipalities")

    out = []
    for row in csv.DictReader(data.decode("utf-8").splitlines()):
        out.append(
            Municipality(
                ibge_code=row["codigo_ibge"],
                name=row["nome"],
                state=IBGE_STATE_CODES[row["codigo_uf"]],
                lat=float(row["latitude"]),
                lon=float(row["longitude"]),
                capital=row["capital"] == "1",
                time_zone=row["fuso_horario"],
                population=population.get(row["codigo_ibge"]),
            )
        )
    return out
