#!/usr/bin/env python3
"""Download the account cards from https://cc-ro.com/api/cards and convert them
into data/account_cards.json for the calc (permanent bonuses of the card album).

Usage:
  python fetch_cards_api.py                        # card list only
  python fetch_cards_api.py --album seasonal --player Streamace   # + your owned cards
  (--album is seasonal or legacy; the player's album must be public)
  python fetch_cards_api.py --user myname          # proxy login (password asked, not shown)
  python fetch_cards_api.py --proxy 192.168.100.1:3128 --user myname
  python fetch_cards_api.py --no-proxy             # direct connection
  python fetch_cards_api.py --in cards_api.json    # convert a saved copy instead

Proxy options:
  --proxy HOST:PORT   default 192.168.100.1:8080 (change the port if yours differs;
                      HTTPS_PROXY from the environment is used when set)
  --user NAME         proxy login. The password is asked with a hidden prompt,
                      or taken from --password / the PROXY_PASS environment variable.
                      Use DOMAIN\\name if your network wants a domain.
  --latin1            send the login in ISO-8859-1 instead of UTF-8 (accents in the password)
  --insecure          skip HTTPS certificate checks (proxies that inspect HTTPS)
  --cafile FILE       trust your network's certificate file instead
Only "Basic" proxy login is supported. If you get HTTP 407:
  1. run the same command with --diagnose: it shows which login method the proxy wants
     (Basic, NTLM, Negotiate) and whether your login is accepted;
  2. NTLM/Negotiate (Windows single sign-on): use a local helper such as Px, then run
     this script with --proxy 127.0.0.1:3128 and no --user; or
  3. save the two JSON files from your browser (open each URL, Ctrl+S) and use
     --in cards_api.json --album-in album.json --album seasonal

Output: {"meta": {...}, "cards": [...]}. Per card: id, name, drop, tier, owned (with --album),
desc (original text), effects, special.
  effects  bonuses the calc applies. Fields: b ("ATK+4", "MaxHP+2%"), optional dual (needs both
           outfits),
           per + album (every N cards in the album) or per + stat (every N base
           stat points), and in / except (class lists).
  special  every line the calc does not apply yet (damage vs race, skills...).
"""
import argparse
import base64
import getpass
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

URL = "https://cc-ro.com/api/cards"
DEFAULT_PROXY = "192.168.100.1:8080"
ALBUM_URL = "https://cc-ro.com/api/album/player-v2/{server}/{player}"
KNOWN = {"novice", "super novice", "swordman", "mage", "archer", "acolyte",
         "merchant", "thief", "knight", "crusader", "wizard", "sage", "priest",
         "monk", "hunter", "bard", "dancer", "blacksmith", "alchemist",
         "assassin", "rogue", "taekwon", "star gladiator", "soul linker",
         "gunslinger", "ninja"}
STATS = ("STR", "AGI", "VIT", "INT", "DEX", "LUK")


def names(text):
    out = []
    for n in re.split(r",|\band\b", text.lower()):
        n = n.strip()
        n = {"swordsman": "swordman"}.get(n, n)
        if n:
            out.append(n)
    return out


def parse_scope(header):
    h = header.strip().lower()
    if h in ("dual outfits", "dual outfit"):
        return {"dual": True}  # only when the Alpha and Beta outfits are both worn
    m = re.match(r"all except (.+)$", h)
    if m:
        n = names(m[1])
        return {"except": n} if n and all(x in KNOWN for x in n) else None
    n = names(h)
    return {"in": n} if n and all(x in KNOWN for x in n) else None


def piece(p):
    """One plain bonus -> list of bonus strings, or None."""
    p = p.strip().rstrip(".")
    m = re.fullmatch(r"(STR|AGI|VIT|INT|DEX|LUK)\s*\+\s*(\d+)\s*(%?)", p)
    if m:
        return [f"{m[1]}+{m[2]}{m[3]}"]
    m = re.fullmatch(r"All stats\s*\+\s*(\d+)", p, re.I)
    if m:
        return [f"{s}+{m[1]}" for s in STATS]
    m = re.fullmatch(r"Maximum (HP|SP)\s*\+\s*(\d+)\s*(%?)", p, re.I)
    if m:
        return [f"Max{m[1].upper()}+{m[2]}{m[3]}"]
    m = re.fullmatch(r"(ATK|MATK|DEF|MDEF|HIT|FLEE|CRIT)\s*\+\s*(\d+)\s*(%?)", p)
    if m:
        return [f"{m[1]}+{m[2]}{m[3]}"]
    m = re.fullmatch(r"Perfect (Dodge|Hit)\s*\+\s*(\d+)", p, re.I)
    if m:
        return [f"{'PD' if m[1].lower() == 'dodge' else 'PH'}+{m[2]}"]
    return None


def parse_text(text):
    """-> list of effect dicts (without scope) or None if not fully understood."""
    text = text.strip().rstrip(".")
    m = re.fullmatch(r"(.+?)\s+for every (\d+) cards in your album", text)
    if m:
        inner = parse_text(m[1])
        return [dict(e, per=int(m[2]), album=True) for e in inner] if inner else None
    m = re.fullmatch(r"(?:For )?[Ee]very (\d+) Base (STR|AGI|VIT|INT|DEX|LUK),\s*(.+)", text)
    if m:
        inner = parse_text(m[3])
        return [dict(e, per=int(m[1]), stat=m[2]) for e in inner] if inner else None
    out = []
    for p in text.split(","):
        b = piece(p)
        if b is None:
            return None
        out += [{"b": x} for x in b]
    return out


def parse_desc(desc):
    effects, special, scope, skip = [], [], None, False
    for raw in desc.split("\n"):
        line = raw.strip()
        if not line:
            continue
        m = re.fullmatch(r"(?:Effect )?on \[(.+)\]|Effect on \[(.+)\]|\[(.+)\]", line)
        if m:
            header = next(g for g in m.groups() if g)
            scope = parse_scope(header)
            skip = scope is None
            if skip:
                special.append(line)
            continue
        inline = re.fullmatch(r"(.*\S)\s+on \[(.+)\]", line)
        sc, text = scope, line
        if inline and parse_scope(inline[2]) is not None:
            text, sc = inline[1], parse_scope(inline[2])
        text = re.sub(r"^Effect:\s*", "", text)
        if not text:
            skip = True
            continue
        got = None if skip else parse_text(text)
        if got is None:
            special.append(line)
            if line.endswith(":"):
                skip = True  # the lines that follow belong to this condition
            continue
        effects += [dict(e, **(sc or {})) for e in got]
    # a class-specific bonus on the same stat replaces the general one for that class
    for s in [e for e in effects if "in" in e]:
        key = re.match(r"[A-Za-z]+", s["b"])[0]
        for b in effects:
            if "in" not in b and b is not s and re.match(r"[A-Za-z]+", b["b"])[0] == key \
                    and b.get("per") is None and s.get("per") is None:
                b["except"] = sorted(set(b.get("except", [])) | set(s["in"]))
    return effects, special


class ProxyAuth(urllib.request.BaseHandler):
    """Adds the Basic proxy login (also for the HTTPS tunnel)."""

    def __init__(self, token):
        self.token = token

    def http_request(self, req):
        req.add_unredirected_header("Proxy-Authorization", "Basic " + self.token)
        return req

    https_request = http_request


def basic_token(user, pw, latin1):
    return base64.b64encode(f"{user}:{pw}".encode("latin-1" if latin1 else "utf-8")).decode()


def make_opener(a):
    handlers = []
    proxy = None if a.no_proxy else (a.proxy or os.environ.get("HTTPS_PROXY")
                                      or os.environ.get("https_proxy") or DEFAULT_PROXY)
    if proxy:
        if "://" not in proxy:
            proxy = "http://" + proxy
        user = a.user or os.environ.get("PROXY_USER")
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        if user:
            pw = a.password or os.environ.get("PROXY_PASS") \
                or getpass.getpass(f"Proxy password for {user}: ")
            handlers.append(ProxyAuth(basic_token(user, pw, a.latin1)))
        print("Using proxy", urllib.parse.urlsplit(proxy).hostname,
              "port", urllib.parse.urlsplit(proxy).port)
    if a.insecure:
        handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    elif a.cafile:
        handlers.append(urllib.request.HTTPSHandler(
            context=ssl.create_default_context(cafile=a.cafile)))
    return urllib.request.build_opener(*handlers)


def diagnose(a):
    """Send raw CONNECT requests to the proxy and print what it answers."""
    proxy = a.proxy or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or DEFAULT_PROXY
    u = urllib.parse.urlsplit(proxy if "://" in proxy else "http://" + proxy)
    host, port = u.hostname, u.port or 8080
    user = a.user or os.environ.get("PROXY_USER")
    pw = None
    if user:
        pw = a.password or os.environ.get("PROXY_PASS") or getpass.getpass(f"Proxy password for {user}: ")

    def connect(auth):
        head = "CONNECT cc-ro.com:443 HTTP/1.1\r\nHost: cc-ro.com:443\r\n"
        if auth:
            head += f"Proxy-Authorization: {auth}\r\n"
        with socket.create_connection((host, port), timeout=15) as sk:
            sk.sendall((head + "\r\n").encode())
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 8192:
                chunk = sk.recv(2048)
                if not chunk:
                    break
                data += chunk
        lines = data.decode("latin-1").split("\r\n")
        return lines[0], [l for l in lines[1:] if l.lower().startswith(("proxy-authenticate", "server", "via"))]

    print(f"Proxy {host}:{port}")
    try:
        status, hdrs = connect(None)
        print("Without login:", status)
        for h in hdrs:
            print("  ", h)
        if user:
            status, hdrs = connect("Basic " + basic_token(user, pw, a.latin1))
            print(f"With Basic login for {user}:", status)
            for h in hdrs:
                print("  ", h)
            if " 200" in status:
                print("=> Basic login works: the problem is elsewhere.")
            elif " 407" in status:
                print("=> Basic login refused. If the lines above list NTLM or Negotiate, the proxy "
                      "uses Windows single sign-on: use Px (see the help) or the browser-saved files. "
                      "If only Basic is offered, try --user DOMAIN\\" + user + " or --user " + user + "@domain.")
    except OSError as e:
        print("Could not reach the proxy:", e)


def download(opener, url):
    req = urllib.request.Request(url, headers={"User-Agent": "ccro-calc"})
    try:
        return json.loads(opener.open(req, timeout=30).read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        hint = {407: " (proxy login refused: check user/password, or the proxy does not use Basic login)",
                403: " (album not public?)", 404: " (player or season not found, or album not public?)"
                }.get(e.code, "")
        sys.exit(f"HTTP {e.code} {e.reason}{hint}\n  {url}")
    except (urllib.error.URLError, OSError) as e:
        why = getattr(e, "reason", e)
        if "407" in str(why):
            hint = (" The proxy refused the login: run again with --diagnose to see which "
                    "login method it wants (Basic, NTLM, Negotiate).")
        elif "CERTIFICATE" in str(why).upper():
            hint = " Try --insecure (or --cafile) if your proxy inspects HTTPS."
        else:
            hint = " Check the proxy address and port (--proxy HOST:PORT)."
        sys.exit(f"Connection failed: {why}.{hint}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", help="saved copy of /api/cards")
    ap.add_argument("--album-in", help="saved copy of the album JSON")
    ap.add_argument("--album", choices=("seasonal", "legacy"))
    ap.add_argument("--player", help="player name of the album (must be public)")
    ap.add_argument("--out", default="data/account_cards.json")
    ap.add_argument("--url", default=URL)
    ap.add_argument("--proxy")
    ap.add_argument("--no-proxy", action="store_true")
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--insecure", action="store_true")
    ap.add_argument("--cafile")
    ap.add_argument("--latin1", action="store_true",
                    help="send the login in ISO-8859-1 (accents in the password)")
    ap.add_argument("--diagnose", action="store_true", help="test the proxy login and exit")
    a = ap.parse_args()
    if a.diagnose:
        return diagnose(a)
    if a.album and not a.player and not a.album_in:
        sys.exit("--album needs --player NAME")
    opener = None
    if not (a.src and (a.album_in or not a.album)):
        opener = make_opener(a)  # one proxy login for both downloads
    raw = json.loads(Path(a.src).read_text(encoding="utf-8")) if a.src else download(opener, a.url)

    album, meta = None, None
    if a.album_in or a.album:
        if a.album_in:
            data = json.loads(Path(a.album_in).read_text(encoding="utf-8"))
        else:
            data = download(opener, ALBUM_URL.format(
                server=a.album, player=urllib.parse.quote(a.player, safe="")))
        data = data[0] if isinstance(data, list) else data
        album = {c["id"]: c for c in data.get("cards", [])}
        meta = {"player": data.get("player", a.player), "server": a.album,
                "month3_bonus": data.get("month3_bonus"),
                "scaled_bonus_maxlevel": data.get("scaled_bonus_maxlevel")}

    cards = []
    for c in raw:
        eff, spec = parse_desc(c.get("description") or "")
        card = {"id": c["card_id"], "name": c["card_name"], "drop": c.get("drop_rate"),
                "desc": c.get("description", ""), "effects": eff, "special": spec}
        if album is not None:
            mine = album.get(c["card_id"])
            card["owned"] = bool(mine and mine.get("in_album"))
            card["tier"] = mine.get("tier") if mine else None
        cards.append(card)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "cards": cards}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    full = sum(1 for c in cards if c["effects"])
    print(f"{out}: {len(cards)} cards, {full} with calc-ready effects, "
          f"{sum(1 for c in cards if c['special'])} with other effects left as text")
    if album is not None:
        print(f"Album of {meta['player']} ({meta['server']}): "
              f"{sum(1 for c in cards if c['owned'])} / {len(cards)} cards owned, "
              f"month3_bonus={meta['month3_bonus']}, scaled_bonus_maxlevel={meta['scaled_bonus_maxlevel']}")


if __name__ == "__main__":
    main()
