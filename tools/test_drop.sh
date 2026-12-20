#!/bin/sh
# Local test: does the drop_late watcher write 0 when /data is (still) mounted?
# Run on a Linux box; no printer, no root, no hardware.
F=/tmp/fakesys/class/gpio
rm -rf /tmp/fakesys
mkdir -p $F/gpio32
printf '1' > $F/gpio32/value
v=$F/gpio32/value

echo "=== busybox sleep 0.02 ==="
sleep 0.02; echo "sleep rc=$?"

echo "=== spawn watcher (limit 5) ==="
setsid sh -c "trap '' TERM INT HUP
cd /
i=0
while [ \$i -lt 5 ]; do
  if ! grep -q ' /data ' /proc/mounts 2>/dev/null; then
    echo 0 > '$v' 2>/dev/null && exit 0
  fi
  i=\$((i + 1))
  sleep 0.02
done
echo 0 > '$v' 2>/dev/null" </dev/null >/dev/null 2>&1 &
echo "spawned pid $!"
sleep 3
echo "value after 3s: $(cat $v)"
rm -rf /tmp/fakesys
