import pytest

from albo.core.values import canonical_municipality, norm_municipality, parse_date


@pytest.mark.parametrize("raw,expected", [
    ("12/03/2025", "2025-03-12"),
    ("12-03-2025", "2025-03-12"),
    ("12.3.25", "2025-03-12"),
    ("2025-03-12", "2025-03-12"),
    ("1° marzo 2025", "2025-03-01"),
    ("3 Aprile 2025", "2025-04-03"),
    ("del 21/02/2025", "2025-02-21"),
    ("31/02/2025", None),        # impossible date
    ("12/03/1850", None),        # implausible year
    ("marzo", None),
    ("", None),
    (None, None),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_norm_municipality_ignores_prefix_and_case():
    assert norm_municipality("COMUNE DI CAMERINO") == norm_municipality("Camerino") == "camerino"


@pytest.mark.parametrize("raw,expected", [
    ("Pesaro", "Comune di Pesaro"),
    ("Comune di Pesaro", "Comune di Pesaro"),
    ("COMUNE DI PESARO", "Comune di Pesaro"),
    ("COMUNE DI REGIONE MARCHE", "Regione Marche"),
    ("regione marche", "Regione Marche"),
    ("COMUNE DI PROVINCIA DI PESARO E URBINO", "Provincia di Pesaro e Urbino"),
    ("CITT\u00c0 METROPOLITANA DI ROMA CAPITALE", "Citt\u00e0 Metropolitana di Roma Capitale"),
    ("Città di Pesaro", "Comune di Pesaro"),
    ("  Pesaro   ", "Comune di Pesaro"),
    ("Comune di ", None),
    (None, None),
])
def test_canonical_municipality_formats_issuing_authority(raw, expected):
    assert canonical_municipality(raw) == expected

