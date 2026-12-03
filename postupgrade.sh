#!/bin/bash
# Nach dem Update (als loxberry): Konfiguration, Daten und Logs zurueckspielen, Dienst starten.
# Argumente: $1 Temp-Ordner, $2 Plugin-Name, $3 Plugin-Ordner, $4 Version, $5 LoxBerry-Basisordner
ARGV1=$1
ARGV3=$3
ARGV5=$5
BAK=/tmp/${ARGV1}_upgrade

echo "<INFO> Stelle Konfiguration, Energiezaehler und Logs wieder her"
mkdir -p $ARGV5/config/plugins/$ARGV3 $ARGV5/data/plugins/$ARGV3 $ARGV5/log/plugins/$ARGV3
# Die eigene Konfiguration hat Vorrang vor der mitgelieferten Standarddatei
cp -p -r $BAK/config/. $ARGV5/config/plugins/$ARGV3/ 2>/dev/null
cp -p -r $BAK/data/. $ARGV5/data/plugins/$ARGV3/ 2>/dev/null
cp -p -r $BAK/log/. $ARGV5/log/plugins/$ARGV3/ 2>/dev/null
rm -rf $BAK
rm -f $ARGV5/data/plugins/$ARGV3/daemon.pid $ARGV5/data/plugins/$ARGV3/upgrade.flag

echo "<INFO> Starte Dienst"
setsid nohup python3 $ARGV5/bin/plugins/$ARGV3/localtuya.py daemon >> $ARGV5/log/plugins/$ARGV3/daemon.log 2>&1 &
exit 0
