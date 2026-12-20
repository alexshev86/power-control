#!/bin/sh
# Same as install.sh: an update replaces root's copy, so stop the old watcher
# and LED pin first, then install (which re-copies the boot scripts, re-reads
# the settings and brings everything up again).
set -e
D=${AD5X_DATA:-/data}
dst=$D/ad5x/plugins-root/init.d
if [ -x "$dst/S50power-control" ]; then
	"$dst/S50power-control" stop
fi
exec /bin/sh ./install.sh
