"""
Statistik som *förklaring* till korten (form, inbördes möten, mål).
Siffran x/10 räknas fortfarande från oddsen i fetch.py – det här visar bara
varför marknaden tror som den gör, och när statistiken säger något annat.

Källa: API-Sports (api-football.com). Samma nyckel fungerar för fotboll och
hockey. Gratisnivån: 100 anrop/dag per sport, max 10 anrop/minut.
"""

import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

HOSTS = {
    "soccer_": "https://v3.football.api-sports.io",
    "icehockey_": "https://v1.hockey.api-sports.io",
}
MOCK_DIR = os.environ.get("ODDSKOLL_STATS_MOCK_DIR")
VOF = {"W": "V", "D": "O", "L": "F"}


def _norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(fc|cf|sc|ac|afc|ssc|hc|if|ik|bk|ff|aik|club|de|the|cd|ca|sv|vfb|vfl|1\.)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _sim(a, b):
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()


class StatsApi:
    def __init__(self, key, max_calls, log):
        self.key, self.max_calls, self.log = key, max_calls, log
        self.calls = {}          # per host
        self.remaining = {}      # per host, från headers
        self.blocked = set()     # hosts som svarat med plan-/kvotfel
        self._last = 0.0

    def get(self, host, path, **params):
        if host in self.blocked:
            return None
        if self.calls.get(host, 0) >= self.max_calls:
            return None
        if self.remaining.get(host, 99) <= 5:
            return None
        self.calls[host] = self.calls.get(host, 0) + 1
        if MOCK_DIR:
            fname = (host.split("//")[1].split(".")[0] + path.replace("/", "__") + "__"
                     + "_".join(f"{k}-{v}" for k, v in sorted(params.items())) + ".json")
            try:
                with open(os.path.join(MOCK_DIR, fname), encoding="utf-8") as f:
                    return json.load(f).get("response")
            except FileNotFoundError:
                return []
        wait = 6.5 - (time.time() - self._last)   # gratisnivån: 10 anrop/min
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()
        url = f"{host}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"x-apisports-key": self.key,
                                                   "User-Agent": "oddskoll/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                rem = r.headers.get("x-ratelimit-requests-remaining")
                if rem is not None:
                    self.remaining[host] = int(float(rem))
                body = json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            self.log.append(f"{host}{path}: {e}")
            return None
        errs = body.get("errors")
        if errs:
            msg = json.dumps(errs, ensure_ascii=False)[:200]
            self.log.append(f"{host}{path}: {msg}")
            print(f"  ! Statistik-API: {msg}", file=sys.stderr)
            low = msg.lower()
            if any(w in low for w in ("token", "key", "requests", "subscription")) and "date" not in low and "season" not in low:
                self.blocked.add(host)
            return None
        return body.get("response")


# ------------------------------------------------------------- matchning
def _find_fixture(fixtures, pick, parse_time, getters):
    start = parse_time(pick["start"])
    best, best_score = None, 0.0
    for fx in fixtures:
        when, home, away = getters(fx)
        try:
            if abs(parse_time(when) - start) > timedelta(minutes=30):
                continue
        except (TypeError, ValueError):
            continue
        score = (_sim(pick["home"], home) + _sim(pick["away"], away)) / 2
        if score > best_score:
            best, best_score = fx, score
    return best if best_score >= 0.55 else None


# ------------------------------------------------------------- texter
def _form_str(seq):
    return " ".join(VOF.get(c, c) for c in seq) if seq else "–"


def _h2h_summary(games, team_id, side_of):
    """games: lista av (datum, hemma_id, borta_id, hemmamål, bortamål)."""
    w = d = l = 0
    goals = []
    for _, hid, aid, hg, ag in games:
        if hg is None or ag is None:
            continue
        goals.append(hg + ag)
        mine, theirs = (hg, ag) if hid == team_id else (ag, hg)
        if mine > theirs:
            w += 1
        elif mine == theirs:
            d += 1
        else:
            l += 1
    return w, d, l, goals


def _lines(pick, home_form, away_form, h2h, home_id, away_id, extra=None):
    """Bygger 1–3 korta rader på svenska."""
    lines = []
    mk, out = pick["market"], pick["outcome"]
    is_home = mk == "h2h" and out == pick["home"]
    is_away = mk == "h2h" and out == pick["away"]
    if is_home or is_away:
        team, f, tid = (pick["home"], home_form, home_id) if is_home else (pick["away"], away_form, away_id)
        opp_form = away_form if is_home else home_form
        if f or opp_form:
            lines.append(f"Form {team}: {_form_str(f)} · motst.: {_form_str(opp_form)}")
        if h2h:
            w, d, l, _ = _h2h_summary(h2h, tid, None)
            if w + d + l:
                lines.append(f"Inbördes senaste {w + d + l}: {w}V {d}O {l}F")
    else:
        if home_form or away_form:
            lines.append(f"Form: {pick['home']} {_form_str(home_form)} · "
                         f"{pick['away']} {_form_str(away_form)}")
        if h2h:
            w, d, l, goals = _h2h_summary(h2h, home_id, None)
            if mk == "totals" and goals:
                over = sum(1 for g in goals if g > pick["point"])
                lines.append(f"Inbördes: snitt {sum(goals) / len(goals):.1f} mål, "
                             f"{over} av {len(goals)} över {pick['point']:g}")
            elif w + d + l:
                lines.append(f"Inbördes senaste {w + d + l}: {d} oavgjorda")
    if extra:
        lines.append(extra)
    return lines


# ------------------------------------------------------------- fotboll
def _dates(picks, now):
    ok = {(now + timedelta(days=d)).strftime("%Y-%m-%d") for d in (-1, 0, 1)}
    return sorted({p["start"][:10] for p in picks} & ok)


def _football(api, host, picks, parse_time, cache, now):
    dates = _dates(picks, now)
    fixtures = []
    for d in dates:
        fixtures += api.get(host, "/fixtures", date=d, timezone="UTC") or []
    getters = lambda fx: (fx["fixture"]["date"], fx["teams"]["home"]["name"], fx["teams"]["away"]["name"])
    for p in picks:
        if p["event_id"] in cache:
            continue
        fx = _find_fixture(fixtures, p, parse_time, getters)
        if not fx:
            continue
        pred = api.get(host, "/predictions", fixture=fx["fixture"]["id"])
        if not pred:
            continue
        pr = pred[0]
        th, ta = pr["teams"]["home"], pr["teams"]["away"]
        hf = (th.get("league", {}).get("form") or "")[-5:]
        af = (ta.get("league", {}).get("form") or "")[-5:]
        h2h = []
        for g in (pr.get("h2h") or [])[-6:]:
            h2h.append((g["fixture"]["date"], g["teams"]["home"]["id"], g["teams"]["away"]["id"],
                        g["goals"]["home"], g["goals"]["away"]))
        extra = None
        try:
            gh = th["last_5"]["goals"]
            ga = ta["last_5"]["goals"]
            extra = (f"Mål/match senaste 5: {pick_short(p['home'])} {gh['for']['average']}–"
                     f"{gh['against']['average']} · {pick_short(p['away'])} "
                     f"{ga['for']['average']}–{ga['against']['average']}")
        except (KeyError, TypeError):
            pass
        cache[p["event_id"]] = {"home_form": hf, "away_form": af, "h2h": h2h,
                                "home_id": th["id"], "away_id": ta["id"], "extra": extra,
                                "start": p["start"]}


def pick_short(name):
    return name


# --------------------------------------------------------------- hockey
def _hockey_form(api, host, team_id, season, before):
    games = api.get(host, "/games", team=team_id, season=season) or []
    done = [g for g in games if g.get("status", {}).get("short") in ("FT", "AOT", "AP")
            and g["date"] < before]
    done.sort(key=lambda g: g["date"])
    out = ""
    for g in done[-5:]:
        hs, as_ = g["scores"]["home"], g["scores"]["away"]
        mine, theirs = (hs, as_) if g["teams"]["home"]["id"] == team_id else (as_, hs)
        out += "W" if mine > theirs else "L"
    return out


def _hockey(api, host, picks, parse_time, cache, now):
    dates = _dates(picks, now)
    games = []
    for d in dates:
        games += api.get(host, "/games", date=d, timezone="UTC") or []
    getters = lambda g: (g["date"], g["teams"]["home"]["name"], g["teams"]["away"]["name"])
    for p in picks:
        if p["event_id"] in cache:
            continue
        g = _find_fixture(games, p, parse_time, getters)
        if not g:
            continue
        hid, aid = g["teams"]["home"]["id"], g["teams"]["away"]["id"]
        season = g.get("league", {}).get("season")
        hf = _hockey_form(api, host, hid, season, g["date"]) if season else ""
        af = _hockey_form(api, host, aid, season, g["date"]) if season else ""
        raw = api.get(host, "/games/h2h", h2h=f"{hid}-{aid}") or []
        done = sorted((x for x in raw if x.get("status", {}).get("short") in ("FT", "AOT", "AP")),
                      key=lambda x: x["date"])[-6:]
        h2h = [(x["date"], x["teams"]["home"]["id"], x["teams"]["away"]["id"],
                x["scores"]["home"], x["scores"]["away"]) for x in done]
        if hf or af or h2h:  # spara inte tomma svar, försök igen nästa körning
            cache[p["event_id"]] = {"home_form": hf, "away_form": af, "h2h": h2h,
                                    "home_id": hid, "away_id": aid, "extra": None, "start": p["start"]}


# ------------------------------------------------------------------ main
def add_explanations(picks, key, max_calls, parse_time, cache, now):
    """Lägger till pick['why'] = [rader]. Returnerar logg med eventuella fel."""
    log = []
    for p in picks:  # alltid: vad marknaden säger
        src = "Pinnacle" if p["source"] == "Pinnacle" else p["source"]
        p["why"] = [f"Marknaden ({src}): rättvist odds {p['fair_odds']:.2f} → {round(p['prob'] * 100)} %"]
    if not key:
        return ["Ingen API_FOOTBALL_KEY – bara marknadsrad visas."]
    api = StatsApi(key, max_calls, log)
    for prefix, host in HOSTS.items():
        group = [p for p in picks if p["sport"].startswith(prefix)]
        if not group:
            continue
        # unika matcher, i prioritetsordning
        seen, uniq = set(), []
        for p in group:
            if p["event_id"] not in seen:
                seen.add(p["event_id"])
                uniq.append(p)
        try:
            (_football if prefix == "soccer_" else _hockey)(api, host, uniq, parse_time, cache, now)
        except Exception as e:  # statistik får aldrig stoppa oddsen
            log.append(f"{prefix}: {type(e).__name__}: {e}")
    for p in picks:
        st = cache.get(p["event_id"])
        if st:
            p["why"] += _lines(p, st["home_form"], st["away_form"], st["h2h"],
                               st["home_id"], st["away_id"], st.get("extra"))
    # rensa gammal cache
    for k in [k for k, v in cache.items() if parse_time(v["start"]) < now - timedelta(days=2)]:
        del cache[k]
    log.append(f"Statistikanrop: {api.calls}, kvar idag: {api.remaining}")
    return log
