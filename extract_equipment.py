#!/usr/bin/env python3
"""Build equipment.json (weapons, shields, headgear, armor, garment, footgear,
accessories, costumes) from the client's text tables.

Usage:
  python extract_equipment.py --desc idnum2itemdesctable.txt \
      --names idnum2itemdisplaynametable.txt [--slots itemslotcounttable.txt] \
      --out data [--encoding cp1252]

Per entry: id, name, slots (card slots, null if unknown), category, type
(client "Class"), atk, def, weaponLevel, levelReq, jobs, element, position,
bonus (plain stat bonuses the calc applies, e.g. "STR+3, MATK+15%"),
text (every other description line, shown as-is in the calc).
"""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

COLOR = re.compile(r"\^[0-9A-Fa-f]{6}")
STAT = re.compile(r"\b(STR|AGI|VIT|INT|DEX|LUK)\s*([+-])\s*(\d+)", re.I)
OTHER = re.compile(
    r"\b(Max\s*HP|Max\s*SP|MATK|ATK|MDEF|DEF|HIT|FLEE|Critical|CRIT|ASPD)"
    r"\s*([+-])\s*(\d+)\s*(%?)", re.I)
COND = re.compile(
    r"\b(when|if|per|every|against|chance|each|vs|towards|enemy|enemies|"
    r"monster|monsters|race|element|skill|skills|refine|damage|cast|"
    r"Perfect Dodge|Enables|immunity)\b", re.I)
NORM = {"maxhp": "MaxHP", "maxsp": "MaxSP", "critical": "CRIT", "crit": "CRIT",
        "atk": "ATK", "matk": "MATK", "def": "DEF", "mdef": "MDEF",
        "hit": "HIT", "flee": "FLEE", "aspd": "ASPD"}
FIELD = re.compile(
    r"^(Class|Attack|Defense|Weight|Weapon Level|Level Requirement|Jobs|"
    r"Element|Position|Location|Compound on)\s*:\s*(.*)$", re.I)
WEAPONS = {"dagger", "one-handed sword", "two-handed sword", "one-handed spear",
           "two-handed spear", "one-handed axe", "two-handed axe", "mace",
           "one-handed staff", "two-handed staff", "bow", "katar", "book",
           "whip", "musical instrument", "claw", "knuckle", "huuma", "rifle",
           "pistol", "gatling gun", "shotgun", "grenade launcher"}
AMMO = {"arrow", "projectile", "throwing weapon", "cannonball", "bullet", "shell"}
CANON = {"instrument": "Musical Instrument", "huumashuriken": "Huuma",
         "shuriken": "Huuma", "revolver": "Pistol"}
for _hand in ("One", "Two"):
    for _kind in ("Sword", "Spear", "Axe", "Staff"):
        for _v in ("handed", "hand"):
            CANON[f"{_hand.lower()}{_v}{_kind.lower()}"] = f"{_hand}-Handed {_kind}"


def canon(cls):
    return CANON.get(re.sub(r"[^a-z]", "", cls.lower()), cls)
CATS = {"shield": "shield", "headgear": "headgear", "armor": "armor",
        "garment": "garment", "footgear": "footgear", "accessory": "accessory",
        "costume": "costume"}


def read(path, enc):
    return Path(path).read_text(encoding=enc, errors="replace").replace("\r\n", "\n")


def parse_names(text):
    return {int(m[1]): m[2].strip()
            for m in re.finditer(r"^(\d+)#(.*?)#?[ \t]*$", text, re.M)}


def parse_slots(text):
    return {int(m[1]): int(m[2])
            for m in re.finditer(r"^(\d+)#(\d+)#?[ \t]*$", text, re.M)}


def parse_descs(text):
    pat = re.compile(r"^(\d+)#[ \t]*\n(.*?)^#[ \t]*$", re.S | re.M)
    return {int(m[1]): [COLOR.sub("", l).strip() for l in m[2].split("\n") if l.strip()]
            for m in pat.finditer(text)}


def parse_line(line):
    out = []
    for m in STAT.finditer(line):
        out.append(f"{m[1].upper()}{m[2]}{m[3]}")
    for m in OTHER.finditer(line):
        key = NORM.get(re.sub(r"\s", "", m[1]).lower(), m[1].upper())
        out.append(f"{key}{m[2]}{m[3]}{m[4]}")
    return out


def num(value):
    m = re.search(r"\d+", value or "")
    return int(m[0]) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desc", required=True)
    ap.add_argument("--names")
    ap.add_argument("--slots")
    ap.add_argument("--out", default="data")
    ap.add_argument("--encoding", default="cp1252")
    ap.add_argument("--keep-costumes", action="store_true", help="also export costumes (not used by the calc)")
    a = ap.parse_args()

    names = parse_names(read(a.names, a.encoding)) if a.names else {}
    slots = parse_slots(read(a.slots, a.encoding)) if a.slots else {}
    result, unknown = [], Counter()
    for item_id, lines in sorted(parse_descs(read(a.desc, a.encoding)).items()):
        fields, text, bonus = {}, [], []
        for line in lines:
            m = FIELD.match(line)
            if m:
                fields[m[1].lower()] = m[2].strip()
                continue
            text.append(line)
            found = parse_line(line)
            if found and not COND.search(line):
                bonus += found
        fields["class"] = canon(fields.get("class", ""))
        cls = fields["class"].lower()
        if cls in WEAPONS:
            cat = "weapon"
        elif cls in CATS:
            cat = CATS[cls]
        elif "attack" in fields and cls and cls not in AMMO:
            cat = "weapon"
            unknown[fields.get("class", "?")] += 1
        else:
            continue
        if cat == "costume" and not a.keep_costumes:
            continue
        name = names.get(item_id, "")
        m = re.search(r"\s*\[(\d+)\]\s*$", name)
        n_slots = slots.get(item_id, int(m[1]) if m else None)
        if m:
            name = name[:m.start()]
        result.append({
            "id": item_id, "name": name, "slots": n_slots, "category": cat,
            "type": fields.get("class", ""), "atk": num(fields.get("attack")),
            "def": num(fields.get("defense")),
            "weaponLevel": num(fields.get("weapon level")),
            "levelReq": num(fields.get("level requirement")),
            "jobs": fields.get("jobs", ""), "element": fields.get("element", ""),
            "position": fields.get("position", fields.get("location", "")),
            "bonus": ", ".join(bonus), "text": text,
        })

    out = Path(a.out)
    out.mkdir(exist_ok=True)
    (out / "equipment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"equipment.json: {len(result)} entries")
    for cat, n in Counter(e["category"] for e in result).most_common():
        print(f"  {cat}: {n}")
    if unknown:
        print("Weapon types not in my list (check them):", dict(unknown))
    if not names:
        print("Note: no --names file, so names are empty.")


if __name__ == "__main__":
    main()
