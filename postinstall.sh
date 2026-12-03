#!/bin/bash
# Nach der Erstinstallation (als loxberry): Ordner anlegen, Dienst starten.
# Argumente: $1 Temp-Ordner, $2 Plugin-Name, $3 Plugin-Ordner, $4 Version, $5 LoxBerry-Basisordner
ARGV3=$3
ARGV5=$5
mkdir -p $ARGV5/data/plugins/$ARGV3/cmd $ARGV5/log/plugins/$ARGV3
chmod +x $ARGV5/bin/plugins/$ARGV3/localtuya.py 2>/dev/null
echo "<INFO> Starte Dienst"
setsid nohup python3 $ARGV5/bin/plugins/$ARGV3/localtuya.py daemon >> $ARGV5/log/plugins/$ARGV3/daemon.log 2>&1 &
exit 0
