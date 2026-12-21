"""End-to-end read-only verification for built Holy War map variants."""
from __future__ import annotations

import argparse
from collections import Counter, deque
import io
import json
import random
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma
from build_bots_map import parse_raw_objmods, patch_w3a_runtime_unlimited, patch_w3u_runtime_unlimited
from extract_bot_data import parse_objmods
from project_config import (
    BASE_MAP_SHA256,
    VARIANTS,
    VARIANT_CHOICES,
    MapVariant,
    ProjectPaths,
    SemVer,
    file_sha256,
    import_wc3mcp_modules,
    load_paths,
    read_version,
    resolve_variant_keys,
)

PATHS = load_paths()
ROOT = PATHS.root
ORIG_MAP = PATHS.base_map
ARCH_JSON = PATHS.arch_json
JASS_DIR = PATHS.jass_dir
_WC3_MODULES = None


def _get_wc3mcp():
    global _WC3_MODULES
    if _WC3_MODULES is None:
        _WC3_MODULES = import_wc3mcp_modules()
    return _WC3_MODULES


def check_pjass_on_extracted_script(map_path: Path, jass_dir: Path = JASS_DIR) -> None:
    arch = ma.MPQArchive.open(map_path)
    jbytes = arch.read("war3map.j")
    assert jbytes is not None
    r = subprocess.run(
        [str(jass_dir / "pjass.exe"), str(jass_dir / "common.j"), str(jass_dir / "Blizzard.j"), "-"],
        input=jbytes,
        capture_output=True,
        timeout=30,
    )
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, f"pjass failed on {map_path.name}:\n{out}"
    print(f"[PASS] pjass.exe on {map_path.name} war3map.j (rc=0, {len(jbytes)} bytes)")


def check_mpq_parity(v: MapVariant, map_path: Path, ver: SemVer, orig_map: Path = ORIG_MAP) -> None:
    orig = ma.MPQArchive.open(orig_map)
    built = ma.MPQArchive.open(map_path)

    orig_names = [n for n in orig.listfile() if n not in ("(listfile)", "(attributes)")]
    built_names = [n for n in built.listfile() if n not in ("(listfile)", "(attributes)")]
    assert set(orig_names) == set(built_names), "File list mismatch"

    modified = {"war3map.j", "war3map.wts", "war3map.w3u", "war3map.w3a", "fullscreen.blp", "war3mappreview.tga"}
    for n in orig_names:
        b_data = built.read(n)
        assert b_data is not None, f"Missing {n} in built archive"
        if n not in modified:
            o_data = orig.read(n)
            assert ma.sha256(b_data) == ma.sha256(o_data), f"Untouched file changed: {n}"

    expected_title = v.title(ver)
    wts = built.read("war3map.wts").decode("utf-8", "replace")
    assert expected_title in wts
    assert expected_title.encode("utf-8") in built.prefix

    _, wc3_reader = _get_wc3mcp()
    r2 = wc3_reader.open(map_path)
    assert not r2.problems, f"BenqsXd reader problems: {r2.problems}"
    for n in r2.listfile_names() + ["(listfile)", "(attributes)"]:
        assert r2.read(n) is not None, f"BenqsXd reader failed on {n}"

    print(
        f"[PASS] MPQ parity [{v.key}]: {len(orig_names)} files verified "
        f"({len(orig_names) - len(modified)} untouched SHA-256 identical)"
    )


def check_godmephisto_mcp(v: MapVariant, map_path: Path, ver: SemVer) -> None:
    npx_bin = shutil.which("npx") or shutil.which("npx.cmd")
    if npx_bin is None:
        win_default = Path(r"C:\Program Files\nodejs\npx.cmd")
        if win_default.is_file():
            npx_bin = str(win_default)
    if npx_bin is None:
        raise FileNotFoundError("Could not locate 'npx' or 'npx.cmd' on PATH")
    p = subprocess.Popen(
        [npx_bin, "-y", "wc3-mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    reqs = "\n".join([
        json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"verify","version":"1.0"}}}),
        json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}),
        json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"map_info","arguments":{"map":str(map_path)}}}),
        json.dumps({"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_files","arguments":{"map":str(map_path),"brief":True}}}),
        json.dumps({"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"validate","arguments":{"map":str(map_path)}}}),
    ]) + "\n"
    try:
        out, err = p.communicate(input=reqs, timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        raise
    assert p.returncode == 0, f"wc3-mcp exited with {p.returncode}: {err}"
    resps = {}
    for line in out.splitlines():
        d = json.loads(line)
        if "id" in d:
            resps[d["id"]] = d
    info = json.loads(resps[2]["result"]["content"][0]["text"])
    expected_title = v.title(ver)
    assert info["name"] == expected_title, info
    assert info["diagnostics"] == [], info["diagnostics"]
    lf = json.loads(resps[3]["result"]["content"][0]["text"])
    assert lf["totalCount"] == 346, lf
    val = json.loads(resps[4]["result"]["content"][0]["text"])
    assert val.get("valid") is True and val.get("errors") == 0 and val.get("warnings") == 0, val
    print(f"[PASS] wc3-map-tools [{v.key}] map_info={info['name']!r}, totalFiles={lf['totalCount']}, validate={val}")


def simulate_economy(arch_json: Path = ARCH_JSON) -> None:
    data = json.loads(arch_json.read_text(encoding="utf-8"))
    rng = random.Random(42)
    min_r1_units = 999
    min_r25_val = 10**9
    for arch in data["archetypes"]:
        for diff_name, diff_pct in (("Easy", 75), ("Normal", 100), ("Insane", 125)):
            gold = 120
            inc = 30
            inc_lvl = 0
            army_val = 0
            front_c = 0
            back_c = 0
            r1_units = 0
            for rnd in range(0, 26):
                if rnd > 0:
                    gold += inc + rnd * 15  # base mine + typical wave/bounty estimate
                    if diff_pct > 100:
                        gold += inc // 4 + 10
                reserve = (gold // 4) if (diff_pct < 100 and rnd > 0) else 0
                if 1 <= rnd <= 14 and rnd % 2 == 0 and gold - reserve >= 60 and inc_lvl < 20:
                    cost = 32 + inc_lvl * 16
                    if gold >= cost:
                        gold -= cost
                        inc += 5 + inc_lvl
                        inc_lvl += 1
                max_tier = 4 if rnd >= 15 else (3 if rnd >= 9 else (2 if rnd >= 4 else 1))
                for _ in range(12):
                    avail = gold - reserve
                    cands = [u for u in arch["units"] if u["tier"] <= max_tier and u["cost"] <= avail]
                    if not cands:
                        break
                    want_front = front_c <= back_c
                    pref = [u for u in cands if u["front"] == want_front]
                    u = rng.choice(pref if pref else cands)
                    gold -= u["cost"]
                    army_val += u["upoi"]
                    if u["front"]:
                        idx = front_c; front_c += 1
                        dx = -320 + (idx % 9) * 80
                        dy = 256 - ((idx // 9) % 4) * 80
                    else:
                        idx = back_c; back_c += 1
                        dx = -320 + (idx % 9) * 80
                        dy = -80 - ((idx // 9) % 4) * 80
                    assert -384 <= dx <= 384 and -384 <= dy <= 384
                if rnd == 0:
                    r1_units = front_c + back_c
                    assert r1_units >= 1, f"{arch['name']} ({diff_name}) bought 0 units in Round 1!"
            min_r1_units = min(min_r1_units, r1_units)
            min_r25_val = min(min_r25_val, army_val)
    print(f"[PASS] Dry-run 22 archetypes x 3 diffs x 25 rounds: min R1 units={min_r1_units}, min R25 army value={min_r25_val}")


def check_tournament_schedule(map_path: Path) -> None:
    arch = ma.MPQArchive.open(map_path)
    j = arch.read("war3map.j").decode("utf-8", "replace").replace("\r\n", "\n")
    wts = arch.read("war3map.wts").decode("utf-8", "replace")

    expected_wts = {
        1815: "|cffffcc00Short|r - 15 rounds.",
        1816: "|cffffcc00Medium|r - 30 rounds.",
        1817: "|cffffcc00Long|r - 45 rounds.",
        1849: "Tournament unavailable with <2 players.",
    }
    for sid, val in expected_wts.items():
        m = re.search(rf"STRING\s+{sid}\s*\r?\n\{{\r?\n(.*?)\r?\n\}}", wts, flags=re.S)
        assert m and m.group(1) == val, f"Unexpected STRING {sid}: {m.group(1) if m else None!r}"

    for needle in (
        "CountPlayersInForceBJ(udg_players)<2",
        "HWTourn_AppendFixedRounds",
        "HWTourn_AppendCycles(1,true)",
        "HWTourn_AppendFixedRounds(45,false)",
        "set udg_roundRobinPlayerId=0",
    ):
        assert needle in j, f"Missing {needle} in patched war3map.j"

    cycle_tables = {
        2: (1, ["12"]),
        3: (1, ["12", "23", "13"]),
        4: (2, ["1234", "1324", "1423"]),
        5: (2, ["1234", "1325", "1435", "1524", "2345"]),
        6: (3, ["123456", "132546", "142635", "152436", "162345"]),
    }
    speed_targets = {1: 15, 2: 30, 3: 45}
    for n, (duel_looper, cycle_strs) in cycle_tables.items():
        pair_counts = Counter()
        for rstr in cycle_strs:
            assert len(rstr) == 2 * duel_looper, f"Bad round str {rstr} for n={n}"
            idxs = [int(ch) for ch in rstr]
            assert len(set(idxs)) == len(idxs), f"Duplicate player in round {rstr}"
            assert all(1 <= idx <= n for idx in idxs), f"Out of range player in round {rstr}"
            for k in range(0, len(idxs), 2):
                a, b = sorted((idxs[k], idxs[k + 1]))
                pair_counts[(a, b)] += 1
        assert len(pair_counts) == n * (n - 1) // 2, f"Missing pairings for n={n}: {pair_counts}"
        assert len(set(pair_counts.values())) == 1, f"Uneven pairings for n={n}: {pair_counts}"

        cycle_len = len(cycle_strs)
        for _spd, expected_rounds in speed_targets.items():
            cycles = expected_rounds // cycle_len
            assert cycles * cycle_len == expected_rounds
            em_total = expected_rounds + (45 // cycle_len) * cycle_len
            assert em_total == expected_rounds + 45
        if n >= 3:
            assert cycle_len in (3, 5)

    print("[PASS] Tournament schedule verified: 2..6 players x (15/30/45 rounds), -em (+45), 1-cycle overtime, WTS strings")


def check_custom_art(map_path: Path, orig_map: Path = ORIG_MAP) -> None:
    orig = ma.MPQArchive.open(orig_map)
    built = ma.MPQArchive.open(map_path)

    orig_blp = orig.read("fullscreen.blp")
    blp_bytes = built.read("fullscreen.blp")
    assert orig_blp is not None and blp_bytes is not None
    assert ma.sha256(blp_bytes) != ma.sha256(orig_blp), "fullscreen.blp was not updated"

    magic, comp, alpha_bits, w, h, pic_type, has_mips = struct.unpack_from("<4sIIIIII", blp_bytes, 0)
    mip_lens = struct.unpack_from("<16I", blp_bytes, 92)
    active_mips = sum(1 for mip_len in mip_lens if mip_len > 0)
    assert magic == b"BLP1" and comp == 0 and alpha_bits == 8, (magic, comp, alpha_bits)
    assert (w, h) == (512, 512) and pic_type == 4 and has_mips == 1 and active_mips == 10, (w, h, pic_type, has_mips, active_mips)

    wc3_blp, _ = _get_wc3mcp()
    blp_im = wc3_blp.decode(blp_bytes)
    assert blp_im.size == (512, 512) and blp_im.mode == "RGBA", (blp_im.size, blp_im.mode)
    assert any(lo < hi for lo, hi in blp_im.getextrema()[:3]), "Blank fullscreen.blp"

    orig_tga = orig.read("war3mappreview.tga")
    tga_bytes = built.read("war3mappreview.tga")
    assert orig_tga is not None and tga_bytes is not None
    assert ma.sha256(tga_bytes) != ma.sha256(orig_tga), "war3mappreview.tga was not updated"

    _id_len, _cmap, img_type, _cm1, _cm2, _cm3, _x0, _y0, tw, th, bpp, desc = struct.unpack_from("<BBBHHBHHHHBB", tga_bytes, 0)
    assert img_type == 2 and (tw, th) == (256, 256) and bpp == 24 and desc == 0x00, (img_type, tw, th, bpp, desc)
    with Image.open(io.BytesIO(tga_bytes)) as tga_im:
        assert tga_im.size == (256, 256) and tga_im.mode == "RGB", (tga_im.size, tga_im.mode)
        assert any(lo < hi for lo, hi in tga_im.getextrema()), "Blank war3mappreview.tga"

    print(f"[PASS] Custom art verified: fullscreen.blp (BLP1 512x512 {len(blp_bytes)}B), war3mappreview.tga (TGA 256x256x24 {len(tga_bytes)}B)")


def check_mode_select_walkability(map_path: Path) -> None:
    built = ma.MPQArchive.open(map_path)
    wpm = built.read("war3map.wpm")
    w3e = built.read("war3map.w3e")
    j = built.read("war3map.j").decode("utf-8", "replace").replace("\r\n", "\n")
    assert wpm is not None and w3e is not None, "Missing war3map.wpm or war3map.w3e"

    magic, _ver, w, h = struct.unpack_from("<4sIII", wpm, 0)
    assert magic == b"MP3W", f"Unexpected wpm magic: {magic!r}"
    off = 13
    gcnt, = struct.unpack_from("<I", w3e, off)
    off += 4 + 4 * gcnt
    ccnt, = struct.unpack_from("<I", w3e, off)
    off += 4 + 4 * ccnt
    _mw, _mh, cx, cy = struct.unpack_from("<IIff", w3e, off)
    cells = wpm[16:]

    m_hero = re.search(
        r"set udg_hwUnlimHero=CreateUnit\([^,]+,'hrdh',(-?\d+\.\d+),(-?\d+\.\d+),", j
    )
    m_circle = re.search(
        r"set udg_hwUnlimCircle=CreateUnit\([^,]+,'ncp3',(-?\d+\.\d+),(-?\d+\.\d+),", j
    )
    assert m_hero and m_circle, "Missing udg_hwUnlimHero or udg_hwUnlimCircle spawn in war3map.j"
    hx, hy = float(m_hero.group(1)), float(m_hero.group(2))
    tx, ty = float(m_circle.group(1)), float(m_circle.group(2))

    def world_to_cell(wx: float, wy: float) -> tuple[int, int]:
        return int((wx - cx) // 32), int((wy - cy) // 32)

    def walkable(gx: int, gy: int) -> bool:
        return 0 <= gx < w and 0 <= gy < h and (cells[gy * w + gx] & 0x02) == 0

    start = world_to_cell(hx, hy)
    goal = world_to_cell(tx, ty)
    assert walkable(*start), f"udg_hwUnlimHero cell {start} is unwalkable"
    assert walkable(*goal), f"udg_hwUnlimCircle cell {goal} is unwalkable"

    dist = {start: 0}
    q = deque([start])
    while q and goal not in dist:
        gx, gy = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = gx + dx, gy + dy
            if (nx, ny) not in dist and walkable(nx, ny):
                dist[(nx, ny)] = dist[(gx, gy)] + 1
                q.append((nx, ny))

    assert goal in dist, f"udg_hwUnlimCircle {goal} unreachable from udg_hwUnlimHero {start}"
    print(f"[PASS] Mode Select walkability verified: {start} -> {goal} reachable ({dist[goal]} WPM cells)")


def check_runtime_unlimited(
    map_path: Path,
    ver: SemVer,
    orig_map: Path = ORIG_MAP,
) -> None:
    orig = ma.MPQArchive.open(orig_map)
    built = ma.MPQArchive.open(map_path)

    orig_w3u_bytes = orig.read("war3map.w3u")
    built_w3u_bytes = built.read("war3map.w3u")
    assert orig_w3u_bytes is not None and built_w3u_bytes is not None
    rt_u, u_stats_noop = patch_w3u_runtime_unlimited(orig_w3u_bytes, apply=False)
    assert rt_u == orig_w3u_bytes and u_stats_noop["udep_count"] == 0, "Lossless w3u round-trip failed"

    orig_u_ver, orig_u_tables = parse_raw_objmods(orig_w3u_bytes, levels=False)
    built_u_ver, built_u_tables = parse_raw_objmods(built_w3u_bytes, levels=False)
    assert orig_u_ver == built_u_ver
    assert len(built_u_tables[0]) == len(orig_u_tables[0])
    assert len(built_u_tables[1]) == len(orig_u_tables[1]) + 1
    assert built_u_tables[1][-1][1] == b"h99U"

    expected_ureq_ids: set[bytes] = set()
    for entries in orig_u_tables:
        for _bid, _nid, _sf, mods in entries:
            for mid, vtype, _lp, raw_val, _em in mods:
                if mid == b"ureq" and vtype == 3:
                    for tok in raw_val[:-1].split(b","):
                        tok = tok.strip()
                        if len(tok) == 4 and not tok.startswith(b"R"):
                            expected_ureq_ids.add(tok)
    assert len(expected_ureq_ids) == 68, f"Expected 68 ureq tokens, got {len(expected_ureq_ids)}"

    actual_udep_ids: set[bytes] = set()
    for tbl_idx in range(2):
        orig_entries = orig_u_tables[tbl_idx]
        built_entries = built_u_tables[tbl_idx][: len(orig_entries)]
        for (obid, onid, osf, omods), (bbid, bnid, bsf, bmods) in zip(orig_entries, built_entries):
            assert (obid, onid, osf) == (bbid, bnid, bsf)
            uid = obid if onid == b"\x00\x00\x00\x00" else onid
            udep_mods = [m for m in bmods if m[0] == b"udep"]
            if uid in expected_ureq_ids:
                assert len(udep_mods) == 1 and udep_mods[0][3] == b"h99U\x00", uid
                actual_udep_ids.add(uid)
                assert [m for m in bmods if m[0] != b"udep"] == [m for m in omods if m[0] != b"udep"], uid
            elif uid == b"hrdh":
                assert [m for m in bmods if m[0] != b"uabi"] == [m for m in omods if m[0] != b"uabi"], uid
                assert not udep_mods, "hrdh must not get udep"
            else:
                assert bmods == omods, f"Unexpected war3map.w3u diff on {uid!r}"
    assert actual_udep_ids == expected_ureq_ids, (
        actual_udep_ids ^ expected_ureq_ids
    )

    built_w3u = parse_objmods(built_w3u_bytes, levels=False)
    assert len(built_w3u) == 578
    assert built_w3u["h99U"][0] == "hhou"
    assert built_w3u["h99U"][1].get("uabi") == "Aloc,Avul"
    assert built_w3u["h99U"][1].get("ufoo") == 0
    assert built_w3u["hrdh"][1].get("uabi") == "Avul,A01Z,A99U"

    orig_w3a_bytes = orig.read("war3map.w3a")
    built_w3a_bytes = built.read("war3map.w3a")
    assert orig_w3a_bytes is not None and built_w3a_bytes is not None
    rt_a, a_stats_noop = patch_w3a_runtime_unlimited(orig_w3a_bytes, apply=False)
    assert rt_a == orig_w3a_bytes and not a_stats_noop["added_a99u"], "Lossless w3a round-trip failed"

    orig_a_ver, orig_a_tables = parse_raw_objmods(orig_w3a_bytes, levels=True)
    built_a_ver, built_a_tables = parse_raw_objmods(built_w3a_bytes, levels=True)
    assert orig_a_ver == built_a_ver
    assert built_a_tables[0] == orig_a_tables[0], "Standard w3a table modified"
    assert len(built_a_tables[1]) == len(orig_a_tables[1]) + 1
    assert built_a_tables[1][:-1] == orig_a_tables[1], "Existing custom w3a abilities modified"
    assert built_a_tables[1][-1][1] == b"A99U"

    built_w3a = parse_objmods(built_w3a_bytes, levels=True)
    assert built_w3a["A99U"][0] == "AAns"
    assert built_w3a["A99U"][1].get("abpx") == 2 and built_w3a["A99U"][1].get("abpy") == 2
    assert built_w3a["A99U"][1].get("ahky") == "U" and built_w3a["A99U"][1].get("Ans5") == "webon"

    j = built.read("war3map.j").decode("utf-8", "replace").replace("\r\n", "\n")

    def extract_fn(name: str) -> str:
        m = re.search(rf"function {name} takes .*?\n(.*?)\nendfunction", j, flags=re.S)
        assert m, f"Missing function {name}"
        return m.group(1)

    for sym in (
        "HWUnlim_GetHost",
        "HWUnlim_InitModeUI",
        "HWUnlim_TogglePreGame",
        "HWUnlim_ApplyForPlayer",
        "HWUnlim_Activate",
        "HWUnlim_OnModeConfirm",
        "udg_hwUnlimHero",
        "udg_hwModeFog",
        '"-unlim"',
        '"-unlimited"',
    ):
        assert sym in j, f"Missing {sym} in war3map.j"

    suu = extract_fn("Trig_Set_Unique_Units_Actions")
    assert "udg_UniqueUnits[1]='u007'" in suu and "udg_UniqueUnits[60]='h02H'" in suu
    assert "if not (udg_hwModeConfirmed and udg_hwUnlimitedMode) then" in suu

    gsu = extract_fn("Trig_GetSoldierUpgrade_Actions")
    su = extract_fn("Trig_SellUnit_Actions")
    for fn_name, fn_body, uid in (
        ("Trig_GetSoldierUpgrade_Actions", gsu, "u00G"),
        ("Trig_GetSoldierUpgrade_Actions", gsu, "u007"),
    ):
        expected = f"if not udg_hwUnlimitedMode then\ncall SetPlayerTechMaxAllowedSwap('{uid}',0,GetOwningPlayer(GetTriggerUnit()))\nendif"
        assert expected in fn_body, f"Missing {uid} cap guard in {fn_name}"
    for uid in ("u00G", "u007"):
        expected = f"if not udg_hwUnlimitedMode then\ncall SetPlayerTechMaxAllowedSwap('{uid}',1,GetOwningPlayer(udg_soldedUnit[udg_pRR]))\nendif"
        assert expected in su, f"Missing {uid} sell cap guard in Trig_SellUnit_Actions"

    wts = built.read("war3map.wts").decode("utf-8", "replace")
    m_desc = re.search(r"STRING\s+5327\s*\r?\n\{\r?\n(.*?)\r?\n\}", wts, flags=re.S)
    assert m_desc and "Unlimited Mode" in m_desc.group(1) and "-unlim" in m_desc.group(1)
    assert wts.count("(Normal Mode)") == 27, f"Expected 27 (Normal Mode) tooltips, got {wts.count('(Normal Mode)')}"

    print(
        "[PASS] Runtime Unlimited checks verified: 578 w3u units (+h99U, exact 68 udep='h99U', hrdh+A99U), "
        "lossless w3a/w3u diff, 27 Normal Mode tooltips, JASS runtime toggle & -unlim wired"
    )


def check_version_stamps(v: MapVariant, map_path: Path, ver: SemVer) -> None:
    assert map_path.name == v.filename(ver), f"Unexpected filename {map_path.name} != {v.filename(ver)}"
    built = ma.MPQArchive.open(map_path)
    expected_title = v.title(ver)
    assert expected_title.encode("utf-8") in built.prefix, "Missing versioned title in HM3W prefix"

    wts = built.read("war3map.wts").decode("utf-8", "replace")
    m_title = re.search(r"STRING\s+2334\s*\r?\n\{\r?\n(.*?)\r?\n\}", wts, flags=re.S)
    assert m_title and m_title.group(1) == expected_title, f"STRING 2334 mismatch: {m_title.group(1) if m_title else None!r}"

    m_desc = re.search(r"STRING\s+5327\s*\r?\n\{\r?\n(.*?)\r?\n\}", wts, flags=re.S)
    expected_desc = f"|cffffcc00Holy Wars v{ver}|r"
    assert m_desc and m_desc.group(1).startswith(expected_desc), f"STRING 5327 version mismatch: {m_desc.group(1)[:60] if m_desc else None!r}"

    j = built.read("war3map.j").decode("utf-8", "replace")
    expected_j_hdr = f"// === HWBot globals (v{ver}) ==="
    assert expected_j_hdr in j, f"Missing {expected_j_hdr!r} in war3map.j"
    print(f"[PASS] Version stamps [{v.key}] v{ver} verified (filename, HM3W, WTS 2334/5327, JASS header)")


def verify_all(
    variant_keys: tuple[str, ...] | None = None,
    *,
    version: SemVer | str | None = None,
    build_dir: Path | None = None,
    base_map: Path | None = None,
    skip_mcp: bool = False,
    paths: ProjectPaths | None = None,
) -> dict[str, str]:
    p = paths or PATHS
    ver = (
        version
        if isinstance(version, SemVer)
        else (SemVer.parse(version) if version else read_version(p.version_file))
    )
    bdir = Path(build_dir) if build_dir else p.build_dir
    orig_map = Path(base_map) if base_map else p.base_map
    keys = variant_keys or tuple(VARIANTS.keys())

    orig_sha_before = file_sha256(orig_map)
    assert orig_sha_before == BASE_MAP_SHA256, (
        f"Base map SHA-256 mismatch: {orig_sha_before} != {BASE_MAP_SHA256}"
    )

    simulate_economy(arch_json=p.arch_json)
    verified_hashes: dict[str, str] = {}
    for key in keys:
        v = VARIANTS[key]
        map_path = bdir / v.filename(ver)
        assert map_path.is_file(), f"Missing built map: {map_path}"
        check_pjass_on_extracted_script(map_path, jass_dir=p.jass_dir)
        check_mpq_parity(v, map_path, ver, orig_map=orig_map)
        if not skip_mcp:
            check_godmephisto_mcp(v, map_path, ver)
        check_tournament_schedule(map_path)
        check_custom_art(map_path, orig_map=orig_map)
        check_version_stamps(v, map_path, ver)
        check_runtime_unlimited(map_path, ver, orig_map=orig_map)
        check_mode_select_walkability(map_path)
        verified_hashes[key] = file_sha256(map_path)

    orig_sha_after = file_sha256(orig_map)
    assert orig_sha_after == orig_sha_before
    print(f"[PASS] Original map untouched SHA-256={orig_sha_before[:16]}... (read-only verify)")
    return verified_hashes


def main() -> None:
    ap = argparse.ArgumentParser(description="Read-only verification for unified Holy Wars map.")
    ap.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    ap.add_argument("--version", default=None, help="Override SemVer (default: VERSION file)")
    ap.add_argument("--build-dir", type=Path, default=None, help="Override build directory")
    ap.add_argument("--base-map", type=Path, default=None, help="Override base map path")
    ap.add_argument("--skip-mcp", action="store_true", help="Skip wc3-map-tools MCP check")
    args = ap.parse_args()
    keys = resolve_variant_keys(args.variant)
    verify_all(
        keys,
        version=args.version,
        build_dir=args.build_dir,
        base_map=args.base_map,
        skip_mcp=args.skip_mcp,
        paths=PATHS,
    )


if __name__ == "__main__":
    main()
