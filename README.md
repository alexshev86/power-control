# power-control

A Kiln OS plugin for the Flashforge AD5X that puts the whole J19 header of the
main board (X2600) under control:

- a **mains relay hold** (default PB0): the relay stays closed through a reboot
  and cuts mains after a real power-off;
- a **power button** (default PB1), read from userspace;
- an **auto-shutdown LED** (default PB2), driven by a Moonraker component;
- **automatic shutdown** after a print.


It merges the two plugins that used to cover these pins, `kiln-power-relay`
(djvalic, GPL-3.0) and `power-off-button`, and fixes kiln-power-relay's
power-off fallback (see below). All three pins and their polarity are settings.

## Hardware files (BOM, docs)

The bill of materials and the assembly and wiring
documentation live in a separate repository, so they are not cloned onto the
printer with the plugin:

**https://github.com/alexshev86/power-control-hardware**

## Wiring

J19 (the RISC-V JTAG header, not fitted at the factory) carries four free
X2600 pins and 3.3 V/GND:

| J19 pin | X2600 pin | sysfs GPIO | Default use |
|---|---|---|---|
| TMS | PB0 | gpio32 | relay hold — raised by the early hook |
| TDI | PB1 | gpio33 | button (`button_pin = PB1`) |
| TDO | PB2 | gpio34 | LED / auto-shutdown indicator (`led_pin = PB2`) |
| TCK | PB3 | gpio35 | free |
| VCC | 3.3 V | — | external pull-up (button) |
| GND | GND | — | button's other side, relay's GND |

The pins are 3.3 V. Other X2600 pins are refused: on the AD5X they are in use
or not on a header.

**Button pull-up:** wire the button between the chosen pin and GND. The X2600
pin controller has internal pull-up/pull-down resistors, and since Kiln OS
v1.3.1-rc1 (plugin API 1.29) a plugin can turn one on when it opens the pin
(`button_pull = up`, the default; see the issue
[#130](https://github.com/kilnos-labs/kiln-os/issues/130)). So the usual button
needs **no external resistor**. An external pull-up (10 kΩ to VCC 3.3 V, J19
has VCC) still works and is the way to go on Kiln OS before 1.29 or with
`button_pull = none`: it pulls the same way, so keeping it while the internal
pull is on changes nothing. `button_active_low = 1` (default) makes the pressed
state read 1.

> **Mains voltage.** The relay switches mains. Wire and test it with the
> printer unplugged, and follow the relay's own instructions. This plugin only
> drives a 3.3 V logic pin.

## Settings

`settings.cfg` (Fluidd: the `plugins` folder, `power-control`):

```
relay_pin        = PB0
relay_on_level   = high
button_pin       = PB1
button_active_low = 1
button_pull      = up
led_pin          = PB2
led_active_low   = 0
```

- `relay_pin` / `relay_on_level`: the relay input and the level that keeps
  mains on (`high` for a BTT Relay V1.2, `low` for a relay that switches on a
  low input).
- `button_pin` / `button_active_low`: the button pin and its polarity (1 =
  pressed reads 1). Leave `button_pin` empty to disable the button.
- `button_pull`: the pin's own pull resistor, set when the watcher opens the
  pin (`up` = internal pull-up, `down` = internal pull-down, `none` = no
  internal pull, use an external resistor). Needs Kiln OS v1.3.1-rc1 (plugin
  API 1.29); on an older kernel `up`/`down` fall back to `none` with a log
  line. Default `up`.
- `led_pin` / `led_active_low`: the LED pin and its polarity (0 = lit when the
  pin is high). Leave `led_pin` empty to disable the indicator.

Every pin must be one of `PB0 PB1 PB2 PB3` (the J19 header). After changing
`settings.cfg`: `DISABLE_PLUGIN NAME=power-control`, then
`ENABLE_PLUGIN NAME=power-control ROOT=1` (root is needed to drive a GPIO).

## What it does

| When | What |
|---|---|
| Kernel starts | `S05power-control start` (early hook) drives the relay pin to its "on" level, so the relay holds through the boot |
| Plugin switched on | `install.sh` copies the boot scripts into `plugins-root/`, writes the recovery-OS line, drives the relay, sets up the LED pin and starts the watcher now |
| Every start | `S69ad5x-plugin-boot` runs `S50power-control start`: the relay is driven again, the LED pin is set up, the watcher starts |
| Button released | The watcher calls `_POWER_OFF_CHECK` through Moonraker (the same macro the old `[gcode_button]` used) |
| Real power-off | `S50power-control stop` drops the relay pin after `/data` is unmounted; the relay cuts the power |
| Reboot | `S50power-control stop` leaves the relay pin "on"; the early hook re-drives it anyway |
| Plugin switched off | `uninstall.sh` stops the watcher, releases the LED pin, removes the boot scripts and the recovery-OS line; the relay pin is left "on" |

Each start and stop writes one line to
`/data/ad5x/kiln-log/plugins-root.log`
(`power-control: early: relay PB0 (gpio32) high, kept on`).

## The power-off fallback (the fix over kiln-power-relay)

A power-off can't be told from a reboot from inside the shutdown, so the plugin
cuts mains only when the power-off was marked:

- Kiln OS's own power-off (touch screen, Fluidd, Mainsail): Kiln OS marks it
  (`/run/ad5x-poweroff`, plugin API 1.16);
- over SSH as root: `/data/ad5x/plugins-root/power-control/poweroff.sh`
  (a plain `poweroff` isn't marked).

On a marked power-off, `stop` starts a small detached waiter that drops the
relay pin once `/data` is unmounted (or read-only) — the last write to the eMMC
is done, and the relay then cuts mains after its own delay.

**The fix.** kiln-power-relay's waiter ran `600 x sleep 0.1 s = 60 s`, longer
than Kiln OS's ~10-20 s shutdown window: the kernel killed the waiter before it
could drop the pin, so the relay sometimes never cut mains (issue #98). Here
the loop runs `300 x sleep 0.02 s = ~6 s` and drops the pin anyway, so it always
fires inside the window; the relay's own delay covers the rest.

## The button (why userspace)

The X2600 is the **host**, not a Klipper MCU. Klipper can only read pins on its
own MCUs (`EBB42:PB3`, `mainboard:PB13`, ...): it has no `host:` MCU here, and
no Linux-MCU (`klipper_mcu`) is built into this image. So `[gcode_button]` on a
J19 pin is impossible.

Instead a small root daemon, `root/button-watch.py`, reads the pin and, on the
button release, calls the plugin's Klipper macro `_POWER_OFF_CHECK` through
Moonraker's HTTP API on `127.0.0.1:7125`. There are two ways in:

- with `button_pull = up` or `down` (default `up`), the pin is opened through
  the **GPIO character device** (`/dev/gpiochipN`) with the X2600's own pull
  (`GPIO_V2_LINE_FLAG_BIAS_PULL_UP`/`_PULL_DOWN`). This needs Kiln OS
  v1.3.1-rc1 (plugin API 1.29) and root (the device files are root's); the
  line stays open while the pull is needed. No `libgpiod` is required, only the
  ioctls.
- with `button_pull = none`, or on an older kernel where the bias is not
  passed on, the pin is read through **`/sys/class/gpio`** and an external
  resistor sets the idle level. sysfs is used here because
  `gpiodetect`/`gpiomon` are not installed and debugfs is off
  (`CONFIG_DEBUG_FS` is not set), and `/sys/class/gpio` has no way to set a
  pull.

## The LED

The auto-shutdown indicator is a **host** pin too, so Klipper's `[led]` /
`SET_LED` cannot drive it. Instead:

- the root boot script `root/init.d/S50power-control` exports the configured
  LED pin as an output and opens its `value` file for the `klipper` user, and
  records the resolved path and the "lit"/"off" raw values (from
  `led_active_low`) in `/run/power-control-led.conf`;
- the plugin's Moonraker component
  `moonraker/components/power_control.py` reads that file and writes the pin;
- the Klipper helper macro `_POWER_CONTROL_LED VALUE=...` (in `plugin.cfg`)
  calls the component's remote method `power_control_set_led` through
  `action_call_remote_method`. `VALUE=1.0` lights the indicator, `0.0` turns it
  off.

`_AUTO_SHUTDOWN` and its check loop call `_POWER_CONTROL_LED` where they used
to call `SET_LED`. `_USER_END_PRINT` (in `local.cfg`) calls `_AUTO_SHUTDOWN`,
which waits until the extruder is below 50 °C and the heater-cooling fan below
40 °C, then shuts down. See `plugin.cfg`.

## Kiln OS updates

A Kiln OS update restarts the printer into its recovery system, which resets
the relay pin as well. The plugin writes its pin and level into
`/data/ad5x/recovery-pins` (line `PB0 high # power-control`), and the recovery
system (Kiln OS v1.2.0-rc9 and newer) sets it again within seconds, before the
relay's delay runs out. The update **to** v1.2.0-rc9 still runs in the older
recovery system, which doesn't hold the pin: for that one update, keep the
relay on another way. Updates after it are covered.

After **Return to Flashforge firmware** nothing holds the pin: Flashforge's
firmware doesn't know about the relay. Disconnect the relay's input (or bridge
it on) before you go back to stock.

## Requirements

- Kiln OS v1.3.1-rc1 or newer (plugin API 1.29, `requires_os`), with plugin root
  scripts. The `button_pull` setting needs 1.29; on an older kernel it falls
  back to `none` (external resistor).
- The wiring above.

## Files

```
plugin.json                              the plugin manifest
plugin.cfg                               the Klipper macros
settings.cfg                             relay/button/LED pins and polarity
moonraker.conf                           Moonraker section [power_control]
moonraker/components/power_control.py    the component driving the LED pin
root/power-control.sh                    shared root code (relay, parse, recovery)
root/install.sh                          copy boot scripts, write conf, bring up
root/update.sh                           stop, re-install
root/uninstall.sh                        stop, remove boot scripts and recovery line
root/poweroff.sh                         power off and let the relay cut mains
root/button-watch.py                     the userspace button watcher (sysfs + Moonraker)
root/init.d-early/S05power-control       early hook: drive the relay pin "on"
root/init.d/S50power-control             start/stop the watcher, LED setup, relay stop
tools/test_power_control.py              offline tests of the root scripts
tools/test_button.sh                     local test (fake sysfs + fake Moonraker)
tools/test_drop.sh                       local test (the relay-off waiter)
```

## Test

On a Linux box (needs python3; no printer, root or hardware):

```sh
python3 tools/test_power_control.py
sh tools/test_button.sh
sh tools/test_drop.sh
```

`test_power_control.py` checks the settings parsing, the pin mapping, the
one-write drive, the power-off waiter and the recovery-OS line.
`test_button.sh` runs the watcher against a fake `/sys` and a fake Moonraker.
`test_drop.sh` checks the relay-off waiter's pin write.

## Licence

GPL-3.0, as kiln-power-relay and Kiln OS.
