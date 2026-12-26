# Changelog

## 0.2.1

- The plugin now ships an `[update_manager power-control]` section in its
  `moonraker.conf`, so Fluidd's Settings > Software Updates lists it and can
  update it (a hand-installed git clone; a catalog install follows the
  catalog's pin instead).
  
## 0.2.0

- **Internal pull-up/pull-down for the button pin** (issue #130). The new
  `button_pull` setting (`up` by default, or `down`/`none`) makes
  `root/button-watch.py` open the pin through the GPIO character device
  (`/dev/gpiochipN`) with the X2600's own pull
  (`GPIO_V2_LINE_FLAG_BIAS_PULL_UP`/`_PULL_DOWN`), so the usual button to GND
  needs no external resistor. Needs Kiln OS v1.3.1-rc1 (plugin API 1.29),
  hence `requires_os` is now `1.29`. On an older kernel, or with
  `button_pull = none`, the watcher falls back to `/sys/class/gpio` and an
  external resistor, as before. An external pull-up still works alongside the
  internal one (both pull the same way).

## 0.1.0

First release. It merges the two plugins that used to cover the J19 header of
the Flashforge AD5X (X2600):

- **kiln-power-relay** (djvalic, GPL-3.0) — the mains relay hold, the boot
  scripts, the pin white list and the recovery-OS pin list. Kept as the base,
  with one fix: the power-off fallback waited 600 x 0.1 s = 60 s, longer than
  Kiln OS's ~10-20 s shutdown window, so the waiter was killed before it could
  drop the pin and the relay sometimes never cut mains. The fallback now runs
  300 x 0.02 s = ~6 s, inside the window, and drops the pin anyway.
- **power-off-button** — the userspace power button watcher, the auto-shutdown
  LED (Moonraker component) and the automatic-shutdown macros.

Changes over the two originals:

- One plugin, one `settings.cfg` for all three pins (relay, button, LED), each
  with the white list `PB0..PB3` of the J19 header.
- The button and the LED pins are settings now (they used to be fixed); the
  LED polarity (`led_active_low`) and the button polarity (`button_active_low`)
  are settings too.
- `relay_pin` / `relay_on_level` replace the old `pin` / `on_level`.
- One boot script pair (`init.d-early/S05power-control`,
  `init.d/S50power-control`) handles all three pins instead of four scripts.
- The recovery-OS line is tagged `# power-control`.
- Licence is GPL-3.0, as kiln-power-relay.
