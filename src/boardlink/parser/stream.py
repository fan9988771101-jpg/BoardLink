"""Parser for EasyEDA Pro / JLCEDA Pro v4 record streams (.esch2 / .epcb2 / .epan2).

Record format (verified against JLCEDA Pro v4.1.126 `doc format`):
- Active record:    `{"type":...,"ticket":...,"id":...}||{...json...}|`
- Tombstone/delete: `{"type":...,"ticket":...,"id":...}|||`
- Document block:   starts with a `DOCHEAD` record carrying `docType` and `uuid`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class DocumentBlock:
    """A single DOCHEAD-scoped document inside an .esch2 / .epcb2 stream."""

    doc_type: str
    uuid: str
    head: dict[str, Any]
    active: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = field(
        default_factory=dict
    )

    def records_of_type(self, record_type: str) -> list[tuple[str, dict[str, Any]]]:
        """Return active `(id, data)` pairs for a given record type."""
        out: list[tuple[str, dict[str, Any]]] = []
        for (rtype, rid), (_hdr, data) in self.active.items():
            if rtype == record_type:
                out.append((rid, data))
        return out

    @property
    def meta(self) -> dict[str, Any]:
        entry = self.active.get(("META", "META"))
        return entry[1] if entry else {}


def parse_record_line(line: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Parse one line of an EasyEDA Pro record stream.

    Returns `(header, data)` where `data is None` denotes a deleted/tombstone record.
    """
    stripped = line.strip()
    if not stripped:
        raise ValueError("Empty record line")

    parts = stripped.split("||", 1)
    header = json.loads(parts[0])
    if len(parts) == 1:
        return header, None

    rest = parts[1]
    if rest.endswith("|"):
        rest = rest[:-1]
    rest = rest.strip()
    if not rest:
        return header, None

    return header, json.loads(rest)


def parse_record_stream(path: str | Path) -> list[DocumentBlock]:
    """Parse a full `.esch2` / `.epcb2` / `.epan2` file into active `DocumentBlock`s.

    Replays records sequentially so tombstones (`|||`) remove previously active entries
    and later updates to the same `(type, id)` overwrite earlier snapshots.
    """
    file_path = Path(path)
    blocks: list[DocumentBlock] = []
    current: DocumentBlock | None = None

    with file_path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            if not raw_line.strip():
                continue
            try:
                hdr, data = parse_record_line(raw_line)
            except Exception as exc:
                raise ValueError(
                    f"Failed to parse record at {file_path}:{line_no}: {exc}"
                ) from exc

            rtype = str(hdr.get("type", ""))
            if rtype == "DOCHEAD":
                head_data = data or {}
                current = DocumentBlock(
                    doc_type=str(head_data.get("docType", "")),
                    uuid=str(head_data.get("uuid", "")),
                    head=head_data,
                )
                blocks.append(current)
                continue

            if current is None:
                continue

            rid = str(hdr.get("id", ""))
            key = (rtype, rid)
            if data is None:
                current.active.pop(key, None)
            else:
                current.active[key] = (hdr, data)

    return blocks
