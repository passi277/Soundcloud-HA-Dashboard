# YouTube-Suche einrichten

Du brauchst einen API-Schlüssel von Google. Er ist kostenlos. Gib dabei keine
Zahlungsdaten an und aktiviere kein Rechnungskonto, dann können auch keine Kosten
entstehen. Verlangt Google an einer Stelle eines, brich dort ab.

1. Öffne <https://console.cloud.google.com> und melde dich mit einem Google-Konto an.
2. Oben auf die Projektauswahl klicken, dann **Neues Projekt**. Name zum Beispiel
   `track-radar`, dann **Erstellen**. Danach das neue Projekt oben auswählen.
3. Menü → **APIs und Dienste** → **Bibliothek**. Nach `YouTube Data API v3` suchen,
   öffnen und **Aktivieren** klicken.
4. Menü → **APIs und Dienste** → **Anmeldedaten** → **Anmeldedaten erstellen** →
   **API-Schlüssel**.
5. Den Schlüssel einschränken: unter **API-Einschränkungen** nur `YouTube Data API v3`
   wählen und speichern. So nützt er niemandem für etwas anderes. **Anwendungseinschränkungen**
   auf „Keine“ lassen.
6. In Home Assistant: **Einstellungen → Geräte & Dienste → Track Radar → Konfigurieren**.
   Den Schlüssel bei „YouTube: API-Schlüssel“ einfügen. Bei „YouTube: Kanäle“ kannst du
   Kanäle eintragen, zum Beispiel `@name`. Speichern.

Track Radar prüft den Schlüssel beim Speichern. Wird er abgelehnt, ist meist Schritt 3
vergessen worden oder erst ein paar Minuten her.

Behandle den Schlüssel wie ein Passwort und schreib ihn in keinen Chat. Du kannst ihn
jederzeit in der Google-Konsole löschen.

## Kosten

Google erlaubt am Tag kostenlos 100 Suchen und 10.000 weitere Anfragen (Stand Dezember
2026). Track Radar hört von selbst bei 60 Suchen und 5.000 Anfragen in 24 Stunden auf.
Ist das Limit doch einmal erreicht, lehnt Google weitere Anfragen ab.
