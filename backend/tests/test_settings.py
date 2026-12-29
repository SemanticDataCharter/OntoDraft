"""The example settings start the application, and text cannot break a query."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.database import _interpolate_cypher
from app.services.graph_service import resolve_address

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not (ROOT / ".env.example").exists(), reason="run from a full checkout")
def test_the_example_environment_loads(monkeypatch):
    for line in (ROOT / ".env.example").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            monkeypatch.setenv(name, value)
    settings = Settings(_env_file=None)
    assert settings.CORS_ORIGINS == ["http://localhost:5173", "http://localhost:3000"]


@pytest.mark.parametrize("value", ['["http://a.test"]', "http://a.test"])
def test_cors_origins_takes_both_forms(monkeypatch, value):
    monkeypatch.setenv("CORS_ORIGINS", value)
    assert Settings(_env_file=None).CORS_ORIGINS == ["http://a.test"]


def test_placeholders_in_a_value_are_left_alone():
    query = _interpolate_cypher("{a: $label, b: $uri}", {"label": "$uri $$", "uri": "x"})
    assert query == r"{a: '\u0024uri \u0024\u0024', b: 'x'}"


@pytest.mark.parametrize(
    ("given", "address"),
    [
        ("Pump", "https://d.test/p#Pump"),
        ("#Pump", "https://d.test/p#Pump"),
        ("Flow rate", "https://d.test/p#Flow_rate"),
        ("https://other.test/x", "https://other.test/x"),
        ("urn:x:y", "urn:x:y"),
        ("xsd:float", "xsd:float"),
        ("http://www.w3.org/2001/XMLSchema#float", "xsd:float"),
    ],
)
def test_one_form_of_address(given, address):
    assert resolve_address(given, "https://d.test/p#") == address
