# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-09

### Changed
- Renamed the unified map title and filename to **Holy Wars** (`HolyWars_v1.1.0.w3x`, lobby title `Holy Wars v1.1.0`) and removed `Bots Edition` from the in-game map description (`STRING 5327`).
- Merged the `HolyWar_Unlimited` fork into the single unified `Holy Wars` map while keeping `--variant unlimited` as a deprecated alias with a migration warning.
- `release.py deploy --prune-old` strictly archives only exact legacy editions (`HolyWarAnniversaryFinal_Bots`, `HolyWar_Unlimited`) and SemVer-tagged releases into `_archive` without touching custom maps or overwriting distinct archives.
- Annotated the 27 unit-limit tooltips with `(Normal Mode)` so unit descriptions stay accurate in both modes.

### Added
- Runtime **Unlimited Mode** toggle during Mode Select via the dedicated Unlimited selector hero & Circle of Power (with Mode Select fog reveal and `Trig_Set_Unique_Units_Actions` race guard) or `[U]` (`A99U`) ability on the selector hero.
- Dynamic host handoff (`HWUnlim_GetHost`) for `-unlim`/`-unlimited` chat commands across active human slots and automatic Mode Select hero recovery when slot 1 is empty or bot-controlled.
- Dynamic `udep='h99U'` dependency-equivalent wiring across all 68 required unit types in `war3map.w3u` so normal games keep standard tech trees and caps until Unlimited Mode is activated.

## [1.0.0] - 2026-12-09

### Added
- Automated bot AI supporting 22 archetypes across Easy, Normal, and Insane difficulties.
- Tournament scheduling overhaul for 2 to 6 players across 15, 30, and 45 rounds with `-em` (+45 rounds) and 1-cycle tie overtime.
- Custom loading screen (`fullscreen.blp`) and map preview (`war3mappreview.tga`) assets for both map editions.
- Unlimited map variant (`HolyWar_Unlimited`) with unit caps and tech requirements removed while keeping DarkGift intact.
- SemVer versioning (`VERSION`), shared build configuration, read-only map verification, and idempotent release deployment pipeline.
