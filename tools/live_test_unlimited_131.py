"""Automated live runtime test for Normal + Runtime Unlimited modes in unified Holy Wars map (WC3 1.31.1)."""
from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma
from project_config import find_built_map, load_paths

_PATHS = load_paths()
ROOT = _PATHS.root
TEST_MAP = _PATHS.build_dir / "_live_unlimited_test.w3x"


def get_build_map() -> Path:
    return find_built_map("bots", paths=_PATHS)
JASS_DIR = _PATHS.jass_dir
WC3_EXE = _PATHS.wc3_exe
WC3_DIR = WC3_EXE.parent.parent
CMD_DATA = _PATHS.wc3_custom_data
RESULT_FILE = CMD_DATA / "unlimited_result.txt"


def build_probe_map() -> None:
    arch = ma.MPQArchive.open(get_build_map())
    names = [n for n in arch.listfile() if n not in ("(listfile)", "(attributes)")]
    files = {n: arch.read(n) for n in names}

    j = files["war3map.j"].decode("utf-8", "replace").replace("\r\n", "\n")

    old_dlg = "call DialogDisplayBJ(true,udg_SelectTerrain,GetEnumPlayer())"
    assert old_dlg in j, "Missing ChooseTerrain DialogDisplayBJ"
    j = j.replace(old_dlg, "// suppressed for automated test", 1)

    probe_jass = """
function HWUnlimProbe_CountType takes player p, integer uid returns integer
local group g=CreateGroup()
local unit u=null
local integer cnt=0
call GroupEnumUnitsOfPlayer(g,p,null)
loop
set u=FirstOfGroup(g)
exitwhen u==null
call GroupRemoveUnit(g,u)
if GetUnitTypeId(u)==uid and GetWidgetLife(u)>0.405 then
set cnt=cnt+1
endif
endloop
call DestroyGroup(g)
set g=null
return cnt
endfunction

function HWUnlimProbe_WaitCount takes player p, integer uid, integer target returns boolean
local integer t=0
loop
exitwhen HWUnlimProbe_CountType(p,uid)>=target or t>=40
call TriggerSleepAction(0.15)
set t=t+1
endloop
return HWUnlimProbe_CountType(p,uid)>=target
endfunction

function HWUnlimProbe_BuildTwice takes player p, integer builderId, integer unitId, real sx, real sy, real yOff returns string
local unit b=CreateUnit(p,builderId,sx-320.0,sy+yOff,270.0)
local boolean ok1=false
local boolean ok2=false
local boolean w1=false
local boolean w2=false
local integer cnt=0
if b==null then
return "builder_null"
endif
set ok1=IssueBuildOrderById(b,unitId,sx-256.0,sy+yOff)
if ok1 then
set w1=HWUnlimProbe_WaitCount(p,unitId,1)
endif
set ok2=IssueBuildOrderById(b,unitId,sx+256.0,sy+yOff)
if ok2 then
set w2=HWUnlimProbe_WaitCount(p,unitId,2)
endif
set cnt=HWUnlimProbe_CountType(p,unitId)
call RemoveUnit(b)
set b=null
return "ok1=" + HWUnlimProbe_B2S(ok1) + " ok2=" + HWUnlimProbe_B2S(ok2) + " w1=" + HWUnlimProbe_B2S(w1) + " w2=" + HWUnlimProbe_B2S(w2) + " cnt=" + I2S(cnt)
endfunction

function HWUnlimProbe_B2S takes boolean v returns string
if v then
return "1"
endif
return "0"
endfunction

function HWUnlimProbe_Actions takes nothing returns nothing
local string array out
local integer n=0
local integer i=0
local player p=Player(0)
local real sx=GetStartLocationX(GetPlayerStartLocation(p))
local real sy=GetStartLocationY(GetPlayerStartLocation(p))
local unit k=null
local unit harg=null
local boolean uok1=false
local boolean uok2=false
local integer t=0

local unit builderNorm=null
local boolean normOk=false
local boolean normBsOk=false
local boolean circleExisted=false
local boolean heroExisted=false
local boolean moveOk=false
local boolean circleOn=false
local boolean castOk=false
local boolean castOff=false

set circleExisted=(udg_hwUnlimCircle!=null)
set heroExisted=(udg_hwUnlimHero!=null)
if heroExisted and not udg_hwUnlimitedMode then
set moveOk=IssuePointOrder(udg_hwUnlimHero,"move",-2752.0,3456.0)
set t=0
loop
exitwhen udg_hwUnlimitedMode or t>=25
call TriggerSleepAction(0.15)
set t=t+1
endloop
set circleOn=udg_hwUnlimitedMode
endif

set castOk=IssueImmediateOrder(gg_unit_hrdh_0385,"webon")
set t=0
loop
exitwhen (not udg_hwUnlimitedMode) or t>=15
call TriggerSleepAction(0.15)
set t=t+1
endloop
set castOff=(not udg_hwUnlimitedMode)

set out[n]="ui circle=" + HWUnlimProbe_B2S(circleExisted) + " hero=" + HWUnlimProbe_B2S(heroExisted) + " move_ok=" + HWUnlimProbe_B2S(moveOk) + " circle_on=" + HWUnlimProbe_B2S(circleOn) + " cast_ok=" + HWUnlimProbe_B2S(castOk) + " cast_off=" + HWUnlimProbe_B2S(castOff)
set n=n+1

set udg_MSMain=1
set udg_MSSpeed=1
set udg_MSPick=1
call TriggerExecute(gg_trg_ModeConfirm)
call TriggerSleepAction(0.6)

call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,50000)
call SetPlayerState(p,PLAYER_STATE_RESOURCE_FOOD_CAP,200)

// Phase A: Normal mode (Unlimited OFF) must enforce caps and tech requirements
set normBsOk=IssueImmediateOrderById(udg_blacksmith[1],'Rhme')
set builderNorm=CreateUnit(p,'h000',sx-320.0,sy+192.0,270.0)
set normOk=IssueBuildOrderById(builderNorm,'h00G',sx-256.0,sy+192.0)
call TriggerSleepAction(1.0)
call RemoveUnit(builderNorm)
set builderNorm=null
set out[n]="norm circle=" + HWUnlimProbe_B2S(circleExisted) + " unlim=" + HWUnlimProbe_B2S(udg_hwUnlimitedMode) + " h00G_cap=" + I2S(GetPlayerTechMaxAllowed(p,'h00G')) + " e009_cap=" + I2S(GetPlayerTechMaxAllowed(p,'e009')) + " u007_cap=" + I2S(GetPlayerTechMaxAllowed(p,'u007')) + " bs_ok=" + HWUnlimProbe_B2S(normBsOk) + " h00G_cnt=" + I2S(HWUnlimProbe_CountType(p,'h00G'))
set n=n+1

// Phase B: Activate Unlimited Mode at runtime (same codepath as -unlim / [U] Mode Select)
call HWUnlim_Activate()
call TriggerSleepAction(0.3)

set out[n]="post unlim=" + HWUnlimProbe_B2S(udg_hwUnlimitedMode) + " h00Z=" + I2S(HWUnlimProbe_CountType(p,'h00Z')) + " h99U=" + I2S(HWUnlimProbe_CountType(p,'h99U')) + " r006=" + I2S(GetPlayerTechCount(p,'R006',true)) + " r010=" + I2S(GetPlayerTechCount(p,'R010',true)) + " army=" + I2S(CountUnitsInGroup(udg_army[1]))
set n=n+1

set out[n]="uu u1=" + I2S(udg_UniqueUnits[1]) + " u60=" + I2S(udg_UniqueUnits[60]) + " ref1=" + I2S('u007') + " ref60=" + I2S('h02H')
set n=n+1

set out[n]="caps h00G=" + I2S(GetPlayerTechMaxAllowed(p,'h00G')) + " e008=" + I2S(GetPlayerTechMaxAllowed(p,'e008')) + " e009=" + I2S(GetPlayerTechMaxAllowed(p,'e009')) + " h01N=" + I2S(GetPlayerTechMaxAllowed(p,'h01N')) + " u010=" + I2S(GetPlayerTechMaxAllowed(p,'u010')) + " u007=" + I2S(GetPlayerTechMaxAllowed(p,'u007')) + " u00G=" + I2S(GetPlayerTechMaxAllowed(p,'u00G')) + " nmpe=" + I2S(GetPlayerTechMaxAllowed(p,'nmpe'))
set n=n+1

set uok1=IssueImmediateOrderById(udg_blacksmith[1],'Rhme')
set t=0
loop
exitwhen GetPlayerTechCount(p,'Rhme',true)>=1 or t>=40
call TriggerSleepAction(0.15)
set t=t+1
endloop
set uok2=IssueImmediateOrderById(udg_blacksmith[1],'R002')
set t=0
loop
exitwhen GetPlayerTechCount(p,'R002',true)>=1 or t>=40
call TriggerSleepAction(0.15)
set t=t+1
endloop
set out[n]="bs h00Z=" + I2S(HWUnlimProbe_CountType(p,'h00Z')) + " rhme_ok=" + HWUnlimProbe_B2S(uok1) + " rhme_lvl=" + I2S(GetPlayerTechCount(p,'Rhme',true)) + " r002_ok=" + HWUnlimProbe_B2S(uok2) + " r002_lvl=" + I2S(GetPlayerTechCount(p,'R002',true))
set n=n+1

set out[n]="build_h00G " + HWUnlimProbe_BuildTwice(p,'h000','h00G',sx,sy,192.0)
set n=n+1
set out[n]="build_h029 " + HWUnlimProbe_BuildTwice(p,'h000','h029',sx,sy,64.0)
set n=n+1
set out[n]="build_u007 " + HWUnlimProbe_BuildTwice(p,'h007','u007',sx,sy,-64.0)
set n=n+1
set out[n]="build_nmpe " + HWUnlimProbe_BuildTwice(p,'h01C','nmpe',sx,sy,-192.0)
set n=n+1

set k=CreateUnit(p,'h006',sx+192.0,sy+128.0,270.0)
set uok1=IssueImmediateOrderById(k,'h01N')
set t=0
loop
exitwhen GetUnitTypeId(k)=='h01N' or t>=40
call TriggerSleepAction(0.15)
set t=t+1
endloop
set out[n]="upg_h01N ok=" + HWUnlimProbe_B2S(uok1) + " is_h01N=" + HWUnlimProbe_B2S(GetUnitTypeId(k)=='h01N')
set n=n+1

set harg=CreateUnit(p,'u00G',sx+192.0,sy-64.0,270.0)
set uok2=IssueImmediateOrderById(harg,'u00J')
set t=0
loop
exitwhen GetUnitTypeId(harg)=='u00J' or t>=40
call TriggerSleepAction(0.15)
set t=t+1
endloop
set out[n]="upg_u00J ok=" + HWUnlimProbe_B2S(uok2) + " is_u00J=" + HWUnlimProbe_B2S(GetUnitTypeId(harg)=='u00J') + " cap_u00G=" + I2S(GetPlayerTechMaxAllowed(p,'u00G')) + " cap_u007=" + I2S(GetPlayerTechMaxAllowed(p,'u007'))
set n=n+1

call PreloadGenClear()
call PreloadGenStart()
set i=0
loop
exitwhen i>=n
call Preload(out[i])
set i=i+1
endloop
call PreloadGenEnd("hwbot_test\\\\unlimited_result.txt")
set k=null
set harg=null
set p=null
endfunction

function HWUnlimProbe_Init takes nothing returns nothing
local trigger tr=CreateTrigger()
call TriggerRegisterTimerEventSingle(tr,1.00)
call TriggerAddAction(tr,function HWUnlimProbe_Actions)
set tr=null
endfunction
"""
    # Note: HWUnlimProbe_B2S must be declared BEFORE HWUnlimProbe_BuildTwice in JASS!
    b2s_fn = """
function HWUnlimProbe_B2S takes boolean v returns string
if v then
return "1"
endif
return "0"
endfunction
"""
    probe_jass = probe_jass.replace(b2s_fn.strip(), "")
    probe_jass = b2s_fn + "\n" + probe_jass

    anchor = "function RunInitializationTriggers takes nothing returns nothing"
    idx = j.index(anchor)
    j = j[:idx] + probe_jass + "\n" + j[idx:]
    j = j.replace(
        "call ConditionalTriggerExecute(gg_trg_Alexey)",
        "call ConditionalTriggerExecute(gg_trg_Alexey)\ncall HWUnlimProbe_Init()",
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
    print(f"[PREP] Unlimited probe map built & pjass-verified: {TEST_MAP} ({TEST_MAP.stat().st_size} bytes)")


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
        while time.time() - t0 < 120:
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
            raise TimeoutError("Timed out waiting 120s for hwbot_test\\unlimited_result.txt")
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
    print("=== LIVE UNLIMITED WC3 1.31.1 TELEMETRY ===")
    for l in lines:
        print(" ", l)

    by_tag: dict[str, dict[str, str]] = {}
    for l in lines:
        parts = l.split()
        by_tag[parts[0]] = dict(tok.split("=") for tok in parts[1:] if "=" in tok)

    ui = by_tag["ui"]
    assert ui == {
        "circle": "1",
        "hero": "1",
        "move_ok": "1",
        "circle_on": "1",
        "cast_ok": "1",
        "cast_off": "1",
    }, ui

    norm = by_tag["norm"]
    assert norm == {
        "circle": "1",
        "unlim": "0",
        "h00G_cap": "1",
        "e009_cap": "2",
        "u007_cap": "1",
        "bs_ok": "0",
        "h00G_cnt": "0",
    }, norm

    post = by_tag["post"]
    assert post == {"unlim": "1", "h00Z": "0", "h99U": "1", "r006": "1", "r010": "1", "army": "0"}, post

    uu = by_tag["uu"]
    assert uu["u1"] == uu["ref1"] and uu["u60"] == uu["ref60"], uu

    caps = by_tag["caps"]
    assert all(v == "2147483647" for v in caps.values()), caps

    bs = by_tag["bs"]
    assert bs == {"h00Z": "0", "rhme_ok": "1", "rhme_lvl": "1", "r002_ok": "1", "r002_lvl": "1"}, bs

    for tag in ("build_h00G", "build_h029", "build_u007", "build_nmpe"):
        row = by_tag[tag]
        assert row == {"ok1": "1", "ok2": "1", "w1": "1", "w2": "1", "cnt": "2"}, (tag, row)

    assert by_tag["upg_h01N"] == {"ok": "1", "is_h01N": "1"}, by_tag["upg_h01N"]
    upg_u00J = by_tag["upg_u00J"]
    assert upg_u00J["ok"] == "1" and upg_u00J["is_u00J"] == "1", upg_u00J
    assert upg_u00J["cap_u00G"] in ("-1", "2147483647") and upg_u00J["cap_u007"] in ("-1", "2147483647"), upg_u00J

    print("[PASS] All live WC3 1.31.1 assertions passed (Phase A Normal enforced, Phase B Runtime Unlimited unlocked)!")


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
