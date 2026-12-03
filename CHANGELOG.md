# Änderungen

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
