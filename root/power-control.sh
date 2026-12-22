# shellcheck shell=sh
# power-control: shared code of the root scripts and the boot scripts.
# Sourced from root's copy of the plugin (/data/ad5x/plugins-root/power-control,
# root-owned), never from the plugin's own folder (user klipper can write it).
#
# One plugin, three jobs on the J19 header of the X2600 (all four pins):
#
#   relay (PB0 by default)  a "host is on" output for an external mains relay
#                           (for example a BTT Relay V1.2): driven to its "on"
#                           level as early in the start as Kiln OS lets it
#                           (init.d-early), so a reboot keeps the relay closed;
#                           driven to the other level late in a real power-off,
#                           once /data is unmounted, so the relay cuts mains
#                           after its own delay. Based on kiln-power-relay
#                           (djvalic, GPL-3.0) with its 60 s fallback shortened
#                           to fit the shutdown window (see pc_stop).
#   button (PB1 by default) an input read from userspace (root/button-watch.py),
#                           because the X2600 is the host, not a Klipper MCU.
#   led    (PB2 by default) an output driven by the Moonraker component
#                           (moonraker/components/power_control.py) through a
#                           sysfs file the boot script opens for user klipper.
#
# All three pins are settings in settings.cfg, each with the white list below.
#
# Test overrides: PC_SYS (/sys), PC_HOME (root's copy), PC_RUN (/run),
# PC_PROC (/proc), PC_RECOVERY_PINS (/data/ad5x/recovery-pins).

PC_SYS=${PC_SYS:-/sys}
PC_HOME=${PC_HOME:-/data/ad5x/plugins-root/power-control}
PC_RUN=${PC_RUN:-/run}
PC_PROC=${PC_PROC:-/proc}
# Kiln OS's recovery OS holds the J19 pins named in this file (Kiln OS 1.17,
# issue #98): a reboot into it for an update resets the pin, and without this
# the relay cuts mains in the middle of the update. Our line ends
# "# power-control".
PC_RECOVERY_PINS=${PC_RECOVERY_PINS:-${PC_HOME%/*/*}/recovery-pins}
PC_CONF=$PC_HOME/power-control.conf
# Set by a power-off that should cut mains (see README): Kiln OS's own
# power-off (when it writes it) or this plugin's poweroff.sh.
PC_POWEROFF_MARKS="$PC_RUN/ad5x-poweroff $PC_RUN/power-control.poweroff"
# Where the boot script records the resolved LED pin for the Moonraker
# component (the pin is a setting, so neither the sysfs path nor which raw
# value means "lit" is fixed): a small file with value_file / lit / off.
PC_LED_CONF=$PC_RUN/power-control-led.conf

# The X2600 pins this plugin may drive: the ones on header J19 (the RISC-V
# core's JTAG, not fitted at the factory), free in Kiln OS. Any other pin is
# refused: on this board they are in use or not on a header.
PC_PINS="PB0 PB1 PB2 PB3"

# pc_field KEY FILE: the value of "KEY = value" in FILE, one per line, the
# first '#' starting a comment; empty when the key is absent. Data only.
pc_field() {
	sed -nE "s/^$1 *= *([^#]*).*/\1/p" "$2" | tail -n 1 |
		sed -E 's/[[:space:]]+$//'
}

# pc_parse FILE: reads the settings from FILE (data only, every value checked)
# and sets PIN/LEVEL (relay), BUTTON_PIN/BUTTON_LOW and LED_PIN/LED_LOW.
# BUTTON_PIN and LED_PIN may be empty ("not used"). Returns 1 with a message on
# stdout for anything else.
pc_parse() {
	[ -f "$1" ] && [ ! -L "$1" ] || { echo "power-control: no settings file"; return 1; }
	PIN=$(pc_field relay_pin "$1")
	LEVEL=$(pc_field relay_on_level "$1")
	BUTTON_PIN=$(pc_field button_pin "$1")
	BUTTON_LOW=$(pc_field button_active_low "$1")
	BUTTON_PULL=$(pc_field button_pull "$1")
	LED_PIN=$(pc_field led_pin "$1")
	LED_LOW=$(pc_field led_active_low "$1")

	case " $PC_PINS " in
	*" $PIN "*) ;;
	*) echo "power-control: relay_pin $PIN refused, use one of: $PC_PINS (header J19)"; return 1 ;;
	esac
	case "$LEVEL" in
	high | low) ;;
	*) echo "power-control: relay_on_level must be high or low"; return 1 ;;
	esac
	if [ -n "$BUTTON_PIN" ]; then
		case " $PC_PINS " in
		*" $BUTTON_PIN "*) ;;
		*) echo "power-control: button_pin $BUTTON_PIN refused, use one of: $PC_PINS"; return 1 ;;
		esac
	fi
	if [ -n "$LED_PIN" ]; then
		case " $PC_PINS " in
		*" $LED_PIN "*) ;;
		*) echo "power-control: led_pin $LED_PIN refused, use one of: $PC_PINS"; return 1 ;;
		esac
	fi
	# active_low: 1 (pressed / lit reads 1, the usual wiring) or 0. Defaults
	# when the line is absent: button 1 (external pull-up, pressed = low),
	# led 0 (indicator lit = high).
	[ -n "$BUTTON_LOW" ] || BUTTON_LOW=1
	# button_pull: the pin's internal pull, set by the watcher when it opens
	# the line (Kiln OS plugin API 1.29). Default up; none keeps the old
	# behaviour with an external resistor.
	[ -n "$BUTTON_PULL" ] || BUTTON_PULL=up
	[ -n "$LED_LOW" ] || LED_LOW=0
	case "$BUTTON_LOW" in 0 | 1) ;; *) echo "power-control: button_active_low must be 0 or 1"; return 1 ;; esac
	case "$BUTTON_PULL" in up | down | none) ;; *) echo "power-control: button_pull must be up, down or none"; return 1 ;; esac
	case "$LED_LOW" in 0 | 1) ;; *) echo "power-control: led_active_low must be 0 or 1"; return 1 ;; esac
	return 0
}

# pc_gpio PIN: the sysfs GPIO number of PIN: the base of the port's gpiochip
# (labelled GPB on 6.6, GPIOB on mainline) + the pin number; without such a
# chip, 32 per port from A (PB0 = 32, PB12 = 44).
pc_gpio() {
	_port=$(echo "$1" | cut -c2) _n=$(echo "$1" | cut -c3-)
	case "$_n" in '' | *[!0-9]*) return 1 ;; esac
	[ "$_n" -le 31 ] || return 1
	for _c in "$PC_SYS"/class/gpio/gpiochip*; do
		[ -f "$_c/label" ] || continue
		case "$(cat "$_c/label")" in
		"GP$_port" | "GPIO$_port") echo $(( $(cat "$_c/base") + _n )); return 0 ;;
		esac
	done
	case "$_port" in A) _i=0 ;; B) _i=1 ;; C) _i=2 ;; D) _i=3 ;; *) return 1 ;; esac
	echo $(( _i * 32 + _n ))
}

# pc_drive NUMBER high|low: exports the GPIO if needed and makes it an output
# at that level in one write (direction "high"/"low": no glitch).
pc_drive() {
	_g=$PC_SYS/class/gpio
	[ -d "$_g/gpio$1" ] || echo "$1" > "$_g/export" 2>/dev/null
	[ -d "$_g/gpio$1" ] || return 1
	echo "$2" > "$_g/gpio$1/direction"
}

pc_other() { [ "$1" = high ] && echo low || echo high; }

# pc_load: reads root's own power-control.conf (written by install/update).
pc_load() { pc_parse "$PC_CONF" >/dev/null; }

# pc_on [WHEN]: drive the relay pin to its "on" level, one log line.
pc_on() {
	pc_load || { echo "power-control: no valid power-control.conf, nothing done"; return 1; }
	_num=$(pc_gpio "$PIN") || { echo "power-control: no GPIO for $PIN"; return 1; }
	if pc_drive "$_num" "$LEVEL"; then
		echo "power-control: ${1:-start}: relay $PIN (gpio$_num) $LEVEL, kept on"
	else
		echo "power-control: ${1:-start}: could not drive relay $PIN (gpio$_num)"
		return 1
	fi
}

pc_poweroff_asked() {
	for _m in $PC_POWEROFF_MARKS; do [ -e "$_m" ] && return 0; done
	return 1
}

# pc_stop: on a power-off (a marker in /run), start a small waiter that drives
# the relay pin to the "off" level once /data is unmounted (or read-only), so
# the relay cuts mains after its own delay. On a reboot or an unknown stop the
# pin stays at "on": the reset releases it and the start drives it again.
#
# The fallback loop is deliberately short: Kiln OS kills every process about a
# second after the shutdown's SIGTERM, so a waiter that outlives the shutdown
# window is killed before it can drop the pin. kiln-power-relay used 600 x 0.1
# s = 60 s, longer than the ~10-20 s window, which is why its relay sometimes
# never cut mains (issue #98). Here the loop runs 300 x 0.02 s = ~6 s and then
# drops the pin anyway: it always fires inside the window, and the relay's own
# delay covers the rest of the shutdown.
pc_stop() {
	if ! pc_poweroff_asked; then
		echo "power-control: stop: reboot or unknown, relay pin left on"
		return 0
	fi
	pc_load || return 0
	_num=$(pc_gpio "$PIN") || return 0
	_off=$(pc_other "$LEVEL")
	# The waiter must hold nothing on /data open (that would keep it from
	# unmounting): its own copy in /run, cwd /, no output.
	_w=$PC_RUN/power-control-off.sh
	cat > "$_w" <<EOF
#!/bin/sh
trap '' TERM HUP INT
i=0
while [ \$i -lt 300 ]; do
	if ! grep -q ' /data ' "$PC_PROC/mounts" ||
		grep ' /data ' "$PC_PROC/mounts" | grep -q ' ro[ ,]'; then
		echo $_off > "$PC_SYS/class/gpio/gpio$_num/direction"
		exit 0
	fi
	sleep 0.02 2>/dev/null || sleep 1
	i=\$((i + 1))
done
echo $_off > "$PC_SYS/class/gpio/gpio$_num/direction"
EOF
	chmod 700 "$_w"
	# redirect the whole group: a pipe held by it would keep the stop waiting
	(cd / && exec setsid /bin/sh "$_w") </dev/null >/dev/null 2>&1 &
	echo "power-control: stop: power-off, relay $PIN goes $_off once /data is unmounted"
}

# pc_recovery_pin PIN LEVEL: our line in the recovery OS's pin list set to
# "PIN LEVEL"; pc_recovery_unpin: our line taken out. Other plugins' lines stay.
# The file goes when nothing is left in it. Root's, 0644, written whole.
pc_recovery_pin() {
	_f=$PC_RECOVERY_PINS
	[ -d "${_f%/*}" ] || return 0
	_t=$_f.new.$$
	{ [ -f "$_f" ] && [ ! -L "$_f" ] && grep -v '# power-control$' "$_f"
	  [ -n "$1" ] && echo "$1 $2 # power-control"; } > "$_t"
	if grep -q '^[[:space:]]*[^#[:space:]]' "$_t"; then
		chmod 644 "$_t" && mv -f "$_t" "$_f"
	else
		rm -f "$_t" "$_f"
	fi
}

pc_recovery_unpin() { pc_recovery_pin "" ""; }

# pc_boot_scripts: copy the boot scripts from root's copy into place.
pc_boot_scripts() {
	_pr=${PC_HOME%/*}
	mkdir -p "$_pr/init.d" "$_pr/init.d-early"
	cp ./init.d/S50power-control "$_pr/init.d/S50power-control"
	cp ./init.d-early/S05power-control "$_pr/init.d-early/S05power-control"
	chmod 755 "$_pr/init.d/S50power-control" "$_pr/init.d-early/S05power-control"
}
