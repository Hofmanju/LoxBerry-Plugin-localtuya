#!/bin/bash
# Vor dem Update (als loxberry): Konfiguration, Daten und Logs sichern, Dienst stoppen.
# Argumente: $1 Temp-Ordner, $2 Plugin-Name, $3 Plugin-Ordner, $4 Version, $5 LoxBerry-Basisordner
ARGV1=$1
ARGV3=$3
ARGV5=$5

# Waechter (Cron) waehrend des Updates nicht neu starten lassen
touch $ARGV5/data/plugins/$ARGV3/upgrade.flag 2>/dev/null

echo "<INFO> Stoppe Dienst"
pkill -f "$ARGV5/bin/plugins/$ARGV3/localtuya.py daemon" 2>/dev/null

echo "<INFO> Sichere Konfiguration und Energiezaehler"
mkdir -p /tmp/${ARGV1}_upgrade/config /tmp/${ARGV1}_upgrade/data /tmp/${ARGV1}_upgrade/log
cp -p -r $ARGV5/config/plugins/$ARGV3/. /tmp/${ARGV1}_upgrade/config/ 2>/dev/null
cp -p -r $ARGV5/data/plugins/$ARGV3/. /tmp/${ARGV1}_upgrade/data/ 2>/dev/null
cp -p -r $ARGV5/log/plugins/$ARGV3/. /tmp/${ARGV1}_upgrade/log/ 2>/dev/null
exit 0
