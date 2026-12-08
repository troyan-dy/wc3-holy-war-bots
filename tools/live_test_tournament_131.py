"""Automated live runtime test for Tournament mode (15/30/45 rounds, 2..6 players, -em, overtime) in WC3 1.31.1."""
from __future__ import annotations

import ctypes
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import mpq_archive as ma

BUILD_MAP = ROOT / "build" / "HolyWarAnniversaryFinal_Bots.w3x"
TEST_MAP = ROOT / "build" / "_live_tourn_test.w3x"
JASS_DIR = ROOT / "tools" / "jass"
WC3_DIR = Path(r"C:\Program Files (x86)\wc3_2025")
WC3_EXE = WC3_DIR / "x86" / "Warcraft III.exe"
CMD_DATA = Path(r"C:\Users\Дмитрий\Documents\Warcraft III\CustomMapData\hwbot_test")
RESULT_FILE = CMD_DATA / "tourn_result.txt"


def build_probe_map() -> None:
    arch = ma.MPQArchive.open(BUILD_MAP)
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
function HWTournProbe_SetPlayers takes integer count returns nothing
local integer i=0
call ForceClear(udg_players)
loop
exitwhen i>=count
call ForceAddPlayerSimple(Player(i),udg_players)
set i=i+1
endloop
endfunction

function HWTournProbe_Actions takes nothing returns nothing
local string array out
local integer n=0
local integer pcnt=2
local integer spd=1
local integer pid=1
local integer before=0
local integer t=0
local string dis="0"
local string dflag="0"

// 1. Check min players gate (n=1 disabled, n=2 allowed)
call HWTournProbe_SetPlayers(1)
if Trig_StartModeSelect_Func007C() then
set dis="1"
else
set dis="0"
endif
call HWTournProbe_SetPlayers(2)
if Trig_StartModeSelect_Func007C() then
set dflag="1"
else
set dflag="0"
endif
set out[n]="gate n1_dis=" + dis + " n2_dis=" + dflag
set n=n+1

// 2. Matrix N=2..6 x MSSpeed=1..3
set pcnt=2
loop
exitwhen pcnt>6
call HWTournProbe_SetPlayers(pcnt)
set spd=1
loop
exitwhen spd>3
set udg_MSMain=3
set udg_MSSpeed=spd
set udg_rrRoundId=0
set udg_roundRobinPlayerId=0
set udg_rrDuelLooper=0
call TriggerExecute(gg_trg_ScheduleRoundRobin)
set out[n]="matrix n=" + I2S(pcnt) + " spd=" + I2S(spd) + " rr=" + I2S(udg_rrRoundId) + " loop=" + I2S(udg_rrDuelLooper) + " pids=" + I2S(udg_roundRobinPlayerId)
set n=n+1
set spd=spd+1
endloop
set pcnt=pcnt+1
endloop

// 3. Test -em (+45 rounds) for n=2 and n=5
set pcnt=2
loop
exitwhen pcnt>5
call HWTournProbe_SetPlayers(pcnt)
set udg_MSMain=3
set udg_MSSpeed=1
set udg_round=0
set udg_rrRoundId=0
set udg_roundRobinPlayerId=0
call TriggerExecute(gg_trg_ScheduleRoundRobin)
set before=udg_rrRoundId
call EnableTrigger(gg_trg_test_endlessTornament)
call TriggerExecute(gg_trg_test_endlessTornament)
set out[n]="em n=" + I2S(pcnt) + " before=" + I2S(before) + " after=" + I2S(udg_rrRoundId) + " spd=" + I2S(udg_MSSpeed)
set n=n+1
set pcnt=pcnt+3
endloop
call EnableTrigger(gg_trg_test_endlessTornament)

// 4. Test 3-player tie overtime (1 cycle = +3 rounds, udg_roundRobinPlayerId reset)
call HWTournProbe_SetPlayers(6)
set udg_MSMain=3
set udg_MSSpeed=1
set udg_rrRoundId=0
set udg_roundRobinPlayerId=0
call TriggerExecute(gg_trg_ScheduleRoundRobin)
call HWTournProbe_SetPlayers(3)
call HWTourn_AppendCycles(1,true)
set out[n]="ot3 rr=" + I2S(udg_rrRoundId) + " loop=" + I2S(udg_rrDuelLooper) + " pids=" + I2S(udg_roundRobinPlayerId) + " r16=" + udg_roundRobinRounds[16] + " r17=" + udg_roundRobinRounds[17] + " r18=" + udg_roundRobinRounds[18]
set n=n+1

// 5. Reset clean 6-player Tournament Short (15 rounds) & play Round 1
call HWTournProbe_SetPlayers(6)
set udg_rrRoundId=0
set udg_roundRobinPlayerId=0
set udg_rrDuelLooper=0
set udg_MSMain=3
set udg_MSSpeed=1
set udg_MSPick=1
call TriggerExecute(gg_trg_ModeConfirm)
call TriggerSleepAction(1.5)
set out[n]="confirm rr=" + I2S(udg_rrRoundId) + " startGold=" + I2S(udg_modeStartingGold) + " loop=" + I2S(udg_rrDuelLooper) + " pids=" + I2S(udg_roundRobinPlayerId)
set n=n+1
set pid=2
loop
exitwhen pid>6
set out[n]="init pid=" + I2S(pid) + " army=" + I2S(CountUnitsInGroup(udg_army[pid])) + " gold=" + I2S(GetPlayerState(ConvertedPlayer(pid),PLAYER_STATE_RESOURCE_GOLD))
set n=n+1
set pid=pid+1
endloop

call HWBot_PlaceUnit(1,'hfoo',true)
call StartTimerBJ(udg_roundTimer,false,0.5)
call TriggerSleepAction(4.0)
set pid=1
loop
exitwhen pid>6
if udg_playerInDuel[pid] then
set dflag="1"
else
set dflag="0"
endif
set out[n]="r1 pid=" + I2S(pid) + " duel=" + dflag + " spawned=" + I2S(CountUnitsInGroup(udg_playerArmy[pid]))
set n=n+1
set pid=pid+1
endloop

set t=0
loop
exitwhen t>=60 or IsTriggerEnabled(gg_trg_GameRoundMain)
call TriggerSleepAction(1.0)
set t=t+1
endloop
call TriggerSleepAction(0.5)
set out[n]="after_r1 t=" + I2S(t) + " round=" + I2S(udg_round) + " rr=" + I2S(udg_rrRoundId) + " p2gold=" + I2S(GetPlayerState(Player(1),PLAYER_STATE_RESOURCE_GOLD))
set n=n+1

call PreloadGenClear()
call PreloadGenStart()
set t=0
loop
exitwhen t>=n
call Preload(out[t])
set t=t+1
endloop
call PreloadGenEnd("hwbot_test\\\\tourn_result.txt")
endfunction

function HWTournProbe_Init takes nothing returns nothing
local trigger tr=CreateTrigger()
call TriggerRegisterTimerEventSingle(tr,1.50)
call TriggerAddAction(tr,function HWTournProbe_Actions)
set tr=null
endfunction
"""
    anchor = "function RunInitializationTriggers takes nothing returns nothing"
    idx = j.index(anchor)
    j = j[:idx] + probe_jass + "\n" + j[idx:]
    j = j.replace(
        "call ConditionalTriggerExecute(gg_trg_Alexey)",
        "call ConditionalTriggerExecute(gg_trg_Alexey)\ncall HWTournProbe_Init()",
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
    print(f"[PREP] Tournament probe map built & pjass-verified: {TEST_MAP} ({TEST_MAP.stat().st_size} bytes)")


def run_live() -> list[str]:
    CMD_DATA.mkdir(parents=True, exist_ok=True)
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
    try:
        while time.time() - t0 < 170:
            if RESULT_FILE.exists() and RESULT_FILE.stat().st_size > 0:
                time.sleep(0.5)
                break
            if proc.poll() is not None:
                raise RuntimeError(f"WC3 exited early with code {proc.returncode}")
            elapsed = time.time() - t0
            if elapsed > 8 and elapsed - last_space > 4.0:
                hwnd = u32.FindWindowW(None, "Warcraft III")
                if hwnd:
                    u32.ShowWindow(hwnd, 9)
                    u32.SetForegroundWindow(hwnd)
                    u32.PostMessageW(hwnd, 0x0100, 0x20, 1)
                    u32.PostMessageW(hwnd, 0x0101, 0x20, 1 | 0xC0000000)
                    last_space = elapsed
            time.sleep(0.25)
        else:
            raise TimeoutError("Timed out waiting 170s for hwbot_test\\tourn_result.txt")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    raw = RESULT_FILE.read_text(encoding="utf-8", errors="replace")
    return re.findall(r'call Preload\(\s*"([^"]*)"\s*\)', raw)


def verify_lines(lines: list[str]) -> None:
    print("=== LIVE TOURNAMENT WC3 1.31.1 TELEMETRY ===")
    for l in lines:
        print(" ", l)

    by_tag: dict[str, list[dict[str, str]]] = {}
    for l in lines:
        parts = l.split()
        kv = dict(tok.split("=") for tok in parts[1:] if "=" in tok)
        by_tag.setdefault(parts[0], []).append(kv)

    gate = by_tag["gate"][0]
    assert gate["n1_dis"] == "1" and gate["n2_dis"] == "0", gate

    expected_looper = {2: 1, 3: 1, 4: 2, 5: 2, 6: 3}
    expected_rr = {1: 15, 2: 30, 3: 45}
    matrix_seen = set()
    for row in by_tag["matrix"]:
        n = int(row["n"])
        spd = int(row["spd"])
        assert int(row["rr"]) == expected_rr[spd], row
        assert int(row["loop"]) == expected_looper[n], row
        assert int(row["pids"]) == n, row
        matrix_seen.add((n, spd))
    assert len(matrix_seen) == 15, f"Missing matrix cells: {len(matrix_seen)}"

    em_rows = {int(r["n"]): r for r in by_tag["em"]}
    assert set(em_rows) == {2, 5}, em_rows
    for n, r in em_rows.items():
        assert r["before"] == "15" and r["after"] == "60" and r["spd"] == "1", r

    ot3 = by_tag["ot3"][0]
    assert ot3["rr"] == "18" and ot3["loop"] == "1" and ot3["pids"] == "3", ot3
    assert ot3["r16"] == "12" and ot3["r17"] == "23" and ot3["r18"] == "13", ot3

    conf = by_tag["confirm"][0]
    assert conf["rr"] == "15" and conf["startGold"] == "300" and conf["loop"] == "3" and conf["pids"] == "6", conf

    init_rows = {int(r["pid"]): r for r in by_tag["init"]}
    assert len(init_rows) == 5 and all(int(init_rows[p]["army"]) >= 1 for p in range(2, 7)), init_rows

    r1_rows = {int(r["pid"]): r for r in by_tag["r1"]}
    assert all(r1_rows[p]["duel"] == "1" for p in range(1, 7)), r1_rows

    after = by_tag["after_r1"][0]
    assert int(after["round"]) == 1 and int(after["rr"]) == 15 and int(after["t"]) < 60, after

    print("[PASS] All live Tournament WC3 1.31.1 assertions passed (2..6 players x 15/30/45, -em +45, 3+ tie overtime, live 6p R1 duel)!")


def main() -> None:
    try:
        build_probe_map()
        lines = run_live()
        verify_lines(lines)
    finally:
        if TEST_MAP.exists():
            TEST_MAP.unlink()
        if RESULT_FILE.exists():
            RESULT_FILE.unlink()


if __name__ == "__main__":
    main()
