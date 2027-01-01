# Track Radar

Private Integration für Home Assistant. Sie wertet die eigenen Tracks auf
SoundCloud aus. Sie ist kein offizielles Produkt von SoundCloud, greift nur lesend
zu und sendet nichts an andere Dienste.

**Stand: Phase 4** (eigene Zahlen, Unterstützer, Szene-Radar, Trends, Tag-Änderungen,
Follower und Orte, Playlists).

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

## Auswertungsseite

Nach der Einrichtung steht „Track Radar“ in der Seitenleiste von Home Assistant
(`/track-radar`): Überblick, Tracks, Sets, Tags, Szene und Reichweite mit allen Daten statt nur
den ersten 25 Zeilen der Sensoren.

- Nur Administratoren sehen den Eintrag und die Daten. Mit „Seite für alle Benutzer“ in
  den Einstellungen sehen ihn auch alle anderen Benutzer, können auf der Seite aber nichts
  ändern. Die Dateien der Seite enthalten selbst keine Daten.
- Der Verlauf kommt aus der Langzeitstatistik der Zähler. Deaktivierte Zähler haben keinen
  Verlauf.
- **Sets** sind alle Uploads, die wegen Länge oder Titel nicht als Track zählen. Sie
  haben in Home Assistant nur die Genre-Schalter und fließen nicht in Sensoren oder die
  Tag-Auswertung der Tracks ein. In den Ereignissen „Neue Zahlen“, „Release-Vergleich“ und
  „Wochenrückblick“ zählen sie mit.
  Ihren Verlauf (ein Wert pro Tag) speichert die Integration selbst.
- **Überblick** zählt Tracks und Sets zusammen. Der Umschalter darüber zeigt nur Tracks
  oder nur Sets. Der gemeinsame Verlauf beginnt, sobald es von beiden Werte gibt. Die
  Seiten Tracks und Sets zeigen oben ihre eigenen Summen.
- **Neu/Weg** (unter Reichweite und bei jedem Track und Set) zeigt neue Likes, Reposts,
  Kommentare und Follower, zurückgenommene und was unterm Strich bleibt. Verglichen wird
  einmal am Tag. Fehlt ein Eintrag, liest die Integration nur diese Liste nach 12 Stunden
  noch einmal; erst dann gilt er als entfernt. Lückenhafte Listen werden nicht verglichen,
  wer zurückkommt, zählt nicht als neu. Was vor der ersten Messung geschah, ist nicht
  erkennbar.
- **Releases im Vergleich** (unter Tracks und Sets) zeigt Plays, Likes und Reposts nach
  1, 7 und 30 Tagen neben dem Median deiner früheren Releases. Das geht nur für Uploads,
  die nach der Installation erscheinen, und bewertet wird erst ab drei früheren Releases.
  Das Alter zählt ab dem Moment, in dem ein Upload öffentlich auftaucht.
- **5 beste Tags** (unter Tags → Tipps und bei jedem Track und Set): Edits/Remixe und
  Originale werden getrennt ausgewertet, Sets nur mit anderen Sets verglichen. Was ein Track
  ist, liest die Integration aus dem Titel; du kannst es umstellen, das wird gemerkt.
- **Der Stil kommt aus dem Titel,** sonst aus den Tags: Ein Hard-Trance-Set bekommt keine
  Schranz- oder Techno-Tags. Sucht der Szene-Radar nicht nach diesem Stil, steht das dabei,
  denn die Daten dazu sind dünn.
- **Genres:** Zur Wahl stehen Schranz, Hard Techno, Industrial, Bochka, Hardtrance, Bounce,
  Techno und Hardgroove, auch mehrere zugleich. Ohne Wahl gilt, was Titel oder Tags sagen.
  Bei Tracks kommt die Art dazu: Original Mix oder Edit/Remix. Wählen kannst du auf der
  Seite oder am Gerät des Uploads unter „Konfiguration“; beides ist dasselbe, gilt sofort
  an beiden Stellen und bleibt gespeichert. Die Tag-Vorschläge kommen dann nur aus diesen Genres, und die
  gewählten Genres stehen als Tags vorn. An den Tags bei SoundCloud ändert das nichts.
- **Tags → Upload** schlägt die 5 besten Tags für einen geplanten Track vor: aus Titel, Art,
  BPM, Free Download und Klang. Eigene Ideen werden mitgeprüft, dazu kommt der beste
  Wochentag. Die Eingabe geht nur an dein Home Assistant und wird nicht gespeichert.
- **Treueste Unterstützer** (unter Reichweite) zählt, wer am meisten für deine Tracks tut,
  egal wie groß der Account ist: je Upload Repost 3 Punkte, Kommentar 2, Like 1. Wer nur kommentiert, erscheint nur, wenn sein Name aus einer anderen Liste
  bekannt ist.
- **Beides, nur Tracks oder nur Sets:** Der Umschalter unter Reichweite gilt für alle fünf
  Reiter. Eine Person aufklappen zeigt, was sie geliked, repostet oder kommentiert hat, mit
  den Stellen der Kommentare. Die Sensoren zählen weiterhin nur Tracks.
- **Hell und dunkel:** Die Seite folgt Home Assistant. Der Knopf mit Mond oder Sonne stellt
  sie um, das merkt sich der jeweilige Browser.
- Die Listen der Sets werden einmal am Tag gelesen, nach einem Neustart noch einmal, weil
  Namen nicht gespeichert werden. Ist zu wenig vom Tageslimit für Likes übrig, kommen erst
  Reposts und Kommentare und die Likes, sobald es wieder reicht. Die Seite nennt die Zeit
  und zeigt bis dahin „Likes laden noch“; die Punkte gelten als vorläufig.
- „Export“ speichert den aktuellen Stand als einzelne HTML-Datei, die ohne Home Assistant
  aufgeht. Namen von Unterstützern und Followern sind nur auf Wunsch dabei. Den Knopf gibt
  es nur in breiten Fenstern.
- Fällt die Seite aus, laufen Sensoren und Sammlung weiter. Umgekehrt zeigt sie „Wird
  gerade gesammelt“, solange ein Teil noch fehlt.

## Sensoren

| Gerät | Sensor | Standard |
|---|---|---|
| Profil | Follower, Tracks, Plays gesamt | aktiv |
| Profil | Bekannte Unterstützer, Neue Unterstützer, Superfans, Kommentar-Hotspots | aktiv |
| Profil | Szene-Tracks, Tag-Check, Nischen-Tags, Tag-Empfehlungen, Tag-Fehler | aktiv |
| Profil | Tag-Trends, Tag-Kombinationen, Tag-Änderungen, Bekannte Follower, Städte, Passende Playlists | aktiv |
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

Einmal täglich und nach einem Neustart liest die Integration Likes, Reposts und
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

**Neue Zahlen:** Die Ereignis-Entität „Neue Zahlen“ löst nach jedem Abruf aus, der etwas
verändert hat. Sie nennt die Unterschiede zum vorigen Abruf über alle Tracks und Sets
(Plays, Likes, Reposts, Kommentare, Downloads, Follower, Uploads) und den Upload mit den
meisten neuen Plays. Ein Minus ist möglich, zum Beispiel wenn ein Like verschwindet. Ein
Neustart allein löst nichts aus. Blueprint für die Push-Nachricht, nachts ohne Ton:
[`new_numbers.yaml`](blueprints/automation/track_radar/new_numbers.yaml)

**Release-Vergleich:** Diese Ereignis-Entität löst aus, wenn ein Upload 1, 7 oder 30 Tage
alt ist. Sie nennt die Zahlen und wie viel Prozent mehr oder weniger Plays es sind als beim
Median deiner früheren Tracks oder Sets im gleichen Alter. Verglichen wird nur mit Uploads,
deren erste Tage die Integration gemessen hat. Blueprint:
[`release_milestone.yaml`](blueprints/automation/track_radar/release_milestone.yaml)

**Wochenrückblick:** Diese Ereignis-Entität löst sonntags um 18 Uhr aus, oder sobald es danach
geht: Zuwachs seit dem letzten Rückblick, Upload mit den meisten neuen Plays und ein
Tag-Tipp. Tracks, deren Tags in den letzten 28 Tagen geändert wurden, bekommen keinen Tipp,
weil sie noch gemessen werden. Der erste Rückblick braucht mindestens 3 Tage Daten.
Blueprint: [`weekly_review.yaml`](blueprints/automation/track_radar/weekly_review.yaml)

**Neustarts**

Solange eine Suche noch nichts zu zeigen hat, steht auf der Seite, ob sie läuft und wie
weit sie ist, wann sie startet oder wann der nächste Versuch kommt. Änderungen am
YouTube-Schlüssel oder an den Kanälen starten nur die Suche bei YouTube neu.

Nach einem Neustart fragt die Integration nur ab, was sie nicht speichern soll: die
Listen mit Namen und die gefundenen Playlists.

- Zähler, Verlauf und Szene-Auswertung kommen aus dem Speicher und werden erst abgerufen,
  wenn sie ohnehin fällig sind.
- Startest du mehrmals hintereinander neu, werden Listen, Playlists und ein
  unterbrochener Suchlauf je höchstens einmal pro Stunde neu gestartet. So lange sind die
  Unterstützer-Sensoren „unbekannt“. Nach geänderten Einstellungen gilt das nicht.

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

Alle acht Genres werden immer auch **einzeln** ausgewertet, damit sich die Zahlen nicht vermischen. Der Umschalter unter Tags und Szene wählt das Genre. Die
Sensoren in Home Assistant zeigen weiter die Hauptauswertung mit dem eingestellten Tag.

- Jedes Genre hat sein eigenes Tempo, zum Beispiel Hard Techno 140 bis 170 und Techno 125
  bis 165 BPM. „Industrial“ und „Bounce“ nutzen auch andere Musikrichtungen, deshalb muss
  dort ein weiteres passendes Tag dabei sein, etwa Techno.
- Gibt es zu viele Uploads, liest die Integration je Woche nur einen Ausschnitt, diesen
  aber vollständig und jede Woche an anderen Tagen. Die Seite nennt den Anteil.
- Jedes fertige Genre wird sofort gespeichert. Nach einem Neustart oder Fehler geht es mit
  den fehlenden weiter, nicht von vorn.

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
- **Tag-Empfehlungen:** je eigenem Track die 5 besten Tags, passend zu Edit oder Original.
  Gibt es weniger sinnvolle, bleibt die Liste kürzer (`enough: false`). Tags, die nicht
  stimmen können, fallen weg: „Edit“ bei einem Original, fremde BPM-Zahlen, alte Jahre,
  „Free Download“ ohne Hinweis darauf. Nimm trotzdem nur Tags, die wirklich passen.
  „Edit“ oder „Remix“ allein fällt weg, wenn es schon in einem anderen Tag steckt. Hast du
  schon ein genaueres wie „Schranz Edit“, kommt auch kein „Bootleg“ oder „Rework“ dazu. Bei Edits bleiben bis zu 3 deiner Tags mit Artist oder Song
  erhalten, wenn sie vor der Klammer im Titel stehen.
- **Tag-Fehler:** zwei benachbarte Einzel-Tags, die zusammen ein häufigeres Tag ergeben,
  zum Beispiel „Hard“ und „Techno“. „Hard Techno“ und „Hardtechno“ sind verschiedene Tags.

| `reason` | Bedeutung |
|---|---|
| `genre` | ein Genre, das du gewählt hast |
| `title` | der Stil steht im Titel |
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

### Trends und Kombinationen

- **Tag-Trends:** vergleicht die Uploads der letzten 60 Tage mit den älteren im Zeitraum.
  Je Artist zählt der Anteil seiner Tracks mit dem Tag, damit ein längerer Zeitraum
  nichts verzerrt. Gemeldet wird nur, was mehr als 3 Standardfehler abweicht. `months`
  nennt je Kalendermonat Tracks, Artists, BPM und Anteil der Edits. Der erste und letzte
  Monat sind meist angeschnitten. Die letzten 14 Tage fehlen immer.
- **Edit-Radar** (`templates`): Songs, zu denen mindestens 3 Artists einen Edit
  hochgeladen haben, und auf der Seite auch die Artists der Originale. Dazu die Zahl der
  neuen Edits und wie sie laufen, bezogen auf Alter und Größe der Accounts. Ein Ergebnis
  gibt es erst ab 15 Edits von 8 Artists, sonst „zu wenig Daten“. Erkannt werden nur Titel
  der Form „Artist - Song (Name Edit)“.
- **Tag-Kombinationen:** Paare, die besser laufen als jedes der beiden Tags allein. Weil
  tausende Paare geprüft werden, gilt ein viel strengerer Bereich (99,9 %).

## Tag-Änderungen (vorher/nachher)

Die Integration merkt sich Tags und einmal täglich die Plays der eigenen Tracks. Ändert
sich ein Tag, vergleicht sie die Plays pro Tag vorher und nachher, je bis zu 28 Tage und
mindestens 7. `ratio` ist das Verhältnis, `others` der Median der eigenen Tracks ohne
Änderung im selben Zeitraum.

| `status` | Bedeutung |
|---|---|
| `waiting` | nach der Änderung sind noch keine 7 Tage gemessen |
| `no_baseline` | vor der Änderung gab es keine 7 Tage Messung |
| `above` / `below` | besser / schlechter als alle Vergleichstracks |
| `unclear` | im Rahmen der Vergleichstracks |
| `too_little_data` | unter 30 Plays oder weniger als 3 Vergleichstracks |

`ready_from` nennt das Datum, ab dem eine Änderung an jedem Track messbar ist. Ändere nicht
alle Tracks gleichzeitig, sonst fehlt der Vergleich. Auch ein klares Ergebnis kann Zufall
sein oder an einem Repost liegen.

## Follower und Orte

- **Bekannte Follower:** Follower ab der eingestellten Followerzahl. `tracks` zählt, wie
  viele eigene Tracks der Account geliked oder repostet hat.
- **Städte:** Orte der Follower und Unterstützer, jede Person einmal. Genannt werden nur
  Orte ab 3 Personen. `countries` enthält die Länder, `sample` wie viele überhaupt einen
  Ort angeben. Den Ort schreibt jeder selbst ins Profil, er kann also veraltet sein.
- Liefert die API nur eine Seite mit genau 200 Followern, fehlt vermutlich der Rest.
  `read` nennt die gelesene Zahl.

## Passende Playlists

Einmal pro Woche und nach einem Neustart sucht die Integration Playlists mit den
eingestellten Tags und den Genres als Suchwort, außer Techno und Bounce, weil das zu viel Fremdes fände. Die 60 beliebtesten werden gelesen. Übrig bleiben Playlists mit
mindestens 10 Tracks von 5 Artists, die in den letzten 180 Tagen geändert wurden und zu
mindestens 30 % aus Tracks der Szene bestehen (`fit`). Alben und eigene Playlists fehlen.
Die Seite zeigt je Playlist, welche deiner Tracks und Sets schon drin sind, und zusätzlich
gelesene Playlists, die sonst nicht passen, in denen du aber bist. Alle Playlists mit deinen
Tracks kann sie nicht finden, denn die API bietet diese Suche nicht an.
Eintragen kann die Integration nichts, dafür musst du die Betreiber selbst fragen.

## Einsenden

Direkt nach den Playlists sucht die Integration Accounts, die laut Profil Tracks annehmen
(Einsendungen, Demos, Promo, Premieren). Die Seite zeigt sie unter Reichweite → Einsenden.

- Gesucht wird nach jedem Genre und „Rave“ zusammen mit `submit`, `demo`, `promo` und
  `premiere`. Dazu kommen die Betreiber der passenden Playlists, bei ihnen zählen auch die
  Links im Profil.
- Von höchstens 30 Accounts werden bis zu zwei Playlists gelesen, sonst die Uploads. Es
  bleiben die, bei denen mindestens 30 % der Tracks zur Szene passen. Gibt es nichts zu
  lesen, muss das Profil ein passendes Genre nennen.
- „Verlangt evtl. Geld“ steht dort, wenn das Profil Preise nennt. Steht der Preis erst im
  Formular, fehlt der Hinweis. Bezahlte Reposts und Playlist-Plätze verstoßen gegen die
  Regeln von SoundCloud.
- Die Liste ist nicht vollständig. Sie liegt nur im Arbeitsspeicher. Einschicken und
  anschreiben kann die Integration nichts.

## Gespielt

Unter Reichweite → Gespielt stehen Sets anderer Accounts, in deren Beschreibung
(Tracklist) oder Kommentaren eigene Tracks vorkommen, mit der Stelle im Set, falls
bekannt.

- Eine Suche über alle Kommentare bietet die API nicht. Geprüft werden Sets von Accounts,
  die eigene Tracks liken, reposten oder kommentieren oder dem Profil folgen, eine Suche
  nach dem eigenen Namen und den Titeln sowie alle Sets, die der Szene-Radar findet.
- Beschreibungen kommen dabei ohne weitere Anfrage mit. Kommentare kosten je Set eine bis
  drei Anfragen, deshalb werden am Tag höchstens 60 Sets gelesen, zuerst die der
  Unterstützer, dann die mit den meisten Kommentaren. Dazu kommen am Tag höchstens 30
  Accounts und einmal in der Woche höchstens 15 Suchen.
- Der Artistname stammt aus den eigenen Titeln (`Artist - Titel` oder `(Artist Edit)`).
  „Sicher“ heißt, dass er in derselben Zeile nahe beim Titel steht. „Unsicher“ ist nur der
  Name, ein falsch geschriebener Name (einfache statt doppelte Buchstaben, c und k
  vertauscht), oder ein Edit desselben Songs im selben Stil, bei dem niemand genannt ist.
- Eine unbeantwortete Frage nach der Track-ID lässt sich nicht zuordnen. Sets ohne
  Tracklist und ohne passenden Kommentar bleiben unsichtbar.
- Gespeichert werden nur Kennungen, Datum und Fundstelle, keine Namen und Texte.

Neue Treffer meldet die Ereignis-Entität „Gespielt“ (`count`, `sure`, `titles`), jeden nur
einmal und ohne den Namen des Accounts. Treffer von vor dem Update werden nicht
nachgemeldet. Blueprint für die Push-Nachricht:
[`played.yaml`](blueprints/automation/track_radar/played.yaml).

### YouTube

Mit einem kostenlosen API-Schlüssel sucht Track Radar einmal am Tag auch auf YouTube.
Die Anleitung steht in [YOUTUBE.md](YOUTUBE.md).

- Bei den eingetragenen Kanälen (höchstens 50) werden die Kommentare zu allen Videos nach
  dem Artistnamen durchsucht und die Beschreibungen der letzten 500 Videos gelesen.
- Dort wird außerdem nach falschen Schreibweisen, nach den eigenen Edits (Song und Stil)
  und nach Fragen zur Track-ID gesucht. Zu solchen Fragen werden alle Antworten geladen,
  höchstens 200 Fragen je Durchlauf und nur, wenn neue Antworten da sind.
- Dazu kommen jeden Tag eine Suche nach neuen Sets je Genre und einmal in der Woche die
  Suche nach Name und Titeln. Kanäle mit passenden Sets werden gemerkt und ihre Kommentare
  ebenfalls durchsucht, höchstens 200 Kanäle am Tag.
- Kommentare unter anderen Kanälen lassen sich nicht durchsuchen, und YouTube liefert dort
  nur einen Teil der Antworten mit. Die Seite zeigt, wie viele Kommentare YouTube
  geliefert hat und wo sie abgeschaltet sind.
- Die Stelle im Set stammt aus dem Kommentar oder aus der Frage, auf die er antwortet.
- YouTube verlangt, gespeicherte Daten nach 30 Tagen zu löschen oder neu abzurufen. Track
  Radar fragt Treffer jeden Tag neu ab. Sie bleiben also, solange es Video und Kommentar
  gibt. Lassen sie sich 29 Tage lang nicht bestätigen, werden sie gelöscht.

## Meine Einsendungen

Bei „Einsenden“ und „Playlists“ merkt sich der Knopf „Eingeschickt“, welcher Track wann an
wen ging. Verschickt wird dabei nichts. Einmal am Tag, 90 Tage lang, sieht die Integration
nach, ob der Track in einer der 8 zuletzt geänderten Playlists des Accounts steht oder ob
der Account ihn repostet hat. Was am Tag des Einsendens schon da war, zählt nicht als Erfolg. Bei einem
älteren Datum lässt sich das nicht mehr unterscheiden.
Danach stehen dort die Plays pro Tag aus bis zu 14 Tagen davor und danach, zum Vergleich
die anderen Uploads. Zusammenhang, keine Ursache. Höchstens 100 Einträge, jeder ein Jahr.

## Zu tun

Im Überblick unter „Zu tun“ stehen:

- Fragen nach einem Track unter eigenen Uploads aus den letzten 180 Tagen. Beantwortet ist
  eine Frage, wenn an derselben Stelle später ein eigener Kommentar steht. Erkannt werden
  deutsche und englische Fragen.
- Accounts, die einen eigenen Track sicher gespielt haben
- Uploads mit falschen oder fehlenden Tags
- passende Playlists, in denen noch nichts von dir ist

Der Haken blendet einen Punkt für 180 Tage aus. Die Integration antwortet und schreibt
niemandem.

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
| Szene: Genre-Tags der Hauptauswertung (leer = Radar aus) | `Schranz` |
| Szene: BPM | 150 bis 170 |
| Szene: Zeitraum | 180 Tage |

Es zählen nur ganze Wörter: `set` trifft „DJ-Set“, aber nicht „Reset“.

## Entfernen

Integration unter **Geräte & Dienste** löschen. Zugangsdaten, Token,
gemerkte Accounts, die Szene-Auswertung und der Tag-Verlauf werden dabei gelöscht.
Aufgezeichnete Statistiken bleiben in Home Assistant und lassen sich unter
**Entwicklerwerkzeuge → Statistik** entfernen.

## Entwicklung

```bash
pip install -r requirements_test.txt
ruff check . && ruff format --check .
pytest
node tests/frontend/test.cjs  # Seite im Browser, braucht Playwright
```

Tests nutzen nur erfundene Daten. Echte Namen, Titel, Adressen und Zugangsdaten
gehören nicht in dieses Repository.

Siehe auch die [Datenschutzerklärung](DATENSCHUTZ.md).
