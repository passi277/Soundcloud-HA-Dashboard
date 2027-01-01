# Datenschutzerklärung (Entwurf)

Entwurf für die private Nutzung, keine Rechtsberatung. Stand: Version 0.17.1.

**Verantwortlich** ist die Person, die diese Integration in ihrem Home Assistant
betreibt.

**Zweck:** Auswertung der eigenen, öffentlich sichtbaren Tracks und ihrer öffentlich
sichtbaren Unterstützer, dazu eine zusammengefasste Auswertung öffentlicher Tracks eines
Genres.

**Verarbeitete Daten**

| Daten | Speicherort | Dauer |
|---|---|---|
| Client-ID, Client-Secret, Token | lokal in Home Assistant | bis zum Entfernen der Integration |
| Eigenes Profil: Name, Kennung, Adresse, Followerzahl | lokal in Home Assistant | Geräteeintrag bis zum Entfernen, Verlauf nach Einstellung von Home Assistant |
| Eigene Tracks: Titel, Kennung, Adresse, Zähler | lokal in Home Assistant | wie oben |
| Ereignisse zu den eigenen Zahlen (neue Zahlen, Release-Vergleich, Wochenrückblick) mit Titeln eigener Uploads | lokal in Home Assistant. Mit der Push-Automation auch auf dem Handy, zugestellt über den Push-Dienst von Google oder Apple. Keine Daten anderer Personen | Verlauf nach Einstellung von Home Assistant |
| Stand der eigenen Uploads beim letzten Wochenrückblick und die neuen Plays der Woche davor | lokal in Home Assistant | bis zum nächsten Rückblick |
| Letzter Abruf des eigenen Profils und der eigenen Uploads, damit ein Neustart nichts neu laden muss | lokal in Home Assistant | bis zum nächsten Abruf |
| Accounts, die eigene Tracks liken oder reposten: Name, Kennung, Adresse, Followerzahl | nur im Arbeitsspeicher | bis zum nächsten Abruf oder Neustart |
| Accounts, die dem eigenen Profil folgen: Name, Kennung, Adresse, Followerzahl | nur im Arbeitsspeicher | wie oben |
| Stadt und Land aus den Profilen von Followern und Unterstützern, angezeigt nur als Summe ab 3 Personen | nur im Arbeitsspeicher | wie oben |
| Gefundene Playlists: Titel, Kennung, Adresse, Zähler, Kennung des Accounts, dazu kurz deren Tracks | nur im Arbeitsspeicher | bis zum nächsten Suchlauf oder Neustart |
| Accounts, die Tracks annehmen: Name, Kennung, Adresse, Followerzahl. Profiltext und Links werden nur beim Suchen nach Hinweisen gelesen und nicht aufgehoben | nur im Arbeitsspeicher | bis zum nächsten Suchlauf oder Neustart |
| Sets anderer Accounts: Beschreibung und Kommentartext, nur um eigene Tracks darin zu finden. Wer kommentiert hat, wird nicht ausgewertet | nur im Arbeitsspeicher | während der Prüfung |
| Geprüfte und vorgemerkte Sets sowie Accounts, deren Sets geprüft wurden: Kennung, Anzahl der Kommentare und Datum | lokal in Home Assistant | 90 Tage |
| Sets, in denen eigene Tracks vorkommen: Kennung des Sets und des eigenen Tracks, Stelle und Art des Fundes | lokal in Home Assistant | bis das Set bei SoundCloud verschwindet oder die Integration entfernt wird |
| Titel, Adresse, Zähler und Account dieser Sets | nur im Arbeitsspeicher | bis zum nächsten Abruf oder Neustart |
| YouTube (nur mit eigenem Schlüssel): Titel, Beschreibung, Kanalname und Aufrufe von Videos sowie Kommentartext, nur um eigene Tracks darin zu finden. Wer kommentiert hat, wird nicht ausgewertet | nur im Arbeitsspeicher | während der Prüfung, bei Treffern Titel, Kanalname und Aufrufe bis zum nächsten Abruf oder Neustart |
| YouTube: Kennung von Treffern (Video, Kommentar), eigener Track und Stelle | lokal in Home Assistant | solange YouTube sie bestätigt, sonst höchstens 29 Tage |
| YouTube: Kennungen geprüfter Videos, Kanäle und Fragen in Kommentaren, Anzahl der Antworten, Suchwörter, Datum, Zeitpunkte der Anfragen | lokal in Home Assistant | höchstens 29 Tage |
| Eigene Einsendungen, vom Betreiber eingetragen: eigener Track, Kennung des Accounts oder der Playlist, Datum, ob bezahlt, Ergebnis der Prüfung | lokal in Home Assistant | 1 Jahr oder bis zum Löschen des Eintrags |
| Namen und Adressen dazu | nur im Arbeitsspeicher | bis zum nächsten Neustart |
| Kommentare unter eigenen Uploads: ob nach einem Track gefragt wird, Zeitpunkt und Stelle, ohne den Text aufzuheben | nur im Arbeitsspeicher | bis zum nächsten Abruf oder Neustart |
| Erledigte Punkte aus „Zu tun“: gekürzter Prüfwert (SHA-256) und Datum | lokal in Home Assistant | 180 Tage |
| Welche Treffer schon gemeldet wurden: Kennung des Sets oder Videos und des eigenen Tracks | lokal in Home Assistant | solange der Treffer besteht |
| Ereignis „Gespielt“: Anzahl und Titel eigener Tracks, ohne andere Personen | lokal in Home Assistant, mit der Push-Automation auch auf dem Handy | Verlauf nach Einstellung von Home Assistant, Titel werden nicht aufgezeichnet |
| Eigene Tracks: Tags, Tag-Änderungen und tägliche Plays | lokal in Home Assistant | 208 Tage, Änderungen 180 Tage |
| Kommentare unter eigenen Uploads: Kennung des Accounts und Position im Track, kein Text | nur im Arbeitsspeicher | bis zum nächsten Abruf oder Neustart |
| Für den Alarm: Prüfwert der Kennung (HMAC-SHA256) und Datum, nur für Accounts über der Schwelle | lokal in Home Assistant | 90 Tage nach dem letzten Auftauchen (einstellbar) |
| Für „Neu/Weg“: Kennungen der Accounts, die eigene Uploads liken, reposten oder kommentieren oder dem Profil folgen, dazu Kennung und Position der Kommentare, ohne Namen und Text | lokal in Home Assistant | solange der Eintrag bei SoundCloud besteht |
| Neue und entfernte Likes, Reposts, Kommentare und Follower: dieselben Kennungen mit Datum | lokal in Home Assistant | 90 Tage (einstellbar) |
| Namen dazu, einzeln abgerufen | nur im Arbeitsspeicher | bis zum nächsten Abruf oder Neustart |
| Eigene Sets: Kennung und tägliche Zähler | lokal in Home Assistant | 400 Tage |
| Eigene Sets: Titel, Kennung und Adresse als Gerät für die Genre-Schalter | lokal in Home Assistant | bis das Set gelöscht oder die Integration entfernt wird |
| Eigene Tracks und Sets: Kennung, gewählte Art (Edit oder Original) und gewählte Genres | lokal in Home Assistant | bis der Track verschwindet und eine neue Wahl folgt, spätestens beim Entfernen der Integration |
| Unterstützer-Ansicht: je Account, welche eigenen Uploads geliked, repostet oder an welcher Stelle kommentiert wurden, und die Punkte daraus | nur im Arbeitsspeicher, beim Öffnen der Seite berechnet | keine Speicherung |
| Kommentar-Hotspots der eigenen Sets: nur Position und Anzahl | lokal in Home Assistant | bis zum nächsten Abruf |
| Eigene Releases: Kennung, Startzeit und Zähler der ersten 30 Tage | lokal in Home Assistant | bis 30 Tage nachdem der Upload verschwunden ist |
| Szene-Radar: gefundene Tracks anderer Artists mit Titel, Tags, Zählern, Kennung und Followerzahl, ohne Namen | nur im Arbeitsspeicher | während des Suchlaufs |
| Szene-Radar: Auswertung aus Summen und Anteilen, ohne Artists und Tracks. Tags nur, wenn mindestens 8 Artists sie nutzen, bearbeitete Songs und deren Artists nur, wenn mindestens 3 Artists einen Edit davon haben | lokal in Home Assistant | bis zum nächsten Suchlauf |

Schlägt ein Abruf fehl, bleibt die letzte Liste im Arbeitsspeicher, bis er wieder
gelingt. Der Schlüssel für die Prüfwerte liegt in derselben Datei. Die Werte sind also
pseudonym, nicht anonym. Die Löschfrist läuft nur, solange die Integration aktiv ist.

Namen stehen in Attributen, die Home Assistant nicht aufzeichnet, und in der Antwort der
Aktion. Wer diese Antwort in eigenen Automationen oder Nachrichten verwendet, speichert
sie womöglich selbst.

Die Auswertungsseite schickt diese Daten nur an den Browser angemeldeter Administratoren,
mit der Einstellung „Seite für alle Benutzer“ auch an den aller anderen angemeldeten
Benutzer, und speichert dort nur die Wahl von hellem oder dunklem Design. Eingaben im Upload-Planer werden nicht gespeichert. Ein Export entsteht nur per Klick. Namen anderer Accounts
sind darin nur auf Wunsch enthalten, Titel gefundener Playlists immer. Für die
gespeicherte Datei, ihre Weitergabe und ihre Löschung ist verantwortlich, wer sie
exportiert.

**Weitergabe:** keine. Die Integration ruft nur die API von SoundCloud auf und, wenn ein
Schlüssel eingetragen ist, die YouTube API Services. Dorthin gehen der eigene Artistname,
die Titel der eigenen Tracks und die eingetragenen Kanäle als Suchwörter. Es gelten die
[Nutzungsbedingungen von YouTube](https://www.youtube.com/t/terms) und die
[Datenschutzerklärung von Google](https://policies.google.com/privacy).
Sicherungen von Home Assistant enthalten die gespeicherten Daten ebenfalls.

**Keine KI:** Die Integration übergibt keine Inhalte an KI-Dienste. Wer Home Assistant
selbst mit einem KI-Assistenten verbindet, sollte die Sensoren dort nicht freigeben.

**Löschung:** Beim Entfernen der Integration werden Zugangsdaten, Token,
gemerkte Accounts und Kennungen, der letzte Abruf der eigenen Uploads, die Zähler der Sets und Releases, der Stand für den Wochenrückblick, die gewählten Track-Arten und Genres, die Szene-Auswertung, der Tag-Verlauf, die geprüften Sets, die Einsendungen, die erledigten Punkte und die Daten der YouTube-Suche gelöscht.
Wer die API nicht mehr nutzt, löscht auch die aufgezeichneten Statistiken.
