# Änderungen

## 0.4.4 – 03.12.2026
- Neu: Feld „Einsatzzweck“ je Steckdose. Es ersetzt auf der Statusseite den Namen, der technische Name steht klein darunter. MQTT-Topics und die virtuellen Eingänge in Loxone bleiben unverändert, wenn sich der Einsatzzweck ändert.

## 0.4.3 – 03.12.2026
- Statusseite: Die Steckdosenkarten haben eine Meldezeile mit fester Höhe. Es steht immer nur die wichtigste Meldung darin, Details im Tooltip. Die Anzeige springt nicht mehr, wenn eine Dose nicht erreichbar ist.
- Knöpfe „Gateway abgleichen“ und „Finder bereinigen“ entfernt. Beides erledigt der Dienst beim Start und nach dem Speichern selbst.
- Fußzeile der Statusseite verständlich formuliert (Abfrageintervall, MQTT-Topic, Stand).

## 0.4.2 – 03.12.2026
- Nicht erreichbare Steckdosen (z. B. ausgesteckt) werden als Zustand angezeigt, nicht mehr als roter Fehler. Die Statuszeile zählt sie („2 nicht erreichbar“), das Log führt sie als Info.
- Behoben: Lief noch ein Dienst aus einem anderen Plugin-Ordner (Rest einer parallelen Installation, z. B. `localtuya_1db`), konnte die neue Version nicht starten und „Speichern“ startete nur den alten Dienst neu. Der Dienst beendet solche Reste jetzt beim Start.

## 0.4.1 – 03.12.2026
- Behoben: Lag das Plugin nicht im Ordner `localtuya` (z. B. `localtuya01`, wenn LoxBerry es parallel zu einer älteren Installation angelegt hat), las der Dienst Konfiguration und Daten aus dem falschen Ordner und meldete „keine Steckdosen“. Dienst, Watchdog und Hilfeseite ermitteln den Plugin-Ordner jetzt selbst.

## 0.4.0 – 03.12.2026
- Neu: Verbrauchsstatistik je Steckdose für die letzte Stunde, den letzten Tag, die letzte Woche und den letzten Monat (gleitend): mittlere Leistung (W), Energie (kWh) und Einschaltdauer (%). Gezählt wird nur die Zeit, in der die Dose erreichbar war.
- Neue MQTT-Topics `avg_power_h|d|w|m`, `energy_h|d|w|m`, `on_h|d|w|m`, einzeln beim MQTT Gateway anmeldbar. Die Werte stehen auch im JSON-Topic und auf der Statusseite.
- Neuer Befehl `reset_stats` (MQTT und `control.php`) und Link „Statistik zurücksetzen“ auf der Statusseite.
- Die Statistik liegt in `stats.json` und bleibt über Neustarts und Updates erhalten.
- Veröffentlichung auf GitHub mit automatischen Updates (`release.cfg` / `prerelease.cfg`), MIT-Lizenz, Autor eingetragen.
- Deinstallationsskript heißt jetzt `uninstall/uninstall`, wie von LoxBerry erwartet.
- Titel gekürzt auf „Local Tuya (LEDVANCE)“.

## 0.3.10
- Robustheit: eigener Ablauf je Steckdose, Watchdog mit Neustart bei Hängern, Befehlsquittungen, Startsperre, Diagnose per `SIGUSR1`.

## 0.3.x
- Lokale Steuerung von LEDVANCE/Tuya-Steckdosen, MQTT, Anmeldung beim MQTT Gateway v1/v2, Energiezähler, Leistung Min/Max, Modus Energiemessung, Konfiguration sichern/laden.
