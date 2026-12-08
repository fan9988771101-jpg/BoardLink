"""Deterministic `.eprj3` (.esch2 / .epcb2) parser package."""

from boardlink.parser.eprj3 import (
    MIL_TO_MM,
    ComponentRecord,
    NetEndpoint,
    ParsedBoard,
    SymbolPinInfo,
    list_eprj3_boards,
    parse_eprj3,
)
from boardlink.parser.stream import (
    DocumentBlock,
    parse_record_line,
    parse_record_stream,
)

__all__ = [
    "MIL_TO_MM",
    "ComponentRecord",
    "DocumentBlock",
    "NetEndpoint",
    "ParsedBoard",
    "SymbolPinInfo",
    "list_eprj3_boards",
    "parse_eprj3",
    "parse_record_line",
    "parse_record_stream",
]
