#!/bin/sh
# power-control switched off: stop the button watcher, release the LED pin,
# remove the boot scripts and take our line out of the recovery OS's pin list.
#
# The relay pin is left as it is: driving it "off" now would cut mains in a few
# seconds. Without the plugin, the next reboot or power-off behaves as without
# a relay hook. (root removes the plugin's boot scripts after this too; doing
# it here keeps the promise when uninstall.sh is run on its own.)
# shellcheck source=power-control.sh
. ./power-control.sh
_pr=${PC_HOME%/*}
if [ -x "$_pr/init.d/S50power-control" ]; then
	"$_pr/init.d/S50power-control" stop
fi
rm -f "$_pr/init.d/S50power-control" \
      "$_pr/init.d-early/S05power-control"
pc_recovery_unpin
echo "power-control: off; the relay pin is left as it is until the next start"
