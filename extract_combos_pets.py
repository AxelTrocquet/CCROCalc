#!/usr/bin/env python3
"""Build combos.json (item set bonuses) and pets.json (Cute Pet bonuses) from the
client's text tables. Needs extract_equipment.py in the same folder.

Usage:
  python extract_combos_pets.py --desc idnum2itemdesctable.txt \
      --names idnum2itemdisplaynametable.txt --out data [--encoding cp1252]

combos.json  one entry per combo (written once even if both items describe it):
  items   list of groups; every group needs one of its names worn (alternatives)
  labels  readable names, bonus  plain bonuses applied by the calc, text  all effect lines
  Detected forms: "When/If equipped with A [and B]...", "...an item compounded to the X
  card..." (old item+card combos) and "Set Bonus" blocks. Combos that name an item the
  names table does not know (refine conditions, ammo...) are skipped and counted.
pets.json    from the "Cordial/Loyal Bonus When summoned" lines of the pet eggs:
  name, egg id, bonus (plain), text (all lines).
"""
import argparse
import json
import re
from pathlib import Path

from extract_equipment import (AMMO, CATS, FIELD, WEAPONS, canon, parse_descs,
                               parse_line, parse_names, read)

A_RE = re.compile(r"^(?:additional bonus )?(?:when|if) equipped with (?!an item|headgear compounded|armou?r compounded|a pushcart)(.+?)\s*(?:[,:]|$)\s*(.*)$", re.I)
B1_RE = re.compile(r"^(.*?)\s*(?:if|when) the user is equipped with an item (?:which is )?compounded (?:to|with) (?:the )?(.+?) card,?\s*(.*)$", re.I)
B2_RE = re.compile(r"^(?:if|when) equipped with (?:headgear|armou?r|weapon|shield|garment|footgear|accessory) compounded with (?:the )?(.+?) card,?\s*(.*)$", re.I)
SET_RE = re.compile(r"^set bonus$", re.I)
STRICT = re.compile(r"\b(when|if|per|every|chance|refine|upgrade|against|vs)\b", re.I)


def norm(n):
    n = n.strip().replace("\u2019", "'").replace("\u2018", "'")
    m = re.fullmatch(r"(['\"\[])(.*)(['\"\]])", n)
    if m:
        n = m[2]
    n = re.sub(r"\s*\[\d+\]\s*$", "", n).strip().rstrip(".").strip()
    return re.sub(r"\s+", " ", n).lower()


def no_article(n):
    return re.sub(r"^(?:an?|the)\s+", "", n)


def bonus_of(lines):
    """-> (plain bonus string, lines kept as text)."""
    out = []
    for line in lines:
        if STRICT.search(line):
            continue
        out += parse_line(line)
        for m in re.finditer(r"Perfect (Dodge|Hit)\s*\+\s*(\d+)", line, re.I):
            out.append(f"{'PD' if m[1].lower() == 'dodge' else 'PH'}+{m[2]}")
    return ", ".join(out)


def is_start(line):
    return bool(A_RE.match(line) or B1_RE.match(line) or B2_RE.match(line) or SET_RE.match(line))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--desc", required=True)
    ap.add_argument("--names", required=True)
    ap.add_argument("--out", default="data")
    ap.add_argument("--encoding", default="cp1252")
    a = ap.parse_args()

    names = parse_names(read(a.names, a.encoding))
    descs = parse_descs(read(a.desc, a.encoding))
    known, orig = {}, {}
    for i, n in names.items():
        known.setdefault(no_article(norm(n)), i)
        orig.setdefault(no_article(norm(n)), re.sub(r"\s*\[\d+\]\s*$", "", n).strip())

    def resolve(raw):
        for cand in (norm(raw), no_article(norm(raw))):
            if cand in known or no_article(cand) in known:
                return no_article(cand)
        return None

    combos, seen, skipped, unresolved = [], {}, 0, {}
    pets = []
    for item_id, lines in sorted(descs.items()):
        text, fields = [], {}
        for line in lines:
            m = FIELD.match(line)
            if m:
                fields[m[1].lower()] = m[2].strip()
            else:
                text.append(line)
        cls = canon(fields.get("class", "")).lower()
        owner = names.get(item_id)

        # ---- pets ----
        joined = " ".join(text)
        if re.search(r"Cordial/Loyal Bonus", joined, re.I):
            start = next(i for i, l in enumerate(text) if re.search(r"Cordial/Loyal Bonus", l, re.I))
            eff = [re.sub(r"^.*?Cordial/Loyal Bonus\s*", "", l, flags=re.I) if i == start else l
                   for i, l in enumerate(text[start:], start)]
            eff = [re.sub(r"^when summoned,?\s*", "", e, flags=re.I).strip() for e in eff]
            eff = [e for e in eff if e]
            pname = re.sub(r"\s+egg$", "", names.get(item_id, ""), flags=re.I)
            if not pname:
                m = re.search(r"(?:an?|the)\s+(.+?)\s+Cute Pet", joined)
                pname = m[1] if m else f"Pet {item_id}"
            pets.append({"id": item_id, "name": pname, "egg": names.get(item_id, ""),
                         "bonus": ", ".join(b for e in eff for b in parse_line(e)),
                         "text": eff})
            continue

        # ---- combos: only equipment items own combos ----
        if not (cls in WEAPONS or cls in CATS or ("attack" in fields and cls and cls not in AMMO)):
            continue
        if not owner:
            continue
        own = no_article(norm(owner))
        for idx, line in enumerate(text):
            groups, eff = None, []
            ma, mb1, mb2 = A_RE.match(line), B1_RE.match(line), B2_RE.match(line)
            raw_names = None
            if ma and re.search(r"[A-Za-z]", ma[1]):
                raw_names = [p for p in re.split(r"\s+and\s+|\s*,\s*", ma[1]) if p.strip()]
                eff = [ma[2]] if ma[2].strip() else []
            elif mb1:
                raw_names = [mb1[2] + " Card"]
                eff = [x for x in (mb1[1], mb1[3]) if x.strip()]
            elif mb2:
                raw_names = [mb2[1] + " Card"]
                eff = [mb2[2]] if mb2[2].strip() else []
            elif SET_RE.match(line):
                raw_names, j = [], idx + 1
                while j < len(text) and resolve(text[j]):
                    raw_names.append(text[j]); j += 1
                eff = text[j:]
                if not raw_names:
                    continue
            else:
                continue
            if not (mb1 or SET_RE.match(line)):
                # effects continue on the following lines until the next combo starts
                for nxt in text[idx + 1:]:
                    if is_start(nxt):
                        break
                    eff.append(nxt)
            elif mb1:
                for nxt in text[idx + 1:]:
                    if is_start(nxt):
                        break
                    eff.append(nxt)
            groups = []
            ok = True
            for rn in raw_names:
                alts = [resolve(x) for x in re.split(r"\s+or\s+", rn)]
                if any(x is None for x in alts):
                    ok = False
                    for x, y in zip(re.split(r"\s+or\s+", rn), alts):
                        if y is None:
                            unresolved[norm(x)] = unresolved.get(norm(x), 0) + 1
                    break
                groups.append(sorted(set(alts)))
            if not ok:
                skipped += 1
                continue
            if not any(own in g for g in groups):
                groups.insert(0, [own])
            if len(groups) < 2:
                continue  # an item "combined" with itself only
            eff = [e.strip().rstrip(".").strip() for e in eff]
            eff = [e for e in eff if e]
            key = (tuple(sorted(tuple(g) for g in groups)), " ".join(eff).lower())
            if key in seen:
                seen[key]["sources"].append(item_id)
                continue
            combo = {"items": groups, "labels": [" / ".join(orig.get(x, x) for x in g) for g in groups],
                     "bonus": bonus_of(eff), "text": eff, "sources": [item_id]}
            seen[key] = combo
            combos.append(combo)

    out = Path(a.out)
    out.mkdir(exist_ok=True)
    (out / "combos.json").write_text(json.dumps(combos, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "pets.json").write_text(json.dumps(pets, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"combos.json: {len(combos)} combos ({sum(1 for c in combos if c['bonus'])} with a plain bonus), "
          f"{skipped} skipped (item name not found)")
    print(f"pets.json: {len(pets)} pets ({sum(1 for p in pets if p['bonus'])} with a plain bonus)")
    if unresolved:
        top = sorted(unresolved.items(), key=lambda kv: -kv[1])[:12]
        print("Names not found in the names table (first ones):", top)


if __name__ == "__main__":
    main()
