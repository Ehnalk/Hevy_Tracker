# Hevy Progress Dashboard

Persönliches Dashboard, das deine Hevy-Workouts über die offizielle API zieht
und den Fortschritt pro Übung als geschätzten 1-Rep-Max (Epley-Formel)
visualisiert — auf einer **lückenlosen Tagesachse**, sodass Trainingspausen
sichtbar bleiben statt komprimiert zu werden.

## Features

- Inkrementeller Sync gegen die Hevy-API (`GET /v1/workouts`)
- SQLite-Cache (idempotent — Re-Syncs überschreiben editierte Workouts korrekt)
- Epley-1RM mit Reps-Cap bei 12 (Sets darüber werden ignoriert, da Epley unzuverlässig)
- Lückenlose Tagesachse mit zwei wählbaren Lückenfüll-Modi:
  - **Forward-fill** (Stufenlinie, letzter Wert hält)
  - **Linear** (Interpolation zwischen Trainingstagen)
- Filter nach Übungen und Zeitraum (Presets: 30 Tage / 3 / 6 / 12 Monate / Alles)
- Statistik-Panel: Total-/Range-Workouts, Volumen, Workouts/Woche, Streak, Top-PRs
- Konsistente, kollisionsfreie Farbzuordnung pro Übung

## Voraussetzungen

- Python 3.10+
- Hevy-Pro-Abo (für API-Zugang) und einen API-Key aus den App-Einstellungen

## Setup

```bash
# 1. Virtuelles Environment
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 2. Abhängigkeiten
pip install -r requirements.txt

# 3. API-Key konfigurieren
cp .env.example .env
# .env öffnen und HEVY_API_KEY=... eintragen

# 4. App starten
python app.py
```

Dann im Browser: <http://127.0.0.1:8050>

Beim **allerersten Start** ist die DB leer und es wird automatisch ein voller
Sync angestoßen (~270 Workouts ≈ 27 API-Seiten ≈ ~15 Sekunden). Danach läuft
jeder weitere Start aus dem lokalen Cache. Refresh holt nur neue Workouts.

## Bedienung

- **Refresh** lädt nur Workouts, die seit dem letzten Sync neu/geändert sind.
- **Voll-Sync** ignoriert den Cache und lädt alles neu (selten nötig).
- **Übungen**: Multi-Select. Leer = alle anzeigen. Hier kannst du z.B. den
  "Wrist Roller" oder Cardio-Geräte ausblenden, die zwar Gewicht+Reps loggen,
  aber nicht ins 1RM-Bild passen.
- **Lückenfüllung**: Forward-fill ist konservativ (kein erfundener
  Fortschritt), Linear ist visuell glatter.
- Klick auf Legende = Übung ein-/ausblenden.

## Projektstruktur

```
hevy_dashboard/
├── app.py                  # Dash-Layout + Callbacks (Einstiegspunkt)
├── config.py               # Konstanten, .env-Loading, Logging-Setup
├── .env.example            # Vorlage für .env
├── requirements.txt
├── README.md
├── data/
│   └── workouts.db         # SQLite (auto-generiert)
├── src/
│   ├── __init__.py
│   ├── hevy_api.py         # API-Client (Auth, Pagination, Retries)
│   ├── database.py         # SQLite-Schema, Upserts, Pandas-Export
│   ├── analytics.py        # Epley-1RM, Tagesaggregat, Stats
│   └── visualizations.py   # Plotly-Chart
└── assets/                 # Optional: custom.css für Dash
```

## Designentscheidungen

| Frage | Entscheidung | Wo umgesetzt |
|---|---|---|
| Welche Set-Typen ins 1RM? | Alle (normal, warmup, failure, dropset) | `analytics.filter_strength_sets` |
| Cardio/Bodyweight? | Komplett ignoriert (kein `weight_kg` → raus) | `analytics.filter_strength_sets` |
| Lückenfüllung? | Toggle im UI (`ffill` / `linear`) | `analytics.build_progress_dataframe` |
| Epley-Reps-Cap? | 12 — Sets darüber werden ignoriert | `config.EPLEY_MAX_REPS` |
| Farbzuordnung? | Sortierter Index in 20er-Palette, kollisionsfrei bis 20 Übungen | `visualizations.color_for_exercise` |

## Schrittweise verifizieren

So kannst du die Anwendung Stück für Stück gegenchecken:

1. **API-Key korrekt?**
   ```bash
   python -c "from src.hevy_api import HevyClient; \
       c = HevyClient(); next(c.iter_workouts())"
   ```
   Wirft `HevyApiError` mit klarer Meldung bei 401/403.

2. **DB-Schema OK?** Nach erstem `app.py`-Start:
   ```bash
   sqlite3 data/workouts.db ".schema"
   sqlite3 data/workouts.db "SELECT COUNT(*) FROM workouts;"
   ```

3. **Sync funktioniert?** Logs im Terminal zeigen `Lade Workout-Seite N`-Zeilen.

4. **1RM-Berechnung händisch nachprüfen?**
   Suche im UI eine Übung mit bekanntem Satz, z.B. 100 kg × 5 Reps:
   1RM = 100 × (1 + 5/30) = **116.7 kg**. Sollte im Hover-Tooltip stehen.

5. **Lückenlose Achse?** Trainingspause einbauen (kein Workout für 1 Woche) —
   im Chart muss eine flache (ffill) oder schräge (linear) Strecke entstehen,
   nicht eine zusammengezogene Linie.

6. **Inkrementeller Sync?** Logge einen neuen Workout in Hevy, drücke Refresh.
   Log sollte zeigen, dass nach 1 Seite + Treffer auf bekannte ID gestoppt wird.

## Fehlerbehandlung

- **401/403** → API-Key fehlt oder ist ungültig. App zeigt Fehler im Sync-Status.
- **429** → Rate-Limit. Client wartet `Retry-After` Sekunden und versucht erneut.
- **Netzwerk-Timeout** → bis zu 3 Versuche mit exponentiellem Backoff (2/4/8 s).
- **Leere DB** → Chart zeigt freundlichen Platzhalter mit Refresh-Hinweis.

## Bekannte Limitierungen

- **Wrist Roller & ähnliche Reiz-Tracker** loggen Gewicht+Reps und sind
  technisch von "echten" Kraftübungen nicht zu unterscheiden. Workaround:
  über Übungs-Multi-Select ausblenden.
- **Erster 1RM = 100%-Referenz**: Wenn du eine Übung gerade erst angefangen
  hast und der erste Wert noch wenig aussagekräftig ist, wirkt der Fortschritt
  überproportional groß. Längerfristig stabilisiert sich das Bild.
- **Epley vs. andere Formeln**: Brzycki, Lombardi etc. weichen leicht ab.
  Wir nutzen Epley wie spezifiziert.
