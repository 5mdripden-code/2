import struct
import unittest

from tools.fxc_recover import FxcError, parse_dxbc, scan_container


def make_dxbc(*, duplicate_offsets=False):
    # Minimal DXBC container with a single vertex shader-model-4 SHDR chunk.
    chunk_count = 2 if duplicate_offsets else 1
    table_end = 32 + 4 * chunk_count
    shader_token = (1 << 16) | (4 << 4)  # vertex, shader model 4.0
    shader_chunk = b"SHDR" + struct.pack("<I", 4) + struct.pack("<I", shader_token)
    first_offset = table_end
    if duplicate_offsets:
        offsets = [first_offset, first_offset]
        payload = shader_chunk
    else:
        offsets = [first_offset]
        payload = shader_chunk
    total_size = table_end + len(payload)
    header = (
        b"DXBC" + bytes(16)
        + struct.pack("<III", 1, total_size, chunk_count)
        + b"".join(struct.pack("<I", value) for value in offsets)
    )
    return header + payload


class DxbcParserTests(unittest.TestCase):
    def test_accepts_valid_container(self):
        blob = make_dxbc()
        parsed = parse_dxbc(blob)
        self.assertEqual(parsed["stage"], "vertex")
        self.assertEqual(parsed["shader_model"], "4_0")
        self.assertEqual(parsed["size"], len(blob))

    def test_scanner_requires_matching_outer_length_prefix(self):
        blob = make_dxbc()
        wrapped = struct.pack("<I", len(blob)) + blob
        self.assertEqual(len(scan_container(wrapped)), 1)
        bad = struct.pack("<I", len(blob) + 1) + blob
        with self.assertRaises(FxcError):
            scan_container(bad)

    def test_rejects_overlapping_chunk_offsets(self):
        with self.assertRaisesRegex(FxcError, "Overlapping"):
            parse_dxbc(make_dxbc(duplicate_offsets=True))

    def test_rejects_container_without_shader_chunk(self):
        blob = make_dxbc().replace(b"SHDR", b"RDEF")
        with self.assertRaisesRegex(FxcError, "exactly one"):
            parse_dxbc(blob)

    def test_rejects_truncated_container(self):
        blob = make_dxbc()
        with self.assertRaises(FxcError):
            parse_dxbc(blob[:-1])


if __name__ == "__main__":
    unittest.main()
