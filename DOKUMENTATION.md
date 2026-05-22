# Hevy Progress Dashboard — Ausführliche Dokumentation

## Inhaltsverzeichnis

1. [Projektübersicht](#1-projektübersicht)
2. [Architektur](#2-architektur)
3. [Setup & Konfiguration](#3-setup--konfiguration)
4. [Modulreferenz](#4-modulreferenz)
   - [config.py](#41-configpy)
   - [src/hevy_api.py](#42-srchevy_apipy)
   - [src/database.py](#43-srcdatabasepy)
   - [src/analytics.py](#44-srcanalyticspy)
   - [src/cleaning.py](#45-srccleaningpy)
   - [src/visualizations.py](#46-srcvisualizationspy)
   - [app.py](#47-apppy)
5. [Datenpipeline](#5-datenpipeline)
6. [Algorithmen im Detail](#6-algorithmen-im-detail)
   - [Epley-1RM-Formel](#61-epley-1rm-formel)
   - [Lückenlose Tagesachse & Lückenfüllung](#62-lückenlose-tagesachse--lückenfüllung)
   - [Ausreißererkennung (MAD)](#63-ausreißererkennung-mad)
   - [Stufensprung-Erkennung](#64-stufensprung-erkennung)
   - [Stufensprung-Korrektur](#65-stufensprung-korrektur)
   - [Steigungsberechnung (Slopes)](#66-steigungsberechnung-slopes)
7. [Datenbankschema](#7-datenbankschema)
8. [UI-Referenz](#8-ui-referenz)
9. [Konfigurationsparameter](#9-konfigurationsparameter)
10. [Fehlerbehandlung & Robustheit](#10-fehlerbehandlung--robustheit)
11. [Bekannte Limitierungen & Designentscheidungen](#11-bekannte-limitierungen--designentscheidungen)
12. [Debugging & Verifizierung](#12-debugging--verifizierung)

---

## 1. Projektübersicht

Das **Hevy Progress Dashboard** ist eine lokale Web-App, die Trainingsdaten aus der [Hevy-App](https://hevy.com) über die offizielle REST-API abruft, in einer lokalen SQLite-Datenbank zwischenspeichert und interaktiv als Fortschritts-Dashboard visualisiert.

**Kernidee:** Für jede Kraftübung wird der geschätzte *One-Rep-Max* (1RM) nach der Epley-Formel berechnet und als Prozentwert relativ zum ersten gemessenen Wert dargestellt. Dadurch sind unterschiedlich starke Übungen direkt vergleichbar — z. B. Kniebeuge und Bizepscurl landen beide bei 100 % als Startpunkt.

**Besonderheit gegenüber einfachen Charts:** Die X-Achse ist *lückenlos täglich* aufgespannt. Trainingspausen erscheinen als sichtbare Plateaus statt als komprimierte Lücken. Der Nutzer wählt, wie die Lücken gefüllt werden (Forward-fill oder lineare Interpolation).

### Technologie-Stack

| Komponente | Bibliothek | Zweck |
|---|---|---|
| Web-Framework | Dash 2.x + Bootstrap | Reaktives UI ohne eigenen JS-Code |
| Visualisierung | Plotly | Interaktive Charts |
| Datenhaltung | SQLite (via `sqlite3`) | Lokaler, schreibbarer Cache |
| Datenmanipulation | pandas 2.x | Aggregation, Reindexierung, Fillmethoden |
| Numerik | NumPy | MAD-Algorithmus, Regressionssteigung |
| API-Kommunikation | requests | Hevy-REST-API |
| Konfiguration | python-dotenv | `.env`-Datei für Secrets |

---

## 2. Architektur

```
┌──────────────────────────────────────────────────────────────┐
│                        Browser (Dash)                         │
│  ┌──────────────────┐        ┌────────────────────────────┐  │
│  │     Sidebar       │        │        Main Pane           │  │
│  │  - Refresh-Btn   │        │  - Tab: Fortschritt        │  │
│  │  - Zeitraum      │        │    → progress-graph        │  │
│  │  - Übungsfilter  │        │  - Tab: Ableitung          │  │
│  │  - Bereinigung   │        │    → slope-graphs          │  │
│  │  - Stats-Panel   │        │                            │  │
│  └──────────────────┘        └────────────────────────────┘  │
└──────────────────────────────┬───────────────────────────────┘
                               │ Dash Callbacks (Python)
                               ▼
┌──────────────────────────────────────────────────────────────┐
│                          app.py                               │
│  sync_from_api()   on_refresh()   on_progress_update()       │
│  on_slope_update() on_mode_select() on_step_change_toggle()  │
└───────────┬──────────────────────────────────────────────────┘
            │
  ┌─────────┼──────────────────────────────────────────────┐
  │         │                                               │
  ▼         ▼                                               ▼
hevy_api  database                                      analytics
  │         │                                           cleaning
  │     SQLite-DB                                    visualizations
  │    (workouts.db)
  │
Hevy REST API
(api.hevyapp.com)
```

### Datenfluss (vereinfacht)

```
Hevy API → HevyClient.iter_workouts()
         → Database.upsert_workouts()
         → Database.load_sets_dataframe()
         → analytics.daily_best_1rm()
         → cleaning.detect_outliers_mad()
         → cleaning.detect_step_changes()
         → analytics.build_progress_dataframe()
         → visualizations.build_progress_figure()
         → dcc.Graph im Browser
```

---

## 3. Setup & Konfiguration

### Voraussetzungen

- Python 3.10 oder neuer
- Hevy Pro-Abo (für API-Zugang)
- API-Key aus der Hevy-App: *Settings → Developer → API Keys*

### Installation

```bash
# 1. Repository klonen / Ordner anlegen
git clone <repo-url> hevy_dashboard
cd hevy_dashboard

# 2. Virtuelles Environment
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Abhängigkeiten installieren
pip install -r requirements.txt

# 4. API-Key konfigurieren
cp .env.example .env
# .env öffnen und HEVY_API_KEY=dein-key eintragen
```

### App starten

```bash
python app.py
```

Dann im Browser: `http://127.0.0.1:8050`

**Erster Start:** Ist die Datenbank leer und `HEVY_API_KEY` gesetzt, wird automatisch ein vollständiger Sync angestoßen. Bei ~270 Workouts (27 Seiten à 10) dauert das ca. 15–30 Sekunden.

### Umgebungsvariablen

| Variable | Pflicht | Standard | Beschreibung |
|---|---|---|---|
| `HEVY_API_KEY` | Ja | — | API-Key der Hevy-App |
| `HEVY_API_BASE_URL` | Nein | `https://api.hevyapp.com` | API-Basis-URL (für Tests) |
| `DB_PATH` | Nein | `data/workouts.db` | Relativer Pfad zur SQLite-Datei |
| `HOST` | Nein | `127.0.0.1` | Bind-Adresse des Dash-Servers |
| `PORT` | Nein | `8050` | Port des Dash-Servers |
| `DEBUG` | Nein | `0` | `1` aktiviert Hot-Reload |
| `LOG_LEVEL` | Nein | `INFO` | Python-Logging-Level |

---

## 4. Modulreferenz

### 4.1 `config.py`

Zentrale Konfigurationsdatei. Lädt `.env` via `python-dotenv` und stellt alle Tuning-Parameter als typisierte Konstanten bereit. **Kein Modul außer `config.py` liest direkt aus Umgebungsvariablen.**

#### Wichtige Konstanten

| Konstante | Typ | Wert | Bedeutung |
|---|---|---|---|
| `HEVY_API_KEY` | `str \| None` | `.env` | Authentifizierungs-Key |
| `HEVY_API_BASE_URL` | `str` | `https://api.hevyapp.com` | Basis-URL für alle API-Requests |
| `HEVY_AUTH_HEADER` | `str` | `"api-key"` | Header-Name für Auth (kein Bearer) |
| `API_PAGE_SIZE` | `int` | `10` | Workouts pro API-Seite |
| `API_REQUEST_TIMEOUT_SECONDS` | `int` | `30` | Timeout pro Request |
| `API_RETRY_MAX_ATTEMPTS` | `int` | `3` | Maximale Retry-Versuche |
| `API_RETRY_BACKOFF_BASE_SECONDS` | `float` | `2.0` | Backoff-Basis (exponentiell: 2/4/8 s) |
| `API_INTER_REQUEST_DELAY_SECONDS` | `float` | `0.5` | Pause zwischen Seiten-Requests |
| `DB_PATH` | `Path` | `data/workouts.db` | SQLite-Datei |
| `EPLEY_MAX_REPS` | `int` | `12` | Reps-Cap für Epley (Sets darüber werden ignoriert) |
| `INCLUDED_SET_TYPES` | `frozenset` | `frozenset()` | Leer = alle Set-Typen erlaubt |
| `STEP_CHANGE_REL_THRESHOLD` | `float` | `0.10` | ±10 % relativer Sprung = Kandidat |
| `STEP_CHANGE_STABILITY_WINDOW` | `int` | `1` | Folge-Workouts zur Stabilitätsverifikation |
| `STEP_CHANGE_STABILITY_TOLERANCE` | `float` | `0.10` | Toleranz für "stabil" (±10 %) |
| `MAD_WINDOW_SIZE` | `int` | `5` | Fenstergröße für MAD-Ausreißererkennung |
| `MAD_THRESHOLD` | `float` | `3.0` | Modified-Z-Score-Cutoff |
| `MAD_MIN_POINTS` | `int` | `5` | Mindestdatenpunkte für MAD-Check |
| `SLOPE_REGRESSION_WINDOW_DAYS` | `int` | `14` | Fenster für lineare Regression |
| `SLOPE_ROLLING_WINDOW_DAYS` | `int` | `30` | Fenster für Rolling-Differenz |
| `ACTIVITY_MIN_WORKOUTS_DEFAULT` | `int` | `1` | UI-Default: Mindest-Workouts pro Übung |
| `ACTIVITY_MAX_DAYS_SINCE_DEFAULT` | `int` | `3650` | UI-Default: Max. Tage seit letztem Training |
| `APP_TITLE` | `str` | `"Hevy Progress Dashboard"` | Anzeige-Titel |
| `PLOT_HEIGHT_PX` | `int` | `560` | Diagramm-Höhe in Pixeln |
| `EXERCISE_COLOR_PALETTE` | `tuple[str, ...]` | 20 Hex-Farben | Farben für Übungslinien |

#### Funktionen

```python
setup_logging() -> None
```
Initialisiert den Root-Logger mit einheitlichem Format. Stellt `urllib3` und `werkzeug` auf `WARNING`, um Log-Rauschen zu reduzieren.

```python
validate_config() -> None  # raises RuntimeError
```
Prüft, ob `HEVY_API_KEY` gesetzt ist. Wird von `sync_from_api()` vor jedem API-Aufruf aufgerufen.

---

### 4.2 `src/hevy_api.py`

HTTP-Client für die Hevy Public API v1. Kapselt Auth, Pagination, Retries und Fehlerbehandlung vollständig.

#### `HevyApiError`

Sammel-Exception für alle API-Fehler. Wird von Aufrufern gefangen und in Nutzermeldungen umgewandelt.

#### `HevyClient`

```python
HevyClient(api_key: str | None, base_url: str)
```

Initialisiert eine `requests.Session` mit gesetztem `api-key`-Header und `User-Agent`.

**Methoden:**

```python
_request(path: str, params: dict | None) -> dict
```
Einzelner GET-Request mit Retry-Logik:
- Netzwerkfehler, 429, 5xx → Retry mit exponentiellem Backoff
- 429 → `Retry-After`-Header wird respektiert
- 401, 403, 404 → sofortige `HevyApiError` (kein Retry sinnvoll)

```python
get_workout_count() -> int | None
```
Ruft `/v1/workouts/count` ab. Gibt `None` zurück statt zu werfen — wird nur zur Konsistenzprüfung nach dem Sync verwendet.

```python
iter_workouts(stop_at_workout_ids: set[str] | None, page_size: int) -> Iterator[dict]
```
Paginiert über alle Workouts (neueste zuerst). Für inkrementellen Sync: bricht ab, sobald eine bekannte Workout-ID auftaucht. Zwischen Seiten wartet der Client `API_INTER_REQUEST_DELAY_SECONDS`.

---

### 4.3 `src/database.py`

SQLite-Persistenzschicht. Alle SQL-Operationen sind idempotent — derselbe Sync kann mehrfach laufen ohne Duplikate zu erzeugen.

#### Schema (3 normalisierte Tabellen)

```
workouts(id PK, title, description, start_time, end_time, created_at, updated_at, routine_id)
    ↳ exercises(workout_id FK, exercise_index, title, exercise_template_id, notes, superset_id)
        ↳ sets(workout_id, exercise_index, set_index, type, weight_kg, reps,
               distance_meters, duration_seconds, rpe, custom_metric)
```

Foreign Keys sind aktiviert (`PRAGMA foreign_keys = ON`). `ON DELETE CASCADE` sorgt dafür, dass beim Löschen/Ersetzen eines Workouts alle Exercises und Sets mitgelöscht werden.

#### `Database`-Klasse

```python
Database(path: Path = DB_PATH)
```
Erstellt das Verzeichnis und initialisiert das Schema bei Bedarf.

**Methoden:**

```python
get_known_workout_ids() -> set[str]
```
Liefert alle gespeicherten Workout-IDs. Wird für inkrementellen Sync verwendet.

```python
get_workout_count() -> int
```
Zählt gespeicherte Workouts. Wird für Konsistenzcheck nach dem Sync verwendet.

```python
load_sets_dataframe() -> pd.DataFrame
```
Gibt einen JOIN über alle drei Tabellen als pandas-DataFrame zurück. Konvertiert `start_time` automatisch von timezone-aware (UTC) zu tz-naiv — notwendig, weil Hevy UTC-Timestamps mit `+00:00`-Suffix liefert, der Dash-DatePicker aber tz-naive Timestamps zurückgibt.

Spalten: `workout_id, start_time (datetime64), workout_title, exercise_title, exercise_template_id, set_index, set_type, weight_kg, reps, rpe`

```python
upsert_workouts(workouts: Iterable[dict]) -> int
```
Schreibt Workouts per `ON CONFLICT … DO UPDATE`. Bei einem bestehenden Workout werden Exercises und Sets zuerst gelöscht (CASCADE) und neu geschrieben, damit sich Set-Anzahlen ändern können ohne Karteileichen zu erzeugen. Alle Workouts eines Aufrufs werden in einer einzigen Transaktion geschrieben.

---

### 4.4 `src/analytics.py`

Reine Transformationsfunktionen auf pandas-DataFrames. Kein I/O, kein globaler State.

#### `compute_epley_1rm(weight_kg, reps) -> pd.Series`

Berechnet den geschätzten One-Rep-Max nach der Epley-Formel:

```
1RM = Gewicht × (1 + Wiederholungen / 30)
```

#### `filter_strength_sets(sets_df) -> pd.DataFrame`

Schließt aus:
- Sets ohne `weight_kg` oder `reps` (Cardio, Plank etc.)
- Sets mit Gewicht ≤ 0 oder Reps ≤ 0
- Sets mit `reps > EPLEY_MAX_REPS` (standardmäßig 12)

#### `daily_best_1rm(sets_df) -> pd.DataFrame`

Berechnet pro (Tag, Übung) das maximale 1RM über alle Sets des Tages. Normiert Timestamps auf Mitternacht. Gibt DataFrame mit Spalten `date, exercise_title, one_rm` zurück.

#### `build_progress_dataframe(sets_df, fill_mode, accepted_step_changes, remove_detected_outliers, extend_after_last) -> pd.DataFrame`

**Zentralste Funktion.** Erstellt das Plot-Ready-DataFrame mit lückenloser Tagesachse.

Pipeline pro Übung:
1. `daily_best_1rm()` → Tagesbestes 1RM (Original)
2. `detect_outliers_mad()` → Ausreißer-Flags auf dem Original
3. Optional: `remove_outliers()` → Bereinigte Variante ohne Ausreißer
4. Optional: `apply_step_change_correction()` → Stufenkorrektur in der bereinigten Variante
5. Reindexierung auf globalen Datumsbereich (min..max aller Workouts)
6. Lückenfüllung (ffill oder linear)
7. Fortschritt in % (relativ zum ersten gemessenen Wert der Übung)
8. Optional: Trailing-NaN nach letztem Training (wenn `extend_after_last=False`)

Ausgabe-Spalten: `date, exercise_title, one_rm, progress_pct, is_workout_day, is_outlier, one_rm_clean, progress_pct_clean`

#### `WorkoutStats` (Dataclass)

```python
@dataclass(frozen=True, slots=True)
class WorkoutStats:
    total_workouts: int
    workouts_in_range: int
    total_volume_kg: float
    workouts_per_week: float
    current_streak_days: int
    personal_records: dict[str, float]  # Übung → bestes 1RM (gesamte Historie)
```

#### `compute_stats(sets_df, range_start, range_end) -> WorkoutStats`

Berechnet alle Panel-Kennzahlen. Wichtig: `personal_records` werden über die **gesamte** Historie berechnet, nicht auf den Zeitraum beschränkt.

**Volumen** = Σ(Gewicht × Reps) für alle Kraft-Sets im Zeitraum.

**Streak:** Aufeinanderfolgende Trainingstage, die heute oder gestern enden. Wer heute noch nicht trainiert hat, aber gestern, ist trotzdem auf Streak.

#### `compute_slopes(progress_df, method, window_days, use_clean) -> pd.DataFrame`

Berechnet die Veränderungsrate des Fortschritts pro Übung. Zwei Methoden:

- `"regression"`: Lineare Regression über gleitendes Fenster (Standard: 14 Tage)
- `"rolling"`: Differenz-Methode über gleitendes Fenster (Standard: 30 Tage)

Ausgabe: `date, exercise_title, slope_pp_per_week` (Prozentpunkte pro Woche).

#### `slope_summary_per_exercise(slopes_df, date_range) -> pd.DataFrame`

Mittelt die Slopes pro Übung auf einen Wert. Wird für das Balken-Ranking verwendet.

#### `filter_active_exercises(sets_df, min_workouts, max_inactive_days) -> set[str]`

Filtert Übungen nach Aktivität. Eine Übung gilt als aktiv, wenn:
- Sie mindestens `min_workouts` Trainingstage hat, **und**
- Das letzte Training nicht länger als `max_inactive_days` zurückliegt.

---

### 4.5 `src/cleaning.py`

Bereinigungsalgorithmen für 1RM-Verläufe. Arbeitet auf dem Output von `analytics.daily_best_1rm()`.

#### `StepChange` (Dataclass)

```python
@dataclass(frozen=True, slots=True)
class StepChange:
    exercise_title: str
    date: pd.Timestamp       # Datum des ersten Workouts NACH dem Sprung
    prev_level: float        # Median der letzten Workouts VOR dem Sprung
    new_level: float         # Median der ersten Workouts NACH dem Sprung
    relative_change: float   # (new - prev) / prev; negativ = Abfall
```

#### `detect_step_changes(best_per_day, rel_threshold, stability_window, stability_tolerance) -> list[StepChange]`

Erkennt abrupte Niveau-Verschiebungen (Studio-/Maschinenwechsel). Detaillierter Algorithmus: [Abschnitt 6.4](#64-stufensprung-erkennung).

#### `apply_step_change_correction(best_per_day, step_changes) -> pd.DataFrame`

Korrigiert historische 1RM-Werte, um Niveau-Sprünge zu neutralisieren. Detaillierter Algorithmus: [Abschnitt 6.5](#65-stufensprung-korrektur).

#### `detect_outliers_mad(best_per_day, window, threshold, min_points) -> pd.DataFrame`

Markiert statistische Ausreißer in der `is_outlier`-Spalte. Detaillierter Algorithmus: [Abschnitt 6.3](#63-ausreißererkennung-mad).

#### `remove_outliers(best_per_day_with_flags) -> pd.DataFrame`

Entfernt Zeilen, die `is_outlier == True` haben.

---

### 4.6 `src/visualizations.py`

Erstellt Plotly-Figures aus den Analytics-DataFrames. Kein State, kein I/O.

#### `color_for_exercise(exercise_title, ordered_exercises) -> str`

Deterministisches Farb-Mapping: Wenn `ordered_exercises` übergeben wird, wird der sortierte Listen-Index modulo Palettengröße verwendet — kollisionsfrei für bis zu 20 Übungen. Ansonsten MD5-Hash-Fallback. Die Farbe einer Übung bleibt über alle Filter-Zustände und Dashboard-Sitzungen konsistent.

#### `build_progress_figure(progress_df, selected_exercises, date_range, clean_mode, detected_step_changes) -> go.Figure`

Erstellt das Fortschritts-Liniendiagramm. Drei Modi:

| `clean_mode` | Darstellung |
|---|---|
| `"original"` | Nur Originaldaten, volle Deckkraft |
| `"clean"` | Nur bereinigte Daten, durchgezogene Linie |
| `"both"` | Original transparent + bereinigt gestrichelt, gleiche Farbe |

Ausreißer werden als rote offene Kreise über den Originaldatenpunkten eingeblendet. Erkannte Stufensprünge erscheinen als gepunktete vertikale Linien mit Prozent-Annotation.

Y-Achse: Fortschritt in % (100 % = Startwert der Übung). Eine gepunktete Nulllinie bei 100 % markiert den Startpunkt.

#### `build_slopes_line_figure(slopes_df, selected_exercises, date_range, method_label) -> go.Figure`

Steigungsverlauf über die Zeit. Nulllinie bei 0 % pp/Woche als Stagnations-Referenz.

#### `build_slopes_bar_figure(summary_df, method_label) -> go.Figure`

Horizontales Balken-Ranking aller Übungen nach durchschnittlicher Steigung. Diagramm-Höhe wächst dynamisch mit der Anzahl Übungen (mind. `PLOT_HEIGHT_PX`, zusätzlich 35 px pro Übung).

#### `build_slopes_heatmap_figure(slopes_df, selected_exercises, date_range, method_label) -> go.Figure`

Heatmap Übung × Zeit mit divergierender Farbskala (rot = Rückgang, gelb = Stagnation, grün = Fortschritt). Symmetrisch um 0 skaliert. Übungen nach durchschnittlicher Steigung sortiert (beste oben).

---

### 4.7 `app.py`

Einstiegspunkt: Dash-App-Instanz, Layout und alle Callbacks.

#### `sync_from_api(full: bool) -> tuple[int, str]`

Synchronisiert Workouts aus der API in die DB.

- `full=False` (inkrementell): Übermittelt bekannte IDs an `iter_workouts()`. Stoppt beim ersten bekannten Workout — effizient, wenn nur wenige neue Workouts vorhanden sind.
- `full=True` (Voll-Sync): Ignoriert bekannte IDs, lädt alle Workouts neu.

**Chunk-Persistierung:** Alle 20 Workouts wird ein Commit gemacht. Ein Abbruch mitten im Sync verliert maximal 20 Workouts, nicht den gesamten Fortschritt. Beim Abbruch wird die Teillieferung gesichert und eine Meldung angezeigt — `Refresh` setzt den Sync fort.

**Konsistenzcheck:** Nach dem Sync wird `db.get_workout_count()` mit dem Hevy-API-Wert `/v1/workouts/count` verglichen. Eine Diskrepanz wird sichtbar gemeldet.

#### Layout

```
dbc.Container (fluid)
├── dcc.Store(id="data-refresh-trigger")   ← Trigger für alle Daten-Callbacks
├── dcc.Store(id="rejected-step-changes")  ← Nutzer-Override für Sprungkorrekturen
├── dcc.Store(id="clean-mode-store")       ← Aktueller Anzeigemodus
└── dbc.Row
    ├── dbc.Col(md=3) → _sidebar()
    └── dbc.Col(md=9) → _main_pane()
```

#### Callbacks

| Callback | Inputs | Outputs | Beschreibung |
|---|---|---|---|
| `on_refresh` | `refresh-btn`, `full-refresh-btn` | `sync-status`, `data-refresh-trigger` | Startet Sync, inkrementell oder voll |
| `on_preset_change` | `range-preset`, `data-refresh-trigger` | DatePicker (4 Felder) | Setzt Start-/Enddatum basierend auf Preset und verfügbaren Daten |
| `on_mode_select` | 3 DropdownMenu-Items | `clean-mode-store`, Badge | Schaltet Anzeigemodus um |
| `on_exercises_load` | Slider, `data-refresh-trigger` | Dropdown-Optionen | Befüllt Übungs-Dropdown nach Aktivitätsfiltern |
| `render_tab` | `main-tabs` | `tab-content` | Routet zwischen Fortschritts- und Ableitungs-Tab |
| `on_progress_update` | 11 Inputs | `progress-graph`, `stats-panel`, `step-change-list` | Hauptcallback: Chart + Stats + Sprung-Liste |
| `on_slope_update` | 13 Inputs | `slope-graphs` | Rendert Steigungsplots |
| `on_step_change_toggle` | Alle Checkboxen (Pattern-Matching) | `rejected-step-changes` | Pflegt die Reject-Liste |

**Pattern-Matching-Callbacks:** Die Stufensprung-Checkboxen werden dynamisch erzeugt (ihre Anzahl hängt von den Daten ab). Dash erlaubt mit `{"type": "step-change-checkbox", "key": dash.ALL}` ein Muster-Matching, das alle passenden Komponenten gleichzeitig als Input registriert.

---

## 5. Datenpipeline

### Vollständige Datenpipeline (Fortschritts-Tab)

```
1. Database.load_sets_dataframe()
   → workout_id, start_time, exercise_title, weight_kg, reps, …

2. analytics.filter_active_exercises(df, min_workouts, max_inactive_days)
   → set[str]  (aktive Übungen für Filter-Dropdown und Schnittmenge)

3. analytics.daily_best_1rm(df)
   → date, exercise_title, one_rm  (ein Wert pro Tag und Übung)

4. cleaning.detect_outliers_mad(best_per_day)
   → + is_outlier-Spalte

5. cleaning.remove_outliers(flagged)
   → Kopie ohne Ausreißer-Zeilen

6. cleaning.detect_step_changes(clean_best)
   → list[StepChange]  (erkannte Stufensprünge)

7. Nutzer akzeptiert / lehnt Sprünge ab (via Checkboxen in der UI)
   → accepted_step_changes = [sc for sc in detected if key not in rejected_set]

8. analytics.build_progress_dataframe(
       df,
       fill_mode=...,
       accepted_step_changes=...,
       remove_detected_outliers=...,
       extend_after_last=...
   )
   → date, exercise_title, one_rm, progress_pct, is_workout_day,
      is_outlier, one_rm_clean, progress_pct_clean

9. visualizations.build_progress_figure(
       progress_df,
       selected_exercises=...,
       date_range=...,
       clean_mode=...,
       detected_step_changes=...
   )
   → go.Figure
```

### Vollständige Datenpipeline (Ableitungs-Tab)

Schritte 1–8 wie oben, dann:

```
9. analytics.compute_slopes(progress_df, method=..., use_clean=...)
   → date, exercise_title, slope_pp_per_week

10a. (Linien-View)  visualizations.build_slopes_line_figure(slopes_df, ...)
10b. (Balken-View)  analytics.slope_summary_per_exercise(slopes_df, ...)
                    → visualizations.build_slopes_bar_figure(summary_df, ...)
10c. (Heatmap-View) visualizations.build_slopes_heatmap_figure(slopes_df, ...)
```

---

## 6. Algorithmen im Detail

### 6.1 Epley-1RM-Formel

```
1RM = Gewicht [kg] × (1 + Wiederholungen / 30)
```

**Reps-Cap bei 12:** Sets mit mehr als 12 Wiederholungen werden von `filter_strength_sets()` ausgeschlossen. Bei hohen Wiederholungszahlen überschätzt Epley den 1RM stark, da die lineare Approximation der Kraft-Ausdauer-Kurve ungenau wird.

**Tagesbestes:** Pro (Tag, Übung) wird das **Maximum** aller berechneten 1RM-Werte des Tages verwendet. Damit fließt immer das stärkste Set ein, egal ob Aufwärm- oder Top-Set.

**Fortschritt in %:** Der erste jemals gemessene 1RM-Wert einer Übung wird als 100 %-Referenz gesetzt. Alle späteren Werte werden relativ dazu dargestellt. Das macht Übungen unterschiedlicher Absolutstärke vergleichbar.

### 6.2 Lückenlose Tagesachse & Lückenfüllung

Die globale Tagesachse reicht vom frühesten bis zum spätesten Workout in der gesamten Datenbank — **nicht** pro Übung. Damit liegen alle Übungen auf derselben X-Achse.

Pro Übung wird die Zeitserie via `pd.Series.reindex(full_range)` auf diese Achse ausgedehnt. NaN-Lücken entstehen an Tagen ohne Training dieser Übung.

**Forward-fill (`ffill`):** Der letzte bekannte Wert wird bis zum nächsten Training gehalten. Erzeugt Stufen-Treppenmuster — konservativ, da kein Fortschritt erfunden wird.

**Lineare Interpolation (`linear`):** `pandas.Series.interpolate(method="linear")` füllt Lücken durch lineare Geraden zwischen bekannten Punkten. Visuell glatter, impliziert aber stetigen Fortschritt zwischen den Trainingstagen.

**Trailing-Ende (`extend_after_last`):** Standardmäßig (`extend_after_last=False`) endet die Linie einer Übung am letzten echten Trainingstag. Tage danach werden auf NaN gesetzt. Damit sieht man sofort, welche Übungen schon länger nicht mehr trainiert wurden. Aktiviert man die Option, wird die Linie auf dem letzten Wert bis zum Ende des globalen Datumsbereichs gehalten.

### 6.3 Ausreißererkennung (MAD)

Verwendet den **Modified Z-Score** nach Iglewicz & Hoaglin (1993) in einem gleitenden Fenster:

```
Modified Z-Score = 0.6745 × (x − Median) / MAD
```

wobei `MAD = Median(|x_i − Median|)` im Fenster.

Der Faktor 0.6745 ist der Kehrwert des 75. Perzentils der Normalverteilung — er normiert den Modified Z-Score so, dass er bei normalverteilten Daten dem klassischen Z-Score entspricht.

**Fenstergröße:** Standard 5 (ungerade für saubere Zentrierung). An den Rändern wird das Fenster verkürzt, damit auch die ersten und letzten Datenpunkte bewertet werden.

**Schwelle:** 3.0 (leicht schärfer als der Standard-Wert 3.5 — fängt mehr Tippfehler-Ausreißer ab, akzeptiert leichte Fehlklassifikationen).

**Mindestpunkte:** Bei weniger als 5 Datenpunkten pro Übung wird kein Ausreißer-Check durchgeführt — die Baseline wäre zu klein.

**Sonderfall MAD=0:** Alle Fenster-Werte identisch → kein Ausreißer, da kein sinnvoller Z-Score berechnet werden kann.

### 6.4 Stufensprung-Erkennung

Erkennt abrupte Niveau-Verschiebungen, die durch Maschinen- oder Studio-Wechsel entstehen. Läuft auf dem **ausreißerbereinigten** Tagesbest-DataFrame, damit einzelne Tippfehler-Ausreißer nicht als Sprünge fehlinterpretiert werden.

**Algorithmus pro Übung:**

```
Für jedes aufeinanderfolgende Workout-Paar (i, i+1):

  1. rel = (level[i+1] - level[i]) / level[i]

  2. |rel| < STEP_CHANGE_REL_THRESHOLD (10 %) → kein Kandidat, weiter

  3. Stabilitätsprüfung NACH dem Sprung:
     Median der nächsten stability_window (=1) Workouts.
     Wenn dieser Median mehr als stability_tolerance (10 %) vom neuen
     Niveau abweicht → Einzelausreißer, kein echter Sprung, weiter.

  4. Stabilitätsprüfung VOR dem Sprung:
     Median des letzten stability_window-Fensters vor dem Sprung.
     Wenn dieser Median mehr als stability_tolerance vom prev-Wert
     abweicht → prev war selbst ein Ausreißer (Rückkehr auf Normal),
     kein echter Sprung, weiter.

  5. → StepChange-Objekt erzeugen mit:
     - prev_level = Median des Vor-Fensters (statt Einzelwert)
     - new_level  = Median des Nach-Fensters
     - relative_change = (new_level - prev_level) / prev_level

  6. Sprungweise weitergehen (i = stability_window nach dem Sprung),
     damit direkt aufeinanderfolgende Sprünge nur einmal gemeldet werden.
```

**Warum Stabilitätsprüfung beidseitig?** Ein normaler Ausreißer → dann Rückkehr sieht aus wie: `100, 100, 150, 100, 100`. Das wäre ein falscher "Sprung" auf 150 + ein falscher "Sprung" zurück auf 100. Die beidseitige Stabilitätsprüfung erkennt, dass `prev=100` stabil ist, aber `new=150` nicht stabil ist (Nachfolger ist 100, nicht nahe an 150) → kein Sprung.

### 6.5 Stufensprung-Korrektur

**Strategie:** Das Verhältnis `new_level / prev_level` wird berechnet. Alle historischen 1RM-Werte **vor** dem Sprung-Datum werden mit diesem Faktor multipliziert. Damit wird die History auf das neue Niveau hochskaliert — der relative Fortschritt innerhalb der alten Phase bleibt erhalten, aber das absolute Niveau stimmt mit der neuen Phase überein.

**Mehrere Sprünge:** Bei mehreren Sprüngen pro Übung wird vom **neuesten zum ältesten** verarbeitet. Das stellt sicher, dass kumulierte Korrekturen korrekt angewendet werden.

**Beispiel:**

```
Original:  80, 85, 90 | Sprung | 120, 125, 130
prev_level = 90, new_level = 120, Faktor = 120/90 = 1.333
Korrigiert: 80×1.333, 85×1.333, 90×1.333 | 120, 125, 130
         = 106.7, 113.3, 120.0            | 120, 125, 130
```

Der Übergang ist jetzt nahtlos, der relative Fortschritt (ca. +12 % in der Vor-Phase, +8 % in der Nach-Phase) bleibt erhalten.

### 6.6 Steigungsberechnung (Slopes)

Berechnet für jeden Tag, wie schnell sich der Fortschritt einer Übung gerade verändert.

**Methode 1: Lineare Regression (`regression`)**

Für jeden Datenpunkt `i` wird eine lineare Regression über die letzten `window` Tage (Standard: 14) durchgeführt. Die Steigung dieser Regression (in Prozentpunkten pro Tag) × 7 ergibt die Steigung pro Woche.

NaN-Werte im Fenster werden herausgefiltert, bevor die Regression läuft — die Steigung wird also nur aus echten Datenpunkten berechnet.

Robuster als die Differenz-Methode bei paar Einzelausreißern.

**Methode 2: Rolling-Differenz (`rolling`)**

```
slope[i] = (value[i] - value[i - window]) / window
```

Einfacher, direkter. Glatter bei langen Fenstern (Standard: 30 Tage), aber empfindlicher gegenüber Einzelpunkten am Rand des Fensters.

**Einheit:** Prozentpunkte pro Woche (pp/Woche). Positiv = Fortschritt, negativ = Rückgang, nahe 0 = Stagnation.

---

## 7. Datenbankschema

```sql
CREATE TABLE workouts (
    id              TEXT PRIMARY KEY,     -- Hevy-UUID
    title           TEXT,
    description     TEXT,
    start_time      TEXT NOT NULL,        -- ISO 8601, UTC+0
    end_time        TEXT,
    created_at      TEXT,
    updated_at      TEXT,
    routine_id      TEXT                  -- Optional: verknüpfte Routine
);

CREATE TABLE exercises (
    workout_id              TEXT NOT NULL,
    exercise_index          INTEGER NOT NULL, -- Reihenfolge im Workout
    title                   TEXT NOT NULL,
    exercise_template_id    TEXT,             -- Hevy-interne Template-ID
    notes                   TEXT,
    superset_id             INTEGER,          -- Grouping für Supersätze
    PRIMARY KEY (workout_id, exercise_index),
    FOREIGN KEY (workout_id) REFERENCES workouts(id) ON DELETE CASCADE
);

CREATE TABLE sets (
    workout_id          TEXT NOT NULL,
    exercise_index      INTEGER NOT NULL,
    set_index           INTEGER NOT NULL,   -- Reihenfolge im Exercise
    type                TEXT,               -- "normal", "warmup", "failure", "dropset"
    weight_kg           REAL,
    reps                INTEGER,
    distance_meters     REAL,               -- Cardio
    duration_seconds    REAL,               -- Timed Exercises
    rpe                 REAL,               -- Rate of Perceived Exertion
    custom_metric       REAL,
    PRIMARY KEY (workout_id, exercise_index, set_index),
    FOREIGN KEY (workout_id, exercise_index)
        REFERENCES exercises(workout_id, exercise_index) ON DELETE CASCADE
);

-- Indizes für häufige Abfragen
CREATE INDEX idx_workouts_start_time ON workouts(start_time);
CREATE INDEX idx_exercises_title ON exercises(title);
CREATE INDEX idx_exercises_template ON exercises(exercise_template_id);
```

---

## 8. UI-Referenz

### Sidebar (linke Spalte)

| Element | ID | Funktion |
|---|---|---|
| Refresh-Button | `refresh-btn` | Inkrementeller Sync (nur neue Workouts) |
| Voll-Sync-Button | `full-refresh-btn` | Vollständiger Neu-Sync (ignoriert Cache) |
| Sync-Status | `sync-status` | Ergebnis-Meldung des letzten Syncs |
| Zeitraum-Presets | `range-preset` | 30 Tage / 3M / 6M / 1J / Alles |
| DatePicker | `date-range` | Manuelle Start-/End-Datumseingabe |
| Lückenfüllung | `fill-mode` | Forward-fill oder Linear |
| Linie weiterführen | `extend-after-last-switch` | Linie nach letztem Workout verlängern |
| Übungsfilter | `exercise-filter` | Multi-Select, leer = alle |
| Min. Workouts Slider | `min-workouts-slider` | Übungen mit weniger Training ausblenden (1–50) |
| Max. Inaktivität Slider | `max-inactive-slider` | Übungen ausblenden, die zu lange inaktiv sind |
| MAD-Ausreißer-Switch | `remove-outliers-switch` | Ausreißer aus bereinigter Variante entfernen |
| Stufensprung-Liste | `step-change-list` | Erkannte Sprünge, per Checkbox ein-/ausschaltbar |
| Stats-Panel | `stats-panel` | Kennzahlen für den gewählten Zeitraum |

### Hauptbereich (rechte Spalte)

| Element | Beschreibung |
|---|---|
| Anzeigemodus-Dropdown | Original / Bereinigt / Beide |
| Tab: Fortschritt | Liniendiagramm 1RM-Fortschritt in % |
| Tab: Ableitung | Steigungsplots (Linien, Balken, Heatmap) |
| Ansichten-Checklist | Welche Slope-Views angezeigt werden |
| Methoden-Checklist | Regression 14T und/oder Rolling 30T |

### Stufensprung-Checkboxen

- **Häkchen gesetzt (Standard):** Sprung wird korrigiert — historische Daten werden auf das neue Niveau skaliert.
- **Häkchen entfernt:** Sprung wird ignoriert — Verlauf bleibt im Original für diese Übung/Datum-Kombination.

Der Nutzer-Override wird im `dcc.Store` `rejected-step-changes` als Liste von Keys (`"Übung||YYYY-MM-DD"`) gespeichert. Beim nächsten Callback-Durchlauf werden akzeptierte Sprünge ohne diesen Key zur Korrektur übergeben.

---

## 9. Konfigurationsparameter

Alle Parameter liegen in [config.py](config.py) und können dort ohne Code-Änderungen in der App angepasst werden.

### Bereinigungsparameter

**`STEP_CHANGE_REL_THRESHOLD = 0.10`**
Minimaler relativer Sprung, der als Kandidat erkannt wird. 10 % deckt typische Maschinen-Übersetzungsunterschiede zwischen Studios ab, ohne übliche Tages-Schwankungen (±5–8 %) fälschlich zu triggern.

Anpassen, wenn:
- Zu viele falsche Erkennungen → Wert erhöhen (z. B. 0.15–0.20)
- Echte Wechsel werden nicht erkannt → Wert senken

**`STEP_CHANGE_STABILITY_WINDOW = 1`**
Mindestanzahl Workouts nach dem Sprung zur Stabilitätsverifikation. 1 bedeutet: ein einziges Folge-Workout im neuen Niveau reicht. Einzelausreißer werden durch MAD separat abgefangen.

**`MAD_THRESHOLD = 3.0`**
Modified-Z-Score-Cutoff. Standard in der Literatur ist 3.5; 3.0 ist etwas schärfer und fängt mehr echte Tippfehler ab.

**`EPLEY_MAX_REPS = 12`**
Reps-Cap für 1RM-Berechnung. Sets mit mehr als 12 Reps werden ignoriert, da Epley jenseits dieses Wertes signifikant überschätzt.

### Performance-Parameter

**`API_PAGE_SIZE = 10`**
Konservative Seitengröße nahe am API-Default. Größere Werte reduzieren die Anzahl Requests, erhöhen aber das Risiko von Timeouts.

**`API_INTER_REQUEST_DELAY_SECONDS = 0.5`**
Pause zwischen API-Seiten-Requests zur Vermeidung von Rate-Limiting. Bei sehr kleinen Archiven kann dieser Wert auf 0.1–0.2 reduziert werden.

---

## 10. Fehlerbehandlung & Robustheit

### API-Fehler

| Fehler | Verhalten |
|---|---|
| 401 / 403 | Sofortige `HevyApiError`, keine Retries. Meldung im Sync-Status. |
| 404 | Sofortige `HevyApiError`. |
| 429 (Rate-Limit) | Retry nach `Retry-After`-Header oder Backoff-Default. |
| 5xx (Server-Fehler) | Bis zu 3 Retry-Versuche mit exponentiellem Backoff (2/4/8 s). |
| Netzwerk-Timeout | Bis zu 3 Retry-Versuche mit exponentiellem Backoff. |

### Sync-Abbruch mitten im Lauf

Wird ein Sync-Fehler nach mehreren Seiten ausgelöst, sind die bereits heruntergeladenen Daten (letzte Chunk-Grenze) in der DB gesichert. Die Fehlermeldung fordert den Nutzer auf, erneut Refresh zu klicken. Der inkrementelle Sync setzt genau dort an, wo er aufgehört hat.

### Leere Datenbank

Alle Visualisierungs- und Analyse-Funktionen prüfen auf leere DataFrames als ersten Schritt und geben sinnvolle Defaults zurück (leere DataFrames mit korrekten Spalten, Placeholder-Figures, leere Stats mit 0-Werten).

### Konsistenzcheck nach Sync

Nach jedem Sync wird `db.get_workout_count()` mit dem Wert von `/v1/workouts/count` verglichen. Wenn die DB weniger Workouts enthält als die API meldet, erscheint ein `⚠`-Hinweis mit der Empfehlung, Voll-Sync durchzuführen. Dies fängt Fälle ab, in denen der inkrementelle Sync durch Race Conditions oder API-Sortierungsschwankungen einzelne Workouts überspringen würde.

### Timezone-Handling

Hevy liefert `start_time` mit UTC-Offset (`+00:00`). Der Dash-DatePicker gibt tz-naive Timestamps zurück. `Database.load_sets_dataframe()` konvertiert alle Timestamps auf tz-naiv (UTC), damit Vergleiche ohne Exception funktionieren.

---

## 11. Bekannte Limitierungen & Designentscheidungen

### Set-Typen

**Entscheidung:** Alle Set-Typen (normal, warmup, failure, dropset) fließen in die 1RM-Berechnung ein.

**Begründung:** Aufwärm-Sets mit leichten Gewichten produzieren sowieso niedrigere 1RM-Werte als die Top-Sets. Da nur das **Maximum** pro Tag verwendet wird, werden Aufwärm-Sets automatisch herausgefiltert — ohne dass explizit nach Set-Typ gefiltert werden muss.

### Erstes 1RM als 100 %-Referenz

**Limitierung:** Wenn jemand eine Übung gerade erst begonnen hat und der erste Wert noch unrepräsentativ ist (z. B. exploratives Gewicht), wirkt der Folgefortschritt überproportional groß.

**Workaround:** Zeitraum-Filter auf den stabilen Fortschrittszeitraum beschränken.

### Cardio- und Körpergewichts-Übungen

Übungen ohne `weight_kg` und `reps` (Cardio, Plank, Wrist Roller) werden von `filter_strength_sets()` automatisch ausgeschlossen. Sie tauchen nicht im Fortschrittsgraphen auf.

**Problem:** Übungen wie "Wrist Roller", die zwar Gewicht+Reps loggen, aber kein sinnvolles 1RM haben, werden nicht automatisch erkannt. **Workaround:** Über den Übungs-Multi-Select ausblenden oder `min-workouts`/`max-inactive`-Slider anpassen.

### Epley vs. andere 1RM-Formeln

Die Epley-Formel ist eine von mehreren Näherungsformeln (Brzycki, Lombardi, Mayhew etc.). Sie wurden alle im 1–12-Reps-Bereich empirisch ermittelt und weichen leicht voneinander ab. Epley ist die bekannteste und weit verbreitetste — Wechsel zu einer anderen Formel wäre eine einzeilige Änderung in `compute_epley_1rm()`.

### Lokale Ausführung

Die App ist für lokale Ausführung konzipiert. Der Dash-Server läuft standardmäßig auf `127.0.0.1` (nur lokal erreichbar). Für Netzwerk-Zugriff `HOST=0.0.0.0` setzen — dann aber sicherstellen, dass keine sensiblen Daten exponiert werden.

---

## 12. Debugging & Verifizierung

### API-Verbindung testen

```bash
python -c "
from src.hevy_api import HevyClient
c = HevyClient()
print(next(c.iter_workouts()))
"
```
Gibt das neueste Workout als Dict aus. `HevyApiError` mit Code 401/403 = Key ungültig.

### Workout-Count prüfen

```bash
python -c "
from src.hevy_api import HevyClient
from src.database import Database
c = HevyClient()
db = Database()
print('API:', c.get_workout_count())
print('DB: ', db.get_workout_count())
"
```

### Datenbankschema inspizieren

```bash
sqlite3 data/workouts.db ".schema"
sqlite3 data/workouts.db "SELECT COUNT(*) FROM workouts;"
sqlite3 data/workouts.db "SELECT COUNT(*) FROM sets;"
```

### 1RM-Berechnung verifizieren

Für einen bekannten Satz (z. B. 100 kg × 5 Reps):
```
Epley: 100 × (1 + 5/30) = 100 × 1.1667 = 116.7 kg
```
Im Dashboard: Hover über den entsprechenden Datenpunkt im Fortschritts-Tab → Tooltip zeigt `1RM: 116.7 kg`.

### Lückenlose Achse verifizieren

Wenn es eine Woche ohne Training gibt, muss im Chart ein horizontales (ffill) oder diagonal laufendes (linear) Segment an dieser Stelle sichtbar sein — keine Kompression der Zeitachse.

### Inkrementeller Sync verifizieren

Einen neuen Workout in Hevy loggen, dann Refresh klicken. Im Terminal-Log erscheint:
```
Lade Workout-Seite 1
Inkrementeller Sync: bekannte Workout-ID ... erreicht, stoppe.
```
Also stoppt der Sync nach der ersten Seite, sobald er auf einen bekannten Eintrag trifft.

### Ausreißer- und Stufensprung-Logs

Im Terminal erscheinen bei Ausreißern:
```
MAD-Ausreißererkennung: 3 Punkt(e) markiert.
```

Und bei Stufensprüngen:
```
Stufensprung erkannt: Bench Press am 2024-03-15 (+22%, 80.0 → 97.6 kg)
```

`LOG_LEVEL=DEBUG` aktiviert zusätzliche Details über Filterschritte und DB-Operationen.

### Bekannte Debugging-Schritte bei Problemen

| Problem | Mögliche Ursache | Lösung |
|---|---|---|
| Chart bleibt leer | DB leer / API-Key fehlt | Sync-Status prüfen, `.env` kontrollieren |
| Sync-Status zeigt Diskrepanz | Inkrementeller Sync hat Lücken | Voll-Sync durchführen |
| Übung fehlt im Dropdown | Aktivitätsfilter zu streng | Slider auf Minimum setzen |
| Linie endet vorzeitig | `extend_after_last=False` (Normal) | Option einschalten falls erwünscht |
| Zu viele Stufensprünge erkannt | Threshold zu niedrig | `STEP_CHANGE_REL_THRESHOLD` in config.py erhöhen |
| Echte Sprünge nicht erkannt | Threshold zu hoch | `STEP_CHANGE_REL_THRESHOLD` senken |
| 401-Fehler nach längerem Betrieb | API-Key abgelaufen | Neuen Key in Hevy-App generieren, `.env` aktualisieren |
