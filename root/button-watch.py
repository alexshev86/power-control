#!/usr/bin/python3
"""Power button on a J19 pin of the X2600, read from userspace.

The X2600 is the host, not a Klipper MCU: Klipper cannot read its pins, so
this small daemon reads the pin through /sys/class/gpio and, on the button
release, calls the plugin's existing Klipper macro through Moonraker's HTTP
API.

Why userspace: libgpiod is not installed and debugfs is off, so the character
device and sysfs are the only ways in. sysfs is used here.

The pin and its active_low come from settings.cfg (button_pin,
button_active_low), passed as a path by the boot script: read as data, never
run. Default wiring: an input with an external pull-up to 3.3 V (J19 has
VCC); the button shorts it to GND; active_low=1 makes the pressed state read
1. The internal pull resistors exist in the X2600 pin controller, but there is
no userspace interface for them in this kernel (no debugfs, no libgpiod), so
an external pull-up is required.

Debounce is matched to the plugin's old [gcode_button] on EBB42 (0.15 s).
The press is reported on the release edge (like the old button's
release_gcode), and it calls _POWER_OFF_CHECK.
"""

import json
import os
import select
import sys
import time
import urllib.request

# J19 pin -> line within GPIOB. GPIOB base is 32, so PB1 = 33.
PIN_LINES = {"PB0": 0, "PB1": 1, "PB2": 2, "PB3": 3}

MOONRAKER = "http://127.0.0.1:7125/printer/gcode/script"


def log(msg):
    sys.stdout.write("button: %s\n" % msg)
    sys.stdout.flush()


def find_base(sysfs):
    """GPIOB's base, found by the chip label (6.6: GPIOB, mainline: GPB)."""
    root = os.path.join(sysfs, "class/gpio")
    for name in sorted(os.listdir(root)):
        if not name.startswith("gpiochip"):
            continue
        try:
            with open(os.path.join(root, name, "label")) as f:
                chip = f.read().strip()
            if chip not in ("GPIOB", "GPB"):
                continue
            with open(os.path.join(root, name, "base")) as f:
                return int(f.read().strip())
        except OSError:
            continue
    return None


def export_input(sysfs, number, active_low):
    """Export the line as an input with the given active_low; return value path."""
    root = os.path.join(sysfs, "class/gpio")
    d = os.path.join(root, "gpio%d" % number)
    if not os.path.isdir(d):
        with open(os.path.join(root, "export"), "w") as f:
            f.write("%d" % number)
        for _ in range(50):
            if os.path.isdir(d):
                break
            time.sleep(0.02)
    with open(os.path.join(d, "direction"), "w") as f:
        f.write("in")
    with open(os.path.join(d, "active_low"), "w") as f:
        f.write("1" if active_low else "0")
    return os.path.join(d, "value")


def call_macro(script):
    """Call a Klipper macro through Moonraker (auth is off on this printer)."""
    data = json.dumps({"script": script}).encode()
    req = urllib.request.Request(
        MOONRAKER, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            r.read()
        log("called %s" % script)
    except Exception as e:  # noqa: BLE001 - log and keep watching
        log("call %s failed: %s" % (script, e))


def read_settings(cfg):
    """Read button_pin and button_active_low from settings.cfg (data only)."""
    pin = "PB1"
    active_low = True
    try:
        with open(cfg) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" not in line:
                    continue
                k, v = (s.strip() for s in line.split("=", 1))
                if k == "button_pin" and v in PIN_LINES:
                    pin = v
                elif k == "button_active_low" and v in ("0", "1"):
                    active_low = v == "1"
    except OSError:
        pass
    return pin, active_low


def main():
    # The boot script passes the path ($PLUGIN_DIR/settings.cfg): the owner's
    # file, read as data and validated, never run.
    cfg = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "settings.cfg")
    pin, active_low = read_settings(cfg)

    sysfs = os.environ.get("AD5X_SYS", "/sys")
    base = find_base(sysfs)
    if base is None:
        log("no GPIOB chip in %s/class/gpio, exit" % sysfs)
        return 0
    number = base + PIN_LINES[pin]
    log("%s -> gpio%d (active_low=%d)" % (pin, number, 1 if active_low else 0))

    try:
        value_path = export_input(sysfs, number, active_low)
    except OSError as e:
        log("cannot export gpio%d: %s" % (number, e))
        return 0

    # edge="both": wake on press and release; the press is reported on release.
    edge_path = os.path.join(os.path.dirname(value_path), "edge")
    try:
        with open(edge_path, "w") as f:
            f.write("both")
    except OSError:
        pass

    fd = os.open(value_path, os.O_RDONLY)

    # select.poll() is Linux-only: it is used on the printer to block on the
    # GPIO edge. Where it is unavailable (e.g. a Windows dev box) a plain
    # timed poll is used instead, so the same script stays testable.
    poller = select.poll() if hasattr(select, "poll") else None
    if poller is not None:
        poller.register(fd, select.POLLPRI | select.POLLERR)

    debounce_s = 0.15
    pressed = False
    last_state = 0

    def read_state():
        os.lseek(fd, 0, os.SEEK_SET)
        return 1 if os.read(fd, 1).strip() == b"1" else 0

    while True:
        if poller is not None:
            poller.poll()
        else:
            time.sleep(0.02)
        state = read_state()
        if state == last_state:
            continue
        last_state = state
        time.sleep(debounce_s)  # debounce: re-read after the settling time
        os.lseek(fd, 0, os.SEEK_SET)
        if (1 if os.read(fd, 1).strip() == b"1" else 0) != state:
            continue
        if state == 1:
            pressed = True
        elif pressed:
            pressed = False
            call_macro("_POWER_OFF_CHECK")


if __name__ == "__main__":
    sys.exit(main())
