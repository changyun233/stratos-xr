"""Read-only validation of the StratosXR ARM64EC probe's FXCC v2 cache."""

import re
import struct


_PAGE_BYTES = 4096
_HEADER = struct.Struct("<4sI20s5IQ")
_BLOCK = struct.Struct("<QQQ")
_RELOCATION = struct.Struct("<QIIQ24x")
_PAGE = struct.Struct("<QQ")
_ADDRESS = struct.Struct("<Q")
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_RECORDS = 262_144
_MAX_PAGE_LINKS = 1_048_576
_PE_RVA_END = 1 << 32
_RELOCATION_WIDTHS = {0: 8, 1: 16, 2: 8, 3: 16}


def inspect_cache(data: bytes, expected_version: str | None = None) -> dict:
    """Return JSON-ready cache metadata or raise ValueError for invalid input.

    The layout follows FEX's CodeCache::SaveData and its ARM64 relocation
    records. `version` is the on-disk source digest, while `format_version`
    describes the layout. `entries` and `relocations` are record counts.
    """
    if not _HEADER.size <= len(data) <= _MAX_FILE_BYTES:
        raise ValueError("Invalid FXCC file size")
    if expected_version is not None and not re.fullmatch(r"[0-9a-fA-F]{40}", expected_version):
        raise ValueError("Expected FXCC source digest must contain 40 hex digits")

    magic, format_version, digest, entries, guest_pages, code_bytes, relocations, padding, base = _HEADER.unpack_from(data)
    if magic != b"FXCC" or format_version != 2 or padding:
        raise ValueError("Invalid FXCC v2 header")
    version = digest.hex()
    if not any(digest) or (expected_version is not None and version != expected_version.lower()):
        raise ValueError("FXCC source digest mismatch")
    if not 0 < entries <= _MAX_RECORDS or max(guest_pages, relocations) > _MAX_RECORDS:
        raise ValueError("FXCC record count exceeds probe bounds")
    if not 0 < code_bytes <= len(data) or code_bytes % _PAGE_BYTES:
        raise ValueError("Invalid FXCC host code size")
    if not 0 < base < (1 << 48) or base % _PAGE_BYTES:
        raise ValueError("Invalid FXCC serialized PE base")

    cursor = _HEADER.size

    def take(record: struct.Struct, limit: int) -> tuple:
        nonlocal cursor
        end = cursor + record.size
        if end > limit:
            raise ValueError("Truncated FXCC record")
        fields = record.unpack_from(data, cursor)
        cursor = end
        return fields

    # Reserve space for the host code and the minimum page-table records up front.
    metadata_limit = len(data) - code_bytes - guest_pages * _PAGE.size
    block_limit = metadata_limit - relocations * _RELOCATION.size
    if cursor + entries * _BLOCK.size > block_limit:
        raise ValueError("Truncated FXCC block or relocation table")

    expected_page_entries: dict[int, set[int]] = {}
    last_guest = -1
    block_page_links = 0
    for _ in range(entries):
        guest, host, page_count = take(_BLOCK, block_limit)
        if not last_guest < guest < _PE_RVA_END:
            raise ValueError("FXCC guest block RVAs are invalid or unordered")
        if not 4 <= host <= code_bytes - 4 or host % 4:
            raise ValueError("FXCC block host offset is outside the code buffer or unaligned")
        last_guest = guest
        block_page_links += page_count
        if (page_count > guest_pages or block_page_links > _MAX_PAGE_LINKS
                or cursor + page_count * _ADDRESS.size > block_limit):
            raise ValueError("Invalid FXCC guest block page count")

        last_page = -1
        for _ in range(page_count):
            (page,) = take(_ADDRESS, block_limit)
            if not last_page < page < _PE_RVA_END or page % _PAGE_BYTES:
                raise ValueError("FXCC block page RVAs are invalid or unordered")
            expected_page_entries.setdefault(page, set()).add(guest)
            last_page = page

    last_relocation_end = 4
    for _ in range(relocations):
        target, kind, parameter, guest_rva = take(_RELOCATION, metadata_limit)
        width = _RELOCATION_WIDTHS.get(kind)
        if width is None:
            raise ValueError("Unknown FXCC offline relocation type")
        if target < last_relocation_end or target % 4 or target + width > code_bytes:
            raise ValueError("FXCC relocations are unordered, overlap, or exceed host code")
        if kind == 0 and parameter != 0:
            raise ValueError("Unknown FXCC named symbol")
        if kind in (1, 3) and parameter >= 32:
            raise ValueError("Invalid FXCC relocation register")
        if kind in (2, 3) and guest_rva >= _PE_RVA_END:
            raise ValueError("FXCC relocation guest RVA exceeds PE bounds")
        last_relocation_end = target + width

    code_start = (cursor + _PAGE_BYTES - 1) // _PAGE_BYTES * _PAGE_BYTES
    if code_start > metadata_limit or any(data[cursor:code_start]):
        raise ValueError("Invalid or truncated FXCC alignment padding")
    cursor = code_start + code_bytes

    if guest_pages != len(expected_page_entries):
        raise ValueError("FXCC block and page tables disagree")
    last_page = -1
    page_entries = 0
    for _ in range(guest_pages):
        page, entry_count = take(_PAGE, len(data))
        expected_entries = expected_page_entries.get(page)
        if expected_entries is None or page <= last_page:
            raise ValueError("FXCC guest page table is invalid or unordered")
        last_page = page
        page_entries += entry_count
        if (entry_count < len(expected_entries) or page_entries > _MAX_PAGE_LINKS
                or cursor + entry_count * _ADDRESS.size > len(data)):
            raise ValueError("Invalid or truncated FXCC guest page entries")
        actual_entries = {take(_ADDRESS, len(data))[0] for _ in range(entry_count)}
        if actual_entries != expected_entries:
            raise ValueError("FXCC guest page references inconsistent block RVAs")

    if cursor != len(data):
        raise ValueError("Unexpected bytes after FXCC guest page table")

    return {
        "format_version": format_version,
        "version": version,
        "entries": entries,
        "relocations": relocations,
        "guest_pages": guest_pages,
        "code_bytes": code_bytes,
        "serialized_base": base,
        "file_bytes": len(data),
    }
