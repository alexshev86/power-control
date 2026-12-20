#!/bin/sh
# Power off and let the relay cut mains (run as root over SSH):
#   /data/ad5x/plugins-root/power-control/poweroff.sh
# A plain "poweroff" leaves the relay on (it can't be told from a reboot).
: > /run/power-control.poweroff
sync
exec poweroff
