#!/bin/sh
# power-control switched on (ENABLE_PLUGIN NAME=power-control ROOT=1) or
# updated: read settings.cfg from the plugin's folder as data (every value
# checked), keep the result in root's own power-control.conf, put the boot
# scripts in place, write our line for Kiln OS's recovery OS, and bring the
# three pins up now (relay on, LED set up, button watcher started) so nothing
# waits for a reboot.
# shellcheck source=power-control.sh
. ./power-control.sh
pc_parse "$PLUGIN_DIR/settings.cfg" || exit 1
printf 'relay_pin = %s\nrelay_on_level = %s\nbutton_pin = %s\nbutton_active_low = %s\nbutton_pull = %s\nled_pin = %s\nled_active_low = %s\n' \
	"$PIN" "$LEVEL" "$BUTTON_PIN" "$BUTTON_LOW" "$BUTTON_PULL" "$LED_PIN" "$LED_LOW" > ./power-control.conf.new
mv ./power-control.conf.new ./power-control.conf
pc_boot_scripts
# The recovery OS holds the relay pin too (Kiln OS 1.17; older ones ignore it)
pc_recovery_pin "$PIN" "$LEVEL"
# Bring everything up now: the early script drives the relay pin, the late one
# sets up the LED pin and starts the watcher (same as at boot).
_pr=${PC_HOME%/*}
"$_pr/init.d-early/S05power-control" start
"$_pr/init.d/S50power-control" start
