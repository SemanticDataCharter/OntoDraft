"""Abbreviations leave the label and become synonyms; qualifiers stay."""

from __future__ import annotations

import pytest

from app.utils.labels import clean_synonyms, split_abbreviations


@pytest.mark.parametrize(("label", "name", "synonyms"), [
    ("Systolic Blood Pressure (SBP)", "Systolic Blood Pressure", ["SBP"]),
    ("Estimated Glomerular Filtration Rate (eGFR)", "Estimated Glomerular Filtration Rate", ["eGFR"]),
    ("Guideline-Directed Medical Therapy (GDMT)", "Guideline-Directed Medical Therapy", ["GDMT"]),
    ("Cardiovascular Disease (CVD)", "Cardiovascular Disease", ["CVD"]),
    ("Electrocardiography (ECG)", "Electrocardiography", ["ECG"]),
    ("Carbon Dioxide (CO2)", "Carbon Dioxide", ["CO2"]),
    ("Centers for Disease Control (CDC)", "Centers for Disease Control", ["CDC"]),
    # The short name keeps the words the abbreviation does not stand for.
    ("B-Type Natriuretic Peptide (BNP) Test", "B-Type Natriuretic Peptide Test", ["BNP Test"]),
    ("High-Sensitivity Troponin (hs-cTn) Test", "High-Sensitivity Troponin Test", ["hs-cTn Test"]),
    ("Automated Office Blood Pressure (AOBP) Measurement",
     "Automated Office Blood Pressure Measurement", ["AOBP Measurement"]),
    ("Coronary Artery Calcium (CAC) Scoring", "Coronary Artery Calcium Scoring", ["CAC Scoring"]),
    ("Standardized Blood Pressure (BP) Protocol", "Standardized Blood Pressure Protocol",
     ["Standardized BP Protocol"]),
    ("Blood Pressure (BP) in Kidney Disease (KD)", "Blood Pressure in Kidney Disease",
     ["BP in Kidney Disease", "Blood Pressure in KD"]),
])
def test_an_abbreviation_becomes_a_synonym(label, name, synonyms):
    assert split_abbreviations(label) == (name, synonyms)


@pytest.mark.parametrize("label", [
    "Force (physics)", "Force (Physics)", "Holidays (US)", "Blood Pressure (Office)",
    "Pressure (mm Hg)", "Hepatitis (type B)", "Diabetes (2)", "Stage 1 Hypertension",
    "BP Surge", "(SBP)", "", "Mass (kg)",
])
def test_everything_else_stays(label):
    assert split_abbreviations(label) == (label, [])


def test_synonyms_are_texts_once_each():
    assert clean_synonyms(["SBP", " SBP ", "", None, 3, "Upper  value", "Name"], "Name") == ["SBP", "Upper value"]
    assert clean_synonyms("SBP") == ["SBP"]
    assert clean_synonyms(None) == []


def test_a_change_of_synonyms_shows_in_the_comparison_of_versions():
    from app.services.diff_service import compute_diff

    def snapshot(names):
        return {"nodes": [{"uri": "u", "label": "Pump", "properties": {"synonyms": names}}], "edges": []}

    diff = compute_diff(snapshot(["A"]), 1, snapshot(["B", "A"]), 2)
    assert diff.nodes[0].changes == {"synonyms": {"old": "A", "new": "A, B"}}
