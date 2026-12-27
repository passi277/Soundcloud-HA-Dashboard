# Track Radar

Private Integration für Home Assistant. Sie wertet die eigenen Tracks auf
SoundCloud aus. Sie ist kein offizielles Produkt von SoundCloud, greift nur lesend
zu und sendet nichts an andere Dienste.

**Stand: Phase 1** (eigene Zahlen). Unterstützer und Szene-Radar folgen.

## Voraussetzungen

- Home Assistant 2026.10 oder neuer
- Artist Pro und eine App unter <https://soundcloud.com/you/apps>. Der Name der
  App darf „SoundCloud“ laut Nutzungsbedingungen nicht enthalten.

## Installation

1. Den Ordner `custom_components/track_radar` nach
   `/config/custom_components/track_radar` kopieren.
2. Home Assistant neu starten.
3. **Einstellungen → Geräte & Dienste → Integration hinzufügen → Track Radar**
4. Client-ID, Client-Secret und Profil-URL eintragen.

HACS unterstützt laut eigener Doku nur öffentliche Repositories.

## Sensoren

| Gerät | Sensor | Standard |
|---|---|---|
| Profil | Follower, Tracks, Plays gesamt | aktiv |
| je Track | Plays, Like-Quote (Likes pro 100 Plays) | aktiv |
| je Track | Likes, Reposts, Kommentare, Downloads | deaktiviert |

- Verborgene oder fehlende Zähler sind „unbekannt“, nicht 0. Fehlt ein Zähler, ist
  auch „Plays gesamt“ unbekannt, damit die Summe nicht springt.
- „Tracks“ und „Plays gesamt“ zählen nur ausgewertete Tracks. Das Attribut
  „Ignorierte Uploads“ zeigt, wie viele Uploads herausgefiltert wurden.
- Alle Zahlen landen in der Langzeitstatistik. Einen Verlauf aus der Zeit vor der
  Einrichtung liefert SoundCloud nicht.
- Neue Uploads erscheinen beim nächsten Abruf. Ein Track wird erst entfernt, wenn
  er zweimal in der vollständigen Liste fehlt und auch einzeln nicht mehr
  erreichbar ist.

## Einstellungen

| Einstellung | Standard |
|---|---|
| Abrufintervall | 6 Stunden |
| Maximale Tracklänge | 15 Minuten, längere Uploads gelten als DJ-Set |
| Ignorierte Wörter im Titel | `set`, `sets`, `djset`, `liveset` |

Es zählen nur ganze Wörter: `set` trifft „DJ-Set“, aber nicht „Reset“.

## Entfernen

Integration unter **Geräte & Dienste** löschen. Zugangsdaten und Token werden dabei
gelöscht. Aufgezeichnete Statistiken bleiben in Home Assistant und lassen sich unter
**Entwicklerwerkzeuge → Statistik** entfernen.

## Entwicklung

```bash
pip install -r requirements_test.txt
ruff check . && ruff format --check .
pytest
```

Tests nutzen nur erfundene Daten. Echte Namen, Titel, Adressen und Zugangsdaten
gehören nicht in dieses Repository.

Siehe auch die [Datenschutzerklärung](DATENSCHUTZ.md).
