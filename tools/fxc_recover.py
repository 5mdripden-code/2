#!/usr/bin/env python3
"""
Safe inspector/extractor/repacker for RAGE-style FXC files containing
length-prefixed DXBC shader containers.

This tool never edits the input file. Repacking always writes a new output.
Requires Python 3.10+. HLSL decompilation optionally uses etnlGD/HLSLDecompiler
(cmd_Decompiler.exe), which is a Windows DXBC -> HLSL tool.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

DXBC = b"DXBC"
STAGE_NAMES = {
    0: "pixel", 1: "vertex", 2: "geometry",
    3: "hull", 4: "domain", 5: "compute",
}


class FxcError(Exception):
    pass


def u32(data: bytes, pos: int) -> int:
    if pos < 0 or pos + 4 > len(data):
        raise FxcError(f"u32 read outside buffer at 0x{pos:X}")
    return struct.unpack_from("<I", data, pos)[0]


def parse_dxbc(data: bytes, offset: int = 0, *, check_prefix: bool = False) -> dict[str, Any]:
    """Validate one DXBC container and return its structural metadata."""
    if offset < 0 or offset + 32 > len(data) or data[offset:offset + 4] != DXBC:
        raise FxcError(f"No complete DXBC header at 0x{offset:X}")

    version = u32(data, offset + 20)
    total_size = u32(data, offset + 24)
    chunk_count = u32(data, offset + 28)

    if version != 1:
        raise FxcError(f"Unexpected DXBC header version {version} at 0x{offset:X}")
    if total_size < 32 or offset + total_size > len(data):
        raise FxcError(f"Invalid DXBC size {total_size} at 0x{offset:X}")
    if chunk_count < 1 or chunk_count > 128:
        raise FxcError(f"Invalid DXBC chunk count {chunk_count} at 0x{offset:X}")
    if 32 + 4 * chunk_count > total_size:
        raise FxcError(f"DXBC chunk-offset table exceeds container at 0x{offset:X}")

    if check_prefix:
        if offset < 4:
            raise FxcError(f"Missing outer length prefix at 0x{offset:X}")
        prefix_size = u32(data, offset - 4)
        if prefix_size != total_size:
            raise FxcError(
                f"Outer length prefix {prefix_size} != DXBC size {total_size} "
                f"at 0x{offset:X}"
            )
    else:
        prefix_size = None

    chunks: list[dict[str, Any]] = []
    shader_model = None
    stage = "unknown"
    seen_ranges: list[tuple[int, int]] = []

    for index in range(chunk_count):
        relative = u32(data, offset + 32 + 4 * index)
        if relative < 32 + 4 * chunk_count or relative + 8 > total_size:
            raise FxcError(f"Invalid chunk offset {relative} at 0x{offset:X}")
        tag = data[offset + relative:offset + relative + 4].decode("ascii", "replace")
        chunk_size = u32(data, offset + relative + 4)
        chunk_end = relative + 8 + chunk_size
        if chunk_end > total_size:
            raise FxcError(f"Chunk {tag!r} exceeds DXBC container at 0x{offset:X}")
        seen_ranges.append((relative, chunk_end))
        chunk: dict[str, Any] = {"tag": tag, "size": chunk_size, "relative_offset": relative}

        if tag in ("SHDR", "SHEX"):
            if chunk_size < 4:
                raise FxcError(f"Truncated {tag} chunk at 0x{offset:X}")
            token = u32(data, offset + relative + 8)
            shader_type = token >> 16
            major = (token >> 4) & 0xF
            minor = token & 0xF
            stage = STAGE_NAMES.get(shader_type, f"unknown_{shader_type}")
            shader_model = f"{major}_{minor}"
            chunk["stage"] = stage
            chunk["shader_model"] = shader_model

        chunks.append(chunk)

    # Chunk offsets must point to distinct, non-overlapping ranges after the
    # complete offset table. A malformed table must not be accepted merely
    # because each individual chunk happens to fit inside the container.
    seen_ranges.sort()
    for previous, current in zip(seen_ranges, seen_ranges[1:]):
        if current[0] < previous[1]:
            raise FxcError(
                f"Overlapping DXBC chunks at 0x{offset:X}: "
                f"0x{previous[0]:X}-0x{previous[1]:X} and "
                f"0x{current[0]:X}-0x{current[1]:X}"
            )

    shader_chunks = [c for c in chunks if c["tag"] in ("SHDR", "SHEX")]
    if len(shader_chunks) != 1:
        raise FxcError(
            f"Expected exactly one SHDR/SHEX chunk at 0x{offset:X}; "
            f"found {len(shader_chunks)}"
        )

    return {
        "offset": offset,
        "size": total_size,
        "end": offset + total_size,
        "prefix_size": prefix_size,
        "version": version,
        "chunk_count": chunk_count,
        "stage": stage,
        "shader_model": shader_model,
        "chunks": chunks,
        "sha256": hashlib.sha256(data[offset:offset + total_size]).hexdigest(),
    }


def scan_container(data: bytes) -> list[dict[str, Any]]:
    """Find valid length-prefixed DXBC records without scanning inside a found shader."""
    entries: list[dict[str, Any]] = []
    cursor = 0
    while True:
        offset = data.find(DXBC, cursor)
        if offset < 0:
            break
        try:
            entry = parse_dxbc(data, offset, check_prefix=True)
        except FxcError:
            cursor = offset + 4
            continue
        entries.append(entry)
        cursor = entry["end"]
    if not entries:
        raise FxcError("No valid length-prefixed DXBC shader containers were found.")
    return entries


def printable_header_strings(data: bytes, end: int) -> list[dict[str, Any]]:
    strings = []
    start = None
    for pos in range(end):
        value = data[pos]
        if 32 <= value <= 126:
            if start is None:
                start = pos
        else:
            if start is not None and pos - start >= 3:
                strings.append({"offset": start, "text": data[start:pos].decode("ascii")})
            start = None
    if start is not None and end - start >= 3:
        strings.append({"offset": start, "text": data[start:end].decode("ascii")})
    return strings


def load_input(path: Path) -> tuple[bytes, list[dict[str, Any]]]:
    data = path.read_bytes()
    entries = scan_container(data)
    return data, entries


def build_manifest(path: Path, data: bytes, entries: list[dict[str, Any]]) -> dict[str, Any]:
    first = entries[0]["offset"]
    return {
        "format": "FXC/DXBC recovery manifest",
        "source_file": path.name,
        "source_size": len(data),
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "shader_count": len(entries),
        "stage_counts": dict(Counter(e["stage"] for e in entries)),
        "unique_bytecode_count": len({e["sha256"] for e in entries}),
        "header_strings_before_first_shader": printable_header_strings(data, first),
        "shaders": [
            {
                "index": i,
                "offset": e["offset"],
                "size": e["size"],
                "stage": e["stage"],
                "shader_model": e["shader_model"],
                "sha256": e["sha256"],
                "chunks": e["chunks"],
            }
            for i, e in enumerate(entries)
        ],
    }


def command_inspect(args: argparse.Namespace) -> int:
    path = args.input
    data, entries = load_input(path)
    manifest = build_manifest(path, data, entries)
    output = args.output or path.with_suffix(".manifest.json")
    output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"File: {path} ({len(data):,} bytes)")
    print(f"Valid embedded shaders: {len(entries)}")
    print(f"Unique DXBC bytecodes: {manifest['unique_bytecode_count']}")
    print(f"Stages: {manifest['stage_counts']}")
    print(f"Manifest: {output}")
    for e in entries:
        print(
            f"  0x{e['offset']:08X}  {e['stage']:8s}  "
            f"SM {e['shader_model'] or '?':4s}  {e['size']:>8,} bytes  "
            f"{e['sha256'][:12]}"
        )
    return 0


def command_extract(args: argparse.Namespace) -> int:
    path = args.input
    data, entries = load_input(path)
    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    unique: dict[str, Path] = {}
    manifest_entries = []

    for index, entry in enumerate(entries):
        digest = entry["sha256"]
        if digest not in unique:
            name = (
                f"shader_{index:03d}_offset_{entry['offset']}_"
                f"{entry['stage']}_sm{entry['shader_model'] or 'unknown'}.dxbc"
            )
            target = out_dir / name
            target.write_bytes(data[entry["offset"]:entry["end"]])
            unique[digest] = target
        manifest_entries.append({
            "index": index,
            "offset": entry["offset"],
            "size": entry["size"],
            "stage": entry["stage"],
            "shader_model": entry["shader_model"],
            "sha256": digest,
            "extracted_file": unique[digest].name,
            "duplicate_of": next(
                (x["index"] for x in manifest_entries if x["sha256"] == digest), None
            ),
        })

    report = {
        "source_file": path.name,
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "shader_count": len(entries),
        "unique_bytecode_count": len(unique),
        "shaders": manifest_entries,
    }
    (out_dir / "extraction_manifest.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(f"Extracted {len(unique)} unique DXBC files from {len(entries)} entries.")
    print(f"Output: {out_dir}")
    return 0


def command_decompile(args: argparse.Namespace) -> int:
    path = args.input
    data, entries = load_input(path)
    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    exe = args.decompiler.resolve()
    if not exe.is_file():
        raise FxcError(f"Decompiler executable not found: {exe}")

    extracted: dict[str, Path] = {}
    jobs: list[tuple[str, Path]] = []
    for index, entry in enumerate(entries):
        digest = entry["sha256"]
        if digest in extracted:
            continue
        name = (
            f"shader_{index:03d}_offset_{entry['offset']}_"
            f"{entry['stage']}_sm{entry['shader_model'] or 'unknown'}.dxbc"
        )
        target = out_dir / name
        target.write_bytes(data[entry["offset"]:entry["end"]])
        extracted[digest] = target
        jobs.append((digest, target))

    failures = []
    for digest, shader_path in jobs:
        hlsl_path = shader_path.with_suffix(".hlsl")
        # Never mistake a stale output from an earlier run for a successful
        # decompilation of the current DXBC file.
        if hlsl_path.exists():
            hlsl_path.unlink()
        result = subprocess.run(
            [str(exe), "-D", "-V", str(shader_path)],
            text=True, capture_output=True, check=False
        )
        if result.returncode != 0 or not hlsl_path.is_file() or hlsl_path.stat().st_size == 0:
            failures.append({
                "file": shader_path.name,
                "returncode": result.returncode,
                "stdout": result.stdout[-3000:],
                "stderr": result.stderr[-3000:],
            })
            print(f"FAILED: {shader_path.name}")
        else:
            print(f"OK: {hlsl_path.name}")

    (out_dir / "decompile_report.json").write_text(
        json.dumps({"unique_shaders": len(jobs), "failures": failures}, indent=2),
        encoding="utf-8"
    )
    print(f"Decompiled {len(jobs) - len(failures)} / {len(jobs)} unique shaders.")
    return 1 if failures else 0


def command_replace(args: argparse.Namespace) -> int:
    source = args.input
    data, entries = load_input(source)
    replacements: list[tuple[int, bytes, dict[str, Any]]] = []
    seen_offsets = set()

    for spec in args.replace:
        try:
            offset_text, file_text = spec.split("=", 1)
            offset = int(offset_text, 0)
        except ValueError as exc:
            raise FxcError(f"Invalid --replace {spec!r}; expected OFFSET=FILE") from exc
        if offset in seen_offsets:
            raise FxcError(f"Duplicate replacement offset: {offset}")
        seen_offsets.add(offset)

        original = next((e for e in entries if e["offset"] == offset), None)
        if original is None:
            raise FxcError(f"No validated shader at offset {offset} (0x{offset:X})")

        patch_path = Path(file_text)
        patch = patch_path.read_bytes()
        patched = parse_dxbc(patch, 0, check_prefix=False)
        if patched["size"] != len(patch):
            raise FxcError(
                f"{patch_path} contains {len(patch)} bytes but DXBC header says "
                f"{patched['size']}"
            )
        if patched["stage"] != original["stage"]:
            raise FxcError(
                f"Stage mismatch at 0x{offset:X}: original {original['stage']}, "
                f"replacement {patched['stage']}"
            )
        if patched["shader_model"] != original["shader_model"]:
            raise FxcError(
                f"Shader model mismatch at 0x{offset:X}: original "
                f"{original['shader_model']}, replacement {patched['shader_model']}"
            )
        replacements.append((offset, patch, original))

    # Descending order keeps every not-yet-processed original offset stable.
    output = data
    for offset, patch, original in sorted(replacements, key=lambda item: item[0], reverse=True):
        output = (
            output[:offset - 4]
            + struct.pack("<I", len(patch))
            + patch
            + output[offset + original["size"]:]
        )

    # Re-scan the rebuilt container; no write occurs if validation fails.
    rebuilt_entries = scan_container(output)
    if len(rebuilt_entries) != len(entries):
        raise FxcError(
            f"Post-repack validation found {len(rebuilt_entries)} shaders; "
            f"expected {len(entries)}. Output was not written."
        )

    target: Path = args.output
    if target.resolve() == source.resolve():
        raise FxcError("Output path must differ from the original input path.")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(output)
    print(f"Repacked {len(replacements)} shader(s) into: {target}")
    print(f"Original preserved: {source}")
    print(f"New size: {len(output):,} bytes; validated shader count: {len(rebuilt_entries)}")
    return 0


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect, extract, decompile, and safely replace embedded DXBC shaders."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    inspect_p = sub.add_parser("inspect", help="Scan shaders and write a JSON manifest.")
    inspect_p.add_argument("input", type=Path)
    inspect_p.add_argument("-o", "--output", type=Path)
    inspect_p.set_defaults(func=command_inspect)

    extract_p = sub.add_parser("extract", help="Extract one copy of each unique DXBC shader.")
    extract_p.add_argument("input", type=Path)
    extract_p.add_argument("-o", "--output-dir", type=Path, default=Path("fxc_extracted"))
    extract_p.set_defaults(func=command_extract)

    dec_p = sub.add_parser("decompile", help="Extract unique shaders and run HLSLDecompiler.")
    dec_p.add_argument("input", type=Path)
    dec_p.add_argument("--decompiler", type=Path, required=True, help="Path to cmd_Decompiler.exe")
    dec_p.add_argument("-o", "--output-dir", type=Path, default=Path("fxc_decompiled"))
    dec_p.set_defaults(func=command_decompile)

    repack_p = sub.add_parser("replace", help="Replace shaders and write a separate FXC output.")
    repack_p.add_argument("input", type=Path)
    repack_p.add_argument("-o", "--output", type=Path, required=True)
    repack_p.add_argument(
        "--replace", action="append", required=True, metavar="OFFSET=FILE",
        help="DXBC magic offset from the manifest and a compiled replacement .cso; repeatable."
    )
    repack_p.set_defaults(func=command_replace)
    return parser


def main() -> int:
    parser = make_parser()
    args = parser.parse_args()
    try:
        return args.func(args)
    except (FxcError, OSError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
