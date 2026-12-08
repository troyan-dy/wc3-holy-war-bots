"""Extract all 22 bot archetypes, unit stats, research costs, and icons from HolyWarAnniversaryFinal.w3x."""
from __future__ import annotations

import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma

DEFAULT_MAP = Path(r"C:\Users\Дмитрий\Documents\Warcraft III\Maps\Download\HolyWarAnniversaryFinal.w3x")
OUT_JSON = Path(__file__).resolve().parents[1] / "data" / "bot_archetypes.json"

# Standard WC3 base unit attack ranges (used only when w3u doesn't override ua1r)
BASE_RANGED_IDS = {
    "edot", "hmpr", "ohun", "odoc", "hsor", "hspt", "earc", "edry", "emtg",
    "ebal", "hrif", "hmtm", "hdhw", "hgry", "ospm", "oshm", "owyv", "ocat",
    "udoc", "unec", "uban", "ufro", "ugar", "umtw", "ucry", "nmgv", "nnrg",
    "nmyr", "nsnp", "nmrv", "nfsh", "nftr", "nsts",
}

def parse_objmods(data: bytes, levels: bool) -> dict[str, tuple[str, dict[str, object]]]:
    pos = 0
    def i32() -> int:
        nonlocal pos
        v, = struct.unpack_from("<i", data, pos); pos += 4; return v
    def f32() -> float:
        nonlocal pos
        v, = struct.unpack_from("<f", data, pos); pos += 4; return v
    def raw4() -> str:
        nonlocal pos
        s = data[pos : pos + 4].decode("latin1"); pos += 4; return s
    def cstr() -> str:
        nonlocal pos
        end = data.index(b"\x00", pos)
        s = data[pos:end].decode("utf-8", "replace"); pos = end + 1; return s

    ver = i32()
    assert ver in (2, 3), f"Unexpected objmods version {ver}"
    out: dict[str, tuple[str, dict[str, object]]] = {}
    for _table in range(2):
        cnt = i32()
        for _ in range(cnt):
            base_id = raw4()
            new_id = raw4()
            if ver >= 3:
                sets = i32()
                assert sets == 1, f"Unsupported set count {sets} on {base_id}/{new_id}"
                _set_flag = i32()
            mcnt = i32()
            props: dict[str, object] = {}
            for _ in range(mcnt):
                mid = raw4()
                vtype = i32()
                if levels:
                    _lvl = i32(); _ptr = i32()
                if vtype == 0:
                    val = i32()
                elif vtype in (1, 2):
                    val = f32()
                elif vtype == 3:
                    val = cstr()
                else:
                    raise ValueError(f"Unknown vtype {vtype}")
                _end = raw4()
                props[mid] = val
            uid = base_id if new_id == "\0\0\0\0" else new_id
            out[uid] = (base_id, props)
    return out


def extract(map_path: Path = DEFAULT_MAP, out_path: Path = OUT_JSON) -> dict:
    arch = ma.MPQArchive.open(map_path)
    j = arch.read("war3map.j").decode("utf-8", "replace")
    lines = j.splitlines()
    units = parse_objmods(arch.read("war3map.w3u"), levels=False)

    # Parse SetBot mapping
    setbot: dict[int, str] = {}
    in_sb = False
    for l in lines:
        if l.startswith("function Trig_SetBot_Actions "):
            in_sb = True
        elif l.strip() == "endfunction":
            in_sb = False
        elif in_sb:
            m = re.match(r"set udg_AddBot\[(\d+)\]=gg_trg_(\w+)", l.strip())
            if m:
                setbot[int(m.group(1))] = m.group(2)

    # Parse each test_bot_* Actions function
    funcs: dict[str, dict] = {}
    cur = None
    for l in lines:
        m = re.match(r"function Trig_(test_bot_\w+)_Actions ", l)
        if m:
            cur = m.group(1)
            funcs[cur] = {"units": [], "techs": [], "icon": None, "next": None}
        elif l.strip() == "endfunction":
            cur = None
        elif cur:
            mu = re.search(r"CreateNUnitsAtLoc\([^,]+,'([^']+)'", l)
            if mu:
                funcs[cur]["units"].append(mu.group(1))
            mt = re.search(r"SetPlayerTechResearchedSwap\('([^']+)'", l)
            if mt and mt.group(1) != "R000":
                funcs[cur]["techs"].append(mt.group(1))
            mi = re.search(r'MultiboardSetItemIconBJ\([^,]+,[^,]+,[^,]+,"([^"]+)"\)', l)
            if mi:
                funcs[cur]["icon"] = mi.group(1).replace("\\\\", "\\")
            mn = re.search(r"EnableTrigger\(gg_trg_(test_bot_\w+)\)", l)
            if mn:
                funcs[cur]["next"] = mn.group(1)

    archetypes = []
    for idx in sorted(setbot):
        root = setbot[idx]
        chain = []
        c = root
        while c and c in funcs:
            chain.append(c)
            c = funcs[c]["next"]

        unit_map: dict[str, dict] = {}
        techs_seen: list[str] = []
        icon = funcs[root]["icon"]

        for tier_raw, cname in enumerate(chain, start=1):
            tier = min(tier_raw, 4)  # Normalize 5-stage chains cleanly into Tiers 1..4
            for t in funcs[cname]["techs"]:
                if t not in techs_seen:
                    techs_seen.append(t)
            for uid in funcs[cname]["units"]:
                if uid in unit_map:
                    continue
                base_id, props = units[uid]
                upoi = int(props.get("upoi") or 50)
                ugol = props.get("ugol")
                cost = max(int(ugol) if ugol is not None else 0, upoi, 10)
                ua1r = props.get("ua1r")
                if ua1r is not None:
                    is_front = int(ua1r) <= 220
                else:
                    is_front = base_id not in BASE_RANGED_IDS
                if icon is None and isinstance(props.get("uico"), str):
                    icon = props["uico"]
                unit_map[uid] = {
                    "id": uid,
                    "tier": tier,
                    "cost": cost,
                    "upoi": upoi,
                    "front": is_front,
                }

        # Fallback icon from first unit's uico or standard icon
        if icon is None:
            for u in unit_map.values():
                _, p = units[u["id"]]
                if isinstance(p.get("uico"), str):
                    icon = p["uico"]
                    break
        if icon is None:
            icon = r"ReplaceableTextures\CommandButtons\BTNFootman.blp"

        # Sort units by tier ascending, then cost ascending; ensure cheap starter units (<=100g) are Tier 1
        for u in unit_map.values():
            if u["cost"] <= 100 and u["tier"] > 1:
                u["tier"] = 1
        unit_list = sorted(unit_map.values(), key=lambda x: (x["tier"], x["cost"], x["id"]))
        if len(unit_list) > 16:
            raise ValueError(f"Archetype {root} has {len(unit_list)} > 16 unique units")

        # Pick up to 3 primary combat techs (prefer Rhme/Rhra/Rhar/R002/R003/Rhpt)
        combat_techs = [t for t in techs_seen if t != "R000"][:3]

        archetypes.append({
            "index": idx,
            "name": root.replace("test_bot_", ""),
            "icon": icon,
            "techs": combat_techs,
            "units": unit_list,
        })

    payload = {"source_map": str(map_path), "archetypes": archetypes}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


if __name__ == "__main__":
    data = extract()
    print(f"Extracted {len(data['archetypes'])} archetypes to {OUT_JSON}")
    for a in data["archetypes"]:
        front = sum(1 for u in a["units"] if u["front"])
        back = len(a["units"]) - front
        tiers = sorted({u["tier"] for u in a["units"]})
        costs = [u["cost"] for u in a["units"]]
        print(
            f"  {a['index']:2d}. {a['name']:22s} | units={len(a['units']):2d} (F:{front} B:{back}) "
            f"| tiers={tiers} | cost={min(costs)}..{max(costs)} | techs={a['techs']} | icon={a['icon']}"
        )
