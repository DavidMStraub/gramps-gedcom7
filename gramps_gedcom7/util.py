"""Utility functions for handling GEDCOM 7 data in Gramps."""

from __future__ import annotations

import uuid

from gedcom7 import const as g7const
from gedcom7 import grammar as g7grammar
from gedcom7 import types as g7types
from gedcom7 import util as g7util
from gramps.gen.lib import (
    Date,
    Note,
    NoteType,
    MediaRef,
    Attribute,
    SrcAttribute,
    SrcAttributeType,
    AttributeType,
)

from .report import note as report_note
from .types import (
    BasicPrimaryObject,
    BasicPrimaryObjectT,
    MediaBaseT,
    NoteBaseT,
    AttributeBase,
    SrcAttributeBase,
)


# The GEDCOM 7 attributes imported as Gramps attributes. EDUC, OCCU, PROP, RELI,
# RESI and TITL are imported as events instead.
GEDCOM_ATTRIBUTE_MAP = {
    g7const.CAST: AttributeType.CASTE,
    g7const.DSCR: AttributeType.DESCRIPTION,
    g7const.IDNO: AttributeType.ID,
    g7const.NATI: AttributeType.NATIONAL,
    g7const.NCHI: AttributeType.NUM_CHILD,
    g7const.SSN: AttributeType.SSN,
    # No Gramps type of their own
    g7const.NMR: (AttributeType.CUSTOM, "Number of Marriages"),
    g7const.FACT: (AttributeType.CUSTOM, "Fact"),
}


def make_handle() -> str:
    """Generate a unique handle for a new object."""
    return uuid.uuid4().hex


def add_ids(
    obj: BasicPrimaryObjectT,
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
) -> BasicPrimaryObjectT:
    """Add a handle and Gramps ID to a new Gramps object."""
    if not structure.xref or len(structure.xref) < 3:
        raise ValueError(f"Invalid xref ID: {structure.xref}")
    if structure.xref not in xref_handle_map:
        raise ValueError(f"Xref ID {structure.xref} not found in xref_handle_map")
    obj.handle = xref_handle_map[structure.xref]
    obj.gramps_id = structure.xref[1:-1]
    return obj


GEDCOM_MONTHS = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

# Gramps numbers Hebrew months from Tishrei, with Adar I as 6 and Adar II as 7;
# in a common year both name the one Adar.
HEBREW_MONTHS = {
    name: number
    for number, name in enumerate(
        ("TSH", "CSH", "KSL", "TVT", "SHV", "ADR", "ADS",
         "NSN", "IYR", "SVN", "TMZ", "AAV", "ELL"),
        start=1,
    )
}  # fmt: skip

FRENCH_MONTHS = {
    name: number
    for number, name in enumerate(
        ("VEND", "BRUM", "FRIM", "NIVO", "PLUV", "VENT", "GERM",
         "FLOR", "PRAI", "MESS", "THER", "FRUC", "COMP"),
        start=1,
    )
}  # fmt: skip

MONTHS_BY_CALENDAR = {"HEBREW": HEBREW_MONTHS, "FRENCH_R": FRENCH_MONTHS}

# map from GEDCOM date approx qualifiers to Gramps date quality and modifier
DATE_QUALITY_MODIFIER_MAP = {
    "ABT": (Date.QUAL_NONE, Date.MOD_ABOUT),
    "CAL": (Date.QUAL_CALCULATED, Date.MOD_NONE),
    "EST": (Date.QUAL_ESTIMATED, Date.MOD_NONE),
}


def set_change_date(
    structure: g7types.GedcomStructure,
    obj: BasicPrimaryObjectT,
) -> BasicPrimaryObjectT:
    """Set the change date for a Gramps object."""
    change_structure = g7util.get_first_child_with_tag(structure, g7const.CHAN)
    if not change_structure:
        # take creation date as fallback
        change_structure = g7util.get_first_child_with_tag(structure, g7const.CREA)
    if not change_structure:
        # no date found
        return obj
    date_structure = g7util.get_first_child_with_tag(change_structure, g7const.DATE)
    if not date_structure:
        # no date found
        return obj
    assert isinstance(
        date_structure.value, g7types.DateExact
    ), "Expected date to be a DateExact object"
    time_structure = g7util.get_first_child_with_tag(date_structure, g7const.TIME)
    if time_structure:
        assert isinstance(
            time_structure.value, g7types.Time
        ), "Expected time to be a Time object"
        time = time_structure.value
    else:
        time = None
    datetime_value = g7util.date_exact_and_time_to_python_datetime(
        date=date_structure.value,
        time=time,
    )
    obj.change = int(datetime_value.timestamp())
    return obj


def structure_to_note(structure: g7types.GedcomStructure) -> Note:
    """Create a note from a GEDCOM structure of type NOTE or SNOTE.

    Args:
        structure: The GEDCOM note structure to handle.

    Returns:
        A note object.
    """
    note = Note()
    if structure.value is not None:
        assert isinstance(structure.value, str), "Expected value to be a string"
        note.set(structure.value)
    for child in structure.children:
        # set note type to HTML if MIME type is HTML
        if child.tag == g7const.MIME:
            if child.value == g7const.MIME_HTML:
                note.type = NoteType(NoteType.HTML_CODE)
        elif child.tag == g7const.TRAN:
            # iterate over translations - we just append them
            if child.value is None:
                continue
            assert isinstance(child.value, str), "Expected value to be a string"
            note.append("\n\n" + child.value)
        # TODO handle identifier
        # TODO handle source citation
    return note


def add_note_to_object(
    structure: g7types.GedcomStructure,
    obj: NoteBaseT,
) -> tuple[NoteBaseT, Note]:
    """Add a note to a Gramps object.
    
    Automatically selects the appropriate NoteType based on the object type.
    
    Args:
        structure: The GEDCOM structure containing note text.
        obj: The object to add the note to.
    
    Returns:
        Tuple of (modified object, created note).
    """
    note = structure_to_note(structure)
    
    # Select appropriate note type based on object class name
    obj_class = obj.__class__.__name__
    note_type_map = {
        'ChildRef': NoteType.CHILDREF,
        'Family': NoteType.FAMILY,
        'Person': NoteType.PERSON,
        'PersonRef': NoteType.ASSOCIATION,
        'Event': NoteType.EVENT,
        'Place': NoteType.PLACE,
        'Source': NoteType.SOURCE,
        'Citation': NoteType.CITATION,
        'Media': NoteType.MEDIA,
        'Repository': NoteType.REPO,
        'Name': NoteType.PERSONNAME,
        'EventRef': NoteType.EVENTREF,
        'Attribute': NoteType.ATTRIBUTE,
        'RepoRef': NoteType.REPOREF,
    }
    
    note_type = note_type_map.get(obj_class, NoteType.GENERAL)
    note.type = NoteType(note_type)
    note.handle = make_handle()
    # set note change date to parent change date
    set_change_date(structure=structure, obj=note)
    obj.add_note(note.handle)
    return obj, note


def get_next_gramps_id(
    xref_handle_map: dict[str, str],
    prefix: str,
) -> str:
    """Get the next available Gramps ID for a given prefix."""
    existing_ids = {handle[1:-1] for handle in xref_handle_map.values()}
    next_id = 1
    while f"{prefix}{next_id:04d}" in existing_ids:
        next_id += 1
    return f"{prefix}{next_id:04d}"


CALENDAR_MAP = {
    "GREGORIAN": Date.CAL_GREGORIAN,
    "JULIAN": Date.CAL_JULIAN,
    "HEBREW": Date.CAL_HEBREW,
    "FRENCH_R": Date.CAL_FRENCH,
}


def gedcom_date_to_numeric_year_month_day(
    date_value: g7types.Date,
) -> dict[str, int]:
    """Convert a GEDCOM date to a numeric year, month, and day."""
    year = date_value.year or 0
    if date_value.epoch == "BCE":
        year = -year
    months = MONTHS_BY_CALENDAR.get(date_value.calendar or "", GEDCOM_MONTHS)
    month = months.get(date_value.month or "", 0)
    day = date_value.day or 0
    return {"year": year, "month": month, "day": day}


def structure_path(structure: g7types.GedcomStructure) -> str:
    """Name a structure by the tags leading down to it, e.g. "@I1@ INDI > BIRT"."""
    parts = []
    node: g7types.GedcomStructure | None = structure
    while node is not None:
        parts.append(f"{node.xref} {node.tag}" if node.xref else node.tag)
        node = node.parent
    return " > ".join(reversed(parts))


class MixedCalendarsError(ValueError):
    """Raised for a date whose two ends are in different calendars."""


def _one_calendar(first: g7types.Date, second: g7types.Date) -> str:
    """Name the calendar both ends of a date are in, where it is one calendar.

    A Gramps date has one calendar for both ends, so one whose ends are in two
    cannot be imported as a date. A date naming no calendar is Gregorian.
    """
    calendars = {first.calendar or "GREGORIAN", second.calendar or "GREGORIAN"}
    if len(calendars) > 1:
        raise MixedCalendarsError("the two ends of the date are in different calendars")
    return calendars.pop()


def gedcom_date_value_to_gramps_date(
    date_value: g7types.DateValue,
) -> Date:
    """Convert a GEDCOM date value to a Gramps date.

    Raises :class:`MixedCalendarsError` if its two ends are in different calendars.
    """
    date = Date()
    if isinstance(date_value, g7types.Date):
        date.set_yr_mon_day(**gedcom_date_to_numeric_year_month_day(date_value))
        if date_value.calendar is not None and date_value.calendar in CALENDAR_MAP:
            date.set_calendar(CALENDAR_MAP[date_value.calendar])
    elif isinstance(date_value, g7types.DatePeriod):
        if date_value.from_ and date_value.to:
            date.set_modifier(Date.MOD_SPAN)
            date.set_yr_mon_day(
                **gedcom_date_to_numeric_year_month_day(date_value.from_),
                remove_stop_date=False,
            )
            date.set2_yr_mon_day(**gedcom_date_to_numeric_year_month_day(date_value.to))
            calendar = _one_calendar(date_value.from_, date_value.to)
            if calendar in CALENDAR_MAP:
                date.set_calendar(CALENDAR_MAP[calendar])
        elif date_value.from_:
            date.set_modifier(Date.MOD_FROM)
            date.set_yr_mon_day(
                **gedcom_date_to_numeric_year_month_day(date_value.from_)
            )
            if (
                date_value.from_.calendar is not None
                and date_value.from_.calendar in CALENDAR_MAP
            ):
                date.set_calendar(CALENDAR_MAP[date_value.from_.calendar])
        elif date_value.to:
            date.set_modifier(Date.MOD_TO)
            date.set_yr_mon_day(**gedcom_date_to_numeric_year_month_day(date_value.to))
            if (
                date_value.to.calendar is not None
                and date_value.to.calendar in CALENDAR_MAP
            ):
                date.set_calendar(CALENDAR_MAP[date_value.to.calendar])
    elif isinstance(date_value, g7types.DateApprox):
        date.set_yr_mon_day(**gedcom_date_to_numeric_year_month_day(date_value.date))
        if (
            date_value.date.calendar is not None
            and date_value.date.calendar in CALENDAR_MAP
        ):
            date.set_calendar(CALENDAR_MAP[date_value.date.calendar])
        if date_value.approx is not None:
            quality, modifier = DATE_QUALITY_MODIFIER_MAP.get(
                date_value.approx, (Date.QUAL_NONE, Date.MOD_NONE)
            )
            date.set_quality(quality)
            date.set_modifier(modifier)
    elif isinstance(date_value, g7types.DateRange):
        if date_value.start and date_value.end:
            date.set_modifier(Date.MOD_RANGE)
            date.set_yr_mon_day(
                **gedcom_date_to_numeric_year_month_day(date_value.start),
                remove_stop_date=False,
            )
            date.set2_yr_mon_day(
                **gedcom_date_to_numeric_year_month_day(date_value.end)
            )
            calendar = _one_calendar(date_value.start, date_value.end)
            if calendar in CALENDAR_MAP:
                date.set_calendar(CALENDAR_MAP[calendar])
        elif date_value.start:
            date.set_modifier(Date.MOD_AFTER)
            date.set_yr_mon_day(
                **gedcom_date_to_numeric_year_month_day(date_value.start)
            )
            if (
                date_value.start.calendar is not None
                and date_value.start.calendar in CALENDAR_MAP
            ):
                date.set_calendar(CALENDAR_MAP[date_value.start.calendar])
        elif date_value.end:
            date.set_modifier(Date.MOD_BEFORE)
            date.set_yr_mon_day(**gedcom_date_to_numeric_year_month_day(date_value.end))
            if (
                date_value.end.calendar is not None
                and date_value.end.calendar in CALENDAR_MAP
            ):
                date.set_calendar(CALENDAR_MAP[date_value.end.calendar])
    # The sort value was computed before the calendar was set.
    date.recalc_sort_value()
    return date


def set_privacy_on_object(
    resn_structure: g7types.GedcomStructure, obj: BasicPrimaryObject
) -> None:
    """Set the privacy on a Gramps object based on a RESN structure."""
    assert resn_structure.tag == g7const.RESN, "Not a RESN structure"
    value = resn_structure.value
    if value is None or value == "":
        obj.set_privacy(False)
        return
    assert isinstance(value, list), "Expected RESN value to be a list"
    if "CONFIDENTIAL" in value or "PRIVACY" in value:
        obj.set_privacy(True)
    else:
        obj.set_privacy(False)


def add_media_ref_to_object(
    multimedia_link_structure: g7types.GedcomStructure,
    obj: MediaBaseT,
    xref_handle_map: dict[str, str],
) -> MediaBaseT:
    """Add a media reference to a Gramps object."""
    pointer = multimedia_link_structure.pointer
    if not pointer or pointer == g7grammar.voidptr:
        # no media reference, return the object as is
        return obj
    media_ref = MediaRef()
    media_handle = xref_handle_map.get(pointer)
    if not media_handle:
        raise ValueError(f"Multimedia object {pointer} not found")
    media_ref.ref = media_handle
    
    # Handle TITL substructure - title that overrides the media object's title
    title_structure = g7util.get_first_child_with_tag(multimedia_link_structure, g7const.TITL)
    if title_structure and title_structure.value:
        assert isinstance(title_structure.value, str), "Expected TITL value to be a string"
        add_attribute_to_object(media_ref, "OBJE:TITL", title_structure.value)
    
    # TODO implement CROP
    # one complication is that GEDCOM uses pixels, Gramps uses fractions.
    # Consequently, image dimensions need to be known to convert.
    
    obj.add_media_reference(media_ref)
    return obj


def add_attribute_to_object(
    obj: AttributeBase | SrcAttributeBase,
    attr_type: str | int | tuple[int, str] | AttributeType | SrcAttributeType,
    value: str,
) -> Attribute | SrcAttribute:
    """Add an attribute to a Gramps object, and return it.
    
    Args:
        obj: The object to add the attribute to (must support add_attribute).
        attr_type: The attribute type (string, int enum value, tuple for custom types, or Type object).
            A string is read as the untranslated name, so the result is the same in any locale.
        value: The attribute value.
    """
    if isinstance(obj, SrcAttributeBase):
        attr = SrcAttribute()
        if isinstance(attr_type, str):
            attr_type_obj = SrcAttributeType()
            attr_type_obj.set_from_xml_str(attr_type)
            attr.set_type(attr_type_obj)
        elif isinstance(attr_type, int):
            attr.set_type(SrcAttributeType(attr_type))
        elif isinstance(attr_type, tuple):
            attr.set_type(attr_type)
        else:
            attr.set_type(attr_type)
    elif isinstance(obj, AttributeBase):
        attr = Attribute()
        if isinstance(attr_type, str):
            attr_type_obj = AttributeType()
            attr_type_obj.set_from_xml_str(attr_type)
            attr.set_type(attr_type_obj)
        elif isinstance(attr_type, int):
            attr.set_type(AttributeType(attr_type))
        elif isinstance(attr_type, tuple):
            attr.set_type(attr_type)
        else:
            attr.set_type(attr_type)
    else:
        raise TypeError(
            f"Object must be an AttributeBase or SrcAttributeBase, got {type(obj)}"
        )
    
    attr.set_value(value)
    obj.add_attribute(attr)
    return attr


def handle_attribute_structure(
    structure: g7types.GedcomStructure,
    obj: AttributeBase,
) -> Attribute | SrcAttribute:
    """Handle a GEDCOM 7 attribute structure, add it to a Gramps object and return it.
    
    Args:
        structure: The GEDCOM attribute structure (CAST, DSCR, EDUC, etc.)
        obj: The Gramps object to add the attribute to.
    """
    if structure.tag not in GEDCOM_ATTRIBUTE_MAP:
        # Unknown attribute, add as custom
        return add_attribute_to_object(
            obj, (AttributeType.CUSTOM, structure.tag), str(structure.value or "")
        )
    
    attr_type = GEDCOM_ATTRIBUTE_MAP[structure.tag]
    value = structure.value or ""
    
    type_structure = g7util.get_first_child_with_tag(structure, g7const.TYPE)
    if type_structure and type_structure.value:
        if structure.tag == g7const.FACT:
            name = str(type_structure.value)
            # Quote a literal IDNO prefix, and the quoting prefix itself.
            if name.startswith(("IDNO:", "FACT:")):
                name = f"FACT:{name}"
            attr_type = (AttributeType.CUSTOM, name)
        elif structure.tag == g7const.IDNO:
            # Keep the tag as for EXID and REFN, so a FACT with the same
            # TYPE stays a separate kind of attribute.
            attr_type = (AttributeType.CUSTOM, f"IDNO:{type_structure.value}")

    return add_attribute_to_object(obj, attr_type, str(value))


def add_uid_to_object(
    structure: g7types.GedcomStructure,
    obj: AttributeBase | SrcAttributeBase,
) -> None:
    """Add a unique ID to a Gramps object."""
    assert structure.tag == g7const.UID, "Not a UID structure"
    assert isinstance(structure.value, str), "Expected UID value to be a string"
    add_attribute_to_object(obj, "UID", structure.value)


def handle_external_id(
    structure: g7types.GedcomStructure,
    obj: AttributeBase | SrcAttributeBase,
) -> None:
    """Add an external ID (EXID or REFN) to a Gramps object.

    Args:
        structure: The GEDCOM structure containing EXID or REFN tag.
        obj: The Gramps object to add the attribute to.
    """
    assert structure.tag in (g7const.EXID, g7const.REFN), (
        f"Expected EXID or REFN tag, got {structure.tag}"
    )
    assert isinstance(
        structure.value, str
    ), f"Expected {structure.tag} value to be a string"

    # Determine the base type from tag
    base_type = "EXID" if structure.tag == g7const.EXID else "REFN"

    # Check for TYPE substructure
    type_child = next(
        (c for c in structure.children if c.tag == g7const.TYPE), None
    )

    # Build the attribute type string
    if type_child and type_child.value:
        # Include TYPE value in the type string
        type_string = f"{base_type}:{type_child.value}"
    else:
        # Just use the base type
        type_string = base_type

    # Create and add the attribute with clean value (no prefixes)
    add_attribute_to_object(obj, type_string, structure.value)


def date_structure_to_date(structure: g7types.GedcomStructure) -> Date:
    """Read a DATE and its PHRASE as a Gramps date.

    A date mixing calendars is kept as text, and reported.
    """
    # An empty payload is a date value too, and is read as no date.
    assert structure.value is None or isinstance(
        structure.value,
        (
            g7types.Date,
            g7types.DatePeriod,
            g7types.DateApprox,
            g7types.DateRange,
        ),
    ), "Expected value to be a date-related object"
    try:
        date = (
            Date()
            if structure.value is None
            else gedcom_date_value_to_gramps_date(structure.value)
        )
    except MixedCalendarsError as error:
        date = Date()
        date.set_modifier(Date.MOD_TEXTONLY)
        date.set_text_value(structure.text)
        report_note(
            structure_path(structure),
            f"{structure.text} imported as text, {error}",
        )
    # Handle PHRASE substructure
    phrase_structure = g7util.get_first_child_with_tag(structure, g7const.PHRASE)
    if phrase_structure and phrase_structure.value:
        assert isinstance(
            phrase_structure.value, str
        ), "Expected PHRASE value to be a string"
        if structure.value is None:
            # The phrase is all there is of the date.
            date.set_as_text(phrase_structure.value)
        elif date.get_modifier() == Date.MOD_TEXTONLY:
            # The text is all that is left of the date, so it is kept.
            date.set_text_value(f"{structure.text} ({phrase_structure.value})")
        else:
            date.set_text_value(phrase_structure.value)
    return date
