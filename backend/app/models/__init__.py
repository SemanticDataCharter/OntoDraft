"""OntoDraft ORM models – re-exported for convenience."""

from app.models.auto_ontology import AutoOntologyItem, AutoOntologySource
from app.models.base import Base
from app.models.matching import MeaningComparison, TermDocument, TermMerge, TermPair
from app.models.ontology import (
    ConceptProvenance,
    Document,
    DocumentStatus,
    ExportedTerm,
    Ontology,
    OntologyStatus,
    OntologyVersion,
)
from app.models.user import User

__all__ = [
    "AutoOntologyItem",
    "AutoOntologySource",
    "Base",
    "ConceptProvenance",
    "Document",
    "DocumentStatus",
    "ExportedTerm",
    "MeaningComparison",
    "Ontology",
    "OntologyStatus",
    "OntologyVersion",
    "TermDocument",
    "TermMerge",
    "TermPair",
    "User",
]
