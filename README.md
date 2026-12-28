# Track Radar

Private Integration für Home Assistant. Sie wertet die eigenen Tracks auf
SoundCloud aus. Sie ist kein offizielles Produkt von SoundCloud, greift nur lesend
zu und sendet nichts an andere Dienste.

**Stand: Phase 3** (eigene Zahlen, Unterstützer und Szene-Radar).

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
| Profil | Szene-Tracks, Tag-Check, Nischen-Tags, Tag-Empfehlungen, Tag-Fehler | aktiv |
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

## Szene-Radar

Einmal pro Woche sucht die Integration Tracks mit dem eingestellten Genre-Tag und wertet
sie aus. Die Aktion `track_radar.scan_scene` startet einen Suchlauf sofort,
`track_radar.get_scene_report` liefert die ganze Auswertung.

**Alle Ergebnisse sind Zusammenhänge, keine Ursachen.** Ein starkes Tag kann auch
bedeuten, dass gerade erfolgreiche Artists es benutzen. Bei vielen geprüften Tags sieht
außerdem etwa jedes zwanzigste nur durch Zufall auffällig aus.

- **Tag-Check:** Tags der Szene mit `ratio` (Leistung im Vergleich zum typischen
  Szene-Track, 1,2 = 20 % mehr Plays als erwartet), `low`/`high` (95-%-Bereich),
  `share` (Anteil der Artists), `good_share` (Anteil unter den Artists mit Tracks im
  besten Viertel) und `own_tracks` (eigene Tracks mit diesem Tag).
  Der Sensor zeigt 25 Tags: zuerst klare Ergebnisse, dann deine eigenen Tags, dann die
  häufigsten. Alle Tags liefert die Aktion `track_radar.get_scene_report`.
- **Nischen-Tags:** Tags, die sicher über dem Durchschnitt liegen und die
  höchstens 5 % der Artists benutzen. „Selten“ gilt innerhalb der Stichprobe.
- **Vergleichsgruppe** (`peers` an „Szene-Tracks“): Artists mit 300 bis 2.000 Followern
  und mindestens 2 Tracks. Das beste Viertel wird mit dem Rest verglichen: Anzahl Tags,
  Länge, Free Download, Tags. Dazu die Leistung je Wochentag (0 = Montag).
- **Tag-Empfehlungen:** je eigenem Track bis zu 12 Tags. Gibt es weniger als 8 sinnvolle,
  bleibt die Liste kürzer (`enough: false`). Nimm nur Tags, die wirklich passen.
- **Tag-Fehler:** zwei benachbarte Einzel-Tags, die zusammen ein häufigeres Tag ergeben,
  zum Beispiel „Hard“ und „Techno“. „Hard Techno“ und „Hardtechno“ sind verschiedene Tags.

| `reason` | Bedeutung |
|---|---|
| `joined` | ersetzt zwei versehentlich getrennte Tags |
| `keep` / `keep_unproven` | vorhanden und in Ordnung / vorhanden, zu wenig Daten |
| `above` | neu, läuft sicher über dem Durchschnitt |
| `popular` | neu, bei gut laufenden Tracks häufiger als sonst |
| `fits` | neu, kommt oft zusammen mit den vorhandenen Tags vor |
| `below` | nur in `review`: läuft unter dem Durchschnitt |

**So wird gerechnet**

1. Eine Regression schätzt aus Followern und Alter, wie viele Plays ein Track üblicherweise
   hat. Verglichen wird das Verhältnis der echten Plays dazu.
2. Je Tag zählt jeder Artist einmal, mit dem Median seiner Tracks. So kann keiner
   dominieren. Der Bereich ist das Konfidenzintervall des Medians.
3. Ein Tag braucht mindestens 15 Tracks von 8 Artists, sonst gilt es als „zu wenig
   Daten“ und wird nicht genannt. Unter 50 Tracks gibt es gar keine Auswertung.
4. Nicht dabei: Tracks unter 14 Tagen, DJ-Sets, eigene Tracks, verborgene Zahlen und
   Tracks mit anderem Tempo. Die Stichprobe (`sample`) nennt zu jedem Grund die Anzahl.
5. Tracks ohne BPM-Angabe zählen mit. Ihre Anzahl und Leistung stehen getrennt in
   `without_bpm` und `bpm_missing`. Bei der Angabe zählt auch das halbe Tempo.

**Abdeckung:** Gesucht wird in Wochenfenstern, volle Fenster werden geteilt. `coverage`
sagt, wie viel des Zeitraums bis zum Ende gelesen wurde. Ob die Suche selbst Tracks
auslässt, zeigt die API nicht. Follower gelten zum Zeitpunkt des Suchlaufs, nicht zum
Zeitpunkt des Uploads.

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
| Szene: Genre-Tags (leer = Radar aus) | `Schranz` |
| Szene: BPM | 150 bis 170 |
| Szene: Zeitraum | 180 Tage |

Es zählen nur ganze Wörter: `set` trifft „DJ-Set“, aber nicht „Reset“.

## Entfernen

Integration unter **Geräte & Dienste** löschen. Zugangsdaten, Token,
gemerkte Accounts und die Szene-Auswertung werden dabei gelöscht. Aufgezeichnete Statistiken bleiben in Home Assistant und lassen sich unter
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
