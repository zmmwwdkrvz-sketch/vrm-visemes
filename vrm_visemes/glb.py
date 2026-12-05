"""Minimal, lossless glTF-binary (GLB) reader/writer.

Only the JSON chunk is re-serialized. The BIN chunk (meshes, textures, everything
else) is carried through byte-for-byte, and any extra chunks are preserved too.
New binary data is only ever *appended* to the end of the BIN chunk.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942


class NotGLBError(ValueError):
    """Raised when a file is not a readable glTF-binary / VRM file."""


@dataclass
class GLB:
    json: dict
    bin: bytes | None = None
    extra_chunks: list[tuple[int, bytes]] = field(default_factory=list)
    version: int = 2

    # ---------- binary helpers ----------
    def append_bin(self, data: bytes) -> int:
        """Append data (4-byte aligned) to buffer 0. Returns byteOffset."""
        cur = bytearray(self.bin or b"")
        while len(cur) % 4:
            cur.append(0)
        offset = len(cur)
        cur.extend(data)
        self.bin = bytes(cur)
        buffers = self.json.setdefault("buffers", [])
        if not buffers:
            buffers.append({})
        buffers[0]["byteLength"] = len(self.bin)
        return offset


def read_glb(src: str | Path | bytes) -> GLB:
    data = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
    if len(data) < 20 or data[:4] != MAGIC:
        raise NotGLBError(
            "not a glTF-binary file (missing 'glTF' header). The file may be "
            "encrypted, compressed, or not a VRM at all."
        )
    version, length = struct.unpack_from("<II", data, 4)
    if version != 2:
        raise NotGLBError(f"unsupported glTF container version {version}")
    length = min(length, len(data))
    pos = 12
    gltf_json = None
    bin_chunk = None
    extra: list[tuple[int, bytes]] = []
    while pos + 8 <= length:
        clen, ctype = struct.unpack_from("<II", data, pos)
        pos += 8
        chunk = bytes(data[pos:pos + clen])
        pos += clen
        if ctype == CHUNK_JSON and gltf_json is None:
            try:
                gltf_json = json.loads(chunk.decode("utf-8").rstrip(" \x00"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise NotGLBError(f"JSON chunk is not valid JSON: {exc}") from exc
        elif ctype == CHUNK_BIN and bin_chunk is None:
            bin_chunk = chunk
        else:
            extra.append((ctype, chunk))
    if gltf_json is None:
        raise NotGLBError("GLB has no JSON chunk")
    return GLB(json=gltf_json, bin=bin_chunk, extra_chunks=extra, version=version)


def _pad(b: bytes, fill: bytes) -> bytes:
    return b + fill * ((4 - len(b) % 4) % 4)


def dump_glb(glb: GLB) -> bytes:
    jbytes = _pad(json.dumps(glb.json, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), b" ")
    chunks = [struct.pack("<II", len(jbytes), CHUNK_JSON) + jbytes]
    if glb.bin is not None:
        b = _pad(glb.bin, b"\x00")
        chunks.append(struct.pack("<II", len(b), CHUNK_BIN) + b)
    for ctype, c in glb.extra_chunks:
        c = _pad(c, b"\x00")
        chunks.append(struct.pack("<II", len(c), ctype) + c)
    body = b"".join(chunks)
    return MAGIC + struct.pack("<II", glb.version, 12 + len(body)) + body


def write_glb(glb: GLB, path: str | Path) -> None:
    Path(path).write_bytes(dump_glb(glb))
