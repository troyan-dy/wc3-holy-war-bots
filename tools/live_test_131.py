"""Automated live runtime test + real screenshots of HolyWars_v*.w3x in WC3 1.31.1."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma
from project_config import find_built_map, load_paths

_PATHS = load_paths()
ROOT = _PATHS.root
TEST_MAP = _PATHS.build_dir / "_live_bot_test.w3x"


def get_build_map() -> Path:
    return find_built_map("bots", paths=_PATHS)
JASS_DIR = _PATHS.jass_dir
WC3_EXE = _PATHS.wc3_exe
WC3_DIR = WC3_EXE.parent.parent
CMD_DATA = _PATHS.wc3_custom_data
WC3_SHOTS = _PATHS.wc3_maps_dir.parent.parent / "Screenshots"
RESULT_FILE = CMD_DATA / "result.txt"
SHOT_MARKERS = [
    ("shot_base.txt", "wc3_bot_base.png"),
    ("shot_r1.txt", "wc3_r1_battle.png"),
    ("shot_duel.txt", "wc3_r3_duel.png"),
]
SHOT_DIR = _PATHS.build_dir / "screenshots"
_ART_ENV = os.environ.get("HOLYWAR_ARTIFACT_DIR")
ARTIFACT_DIR: Path | None = Path(_ART_ENV) if _ART_ENV else None


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


def capture_wc3_window(out_png: Path) -> str:
    from PIL import ImageGrab

    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    u32.SetProcessDPIAware()

    hwnd = u32.FindWindowW(None, "Warcraft III")
    if not hwnd:
        return "no_hwnd"

    prev_fg = u32.GetForegroundWindow()
    ours = k32.GetCurrentThreadId()
    theirs = u32.GetWindowThreadProcessId(prev_fg, None) if prev_fg else 0
    attached = bool(theirs and theirs != ours and u32.AttachThreadInput(ours, theirs, True))
    try:
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.BringWindowToTop(hwnd)
        u32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u32.AttachThreadInput(ours, theirs, False)

    time.sleep(0.45)

    rc = _RECT()
    u32.GetClientRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    if w <= 0 or h <= 0:
        return "zero_client_rect"
    pt = _POINT(0, 0)
    u32.ClientToScreen(hwnd, ctypes.byref(pt))

    img = ImageGrab.grab(bbox=(pt.x, pt.y, pt.x + w, pt.y + h), all_screens=True)

    if prev_fg and prev_fg != hwnd and u32.IsWindow(prev_fg):
        u32.SetForegroundWindow(prev_fg)

    extrema = img.getextrema()
    if extrema in (((0, 0),) * 3, ((255, 255),) * 3):
        return f"blank_frame({extrema})"

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return f"ImageGrab({w}x{h})"


def build_probe_map() -> None:
    arch = ma.MPQArchive.open(get_build_map())
    names = [n for n in arch.listfile() if n not in ("(listfile)", "(attributes)")]
    files = {n: arch.read(n) for n in names}

    w3i = bytearray(files["war3map.w3i"])
    pos = 12
    for _ in range(4):
        pos = w3i.index(0, pos) + 1
    pos += 32 + 16 + 8 + 4 + 1 + 4
    for _ in range(4):
        pos = w3i.index(0, pos) + 1
    pos += 4
    for _ in range(4):
        pos = w3i.index(0, pos) + 1
    pos += 20 + 4
    pos = w3i.index(0, pos) + 1
    pos += 1 + 4
    n_players, = struct.unpack_from("<I", w3i, pos)
    pos += 4
    for _ in range(n_players):
        pnum, _ptype = struct.unpack_from("<II", w3i, pos)
        if 1 <= pnum <= 5:
            struct.pack_into("<I", w3i, pos + 4, 2)
        pos += 16
        pos = w3i.index(0, pos) + 1
        pos += 16
    files["war3map.w3i"] = bytes(w3i)

    j = files["war3map.j"].decode("utf-8", "replace").replace("\r\n", "\n")
    for k in range(1, 6):
        old = f"call SetPlayerController(Player({k}),MAP_CONTROL_USER)"
        new = f"call SetPlayerController(Player({k}),MAP_CONTROL_COMPUTER)"
        assert old in j, f"Missing {old}"
        j = j.replace(old, new, 1)

    old_dlg = "call DialogDisplayBJ(true,udg_SelectTerrain,GetEnumPlayer())"
    assert old_dlg in j, "Missing ChooseTerrain DialogDisplayBJ"
    j = j.replace(old_dlg, "// suppressed for automated test", 1)

    probe_jass = """
function HWProbe_Shot takes string fname returns nothing
call PreloadGenClear()
call PreloadGenStart()
call Preload("shot=" + fname)
call PreloadGenEnd("hwbot_test\\\\" + fname)
endfunction

function HWProbe_Actions takes nothing returns nothing
local integer pid=2
local integer t=0
local string array out
local integer n=0
local integer i=0
local string sp="false"
local rect r=null
set udg_MSMain=1
set udg_MSSpeed=2
set udg_MSPick=1
call TriggerExecute(gg_trg_ModeConfirm)
call TriggerSleepAction(1.5)
call FogEnable(false)
call FogMaskEnable(false)
call PanCameraToTimedForPlayer(Player(0),GetStartLocationX(GetPlayerStartLocation(Player(1))),GetStartLocationY(GetPlayerStartLocation(Player(1))),0.0)
call TriggerSleepAction(1.0)
call HWProbe_Shot("shot_base.txt")
call TriggerSleepAction(1.0)
if udg_SinglePlayer then
set sp="true"
endif
set out[n]="singleplayer=" + sp + " mode=" + I2S(udg_MSMain) + " duelFreq=" + I2S(udg_modeDuelFrequency)
set n=n+1
set pid=2
loop
exitwhen pid>6
set out[n]="init pid=" + I2S(pid) + " diff=" + I2S(udg_hwBotDiffPct[pid]) + " arch=" + I2S(udg_hwBotArch[pid]) + " army=" + I2S(CountUnitsInGroup(udg_army[pid])) + " gold=" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_GOLD)) + " food=" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_FOOD_USED)) + "/" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_FOOD_CAP))
set n=n+1
set pid=pid+1
endloop
call StartTimerBJ(udg_roundTimer,false,0.5)
call TriggerSleepAction(4.0)
set r=udg_visionRegion[2]
if r!=null then
call PanCameraToTimedForPlayer(Player(0),GetRectCenterX(r),GetRectCenterY(r),0.0)
endif
call TriggerSleepAction(1.0)
call HWProbe_Shot("shot_r1.txt")
call TriggerSleepAction(1.0)
set pid=2
loop
exitwhen pid>6
set out[n]="r1 pid=" + I2S(pid) + " spawned=" + I2S(CountUnitsInGroup(udg_playerArmy[pid])) + " creeps=" + I2S(CountUnitsInGroup(udg_playerCreeps[pid]))
set n=n+1
set pid=pid+1
endloop
set t=0
loop
exitwhen t>=45 or IsTriggerEnabled(gg_trg_GameRoundMain)
call TriggerSleepAction(1.0)
set t=t+1
endloop
call TriggerSleepAction(0.5)
set out[n]="after_r1 t=" + I2S(t) + " round=" + I2S(udg_round) + " duelTicker=" + I2S(udg_duelTicker)
set n=n+1
set pid=2
loop
exitwhen pid>6
if IsPlayerInForce(ConvertedPlayer(pid),udg_players) then
set sp="1"
else
set sp="0"
endif
set out[n]="post1 pid=" + I2S(pid) + " alive=" + sp + " army=" + I2S(CountUnitsInGroup(udg_army[pid])) + " gold=" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_GOLD)) + " inc=" + I2S(udg_upgGoldInc[pid]) + " val=" + I2S(udg_playerValue[pid]) + " res=" + I2S(udg_playerValueResearch[pid])
set n=n+1
set pid=pid+1
endloop
call StartTimerBJ(udg_roundTimer,false,0.5)
call TriggerSleepAction(4.0)
set pid=2
loop
exitwhen pid>6
set out[n]="r2 pid=" + I2S(pid) + " creeps=" + I2S(CountUnitsInGroup(udg_playerCreeps[pid])) + " spawned=" + I2S(CountUnitsInGroup(udg_playerArmy[pid]))
set n=n+1
set pid=pid+1
endloop
set t=0
loop
exitwhen t>=45 or IsTriggerEnabled(gg_trg_GameRoundMain)
call TriggerSleepAction(1.0)
set t=t+1
endloop
call TriggerSleepAction(0.5)
set out[n]="after_r2 t=" + I2S(t) + " round=" + I2S(udg_round) + " duelTicker=" + I2S(udg_duelTicker)
set n=n+1
set pid=2
loop
exitwhen pid>6
set out[n]="post2 pid=" + I2S(pid) + " army=" + I2S(CountUnitsInGroup(udg_army[pid])) + " gold=" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_GOLD)) + " inc=" + I2S(udg_upgGoldInc[pid]) + " val=" + I2S(udg_playerValue[pid]) + " res=" + I2S(udg_playerValueResearch[pid])
set n=n+1
set pid=pid+1
endloop
call StartTimerBJ(udg_roundTimer,false,0.5)
call TriggerSleepAction(4.0)
set r=null
set pid=2
loop
exitwhen pid>6
if udg_playerInDuel[pid] and CountUnitsInGroup(udg_playerArmy[pid])>=1 and udg_duellingRegion[pid]!=null and r==null then
set r=udg_duellingRegion[pid]
endif
set pid=pid+1
endloop
if r==null then
set r=gg_rct_duel1
endif
call PanCameraToTimedForPlayer(Player(0),GetRectCenterX(r),GetRectCenterY(r),0.0)
call TriggerSleepAction(1.0)
call HWProbe_Shot("shot_duel.txt")
call TriggerSleepAction(1.0)
set pid=2
loop
exitwhen pid>6
if udg_playerInDuel[pid] then
set sp="1"
else
set sp="0"
endif
set out[n]="r3 pid=" + I2S(pid) + " duel=" + sp + " spawned=" + I2S(CountUnitsInGroup(udg_playerArmy[pid]))
set n=n+1
set pid=pid+1
endloop
call PreloadGenClear()
call PreloadGenStart()
set i=0
loop
exitwhen i>=n
call Preload(out[i])
set i=i+1
endloop
call PreloadGenEnd("hwbot_test\\\\result.txt")
set r=null
endfunction

function HWProbe_Init takes nothing returns nothing
local trigger tr=CreateTrigger()
call TriggerRegisterTimerEventSingle(tr,1.50)
call TriggerAddAction(tr,function HWProbe_Actions)
set tr=null
endfunction
"""
    anchor = "function HWBot_HandleModeSelect takes nothing returns nothing"
    idx = j.index(anchor)
    end_idx = j.index("\nendfunction\n", idx) + len("\nendfunction\n")
    j = j[:end_idx] + probe_jass + j[end_idx:]
    j = j.replace(
        "call ConditionalTriggerExecute(gg_trg_Alexey)",
        "call ConditionalTriggerExecute(gg_trg_Alexey)\ncall HWProbe_Init()",
        1,
    )

    pj = subprocess.run(
        [str(JASS_DIR / "pjass.exe"), str(JASS_DIR / "common.j"), str(JASS_DIR / "Blizzard.j"), "-"],
        input=j.encode("utf-8"),
        capture_output=True,
    )
    assert pj.returncode == 0, pj.stdout.decode("utf-8", "replace")
    files["war3map.j"] = j.replace("\n", "\r\n").encode("utf-8")
    TEST_MAP.write_bytes(ma.write_w3x(files, arch.prefix))
    print(f"[PREP] Probe map built and pjass-verified: {TEST_MAP} ({TEST_MAP.stat().st_size} bytes)")


def run_live() -> tuple[list[str], list[Path]]:
    CMD_DATA.mkdir(parents=True, exist_ok=True)
    for fn, png_name in SHOT_MARKERS:
        p = CMD_DATA / fn
        if p.exists():
            p.unlink()
        old_targets = [SHOT_DIR / png_name]
        if ARTIFACT_DIR is not None:
            old_targets.append(ARTIFACT_DIR / png_name)
        for old_png in old_targets:
            if old_png.exists():
                old_png.unlink()
    if RESULT_FILE.exists():
        RESULT_FILE.unlink()

    proc = subprocess.Popen(
        [str(WC3_EXE), "-windowmode", "windowed", "-nowfpause", "-loadfile", str(TEST_MAP)],
        cwd=str(WC3_DIR),
    )
    print(f"[RUN] Launched WC3 1.31.1 (x86) PID={proc.pid}")
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    t0 = time.time()
    last_space = 0.0
    taken: set[str] = set()
    saved_shots: list[Path] = []
    try:
        while time.time() - t0 < 170:
            for marker, png_name in SHOT_MARKERS:
                mp = CMD_DATA / marker
                if marker not in taken and mp.exists() and mp.stat().st_size > 0:
                    taken.add(marker)
                    out_png = SHOT_DIR / png_name
                    how = capture_wc3_window(out_png)
                    if out_png.exists():
                        if ARTIFACT_DIR is not None:
                            art_png = ARTIFACT_DIR / png_name
                            shutil.copy2(out_png, art_png)
                            saved_shots.append(art_png)
                            print(f"[SHOT] {png_name} via {how} -> {art_png.stat().st_size}B")
                        else:
                            saved_shots.append(out_png)
                            print(f"[SHOT] {png_name} via {how} -> {out_png.stat().st_size}B")
                    else:
                        print(f"[SHOT] {png_name} FAILED: {how}")
            if RESULT_FILE.exists() and RESULT_FILE.stat().st_size > 0:
                time.sleep(0.5)
                break
            if proc.poll() is not None:
                raise RuntimeError(f"WC3 exited early with code {proc.returncode}")
            elapsed = time.time() - t0
            if elapsed > 8 and elapsed - last_space > 4.0 and len(taken) == 0:
                hwnd = u32.FindWindowW(None, "Warcraft III")
                if hwnd:
                    u32.ShowWindow(hwnd, 9)
                    u32.SetForegroundWindow(hwnd)
                    u32.PostMessageW(hwnd, 0x0100, 0x20, 1)
                    u32.PostMessageW(hwnd, 0x0101, 0x20, 1 | 0xC0000000)
                    last_space = elapsed
            time.sleep(0.25)
        else:
            raise TimeoutError("Timed out waiting 170s for hwbot_test\\result.txt")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    raw = RESULT_FILE.read_text(encoding="utf-8", errors="replace")
    lines = re.findall(r'call Preload\(\s*"([^"]*)"\s*\)', raw)
    return lines, saved_shots


def verify_lines(lines: list[str]) -> None:
    print("=== LIVE WC3 1.31.1 TELEMETRY ===")
    for l in lines:
        print(" ", l)

    assert any(l.startswith("singleplayer=true") for l in lines), f"Expected singleplayer=true, got {lines}"
    init_rows, r1_rows, post1_rows, r2_rows, post2_rows, r3_rows = {}, {}, {}, {}, {}, {}
    round_after_1 = round_after_2 = None
    for l in lines:
        parts = l.split()
        tag = parts[0]
        kv = dict(tok.split("=") for tok in parts[1:] if "=" in tok)
        if tag == "init":
            init_rows[int(kv["pid"])] = kv
        elif tag == "r1":
            r1_rows[int(kv["pid"])] = kv
        elif tag == "after_r1":
            round_after_1 = int(kv["round"])
        elif tag == "post1":
            post1_rows[int(kv["pid"])] = kv
        elif tag == "r2":
            r2_rows[int(kv["pid"])] = kv
        elif tag == "after_r2":
            round_after_2 = int(kv["round"])
        elif tag == "post2":
            post2_rows[int(kv["pid"])] = kv
        elif tag == "r3":
            r3_rows[int(kv["pid"])] = kv

    assert len(init_rows) == 5, f"Missing init rows: {init_rows}"
    archs = set()
    grew = False
    for pid in range(2, 7):
        assert int(init_rows[pid]["diff"]) > 0
        assert int(init_rows[pid]["army"]) >= 1
        archs.add(int(init_rows[pid]["arch"]))
        assert int(r1_rows[pid]["spawned"]) >= 1 and int(r1_rows[pid]["creeps"]) >= 1
        assert post1_rows[pid]["alive"] == "1"
        assert int(r2_rows[pid]["spawned"]) >= 1 and int(r2_rows[pid]["creeps"]) >= 1
        if int(post2_rows[pid]["army"]) > int(init_rows[pid]["army"]) or int(post2_rows[pid]["res"]) > 0:
            grew = True
    assert len(archs) == 5, f"Expected 5 unique archetypes, got {archs}"
    assert round_after_1 is not None and round_after_1 >= 1
    assert round_after_2 is not None and round_after_2 >= 2
    assert grew, "Expected army or research growth across Rounds 1-2"
    duel_bots = [pid for pid in range(2, 7) if r3_rows[pid]["duel"] == "1" and int(r3_rows[pid]["spawned"]) >= 1]
    assert len(duel_bots) >= 2, f"Expected >=2 dueling bots in Round 3, got {r3_rows}"
    print(f"[PASS] All live WC3 1.31.1 assertions passed (dueling bots in R3: {duel_bots})!")


def main() -> None:
    try:
        build_probe_map()
        lines, shots = run_live()
        verify_lines(lines)
        print("Saved screenshots:", [str(s) for s in shots])
    finally:
        if TEST_MAP.exists():
            TEST_MAP.unlink()
        for fn, _ in SHOT_MARKERS:
            p = CMD_DATA / fn
            if p.exists():
                p.unlink()
        if RESULT_FILE.exists():
            RESULT_FILE.unlink()


if __name__ == "__main__":
    main()
