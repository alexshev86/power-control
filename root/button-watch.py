#!/usr/bin/python3
"""Power button on a J19 pin of the X2600, read from userspace.

The X2600 is the host, not a Klipper MCU: Klipper cannot read its pins, so
this small daemon reads the pin and, on the button release, calls the
plugin's existing Klipper macro through Moonraker's HTTP API.

Two ways in, chosen by the button_pull setting (settings.cfg):

- "up"/"down": open the pin through the GPIO character device
  (/dev/gpiochipN) with the X2600's own pull-up or pull-down
  (GPIO_V2_LINE_FLAG_BIAS_PULL_UP/_PULL_DOWN). This needs Kiln OS plugin API
  1.29 (v1.3.1-rc1), which passes the bias to the pin controller, and root
  (the device files are root's). The line is kept open for as long as the
  pull is needed. With it, a button to GND needs no external resistor.
- "none": no internal pull; the pin is read through /sys/class/gpio and an
  external resistor sets the idle level (the way before 1.29). sysfs is also
  the fallback when the character device is not there (an older kernel, or a
  dev box), so the daemon still runs.

Why userspace at all: libgpiod is not installed and debugfs is off, so the
character device and sysfs are the only ways in.

The pin and its active_low come from settings.cfg (button_pin,
button_active_low), passed as a path by the boot script: read as data, never
run. Default wiring: a button between the pin and GND, with a pull-up (the
internal one by default, or an external 10 kOhm to 3.3 V, J19 has VCC);
active_low=1 makes the pressed state read 1. The internal pull works
alongside an external resistor: both pull the same way.

Debounce is matched to the plugin's old [gcode_button] on EBB42 (0.15 s).
The press is reported on the release edge (like the old button's
release_gcode), and it calls _POWER_OFF_CHECK.
"""

import json
import os
import select
import struct
import sys
import time
import urllib.request

try:
    import fcntl
except ImportError:  # a dev box (Windows): the character device path is off
    fcntl = None

# J19 pin -> line within GPIOB. GPIOB base is 32, so PB1 = 33.
PIN_LINES = {"PB0": 0, "PB1": 1, "PB2": 2, "PB3": 3}

# GPIO character device (linux/gpio.h), as in docs/plugin-api.md, "GPIO
# pull-up and pull-down". The ioctl numbers differ only on MIPS.
def _ioc(read, write, nr, size):
    if os.uname().machine.startswith("mips"):
        return ((2 if read else 0) | (4 if write else 0)) << 29 | size << 16 | 0xB4 << 8 | nr
    return ((2 if read else 0) | (1 if write else 0)) << 30 | size << 16 | 0xB4 << 8 | nr


GPIO_GET_CHIPINFO_IOCTL = _ioc(True, False, 0x01, 68)
GPIO_V2_GET_LINE_IOCTL = _ioc(True, True, 0x07, 592)
GPIO_V2_LINE_GET_VALUES_IOCTL = _ioc(True, True, 0x0E, 16)
FLAG_INPUT = 0x4
# Bias flags: what the X2600 pin controller does with the pin's own resistor.
BIAS = {"up": 0x100, "down": 0x200, "none": 0x400}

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


def open_chip(port, devdir="/dev"):
    """Open the GPIO chip of a port: GPB (6.6) or GPIOB (7.3); None if absent."""
    if fcntl is None:
        return None
    try:
        names = sorted(os.listdir(devdir))
    except OSError:
        return None
    for name in names:
        if not name.startswith("gpiochip"):
            continue
        fd = os.open(os.path.join(devdir, name), os.O_RDWR)
        try:
            info = bytearray(68)  # struct gpiochip_info: name[32], label[32], lines
            fcntl.ioctl(fd, GPIO_GET_CHIPINFO_IOCTL, info)
            label = info[32:64].split(b"\0")[0].decode()
        except OSError:
            os.close(fd)
            continue
        if label in ("GP" + port, "GPIO" + port):
            return fd
        os.close(fd)
    return None


def request_line(port, line, bias, consumer=b"power-control"):
    """Open a line as an input with the given bias; return its fd, or None."""
    chip = open_chip(port)
    if chip is None:
        return None
    req = bytearray(592)  # struct gpio_v2_line_request
    struct.pack_into("<I", req, 0, line)  # offsets[0]
    req[256:256 + len(consumer)] = consumer  # consumer[32]
    struct.pack_into("<Q", req, 288, FLAG_INPUT | bias)  # config.flags
    struct.pack_into("<I", req, 560, 1)  # num_lines
    try:
        fcntl.ioctl(chip, GPIO_V2_GET_LINE_IOCTL, req)
    except OSError:
        return None
    finally:
        os.close(chip)
    fd = struct.unpack_from("<i", req, 588)[0]  # the line's fd
    return fd if fd >= 0 else None


def read_line(fd):
    """The line's raw value (0/1) through the character device."""
    vals = bytearray(struct.pack("<QQ", 0, 1))  # bits, mask: line 0 of the request
    fcntl.ioctl(fd, GPIO_V2_LINE_GET_VALUES_IOCTL, vals)
    return struct.unpack_from("<Q", vals, 0)[0] & 1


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
    """Read button_pin, button_active_low and button_pull (data only)."""
    pin = "PB1"
    active_low = True
    pull = "up"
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
                elif k == "button_pull" and v in BIAS:
                    pull = v
    except OSError:
        pass
    return pin, active_low, pull


def open_character_device(pin, active_low, pull):
    """Open the pin through /dev/gpiochipN with the internal pull; None if not."""
    fd = request_line(pin[1], PIN_LINES[pin], BIAS[pull])
    if fd is None:
        return None
    log("%s (line %d) opened with pull-%s" % (pin, PIN_LINES[pin], pull))

    def read_state():
        raw = read_line(fd)
        return (1 - raw) if active_low else raw

    return read_state, None, fd


def open_sysfs(sysfs, pin, active_low):
    """Open the pin through /sys/class/gpio (no internal pull); None if not."""
    base = find_base(sysfs)
    if base is None:
        log("no GPIOB chip in %s/class/gpio" % sysfs)
        return None
    number = base + PIN_LINES[pin]
    value_path = export_input(sysfs, number, active_low)
    log("%s -> gpio%d (active_low=%d)" % (pin, number, 1 if active_low else 0))

    # edge="both": wake on press and release; the press is reported on release.
    edge_path = os.path.join(os.path.dirname(value_path), "edge")
    try:
        with open(edge_path, "w") as f:
            f.write("both")
    except OSError:
        pass

    fd = os.open(value_path, os.O_RDONLY)

    def read_state():
        os.lseek(fd, 0, os.SEEK_SET)
        return 1 if os.read(fd, 1).strip() == b"1" else 0

    # select.poll() is Linux-only: it is used on the printer to block on the
    # GPIO edge. Where it is unavailable (e.g. a Windows dev box) a plain
    # timed poll is used instead, so the same script stays testable.
    poller = select.poll() if hasattr(select, "poll") else None
    if poller is not None:
        poller.register(fd, select.POLLPRI | select.POLLERR)
    return read_state, poller, fd


def main():
    # The boot script passes the path ($PLUGIN_DIR/settings.cfg): the owner's
    # file, read as data and validated, never run.
    cfg = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "settings.cfg")
    pin, active_low, pull = read_settings(cfg)

    sysfs = os.environ.get("AD5X_SYS", "/sys")

    # The character device carries the internal pull (1.29+); fall back to
    # sysfs when it is not there (an older kernel, no root, or a dev box).
    opened = None
    if pull != "none":
        opened = open_character_device(pin, active_low, pull)
        if opened is None:
            log("no GPIO character device for %s; pull-%s not set, using sysfs"
                % (pin, pull))
    if opened is None:
        opened = open_sysfs(sysfs, pin, active_low)
        if opened is None:
            log("cannot read %s, exit" % pin)
            return 0

    read_state, poller, fd = opened

    debounce_s = 0.15
    pressed = False
    last_state = 0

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
        if read_state() != state:
            continue
        if state == 1:
            pressed = True
        elif pressed:
            pressed = False
            call_macro("_POWER_OFF_CHECK")


if __name__ == "__main__":
    sys.exit(main())
