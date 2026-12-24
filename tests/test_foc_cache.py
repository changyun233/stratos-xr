import struct
import unittest

from scripts.foc_cache import inspect_cache


_VERSION = "65acf61ce3f4adafcf012eeffdf0b79bc6d9e132"
_BASE = 0x100200000
_CODE_START = 4096
_CODE_BYTES = 4096
_PAGE_START = _CODE_START + _CODE_BYTES
_BLOCK_START = 56
_RELOC_START = _BLOCK_START + 2 * 32


def sample_cache():
    header = struct.pack("<4sI20s5IQ", b"FXCC", 2, bytes.fromhex(_VERSION), 2, 1, _CODE_BYTES, 2, 0, _BASE)
    blocks = struct.pack("<8Q", 0x1000, 4, 1, 0x1000, 0x1005, 0x38, 1, 0x1000)
    # A 4-byte-aligned literal at 0x24 and an immediately adjacent four-instruction move.
    relocations = struct.pack("<QIIQ24x", 0x24, 0, 0, 0) + struct.pack("<QIIQ24x", 0x2C, 3, 7, 0x1005)
    metadata = header + blocks + relocations
    code = bytes(_CODE_BYTES)
    pages = struct.pack("<4Q", 0x1000, 2, 0x1000, 0x1005)
    return metadata.ljust(_CODE_START, b"\0") + code + pages


def replace(data, offset, layout, value):
    mutated = bytearray(data)
    struct.pack_into(layout, mutated, offset, value)
    return bytes(mutated)


class FocCacheTest(unittest.TestCase):
    def test_inspects_metadata_and_matches_source_digest(self):
        data = sample_cache()
        self.assertEqual(inspect_cache(data, _VERSION.upper()), {
            "format_version": 2,
            "version": _VERSION,
            "entries": 2,
            "relocations": 2,
            "guest_pages": 1,
            "code_bytes": 4096,
            "serialized_base": _BASE,
            "file_bytes": len(data),
        })
        self.assertEqual(inspect_cache(data)["entries"], 2)

    def test_rejects_wrong_digest_and_format(self):
        data = sample_cache()
        for expected in ("ab" * 20, "not-a-digest"):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, "digest"):
                inspect_cache(data, expected)

        for offset, layout, value in (
            (0, "<4s", b"FXCF"),
            (4, "<I", 3),
            (8, "<20s", bytes(20)),
            (44, "<I", 1),
            (48, "<Q", _BASE + 4),
        ):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                inspect_cache(replace(data, offset, layout, value))

    def test_rejects_truncation_trailing_bytes_and_record_limits(self):
        data = sample_cache()
        for size in (0, _BLOCK_START - 1, _BLOCK_START, _RELOC_START, _CODE_START, _PAGE_START, len(data) - 1):
            with self.subTest(size=size), self.assertRaises(ValueError):
                inspect_cache(data[:size])

        with self.assertRaisesRegex(ValueError, "Unexpected bytes"):
            inspect_cache(data + b"\0")

        for offset, layout, value in (
            (28, "<I", 0),
            (28, "<I", 262_145),
            (32, "<I", 262_145),
            (36, "<I", 4095),
            (40, "<I", 262_145),
            (_BLOCK_START + 16, "<Q", 1 << 63),
            (_PAGE_START + 8, "<Q", 1_048_577),
        ):
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                inspect_cache(replace(data, offset, layout, value))

    def test_rejects_bad_block_and_page_addresses(self):
        data = sample_cache()
        for offset, value in (
            (_BLOCK_START + 8, 2),
            (_BLOCK_START + 8, _CODE_BYTES),
            (_BLOCK_START + 24, 0x1001),
            (_BLOCK_START + 32, 0x1000),
            (_BLOCK_START + 32, 1 << 32),
            (_PAGE_START, 0x2000),
            (_PAGE_START + 24, 0x1006),
        ):
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                inspect_cache(replace(data, offset, "<Q", value))

    def test_rejects_old_relative_relocations_and_invalid_spans(self):
        data = sample_cache()
        second_reloc = _RELOC_START + 48
        for target in (0x10, 0x24, 0x28, 0x2D, _CODE_BYTES - 8):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "relocations"):
                inspect_cache(replace(data, second_reloc, "<Q", target))

        for offset, layout, value in (
            (_RELOC_START + 8, "<I", 4),
            (_RELOC_START + 12, "<I", 2),
            (second_reloc + 12, "<I", 32),
            (second_reloc + 16, "<Q", 1 << 32),
            (second_reloc + 48, "<B", 1),
        ):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                inspect_cache(replace(data, offset, layout, value))


if __name__ == "__main__":
    unittest.main()
