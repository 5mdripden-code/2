# FXC Recovery Tools

This branch adds a safe inspector/extractor/decompiler/repacker for the
length-prefixed DXBC records found inside the uploaded sky_system.fxc.

## Safety rules
- The source FXC is read-only.
- Each DXBC record is checked against its internal size and the 4-byte outer size prefix immediately before the DXBC signature.
- Extract mode writes one file per unique bytecode blob and records every original offset in extraction_manifest.json.
- Decompile mode runs the external HLSLDecompiler against each unique blob.
- Replace mode requires an explicit original offset and writes a new FXC.
- Replacement shader stage and shader model must match the original.
- The rebuilt FXC is rescanned before it is written.

## Requirements
- Python 3.10+
- For decompilation: Windows and `cmd_Decompiler.exe` from the verified [HLSLDecompiler 0.2 release](https://github.com/etnlgd/HLSLDecompiler/releases/tag/0.2). The tool accepts `-D` to decompile DXBC files and `-V` to run its post-decompilation validation pass.
- For compiling edited HLSL: Microsoft FXC compiler. The exact profile and flags must be matched to the target game.

## Commands

Inspect the file and write a manifest:

```powershell
py tools/fxc_recover.py inspect .\sky_system.fxc
```

Extract unique DXBC shaders:

```powershell
py tools/fxc_recover.py extract .\sky_system.fxc -o .\work\extracted
```

Decompile unique shaders:

```powershell
py tools/fxc_recover.py decompile .\sky_system.fxc --decompiler "C:\Tools\HLSLDecompiler\cmd_Decompiler.exe" -o .\work\decompiled
```

Replace one shader after compiling a replacement .cso:

```powershell
py tools/fxc_recover.py replace .\sky_system.fxc -o .\work\sky_system_test.fxc --replace 1315=.\work\replacement.cso
```

The offset is the decimal DXBC signature offset shown in the manifest.
Repeat --replace OFFSET=FILE for multiple replacements.

## Important limitations

DXBC decompilation reconstructs editable shader code from compiled bytecode;
it does not restore original comments, macros, variable names, or source layout.
Treat the result as recovered/approximate HLSL, not the original source.

A successful DXBC repack is not proof that the game accepts the modified FXC.
The RAGE container metadata and runtime expectations still need validation in a
controlled FiveM/GTA test. Do not deploy an untested output.

## Current uploaded file

The uploaded sky_system.fxc was structurally inspected through its public
GitHub blob. The observed inventory was 112 valid embedded DXBC records,
with 23 unique bytecode blobs. Run the tool locally against the file to
produce the extracted files and HLSL outputs.


## Additional named template archive (TEMPLATE.zip)

A later supplied archive was inspected separately. It contains a 787,148-byte
`TEMPLATE/sky_system.fxc` plus 112 named `.cso` files. All 112 named CSOs
match an embedded DXBC record in that template FXC by exact SHA-256 bytecode
comparison. The template contains 59 pixel and 53 vertex records, with 36
unique bytecode blobs.

Template FXC SHA-256:
`4dd7ae077cebe1328932d13c4e50f96d313b3b8054b22d1d01d735b24f4a7728`

**Do not reuse offsets across different FXC files.** This 787 KB template is
not the previously inspected 14.8 MB `sky_system.fxc`: the earlier file had
23 unique bytecode blobs, while this template has 36. Their record layouts
and offsets must be treated independently. The named CSO-to-offset map was
generated from exact bytecode matches against this template archive.
