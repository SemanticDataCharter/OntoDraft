"""An import says what it read and what it left out."""

from __future__ import annotations

from rdflib import Graph

from app.services.import_service import read_ontology

PREFIXES = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix : <https://data.test/pumps#> .
"""
NS = "https://data.test/pumps#"


def read(turtle: str):
    parsed = read_ontology(Graph().parse(data=PREFIXES + turtle, format="turtle"))
    return parsed, {item.what: item.count for item in parsed.left_out}


def test_a_file_that_fits_leaves_nothing_out():
    parsed, left_out = read("""
        :Machine a owl:Class ; rdfs:label "Machine" .
        :Pump a owl:Class ; rdfs:label "Pump" ; rdfs:comment "Moves a fluid." ;
            rdfs:subClassOf :Machine, owl:Thing .
        :drives a owl:ObjectProperty ; rdfs:label "drives" ; rdfs:domain :Machine ; rdfs:range :Pump .
        :flow a owl:DatatypeProperty ; rdfs:label "flow" ; rdfs:domain :Pump ; rdfs:range xsd:decimal .
    """)
    assert left_out == {}
    assert parsed.nodes[NS + "Pump"].description == "Moves a fluid."
    assert parsed.nodes[NS + "flow"].properties["range_datatype"] == "xsd:decimal"
    assert (NS + "Pump", "SUBCLASS_OF", NS + "Machine") in parsed.edges


def test_a_vocabulary_is_read_as_untyped_terms():
    parsed, left_out = read("""
        :scheme a skos:ConceptScheme .
        :pump a skos:Concept ; skos:prefLabel "Pump" ; skos:definition "Moves a fluid." .
        :valve a skos:Concept ; skos:prefLabel "Valve" .
    """)
    assert {node.node_type for node in parsed.nodes.values()} == {"concept"}
    assert parsed.nodes[NS + "pump"].label == "Pump"
    assert parsed.nodes[NS + "pump"].definition == "Moves a fluid."
    assert left_out == {"skos:ConceptScheme terms": 1}


def test_names_and_deprecation_are_accounted_for():
    parsed, left_out = read("""
        :a a owl:Class ; rdfs:label "Pump" ; skos:prefLabel "Pump"@en .
        :b a owl:Class ; rdfs:label "Valve" ; skos:prefLabel "Tap" .
        :old a owl:Class ; rdfs:label "Old pump" ; owl:deprecated true ; rdfs:subClassOf :a .
        :c a owl:Class ; rdfs:label "C" ; owl:deprecated false .
    """)
    assert set(parsed.nodes) == {NS + "a", NS + "b", NS + "c"}
    assert parsed.deprecated[NS + "old"].label == "Old pump"
    assert left_out == {
        "Further skos:prefLabel texts, such as other languages": 1,
        "rdfs:subClassOf of deprecated terms": 1,
        "owl:deprecated": 1,
    }


def test_everything_left_out_is_named():
    parsed, left_out = read("""
        <https://data.test/pumps> a owl:Ontology ; owl:versionInfo "2" .
        :Pump a owl:Class ; rdfs:label "Pump", "Pumpe"@de ; skos:altLabel "Impeller" ;
            rdfs:subClassOf :Elsewhere, [ a owl:Restriction ; owl:onProperty :p ; owl:minCardinality 1 ] .
        :p a owl:ObjectProperty, owl:FunctionalProperty ; rdfs:label "p" .
        :pump7 a :Pump ; rdfs:label "Pump 7" .
        [] a owl:AllDifferent ; owl:distinctMembers ( :pump7 ) .
    """)
    assert parsed.nodes[NS + "Pump"].label == "Pump"
    assert parsed.nodes[NS + "Pump"].synonyms == ["Impeller"]
    assert left_out == {
        "owl:versionInfo, about the ontology itself": 1,
        "Further rdfs:label texts, such as other languages": 1,
        "rdfs:subClassOf that names something not kept from this file": 1,
        "rdfs:subClassOf with an expression, such as a restriction": 1,
        "owl:FunctionalProperty, as an extra type of a term": 1,
        "Individuals": 1,
        "owl:AllDifferent statements": 1,
    }


def test_a_property_needs_no_domain_or_range():
    parsed, left_out = read("""
        :note a owl:AnnotationProperty ; rdfs:label "note" .
        :size a owl:DatatypeProperty ; rdfs:label "size" .
    """)
    assert set(parsed.nodes) == {NS + "note", NS + "size"}
    assert left_out == {}


def test_a_union_of_domains_is_read():
    parsed, left_out = read("""
        :A a owl:Class ; rdfs:label "A" . :B a owl:Class ; rdfs:label "B" .
        :p a owl:ObjectProperty ; rdfs:label "p" ;
            rdfs:domain [ a owl:Class ; owl:unionOf ( :A :B ) ] ; rdfs:range :A .
    """)
    assert {(NS + "p", "DOMAIN", NS + "A"), (NS + "p", "DOMAIN", NS + "B")} <= set(parsed.edges)
    assert left_out == {}


def test_several_domains_are_kept_in_a_weaker_form_and_reported():
    parsed, left_out = read("""
        :A a owl:Class ; rdfs:label "A" . :B a owl:Class ; rdfs:label "B" .
        :p a owl:ObjectProperty ; rdfs:label "p" ; rdfs:domain :A, :B .
    """)
    assert len(parsed.edges) == 2
    assert left_out == {"Several rdfs:domain statements, kept as 'one of these'": 1}


def test_an_address_used_for_a_class_and_a_property_stays_one_term():
    parsed, left_out = read(""":x a owl:Class, owl:ObjectProperty ; rdfs:label "x" .""")
    assert parsed.nodes[NS + "x"].node_type == "class"
    assert left_out == {"owl:ObjectProperty, as an extra type of a term": 1}
