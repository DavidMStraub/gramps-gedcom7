"""Write Gramps citations as GEDCOM source citations."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from gedcom7 import const as g7const
from gedcom7 import grammar as g7grammar
from gedcom7 import types as g7types
from gramps.gen.lib import Citation, NoteType

from ..report import GrampsObject
from . import util
from .note import add_notes
from .util import add

if TYPE_CHECKING:
    from .exporter import ExportContext

# The inverse of the map the import reads a quality with, so that a file read
# and written back says what it said. Gramps has one degree more than the
# specification, and its highest shares the highest of these.
CONFIDENCE_ENUMS = {
    Citation.CONF_VERY_LOW: "0",
    Citation.CONF_LOW: "1",
    Citation.CONF_NORMAL: "2",
    Citation.CONF_HIGH: "3",
    Citation.CONF_VERY_HIGH: "3",
}

# Attributes the import parks on a citation, written back where they came from.
EVENT_ATTRIBUTE = "EVEN"
EVENT_ROLE_ATTRIBUTE = "EVEN:ROLE"
EVENT_PHRASE_ATTRIBUTE = "EVEN:PHRASE"
EVENT_ROLE_PHRASE_ATTRIBUTE = "EVEN:ROLE:PHRASE"


def _attribute(citation: Citation, name: str) -> str | None:
    """Get the value of a citation attribute the import may have left."""
    for attribute in citation.get_attribute_list():
        attribute_type = attribute.get_type()
        if attribute_type.xml_str() == name:
            return attribute.get_value()
    return None


def _is_enumeration(
    name: str, value: str | None, citation: Citation, context: ExportContext
) -> bool:
    """Say whether an attribute value can be written as an enumeration value.

    Gramps keeps whatever another program wrote, such as "Record", where
    GEDCOM takes a tag or a number. What cannot be written is reported, and
    an attribute that is not there is not an enumeration value to report.
    """
    if not value:
        return False
    if re.fullmatch(g7grammar.enum, value):
        return True
    owner = GrampsObject.of(citation)
    context.report.add(
        str(owner),
        f"attribute {name} not written, {value!r} not being an enumeration value",
        owner,
    )
    return False


def add_citation(
    parent: g7types.GedcomStructure, citation: Citation, context: ExportContext
) -> g7types.GedcomStructure | None:
    """Write one citation under the structure that cites it.

    A citation is written where it is cited rather than as a record of its own,
    which is where the specification puts it. A Gramps citation cited from
    several places is therefore written several times.
    """
    if not util.allows(parent, g7const.SOUR):
        return None
    structure = add(
        parent, g7const.SOUR, pointer=context.pointer("source", citation.source_handle)
    )
    with context.writing(citation, structure):
        _add_citation_details(structure, citation, context)
    return structure


def _add_citation_details(
    structure: g7types.GedcomStructure, citation: Citation, context: ExportContext
) -> None:
    """Write what a citation says beneath the pointer to its source."""
    if citation.get_page():
        add(structure, g7const.PAGE, citation.get_page())

    event_type = _attribute(citation, EVENT_ATTRIBUTE)
    role = _attribute(citation, EVENT_ROLE_ATTRIBUTE)
    valid_type = _is_enumeration(EVENT_ATTRIBUTE, event_type, citation, context)
    valid_role = _is_enumeration(EVENT_ROLE_ATTRIBUTE, role, citation, context)
    if valid_type:
        event = add(structure, g7const.EVEN, event_type)
        _add_phrase(event, _attribute(citation, EVENT_PHRASE_ATTRIBUTE))
        if valid_role:
            role_structure = add(event, g7const.ROLE, role)
            _add_phrase(
                role_structure, _attribute(citation, EVENT_ROLE_PHRASE_ATTRIBUTE)
            )

    data = add(structure, g7const.DATA)
    util.add_date(data, citation.get_date_object())
    for text in _source_texts(citation, context):
        add(data, g7const.TEXT).text = text
    if not data.children:
        structure.children.remove(data)

    quality = CONFIDENCE_ENUMS.get(citation.get_confidence_level())
    if quality is not None:
        add(structure, g7const.QUAY, quality)

    # Imported here, the media writer itself citing sources.
    from .multimedia import add_media_refs

    add_notes(structure, citation, context)
    add_media_refs(structure, citation, context)


def _add_phrase(parent: g7types.GedcomStructure, phrase: str | None) -> None:
    if phrase:
        add(parent, g7const.PHRASE, phrase)


def _source_texts(citation: Citation, context: ExportContext) -> list[str]:
    """Take the text the citation quotes, which the import keeps as source text notes.

    A note shared with something else keeps its own record instead.
    """
    texts = []
    for handle in citation.get_note_list():
        note = context.load("note", handle)
        if note is None or int(note.get_type()) != NoteType.SOURCE_TEXT:
            continue
        if context.note_backlinks.get(handle, 0) <= 1:
            texts.append(note.get())
            context.written_notes.add(handle)
    return texts


def add_citations(
    parent: g7types.GedcomStructure, obj: object, context: ExportContext
) -> None:
    """Write every citation an object cites."""
    for handle in obj.get_citation_list():  # type: ignore[attr-defined]
        citation = context.load("citation", handle)
        if citation is not None:
            add_citation(parent, citation, context)
