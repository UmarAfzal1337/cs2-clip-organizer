"""Canonical CS2 map names, weapon names, and normalization helpers."""

from __future__ import annotations

import re

MAP_DISPLAY_NAMES: dict[str, str] = {
    "de_mirage": "Mirage",
    "de_inferno": "Inferno",
    "de_dust2": "Dust2",
    "de_nuke": "Nuke",
    "de_ancient": "Ancient",
    "de_anubis": "Anubis",
    "de_vertigo": "Vertigo",
    "de_overpass": "Overpass",
    "de_train": "Train",
    "de_cache": "Cache",
    "de_cobblestone": "Cobblestone",
    "de_mills": "Mills",
    "de_thera": "Thera",
    "de_edin": "Edin",
    "de_basalt": "Basalt",
    "de_palais": "Palais",
    "de_whistle": "Whistle",
    "de_jura": "Jura",
    "de_grail": "Grail",
    "de_agency": "Agency",
    "de_brewery": "Brewery",
    "de_dogtown": "Dogtown",
    "de_assembly": "Assembly",
    "de_memento": "Memento",
    "de_pool_day": "PoolDay",
    "de_baggage": "Baggage",
    "de_shoots": "Shoots",
    "cs_office": "Office",
    "cs_italy": "Italy",
}

WEAPON_DISPLAY_NAMES: dict[str, str] = {
    "weapon_ak47": "AK47",
    "weapon_m4a1": "M4A4",
    "weapon_m4a1_silencer": "M4A1S",
    "weapon_awp": "AWP",
    "weapon_ssg08": "Scout",
    "weapon_aug": "AUG",
    "weapon_sg556": "SG553",
    "weapon_famas": "FAMAS",
    "weapon_galilar": "Galil",
    "weapon_g3sg1": "G3SG1",
    "weapon_scar20": "SCAR20",
    "weapon_deagle": "Deagle",
    "weapon_usp_silencer": "USPS",
    "weapon_hkp2000": "P2000",
    "weapon_glock": "Glock",
    "weapon_p250": "P250",
    "weapon_fiveseven": "FiveSeven",
    "weapon_tec9": "Tec9",
    "weapon_cz75a": "CZ75",
    "weapon_elite": "Dualies",
    "weapon_revolver": "R8",
    "weapon_mp9": "MP9",
    "weapon_mac10": "MAC10",
    "weapon_mp7": "MP7",
    "weapon_mp5sd": "MP5SD",
    "weapon_ump45": "UMP45",
    "weapon_p90": "P90",
    "weapon_bizon": "Bizon",
    "weapon_nova": "Nova",
    "weapon_xm1014": "XM1014",
    "weapon_mag7": "MAG7",
    "weapon_sawedoff": "SawedOff",
    "weapon_m249": "M249",
    "weapon_negev": "Negev",
    "weapon_taser": "Zeus",
    "weapon_hegrenade": "HE",
    "weapon_molotov": "Molotov",
    "weapon_incgrenade": "Molotov",
    "weapon_inferno": "Molotov",
    "weapon_flashbang": "Flash",
    "weapon_smokegrenade": "Smoke",
    "weapon_decoy": "Decoy",
    "weapon_c4": "C4",
}

KNOWN_MAPS_LIST: list[str] = sorted(set(MAP_DISPLAY_NAMES.values()))
KNOWN_WEAPONS_LIST: list[str] = sorted(set(WEAPON_DISPLAY_NAMES.values()) | {"Knife"})

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm"})


def normalize_map_name(raw: str | None) -> str:
    """Convert raw CS2 map ID (e.g. 'de_mirage' or 'workshop/123/de_cache') to clean display name."""
    if not raw:
        return "Unknown"
    cleaned = raw.strip()
    if not cleaned:
        return "Unknown"

    # Strip workshop paths like "workshop/123456/de_cache"
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    if "\\" in cleaned:
        cleaned = cleaned.rsplit("\\", 1)[-1]

    low = cleaned.lower().replace(" ", "_").replace("-", "_")
    if low in MAP_DISPLAY_NAMES:
        return MAP_DISPLAY_NAMES[low]

    # Check if already a display name (case-insensitive)
    for display in MAP_DISPLAY_NAMES.values():
        if display.lower() == low.replace("_", ""):
            return display

    # Strip common CS2 prefixes (de_, cs_, ar_, dz_, gd_)
    stripped = re.sub(r"^(de|cs|ar|dz|gd)_", "", low)
    if not stripped:
        return "Unknown"
    parts = [p.capitalize() for p in stripped.split("_") if p]
    return "".join(parts) if parts else "Unknown"


def normalize_weapon_name(raw: str | None) -> str:
    """Convert raw CS2 weapon name (e.g. 'weapon_m4a1_silencer', 'AK-47') to clean filename-safe label."""
    if not raw:
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""

    low = cleaned.lower().replace("-", "_").replace(" ", "_")
    if low in WEAPON_DISPLAY_NAMES:
        return WEAPON_DISPLAY_NAMES[low]

    if "knife" in low or "bayonet" in low or "karambit" in low or "stiletto" in low:
        return "Knife"

    # Match common human-readable variants from AI/user input
    aliases = {
        "ak_47": "AK47",
        "ak47": "AK47",
        "m4a1_s": "M4A1S",
        "m4a1s": "M4A1S",
        "m4a4": "M4A4",
        "awp": "AWP",
        "desert_eagle": "Deagle",
        "deagle": "Deagle",
        "usp_s": "USPS",
        "usps": "USPS",
        "glock_18": "Glock",
        "glock18": "Glock",
        "glock": "Glock",
        "ssg_08": "Scout",
        "ssg08": "Scout",
        "scout": "Scout",
        "sg_553": "SG553",
        "sg553": "SG553",
        "galil_ar": "Galil",
        "galil": "Galil",
        "famas": "FAMAS",
        "five_seven": "FiveSeven",
        "fiveseven": "FiveSeven",
        "tec_9": "Tec9",
        "tec9": "Tec9",
        "cz75_auto": "CZ75",
        "cz75": "CZ75",
        "dual_berettas": "Dualies",
        "dualies": "Dualies",
        "r8_revolver": "R8",
        "mac_10": "MAC10",
        "mac10": "MAC10",
        "mp9": "MP9",
        "mp7": "MP7",
        "mp5_sd": "MP5SD",
        "ump_45": "UMP45",
        "p90": "P90",
        "pp_bizon": "Bizon",
        "mag_7": "MAG7",
        "xm1014": "XM1014",
        "sawed_off": "SawedOff",
        "zeus_x27": "Zeus",
        "zeus": "Zeus",
        "he_grenade": "HE",
        "incendiary": "Molotov",
        "molotov": "Molotov",
    }
    if low in aliases:
        return aliases[low]

    stripped = re.sub(r"^weapon_", "", low)
    alnum = re.sub(r"[^a-zA-Z0-9]", "", stripped)
    return alnum.upper() if len(alnum) <= 4 else alnum.capitalize()


def format_kill_label(kills: int) -> str:
    """Format integer kill count into CS2 highlight shorthand (e.g. 5 -> 'Ace', 4 -> '4K')."""
    if kills <= 0:
        return ""
    if kills >= 5:
        return "Ace" if kills == 5 else f"{kills}K"
    return f"{kills}K"


def format_clutch_label(clutch: str | bool | None) -> str:
    """Normalize clutch text into filename-safe label like '1v3Clutch' or 'Clutch'."""
    if not clutch:
        return ""
    if isinstance(clutch, bool):
        return "Clutch" if clutch else ""
    text = str(clutch).strip()
    if not text or text.lower() in {"none", "false", "no", "null", "0"}:
        return ""
    match = re.search(r"1\s*v\s*([1-5])", text, re.IGNORECASE)
    if match:
        return f"1v{match.group(1)}Clutch"
    if "clutch" in text.lower():
        return "Clutch"
    return re.sub(r"[^a-zA-Z0-9]", "", text)
