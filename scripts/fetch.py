#!/usr/bin/env python3
"""
Oddskoll – hämtar odds från The Odds API och letar spel med värde.

Idé: Marknadens skarpaste odds (Pinnacle, annars ett snitt av många bolag)
är den bästa uppskattningen av verklig sannolikhet. Vi tar bort bolagets
marginal ("devig"), får en rättvis sannolikhet och jämför den med de bästa
oddsen hos bolagen du faktiskt spelar på. Värde = sannolikhet × odds − 1.

Körs av GitHub Actions (se .github/workflows/update.yml) men går också att
köra lokalt:  ODDS_API_KEY=xxx python3 scripts/fetch.py

Endast standardbiblioteket används – inga paket behöver installeras.
"""

import fnmatch
import itertools
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
API = "https://api.the-odds-api.com/v4"

# Kan sättas av tester för att läsa svar från disk i stället för nätet.
MOCK_DIR = os.environ.get("ODDSKOLL_MOCK_DIR")
NOW = (
    datetime.fromisoformat(os.environ["ODDSKOLL_NOW"])
    if os.environ.get("ODDSKOLL_NOW")
    else datetime.now(timezone.utc)
)


# ---------------------------------------------------------------- hjälpare
def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


class Api:
    """Liten klient som håller koll på hur många krediter som finns kvar."""

    def __init__(self, key):
        self.key = key
        self.remaining = None
        self.used_this_run = 0

    def get(self, path, **params):
        if MOCK_DIR:
            name = path.strip("/").replace("/", "__") + ".json"
            data = load_json(os.path.join(MOCK_DIR, name), [])
            cost = int(params.pop("_cost", 0))
            self.used_this_run += cost
            self.remaining = (self.remaining if self.remaining is not None else 500) - cost
            return data
        params.pop("_cost", None)
        params["apiKey"] = self.key
        url = f"{API}{path}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"User-Agent": "oddskoll/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                rem = r.headers.get("x-requests-remaining")
                last = r.headers.get("x-requests-last")
                if rem is not None:
                    self.remaining = int(float(rem))
                if last is not None:
                    self.used_this_run += int(float(last))
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            print(f"  ! API-fel {e.code} för {path}: {body}", file=sys.stderr)
            if e.code in (401, 429):
                raise SystemExit("Stoppar: ogiltig nyckel eller slut på krediter.")
            return None


# ------------------------------------------------------------ välj ligor
def choose_sports(cfg, active):
    """Ligor i den ordning de står i config. Wildcards expanderas på plats
    och roterar per dag, så fler ligor täcks under veckan."""
    active_keys = [s["key"] for s in active if not s.get("has_outrights")]
    titles = {s["key"]: s.get("title", s["key"]) for s in active}
    explicit = {p for p in cfg["sports"] if not any(ch in p for ch in "*?[")}
    chosen = []
    for pat in cfg["sports"]:
        if pat in explicit:
            hits = [pat] if pat in active_keys else []
        else:
            hits = [k for k in sorted(fnmatch.filter(active_keys, pat)) if k not in explicit]
            if hits:
                shift = NOW.timetuple().tm_yday % len(hits)
                hits = hits[shift:] + hits[:shift]
        chosen += [k for k in hits if k not in chosen]
    return chosen, titles


def markets_for(cfg, sport):
    for prefix, mk in cfg["markets_by_sport_prefix"].items():
        if sport.startswith(prefix):
            return mk
    return ["h2h"]


# ------------------------------------------------------- sannolikheter
def devig(prices):
    """Proportionell borttagning av marginal. prices: {namn: odds}."""
    inv = {n: 1.0 / p for n, p in prices.items() if p and p > 1.0}
    if len(inv) != len(prices):
        return None
    s = sum(inv.values())
    return {n: v / s for n, v in inv.items()}


def market_groups(event):
    """Grupperar varje boks utfall per (marknad, linje, utfallsuppsättning)."""
    groups = {}
    for bk in event.get("bookmakers", []):
        for m in bk.get("markets", []):
            by_point = {}
            for o in m.get("outcomes", []):
                by_point.setdefault(o.get("point"), {})[o["name"]] = float(o["price"])
            for point, prices in by_point.items():
                key = (m["key"], point, frozenset(prices))
                groups.setdefault(key, {})[bk["key"]] = prices
    return groups


def label(sport, event, mkey, point, name, n_outcomes):
    home, away = event["home_team"], event["away_team"]
    if mkey == "h2h":
        if n_outcomes == 3:
            if name == home:
                return f"1 – {home} vinner"
            if name == away:
                return f"2 – {away} vinner"
            return "X – Oavgjort"
        extra = " (inkl. förl.)" if sport.startswith("icehockey_") else ""
        return f"{name} vinner{extra}"
    if mkey == "totals":
        unit = "mål" if sport.startswith(("soccer_", "icehockey_")) else "games"
        return f"{'Över' if name == 'Over' else 'Under'} {point:g} {unit}"
    if mkey == "spreads":
        return f"{name} {point:+g} (handikapp)"
    return f"{mkey}: {name} {point if point is not None else ''}".strip()


def analyse(cfg, sport, title, events):
    f = cfg["filters"]
    mine = set(cfg["my_bookmakers"])
    sharp = cfg["sharp_bookmaker"]
    out = []
    horizon = NOW + timedelta(hours=f["hours_ahead"])
    for ev in events:
        start = parse_time(ev["commence_time"])
        if not (NOW < start <= horizon):
            continue
        for (mkey, point, names), books in market_groups(ev).items():
            if sharp in books:
                fair = devig(books[sharp])
                source = "Pinnacle"
            else:
                fairs = [d for d in (devig(p) for p in books.values()) if d]
                if len(fairs) < cfg["min_books_for_consensus"]:
                    continue
                fair = {n: sum(d[n] for d in fairs) / len(fairs) for n in names}
                source = f"snitt {len(fairs)} bolag"
            if not fair:
                continue
            for name in names:
                p = fair[name]
                best_bk, best = None, 0.0
                for bk, prices in books.items():
                    if bk in mine and prices[name] > best:
                        best_bk, best = bk, prices[name]
                if not best_bk:
                    continue
                value = p * best - 1
                out.append({
                    "id": f"{ev['id']}|{mkey}|{point}|{name}",
                    "event_id": ev["id"],
                    "sport": sport,
                    "league": title,
                    "start": ev["commence_time"],
                    "home": ev["home_team"],
                    "away": ev["away_team"],
                    "market": mkey,
                    "point": point,
                    "outcome": name,
                    "label": label(sport, ev, mkey, point, name, len(names)),
                    "prob": round(p, 4),
                    "confidence": max(1, min(10, round(p * 10))),
                    "fair_odds": round(1 / p, 3),
                    "min_odds_for_value": round((1 + f["min_value"]) / p, 2),
                    "best_odds": best,
                    "best_book": best_bk,
                    "value": round(value, 4),
                    "source": source,
                    "n_books": len(books),
                })
    return out


def is_candidate(cfg, c):
    f = cfg["filters"]
    return f["min_odds"] <= c["best_odds"] <= f["max_odds"] and c["prob"] >= f["min_fair_probability"]


def best_doubles(picks, limit=5, max_odds=4.5):
    res = []
    for a, b in itertools.combinations(picks, 2):
        if a["event_id"] == b["event_id"]:
            continue
        odds = a["best_odds"] * b["best_odds"]
        if odds > max_odds:
            continue
        prob = a["prob"] * b["prob"]
        res.append({"ids": [a["id"], b["id"]], "odds": round(odds, 2),
                    "prob": round(prob, 4), "value": round(prob * odds - 1, 4)})
    res.sort(key=lambda d: d["value"], reverse=True)
    return res[:limit]


# --------------------------------------------------------------- avräkning
def settle(api, history, active_keys, max_cost=6):
    pending = [h for h in history if h["status"] == "pending"
               and parse_time(h["start"]) < NOW - timedelta(hours=3)]
    sports = sorted({h["sport"] for h in pending})
    spent = 0
    for sport in sports:
        if sport not in active_keys:
            continue
        if spent + 2 > max_cost:
            break  # resten rättas vid nästa körning
        spent += 2
        data = api.get(f"/sports/{sport}/scores", daysFrom=3, dateFormat="iso", _cost=2)
        if not data:
            continue
        by_id = {e["id"]: e for e in data}
        for h in pending:
            if h["sport"] != sport:
                continue
            ev = by_id.get(h["event_id"])
            if not ev or not ev.get("completed") or not ev.get("scores"):
                if parse_time(h["start"]) < NOW - timedelta(days=4):
                    h["status"] = "void"
                continue
            sc = {s["name"]: float(s["score"]) for s in ev["scores"]}
            hs, as_ = sc.get(h["home"]), sc.get(h["away"])
            if hs is None or as_ is None:
                continue
            h["result"] = f"{hs:g}–{as_:g}"
            if h["market"] == "h2h":
                winner = h["home"] if hs > as_ else h["away"] if as_ > hs else "Draw"
                h["status"] = "won" if winner == h["outcome"] else "lost"
            elif h["market"] == "totals":
                tot = hs + as_
                if tot == h["point"]:
                    h["status"] = "push"
                else:
                    over = tot > h["point"]
                    h["status"] = "won" if (h["outcome"] == "Over") == over else "lost"
            else:
                h["status"] = "void"
    return spent


# ------------------------------------------------------------------- main
def main():
    cfg = load_json(os.path.join(ROOT, "config.json"), None)
    if not cfg:
        raise SystemExit("config.json saknas eller är trasig.")
    key = os.environ.get("ODDS_API_KEY")
    if not key and not MOCK_DIR:
        raise SystemExit("Sätt ODDS_API_KEY (GitHub: Settings → Secrets → Actions).")
    api = Api(key)

    active = api.get("/sports") or []  # gratis anrop
    active_keys = {s["key"] for s in active}
    # Dagsbudget: aldrig mer än max_credits_per_run, och det som är kvar
    # sprids över resten av månaden. Sports-anropet ovan är gratis och ger
    # x-requests-remaining. Rättning av resultat räknas in i samma budget.
    budget = cfg.get("max_credits_per_run", 16)
    if api.remaining is not None:
        nxt = (NOW.replace(day=28) + timedelta(days=4)).replace(day=1)
        days_left = max(1, (nxt.date() - NOW.date()).days)
        budget = min(budget, max(0, (api.remaining - 6) // days_left))

    history = load_json(os.path.join(DATA, "history.json"), [])
    spent = 0
    if cfg.get("settle_results", True):
        spent = settle(api, history, active_keys, max_cost=min(6, budget))

    chosen, titles = choose_sports(cfg, active)
    all_rows, fetched = [], []
    for sport in chosen:
        mk = markets_for(cfg, sport)
        cost = len(mk)  # en region
        if spent + cost > budget:
            continue  # försök en billigare liga längre ner i listan
        spent += cost
        events = api.get(f"/sports/{sport}/odds", regions=cfg["region"],
                         markets=",".join(mk), oddsFormat="decimal", dateFormat="iso",
                         commenceTimeFrom=iso(NOW),
                         commenceTimeTo=iso(NOW + timedelta(hours=cfg["filters"]["hours_ahead"])),
                         _cost=cost)
        if events is None:
            continue
        fetched.append({"key": sport, "title": titles.get(sport, sport), "events": len(events)})
        all_rows += analyse(cfg, sport, titles.get(sport, sport), events)
        print(f"  {sport}: {len(events)} matcher")

    cands = [c for c in all_rows if is_candidate(cfg, c)]
    cands.sort(key=lambda c: c["value"], reverse=True)
    value_picks = [c for c in cands if c["value"] >= cfg["filters"]["min_value"]]
    value_picks = value_picks[: cfg["filters"]["max_picks"]]
    # "Säkra" utan värde visas också (för jämförelse), men begränsat.
    safest = sorted((c for c in cands if c not in value_picks),
                    key=lambda c: c["prob"], reverse=True)[:25]

    # Förklaringar: marknadsrad på alla, statistik på värdespel + de säkraste.
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from stats import add_explanations
    cache_path = os.path.join(DATA, "stats_cache.json")
    cache = load_json(cache_path, {})
    n_stats = cfg.get("stats_cards", 15)
    stats_log = add_explanations(value_picks + safest[:n_stats], os.environ.get("API_FOOTBALL_KEY"),
                                 cfg.get("stats_max_calls_per_sport", 40), parse_time, cache, NOW)
    for c in safest[n_stats:]:
        c["why"] = [f"Marknaden: rättvist odds {c['fair_odds']:.2f} → {round(c['prob'] * 100)} %"]
    save_json(cache_path, cache)

    # Logga värdespel för uppföljning (en gång per spel).
    known = {h["id"] for h in history}
    for c in value_picks:
        if c["id"] not in known:
            history.append({**{k: c[k] for k in (
                "id", "event_id", "sport", "league", "start", "home", "away", "market",
                "point", "outcome", "label", "prob", "best_odds", "best_book", "value")},
                "logged_at": iso(NOW), "status": "pending"})
    history = history[-1500:]

    save_json(os.path.join(DATA, "picks.json"), {
        "generated_at": iso(NOW),
        "credits_remaining": api.remaining,
        "credits_used_this_run": api.used_this_run,
        "sports": fetched,
        "filters": cfg["filters"],
        "picks": value_picks,
        "others": safest,
        "doubles": best_doubles(value_picks),
        "stats_log": stats_log,
    })
    save_json(os.path.join(DATA, "history.json"), history)
    print(f"Klart: {len(value_picks)} värdespel, {len(safest)} övriga. "
          f"Krediter kvar: {api.remaining} (använda nu: {api.used_this_run}).")


if __name__ == "__main__":
    main()
