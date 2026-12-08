"""Build unified HolyWars.w3x from a read-only original .w3x + data/bot_archetypes.json."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import io
import json
import re
import struct
import sys
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma
from project_config import (
    BASE_MAP_SHA256,
    VARIANTS,
    VARIANT_CHOICES,
    ProjectPaths,
    SemVer,
    atomic_write_bytes,
    atomic_write_text,
    file_sha256,
    git_info,
    import_wc3mcp_modules,
    load_paths,
    read_version,
    resolve_variant_keys,
)

PATHS = load_paths()
ROOT = PATHS.root
ORIG_MAP = PATHS.base_map
ARCH_JSON = PATHS.arch_json
ART_DIR = PATHS.art_dir
LOADING_PNG = PATHS.loading_png
PREVIEW_PNG = PATHS.preview_png
NEW_TITLE = VARIANTS["bots"].base_title


def _import_wc3_blp():
    blp, _reader = import_wc3mcp_modules()
    return blp


def build_loading_blp(png_path: Path) -> bytes:
    blp = _import_wc3_blp()
    with Image.open(png_path) as src:
        im = src.convert("RGBA").resize((512, 512), Image.Resampling.LANCZOS)
    return blp.encode(im, compression=0, quality=90, mipmaps=True, alpha_bits=8)


def build_preview_tga(png_path: Path) -> bytes:
    with Image.open(png_path) as src:
        im = src.convert("RGB")
        w, h = im.size
        if w != h:
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            im = im.crop((left, top, left + side, top + side))
        im = im.resize((256, 256), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="TGA", compression=None)
    return buf.getvalue()


def _jass_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_jass_globals(version: str | None = None) -> str:
    header = f"// === HWBot globals (v{version}) ===" if version else "// === HWBot globals ==="
    return "\n".join([
        header,
        "boolean array udg_hwBotActive",
        "integer array udg_hwBotArch",
        "integer array udg_hwBotDiffPct",
        "integer array udg_hwBotFrontCount",
        "integer array udg_hwBotBackCount",
        "integer array udg_hwBotOverlordKind",
        "unit array udg_hwBotAltar",
        "integer array udg_hwBotUpgStep",
        "timer udg_hwAutoConfirmTimer=null",
        "string array udg_hwArchIcon",
        "integer array udg_hwArchUnit",
        "integer array udg_hwArchCost",
        "integer array udg_hwArchTier",
        "boolean array udg_hwArchFront",
        "integer array udg_hwArchCount",
        "integer array udg_hwArchTech1",
        "integer array udg_hwArchTech2",
        "integer array udg_hwArchTech3",
        "boolean udg_hwTableReady=false",
        "boolean udg_hwUnlimitedMode=false",
        "boolean udg_hwUnlimitedApplied=false",
        "boolean udg_hwModeConfirmed=false",
        "unit udg_hwUnlimCircle=null",
        "unit udg_hwUnlimHero=null",
        "texttag udg_hwUnlimTag=null",
        "fogmodifier array udg_hwModeFog",
    ])


def build_init_table(archetypes: list[dict]) -> str:
    lines = [
        "function HWBot_InitTable takes nothing returns nothing",
        "if udg_hwTableReady then",
        "return",
        "endif",
        "set udg_hwTableReady=true",
    ]
    for a in archetypes:
        idx = a["index"]
        base = idx * 16
        techs = a["techs"] + ["", "", ""]
        lines.append(f"set udg_hwArchIcon[{idx}]={_jass_str(a['icon'])}")
        lines.append(f"set udg_hwArchCount[{idx}]={len(a['units'])}")
        for ti in range(3):
            tval = f"'{techs[ti]}'" if techs[ti] else "0"
            lines.append(f"set udg_hwArchTech{ti + 1}[{idx}]={tval}")
        for slot, u in enumerate(a["units"]):
            k = base + slot
            front_s = "true" if u["front"] else "false"
            lines.append(f"set udg_hwArchUnit[{k}]='{u['id']}'")
            lines.append(f"set udg_hwArchCost[{k}]={u['cost']}")
            lines.append(f"set udg_hwArchTier[{k}]={u['tier']}")
            lines.append(f"set udg_hwArchFront[{k}]={front_s}")
    lines.append("endfunction")
    return "\n".join(lines)


def build_hwbot_functions(archetypes: list[dict]) -> str:
    init_table = build_init_table(archetypes)
    core = """
function HWBot_IsBot takes player p returns boolean
return GetPlayerController(p)==MAP_CONTROL_COMPUTER and GetPlayerSlotState(p)==PLAYER_SLOT_STATE_PLAYING
endfunction

function HWBot_CountHumans takes nothing returns integer
local integer i=1
local integer cnt=0
local player p=null
loop
exitwhen i>6
set p=ConvertedPlayer(i)
if GetPlayerController(p)==MAP_CONTROL_USER and GetPlayerSlotState(p)==PLAYER_SLOT_STATE_PLAYING then
set cnt=cnt+1
endif
set i=i+1
endloop
set p=null
return cnt
endfunction

function HWBot_PlaceUnit takes integer pid, integer uid, boolean isFront returns nothing
local player p=ConvertedPlayer(pid)
local integer sl=GetPlayerStartLocation(p)
local real sx=GetStartLocationX(sl)
local real sy=GetStartLocationY(sl)
local integer idx=0
local integer col=0
local integer row=0
local real dx=0.0
local real dy=0.0
local unit u=null
if isFront then
set idx=udg_hwBotFrontCount[pid]
set udg_hwBotFrontCount[pid]=idx+1
set col=ModuloInteger(idx,9)
set row=ModuloInteger(idx/9,4)
set dx=-320.0+I2R(col)*80.0
set dy=256.0-I2R(row)*80.0
else
set idx=udg_hwBotBackCount[pid]
set udg_hwBotBackCount[pid]=idx+1
set col=ModuloInteger(idx,9)
set row=ModuloInteger(idx/9,4)
set dx=-320.0+I2R(col)*80.0
set dy=-80.0-I2R(row)*80.0
endif
if idx>=36 then
set dx=dx+I2R(ModuloInteger(idx,3)-1)*14.0
set dy=dy+I2R(ModuloInteger(idx/3,3)-1)*14.0
endif
set u=CreateUnit(p,uid,sx+dx,sy+dy,270.0)
if u!=null then
call SetUnitInvulnerable(u,true)
call GroupAddUnit(udg_army[pid],u)
if uid=='u00E' then
call SetUnitScalePercent(u,200.0,200.0,200.0)
call SetUnitTimeScalePercent(u,15.0)
elseif uid=='h002' then
call UnitRemoveAbility(u,'Ahea')
call UnitAddAbility(u,'Ahea')
elseif uid=='n016' then
call SetUnitAbilityLevel(u,'A09F',GetPlayerTechCount(p,'Rhra',true))
elseif uid=='n04O' then
call SetUnitAbilityLevel(u,'A0JN',GetPlayerTechCount(p,'Rhra',true))
elseif uid=='e00G' then
call SetUnitAbilityLevel(u,'A05P',GetPlayerTechCount(p,'R003',true))
endif
endif
set u=null
set p=null
endfunction

function HWBot_ApplyResearch takes integer pid, integer techId, integer addLvls returns nothing
local player p=ConvertedPlayer(pid)
local integer cur=0
local integer nxt=0
local integer k=0
if techId==0 or addLvls<=0 then
set p=null
return
endif
set cur=GetPlayerTechCount(p,techId,true)
set nxt=cur+addLvls
if nxt>18 then
set nxt=18
endif
if nxt<=cur then
set p=null
return
endif
call SetPlayerTechResearched(p,techId,nxt)
if udg_dummyplayer[pid]!=null then
call SetPlayerTechResearched(udg_dummyplayer[pid],techId,nxt)
endif
set k=cur+1
loop
exitwhen k>nxt
set udg_playerValueResearch[pid]=udg_playerValueResearch[pid]+20+(k*10)
set k=k+1
endloop
set p=null
endfunction

function HWBot_TryBuyResearch takes integer pid, integer techId, integer capLvl returns boolean
local player p=ConvertedPlayer(pid)
local integer cur=0
local integer cost=0
local integer gold=0
if techId==0 then
set p=null
return false
endif
set cur=GetPlayerTechCount(p,techId,true)
if cur>=capLvl then
set p=null
return false
endif
set cost=30+(cur*10)
set gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)
if gold<cost then
set p=null
return false
endif
call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,gold-cost)
call HWBot_ApplyResearch(pid,techId,1)
set p=null
return true
endfunction

function HWBot_TryBuyIncome takes integer pid returns boolean
local player p=ConvertedPlayer(pid)
local integer cur=GetPlayerTechCount(p,'R001',true)
local integer cost=32+(cur*16)
local integer gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)
if cur>=20 or gold<cost then
set p=null
return false
endif
call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,gold-cost)
call SetPlayerTechResearched(p,'R001',cur+1)
if udg_dummyplayer[pid]!=null then
call SetPlayerTechResearched(udg_dummyplayer[pid],'R001',cur+1)
endif
set udg_upgGoldInc[pid]=udg_upgGoldInc[pid]+5+cur
set p=null
return true
endfunction

function HWBot_SyncFood takes integer pid returns nothing
local player p=ConvertedPlayer(pid)
local integer used=GetPlayerState(p,PLAYER_STATE_RESOURCE_FOOD_USED)
local integer cap=GetPlayerState(p,PLAYER_STATE_RESOURCE_FOOD_CAP)
if cap<used+10 then
set udg_upgFood[pid]=used+15
call SetPlayerState(p,PLAYER_STATE_RESOURCE_FOOD_CAP,udg_upgFood[pid])
endif
set p=null
endfunction

function HWBot_SpendOverlord takes integer pid returns nothing
local player p=ConvertedPlayer(pid)
local integer kind=udg_hwBotOverlordKind[pid]
local unit altar=udg_hwBotAltar[pid]
local unit hero=udg_builder[pid]
local integer cap=3+(udg_round/2)
local integer gold=0
if udg_round>0 and udg_hwBotDiffPct[pid]>100 then
set gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)
call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,gold+(udg_upgGoldInc[pid]/4))
endif
if cap>18 then
set cap=18
endif
if altar!=null then
if kind==1 then
call IssueImmediateOrderById(altar,'R00B')
call IssueImmediateOrderById(altar,'R00C')
call IssueImmediateOrderById(altar,'R00D')
call IssueImmediateOrderById(altar,'R00E')
call IssueImmediateOrderById(altar,'R00F')
call IssueImmediateOrderById(altar,'R00G')
elseif kind==2 then
call IssueImmediateOrderById(altar,'R00I')
call IssueImmediateOrderById(altar,'R00J')
call IssueImmediateOrderById(altar,'R00L')
call IssueImmediateOrderById(altar,'R00M')
call IssueImmediateOrderById(altar,'R00N')
call IssueImmediateOrderById(altar,'R00O')
else
call IssueImmediateOrderById(altar,'R00P')
call IssueImmediateOrderById(altar,'R00Q')
call IssueImmediateOrderById(altar,'R00S')
call IssueImmediateOrderById(altar,'R00T')
call IssueImmediateOrderById(altar,'R00U')
call IssueImmediateOrderById(altar,'R00V')
endif
endif
if hero!=null and udg_round>=5 then
if kind==1 then
call IssueImmediateOrderById(hero,'R00H')
elseif kind==2 then
call IssueImmediateOrderById(hero,'R00K')
else
call IssueImmediateOrderById(hero,'R00R')
endif
endif
call HWBot_TryBuyResearch(pid,'Rhar',cap)
call HWBot_TryBuyResearch(pid,'R002',cap)
if kind==3 then
call HWBot_TryBuyResearch(pid,'Rhme',cap)
else
call HWBot_TryBuyResearch(pid,'Rhra',cap)
endif
call HWBot_SyncFood(pid)
set altar=null
set hero=null
set p=null
endfunction

function HWBot_MaxTier takes integer r, integer spd returns integer
local integer eff=r
if spd==1 then
set eff=r+(r/4)+1
elseif spd==3 then
set eff=(r*3)/4
endif
if eff>=15 then
return 4
elseif eff>=9 then
return 3
elseif eff>=4 then
return 2
endif
return 1
endfunction

function HWBot_SpendGold takes integer pid returns nothing
local player p=ConvertedPlayer(pid)
local integer arch=udg_hwBotArch[pid]
local integer cnt=0
local integer base=0
local integer maxTier=1
local integer gold=0
local integer reserve=0
local integer bought=0
local integer bestIdx=-1
local integer candCount=0
local integer pick=0
local integer i=0
local integer slotCost=0
local integer techCap=0
local boolean wantFront=false
if not udg_hwBotActive[pid] then
set p=null
return
endif
if not IsPlayerInForce(p,udg_players) then
set p=null
return
endif
if udg_MSMain==4 then
call HWBot_SpendOverlord(pid)
set p=null
return
endif
if arch<1 or arch>22 then
set p=null
return
endif
if udg_round>0 and udg_hwBotDiffPct[pid]>100 then
set gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)
call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,gold+(udg_upgGoldInc[pid]/4)+10)
endif
set gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)
if udg_hwBotDiffPct[pid]<100 and udg_round>0 then
set reserve=gold/4
endif
if udg_round>=1 and udg_round<=14 and ModuloInteger(udg_round+pid,2)==0 then
if gold-reserve>=60 then
call HWBot_TryBuyIncome(pid)
endif
endif
if udg_round>=2 then
set techCap=(udg_round*udg_hwBotDiffPct[pid])/140
if techCap>18 then
set techCap=18
endif
set udg_hwBotUpgStep[pid]=udg_hwBotUpgStep[pid]+1
set i=ModuloInteger(udg_hwBotUpgStep[pid],3)
if i==0 then
call HWBot_TryBuyResearch(pid,udg_hwArchTech1[arch],techCap)
elseif i==1 then
call HWBot_TryBuyResearch(pid,udg_hwArchTech2[arch],techCap)
else
call HWBot_TryBuyResearch(pid,udg_hwArchTech3[arch],techCap)
endif
endif
set cnt=udg_hwArchCount[arch]
set base=arch*16
set maxTier=HWBot_MaxTier(udg_round,udg_MSSpeed)
loop
exitwhen bought>=12
set gold=GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)-reserve
set wantFront=(udg_hwBotFrontCount[pid]<=udg_hwBotBackCount[pid])
set candCount=0
set i=0
loop
exitwhen i>=cnt
if udg_hwArchTier[base+i]<=maxTier and udg_hwArchCost[base+i]<=gold then
set candCount=candCount+1
endif
set i=i+1
endloop
if candCount==0 then
exitwhen true
endif
set pick=GetRandomInt(1,candCount)
set bestIdx=-1
set i=0
loop
exitwhen i>=cnt
if udg_hwArchTier[base+i]<=maxTier and udg_hwArchCost[base+i]<=gold then
if bestIdx==-1 then
set bestIdx=i
endif
if udg_hwArchFront[base+i]==wantFront and GetRandomInt(1,2)==1 then
set bestIdx=i
endif
set pick=pick-1
if pick<=0 and (udg_hwArchFront[base+i]==wantFront or udg_hwArchTier[base+i]==maxTier) then
set bestIdx=i
exitwhen true
endif
endif
set i=i+1
endloop
if bestIdx==-1 then
exitwhen true
endif
set slotCost=udg_hwArchCost[base+bestIdx]
call SetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD,GetPlayerState(p,PLAYER_STATE_RESOURCE_GOLD)-slotCost)
call HWBot_PlaceUnit(pid,udg_hwArchUnit[base+bestIdx],udg_hwArchFront[base+bestIdx])
set bought=bought+1
endloop
call HWBot_SyncFood(pid)
set p=null
endfunction

function HWBot_ClearStarterUnits takes integer pid returns nothing
local player p=ConvertedPlayer(pid)
local group g=CreateGroup()
local unit u=null
call GroupEnumUnitsOfPlayer(g,p,null)
loop
set u=FirstOfGroup(g)
exitwhen u==null
call GroupRemoveUnit(g,u)
if u!=udg_blacksmith[pid] then
call RemoveUnit(u)
endif
endloop
call DestroyGroup(g)
call GroupClear(udg_army[pid])
set g=null
set u=null
set p=null
endfunction

function HWBot_InitAll takes nothing returns nothing
local integer pid=1
local player p=null
local aidifficulty diff=null
local boolean array used
local integer i=1
local integer arch=1
local integer tries=0
local integer kind=1
local integer ovId=0
local integer altId=0
local real sx=0.0
local real sy=0.0
local unit ov=null
local string icon=""
call HWBot_InitTable()
loop
exitwhen i>22
set used[i]=false
set i=i+1
endloop
set pid=1
loop
exitwhen pid>6
set p=ConvertedPlayer(pid)
if HWBot_IsBot(p) then
set udg_hwBotActive[pid]=true
set udg_hwBotFrontCount[pid]=0
set udg_hwBotBackCount[pid]=0
set udg_hwBotUpgStep[pid]=0
call ForceRemovePlayerSimple(p,udg_pg250value)
set diff=GetAIDifficulty(p)
if diff==AI_DIFFICULTY_NEWBIE then
set udg_hwBotDiffPct[pid]=75
elseif diff==AI_DIFFICULTY_INSANE then
set udg_hwBotDiffPct[pid]=125
else
set udg_hwBotDiffPct[pid]=100
endif
call HWBot_ClearStarterUnits(pid)
if udg_MSMain==4 then
set kind=GetRandomInt(1,3)
set udg_hwBotOverlordKind[pid]=kind
set sx=GetStartLocationX(GetPlayerStartLocation(p))
set sy=GetStartLocationY(GetPlayerStartLocation(p))
if kind==1 then
set ovId='n03V'
set altId='h02D'
set icon="ReplaceableTextures\\\\CommandButtons\\\\BTNKobold.blp"
elseif kind==2 then
set ovId='n03Z'
set altId='h02E'
set icon="ReplaceableTextures\\\\CommandButtons\\\\BTNDarkTroll.blp"
else
set ovId='n043'
set altId='h02F'
set icon="ReplaceableTextures\\\\CommandButtons\\\\BTNSeaGiant.blp"
endif
set ov=CreateUnit(p,ovId,sx,sy,270.0)
set udg_builder[pid]=ov
call GroupAddUnit(udg_army[pid],ov)
call SetUnitInvulnerable(ov,true)
set udg_hwBotAltar[pid]=CreateUnit(p,altId,sx,sy-600.0,180.0)
call MultiboardSetItemIconBJ(GetLastCreatedMultiboard(),1,udg_boardPos[pid],icon)
set ov=null
else
set tries=0
loop
set arch=GetRandomInt(1,22)
exitwhen not used[arch] or tries>30
set tries=tries+1
endloop
set used[arch]=true
set udg_hwBotArch[pid]=arch
call MultiboardSetItemIconBJ(GetLastCreatedMultiboard(),1,udg_boardPos[pid],udg_hwArchIcon[arch])
endif
call HWBot_SpendGold(pid)
endif
set pid=pid+1
endloop
if HWBot_CountHumans()==0 then
set udg_SinglePlayer=false
call StartTimerBJ(udg_roundTimer,false,5.00)
endif
set p=null
endfunction

function HWBot_OnRoundEnd takes nothing returns nothing
local integer pid=1
loop
exitwhen pid>6
if udg_hwBotActive[pid] and IsPlayerInForce(ConvertedPlayer(pid),udg_players) then
call HWBot_SpendGold(pid)
endif
set pid=pid+1
endloop
if HWBot_CountHumans()==0 then
call StartTimerBJ(udg_roundTimer,false,5.00)
endif
endfunction

function HWBot_AutoConfirmExpire takes nothing returns nothing
if udg_hwAutoConfirmTimer!=null then
call DestroyTimer(udg_hwAutoConfirmTimer)
set udg_hwAutoConfirmTimer=null
endif
call TriggerExecute(gg_trg_ModeConfirm)
endfunction

function HWUnlim_UpdateModeUI takes nothing returns nothing
local string msg=""
if udg_hwUnlimCircle!=null then
if udg_hwUnlimitedMode then
call SetUnitColor(udg_hwUnlimCircle,PLAYER_COLOR_RED)
else
call SetUnitColor(udg_hwUnlimCircle,ConvertPlayerColor(12))
endif
endif
if udg_hwUnlimTag!=null then
if udg_hwUnlimitedMode then
set msg="|cffffcc00Unlimited Mode|r - |cff00ff00ON|r (no caps or tech reqs)"
else
set msg="|cffffcc00Unlimited Mode|r - |cffaaaaaaOFF|r (walk in, press U, or -unlim)"
endif
call SetTextTagTextBJ(udg_hwUnlimTag,msg,10.00)
endif
endfunction

function HWUnlim_TogglePreGame takes nothing returns nothing
if udg_hwModeConfirmed then
return
endif
set udg_hwUnlimitedMode=not udg_hwUnlimitedMode
call HWUnlim_UpdateModeUI()
if udg_hwUnlimitedMode then
call DisplayTimedTextToForce(GetPlayersAll(),8.00,"|cffffcc00Unlimited Mode:|r |cff00ff00ON|r")
else
call DisplayTimedTextToForce(GetPlayersAll(),8.00,"|cffffcc00Unlimited Mode:|r |cffff4444OFF|r")
endif
endfunction

function HWUnlim_ApplyForPlayer takes player p returns nothing
local integer i=0
local integer sl=0
local real sx=0.0
local real sy=0.0
local unit u=null
if GetPlayerSlotState(p)!=PLAYER_SLOT_STATE_PLAYING then
return
endif
loop
exitwhen i>60
if udg_UniqueUnits[i]!=0 then
call SetPlayerTechMaxAllowed(p,udg_UniqueUnits[i],-1)
endif
set i=i+1
endloop
call SetPlayerTechMaxAllowed(p,'e009',-1)
call SetPlayerTechMaxAllowed(p,'h015',-1)
call SetPlayerTechMaxAllowed(p,'n016',-1)
call SetPlayerTechMaxAllowed(p,'n00O',-1)
call SetPlayerTechMaxAllowed(p,'e00H',-1)
call SetPlayerTechMaxAllowed(p,'e00B',-1)
call SetPlayerTechMaxAllowed(p,'u00R',-1)
call SetPlayerTechMaxAllowed(p,'h01N',-1)
call SetPlayerTechMaxAllowed(p,'o01H',-1)
call SetPlayerTechMaxAllowed(p,'e00X',-1)
call SetPlayerTechMaxAllowed(p,'e011',-1)
call SetPlayerTechMaxAllowed(p,'u010',-1)
call SetPlayerTechMaxAllowed(p,'u00L',-1)
call SetPlayerTechMaxAllowed(p,'u00E',-1)
call SetPlayerTechMaxAllowed(p,'u00G',-1)
call SetPlayerTechMaxAllowed(p,'u007',-1)
set sl=GetPlayerStartLocation(p)
set sx=GetStartLocationX(sl)
set sy=GetStartLocationY(sl)
if GetPlayerTechCount(p,'h99U',true)==0 then
set u=CreateUnit(p,'h99U',sx,sy,bj_UNIT_FACING)
set u=null
endif
// Defensive fallback if h99U creation ever fails
if GetPlayerTechCount(p,'h00Z',true)==0 then
set u=CreateUnit(p,'h00Z',sx,sy,bj_UNIT_FACING)
set u=null
endif
call ForceRemovePlayerSimple(p,udg_pg250value)
call SetPlayerTechResearched(p,'R006',1)
call SetPlayerTechResearched(p,'R010',1)
endfunction

function HWUnlim_GetHost takes nothing returns player
local integer i=0
local player p=null
local player host=null
loop
exitwhen i>5
set p=Player(i)
if GetPlayerController(p)==MAP_CONTROL_USER and GetPlayerSlotState(p)==PLAYER_SLOT_STATE_PLAYING then
set host=p
exitwhen true
endif
set i=i+1
endloop
set p=null
return host
endfunction

function HWUnlim_Activate takes nothing returns nothing
local integer i=0
if udg_hwUnlimitedApplied then
return
endif
set udg_hwUnlimitedMode=true
set udg_hwUnlimitedApplied=true
loop
exitwhen i>5
call HWUnlim_ApplyForPlayer(Player(i))
set i=i+1
endloop
call DisplayTimedTextToForce(GetPlayersAll(),15.00,"|cffffcc00Unlimited Mode ENABLED|r - all unit caps, warrior prerequisites, and Blacksmith 250-value limits removed!")
endfunction

function HWUnlim_OnCircleEnter takes nothing returns nothing
if GetUnitTypeId(GetTriggerUnit())=='hrdh' and not udg_hwModeConfirmed then
call HWUnlim_TogglePreGame()
endif
endfunction

function HWUnlim_OnAbilityCast takes nothing returns nothing
if GetSpellAbilityId()=='A99U' and not udg_hwModeConfirmed then
call HWUnlim_TogglePreGame()
endif
endfunction

function HWUnlim_OnChat takes nothing returns nothing
local string s=StringCase(GetEventPlayerChatString(),false)
local player host=HWUnlim_GetHost()
if s!="-unlim" and s!="-unlimited" then
return
endif
if host!=null and GetTriggerPlayer()!=host then
return
endif
if not udg_hwModeConfirmed then
call HWUnlim_TogglePreGame()
elseif not udg_hwUnlimitedApplied then
call HWUnlim_Activate()
else
call DisplayTimedTextToForce(GetPlayersAll(),6.00,"|cffffcc00Unlimited Mode|r is already enabled.")
endif
endfunction

function HWUnlim_InitModeUI takes nothing returns nothing
local trigger trCircle=CreateTrigger()
local trigger trCast=CreateTrigger()
local trigger trChat=CreateTrigger()
local player host=HWUnlim_GetHost()
local rect rMode=Rect(-4608.0,2688.0,-2560.0,3712.0)
local integer i=0
set udg_hwUnlimCircle=CreateUnit(Player(PLAYER_NEUTRAL_PASSIVE),'ncp3',-2752.0,3456.0,270.0)
if host!=null then
set udg_hwUnlimHero=CreateUnit(host,'hrdh',-2752.0,3200.0,90.0)
endif
call CreateTextTagLocBJ("",OffsetLocation(GetUnitLoc(udg_hwUnlimCircle),-256.0,128.0),0,10.00,100,100,100,0)
set udg_hwUnlimTag=GetLastCreatedTextTag()
call HWUnlim_UpdateModeUI()
loop
exitwhen i>5
if GetPlayerController(Player(i))==MAP_CONTROL_USER and GetPlayerSlotState(Player(i))==PLAYER_SLOT_STATE_PLAYING then
set udg_hwModeFog[i]=CreateFogModifierRectBJ(true,Player(i),FOG_OF_WAR_VISIBLE,rMode)
endif
call TriggerRegisterPlayerChatEvent(trChat,Player(i),"-unlim",false)
set i=i+1
endloop
call RemoveRect(rMode)
set rMode=null
call TriggerRegisterUnitInRangeSimple(trCircle,100.00,udg_hwUnlimCircle)
call TriggerAddAction(trCircle,function HWUnlim_OnCircleEnter)
call TriggerRegisterAnyUnitEventBJ(trCast,EVENT_PLAYER_UNIT_SPELL_EFFECT)
call TriggerAddAction(trCast,function HWUnlim_OnAbilityCast)
call TriggerAddAction(trChat,function HWUnlim_OnChat)
call DisplayTimedTextToForce(GetPlayersAll(),15.00,"|cff00ff00HINT|r - Press |cffffcc00U|r, enter Unlimited circle, or type |cffffcc00-unlim|r to enable Unlimited Mode.")
set trCircle=null
set trCast=null
set trChat=null
set host=null
endfunction

function HWUnlim_OnModeConfirm takes nothing returns nothing
local integer i=0
set udg_hwModeConfirmed=true
set udg_hwUnlimHero=null
if udg_hwUnlimTag!=null then
call DestroyTextTagBJ(udg_hwUnlimTag)
set udg_hwUnlimTag=null
endif
loop
exitwhen i>5
if udg_hwModeFog[i]!=null then
call DestroyFogModifier(udg_hwModeFog[i])
set udg_hwModeFog[i]=null
endif
set i=i+1
endloop
if udg_hwUnlimitedMode then
call HWUnlim_Activate()
endif
endfunction

function HWBot_HandleModeSelect takes nothing returns nothing
local player human=HWUnlim_GetHost()
local group g=null
local unit u=null
if human!=null then
if human!=Player(0) then
set g=CreateGroup()
call GroupEnumUnitsOfPlayer(g,Player(0),null)
loop
set u=FirstOfGroup(g)
exitwhen u==null
call GroupRemoveUnit(g,u)
if GetUnitTypeId(u)=='hrdh' then
call SetUnitOwner(u,human,true)
endif
endloop
call DestroyGroup(g)
set g=null
endif
if gg_unit_hrdh_0385==null or GetUnitTypeId(gg_unit_hrdh_0385)==0 then
set gg_unit_hrdh_0385=CreateUnit(human,'hrdh',-4090.4,3468.2,337.565)
call CreateUnit(human,'hrdh',-3581.1,3192.5,100.836)
call CreateUnit(human,'hrdh',-3064.2,3471.6,12.942)
endif
call SelectUnitForPlayerSingle(gg_unit_hrdh_0385,human)
call HWUnlim_InitModeUI()
else
call HWUnlim_InitModeUI()
set udg_MSMain=1
set udg_MSSpeed=2
set udg_MSPick=1
set udg_hwAutoConfirmTimer=CreateTimer()
call TimerStart(udg_hwAutoConfirmTimer,1.00,false,function HWBot_AutoConfirmExpire)
endif
set u=null
set human=null
endfunction

function HWTourn_AddTempPlayer takes nothing returns nothing
call ForceAddPlayerSimple(GetEnumPlayer(),udg_roundRobintemp)
endfunction

function HWTourn_ShufflePlayers takes nothing returns nothing
local integer n=0
local integer i=1
call ForceClear(udg_roundRobintemp)
call ForForce(udg_players,function HWTourn_AddTempPlayer)
set udg_roundRobinPlayerId=0
set n=CountPlayersInForceBJ(udg_roundRobintemp)
loop
exitwhen i>n
set udg_roundRobinPlayerId=udg_roundRobinPlayerId+1
set udg_tempPlayer=ForcePickRandomPlayer(udg_roundRobintemp)
set udg_roundRobinPlayer[udg_roundRobinPlayerId]=udg_tempPlayer
call ForceRemovePlayerSimple(udg_tempPlayer,udg_roundRobintemp)
set i=i+1
endloop
endfunction

function HWTourn_AppendCycles takes integer cycles, boolean reshuffle returns nothing
local integer n=CountPlayersInForceBJ(udg_players)
local integer c=1
if reshuffle or udg_roundRobinPlayerId!=n then
call HWTourn_ShufflePlayers()
endif
if n==6 then
set udg_rrDuelLooper=3
loop
exitwhen c>cycles
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="123456"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="132546"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="142635"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="152436"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="162345"
set c=c+1
endloop
elseif n==5 then
set udg_rrDuelLooper=2
loop
exitwhen c>cycles
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1234"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1325"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1435"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1524"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="2345"
set c=c+1
endloop
elseif n==4 then
set udg_rrDuelLooper=2
loop
exitwhen c>cycles
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1234"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1324"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="1423"
set c=c+1
endloop
elseif n==3 then
set udg_rrDuelLooper=1
loop
exitwhen c>cycles
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="12"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="23"
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="13"
set c=c+1
endloop
elseif n==2 then
set udg_rrDuelLooper=1
loop
exitwhen c>cycles
set udg_rrRoundId=udg_rrRoundId+1
set udg_roundRobinRounds[udg_rrRoundId]="12"
set c=c+1
endloop
endif
endfunction

function HWTourn_AppendFixedRounds takes integer targetRounds, boolean reshuffle returns nothing
local integer n=CountPlayersInForceBJ(udg_players)
local integer cycleLen=1
local integer cycles=1
if n==5 or n==6 then
set cycleLen=5
elseif n==3 or n==4 then
set cycleLen=3
elseif n==2 then
set cycleLen=1
else
return
endif
set cycles=targetRounds/cycleLen
if cycles<1 then
set cycles=1
endif
call HWTourn_AppendCycles(cycles,reshuffle)
endfunction
"""
    return init_table + "\n" + core.strip() + "\n"


def patch_war3map_j(j_text: str, archetypes: list[dict], version: str | None = None) -> str:
    j_text = j_text.replace("\r\n", "\n").replace("\r", "\n")

    # Sanity check: no duplicate udg_hw / HWTourn / HWUnlim symbols
    for sym in ("udg_hwBotActive", "HWBot_InitAll", "HWBot_OnRoundEnd", "HWBot_HandleModeSelect", "HWTourn_AppendFixedRounds", "HWUnlim_Activate"):
        if sym in j_text:
            raise RuntimeError(f"Symbol {sym} already exists in war3map.j")

    # 1. Inject globals before first endglobals
    g_block = build_jass_globals(version=version)
    assert "\nendglobals\n" in j_text, "Missing endglobals"
    j_text, n = re.subn(r"(\nendglobals\n)", lambda m: "\n" + g_block + m.group(1), j_text, count=1)
    assert n == 1, "Failed to inject globals"

    # 2. Inject HWBot_* functions right after InitGlobals
    hwbot_code = build_hwbot_functions(archetypes)
    pat_ig = r"(function InitGlobals takes nothing returns nothing\n.*?\nendfunction\n)"
    j_text, n = re.subn(pat_ig, lambda m: m.group(1) + hwbot_code + "\n", j_text, count=1, flags=re.S)
    assert n == 1, "Failed to inject HWBot functions after InitGlobals"

    # 3. Disable legacy AddBot2..6 calls in RunInitializationTriggers
    for k in range(2, 7):
        target = f"call ConditionalTriggerExecute(gg_trg_AddBot{k})"
        assert target in j_text, f"Missing {target}"
        j_text = j_text.replace(target, f"// disabled by HWBot: {target}")

    # 4. Fix Trig_SinglePlayer_Func003C..007C to accept any MAP_CONTROL_COMPUTER difficulty
    for slot_idx in range(1, 6):
        old_sp = f"if((GetAIDifficulty(Player({slot_idx}))==AI_DIFFICULTY_INSANE))then"
        new_sp = f"if((GetPlayerController(Player({slot_idx}))==MAP_CONTROL_COMPUTER))then"
        assert old_sp in j_text, f"Missing {old_sp}"
        j_text = j_text.replace(old_sp, new_sp)

    # 5. Hook StartModeSelect, GameStart, GameRoundEnd
    pat_sms = r"(function Trig_StartModeSelect_Actions takes nothing returns nothing\n.*?call SelectUnitForPlayerSingle\(gg_unit_hrdh_0385,Player\(0\)\)\n)(endfunction)"
    j_text, n = re.subn(pat_sms, lambda m: m.group(1) + "call HWBot_HandleModeSelect()\n" + m.group(2), j_text, count=1, flags=re.S)
    assert n == 1, "Failed to hook Trig_StartModeSelect_Actions"

    pat_gs = r"(function Trig_GameStart_Actions takes nothing returns nothing\n.*?)(\nendfunction)"
    j_text, n = re.subn(pat_gs, lambda m: m.group(1) + "\ncall HWBot_InitAll()" + m.group(2), j_text, count=1, flags=re.S)
    assert n == 1, "Failed to hook Trig_GameStart_Actions"

    pat_gre = r"(function Trig_GameRoundEnd_Actions takes nothing returns nothing\n.*?)(\nendfunction)"
    j_text, n = re.subn(pat_gre, lambda m: m.group(1) + "\ncall HWBot_OnRoundEnd()" + m.group(2), j_text, count=1, flags=re.S)
    assert n == 1, "Failed to hook Trig_GameRoundEnd_Actions"

    # 6. Exempt computers from Kick_AFK and include active players (bots) in GoldPresent/GoldPresentDrug
    old_afk = (
        "function Trig_Kick_AFK_Func002Func001C takes nothing returns boolean\n"
        "if(not(udg_playerValue[GetConvertedPlayerId(GetEnumPlayer())]==0))then"
    )
    new_afk = (
        "function Trig_Kick_AFK_Func002Func001C takes nothing returns boolean\n"
        "if(GetPlayerController(GetEnumPlayer())==MAP_CONTROL_COMPUTER)then\n"
        "return false\n"
        "endif\n"
        "if(not(udg_playerValue[GetConvertedPlayerId(GetEnumPlayer())]==0))then"
    )
    assert old_afk in j_text, "Missing Trig_Kick_AFK_Func002Func001C"
    j_text = j_text.replace(old_afk, new_afk, 1)

    for fn in ("Trig_GoldPresent_Func003002001", "Trig_GoldPresentDrug_Func002002001"):
        old_gp = f"function {fn} takes nothing returns boolean\nreturn(GetPlayerController(GetEnumPlayer())==MAP_CONTROL_USER)\nendfunction"
        new_gp = f"function {fn} takes nothing returns boolean\nreturn IsPlayerInForce(GetEnumPlayer(),udg_players)\nendfunction"
        assert old_gp in j_text, f"Missing {fn}"
        j_text = j_text.replace(old_gp, new_gp, 1)

    # 7. Tournament mode: 15/30/45 fixed rounds (2..6 players), 1-cycle 3+ tie overtime, +45 rounds -em
    old_tourn_min = (
        "function Trig_StartModeSelect_Func007C takes nothing returns boolean\n"
        "if(not(CountPlayersInForceBJ(udg_players)<3))then"
    )
    new_tourn_min = (
        "function Trig_StartModeSelect_Func007C takes nothing returns boolean\n"
        "if(not(CountPlayersInForceBJ(udg_players)<2))then"
    )
    assert old_tourn_min in j_text, "Missing Trig_StartModeSelect_Func007C"
    j_text = j_text.replace(old_tourn_min, new_tourn_min, 1)

    pat_srr = r"function Trig_ScheduleRoundRobin_Actions takes nothing returns nothing\n.*?\nendfunction"
    new_srr = (
        "function Trig_ScheduleRoundRobin_Actions takes nothing returns nothing\n"
        "local integer target=15\n"
        "if udg_MSSpeed==2 then\n"
        "set target=30\n"
        "elseif udg_MSSpeed==3 then\n"
        "set target=45\n"
        "endif\n"
        "call HWTourn_AppendFixedRounds(target,true)\n"
        "endfunction"
    )
    j_text, n = re.subn(pat_srr, lambda m: new_srr, j_text, count=1, flags=re.S)
    assert n == 1, "Failed to patch Trig_ScheduleRoundRobin_Actions"

    old_ot = (
        "call ForForce(udg_winningPlayers,function Trig_GameRoundMain_Func010Func006Func008Func004A)\n"
        "call TriggerExecute(gg_trg_ScheduleRoundRobin)\n"
        "call TriggerExecute(gg_trg_GameRoundEnd)"
    )
    new_ot = (
        "call ForForce(udg_winningPlayers,function Trig_GameRoundMain_Func010Func006Func008Func004A)\n"
        "call HWTourn_AppendCycles(1,true)\n"
        "call TriggerExecute(gg_trg_GameRoundEnd)"
    )
    assert old_ot in j_text, "Missing 3+ tie overtime block in Trig_GameRoundMain_Actions"
    j_text = j_text.replace(old_ot, new_ot, 1)

    old_em = (
        "function Trig_test_endlessTornament_Actions takes nothing returns nothing\n"
        "if(Trig_test_endlessTornament_Func001C())then\n"
        "set udg_MSSpeed=8\n"
        "call TriggerExecute(gg_trg_ScheduleRoundRobin)\n"
        "call TriggerExecute(gg_trg_MultiboardTournament)\n"
        "call DisplayTextToForce(GetPlayersAll(),\"TRIGSTR_7009\")\n"
        "call DisableTrigger(GetTriggeringTrigger())\n"
        "else\n"
        "endif\n"
        "endfunction"
    )
    new_em = (
        "function Trig_test_endlessTornament_Actions takes nothing returns nothing\n"
        "if(Trig_test_endlessTornament_Func001C())then\n"
        "call HWTourn_AppendFixedRounds(45,false)\n"
        "if udg_round>0 and GetLastCreatedMultiboard()!=null then\n"
        "call MultiboardSetTitleText(GetLastCreatedMultiboard(),((\"Region - Tournament - [|cffffffffRound \"+I2S(udg_round))+((\"/\"+I2S(udg_rrRoundId))+\"|r]\")))\n"
        "endif\n"
        "call DisplayTextToForce(GetPlayersAll(),\"TRIGSTR_7009\")\n"
        "call DisableTrigger(GetTriggeringTrigger())\n"
        "else\n"
        "endif\n"
        "endfunction"
    )
    assert old_em in j_text, "Missing Trig_test_endlessTornament_Actions"
    j_text = j_text.replace(old_em, new_em, 1)

    # 8. Runtime Unlimited Mode hooks (ModeConfirm, Set_Unique_Units, GetSoldierUpgrade, SellUnit)
    pat_mc = r"(function Trig_ModeConfirm_Actions takes nothing returns nothing\n.*?)(\nendfunction)"
    j_text, n = re.subn(pat_mc, lambda m: m.group(1) + "\ncall HWUnlim_OnModeConfirm()" + m.group(2), j_text, count=1, flags=re.S)
    assert n == 1, "Failed to hook Trig_ModeConfirm_Actions"

    pat_suu = (
        r"(function Trig_Set_Unique_Units_Actions takes nothing returns nothing\n"
        r".*?set udg_UniqueUnits\[60\]='h02H'\n)"
        r"(set bj_forLoopAIndex=0\n.*?call ForForce\(GetPlayersAll\(\),function Trig_Set_Unique_Units_Func079A\)\n)"
        r"(endfunction)"
    )
    j_text, n = re.subn(
        pat_suu,
        lambda m: (
            m.group(1)
            + "if not (udg_hwModeConfirmed and udg_hwUnlimitedMode) then\n"
            + m.group(2)
            + "endif\n"
            + m.group(3)
        ),
        j_text,
        count=1,
        flags=re.S,
    )
    assert n == 1, "Failed to guard Trig_Set_Unique_Units_Actions with udg_hwUnlimitedMode"

    cap_guards = [
        "call SetPlayerTechMaxAllowedSwap('u00G',0,GetOwningPlayer(GetTriggerUnit()))",
        "call SetPlayerTechMaxAllowedSwap('u007',0,GetOwningPlayer(GetTriggerUnit()))",
        "call SetPlayerTechMaxAllowedSwap('u00G',1,GetOwningPlayer(udg_soldedUnit[udg_pRR]))",
        "call SetPlayerTechMaxAllowedSwap('u007',1,GetOwningPlayer(udg_soldedUnit[udg_pRR]))",
    ]
    for cap_call in cap_guards:
        assert j_text.count(cap_call) == 1, f"Expected exactly 1 occurrence of {cap_call!r}"
        j_text = j_text.replace(cap_call, f"if not udg_hwUnlimitedMode then\n{cap_call}\nendif", 1)

    return j_text.replace("\n", "\r\n")


def parse_raw_objmods(data: bytes, *, levels: bool) -> tuple[int, list[list]]:
    """Parse WC3 objmods (w3u/w3a/w3q) losslessly into mutable entry/mod lists."""
    pos = 0

    def i32() -> int:
        nonlocal pos
        v, = struct.unpack_from("<i", data, pos)
        pos += 4
        return v

    ver = i32()
    assert ver in (2, 3), f"Unexpected objmods version {ver}"
    tables: list[list] = []

    for _table in range(2):
        cnt = i32()
        entries: list = []
        for _ in range(cnt):
            bid = data[pos : pos + 4]
            nid = data[pos + 4 : pos + 8]
            pos += 8
            set_flag: bytes | None = None
            if ver >= 3:
                sets = i32()
                assert sets == 1, f"Unsupported set count {sets}"
                set_flag = data[pos : pos + 4]
                pos += 4
            mcnt = i32()
            mods: list = []
            for _ in range(mcnt):
                mid = data[pos : pos + 4]
                pos += 4
                vtype = i32()
                lvl_ptr = data[pos : pos + 8] if levels else None
                if levels:
                    pos += 8
                if vtype in (0, 1, 2):
                    raw_val = data[pos : pos + 4]
                    pos += 4
                elif vtype == 3:
                    end = data.index(b"\x00", pos)
                    raw_val = data[pos : end + 1]
                    pos = end + 1
                else:
                    raise ValueError(f"Unknown objmods vtype {vtype}")
                end_marker = data[pos : pos + 4]
                pos += 4
                mods.append([mid, vtype, lvl_ptr, raw_val, end_marker])
            entries.append([bid, nid, set_flag, mods])
        tables.append(entries)

    assert pos == len(data), f"Trailing objmods bytes: {pos} != {len(data)}"
    return ver, tables


def serialize_raw_objmods(ver: int, tables: list[list]) -> bytes:
    out = bytearray(struct.pack("<i", ver))
    for entries in tables:
        out.extend(struct.pack("<i", len(entries)))
        for bid, nid, set_flag, mods in entries:
            out.extend(bid)
            out.extend(nid)
            if ver >= 3:
                out.extend(struct.pack("<i", 1))
                out.extend(set_flag or b"\x00\x00\x00\x00")
            out.extend(struct.pack("<i", len(mods)))
            for mid, vtype, lvl_ptr, raw_val, end_marker in mods:
                out.extend(mid)
                out.extend(struct.pack("<i", vtype))
                if lvl_ptr is not None:
                    out.extend(lvl_ptr)
                out.extend(raw_val)
                out.extend(end_marker)
    return bytes(out)


def _set_objmod(
    mods: list,
    mid: bytes,
    vtype: int,
    raw_val: bytes,
    *,
    lvl_ptr: bytes | None = None,
    end_marker: bytes = b"\x00\x00\x00\x00",
) -> None:
    for m in mods:
        if m[0] == mid:
            m[1] = vtype
            m[3] = raw_val
            return
    mods.append([mid, vtype, lvl_ptr, raw_val, end_marker])


def patch_w3u_runtime_unlimited(data: bytes, apply: bool = True) -> tuple[bytes, dict]:
    """Wire udep='h99U' on all unit-type prerequisites, add 'A99U' to 'hrdh', and add dummy 'h99U'."""
    ver, tables = parse_raw_objmods(data, levels=False)
    if not apply:
        return serialize_raw_objmods(ver, tables), {"udep_count": 0, "added_h99u": False, "updated_hrdh": False}

    req_unit_ids: set[bytes] = set()
    for entries in tables:
        for _bid, _nid, _sf, mods in entries:
            for mid, vtype, _lp, raw_val, _em in mods:
                if mid == b"ureq" and vtype == 3:
                    val_str = raw_val[:-1]
                    for tok in val_str.split(b","):
                        tok = tok.strip()
                        if len(tok) == 4 and not tok.startswith(b"R"):
                            req_unit_ids.add(tok)

    udep_count = 0
    updated_hrdh = False
    h00z_mods: list | None = None
    existing_custom_ids = {nid for _bid, nid, _sf, _m in tables[1]}
    assert b"h99U" not in existing_custom_ids, "h99U already exists in war3map.w3u"

    for tbl_idx, entries in enumerate(tables):
        for bid, nid, _sf, mods in entries:
            uid = bid if nid == b"\x00\x00\x00\x00" else nid
            if uid == b"h00Z":
                h00z_mods = [list(m) for m in mods]
            if uid in req_unit_ids:
                end_m = bid if tbl_idx == 0 else b"\x00\x00\x00\x00"
                _set_objmod(mods, b"udep", 3, b"h99U\x00", end_marker=end_m)
                udep_count += 1
            if uid == b"hrdh":
                _set_objmod(mods, b"uabi", 3, b"Avul,A01Z,A99U\x00", end_marker=bid)
                updated_hrdh = True

    assert updated_hrdh, "Missing 'hrdh' entry in war3map.w3u"
    assert h00z_mods is not None, "Missing 'h00Z' entry in war3map.w3u"

    _set_objmod(h00z_mods, b"ugol", 0, struct.pack("<i", 0))
    _set_objmod(h00z_mods, b"ubld", 0, struct.pack("<i", 1))
    _set_objmod(h00z_mods, b"ufoo", 0, struct.pack("<i", 0))
    _set_objmod(h00z_mods, b"upoi", 0, struct.pack("<i", 0))
    _set_objmod(h00z_mods, b"unam", 3, b"Unlimited Mode\x00")
    _set_objmod(h00z_mods, b"utip", 3, b"Unlimited Mode\x00")
    _set_objmod(h00z_mods, b"utub", 3, b"\x00")
    _set_objmod(h00z_mods, b"uhot", 3, b"\x00")
    tables[1].append([b"hhou", b"h99U", None if ver < 3 else b"\x00\x00\x00\x00", h00z_mods])

    return serialize_raw_objmods(ver, tables), {
        "udep_count": udep_count,
        "added_h99u": True,
        "updated_hrdh": updated_hrdh,
    }


def patch_w3a_runtime_unlimited(data: bytes, apply: bool = True) -> tuple[bytes, dict]:
    """Clone 'A01Z' into '[U] Unlimited Mode' ('A99U') ability in war3map.w3a."""
    ver, tables = parse_raw_objmods(data, levels=True)
    if not apply:
        return serialize_raw_objmods(ver, tables), {"added_a99u": False}

    existing_custom_ids = {nid for _bid, nid, _sf, _m in tables[1]}
    assert b"A99U" not in existing_custom_ids, "A99U already exists in war3map.w3a"

    a01z_mods: list | None = None
    for _bid, nid, _sf, mods in tables[1]:
        if nid == b"A01Z":
            a01z_mods = [list(m) for m in mods]
            break
    assert a01z_mods is not None, "Missing 'A01Z' in war3map.w3a"

    _set_objmod(a01z_mods, b"anam", 3, b"Unlimited Mode\x00", lvl_ptr=struct.pack("<ii", 0, 0))
    _set_objmod(a01z_mods, b"aart", 3, b"ReplaceableTextures\\CommandButtons\\BTNStarfall.blp\x00", lvl_ptr=struct.pack("<ii", 0, 0))
    _set_objmod(a01z_mods, b"atp1", 3, b"[|cffffcc00U|r] Unlimited Mode\x00", lvl_ptr=struct.pack("<ii", 1, 0))
    _set_objmod(
        a01z_mods,
        b"aub1",
        3,
        b"Toggle Unlimited Mode (unlocks all warriors, Blacksmith upgrades, and unit caps). Also available anytime via |cffffcc00-unlim|r.\x00",
        lvl_ptr=struct.pack("<ii", 1, 0),
    )
    _set_objmod(a01z_mods, b"Ans5", 3, b"webon\x00", lvl_ptr=struct.pack("<ii", 1, 5))
    _set_objmod(a01z_mods, b"ahky", 3, b"U\x00", lvl_ptr=struct.pack("<ii", 0, 0))
    _set_objmod(a01z_mods, b"abpx", 0, struct.pack("<i", 2), lvl_ptr=struct.pack("<ii", 0, 0))
    _set_objmod(a01z_mods, b"abpy", 0, struct.pack("<i", 2), lvl_ptr=struct.pack("<ii", 0, 0))
    tables[1].append([b"AAns", b"A99U", None if ver < 3 else b"\x00\x00\x00\x00", a01z_mods])

    return serialize_raw_objmods(ver, tables), {"added_a99u": True}


def patch_wts_title(
    wts_text: str,
    title: str = NEW_TITLE,
    *,
    version: str | None = None,
) -> str:
    updates = {
        2334: title,
        1815: "|cffffcc00Short|r - 15 rounds.",
        1816: "|cffffcc00Medium|r - 30 rounds.",
        1817: "|cffffcc00Long|r - 45 rounds.",
        1849: "Tournament unavailable with <2 players.",
    }
    out = wts_text
    for sid, val in updates.items():
        pat = rf"(STRING\s+{sid}\s*\r?\n\{{\r?\n)(.*?)(\r?\n\}})"
        out, n = re.subn(pat, lambda m, v=val: m.group(1) + v + m.group(3), out, count=1, flags=re.S)
        assert n == 1, f"Failed to update STRING {sid} in war3map.wts"

    ver_tag = f" v{version}" if version else ""
    desc_prefix = (
        f"|cffffcc00Holy Wars{ver_tag}|r (Unlimited Mode via Mode Select [U] or |cffffcc00-unlim|r)|n|n"
    )
    pat_desc = r"(STRING\s+5327\s*\r?\n\{\r?\n)(.*?)(\r?\n\})"
    out, n_desc = re.subn(
        pat_desc,
        lambda m: m.group(1) + desc_prefix + m.group(2) + m.group(3),
        out,
        count=1,
        flags=re.S,
    )
    assert n_desc == 1, "Failed to update STRING 5327 in war3map.wts"

    limit_pat = (
        r"((?:\|n)+[ \t]*(?:\|c[0-9a-fA-F]{8})*YOU CAN[ \t]+HA"
        r"(?:\|c[0-9a-fA-F]{8})*VE[ \t]+(?:ONLY[ \t]+)?(?:ONE|FOUR|\d+)[ \t]+"
        r"(?:\|c[0-9a-fA-F]{8})*UNITS?[ \t]+AT[ \t]+TIME\.?)([ \t]*(?:\|r)?[ \t]*)"
    )
    out, n_annotated = re.subn(limit_pat, r"\1 (Normal Mode)\2", out, flags=re.I)
    assert n_annotated == 27, f"Expected 27 unit-limit tooltip footers, annotated {n_annotated}"
    return out


def build(
    variant_key: str = "bots",
    *,
    version: SemVer | str | None = None,
    out_dir: Path | None = None,
    base_map: Path | None = None,
    verify_base_hash: bool = True,
    paths: ProjectPaths | None = None,
) -> Path:
    p = paths or PATHS
    v = VARIANTS[variant_key]
    ver = (
        version
        if isinstance(version, SemVer)
        else (SemVer.parse(version) if version else read_version(p.version_file))
    )
    ver_str = str(ver)
    orig_map = Path(base_map) if base_map else p.base_map
    if not orig_map.is_file():
        raise FileNotFoundError(f"Base map not found: {orig_map}")
    if verify_base_hash:
        actual_sha = file_sha256(orig_map)
        if actual_sha != BASE_MAP_SHA256:
            raise RuntimeError(
                f"Base map SHA-256 mismatch for {orig_map}: got {actual_sha}, expected {BASE_MAP_SHA256}"
            )

    target_dir = Path(out_dir) if out_dir else p.build_dir
    out_map = target_dir / v.filename(ver_str)
    title = v.title(ver_str)

    data = json.loads(p.arch_json.read_text(encoding="utf-8"))
    archetypes = data["archetypes"]
    arch = ma.MPQArchive.open(orig_map)
    names = [n for n in arch.listfile() if n not in ("(listfile)", "(attributes)")]
    files = {n: arch.read(n) for n in names}

    j_orig = files["war3map.j"].decode("utf-8", "replace")
    j_new = patch_war3map_j(j_orig, archetypes, version=ver_str)
    files["war3map.j"] = j_new.encode("utf-8")

    w3u_new, u_stats = patch_w3u_runtime_unlimited(files["war3map.w3u"], apply=True)
    assert u_stats["udep_count"] == 68 and u_stats["added_h99u"] and u_stats["updated_hrdh"], u_stats
    files["war3map.w3u"] = w3u_new

    w3a_new, a_stats = patch_w3a_runtime_unlimited(files["war3map.w3a"], apply=True)
    assert a_stats["added_a99u"], a_stats
    files["war3map.w3a"] = w3a_new

    wts_orig = files["war3map.wts"].decode("utf-8", "replace")
    files["war3map.wts"] = patch_wts_title(
        wts_orig, title=title, version=ver_str
    ).encode("utf-8")

    assert "fullscreen.blp" in files, "Missing fullscreen.blp in original archive"
    assert "war3mappreview.tga" in files, "Missing war3mappreview.tga in original archive"
    assert p.loading_png.is_file(), f"Missing {p.loading_png}"
    assert p.preview_png.is_file(), f"Missing {p.preview_png}"
    loading_blp = build_loading_blp(p.loading_png)
    preview_tga = build_preview_tga(p.preview_png)
    files["fullscreen.blp"] = loading_blp
    files["war3mappreview.tga"] = preview_tga

    new_prefix = ma.update_hm3w_title(arch.prefix, title)
    out_bytes = ma.write_w3x(files, new_prefix)
    atomic_write_bytes(out_map, out_bytes)
    atomic_write_text(target_dir / v.script_dump, j_new)
    print(
        f"Built [{v.key}] v{ver_str} -> {out_map} ({len(out_bytes)} bytes, war3map.j {len(j_new)} chars, "
        f"udep={u_stats['udep_count']}, fullscreen.blp {len(loading_blp)}B, war3mappreview.tga {len(preview_tga)}B)"
    )
    return out_map


def write_build_manifest(
    out_dir: Path,
    version: SemVer | str,
    built_paths: dict[str, Path],
    base_map: Path,
    root: Path | None = None,
) -> Path:
    ver_str = str(version)
    manifest = {
        "version": ver_str,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git": git_info(root or ROOT),
        "base_map": {
            "filename": base_map.name,
            "path": str(base_map),
            "sha256": file_sha256(base_map),
        },
        "artifacts": {
            key: {
                "filename": path.name,
                "size": path.stat().st_size,
                "sha256": file_sha256(path),
                "title": VARIANTS[key].title(ver_str),
            }
            for key, path in built_paths.items()
        },
    }
    manifest_path = out_dir / "build-manifest.json"
    atomic_write_text(manifest_path, json.dumps(manifest, indent=2) + "\n")
    return manifest_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build unified Holy Wars map.")
    ap.add_argument("--variant", choices=VARIANT_CHOICES, default="all")
    ap.add_argument("--version", default=None, help="Override SemVer (default: VERSION file)")
    ap.add_argument("--out-dir", type=Path, default=None, help="Override build output directory")
    ap.add_argument("--base-map", type=Path, default=None, help="Override base HolyWarAnniversaryFinal.w3x")
    ap.add_argument("--allow-unverified-base", action="store_true", help="Skip base map SHA-256 check")
    args = ap.parse_args()

    ver = SemVer.parse(args.version) if args.version else read_version(PATHS.version_file)
    out_dir = args.out_dir or PATHS.build_dir
    base_map = args.base_map or ORIG_MAP
    keys = resolve_variant_keys(args.variant)
    built: dict[str, Path] = {}
    for k in keys:
        built[k] = build(
            k,
            version=ver,
            out_dir=out_dir,
            base_map=base_map,
            verify_base_hash=not args.allow_unverified_base,
            paths=PATHS,
        )
    mpath = write_build_manifest(out_dir, ver, built, base_map, ROOT)
    print(f"Wrote build manifest: {mpath}")
