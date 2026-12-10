"""Handle GEDCOM source citation records."""

from typing import List
from gedcom7 import const as g7const
from gedcom7 import grammar as g7grammar
from gedcom7 import types as g7types
from gedcom7 import util as g7util
from gramps.gen.lib import Citation, Note, NoteType, SrcAttribute
from gramps.gen.lib.primaryobj import BasicPrimaryObject
from . import util
from .settings import ImportSettings


CONFIDENCE_MAP = {
    "0": Citation.CONF_VERY_LOW,
    "1": Citation.CONF_LOW,
    "2": Citation.CONF_NORMAL,
    "3": Citation.CONF_HIGH,
}


def handle_citation(
    structure: g7types.GedcomStructure,
    xref_handle_map: dict[str, str],
    settings: ImportSettings,
) -> tuple[Citation, List[BasicPrimaryObject]]:
    """Handle a source citation record and convert it to Gramps objects.

    Args:
        structure: The GEDCOM citation structure to handle.
        xref_handle_map: A map of XREFs to Gramps handles.

    Returns:
        A list of Gramps objects created from the GEDCOM structure.
    """
    citation = Citation()
    citation.handle = util.make_handle()
    if structure.pointer != g7grammar.voidptr and structure.pointer in xref_handle_map:
        citation.source_handle = xref_handle_map.get(structure.pointer)
    objects = []
    for child in structure.children:
        if child.tag == g7const.PAGE:
            if child.value is not None:
                assert isinstance(child.value, str), "Expected value to be a string"
                citation.set_page(child.value)
        elif child.tag == g7const.QUAY:
            if child.value is not None:
                assert isinstance(child.value, str), "Expected value to be a string"
                citation.set_confidence_level(
                    CONFIDENCE_MAP.get(child.value, Citation.CONF_NORMAL)
                )
        elif child.tag == g7const.SNOTE and child.pointer != g7const.VOIDPTR:
            if not child.pointer:
                raise ValueError("Shared note reference without pointer")
            try:
                note_handle = xref_handle_map[child.pointer]
            except KeyError:
                raise ValueError(f"Shared note {child.pointer} not found")
            citation.add_note(note_handle)
        elif child.tag == g7const.NOTE:
            citation, note = util.add_note_to_object(child, citation)
            objects.append(note)
        elif child.tag == g7const.OBJE:
            citation = util.add_media_ref_to_object(child, citation, xref_handle_map)
        elif child.tag == g7const.EVEN:
            # Store event type that the source recorded
            if child.value is not None:
                assert isinstance(child.value, str), "Expected value to be a string"
                util.add_attribute_to_object(citation, "EVEN", child.value)
                
                for even_child in child.children:
                    if even_child.tag == g7const.PHRASE:
                        _add_phrase(citation, "EVEN:PHRASE", even_child)
                    elif even_child.tag == g7const.ROLE:
                        if even_child.value is not None:
                            assert isinstance(even_child.value, str), "Expected value to be a string"
                            util.add_attribute_to_object(citation, "EVEN:ROLE", even_child.value)
                        for role_child in even_child.children:
                            if role_child.tag == g7const.PHRASE:
                                _add_phrase(citation, "EVEN:ROLE:PHRASE", role_child)
        elif child.tag == g7const.DATA:
            for data_child in child.children:
                if data_child.tag == g7const.DATE:
                    citation.set_date_object(util.date_structure_to_date(data_child))
                elif data_child.tag == g7const.TEXT:
                    # As Gramps' own GEDCOM import keeps it.
                    note = Note()
                    note.handle = util.make_handle()
                    note.set_type(NoteType(NoteType.SOURCE_TEXT))
                    note.set(data_child.value or "")
                    citation.add_note(note.handle)
                    objects.append(note)
    return citation, objects


def _add_phrase(
    citation: Citation, name: str, structure: g7types.GedcomStructure
) -> None:
    """Keep a PHRASE as a citation attribute."""
    if structure.value:
        assert isinstance(structure.value, str), "Expected value to be a string"
        util.add_attribute_to_object(citation, name, structure.value)
