"""Process GEDCOM 7 event data."""

from dataclasses import dataclass

from gedcom7 import const as g7const
from gedcom7 import grammar as g7grammar
from gedcom7 import types as g7types
from gedcom7 import util as g7util
from gramps.gen.lib import (
    AttributeType,
    Event,
    EventRef,
    EventRoleType,
    EventType,
    Place,
    PlaceName,
    PlaceRef,
    PlaceType,
    Url,
    UrlType,
)
from gramps.gen.lib.primaryobj import BasicPrimaryObject

from . import util
from .citation import handle_citation
from .settings import ImportSettings

# The inverse of export.util.ROLE_ENUMS. The other roles become custom ones.
ROLE_MAP = {
    "CHIL": EventRoleType.CHILD,
    "CLERGY": EventRoleType.CLERGY,
    "FATH": EventRoleType.FATHER,
    "FRIEND": EventRoleType.FRIEND,
    "GODP": EventRoleType.GODPARENT,
    "HUSB": EventRoleType.GROOM,
    "MOTH": EventRoleType.MOTHER,
    "MULTIPLE": EventRoleType.MULTIPLE,
    "NGHBR": EventRoleType.NEIGHBOR,
    "OFFICIATOR": EventRoleType.OFFICIATOR,
    "PARENT": EventRoleType.PARENT,
    "WIFE": EventRoleType.BRIDE,
    "WITN": EventRoleType.WITNESS,
}


@dataclass
class Participant:
    """A person at an event, whose reference is added once the person is built."""

    person_handle: str
    event_ref: EventRef
    path: str


def handle_event_association(
    structure: g7types.GedcomStructure,
    event_handle: str,
    xref_handle_map: dict[str, str],
) -> tuple[Participant | None, list[BasicPrimaryObject]]:
    """Make an event's ASSO a reference from the person to the event."""
    assert structure.tag == g7const.ASSO, "Expected ASSO structure"
    if not structure.pointer or structure.pointer == g7grammar.voidptr:
        return None, []
    event_ref = EventRef()
    event_ref.ref = event_handle
    objects: list[BasicPrimaryObject] = []
    for child in structure.children:
        if child.tag == g7const.ROLE:
            assert isinstance(child.value, str), "Expected ROLE to be a string"
            phrase = g7util.get_first_child_with_tag(child, g7const.PHRASE)
            if child.value == "OTHER" and phrase and phrase.value:
                # The phrase is all that says what the role is.
                role = EventRoleType((EventRoleType.CUSTOM, phrase.value))
                phrase = None
            elif child.value in ROLE_MAP:
                role = EventRoleType(ROLE_MAP[child.value])
            else:
                role = EventRoleType((EventRoleType.CUSTOM, child.value))
            event_ref.set_role(role)
            if phrase and phrase.value:
                event_ref, note = util.add_note_to_object(phrase, event_ref)
                objects.append(note)
        elif child.tag in (g7const.PHRASE, g7const.NOTE):
            event_ref, note = util.add_note_to_object(child, event_ref)
            objects.append(note)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            event_ref.add_note(xref_handle_map[child.pointer])
    participant = Participant(
        person_handle=xref_handle_map[structure.pointer],
        event_ref=event_ref,
        path=util.structure_path(structure),
    )
    return participant, objects


# The events whose payload says what happened, kept as the description. The
# payload of the others only says that the event happened.
DESCRIBED_BY_PAYLOAD = frozenset(
    {
        g7const.EVEN, g7const.EDUC, g7const.FACT, g7const.OCCU,
        g7const.PROP, g7const.RELI, g7const.RESI, g7const.TITL,
    }
)  # fmt: skip


def _map_place_type(form_type: str) -> int:
    """Map a GEDCOM FORM type string to a Gramps PlaceType.

    Args:
        form_type: The jurisdiction type from PLAC.FORM (e.g., "City", "County", "State")

    Returns:
        A Gramps PlaceType constant.
    """
    form_type_upper = form_type.upper()

    # Direct mappings
    if form_type_upper in ("CITY", "TOWN"):
        return PlaceType.CITY
    elif form_type_upper in ("COUNTY", "PARISH"):
        return PlaceType.COUNTY
    elif form_type_upper in ("STATE", "PROVINCE"):
        return PlaceType.STATE
    elif form_type_upper == "COUNTRY":
        return PlaceType.COUNTRY
    elif form_type_upper == "LOCALITY":
        return PlaceType.LOCALITY
    elif form_type_upper == "REGION":
        return PlaceType.REGION
    elif form_type_upper == "MUNICIPALITY":
        return PlaceType.MUNICIPALITY
    elif form_type_upper == "DISTRICT":
        return PlaceType.DISTRICT
    elif form_type_upper == "DEPARTMENT":
        return PlaceType.DEPARTMENT
    elif form_type_upper == "BOROUGH":
        return PlaceType.BOROUGH
    elif form_type_upper == "VILLAGE":
        return PlaceType.VILLAGE
    elif form_type_upper == "HAMLET":
        return PlaceType.HAMLET
    elif form_type_upper == "FARM":
        return PlaceType.FARM
    elif form_type_upper == "BUILDING":
        return PlaceType.BUILDING
    elif form_type_upper == "NEIGHBORHOOD":
        return PlaceType.NEIGHBORHOOD
    elif form_type_upper == "STREET":
        return PlaceType.STREET
    elif form_type_upper == "NUMBER":
        return PlaceType.NUMBER
    else:
        return PlaceType.UNKNOWN


def handle_event(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    event_type_map: dict[str, int],
    settings: ImportSettings,
    place_cache: dict[tuple[tuple[str, ...], str | None], str],
) -> tuple[Event, list[BasicPrimaryObject]]:
    """Convert a GEDCOM event structure to a Gramps Event object.

    Args:
        structure: The GEDCOM structure containing the event data.
        xref_handle_map: A map of XREFs to Gramps handles.
        event_type_map: A mapping of GEDCOM event tags to Gramps EventType values.
        settings: Import settings.
        place_cache: Cache mapping place jurisdictions to handles for deduplication.

    Returns:
        A tuple containing the Gramps Event object and a list of additional objects created.
    """
    event = Event()
    event.set_type(event_type_map.get(structure.tag, EventType.CUSTOM))
    event.handle = util.make_handle()
    objects = []
    if structure.tag in DESCRIBED_BY_PAYLOAD and structure.text:
        event.set_description(structure.text)
    for child in structure.children:
        if child.tag == g7const.TYPE:
            if event.get_type() == EventType.CUSTOM:
                # If the event type is custom, set it to the value from the TYPE tag
                assert isinstance(
                    child.value, str
                ), "Expected TYPE value to be a string"
                # The untranslated name, so the result is the same in any locale.
                event_type = EventType()
                event_type.set_from_xml_str(child.value)
                event.set_type(event_type)
            elif not event.get_description():
                # What kind of birth, death etc. it was, which is what Gramps'
                # own GEDCOM import and export keep as the description.
                assert isinstance(child.value, str), "Expected TYPE to be a string"
                event.set_description(child.value)
        elif child.tag == g7const.RESN:
            util.set_privacy_on_object(resn_structure=child, obj=event)
        elif child.tag == g7const.PHON:
            assert isinstance(child.value, str), "Expected value to be a string"
            util.add_attribute_to_object(event, "Phone", child.value)
        elif child.tag == g7const.EMAIL:
            assert isinstance(child.value, str), "Expected value to be a string"
            util.add_attribute_to_object(event, "Email", child.value)
        elif child.tag == g7const.FAX:
            assert isinstance(child.value, str), "Expected value to be a string"
            util.add_attribute_to_object(event, "Fax", child.value)
        elif child.tag == g7const.WWW:
            assert isinstance(child.value, str), "Expected value to be a string"
            util.add_attribute_to_object(event, "Website", child.value)
        elif child.tag == g7const.ASSO:
            participant, other_objects = handle_event_association(
                child, event.handle, xref_handle_map
            )
            objects.extend(other_objects)
            if participant is not None:
                objects.append(participant)
        # TODO handle address
        elif child.tag == g7const.AGNC:
            assert isinstance(child.value, str), "Expected AGNC value to be a string"
            util.add_attribute_to_object(event, AttributeType.AGENCY, child.value)
        elif child.tag == g7const.RELI:
            assert isinstance(child.value, str), "Expected RELI value to be a string"
            util.add_attribute_to_object(event, "Religion", child.value)
        elif child.tag == g7const.CAUS:
            assert isinstance(child.value, str), "Expected CAUS value to be a string"
            util.add_attribute_to_object(event, AttributeType.CAUSE, child.value)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            event.add_note(note_handle)
        elif child.tag == g7const.NOTE:
            event, note = util.add_note_to_object(child, event)
            objects.append(note)
        elif child.tag == g7const.SOUR:
            citation, other_objects = handle_citation(
                child,
                xref_handle_map=xref_handle_map,
                settings=settings,
            )
            objects.extend(other_objects)
            event.add_citation(citation.handle)
            objects.append(citation)
        elif child.tag == g7const.PLAC:
            place_handle, other_objects = handle_place(
                child, xref_handle_map, settings, place_cache
            )
            event.set_place_handle(place_handle)
            objects.extend(
                other_objects
            )  # other_objects contains place only if it's new
        elif child.tag == g7const.DATE:
            date = util.date_structure_to_date(child)
            event.set_date_object(date)
            # Handle TIME substructure
            time_structure = g7util.get_first_child_with_tag(child, g7const.TIME)
            if time_structure and time_structure.value:
                assert isinstance(
                    time_structure.value, g7types.Time
                ), "Expected TIME value to be a Time object"
                time_obj = time_structure.value
                # Format time as HH:MM:SS[.fraction][Z]
                # Handle None values by using 0 as default
                hour = time_obj.hour if time_obj.hour is not None else 0
                minute = time_obj.minute if time_obj.minute is not None else 0
                second = time_obj.second if time_obj.second is not None else 0
                time_str = f"{hour:02d}:{minute:02d}:{second:02d}"
                if time_obj.fraction is not None:
                    time_str += f".{time_obj.fraction}"
                if time_obj.tz:
                    time_str += time_obj.tz
                util.add_attribute_to_object(event, "Time", time_str)
        elif child.tag == g7const.OBJE:
            event = util.add_media_ref_to_object(child, event, xref_handle_map)
        elif child.tag == g7const.UID:
            util.add_uid_to_object(child, event)
    return event, objects


def _get_place_form(
    structure: g7types.GedcomStructure, settings: ImportSettings
) -> list[str] | None:
    """Get the FORM list for a place structure.

    Returns PLAC.FORM if present, otherwise HEAD.PLAC.FORM from settings.
    """
    form_struct = g7util.get_first_child_with_tag(structure, g7const.FORM)
    if form_struct and form_struct.value:
        assert isinstance(form_struct.value, list), "Expected FORM value to be a list"
        return form_struct.value
    return settings.head_plac_form


def _create_hierarchy_place(
    jurisdiction_name: str,
    parent_handle: str | None,
    form_type: str | None,
    place_cache: dict[tuple[tuple[str, ...], str | None], str],
    place_objects: dict[str, Place],
) -> tuple[Place | None, str]:
    """Create or retrieve a single place in the hierarchy.

    Args:
        jurisdiction_name: Name of this jurisdiction level.
        parent_handle: Handle of parent place (None for top level).
        form_type: Type of this jurisdiction from FORM (e.g., "City", "State").
        place_cache: Cache for deduplication (maps cache_key to handle).
        place_objects: Dict mapping handles to Place objects (for newly created places only).

    Returns:
        Tuple of (Place object if newly created else None, handle of this place).

    Note:
        When a cached place is returned, the Place object is None because it was
        created by a previous event and already added to the database. Properties
        are only applied to newly created places (first-event-wins for deduplication).
    """
    cache_key = ((jurisdiction_name,), parent_handle)

    # Check if this place already exists (created by a previous event)
    if cache_key in place_cache:
        # Return None for the Place object - it's already in the database
        # from the first event that created it
        return None, place_cache[cache_key]

    # Create new place
    place = Place()
    place.handle = util.make_handle()
    place_cache[cache_key] = place.handle
    place_objects[place.handle] = place

    # Set the place name
    name = PlaceName()
    name.set_value(jurisdiction_name)
    place.set_name(name)

    # Set place type from FORM if available
    if form_type:
        place_type = _map_place_type(form_type)
        place.set_type(PlaceType(place_type))

    # Link to parent place if this is not the top level
    if parent_handle is not None:
        placeref = PlaceRef()
        placeref.set_reference_handle(parent_handle)
        place.add_placeref(placeref)

    return place, place.handle


def _external_id_url(structure: g7types.GedcomStructure) -> Url:
    """Keep a place's EXID as a link typed like the EXID attributes of other objects.

    The link is TYPE + ID where TYPE is a URL prefix, otherwise the bare ID.
    """
    assert isinstance(structure.value, str), "Expected EXID value to be a string"
    type_child = g7util.get_first_child_with_tag(structure, g7const.TYPE)
    authority = type_child.value if type_child else None
    url = Url()
    if isinstance(authority, str) and authority:
        url.set_type(UrlType((UrlType.CUSTOM, f"EXID:{authority}")))
        is_url = authority.startswith(("http://", "https://"))
        is_prefix = is_url and authority.endswith(("/", "="))
        url.set_path(authority + structure.value if is_prefix else structure.value)
    else:
        url.set_type(UrlType((UrlType.CUSTOM, "EXID")))
        url.set_path(structure.value)
    return url


def _apply_place_properties(
    place: Place,
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    objects: list[BasicPrimaryObject],
) -> None:
    """Apply additional properties to a place from GEDCOM structure.

    Handles MAP, LANG, TRAN, NOTE, SNOTE, EXID substructures.
    """
    for child in structure.children:
        if child.tag == g7const.MAP:
            lat = g7util.get_first_child_with_tag(child, g7const.LATI)
            lon = g7util.get_first_child_with_tag(child, g7const.LONG)
            if lat is not None and lon is not None:
                if not isinstance(lat.value, float) or not isinstance(lon.value, float):
                    raise ValueError("Latitude and longitude must be numbers")
                # gedcom7 parses LATI/LONG into signed degrees, but Gramps stores
                # coordinates as strings and understands the GEDCOM notation
                # (e.g. "N40.7128") natively, so keep the original payload.
                place.set_latitude(lat.text)
                place.set_longitude(lon.text)
        elif child.tag == g7const.LANG and child.value:
            place.name.set_language(child.value)
        elif child.tag == g7const.TRAN:
            assert isinstance(
                child.value, list
            ), "Expected place name value to be a list"
            assert (
                len(child.value) >= 1
            ), "Expected place name value list to be non-empty"
            alt_name = PlaceName()
            alt_name.set_value(child.value[0])
            if lang := g7util.get_first_child_with_tag(child, g7const.LANG):
                alt_name.set_language(lang.value)
            place.add_alternative_name(alt_name)
        elif (
            child.tag == g7const.SNOTE
            and child.pointer
            and child.pointer != g7grammar.voidptr
        ):
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            place.add_note(note_handle)
        elif child.tag == g7const.NOTE:
            modified_place, note = util.add_note_to_object(child, place)
            objects.append(note)
        elif child.tag == g7const.EXID:
            place.add_url(_external_id_url(child))
        elif child.tag == g7const.FORM:
            # Already processed above
            pass


def handle_place(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    settings: ImportSettings,
    place_cache: dict[tuple[tuple[str, ...], str | None], str],
) -> tuple[str, list[BasicPrimaryObject]]:
    """Convert a GEDCOM place structure to a Gramps Place object with full hierarchy.

    Args:
        structure: The GEDCOM structure containing the place data.
        xref_handle_map: A map of XREFs to Gramps handles.
        settings: Import settings.
        place_cache: Cache mapping ((jurisdiction_name,), parent_handle) to place_handle for deduplication.

    Returns:
        A tuple of the place handle (for the lowest jurisdiction level) and a list of all Place objects created.

    Note:
        Place deduplication follows a first-event-wins policy for properties:
        - When multiple events reference the same jurisdiction hierarchy, they share Place objects
        - Properties (MAP coordinates, LANG, TRAN, NOTE, EXID) are only applied to the first occurrence
        - Subsequent events reuse the cached place without modifying its properties
        - This ensures each deduplicated place has one consistent set of properties
        - Empty places (no jurisdiction list) are never deduplicated to preserve event-specific properties
    """
    # Parse jurisdiction list
    if not structure.value:
        jurisdiction_list = []
    else:
        assert isinstance(structure.value, list), "Expected place value to be a list"
        jurisdiction_list = structure.value

    # Handle empty places (no jurisdiction list)
    if not jurisdiction_list:
        # Empty places are never deduplicated because different events may have
        # place structures with different properties (coordinates, notes, etc.)
        # but no jurisdiction list - these should remain separate places
        place = Place()
        place.handle = util.make_handle()
        name = PlaceName()
        name.set_value("")
        place.set_name(name)
        place_objects_list = [place]
        _apply_place_properties(place, structure, xref_handle_map, place_objects_list)
        return place.handle, place_objects_list

    # Get FORM list for place types
    form_list = _get_place_form(structure, settings)

    # Build hierarchy from highest (last) to lowest (first) jurisdiction
    # Track place objects so we can retrieve cached places
    objects: list[BasicPrimaryObject] = []
    place_objects: dict[str, Place] = {}
    parent_handle = None

    # Process from highest level (end of list) to lowest (beginning)
    for i in range(len(jurisdiction_list) - 1, -1, -1):
        jurisdiction_name = jurisdiction_list[i]
        form_type = form_list[i] if form_list and i < len(form_list) else None

        new_place, place_handle = _create_hierarchy_place(
            jurisdiction_name, parent_handle, form_type, place_cache, place_objects
        )

        if new_place:
            objects.append(new_place)

        parent_handle = place_handle

    # Get the lowest-level place if it was newly created in this call
    # parent_handle is guaranteed to be non-None here because jurisdiction_list is non-empty
    assert parent_handle is not None
    lowest_place = place_objects.get(parent_handle)

    # Apply properties only to newly created places (first-event-wins)
    # If lowest_place is None, it means the place was cached from a previous event,
    # and we preserve that event's properties rather than overwriting them.
    # This ensures each deduplicated place has one consistent set of properties.
    if lowest_place is not None:
        _apply_place_properties(lowest_place, structure, xref_handle_map, objects)

    return parent_handle, objects


def age_to_text(structure: g7types.GedcomStructure) -> str:
    """Write an AGE and its PHRASE as one text, the phrase in parentheses."""
    phrase = g7util.get_first_child_with_tag(structure, g7const.PHRASE)
    phrase_text = phrase.value if phrase is not None and phrase.value else ""
    assert isinstance(phrase_text, str), "Expected PHRASE to be a string"
    text = structure.text or ""
    if text and phrase_text:
        return f"{text} ({phrase_text})"
    return text or phrase_text


def add_ages(
    structure: g7types.GedcomStructure, event_ref: EventRef, in_family: bool
) -> None:
    """Keep the ages an event gives as attributes of the reference to it.

    An individual's age is the AGE beneath the event; a family event gives the
    husband's and the wife's beneath HUSB and WIFE. This is where Gramps' own
    GEDCOM import keeps them.
    """
    if in_family:
        for tag, attribute_type in (
            (g7const.HUSB, AttributeType.FATHER_AGE),
            (g7const.WIFE, AttributeType.MOTHER_AGE),
        ):
            spouse = g7util.get_first_child_with_tag(structure, tag)
            if spouse is None:
                continue
            age = g7util.get_first_child_with_tag(spouse, g7const.AGE)
            if age is not None:
                text = age_to_text(age)
                util.add_attribute_to_object(event_ref, attribute_type, text)
        return
    age = g7util.get_first_child_with_tag(structure, g7const.AGE)
    if age is not None:
        util.add_attribute_to_object(event_ref, AttributeType.AGE, age_to_text(age))
