# Oddskoll

Dagens bästa singelspel – fotboll, hockey och tennis – med säkerhet 1–10, värde och en dubbel-räknare.

## Hur det räknar

1. **Rättvis chans.** Pinnacle är det skarpaste spelbolaget. Vi tar bort deras marginal och får marknadens bästa uppskattning av den verkliga chansen. Saknas Pinnacle används ett snitt av minst 4 bolag.
2. **Värde.** `chans × odds − 1`, mot de bästa oddsen hos svenska bolag (Unibet, LeoVegas, Betsson, NordicBet, Coolbet, 888sport). Plus = spelet betalar mer än det borde.
3. **Säkerhet 1–10** = chansen avrundad, 7/10 ≈ 70 %.
4. **bet365** finns inte i gratis-API:t. Varje kort visar därför *"Spela om bet365 ger minst X"*. Skriv in bet365-oddset i "Mina odds" så räknas värdet om, även för dubblar.
5. **Förklaring per kort.** Form (V/O/F), inbördes möten och målsnitt från API-Football, plus vad marknaden säger. Statistiken är bara förklaring – siffran x/10 kommer från oddsen. Tennis får bara marknadsraden.
6. **Historik.** Alla värdespel loggas och rättas automatiskt efter matchen. Efter 100–200 spel vet du om det fungerar.

## Kom igång (ca 5 min)

1. Skaffa en gratis nyckel på <https://the-odds-api.com> (gratisnivån räcker för en körning per dag).
2. I repot: **Settings → Secrets and variables → Actions → New repository secret**
   Namn: `ODDS_API_KEY`, värde: din nyckel.
   Lägg också till `API_FOOTBALL_KEY` (gratis på <https://dashboard.api-football.com>, 100 anrop/dag) för form och inbördes möten. Utan den visas bara marknadsraden.
3. **Settings → Pages**: Source = *Deploy from a branch*, branch = `main`, mapp = `/ (root)`.
4. **Actions → Uppdatera odds → Run workflow** för första hämtningen. Sedan körs den automatiskt 08:40 varje morgon.
5. Öppna sidan och lägg den på hemskärmen (Dela → Lägg till på hemskärmen).

## Inställningar (`config.json`)

| Fält | Vad det gör |
|---|---|
| `sports` | Ligor i prioritetsordning. `soccer_*` = alla aktiva fotbollsligor; de roterar per dag så fler ligor täcks över veckan. |
| `max_credits_per_run` | Tak per körning. Varje liga kostar 1 kredit per marknad. Skriptet sprider dessutom ut det som är kvar över månadens dagar. |
| `markets_by_sport_prefix` | `h2h` = 1X2/vinnare, `totals` = över/under, `spreads` = handikapp. |
| `my_bookmakers` | Bolagen vars odds räknas som "bästa odds". |
| `filters` | Min/max odds, minsta chans, minsta värde (0.02 = +2 %), timmar framåt. |

**Kreditbudget:** 16 krediter/körning ≈ 500/mån, alltså ungefär 8–12 ligor per dag. Vill du ha fler ligor: ta bort `totals` för fotboll (halverar kostnaden). Sidan visar hur många krediter som är kvar.

## Kör lokalt

```bash
ODDS_API_KEY=din_nyckel python3 scripts/fetch.py
python3 -m http.server 8000   # öppna http://localhost:8000
```

Spela med pengar du har råd att förlora. Spelpaus.se och Stödlinjen (020-81 91 00) finns om det behövs.
