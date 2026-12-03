#!/bin/bash
# Deinstallation (als root): Dienst stoppen, Topics beim MQTT Gateway abmelden.
PDIR=REPLACELBHOMEDIR/bin/plugins/REPLACELBPPLUGINDIR
DATA=REPLACELBHOMEDIR/data/plugins/REPLACELBPPLUGINDIR
touch $DATA/upgrade.flag 2>/dev/null
echo "<INFO> Melde Topics beim MQTT Gateway ab"
su loxberry -c "python3 $PDIR/localtuya.py unregister" 2>/dev/null
echo "<INFO> Stoppe Dienst"
pkill -f "$PDIR/localtuya.py daemon" 2>/dev/null
exit 0
