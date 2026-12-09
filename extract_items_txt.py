#!/usr/bin/env python3
"""Build cards.json / items.json from the client's text tables.

Usage:
  python extract_items_txt.py --desc idnum2itemdesctable.txt \
      --names idnum2itemdisplaynametable.txt --out data [--encoding cp1252]

--names is optional (names stay empty without it), but you want it.
No extra package needed.

Per entry:
  bonus    plain bonuses the calc understands (e.g. "LUK+2, MaxHP+100")
  special  lines the calc does NOT apply automatically (conditions, skills,
           Perfect Dodge, cast time...): review them by hand
  slot     where a card goes ("Weapon", "Armor", ...)
  desc     the original text, colour codes removed
"""
import argparse
import json
import re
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
META = re.compile(r"^(_|Class\s*:|Compound on\s*:|Weight\s*:)", re.I)
NORM = {"maxhp": "MaxHP", "maxsp": "MaxSP", "critical": "CRIT", "crit": "CRIT",
        "atk": "ATK", "matk": "MATK", "def": "DEF", "mdef": "MDEF",
        "hit": "HIT", "flee": "FLEE", "aspd": "ASPD"}


def read(path, enc):
    return Path(path).read_text(encoding=enc, errors="replace").replace("\r\n", "\n")


def parse_names(text):
    return {int(m[1]): m[2].strip()
            for m in re.finditer(r"^(\d+)#(.*?)#?[ \t]*$", text, re.M)}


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desc", required=True)
    ap.add_argument("--names")
    ap.add_argument("--out", default="data")
    ap.add_argument("--encoding", default="cp1252")
    a = ap.parse_args()

    names = parse_names(read(a.names, a.encoding)) if a.names else {}
    descs = parse_descs(read(a.desc, a.encoding))
    cards, items = [], []
    for item_id in sorted(descs):
        lines = descs[item_id]
        bonus, special, slot = [], [], ""
        for line in lines:
            m = re.match(r"Compound on\s*:\s*(.+)", line, re.I)
            if m:
                slot = m[1].strip()
            if META.match(line):
                continue
            found = parse_line(line)
            if found and not COND.search(line):
                bonus += found
            else:
                special.append(line)
        entry = {"id": item_id, "name": names.get(item_id, ""), "slot": slot,
                 "bonus": ", ".join(bonus), "special": special,
                 "desc": lines, "source": "client"}
        (cards if 4000 <= item_id < 5000 else items).append(entry)

    out = Path(a.out)
    out.mkdir(exist_ok=True)
    for name, data in (("cards", cards), ("items", items)):
        (out / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        filled = sum(1 for e in data if e["bonus"])
        print(f"{name}.json: {len(data)} entries, {filled} with a parsed bonus")


if __name__ == "__main__":
    main()