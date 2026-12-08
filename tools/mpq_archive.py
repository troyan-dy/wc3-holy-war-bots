"""Self-contained MPQ v1 archive reader and repacker for .w3x/.w3m maps."""
from __future__ import annotations

import bz2
import hashlib
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

M32 = 0xFFFFFFFF
F_IMPLODE = 0x00000100
F_COMPRESS = 0x00000200
F_ENCRYPTED = 0x00010000
F_FIX_KEY = 0x00020000
F_SINGLE_UNIT = 0x01000000
F_SECTOR_CRC = 0x04000000
F_EXISTS = 0x80000000
HASH_EMPTY = 0xFFFFFFFF
HASH_DELETED = 0xFFFFFFFE

HASH_OFFSET, HASH_A, HASH_B, HASH_KEY = 0, 1, 2, 3

def _build_crypt_table() -> list[int]:
    table = [0] * 0x500
    seed = 0x00100001
    for i in range(0x100):
        idx = i
        for _ in range(5):
            seed = (seed * 125 + 3) % 0x2AAAAB
            t1 = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            t2 = seed & 0xFFFF
            table[idx] = t1 | t2
            idx += 0x100
    return table

CRYPT = _build_crypt_table()

def hash_string(name: str, hash_type: int) -> int:
    s1, s2 = 0x7FED7FED, 0xEEEEEEEE
    for ch in name.upper().encode("utf-8"):
        s1 = (CRYPT[(hash_type << 8) + ch] ^ ((s1 + s2) & M32)) & M32
        s2 = (ch + s1 + s2 + (s2 << 5) + 3) & M32
    return s1

def decrypt(data: bytes, key: int) -> bytes:
    seed = 0xEEEEEEEE
    out = bytearray(data)
    for i in range(len(data) // 4):
        seed = (seed + CRYPT[0x400 + (key & 0xFF)]) & M32
        val, = struct.unpack_from("<I", data, i * 4)
        val ^= (key + seed) & M32
        key = (((~key << 0x15) + 0x11111111) | (key >> 0x0B)) & M32
        seed = (val + seed + (seed << 5) + 3) & M32
        struct.pack_into("<I", out, i * 4, val)
    return bytes(out)

def encrypt(data: bytes, key: int) -> bytes:
    seed = 0xEEEEEEEE
    out = bytearray(data)
    for i in range(len(data) // 4):
        seed = (seed + CRYPT[0x400 + (key & 0xFF)]) & M32
        val, = struct.unpack_from("<I", data, i * 4)
        enc = val ^ ((key + seed) & M32)
        key = (((~key << 0x15) + 0x11111111) | (key >> 0x0B)) & M32
        seed = (val + seed + (seed << 5) + 3) & M32
        struct.pack_into("<I", out, i * 4, enc)
    return bytes(out)

def file_key(name: str, pos: int, fsize: int, fix_key: bool) -> int:
    base = name.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    key = hash_string(base, HASH_KEY)
    if fix_key:
        key = ((key + pos) ^ fsize) & M32
    return key

# PKWARE DCL explode tables & decoder (used by (listfile)/(attributes) in WE maps)
_LEN_BITS = [3,2,3,3,4,4,4,5,5,5,5,6,6,6,7,7]
_LEN_CODE = [5,3,1,6,10,2,12,20,4,24,8,48,16,32,64,0]
_EX_LEN_BITS = [0,0,0,0,0,0,0,0,1,2,3,4,5,6,7,8]
_LEN_BASE = [0,1,2,3,4,5,6,7,8,10,14,22,38,70,134,262]
_DIST_BITS = [2,4,4,5,5,5,5,6,6,6,6,6,6,6,6,6,6,6,6,6,6,6,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,7,8,8,8,8,8,8,8,8,8,8,8,8,8,8,8,8]
_DIST_CODE = [
    0x03,0x0D,0x05,0x19,0x09,0x11,0x01,0x3E,0x1E,0x2E,0x0E,0x36,0x16,0x26,0x06,0x3A,
    0x1A,0x2A,0x0A,0x32,0x12,0x22,0x42,0x02,0x7C,0x3C,0x5C,0x1C,0x6C,0x2C,0x4C,0x0C,
    0x74,0x34,0x54,0x14,0x64,0x24,0x44,0x04,0x78,0x38,0x58,0x18,0x68,0x28,0x48,0x08,
    0xF0,0x70,0xB0,0x30,0xD0,0x50,0x90,0x10,0xE0,0x60,0xA0,0x20,0xC0,0x40,0x80,0x00,
]
_CH_BITS = [
    11,12,12,12,12,12,12,12,12,8,7,12,12,7,12,12,12,12,12,12,12,12,12,12,12,12,13,12,12,12,12,12,
    4,10,8,12,10,12,10,8,7,7,8,9,7,6,7,8,7,6,7,7,7,7,8,7,7,8,8,12,11,7,9,11,
    12,6,7,6,6,5,7,8,8,6,11,9,6,7,6,6,7,11,6,6,6,7,9,8,9,9,11,8,11,9,12,8,
    12,5,6,6,6,5,6,6,6,5,11,7,5,6,5,5,6,10,5,5,5,5,8,7,8,8,10,11,11,12,12,12,
    13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,
    13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,
    13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,
    13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,13,
]
_CH_CODE = [
    0x0490,0x0FE0,0x07E0,0x0BE0,0x03E0,0x0DE0,0x05E0,0x09E0,0x01E0,0x00B8,0x0062,0x0EE0,0x06E0,0x0022,0x0AE0,0x02E0,
    0x0CE0,0x04E0,0x08E0,0x00E0,0x0F60,0x0760,0x0B60,0x0360,0x0D60,0x0560,0x1240,0x0960,0x0160,0x0E60,0x0660,0x0A60,
    0x000F,0x0250,0x0038,0x0260,0x0050,0x0C60,0x0390,0x00D8,0x0042,0x0002,0x0058,0x01B0,0x007C,0x0029,0x003C,0x0098,
    0x005C,0x0009,0x001C,0x006C,0x002C,0x004C,0x0018,0x000C,0x0074,0x00E8,0x0068,0x0460,0x0090,0x0034,0x00B0,0x0710,
    0x0860,0x0031,0x0054,0x0011,0x0021,0x0017,0x0014,0x00A8,0x0028,0x0001,0x0310,0x0130,0x003E,0x0064,0x001E,0x002E,
    0x0024,0x0510,0x000E,0x0036,0x0016,0x0044,0x0030,0x00C8,0x01D0,0x00D0,0x0110,0x0048,0x0610,0x0150,0x0060,0x0088,
    0x0FA0,0x0007,0x0026,0x0006,0x003A,0x001B,0x001A,0x002A,0x000A,0x000B,0x0210,0x0004,0x0013,0x0032,0x0003,0x001D,
    0x0012,0x0190,0x000D,0x0015,0x0005,0x0019,0x0008,0x0078,0x00F0,0x0070,0x0290,0x0410,0x0010,0x07A0,0x0BA0,0x03A0,
    0x0240,0x1C40,0x0C40,0x1440,0x0440,0x1840,0x0840,0x1040,0x0040,0x1F80,0x0F80,0x1780,0x0780,0x1B80,0x0B80,0x1380,
    0x0380,0x1D80,0x0D80,0x1580,0x0580,0x1980,0x0980,0x1180,0x0180,0x1E80,0x0E80,0x1680,0x0680,0x1A80,0x0A80,0x1280,
    0x0280,0x1C80,0x0C80,0x1480,0x0480,0x1880,0x0880,0x1080,0x0080,0x1F00,0x0F00,0x1700,0x0700,0x1B00,0x0B00,0x1300,
    0x0300,0x1D00,0x0D00,0x1500,0x0500,0x1900,0x0900,0x1100,0x0100,0x1E00,0x0E00,0x1600,0x0600,0x1A00,0x0A00,0x1200,
    0x0200,0x1C00,0x0C00,0x1400,0x0400,0x1800,0x0800,0x1000,0x0000,0x1FC0,0x0FC0,0x17C0,0x07C0,0x1BC0,0x0BC0,0x13C0,
    0x03C0,0x1DC0,0x0DC0,0x15C0,0x05C0,0x19C0,0x09C0,0x11C0,0x01C0,0x1EC0,0x0EC0,0x16C0,0x06C0,0x1AC0,0x0AC0,0x12C0,
    0x02C0,0x1CC0,0x0CC0,0x14C0,0x04C0,0x18C0,0x08C0,0x10C0,0x00C0,0x1F40,0x0F40,0x1740,0x0740,0x1B40,0x0B40,0x1340,
    0x0340,0x1D40,0x0D40,0x1540,0x0540,0x1940,0x0940,0x1140,0x0140,0x1E40,0x0E40,0x1640,0x0640,0x1A40,0x0A40,0x1240,
]

def _make_decode_table(bits: list[int], codes: list[int], table_bits: int) -> list[int]:
    tbl = [0] * (1 << table_bits)
    for i, (b, c) in enumerate(zip(bits, codes)):
        step = 1 << b
        for idx in range(c, 1 << table_bits, step):
            tbl[idx] = i
    return tbl

_LEN_TBL = _make_decode_table(_LEN_BITS, _LEN_CODE, 7)
_DIST_TBL = _make_decode_table(_DIST_BITS, _DIST_CODE, 8)
_CH_TBL = _make_decode_table(_CH_BITS, _CH_CODE, 13)

def pkware_explode(buf: bytes) -> bytes:
    comp_type, dict_bits = buf[0], buf[1]
    if comp_type not in (0, 1) or dict_bits not in (4, 5, 6):
        raise ValueError(f"invalid PKWARE DCL header: type={comp_type}, dict={dict_bits}")
    pos = 2
    bit_buf = buf[pos] if pos < len(buf) else 0
    pos += 1
    extra_bits = 8

    def waste(n: int) -> None:
        nonlocal bit_buf, extra_bits, pos
        if n <= extra_bits:
            bit_buf >>= n
            extra_bits -= n
        else:
            bit_buf >>= extra_bits
            rem = n - extra_bits
            nxt = buf[pos] if pos < len(buf) else 0
            pos += 1
            bit_buf = (nxt >> rem)
            extra_bits = 8 - rem

    def need(n: int) -> int:
        nonlocal bit_buf, extra_bits, pos
        while extra_bits < n:
            nxt = buf[pos] if pos < len(buf) else 0
            pos += 1
            bit_buf |= nxt << extra_bits
            extra_bits += 8
        return bit_buf & ((1 << n) - 1)

    out = bytearray()
    dist_mask = (1 << dict_bits) - 1
    while True:
        flag = need(1)
        waste(1)
        if flag == 0:
            if comp_type == 0:
                ch = need(8)
                waste(8)
            else:
                v = _CH_TBL[need(13)]
                waste(_CH_BITS[v])
                ch = v
            out.append(ch)
        else:
            li = _LEN_TBL[need(7)]
            waste(_LEN_BITS[li])
            eb = _EX_LEN_BITS[li]
            extra = need(eb) if eb else 0
            if eb:
                waste(eb)
            length = _LEN_BASE[li] + extra + 2
            if length == 519:
                break
            di = _DIST_TBL[need(8)]
            waste(_DIST_BITS[di])
            if length == 2:
                d_extra = need(2)
                waste(2)
                dist = (di << 2) | d_extra
            else:
                d_extra = need(dict_bits)
                waste(dict_bits)
                dist = (di << dict_bits) | d_extra
            dist += 1
            src = len(out) - dist
            for _ in range(length):
                out.append(out[src] if src >= 0 else 0)
                src += 1
    return bytes(out)

@dataclass(frozen=True)
class Block:
    pos: int
    csize: int
    fsize: int
    flags: int

class MPQArchive:
    def __init__(self, raw: bytes, path: str | None = None):
        self.raw = raw
        self.path = path
        self.offset = self._find_header()
        (_, self.archive_size, self.format_version, shift, hash_pos, block_pos,
         hash_n, block_n) = struct.unpack_from("<IIHHIIII", raw, self.offset + 4)
        self.sector_size = 512 << (shift & 0x1F)
        hr = decrypt(raw[self.offset + hash_pos : self.offset + hash_pos + hash_n * 16],
                     hash_string("(hash table)", HASH_KEY))
        br = decrypt(raw[self.offset + block_pos : self.offset + block_pos + block_n * 16],
                     hash_string("(block table)", HASH_KEY))
        self.hashes = [struct.unpack_from("<IIHHI", hr, i * 16) for i in range(hash_n)]
        self.blocks = [Block(*struct.unpack_from("<IIII", br, i * 16)) for i in range(block_n)]

    @classmethod
    def open(cls, path: str | Path) -> "MPQArchive":
        return cls(Path(path).read_bytes(), str(path))

    @property
    def prefix(self) -> bytes:
        return self.raw[:self.offset]

    def find_block_index(self, name: str) -> int | None:
        n = len(self.hashes)
        ha, hb = hash_string(name, HASH_A), hash_string(name, HASH_B)
        start = hash_string(name, HASH_OFFSET) % n
        for k in range(n):
            a, b, _, _, bi = self.hashes[(start + k) % n]
            if bi == HASH_EMPTY:
                break
            if a == ha and b == hb and bi < len(self.blocks) and (self.blocks[bi].flags & F_EXISTS):
                return bi
        # Fallback full scan
        for a, b, _, _, bi in self.hashes:
            if a == ha and b == hb and bi < len(self.blocks) and (self.blocks[bi].flags & F_EXISTS):
                return bi
        return None

    def _decompress(self, buf: bytes, expect: int, flags: int) -> bytes:
        if (flags & F_IMPLODE) and not (flags & F_COMPRESS):
            return pkware_explode(buf)
        mask, payload = buf[0], buf[1:]
        if mask & 0x10:
            payload = bz2.decompress(payload)
        if mask & 0x02:
            payload = zlib.decompress(payload)
        if mask & 0x08:
            payload = pkware_explode(payload)
        if mask & ~0x1A:
            raise ValueError(f"unsupported MPQ compression mask 0x{mask:02x}")
        return payload

    def read(self, name: str) -> bytes | None:
        bi = self.find_block_index(name)
        if bi is None:
            return None
        blk = self.blocks[bi]
        if blk.fsize == 0:
            return b""
        start = self.offset + blk.pos
        key = file_key(name, blk.pos, blk.fsize, bool(blk.flags & F_FIX_KEY)) if (blk.flags & F_ENCRYPTED) else None
        comp = bool(blk.flags & (F_COMPRESS | F_IMPLODE))
        if blk.flags & F_SINGLE_UNIT:
            data = self.raw[start : start + blk.csize]
            if key is not None:
                data = decrypt(data, key)
            if comp and blk.csize < blk.fsize:
                data = self._decompress(data, blk.fsize, blk.flags)
            return data[:blk.fsize]
        ss = self.sector_size
        n = (blk.fsize + ss - 1) // ss
        if comp:
            tbl = self.raw[start : start + (n + 1) * 4]
            if key is not None:
                tbl = decrypt(tbl, (key - 1) & M32)
            offs = struct.unpack(f"<{n + 1}I", tbl)
        else:
            offs = [i * ss for i in range(n)] + [blk.fsize]
        out = []
        for i in range(n):
            expect = min(ss, blk.fsize - i * ss)
            chunk = self.raw[start + offs[i] : start + offs[i + 1]]
            if key is not None:
                chunk = decrypt(chunk, (key + i) & M32)
            if comp and len(chunk) < expect:
                chunk = self._decompress(chunk, expect, blk.flags)
            out.append(chunk[:expect])
        return b"".join(out)

    def listfile(self) -> list[str]:
        raw = self.read("(listfile)") or b""
        return [line.strip() for line in raw.decode("utf-8", "replace").replace(";", "\n").splitlines() if line.strip()]

    def _find_header(self) -> int:
        for off in range(0, len(self.raw) - 31, 0x200):
            magic = self.raw[off : off + 4]
            if magic == b"MPQ\x1b":
                real = off + struct.unpack_from("<I", self.raw, off + 8)[0]
                if self.raw[real : real + 4] == b"MPQ\x1a":
                    return real
            if magic == b"MPQ\x1a":
                return off
        raise ValueError("No MPQ header found")


def update_hm3w_title(prefix: bytes, new_title: str) -> bytes:
    if len(prefix) != 512 or prefix[:4] != b"HM3W":
        return prefix
    end = prefix.index(b"\x00", 8)
    flags, maxp = struct.unpack_from("<II", prefix, end + 1)
    title_bytes = new_title.encode("utf-8") + b"\x00"
    if 8 + len(title_bytes) + 8 > 512:
        raise ValueError(
            f"HM3W map title too long ({len(title_bytes) - 1} UTF-8 bytes; max 495)"
        )
    new_prefix = bytearray(512)
    new_prefix[0:8] = prefix[0:8]
    p = 8
    new_prefix[p : p + len(title_bytes)] = title_bytes
    p += len(title_bytes)
    struct.pack_into("<II", new_prefix, p, flags, maxp)
    return bytes(new_prefix)


def write_w3x(files: dict[str, bytes], prefix: bytes, sector_size: int = 4096) -> bytes:
    names = [n for n in files if n not in ("(listfile)", "(attributes)")]
    total_files = len(names) + 2
    hash_size = max(16, 1 << (total_files * 2 - 1).bit_length())
    body = bytearray(32)
    blocks: list[tuple[int, int, int, int]] = []
    crcs: list[int] = []
    empty_slot = struct.pack("<IIHHI", M32, M32, 0xFFFF, 0xFFFF, HASH_EMPTY)
    slots: list[bytes | None] = [None] * hash_size

    def store(name: str, data: bytes, encrypted: bool) -> None:
        pos = len(body)
        if not data:
            stored, flags = b"", F_EXISTS
        else:
            n = (len(data) + sector_size - 1) // sector_size
            sectors = []
            for i in range(n):
                raw_sec = data[i * sector_size : (i + 1) * sector_size]
                z = zlib.compress(raw_sec, 9)
                sectors.append(b"\x02" + z if len(z) + 1 < len(raw_sec) else raw_sec)
            offs = [(n + 1) * 4]
            for s in sectors:
                offs.append(offs[-1] + len(s))
            tbl = struct.pack(f"<{n + 1}I", *offs)
            flags = F_EXISTS | F_COMPRESS
            if encrypted:
                k = file_key(name, pos, len(data), fix_key=True)
                tbl = encrypt(tbl, (k - 1) & M32)
                sectors = [encrypt(s, (k + i) & M32) for i, s in enumerate(sectors)]
                flags |= F_ENCRYPTED | F_FIX_KEY
            stored = tbl + b"".join(sectors)
        body.extend(stored)
        idx = hash_string(name, HASH_OFFSET) % hash_size
        while slots[idx] is not None:
            idx = (idx + 1) % hash_size
        slots[idx] = struct.pack("<IIHHI", hash_string(name, HASH_A), hash_string(name, HASH_B), 0, 0, len(blocks))
        blocks.append((pos, len(stored), len(data), flags))
        crcs.append(zlib.crc32(data))

    for nm in names:
        store(nm, files[nm], encrypted=False)
    listfile_bytes = "".join(nm + "\r\n" for nm in names).encode("utf-8")
    store("(listfile)", listfile_bytes, encrypted=True)
    attr_bytes = struct.pack(f"<II{len(crcs) + 1}I", 100, 1, *crcs, 0)
    store("(attributes)", attr_bytes, encrypted=True)

    hash_pos = len(body)
    body.extend(encrypt(b"".join(s if s is not None else empty_slot for s in slots),
                        hash_string("(hash table)", HASH_KEY)))
    block_pos = len(body)
    body.extend(encrypt(b"".join(struct.pack("<4I", *b) for b in blocks),
                        hash_string("(block table)", HASH_KEY)))
    shift = sector_size.bit_length() - 10
    struct.pack_into("<4sIIHHIIII", body, 0, b"MPQ\x1a", 32, len(body), 0, shift,
                     hash_pos, block_pos, hash_size, len(blocks))
    return prefix + bytes(body)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
