# Track Radar

Private Integration für Home Assistant. Sie wertet die eigenen Tracks auf
SoundCloud aus. Sie ist kein offizielles Produkt von SoundCloud, greift nur lesend
zu und sendet nichts an andere Dienste.

**Stand: Phase 2** (eigene Zahlen und Unterstützer). Das Szene-Radar folgt.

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
| Profil | Bekannte Unterstützer, Neue Unterstützer, Superfans, Kommentar-Hotspots | aktiv |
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

## Unterstützer

Einmal täglich und nach jedem Start liest die Integration Likes, Reposts und
Kommentare der ausgewerteten Tracks.

- **Bekannte Unterstützer:** Accounts ab der eingestellten Followerzahl.
- **Neue Unterstützer:** davon die, die in den letzten 7 Tagen dazugekommen sind.
- **Superfans:** Accounts, die mehrere Tracks geliked oder repostet haben. Like und
  Repost desselben Tracks zählen als ein Track.
- **Kommentar-Hotspots:** Abschnitte von höchstens 15 Sekunden, in denen mindestens
  3 verschiedene Personen kommentiert haben. Jede Person zählt pro Abschnitt einmal,
  eigene Kommentare und solche bei 0:00 zählen nicht.

Die Tabellen stehen im Attribut `rows` (höchstens 25 Zeilen) und werden nicht
aufgezeichnet. Die Aktion `track_radar.get_supporters` liefert mehr und lässt sich
nach Track und Followerzahl filtern.

**Alarm:** Die Ereignis-Entität „Neue bekannte Unterstützer“ löst höchstens einmal pro
Abruf aus und nennt nur Anzahl und Schwelle. Der erste Lauf bleibt still, ebenso der
Lauf nach einer Änderung der Einstellungen. Auch ein Account, der erst später über die
Schwelle wächst, zählt als neu. Blueprint für die Push-Nachricht:
[`new_supporter.yaml`](blueprints/automation/track_radar/new_supporter.yaml)

**Grenzen der API**

- Likes und Reposts haben kein Datum. „Neu“ heißt: beim letzten Abruf noch nicht da.
- Bei Reposts ist kein Blättern dokumentiert. Bei genau 200 Einträgen gilt die Liste
  deshalb als unvollständig. Das Attribut „Unvollständige Listen“ zählt solche Fälle.
- Ob das Lesen von Likes unter das Limit von 500 pro 24 Stunden fällt, ist nicht
  dokumentiert. Die Integration nimmt es an und stoppt bei 400.

## Einstellungen

| Einstellung | Standard |
|---|---|
| Abrufintervall der Zähler | 6 Stunden |
| Maximale Tracklänge | 15 Minuten, längere Uploads gelten als DJ-Set |
| Ignorierte Wörter im Titel | `set`, `sets`, `djset`, `liveset` |
| Bekannt ab so vielen Followern | 5.000 |
| Superfan ab so vielen Tracks | 2 |
| Ignorierte Accounts (Plattformen, Repost-Kanäle) | leer |
| Löschfrist für gemerkte Accounts | 90 Tage |

Es zählen nur ganze Wörter: `set` trifft „DJ-Set“, aber nicht „Reset“.

## Entfernen

Integration unter **Geräte & Dienste** löschen. Zugangsdaten, Token und
gemerkte Accounts werden dabei gelöscht. Aufgezeichnete Statistiken bleiben in Home Assistant und lassen sich unter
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
