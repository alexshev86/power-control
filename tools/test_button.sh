#!/bin/sh
# Local test: does button-watch.py read the pin and call the macro on a
# press/release edge? Uses a fake /sys and a fake Moonraker. button_pull=none
# is set so the watcher uses the sysfs path (the character device path needs a
# real /dev/gpiochipN and root). Run on a Linux box (needs python3); no
# printer, no root, no hardware.
# Override the interpreter with PYTHON=... if it is not called python3.
#
# Everything runs from a temp dir with relative paths so it also works where
# a native interpreter (e.g. Windows Python under MSYS bash) resolves "/tmp"
# differently from the shell.
set -e
PY=${PYTHON:-python3}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"; :' EXIT

# --- fake sysfs: one gpiochip labelled GPIOB, base 32, gpio33 pre-created ---
SYS=$TMP/sys
mkdir -p "$SYS/class/gpio/gpiochip32" "$SYS/class/gpio/gpio33"
printf 'GPIOB' > "$SYS/class/gpio/gpiochip32/label"
printf '32'    > "$SYS/class/gpio/gpiochip32/base"
: > "$SYS/class/gpio/export"
printf 'in' > "$SYS/class/gpio/gpio33/direction"
printf '0'  > "$SYS/class/gpio/gpio33/active_low"
printf '0'  > "$SYS/class/gpio/gpio33/value"

# --- fake Moonraker: records the script it is asked to run ---
PORT=17125
cat > "$TMP/moon.py" <<EOF
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(n)
        with open("called", "wb") as f:
            f.write(body)
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"result":"ok"}')
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", $PORT), H).serve_forever()
EOF

printf 'button_pin = PB1\nbutton_pull = none\n' > "$TMP/settings.cfg"

# point the watcher at the fake Moonraker
sed "s#http://127.0.0.1:7125#http://127.0.0.1:$PORT#" \
	"$ROOT/root/button-watch.py" > "$TMP/button-watch.py"

# --- run from the temp dir with relative paths ---
cd "$TMP"
"$PY" moon.py & MOON_PID=$!
AD5X_SYS=sys "$PY" button-watch.py settings.cfg & WATCH_PID=$!
sleep 1

# simulate press then release (active_low=1: pressed reads 1)
printf '1' > "$SYS/class/gpio/gpio33/value"; sleep 0.3
printf '0' > "$SYS/class/gpio/gpio33/value"; sleep 0.5

# stop the helpers; their exit status must not leak into this script's
set +e
kill $WATCH_PID $MOON_PID 2>/dev/null
wait $WATCH_PID $MOON_PID 2>/dev/null
sleep 0.3

if [ -f called ]; then
	echo "OK: macro called -> $(cat called)"
	RESULT=0
else
	echo "FAIL: macro was not called"
	RESULT=1
fi

cd /
rm -rf "$TMP"
exit $RESULT
