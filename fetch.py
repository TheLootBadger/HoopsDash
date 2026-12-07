#!/usr/bin/env python3
"""Hoops Desk - Datenabruf fuer die Web-Version (laeuft per GitHub Actions alle 30 Minuten).

Quellen: ESPN (NBA), 365Scores (EuroLeague, Betclic Elite, BBL, EuroCup, CBA, CEBL, NBL),
         2basketballbundesliga.de (ProB), Google News (News).
Schreibt public/data.js (fuer die Oberflaeche) und public/logos/*.
Zwischenstand liegt in work/ (state.json, cache/*.json) und wird von GitHub zwischengespeichert.
Mit FORCE=1 werden alle Quellen sofort neu geladen.
"""
import hashlib
import html
import io
import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(ROOT, "public")
WORK = os.path.join(ROOT, "work")
CACHE = os.path.join(WORK, "cache")
LOGOS = os.path.join(PUBLIC, "logos")
STATE_FILE = os.path.join(WORK, "state.json")
FORCE = os.environ.get("FORCE", "") == "1"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BERLIN = ZoneInfo("Europe/Berlin")

for d in (CACHE, LOGOS):
    os.makedirs(d, exist_ok=True)


def now_ms():
    return int(time.time() * 1000)


def get(url, headers=None, binary=False):
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return data if binary else data.decode("utf-8", "replace")


def cache_path(key):
    return os.path.join(CACHE, re.sub(r"[^A-Za-z0-9_-]", "_", key) + ".json")


def set_raw(key, text):
    t = text.strip()
    if not (t.startswith("{") or t.startswith("[")):
        raise ValueError("Antwort ist kein JSON")
    with open(cache_path(key), "w", encoding="utf-8") as f:
        f.write(t)


def md5_12(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


def logo365(cid, ver):
    return ("https://imagecache.365scores.com/image/upload/f_png,w_128,h_128,c_limit,q_auto:eco,dpr_2,"
            f"d_Competitors:default1.png/v{ver or 1}/Competitors/{cid}")


# ---------- Konfiguration und Zustand ----------
with open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
    cfg = json.load(f)

S = {"at": {}, "err": {}, "news": {}, "logos": {}, "colors": {}}
if os.path.exists(STATE_FILE):
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            S.update(json.load(f))
    except Exception:
        pass
for k in ("at", "err", "news", "logos", "colors"):
    if not isinstance(S.get(k), dict):
        S[k] = {}


def due(key, ms):
    return FORCE or now_ms() - int(S["at"].get(key, 0)) > ms


def ok(key):
    S["err"].pop(key, None)


def fail(key, msg):
    S["err"][key] = msg


def attempt(key, label, fn):
    """fn() liefert den Text; Fehler landen in S['err'] und erscheinen im Widget unter 'Source issues'."""
    try:
        set_raw(key, fn())
        S["at"][key] = now_ms()
        ok(key)
    except Exception as e:  # noqa: BLE001
        fail(key, f"{label}: {e}")


teams = cfg.get("teams", [])
comp_names = cfg.get("competitions", {})
leagues = cfg.get("leagues", [])

# ---------- NBA ueber ESPN ----------
for t in [t for t in teams if t.get("espnId")]:
    k = f"espn:{t['key']}"
    if due(k, 30 * 60e3):
        attempt(k, f"ESPN {t['short']}",
                lambda t=t: get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{t['espnId']}/schedule"))
if due("espn:standings", 60 * 60e3):
    attempt("espn:standings", "ESPN standings",
            lambda: get("https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"))


def ncaa_top25():
    j = json.loads(get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/rankings"))
    rk = next((r for r in j.get("rankings", []) if "AP" in (r.get("name") or "")), (j.get("rankings") or [None])[0])
    if not rk:
        raise ValueError("keine Rangliste")
    rows = []
    for r in rk.get("ranks", [])[:25]:
        tm = r.get("team") or {}
        logo = ((tm.get("logos") or [{}])[0] or {}).get("href") or tm.get("logo") or ""
        rows.append({"pos": r.get("current"), "prev": r.get("previous"), "name": tm.get("location") or tm.get("nickname"),
                     "id": tm.get("id"), "rec": r.get("recordSummary", ""), "pts": r.get("points"), "logo": logo})
    return json.dumps({"title": rk.get("headline") or rk.get("name"), "date": rk.get("date"), "rows": rows}, ensure_ascii=False)


if any(l.get("src") == "espn-ncaa" for l in leagues) and due("espn:ncaa", 6 * 3600e3):
    attempt("espn:ncaa", "ESPN NCAA Top 25", ncaa_top25)

# ---------- 365Scores ----------
Q365 = "appTypeId=5&langId=1&timezoneName=Europe/Berlin&userCountryId=81"
B365 = "https://webws.365scores.com/web/"
d1 = (datetime.now() - timedelta(days=14)).strftime("%d/%m/%Y")
d2 = (datetime.now() + timedelta(days=1)).strftime("%d/%m/%Y")
t365 = [t for t in teams if t.get("s365")]
for t in t365:
    for kind in ("results", "fixtures", "current", "recent"):
        k = f"s365:{kind}:{t['key']}"
        if kind == "current":
            u = f"{B365}games/current/?{Q365}&competitors={t['s365']}"
        elif kind == "recent":
            u = f"{B365}games/?{Q365}&competitors={t['s365']}&startDate={d1}&endDate={d2}"
        else:
            u = f"{B365}games/{kind}/?{Q365}&competitors={t['s365']}"
        if due(k, 30 * 60e3):
            attempt(k, f"365Scores {t['short']} ({kind})", lambda u=u: get(u))

comps = sorted({c for t in t365 for c in t.get("comps", [])})
for c in sorted({int(l["comp"]) for l in leagues if l.get("src") == "365" and l.get("comp")} - set(comps)):
    k = f"s365:standings:{c}"
    if due(k, 3 * 3600e3):  # nur Tabelle, Ligen ohne Lieblingsteam
        attempt(k, f"365Scores Tabelle {comp_names.get(str(c), c)}",
                lambda c=c: get(f"{B365}standings/?{Q365}&competitions={c}"))
for c in comps:
    label = comp_names.get(str(c), f"Liga {c}")
    k = f"s365:standings:{c}"
    if due(k, 60 * 60e3):
        attempt(k, f"365Scores Tabelle {label}", lambda c=c: get(f"{B365}standings/?{Q365}&competitions={c}"))
    for kind in ("results", "fixtures", "current"):
        k = f"s365:comp{kind}:{c}"
        u = (f"{B365}games/current/?{Q365}&competitions={c}" if kind == "current"
             else f"{B365}games/{kind}/?{Q365}&competitions={c}")
        if due(k, 60 * 60e3):
            attempt(k, f"365Scores Wettbewerb {label} ({kind})", lambda u=u: get(u))

# ---------- ProB ueber 2basketballbundesliga.de ----------
HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Referer": "https://www.2basketballbundesliga.de/",
    "Upgrade-Insecure-Requests": "1",
}


def clean(h):
    x = re.sub(r'<span class="responsive-table-tag">[^<]*</span>', "", h)
    x = re.sub(r"<[^>]+>", " ", x)
    return re.sub(r"\s+", " ", html.unescape(x)).strip()


def cells_of(row_html):
    return [clean(m) for m in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)]


def bbl2_games(b):
    page = get(f"https://www.2basketballbundesliga.de/{b['schedule']}/", HTML_HEADERS)
    rx = r'<tr class="myteam-table[^"]*\bmyteam-' + str(b["team"]) + r'\b[^"]*">(.*?)</tr>'
    games = []
    for row in re.findall(rx, page, re.S):
        c = cells_of(row)
        if len(c) < 5:
            continue
        tm = re.sub(r"[^0-9:]", "", c[1]) or "00:00"
        local = datetime.strptime(f"{c[0]} {tm}", "%d.%m.%Y %H:%M").replace(tzinfo=BERLIN)
        m = re.match(r"^(\d+)\s*:\s*(\d+)$", c[4])
        games.append({"t": int(local.timestamp() * 1000), "home": c[2], "away": c[3],
                      "hs": int(m.group(1)) if m else None, "as": int(m.group(2)) if m else None})
    if not games:
        raise ValueError(f"keine Spiele fuer Team {b['team']} gefunden")
    return json.dumps({"label": b["label"], "games": games}, ensure_ascii=False)


def bbl2_table(b):
    page = get(f"https://www.2basketballbundesliga.de/{b['table']}/", HTML_HEADERS)
    rows, seen = [], set()
    # Haupttabelle: Zeilen "myteam-table myteam-<id>" mit 14 Spalten (Direktvergleich-Tabellen haben 9 -> uebersprungen)
    for row in re.findall(r'<tr class="myteam-table myteam-\d+">(.*?)</tr>', page, re.S):
        c = cells_of(row)
        if len(c) < 13 or not c[0].isdigit() or c[1] in seen:
            continue
        seen.add(c[1])
        rows.append({"pos": int(c[0]), "name": c[1], "p": c[2], "w": c[3], "l": c[4], "pts": c[5],
                     "diff": c[8], "f": c[12] if len(c) > 12 else ""})
    if not rows:
        raise ValueError("Tabelle nicht gefunden")
    return json.dumps({"label": b["label"], "rows": rows}, ensure_ascii=False)


def bbl2_live():
    """Live-Ticker der 2. Liga (aktueller Spieltag): Viertel 'q' (Q0 = nicht begonnen, E = Ende) und Punkte."""
    data = json.loads(get("https://www.2basketballbundesliga.de/gamesLive.jsn", HTML_HEADERS))
    out = []
    for g in data if isinstance(data, list) else []:
        try:
            local = datetime.strptime(f"{g.get('d')} {g.get('s')}", "%d.%m.%Y %H:%M").replace(tzinfo=BERLIN)
        except Exception:
            continue
        num = lambda v: int(v) if str(v).isdigit() else None
        out.append({"t": int(local.timestamp() * 1000), "home": g.get("c1", ""), "away": g.get("c2", ""),
                    "q": g.get("q", ""), "hs": num(g.get("p1")), "as": num(g.get("p2"))})
    return json.dumps({"games": out}, ensure_ascii=False)


if any(t.get("bbl2") for t in teams) and due("bbl2:live", 10 * 60e3):
    attempt("bbl2:live", "ProB Live-Ticker", bbl2_live)

for t in [t for t in teams if t.get("bbl2")]:
    b = t["bbl2"]
    k = f"bbl2:games:{t['key']}"
    if due(k, 25 * 60e3):  # jeder Lauf (Cron alle 30 min)
        attempt(k, f"{b['label']} Spielplan", lambda b=b: bbl2_games(b))
    k = f"bbl2:table:{t['key']}"
    if due(k, 60 * 60e3):
        attempt(k, f"{b['label']} Tabelle", lambda b=b: bbl2_table(b))

for l in [l for l in leagues if l.get("src") == "bbl2" and l.get("table")]:
    k = f"bbl2:ltable:{l['id']}"
    if due(k, 60 * 60e3):
        attempt(k, f"{l['name']} Tabelle", lambda l=l: bbl2_table({"table": l["table"], "label": l["name"]}))


# ---------- Amateurligen ueber basketball-bund.net (DBB TeamSL) ----------
def dbb_liga(liga):
    base = "https://www.basketball-bund.net/rest/competition"
    sp = json.loads(get(f"{base}/spielplan/id/{liga}"))["data"]
    tb = json.loads(get(f"{base}/table/id/{liga}"))["data"]
    ld = sp.get("ligaData") or {}
    games = []
    for m in sp.get("matches") or []:
        try:
            local = datetime.strptime(f"{m['kickoffDate']} {m.get('kickoffTime') or '00:00'}",
                                      "%Y-%m-%d %H:%M").replace(tzinfo=BERLIN)
        except Exception:
            continue
        res = re.match(r"^\s*(\d+)\s*:\s*(\d+)", str(m.get("result") or ""))
        games.append({"t": int(local.timestamp() * 1000), "home": (m.get("homeTeam") or {}).get("teamname", ""),
                      "away": (m.get("guestTeam") or {}).get("teamname", ""),
                      "hs": int(res.group(1)) if res else None, "as": int(res.group(2)) if res else None,
                      "off": bool(m.get("abgesagt") or m.get("verzicht"))})
    rows = []
    for e in ((tb.get("tabelle") or {}).get("entries") or []):
        rows.append({"pos": e.get("rang"), "name": (e.get("team") or {}).get("teamname", ""), "p": e.get("anzspiele"),
                     "w": e.get("s"), "l": e.get("n"), "pts": e.get("anzGewinnpunkte"), "diff": e.get("korbdiff")})
    label = " ".join(x for x in (ld.get("skName"), ld.get("liganame")) if x)
    return json.dumps({"label": label, "season": ld.get("seasonName"), "games": games, "rows": rows}, ensure_ascii=False)


for liga in sorted({int(t["dbb"]["liga"]) for t in teams if t.get("dbb")} |
                   {int(l["liga"]) for l in leagues if l.get("src") == "dbb"}):
    k = f"dbb:{liga}"
    if due(k, 25 * 60e3):
        attempt(k, f"basketball-bund.net Liga {liga}", lambda liga=liga: dbb_liga(liga))

# ---------- Tabellen von hessenschau.de (1. DBBL) ----------
def hs_table(url):
    page = get(url, HTML_HEADERS)
    m = re.search(r'<table[^>]*seasonPositions[^>]*>(.*?)</table>', page, re.S)
    if not m:
        raise ValueError("Tabelle nicht gefunden")
    rows = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        c = cells_of(row)
        if len(c) < 8 or not c[0].isdigit():
            continue
        rows.append({"pos": int(c[0]), "name": c[1], "p": c[2], "w": c[3], "l": c[4], "pts": c[7],
                     "diff": c[6] if c[6].startswith("-") else "+" + c[6]})
    if not rows:
        raise ValueError("Tabelle leer")
    return json.dumps({"rows": rows}, ensure_ascii=False)


# ---------- Spielplaene von fixturedownload.com (WNBL), Tabelle selbst berechnet ----------
def fd_feed(feed):
    data = json.loads(get(f"https://fixturedownload.com/feed/json/{feed}"))
    games, tab = [], {}
    for m in data:
        try:
            t = int(datetime.strptime(m["DateUtc"][:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("UTC")).timestamp() * 1000)
        except Exception:
            continue
        hs, as_ = m.get("HomeTeamScore"), m.get("AwayTeamScore")
        g = {"t": t, "home": m.get("HomeTeam", ""), "away": m.get("AwayTeam", ""), "hs": hs, "as": as_}
        games.append(g)
        if hs is None or as_ is None:
            continue
        for me, pf, pa in ((g["home"], hs, as_), (g["away"], as_, hs)):
            r = tab.setdefault(me, {"name": me, "p": 0, "w": 0, "l": 0, "pf": 0, "pa": 0})
            r["p"] += 1; r["pf"] += pf; r["pa"] += pa
            r["w" if pf > pa else "l"] += 1
    rows = sorted(tab.values(), key=lambda r: (-(r["w"] / r["p"]), -(r["pf"] / max(r["pa"], 1))))
    for i, r in enumerate(rows):
        r["pos"] = i + 1
        r["pts"] = f"{100 * r['pf'] / max(r['pa'], 1):.1f}"
        r["diff"] = r["pf"] - r["pa"]
    return json.dumps({"games": games, "rows": rows}, ensure_ascii=False)


for l in [l for l in leagues if l.get("src") == "hs"]:
    k = f"hs:{l['id']}"
    if due(k, 60 * 60e3):
        attempt(k, f"{l['name']} Tabelle", lambda l=l: hs_table(l["url"]))
for feed in sorted({t["fd"]["feed"] for t in teams if t.get("fd")} | {l["feed"] for l in leagues if l.get("src") == "fd"}):
    k = f"fd:{feed}"
    if due(k, 25 * 60e3):
        attempt(k, f"fixturedownload {feed}", lambda feed=feed: fd_feed(feed))

# ---------- Spieler (365Scores Athleten: letzte Spiele mit Statistik) ----------
def athlete(pid):
    j = json.loads(get(f"{B365}athletes/?{Q365}&athletes={pid}&fullDetails=true"))
    a = (j.get("athletes") or [{}])[0]
    comps = {c["id"]: c for c in j.get("competitors") or []}
    lm = a.get("lastMatches") or {}
    head = {h.get("type"): h.get("title") for h in lm.get("headers") or []}
    games = []
    for e in (lm.get("games") or [])[:6]:
        g = e.get("game") or {}
        side = lambda c: {"id": (c or {}).get("id"), "name": (c or {}).get("name"), "score": (c or {}).get("score"),
                          "iv": (c or {}).get("imageVersion")}
        games.append({"id": g.get("id"), "start": g.get("startTime"), "comp": g.get("competitionDisplayName"),
                      "status": g.get("statusGroup"), "home": side(g.get("homeCompetitor")),
                      "away": side(g.get("awayCompetitor")), "team": e.get("relatedCompetitor"),
                      "played": e.get("played"), "dnp": e.get("didNotPlayReason"),
                      "stats": {head.get(s.get("type"), str(s.get("type"))): s.get("value")
                                for s in e.get("athleteStats") or []}})
    club = comps.get(a.get("clubId")) or {}
    return json.dumps({"id": a.get("id"), "name": a.get("name"), "clubId": a.get("clubId"),
                       "club": club.get("name"), "clubIv": club.get("imageVersion"),
                       "pos": (a.get("position") or {}).get("shortName"), "games": games}, ensure_ascii=False)


for pl in cfg.get("players", []):
    k = f"ath:{pl['s365']}"
    if due(k, 55 * 60e3):
        attempt(k, f"Spieler {pl['name']}", lambda pid=pl["s365"]: athlete(pid))
for cid in sorted({int(pl["club365"]["id"]) for pl in cfg.get("players", []) if pl.get("club365")}):
    k = f"s365:clubres:{cid}"
    if due(k, 55 * 60e3):  # Vereinsergebnisse (EuroLeague Women ohne Einzelstatistik)
        attempt(k, f"365Scores Vereinsergebnisse {cid}",
                lambda cid=cid: get(f"{B365}games/results/?{Q365}&competitors={cid}"))

def squad(cid):
    """Nationalkader aus 365Scores: Spieler + aktueller Verein (clubId -> competitors)."""
    j = json.loads(get(f"{B365}squads/?{Q365}&competitors={cid}"))
    sq = (j.get("squads") or [{}])[0]
    staff = {p.get("id") for p in sq.get("positions") or [] if p.get("isStaff")}
    comps = {c["id"]: c for c in j.get("competitors") or []}
    out, coach = [], None
    for a in sq.get("athletes") or []:
        pos = a.get("position") or {}
        if pos.get("id") in staff:
            if (a.get("formationPosition") or {}).get("name") == "Coach":
                coach = a.get("name")
            continue
        c = comps.get(a.get("clubId")) or {}
        out.append({"id": a.get("id"), "name": a.get("name"), "pos": pos.get("shortName"),
                    "club": c.get("name"), "clubId": c.get("id"), "clubIv": c.get("imageVersion")})
    out.sort(key=lambda x: (x["name"] or "").split(" ")[-1])
    return json.dumps({"players": out, "coach": coach}, ensure_ascii=False)


def athc(pid):
    """Nur Verein/Position eines Spielers (leichter Abruf fuer den Nationalkader-Pool)."""
    j = json.loads(get(f"{B365}athletes/?{Q365}&athletes={pid}"))
    a = (j.get("athletes") or [{}])[0]
    c = {x["id"]: x for x in j.get("competitors") or []}.get(a.get("clubId")) or {}
    return json.dumps({"id": a.get("id"), "name": a.get("name"), "pos": (a.get("position") or {}).get("shortName"),
                       "club": c.get("name"), "clubId": c.get("id"), "clubIv": c.get("imageVersion")}, ensure_ascii=False)


for pid in sorted({int(x["s365"]) for r in cfg.get("rosters", {}).values() for x in r.get("pool", []) if x.get("s365")}):
    k = f"athc:{pid}"
    if due(k, 12 * 3600e3):
        attempt(k, f"365Scores Spieler {pid}", lambda pid=pid: athc(pid))

for rk in cfg.get("rosters", {}):
    t = next((t for t in teams if t["key"] == rk and t.get("s365")), None)
    k = f"sq:{rk}"
    if t and due(k, 6 * 3600e3):
        attempt(k, f"365Scores Kader {t['short']}", lambda cid=t["s365"]: squad(cid))

# ---------- News ueber Google News RSS ----------
_pn = cfg.get("playerNews")
for t in teams + ([{"key": "_players", "short": "Spieler", "news": _pn["query"], "lang": _pn.get("lang", "de-DE")}] if _pn else []):
    k = f"news:{t['key']}"
    if not due(k, 45 * 60e3):
        continue
    try:
        hl = t.get("lang", "en-US")
        parts = hl.split("-")
        lang = parts[0]
        gl = parts[1] if len(parts) > 1 else lang.upper()
        ce = "zh-Hans" if lang == "zh" else lang
        url = (f"https://news.google.com/rss/search?q={urllib.parse.quote(t['news'])}"
               f"&hl={hl}&gl={gl}&ceid={gl}:{ce}")
        root = ET.fromstring(get(url))
        items = []
        for it in root.iter("item"):
            ts = 0
            try:
                ts = int(parsedate_to_datetime(it.findtext("pubDate")).timestamp() * 1000)
            except Exception:
                pass
            items.append({"h": it.findtext("title") or "", "u": it.findtext("link") or "",
                          "t": ts, "s": it.findtext("source") or ""})
            if len(items) >= 10:
                break
        S["news"][t["key"]] = items
        S["at"][k] = now_ms()
        ok(k)
    except Exception as e:  # noqa: BLE001
        fail(k, f"News {t['short']}: {e}")

# ---------- Rohdaten einsammeln ----------
raw = {}
for name in sorted(os.listdir(CACHE)):
    if name.endswith(".json") and not name.startswith("as_"):
        with open(os.path.join(CACHE, name), encoding="utf-8") as f:
            raw[name[:-5]] = f.read()

# ---------- Logo-Adressen sammeln ----------
urls = set()
blob = "\n".join(v for v in raw.values() if "espncdn" in v).replace("\\/", "/")
urls.update(re.findall(r"https://a\.espncdn\.com/i/teamlogos/(?:nba|ncaa)/500/[a-z0-9]+\.png", blob))
for key, text in raw.items():
    if not key.startswith("s365_"):
        continue
    try:
        j = json.loads(text)
    except Exception:
        continue
    for g in j.get("games") or []:
        for side in ("homeCompetitor", "awayCompetitor"):
            c = g.get(side)
            if c:
                urls.add(logo365(c.get("id"), c.get("imageVersion")))
    for st in j.get("standings") or []:
        for r in st.get("rows") or []:
            c = r.get("competitor")
            if c:
                urls.add(logo365(c.get("id"), c.get("imageVersion")))
for key, text in raw.items():
    if key.startswith("ath_"):
        try:
            for g in json.loads(text).get("games") or []:
                for c in (g.get("home"), g.get("away")):
                    if c and c.get("id"):
                        urls.add(logo365(c["id"], c.get("iv")))
        except Exception:
            pass
for t in teams:
    if str(t.get("logo", "")).startswith("https://"):
        urls.add(t["logo"])
for k, v in (cfg.get("logoOverride") or {}).items():
    if str(v).startswith("https://"):
        urls.add(v)

# ---------- Logos herunterladen (einmalig je Logo) + Hauptfarbe ----------
try:
    from PIL import Image
except ImportError:  # ohne Pillow keine Farben, Logos funktionieren trotzdem
    Image = None


def main_color(data):
    if Image is None:
        return None
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA").resize((32, 32))
        bins = {}
        for r, g, b, a in im.getdata():
            if a < 200:
                continue
            mx, mn = max(r, g, b), min(r, g, b)
            if mx - mn < 50 or mx < 60:
                continue
            key = (r >> 5, g >> 5, b >> 5)
            v = bins.setdefault(key, [0, 0, 0, 0])
            v[0] += 1; v[1] += r; v[2] += g; v[3] += b
        if not bins:
            return None
        n, r, g, b = max(bins.values(), key=lambda v: v[0])
        return "#{:02x}{:02x}{:02x}".format(r // n, g // n, b // n)
    except Exception:
        return None


downloads = 0
for u in sorted(urls):
    have = S["logos"].get(u)
    if have == "" or (have and os.path.exists(os.path.join(PUBLIC, have))):
        continue
    if downloads >= 200:
        break
    downloads += 1
    ext = ".svg" if u.lower().endswith(".svg") else ".png"
    rel = f"logos/{md5_12(u)}{ext}"
    try:
        data = get(u, binary=True)
        with open(os.path.join(PUBLIC, rel), "wb") as f:
            f.write(data)
        S["logos"][u] = rel
        c = main_color(data) if ext == ".png" else None
        if c:
            S["colors"][u] = c
    except Exception:
        S["logos"][u] = ""

# eigene Logos im Ordner public/custom (Feld "logo" ohne https): Farbe bestimmen
for t in teams:
    lp = t.get("logo", "")
    if lp and not lp.startswith("https://") and lp not in S["colors"]:
        p = os.path.join(PUBLIC, lp)
        if os.path.exists(p):
            with open(p, "rb") as f:
                c = main_color(f.read())
            if c:
                S["colors"][lp] = c

# ---------- Ausgabe (Rohdaten verschlankt, damit data.js am Handy klein bleibt) ----------
def slim_side(c):
    return {k: c.get(k) for k in ("id", "name", "score", "isWinner", "imageVersion")} if c else None


def slim(key, text):
    if not key.startswith("s365_"):
        return text
    try:
        j = json.loads(text)
    except Exception:
        return text
    out = {}
    if "games" in j:
        out["games"] = [{"id": g.get("id"), "startTime": g.get("startTime"), "statusGroup": g.get("statusGroup"),
                         "statusText": g.get("statusText"), "stageName": g.get("stageName"),
                         "competitionId": g.get("competitionId"),
                         "competitionDisplayName": g.get("competitionDisplayName"),
                         "homeCompetitor": slim_side(g.get("homeCompetitor")),
                         "awayCompetitor": slim_side(g.get("awayCompetitor"))} for g in j.get("games") or []]
    if "standings" in j:
        out["standings"] = [{"displayName": st.get("displayName"), "isCurrentStage": st.get("isCurrentStage"),
                             "stageNum": st.get("stageNum"), "groups": st.get("groups"),
                             "rows": [{"position": r.get("position"), "groupNum": r.get("groupNum"),
                                       "gamePlayed": r.get("gamePlayed"), "gamesWon": r.get("gamesWon"),
                                       "gamesLost": r.get("gamesLost"), "pct": r.get("pct"),
                                       "competitor": {k: (r.get("competitor") or {}).get(k)
                                                      for k in ("id", "name", "imageVersion")}}
                                      for r in st.get("rows") or []]} for st in j.get("standings") or []]
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


raw = {k: slim(k, v) for k, v in raw.items()}

# ---------- Ausgabe ----------
S["updated"] = now_ms()
pub = {"updated": S["updated"], "teams": teams, "competitions": comp_names, "leagues": leagues, "players": cfg.get("players", []), "rosters": cfg.get("rosters", {}),
       "logoOverride": cfg.get("logoOverride", {}), "news": S["news"], "err": S["err"],
       "logos": S["logos"], "colors": S["colors"]}
parts = ["window.HOOPS=", json.dumps(pub, ensure_ascii=False).replace("</", "<\\/"), ";\nwindow.HOOPS_RAW={"]
parts.append(",".join(json.dumps(k) + ":" + v for k, v in raw.items()))
parts.append("};\n")
tmp = os.path.join(PUBLIC, "data.js.tmp")
with open(tmp, "w", encoding="utf-8") as f:
    f.write("".join(parts))
os.replace(tmp, os.path.join(PUBLIC, "data.js"))
with open(STATE_FILE, "w", encoding="utf-8") as f:
    json.dump(S, f, ensure_ascii=False)
print(f"fertig: {len(raw)} Quellen, {downloads} neue Logos, {len(S['err'])} Fehler")
for v in S["err"].values():
    print("  -", v)
