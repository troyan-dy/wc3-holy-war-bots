"""Build HolyWarAnniversaryFinal_Bots.w3x from a read-only original .w3x + data/bot_archetypes.json."""
from __future__ import annotations

import argparse
import io
import json
import re
import struct
import sys
from datetime import datetime, timezone
import io
import json
import re
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpq_archive as ma
from project_config import (
    BASE_MAP_SHA256,
    VARIANTS,
    MapVariant,
    SemVer,
    atomic_write_bytes,
    atomic_write_text,
    file_sha256,
    git_info,
    import_wc3mcp_modules,
    load_paths,
    read_version,
)

PATHS = load_paths()
ROOT = PATHS.root
ORIG_MAP = PATHS.base_map
ARCH_JSON = PATHS.arch_json
ART_DIR = PATHS.art_dir
LOADING_PNG = PATHS.loading_png
PREVIEW_PNG = PATHS.preview_png
NEW_TITLE = VARIANTS["bots"].base_title
BUILD_MAP = PATHS.build_dir / VARIANTS["bots"].legacy_filename


def _import_wc3_blp():
    blp, _reader = import_wc3mcp_modules()
    return blp


def apply_unlimited_banner(im: Image.Image) -> Image.Image:
    orig_mode = im.mode
    base = im.convert("RGBA")
    w, h = base.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    border = max(3, w // 64)
    y0 = int(h * 0.64)
    y1 = h - border
    gold = (255, 204, 48, 255)
    draw.rectangle([0, y0, w, h], fill=(16, 8, 12, 222))
    draw.rectangle([0, 0, w - 1, h - 1], outline=gold, width=border)
    draw.line([(0, y0), (w, y0)], fill=gold, width=max(2, h // 100))

    font_path = r"C:\Windows\Fonts\impact.ttf"
    f_top = ImageFont.truetype(font_path, int(h * 0.105))
    f_bot = ImageFont.truetype(font_path, int(h * 0.165))
    sw_top = max(2, h // 96)
    sw_bot = max(3, h // 64)

    t1, t2 = "HOLY WAR", "UNLIMITED"
    b1 = draw.textbbox((0, 0), t1, font=f_top, stroke_width=sw_top)
    b2 = draw.textbbox((0, 0), t2, font=f_bot, stroke_width=sw_bot)
    w1, h1 = b1[2] - b1[0], b1[3] - b1[1]
    w2, h2 = b2[2] - b2[0], b2[3] - b2[1]
    gap = max(2, h // 64)
    top_y = y0 + max(2, (y1 - y0 - (h1 + gap + h2)) // 2)

    draw.text(((w - w1) // 2 - b1[0], top_y - b1[1]), t1, font=f_top, fill=(255, 248, 225, 255), stroke_width=sw_top, stroke_fill=(0, 0, 0, 255))
    draw.text(((w - w2) // 2 - b2[0], top_y + h1 + gap - b2[1]), t2, font=f_bot, fill=(255, 208, 32, 255), stroke_width=sw_bot, stroke_fill=(0, 0, 0, 255))

    composited = Image.alpha_composite(base, overlay)
    return composited if orig_mode == "RGBA" else composited.convert(orig_mode)


def build_loading_blp(png_path: Path, unlimited_banner: bool = False) -> bytes:
    blp = _import_wc3_blp()
    with Image.open(png_path) as src:
        im = src.convert("RGBA").resize((512, 512), Image.Resampling.LANCZOS)
    if unlimited_banner:
        im = apply_unlimited_banner(im)
    return blp.encode(im, compression=0, quality=90, mipmaps=True, alpha_bits=8)


def build_preview_tga(png_path: Path, unlimited_banner: bool = False) -> bytes:
    with Image.open(png_path) as src:
        im = src.convert("RGB")
        w, h = im.size
        if w != h:
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            im = im.crop((left, top, left + side, top + side))
        im = im.resize((256, 256), Image.Resampling.LANCZOS)
    if unlimited_banner:
        im = apply_unlimited_banner(im)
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

function HWBot_HandleModeSelect takes nothing returns nothing
local integer i=1
local player human=null
local player p=null
if not HWBot_IsBot(Player(0)) then
return
endif
loop
exitwhen i>6
set p=ConvertedPlayer(i)
if GetPlayerController(p)==MAP_CONTROL_USER and GetPlayerSlotState(p)==PLAYER_SLOT_STATE_PLAYING then
set human=p
exitwhen true
endif
set i=i+1
endloop
if human!=null then
call SetUnitOwner(gg_unit_hrdh_0385,human,true)
call SelectUnitForPlayerSingle(gg_unit_hrdh_0385,human)
else
set udg_MSMain=1
set udg_MSSpeed=2
set udg_MSPick=1
set udg_hwAutoConfirmTimer=CreateTimer()
call TimerStart(udg_hwAutoConfirmTimer,1.00,false,function HWBot_AutoConfirmExpire)
endif
set human=null
set p=null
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

    # Sanity check: no duplicate udg_hw / HWTourn symbols
    for sym in ("udg_hwBotActive", "HWBot_InitAll", "HWBot_OnRoundEnd", "HWBot_HandleModeSelect", "HWTourn_AppendFixedRounds"):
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

    return j_text.replace("\n", "\r\n")


def clear_objmods_field(
    data: bytes,
    *,
    levels: bool,
    field_id: bytes,
    only_value: bytes | None = None,
    apply: bool = True,
) -> tuple[bytes, int]:
    """Losslessly clear matching non-empty string entries in WC3 objmods (w3u/w3q) to empty cstring."""
    pos = 0

    def i32() -> int:
        nonlocal pos
        v, = struct.unpack_from("<i", data, pos)
        pos += 4
        return v

    ver = i32()
    assert ver in (2, 3), f"Unexpected objmods version {ver}"
    out = bytearray()
    last_copied = 0
    cleared = 0

    for _table in range(2):
        cnt = i32()
        for _ in range(cnt):
            pos += 8  # base_id + new_id
            if ver >= 3:
                sets = i32()
                assert sets == 1, f"Unsupported set count {sets}"
                pos += 4  # set_flag
            mcnt = i32()
            for _ in range(mcnt):
                mid = data[pos : pos + 4]
                pos += 4
                vtype = i32()
                if levels:
                    pos += 8  # lvl + ptr
                if vtype in (0, 1, 2):
                    pos += 4
                elif vtype == 3:
                    val_start = pos
                    end = data.index(b"\x00", pos)
                    payload = data[val_start:end]
                    pos = end + 1
                    if apply and mid == field_id and payload and (only_value is None or payload == only_value):
                        out.extend(data[last_copied:val_start])
                        out.extend(b"\x00")
                        last_copied = pos
                        cleared += 1
                else:
                    raise ValueError(f"Unknown objmods vtype {vtype}")
                pos += 4  # end marker

    assert pos == len(data), f"Trailing objmods bytes: {pos} != {len(data)}"
    out.extend(data[last_copied:])
    return bytes(out), cleared


def clear_w3u_requirements(data: bytes, clear_ureq: bool = True) -> tuple[bytes, int]:
    return clear_objmods_field(data, levels=False, field_id=b"ureq", only_value=None, apply=clear_ureq)


def clear_w3q_h00z_requirements(data: bytes, clear_greq: bool = True) -> tuple[bytes, int]:
    return clear_objmods_field(data, levels=True, field_id=b"greq", only_value=b"h00Z", apply=clear_greq)


def patch_war3map_j_unlimited(j_text: str) -> str:
    """Remove per-player unit count limits while keeping udg_UniqueUnits[] intact for DarkGift."""
    j = j_text.replace("\r\n", "\n").replace("\r", "\n")

    pat_suu = (
        r"(function Trig_Set_Unique_Units_Actions takes nothing returns nothing\n"
        r".*?set udg_UniqueUnits\[60\]='h02H'\n)"
        r"set bj_forLoopAIndex=0\n.*?call ForForce\(GetPlayersAll\(\),function Trig_Set_Unique_Units_Func079A\)\n"
        r"(endfunction)"
    )
    j, n = re.subn(
        pat_suu,
        lambda m: m.group(1) + "// unlimited: unit count limits disabled\n" + m.group(2),
        j,
        count=1,
        flags=re.S,
    )
    assert n == 1, "Failed to patch Trig_Set_Unique_Units_Actions for unlimited"

    single_replacements = [
        (
            "call SetPlayerTechMaxAllowedSwap('u00G',0,GetOwningPlayer(GetTriggerUnit()))",
            "// unlimited: disabled u00G cap",
        ),
        (
            "call SetPlayerTechMaxAllowedSwap('u007',0,GetOwningPlayer(GetTriggerUnit()))",
            "// unlimited: disabled u007 cap",
        ),
        (
            "call SetPlayerTechMaxAllowedSwap('u00G',1,GetOwningPlayer(udg_soldedUnit[udg_pRR]))",
            "// unlimited: disabled u00G sell cap",
        ),
        (
            "call SetPlayerTechMaxAllowedSwap('u007',1,GetOwningPlayer(udg_soldedUnit[udg_pRR]))",
            "// unlimited: disabled u007 sell cap",
        ),
    ]
    for old, new in single_replacements:
        assert j.count(old) == 1, f"Expected exactly 1 occurrence of {old!r}, found {j.count(old)}"
        j = j.replace(old, new, 1)

    return j.replace("\n", "\r\n")


def patch_wts_title(
    wts_text: str,
    title: str = NEW_TITLE,
    *,
    version: str | None = None,
    strip_unit_limits: bool = False,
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

    desc_prefix: str | None = None
    if strip_unit_limits:
        tag = f"UNLIMITED v{version}" if version else "UNLIMITED"
        desc_prefix = (
            f"|cffffcc00{tag}:|r All warriors and Blacksmith upgrades unlocked with no unit caps or 250 value requirement.|n|n"
        )
    elif version:
        desc_prefix = f"|cffffcc00Bots Edition v{version}|r|n|n"

    if desc_prefix is not None:
        pat_desc = r"(STRING\s+5327\s*\r?\n\{\r?\n)(.*?)(\r?\n\})"
        out, n_desc = re.subn(
            pat_desc,
            lambda m: m.group(1) + desc_prefix + m.group(2) + m.group(3),
            out,
            count=1,
            flags=re.S,
        )
        assert n_desc == 1, "Failed to update STRING 5327 in war3map.wts"

    if strip_unit_limits:
        limit_pat = (
            r"(?:\|n)+[ \t]*(?:\|c[0-9a-fA-F]{8})*YOU CAN[ \t]+HA"
            r"(?:\|c[0-9a-fA-F]{8})*VE[ \t]+(?:ONLY[ \t]+)?(?:ONE|FOUR|\d+)[ \t]+"
            r"(?:\|c[0-9a-fA-F]{8})*UNITS?[ \t]+AT[ \t]+TIME\.?[ \t]*(?:\|r)?[ \t]*"
        )
        out, n_stripped = re.subn(limit_pat, "", out, flags=re.I)
        assert n_stripped == 27, f"Expected 27 unit-limit tooltip footers, stripped {n_stripped}"
    return out


def build(
    variant_key: str = "bots",
    *,
    version: SemVer | str | None = None,
    out_dir: Path | None = None,
    base_map: Path | None = None,
    verify_base_hash: bool = True,
) -> Path:
    v = VARIANTS[variant_key]
    ver = (
        version
        if isinstance(version, SemVer)
        else (SemVer.parse(version) if version else read_version(PATHS.version_file))
    )
    ver_str = str(ver)
    orig_map = Path(base_map) if base_map else ORIG_MAP
    if not orig_map.is_file():
        raise FileNotFoundError(f"Base map not found: {orig_map}")
    if verify_base_hash:
        actual_sha = file_sha256(orig_map)
        if actual_sha != BASE_MAP_SHA256:
            raise RuntimeError(
                f"Base map SHA-256 mismatch for {orig_map}: got {actual_sha}, expected {BASE_MAP_SHA256}"
            )

    target_dir = Path(out_dir) if out_dir else PATHS.build_dir
    out_map = target_dir / v.filename(ver_str)
    title = v.title(ver_str)

    data = json.loads(ARCH_JSON.read_text(encoding="utf-8"))
    archetypes = data["archetypes"]
    arch = ma.MPQArchive.open(orig_map)
    names = [n for n in arch.listfile() if n not in ("(listfile)", "(attributes)")]
    files = {n: arch.read(n) for n in names}

    j_orig = files["war3map.j"].decode("utf-8", "replace")
    j_new = patch_war3map_j(j_orig, archetypes, version=ver_str)
    if v.unlimited_units:
        j_new = patch_war3map_j_unlimited(j_new)
        w3u_new, cleared = clear_w3u_requirements(files["war3map.w3u"], clear_ureq=True)
        assert cleared == 131, f"Expected 131 cleared ureq entries, got {cleared}"
        files["war3map.w3u"] = w3u_new
        w3q_new, cleared_q = clear_w3q_h00z_requirements(files["war3map.w3q"], clear_greq=True)
        assert cleared_q == 6, f"Expected 6 cleared h00Z greq entries in w3q, got {cleared_q}"
        files["war3map.w3q"] = w3q_new
    files["war3map.j"] = j_new.encode("utf-8")

    wts_orig = files["war3map.wts"].decode("utf-8", "replace")
    files["war3map.wts"] = patch_wts_title(
        wts_orig, title=title, version=ver_str, strip_unit_limits=v.unlimited_units
    ).encode("utf-8")

    assert "fullscreen.blp" in files, "Missing fullscreen.blp in original archive"
    assert "war3mappreview.tga" in files, "Missing war3mappreview.tga in original archive"
    assert LOADING_PNG.is_file(), f"Missing {LOADING_PNG}"
    assert PREVIEW_PNG.is_file(), f"Missing {PREVIEW_PNG}"
    loading_blp = build_loading_blp(LOADING_PNG, unlimited_banner=v.unlimited_units)
    preview_tga = build_preview_tga(PREVIEW_PNG, unlimited_banner=v.unlimited_units)
    files["fullscreen.blp"] = loading_blp
    files["war3mappreview.tga"] = preview_tga

    new_prefix = ma.update_hm3w_title(arch.prefix, title)
    out_bytes = ma.write_w3x(files, new_prefix)
    atomic_write_bytes(out_map, out_bytes)
    atomic_write_text(target_dir / v.script_dump, j_new)
    print(
        f"Built [{v.key}] v{ver_str} -> {out_map} ({len(out_bytes)} bytes, war3map.j {len(j_new)} chars, "
        f"fullscreen.blp {len(loading_blp)}B, war3mappreview.tga {len(preview_tga)}B)"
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
    ap = argparse.ArgumentParser(description="Build Holy War Bots map variants.")
    ap.add_argument("--variant", choices=("bots", "unlimited", "all"), default="all")
    ap.add_argument("--version", default=None, help="Override SemVer (default: VERSION file)")
    ap.add_argument("--out-dir", type=Path, default=None, help="Override build output directory")
    ap.add_argument("--base-map", type=Path, default=None, help="Override base HolyWarAnniversaryFinal.w3x")
    ap.add_argument("--allow-unverified-base", action="store_true", help="Skip base map SHA-256 check")
    args = ap.parse_args()

    ver = SemVer.parse(args.version) if args.version else read_version(PATHS.version_file)
    out_dir = args.out_dir or PATHS.build_dir
    base_map = args.base_map or ORIG_MAP
    keys = tuple(VARIANTS.keys()) if args.variant == "all" else (args.variant,)
    built: dict[str, Path] = {}
    for k in keys:
        built[k] = build(
            k,
            version=ver,
            out_dir=out_dir,
            base_map=base_map,
            verify_base_hash=not args.allow_unverified_base,
        )
    mpath = write_build_manifest(out_dir, ver, built, base_map, ROOT)
    print(f"Wrote build manifest: {mpath}")
