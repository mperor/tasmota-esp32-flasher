# Tasmota ESP32 flasher

A small command-line tool that installs [Tasmota](https://github.com/arendst/Tasmota)
on an ESP32 board over USB. It is meant for boards that fail in the web installer: it
retries at lower speeds, detects the chip and picks the matching firmware.

Supported chips: ESP32 (including single-core), S2, S3, C2, C3, C5, C6 and C61, with at
least 4 MB of flash.

## Setup

Requires Python 3.10 or newer.

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Linux and macOS:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The commands below say `python` for short. Use the same `.venv` path as above.

## Flashing

Close the web installer, Arduino IDE and any serial monitor first. Disconnect everything
wired to the board's pins.

```
python flash.py ports
python flash.py info --port COM5
python flash.py flash --port COM5
```

You can leave out `--port` when only one USB serial device is connected. `flash` asks for
confirmation before it writes. Add `--erase` to wipe the whole flash first, including any
saved settings.

If the port is missing or cannot be opened on Windows, the USB driver may be the cause. For
boards with a CP210x USB chip, installing **CP210x Windows Drivers** (v6.7.6) from the
[Silicon Labs download page](https://www.silabs.com/software-and-tools/usb-to-uart-bridge-vcp-drivers)
fixed the port connection on our board.

If the board does not respond, put it into download mode: hold **BOOT**, tap **EN**, then
release **BOOT**.

If it still fails with `Wrong boot mode detected (0x13)`, hold **BOOT** before starting the
command and keep holding it until the command finishes, without touching **EN**. `esptool`
resets the board when it connects, which can cancel download mode set by hand.

### Tested hardware

- Board: 30-pin ESP32 DevKit V1 style (DOIT-compatible pinout) with micro-USB and **BOOT**
  and **EN** buttons, plugged into a screw terminal adapter
- Chip: ESP32-D0WD-V3 (revision 3.1), 4 MB of flash
- USB chip: CP210x
- Software: Tasmota 16.1.0 (`tasmota32`), flashed from Windows 11

This board needed **BOOT** held as above, and `flash` worked without `--erase`.

## Wi-Fi

Press **EN** once after flashing, then use either method. Most ESP32 chips only support
2.4 GHz networks.

- Over USB: run `python flash.py wifi`. The password is not displayed or saved on the
  computer.
- By phone: join the `tasmota-XXXXXX` network and open <http://192.168.4.1>.

`python flash.py monitor` shows the board's log, including its IP address.

### Moving the board to another network

The firmware stays as it is; only the Wi-Fi settings change. By default, a board that cannot
find its saved network keeps searching and does not open the `tasmota-XXXXXX` network again,
so prepare it before you move it.

**Recommended: add a second network.** Open the board's IP address in a browser, go to
**Configuration → WiFi** and enter the other network as **AP2**. The board then works in both
places and keeps all its settings.

If you do not know the other network's password, enter `Reset 1` in the Tasmota console
instead. This restores the default settings, including pins and MQTT, and the
`tasmota-XXXXXX` network appears again for setup.

If the board has already been moved, either:

- run `python flash.py wifi` over USB, which replaces the first saved network, or
- switch the power off and on 7 times, less than 10 seconds apart, and then leave it on.
  This also restores the default settings.

The board gets a different IP address on each network. If you use MQTT, check that its server
is reachable from the new network.

## Customization

Tasmota on ESP32 can serve your own pages, written in HTML and its built-in Berry scripting
language. The `switcher` folder is an example with three pages, installed together. They need
no other server and load nothing from the internet.

### Online Switcher

One button for relay 1 at `/switcher`. Based on
[mperor/online-switcher](https://github.com/mperor/online-switcher), originally written for
a Raspberry Pi.

| Off | On |
|---|---|
| ![Switcher page, relay off](docs/switcher-off.png) | ![Switcher page, relay on](docs/switcher-on.png) |

### Humidity Temperature System

DHT11 temperature and humidity with a 24-hour chart at `/climate`. Based on
[mperor/hum-temp-system](https://github.com/mperor/hum-temp-system).

<img src="docs/climate.png" alt="Climate page with a chart" width="600">

The preview shows sample data.

### Online Color

A color wheel, a brightness slider and a power button for an RGB LED at `/color`. The page background follows
the LED. Choosing a color turns the LED on and stops a running `Scheme` effect.

<img src="docs/color.png" alt="Color wheel page with a blue light" width="400">

### Installing the pages

Example wiring, done with the USB cable unplugged:

| Module | Pin | Board |
|---|---|---|
| DHT11 | VCC / DATA / GND | 3V3 / D4 / GND |
| 5 V relay module | Vcc / In1 / Gnd | VIN / D26 / GND |
| RGB LED module (common anode, with resistors) | V / R / G / B | 3V3 / D25 / D33 / D32 |

On this LED module `G` is green, not ground. GPIO34, 35, 36 and 39 are inputs only and cannot
drive an LED.

Never connect mains voltage to a bare relay module.

1. In **Configuration → Module**, set GPIO4 to `DHT11` and GPIO26 to `Relay` 1. If the relay
   works the wrong way round, use `Relay_i` instead. For the LED, set GPIO25, GPIO33 and
   GPIO32 to `PWM_i` 1, 2 and 3 (`PWM` for a common cathode LED).
2. In **Tools → Manage File system** (**Consoles** in some versions), upload `autoexec.be`,
   `switcher.html`, `climate.html` and `color.html`. If the board already has its own
   `autoexec.be`, merge the two files instead of overwriting it.
3. Restart the board and open `http://<board IP>/switcher`, `/climate` or `/color`.
   The pages also have buttons on the Tasmota main page.

The board saves a measurement every 5 minutes and keeps the last 24 hours in memory, so a
restart clears the chart. Saving starts once the board has got the time from the internet.

Anyone on the same network can use the relay and the LED unless you set a web admin password in
**Configuration → Other**. Do not expose the board directly to the internet.

## Tests

```
python -m unittest -v
```

## License

[MIT](LICENSE). Tasmota itself is downloaded separately and has its own license.
