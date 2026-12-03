# Local Tuya – LEDVANCE-Steckdosen lokal mit LoxBerry steuern

Schaltet und misst **LEDVANCE SMART+ WiFi-Steckdosen** (und andere Tuya-Steckdosen) direkt im lokalen Netz,
ganz ohne Cloud. Die Messwerte und eine Verbrauchsstatistik stellt das Plugin über das
**LoxBerry-MQTT-Gateway** unter dem Topic `localtuya/…` dem Loxone Miniserver bereit.

## Warum dieses Plugin?

Das Plugin ist **in erster Linie für LEDVANCE-Steckdosen** gedacht. Technisch sind das Tuya-Geräte, die
lokal über das Tuya-Protokoll („Local Tuya“, Port 6668) ansprechbar sind. Anders als normale
Tuya-Geräte lassen sie sich aber **nicht in die Tuya-App bzw. Smart-Life-App einbinden**: Sie sind fest an
die LEDVANCE-App gekoppelt. Damit fallen die üblichen Wege weg, die über ein Tuya-IoT-Konto mit verknüpfter
Smart-Life-App laufen (z. B. Cloud-Integrationen oder der Assistent von tinytuya).

Für Loxone heißt das: Ohne Gateway gibt es keinen Zugriff auf die Steckdosen. Local Tuya ist dieses Gateway.
Der LoxBerry spricht jede Steckdose mit ihrer **Device ID** und ihrem **Local Key** direkt an, fragt Schaltzustand,
Leistung, Spannung und Strom ab, schaltet auf Befehl und gibt alles per MQTT weiter.
Die LEDVANCE-App kann weiter genutzt werden, die Steuerung durch Loxone hängt aber nicht mehr an der Cloud.

Andere Tuya-Steckdosen mit Messfunktion funktionieren ebenfalls. Weichen die Datenpunkte ab, lassen sie sich
je Steckdose einstellen.

## Funktionen

- Schalten per MQTT, HTTP (virtueller Ausgang) und über die Statusseite
- Messwerte: Schaltzustand, Leistung, Spannung, Strom, aufsummierte Energie, Leistung Min/Max
- **Verbrauchsstatistik je Steckdose** (neu in 0.4.0): mittlere Leistung, Energie und **Einschaltdauer in Prozent**
  für die letzte **Stunde**, den letzten **Tag**, die letzte **Woche** und den letzten **Monat**
- Modus **Energiemessung** für kritische Verbraucher (z. B. Kühlschrank): Ausschalten gesperrt, eine
  ausgeschaltete Dose wird automatisch wieder eingeschaltet
- Meldet die gewünschten Topics selbst beim MQTT Gateway an (v1 und v2)
- Eigener Ablauf je Steckdose, Watchdog, Neustart bei Hängern, Logging nach LoxBerry-Vorgabe
- Konfiguration sichern und laden, automatische Updates über GitHub

## Local Key und Device ID ermitteln

Für jede Steckdose brauchst du **Device ID**, **Local Key**, die **IP-Adresse** (im Router fest vergeben)
und die **Protokollversion** (meist 3.3, neuere Geräte 3.4 oder 3.5).

**Local Key (LEDVANCE):**

- **LEDVANCE SMART+ App:** Neuere App-Versionen zeigen den Schlüssel laut Erfahrungsberichten selbst an,
  unter *Mehr → Sprachassistenten → Home Assistant → WLAN → Gerät*:
  [Home Assistant Community – Ledvance Smart+ Smart Ceiling Light](https://community.home-assistant.io/t/ledvance-smart-smart-ceiling-light/957580)
- **Skript `print-local-keys.py`:** liest Device ID und Local Key aller Geräte mit den Zugangsdaten deines
  LEDVANCE-Kontos aus (die Geräte müssen in der LEDVANCE-App eingerichtet sein):
  [FlagX/ha-ledvance-tuya-resync-localkey](https://github.com/FlagX/ha-ledvance-tuya-resync-localkey)
- Hintergrund und weitere Wege:
  [Home Assistant Community – LEDVANCE integration, this is how to do it](https://community.home-assistant.io/t/ledvance-integration-this-is-how-to-do-it-as-per-08-22/449783)

**IP-Adresse, Device ID und Protokollversion:** Das Plugin installiert die freie Bibliothek
[tinytuya](https://github.com/jasonacox/tinytuya). Ihr Netzwerkscan zeigt alle Tuya-Geräte im Netz.
Im LoxBerry-Terminal (oder per SSH) eingeben:

```
python3 -m tinytuya scan
```

> Der Local Key ändert sich, wenn eine Steckdose zurückgesetzt oder neu in der App angelernt wird.
> Danach den Schlüssel neu auslesen und in den Einstellungen eintragen.

## Installation & Updates

1. Das ZIP des aktuellen Releases herunterladen:
   <https://github.com/Hofmanju/LoxBerry-Plugin-localtuya/releases/latest>
2. In LoxBerry unter **Plugin-Verwaltung** das ZIP installieren.
3. Plugin öffnen, unter **Einstellungen** die Steckdosen eintragen und speichern.

Das Plugin unterstützt **automatische Updates**. Die Einstellung dazu findest du in der Plugin-Verwaltung.
Konfiguration, Energiezähler, Min/Max und Statistik bleiben bei Updates erhalten.

Voraussetzung: LoxBerry ab 3.0 mit dem eingebauten MQTT Gateway. Getestet mit LoxBerry 4.0 und
LEDVANCE SMART+ WiFi-Steckdosen mit Messfunktion.

## Verbrauchsstatistik

Je Steckdose und Zeitraum gibt es drei Kennzahlen. Die Zeiträume sind **gleitend**: Stunde = letzte 60 Minuten,
Tag = letzte 24 Stunden, Woche = letzte 7 Tage, Monat = letzte 30 Tage.

| Kennzahl | Topic | Einheit |
|---|---|---|
| Ø Leistung (= Verbrauch pro Stunde) | `avg_power_h`, `avg_power_d`, `avg_power_w`, `avg_power_m` | W |
| Energie im Zeitraum | `energy_h`, `energy_d`, `energy_w`, `energy_m` | kWh |
| Einschaltdauer | `on_h`, `on_d`, `on_w`, `on_m` | % |

Gezählt wird nur die Zeit, in der die Steckdose erreichbar war. Eine Stunde offline verfälscht daher weder die
mittlere Leistung noch die Einschaltdauer. Die Statusseite zeigt die Werte als Tabelle und markiert Zeiträume,
die noch nicht vollständig erfasst sind. Die Statistik bleibt über Neustarts und Updates erhalten.
Zurücksetzen: Befehl `reset_stats` oder der Link auf der Statusseite.

## MQTT-Topics (Basis `localtuya`)

| Topic | Inhalt |
|---|---|
| `localtuya/<Name>/switch` | 1 / 0 |
| `localtuya/<Name>/state` | ON / OFF |
| `localtuya/<Name>/online` | 1 / 0 (erst nach mehreren Aussetzern 0) |
| `localtuya/<Name>/power`, `power_min`, `power_max` | W |
| `localtuya/<Name>/voltage`, `current` | V, A |
| `localtuya/<Name>/energy` | aufsummierte Energie in kWh |
| `localtuya/<Name>/energy_mode` | 1 = Modus Energiemessung |
| `localtuya/<Name>/avg_power_…`, `energy_…`, `on_…` | Verbrauchsstatistik (siehe oben) |
| `localtuya/<Name>/json` | alle Werte als JSON |
| `localtuya/<Name>/cmd` | Befehl: `on`, `off`, `toggle` (auch 1/0), `reset_energy`, `reset_power`, `reset_stats` |

Alle Werte werden retained und nur bei Änderung gesendet. Unter **Einstellungen** wählst du, welche Werte beim
MQTT Gateway angemeldet und damit an den Miniserver weitergeleitet werden. In Loxone heißen die virtuellen
Eingänge dann z. B. `localtuya_Steckdose1_avg_power_d`. Die Seite **Hilfe** listet die Namen fertig auf.

**HTTP (virtueller Ausgang):**
`/admin/plugins/localtuya/control.php?name=<Name>&cmd=on|off|toggle|status|reset_energy|reset_power|reset_stats`

## Freie Bibliotheken

Das Plugin setzt auf vorhandene, freigegebene Bausteine statt auf Eigenbau:

- [tinytuya](https://github.com/jasonacox/tinytuya) (MIT) für das Tuya-Protokoll, Installation per `pip`
- [paho-mqtt](https://github.com/eclipse/paho.mqtt.python) aus den Debian-Paketen (`python3-paho-mqtt`)
- die LoxBerry-Bibliotheken für Weboberfläche, Plugin-Daten, Loglevel und MQTT-Zugangsdaten

## Logdateien

Das Log steht in der Plugin-Verwaltung unter „Logdateien“ und auf der Seite **Log** des Plugins.
Das **Loglevel** wird in der Plugin-Verwaltung eingestellt und vom Dienst alle 30 s übernommen.

## Dateien

- Dienst: `bin/localtuya.py` (`daemon`, `register`, `unregister`, `status|on|off|toggle <Name>`)
- Weboberfläche: `webfrontend/htmlauth/` (`index.php`, `status.php`, `control.php`)
- Laufzeitdaten: `data/plugins/localtuya/` (`status.json`, `energy.json`, `powerstats.json`, `stats.json`)
- Watchdog per Cron alle 5 min, Start beim Booten über `daemon/daemon`

### Neue Version veröffentlichen (für den Autor)

1. Versionsnummer in `plugin.cfg`, `bin/localtuya.py` (`VERSION`) und in `release.cfg` (`VERSION`, `ARCHIVEURL`)
   erhöhen, `CHANGELOG.md` ergänzen. `release.cfg` muss mit der Zeile `[AUTOUPDATE]` beginnen.
2. Dateien ins Repository hochladen.
3. Auf GitHub ein Release mit dem Tag `v<version>` anlegen (z. B. `v0.4.1`).
4. LoxBerry findet das Update über `release.cfg`. Vorabversionen werden über `prerelease.cfg` angeboten.

## Fragen & Fehler

Fehler und Wünsche bitte als [Issue auf GitHub](https://github.com/Hofmanju/LoxBerry-Plugin-localtuya/issues) melden.

## Autor & Lizenz

Jürgen Hofmann · MIT-Lizenz (siehe `LICENSE`) · <https://github.com/Hofmanju/LoxBerry-Plugin-localtuya>

LEDVANCE und Tuya sind Marken ihrer jeweiligen Inhaber. Dieses Plugin ist ein privates Projekt und steht in
keiner Verbindung zu LEDVANCE oder Tuya.
