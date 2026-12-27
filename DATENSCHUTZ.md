# Datenschutzerklärung (Entwurf)

Entwurf für die private Nutzung, keine Rechtsberatung. Stand: Phase 1.

**Verantwortlich** ist die Person, die diese Integration in ihrem Home Assistant
betreibt.

**Zweck:** Auswertung der eigenen, öffentlich sichtbaren Tracks.

**Verarbeitete Daten**

| Daten | Speicherort | Dauer |
|---|---|---|
| Client-ID, Client-Secret, Token | lokal in Home Assistant | bis zum Entfernen der Integration |
| Eigenes Profil: Name, Kennung, Adresse, Followerzahl | lokal in Home Assistant | Geräteeintrag bis zum Entfernen, Verlauf nach Einstellung von Home Assistant |
| Eigene Tracks: Titel, Kennung, Adresse, Zähler | lokal in Home Assistant | wie oben |

Daten anderer Personen werden in Phase 1 nicht abgerufen. Vor Phase 2 wird dieser
Text ergänzt.

**Weitergabe:** keine. Die Integration ruft nur die API von SoundCloud auf.
Sicherungen von Home Assistant enthalten die gespeicherten Daten ebenfalls.

**Keine KI:** Die Integration übergibt keine Inhalte an KI-Dienste. Wer Home Assistant
selbst mit einem KI-Assistenten verbindet, sollte die Sensoren dort nicht freigeben.

**Löschung:** Beim Entfernen der Integration werden Zugangsdaten und Token gelöscht.
Wer die API nicht mehr nutzt, löscht auch die aufgezeichneten Statistiken.
