"""Test how sure a child's link to a family is, as FAMC.STAT says."""

import io

from gramps.gen.db.utils import make_database

from gramps_gedcom7.importer import import_gedcom


def import_body(body):
    db = make_database("sqlite")
    db.load(":memory:")
    source = io.StringIO("0 HEAD\n1 GEDC\n2 VERS 7.0\n" + body + "0 TRLR\n")
    report = import_gedcom(source, db)
    return db, report


def family_with_child(stat):
    return (
        "0 @I1@ INDI\n"
        "1 FAMC @F1@\n"
        "2 PEDI BIRTH\n"
        f"{stat}"
        "0 @F1@ FAM\n"
        "1 CHIL @I1@\n"
    )


def note_texts(db, obj):
    return [db.get_note_from_handle(h).get() for h in obj.get_note_list()]


def test_challenged_keeps_link_and_notes_it():
    db, report = import_body(
        family_with_child("2 STAT CHALLENGED\n3 PHRASE Doubtful\n")
    )
    family = db.get_family_from_gramps_id("F1")
    person = db.get_person_from_gramps_id("I1")
    [ref] = family.get_child_ref_list()
    assert ref.ref == person.handle
    assert ref.get_father_relation().xml_str() == "Birth"
    assert note_texts(db, ref) == ["FAMC STAT: CHALLENGED\nDoubtful"]
    assert person.get_parent_family_handle_list() == [family.handle]
    assert not [e for e in report if "STAT" in e.where]


def test_proven_keeps_link_and_notes_it():
    db, _ = import_body(family_with_child("2 STAT PROVEN\n"))
    [ref] = db.get_family_from_gramps_id("F1").get_child_ref_list()
    assert note_texts(db, ref) == ["FAMC STAT: PROVEN"]


def test_disproven_leaves_the_child_out():
    db, report = import_body(
        family_with_child("2 STAT DISPROVEN\n3 PHRASE DNA\n")
    )
    family = db.get_family_from_gramps_id("F1")
    person = db.get_person_from_gramps_id("I1")
    assert family.get_child_ref_list() == []
    assert person.get_parent_family_handle_list() == []
    assert note_texts(db, person) == ["FAMC STAT: DISPROVEN\nFamily: F1\nDNA"]
    assert note_texts(db, family) == ["FAMC STAT: DISPROVEN\nChild: I1\nDNA"]
    assert not [e for e in report if "STAT" in e.where]


def test_disproven_keeps_the_links_notes():
    db, _ = import_body(
        family_with_child("2 STAT DISPROVEN\n2 NOTE Claimed in a family Bible\n")
    )
    person = db.get_person_from_gramps_id("I1")
    assert "Claimed in a family Bible" in note_texts(db, person)


def test_disproven_contradicting_another_link_is_left_out():
    db, report = import_body(
        "0 @I1@ INDI\n"
        "1 FAMC @F1@\n"
        "2 STAT DISPROVEN\n"
        "1 FAMC @F1@\n"
        "2 PEDI ADOPTED\n"
        "0 @F1@ FAM\n"
        "1 CHIL @I1@\n"
    )
    family = db.get_family_from_gramps_id("F1")
    [ref] = family.get_child_ref_list()
    assert ref.get_father_relation().xml_str() == "Adopted"
    assert note_texts(db, family) == []
    assert [e.message for e in report if e.where.endswith("FAMC > STAT")] == [
        "contradicts another link to the family, so was left out"
    ]
