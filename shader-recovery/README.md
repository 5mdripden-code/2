# FXC Shader Recovery Tools

A safety-focused companion to the original fxc-converter repository.
It inspects and extracts embedded DXBC containers from GTA V FXC files, writes
a machine-readable manifest, and safely patches a replacement DXBC container.

## Requirements

- Python 3.10+
- No third-party Python packages

## Commands

Inspect shader blocks and offsets:

\`\`\`powershell
python fxc_recovery.py inspect .\sky_system.fxc
\`\`\`

Extract every valid DXBC block to a new folder:

\`\`\`powershell
python fxc_recovery.py extract .\sky_system.fxc --output .\recovered_sky
\`\`\`

The output includes files named like sky_system.o12345 and manifest.json.
The number is the byte offset of the DXBC magic in the original FXC file.

Patch one block using a compiled replacement:

\`\`\`powershell
python fxc_recovery.py patch .\sky_system.fxc --offset 12345 --replacement .\replacement.cso --output .\sky_system_patched.fxc
\`\`\`

Always use the offset recorded in manifest.json. The original file is never
modified. The tool refuses to overwrite extracted files, manifests, or output
files that already exist.

## Important: extraction is not decompilation

Extracted shader files are DXBC containers, not HLSL source.
Use a compatible DXBC/HLSL decompiler to recover readable shader code. Decompilers
may produce approximate source with generated names and may not reconstruct the
original comments, identifiers, macros, or source organization.

After editing HLSL, compile it to a DXBC .cso with a compatible compiler and
shader profile. The replacement must be a single valid DXBC container whose
header size matches the file length.

## Safety and compatibility notes

- The scanner validates the DXBC header and declared container length.
- The patcher preserves bytes outside the selected shader block, updates the
  4-byte size prefix used by the FXC Converter layout, and verifies the result.
- A structurally valid patched FXC is not proof of GTA V/RAGE runtime compatibility.
- Work on copies. Keep the original .fxc and extracted manifest unchanged.
- This tool does not claim to validate shader semantics, signatures, resource
  bindings, constant buffers, or game-specific metadata.

## Relationship to FXC Converter

The original converter searches for DXBC, reads the container length at byte
offset 24, and emits files named with their source offsets. Its pack operation
replaces a selected block in the original file. This companion adds stricter
bounds checks, a manifest, non-destructive output handling, and post-write
verification. It does not replace the original converter's GUI.
