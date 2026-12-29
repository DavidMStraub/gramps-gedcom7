"""Handle GEDCOM individual records and import them into the Gramps database."""

from dataclasses import dataclass
from typing import List

from gedcom7 import const as g7const
from gedcom7 import grammar as g7grammar
from gedcom7 import types as g7types
from gedcom7 import util as g7util
from gramps.gen.lib import (
    ChildRefType,
    EventRef,
    EventType,
    Name,
    NameType,
    Person,
    PersonRef,
    Surname,
)
from gramps.gen.lib.primaryobj import BasicPrimaryObject

from . import util
from .attribute import handle_attribute, is_event
from .event import add_ages, handle_event
from .citation import handle_citation
from .settings import ImportSettings

GENDER_MAP = {
    "M": Person.MALE,
    "F": Person.FEMALE,
    "U": Person.UNKNOWN,
    "X": Person.OTHER,
}

# The values of g7:enumset-NAME-TYPE that Gramps has a name type for. The rest --
# IMMIGRANT, MAIDEN, PROFESSIONAL and OTHER -- become custom types named by the
# value, or by the phrase beside it where there is one.
NAME_TYPE_MAP = {
    "AKA": NameType(NameType.AKA),
    "BIRTH": NameType(NameType.BIRTH),
    "MARRIED": NameType(NameType.MARRIED),
    "OTHER": NameType(NameType.CUSTOM),
}

# The values of g7:enumset-PEDI that Gramps has a child relation for. The rest
# become custom relations named by the value, or by the phrase beside OTHER.
PEDIGREE_MAP = {
    "ADOPTED": ChildRefType.ADOPTED,
    "BIRTH": ChildRefType.BIRTH,
    "FOSTER": ChildRefType.FOSTER,
}

EVENT_TYPE_MAP = {
    g7const.ADOP: EventType.ADOPT,
    g7const.BAPM: EventType.BAPTISM,
    g7const.BARM: EventType.BAR_MITZVAH,
    g7const.BASM: EventType.BAS_MITZVAH,
    g7const.BIRT: EventType.BIRTH,
    g7const.BLES: EventType.BLESS,
    g7const.BURI: EventType.BURIAL,
    g7const.CENS: EventType.CENSUS,
    g7const.CHR: EventType.CHRISTEN,
    g7const.CHRA: EventType.ADULT_CHRISTEN,
    g7const.CONF: EventType.CONFIRMATION,
    g7const.CREM: EventType.CREMATION,
    g7const.DEAT: EventType.DEATH,
    g7const.EMIG: EventType.EMIGRATION,
    g7const.FCOM: EventType.FIRST_COMMUN,
    g7const.GRAD: EventType.GRADUATION,
    g7const.IMMI: EventType.IMMIGRATION,
    g7const.NATU: EventType.NATURALIZATION,
    g7const.ORDN: EventType.ORDINATION,
    g7const.PROB: EventType.PROBATE,
    g7const.RETI: EventType.RETIREMENT,
    g7const.WILL: EventType.WILL,
    g7const.EVEN: EventType.CUSTOM,
    # Attributes, read as events so as to keep their dates, places and sources
    g7const.EDUC: EventType.EDUCATION,
    g7const.OCCU: EventType.OCCUPATION,
    g7const.PROP: EventType.PROPERTY,
    g7const.RELI: EventType.RELIGION,
    g7const.RESI: EventType.RESIDENCE,
    g7const.TITL: EventType.NOB_TITLE,
    # Only a FACT with event details, its TYPE naming the event
    g7const.FACT: (EventType.CUSTOM, "Fact"),
}


def handle_individual(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    settings: ImportSettings,
    place_cache: dict[tuple[tuple[str, ...], str | None], str],
) -> List[BasicPrimaryObject]:
    """Handle an individual record and convert it to Gramps objects.

    Args:
        structure: The GEDCOM note structure to handle.
        xref_handle_map: A map of XREFs to Gramps handles.
        place_cache: Cache mapping place jurisdictions to handles for deduplication.

    Returns:
        A list of Gramps objects created from the GEDCOM structure.
    """
    person = util.add_ids(Person(), structure=structure, xref_handle_map=xref_handle_map)
    objects = []
    for child in structure.children:
        if child.tag == g7const.RESN:
            util.set_privacy_on_object(resn_structure=child, obj=person)
        elif child.tag == g7const.SEX:
            assert isinstance(child.value, str), "Expected SEX to be a string"
            if child.value in GENDER_MAP:
                gender = GENDER_MAP[child.value]
                person.set_gender(gender)
            else:
                # GEDCOM 7.0 allows extension enumeration values (extTag)
                # Map unknown values to UNKNOWN
                person.set_gender(Person.UNKNOWN)
        elif child.tag == g7const.NAME:
            name, other_objects = handle_name(
                child, xref_handle_map=xref_handle_map, settings=settings
            )
            objects.extend(other_objects)
            if person.primary_name.is_empty():
                person.set_primary_name(name)
            else:
                person.add_alternate_name(name)
        elif child.tag in (
            g7const.CAST,
            g7const.DSCR,
            g7const.IDNO,
            g7const.NATI,
            g7const.NCHI,
            g7const.NMR,
            g7const.SSN,
            g7const.FACT,
        ) and not is_event(child):
            # Individual attributes, the others being read as events
            objects.extend(
                handle_attribute(child, person, xref_handle_map, settings)
            )
        # TODO handle SUBM
        # TODO handle ANCI
        # TODO handle DESI
        elif child.tag == g7const.ASSO:
            person_ref, asso_objects = handle_association_structure(
                child, xref_handle_map, settings
            )
            if person_ref:
                person.add_person_ref(person_ref)
                objects.extend(asso_objects)
        elif child.tag == g7const.ALIA:
            person_ref, alias_objects = handle_alias_structure(child, xref_handle_map)
            if person_ref:
                person.add_person_ref(person_ref)
                objects.extend(alias_objects)
        elif child.tag == g7const.EXID:
            util.handle_external_id(child, person)
        elif child.tag == g7const.REFN:
            util.handle_external_id(child, person)
        elif child.tag == g7const.UID:
            util.add_uid_to_object(child, person)
        elif (
            child.tag == g7const.FAMC
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            family_handle = xref_handle_map.get(child.pointer)
            if not family_handle:
                raise ValueError(f"Family {child.pointer} not found")
            status = g7util.get_first_child_with_tag(child, g7const.STAT)
            if status is not None:
                objects.append(handle_link_status(status, family_handle, person))
            if status is not None and status.value == "DISPROVEN":
                objects.extend(_add_link_notes(child, person, xref_handle_map))
                continue
            person.add_parent_family_handle(family_handle)
            pedigree = g7util.get_first_child_with_tag(child, g7const.PEDI)
            if pedigree is not None:
                objects.append(
                    Pedigree(
                        family_handle=family_handle,
                        person_handle=person.handle,
                        relation=pedigree_to_relation(pedigree),
                        path=util.structure_path(pedigree),
                    )
                )
            objects.extend(_add_link_notes(child, person, xref_handle_map))
        elif (
            child.tag == g7const.FAMS
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            family_handle = xref_handle_map.get(child.pointer)
            if not family_handle:
                raise ValueError(f"Family {child.pointer} not found")
            person.add_family_handle(family_handle)
            objects.extend(_add_link_notes(child, person, xref_handle_map))
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            person.add_note(note_handle)
        elif child.tag == g7const.NOTE:
            person, note = util.add_note_to_object(child, person)
            objects.append(note)
        elif child.tag == g7const.OBJE:
            person = util.add_media_ref_to_object(child, person, xref_handle_map)
        elif child.tag in EVENT_TYPE_MAP:
            event, other_objects = handle_event(
                child,
                xref_handle_map=xref_handle_map,
                event_type_map=EVENT_TYPE_MAP,
                settings=settings,
                place_cache=place_cache,
            )
            objects.extend(other_objects)
            event_ref = EventRef()
            event_ref.ref = event.handle
            add_ages(child, event_ref, in_family=False)
            # GEDCOM lists the preferred event first. Gramps' setters also
            # append the reference, so add only the alternatives separately.
            if child.tag == g7const.BIRT and person.get_birth_ref() is None:
                person.set_birth_ref(event_ref)
            elif child.tag == g7const.DEAT and person.get_death_ref() is None:
                person.set_death_ref(event_ref)
            else:
                person.add_event_ref(event_ref)
            objects.append(event)
            if child.tag == g7const.ADOP:
                adoption = handle_adoptive_family(
                    child, person.handle, xref_handle_map
                )
                if adoption is not None:
                    objects.append(adoption)
        elif child.tag == g7const.SOUR:
            citation, other_objects = handle_citation(
                child,
                xref_handle_map=xref_handle_map,
                settings=settings,
            )
            objects.extend(other_objects)
            person.add_citation(citation.handle)
            objects.append(citation)
    util.set_change_date(structure=structure, obj=person)
    objects.append(person)
    return objects


@dataclass
class Pedigree:
    """How a person is the child of a family, set once the family is built."""

    family_handle: str
    person_handle: str
    relation: ChildRefType
    path: str


@dataclass
class LinkStatus:
    """How sure a person's link to a family is, noted once the family is built.

    A disproven link is not made: the claim stays as notes instead.
    """

    family_handle: str
    person_handle: str
    # CHALLENGED, DISPROVEN or PROVEN
    value: str
    phrase: str | None
    path: str


def handle_link_status(
    structure: g7types.GedcomStructure, family_handle: str, person: Person
) -> LinkStatus:
    """Read a FAMC's STAT and its phrase."""
    assert isinstance(structure.value, str), "Expected STAT to be a string"
    phrase = g7util.get_first_child_with_tag(structure, g7const.PHRASE)
    return LinkStatus(
        family_handle=family_handle,
        person_handle=person.handle,
        value=structure.value,
        phrase=phrase.value if phrase is not None and isinstance(phrase.value, str) else None,
        path=util.structure_path(structure),
    )


@dataclass
class Adoption:
    """Which parents of a family adopted a person, set once the family is built."""

    family_handle: str
    person_handle: str
    # HUSB, WIFE or BOTH
    adopted_by: str
    path: str


def pedigree_to_relation(structure: g7types.GedcomStructure) -> ChildRefType:
    """Map a PEDI to a child relation, the ones Gramps lacks becoming custom."""
    assert isinstance(structure.value, str), "Expected PEDI to be a string"
    if structure.value in PEDIGREE_MAP:
        return ChildRefType(PEDIGREE_MAP[structure.value])
    phrase = g7util.get_first_child_with_tag(structure, g7const.PHRASE)
    if structure.value == "OTHER" and phrase and phrase.value:
        return ChildRefType((ChildRefType.CUSTOM, phrase.value))
    return ChildRefType((ChildRefType.CUSTOM, structure.value))


def handle_adoptive_family(
    structure: g7types.GedcomStructure,
    person_handle: str,
    xref_handle_map: dict[str, str],
) -> Adoption | None:
    """Read the family an ADOP event names, and which of its parents adopted."""
    famc = g7util.get_first_child_with_tag(structure, g7const.FAMC)
    if famc is None or not famc.pointer or famc.pointer == g7grammar.voidptr:
        return None
    adopted_by = g7util.get_first_child_with_tag(famc, g7const.ADOP)
    value = adopted_by.value if adopted_by is not None else "BOTH"
    assert isinstance(value, str), "Expected ADOP to be a string"
    return Adoption(
        family_handle=xref_handle_map[famc.pointer],
        person_handle=person_handle,
        adopted_by=value,
        path=util.structure_path(famc),
    )


def _add_link_notes(
    structure: g7types.GedcomStructure,
    person: Person,
    xref_handle_map: dict[str, str],
) -> list[BasicPrimaryObject]:
    """Keep the notes on a FAMC or FAMS as the person's, as Gramps' own GEDCOM
    import does, the link to a family having no notes of its own in Gramps."""
    objects: list[BasicPrimaryObject] = []
    for child in structure.children:
        if child.tag == g7const.NOTE:
            _, note = util.add_note_to_object(child, person)
            objects.append(note)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            person.add_note(xref_handle_map[child.pointer])
    return objects


def handle_association_structure(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    settings: ImportSettings,
) -> tuple[PersonRef | None, list[BasicPrimaryObject]]:
    """Handle ASSO (association) structure and create PersonRef.

    Args:
        structure: The GEDCOM ASSO structure.
        xref_handle_map: Map of GEDCOM XREFs to Gramps handles.
        settings: Import settings.

    Returns:
        A tuple containing the PersonRef (or None if void pointer) and
        a list of additional objects (notes, citations) to add to database.
    """
    assert structure.tag == g7const.ASSO, "Expected ASSO structure"

    # Skip void pointers
    if not structure.pointer or structure.pointer == g7grammar.voidptr:
        return None, []
    
    assoc_handle = xref_handle_map.get(structure.pointer)
    if not assoc_handle:
        return None, []
    
    person_ref = PersonRef()
    person_ref.set_reference_handle(assoc_handle)
    objects = []
    
    # Process ASSO substructures
    for child in structure.children:
        if child.tag == g7const.ROLE:
            # Store ROLE as the relation type
            assert isinstance(child.value, str), "Expected ROLE to be a string"
            role_value = child.value
            
            # Check for ROLE PHRASE substructure - use it if present as it's more descriptive
            phrase_structure = None
            for role_child in child.children:
                if role_child.tag == g7const.PHRASE:
                    phrase_structure = role_child
                    break
            
            if phrase_structure and phrase_structure.value:
                # Use PHRASE as relation (e.g., "Teacher" instead of "OTHER")
                assert isinstance(phrase_structure.value, str), "Expected PHRASE to be a string"
                person_ref.set_relation(phrase_structure.value)
            else:
                # Use enumerated ROLE value
                person_ref.set_relation(role_value)
        elif child.tag == g7const.PHRASE:
            # ASSO PHRASE - add as note to PersonRef
            person_ref, note = util.add_note_to_object(child, person_ref)
            objects.append(note)
        elif child.tag == g7const.NOTE:
            person_ref, note = util.add_note_to_object(child, person_ref)
            objects.append(note)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            person_ref.add_note(note_handle)
        elif child.tag == g7const.SOUR:
            citation, citation_objects = handle_citation(
                child,
                xref_handle_map=xref_handle_map,
                settings=settings,
            )
            objects.extend(citation_objects)
            person_ref.add_citation(citation.handle)
            objects.append(citation)
    
    return person_ref, objects


def handle_alias_structure(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
) -> tuple[PersonRef | None, list[BasicPrimaryObject]]:
    """Handle ALIA (alias) structure and create PersonRef.

    Args:
        structure: The GEDCOM ALIA structure.
        xref_handle_map: Map of GEDCOM XREFs to Gramps handles.

    Returns:
        A tuple containing the PersonRef (or None if void pointer) and
        a list of additional objects (notes) to add to database.
    """
    assert structure.tag == g7const.ALIA, "Expected ALIA structure"

    # Skip void pointers
    if not structure.pointer or structure.pointer == g7grammar.voidptr:
        return None, []
    
    alias_handle = xref_handle_map.get(structure.pointer)
    if not alias_handle:
        return None, []
    
    person_ref = PersonRef()
    person_ref.set_reference_handle(alias_handle)
    person_ref.set_relation("ALIA")
    objects = []
    
    # Handle ALIA PHRASE substructure
    for child in structure.children:
        if child.tag == g7const.PHRASE:
            person_ref, note = util.add_note_to_object(child, person_ref)
            objects.append(note)
    
    return person_ref, objects


def handle_name(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    settings: ImportSettings,
) -> tuple[Name, list[BasicPrimaryObject]]:
    """Convert a GEDCOM structure to a Gramps Name object.

    Args:
        structure: The GEDCOM structure containing the name data.

    Returns:
        A tuple containing the Gramps Name object and a list of additional objects created.
    """
    name = Name()
    surname = Surname()
    objects = []
    personal_name = structure.value
    assert isinstance(
        personal_name, g7types.PersonalName
    ), "Expected structure value to be a PersonalName"
    for child in structure.children:
        if child.tag == g7const.TYPE:
            assert isinstance(child.value, str), "Expected TYPE value to be a string"
            gramps_name_type_value = NAME_TYPE_MAP.get(child.value, NameType.CUSTOM)
            gramps_name_type = NameType(gramps_name_type_value)
            if gramps_name_type_value == NameType.CUSTOM:
                # OTHER says only that the value is not one the specification
                # lists; the phrase beside it says what the name is.
                phrase_structure = g7util.get_first_child_with_tag(
                    child, g7const.PHRASE
                )
                if phrase_structure and phrase_structure.value:
                    assert isinstance(
                        phrase_structure.value, str
                    ), "Expected PHRASE value to be a string"
                    gramps_name_type.string = phrase_structure.value
                else:
                    gramps_name_type.string = child.value
            name.set_type(gramps_name_type)
        elif child.tag == g7const.NPFX:
            assert isinstance(child.value, str), "Expected NPFX value to be a string"
            name.set_title(child.value)
        elif child.tag == g7const.GIVN:
            assert isinstance(child.value, str), "Expected GIVN value to be a string"
            name.set_first_name(child.value)
        elif child.tag == g7const.NICK:
            assert isinstance(child.value, str), "Expected NICK value to be a string"
            name.set_nick_name(child.value)
        elif child.tag == g7const.SPFX:
            assert isinstance(child.value, str), "Expected SPFX value to be a string"
            surname.set_prefix(child.value)
        elif child.tag == g7const.SURN:
            assert isinstance(child.value, str), "Expected SURN value to be a string"
            surname.set_surname(child.value)
        elif child.tag == g7const.NSFX:
            assert isinstance(child.value, str), "Expected NSFX value to be a string"
            name.set_suffix(child.value)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            name.add_note(note_handle)
        elif child.tag == g7const.NOTE:
            name, note = util.add_note_to_object(child, name)
            objects.append(note)
        elif child.tag == g7const.SOUR:
            citation, citation_objects = handle_citation(
                child,
                xref_handle_map=xref_handle_map,
                settings=settings,
            )
            objects.extend(citation_objects)
            name.add_citation(citation.handle)
            objects.append(citation)
    # if name parts are not given, use the personal name parts
    if not name.first_name and personal_name.given:
        name.set_first_name(personal_name.given)
    if not surname.surname and personal_name.surname:
        surname.set_surname(personal_name.surname)
    if not name.suffix and personal_name.suffix:
        name.set_suffix(personal_name.suffix)
    if not surname.is_empty():
        name.add_surname(surname)
    # last resort - only single string, no surname markers - take as first name only
    if name.is_empty():
        name.set_first_name(personal_name.fullname)
    return name, objects
