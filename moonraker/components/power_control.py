# power-control: the Moonraker part. Registers the remote method
# `power_control_set_led`, which the Klipper helper macro _POWER_CONTROL_LED
# (plugin.cfg) calls through action_call_remote_method.
#
# The LED (auto-shutdown indicator) is on a J19 pin of the main board (X2600).
# It is a HOST pin, not a Klipper MCU pin, so Klipper's [led] and SET_LED
# cannot drive it: Klipper only reaches pins on its own MCUs. This component
# writes the pin instead, through the sysfs file the plugin's root boot script
# (root/init.d/S50power-control) exports and opens for the `klipper` user.
#
# The pin and its polarity are settings (led_pin, led_active_low), so the boot
# script records the resolved sysfs value file and which raw value means "lit"
# in /run/power-control-led.conf; this component reads that file. Without it
# (no LED pin configured, or a very early start) the method says so and does
# nothing.
#
# Moonraker loads this component because moonraker.conf has a [power_control]
# section (a component without its section is not loaded).
#
# WHITE-like value: 1.0 (or anything >= 0.5) means "lit", 0.0 means "off"; the
# raw sysfs bit follows led_active_low.
import logging

NAME = "power_control"
SET_LED_METHOD = "power_control_set_led"

DEFAULT_LED_CONF = "/run/power-control-led.conf"


def read_led_conf(path):
    """Return (value_file, lit, off) from the boot script's file, or None."""
    value_file = lit = off = None
    try:
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" not in line:
                    continue
                k, v = (s.strip() for s in line.split("=", 1))
                if k == "value_file":
                    value_file = v
                elif k == "lit":
                    lit = v
                elif k == "off":
                    off = v
    except OSError:
        return None
    if value_file and lit in ("0", "1") and off in ("0", "1"):
        return value_file, lit, off
    return None


class PowerControl:
    def __init__(self, config):
        self.server = config.get_server()
        self.led_conf = config.get("led_conf", DEFAULT_LED_CONF)
        self.server.register_remote_method(SET_LED_METHOD, self.cmd_set_led)

    def _say(self, line):
        """One line into Klipper's console (Fluidd/Mainsail)."""
        self.server.send_event("server:gcode_response", "// " + line)

    async def cmd_set_led(self, value=0.0, **kwargs):
        """_POWER_CONTROL_LED: drive the LED pin lit or off.

        `value` comes from the macro (WHITE-like: 1.0 lit, 0.0 off). The raw
        sysfs bit follows led_active_low, recorded by the boot script.
        """
        conf = read_led_conf(self.led_conf)
        if conf is None:
            # No LED pin configured, or the boot script has not run yet.
            return
        value_file, lit, off = conf
        try:
            want_lit = float(value) >= 0.5
        except (TypeError, ValueError):
            self._say("power-control: bad led value %r" % (value,))
            return
        try:
            with open(value_file, "w") as f:
                f.write(lit if want_lit else off)
        except OSError as e:
            # Not fatal: the pin may not be exported yet at an early start.
            logging.warning("power-control: cannot write %s: %s", value_file, e)
            self._say("power-control: cannot drive the LED pin: %s" % e)


def load_component(config):
    return PowerControl(config)
