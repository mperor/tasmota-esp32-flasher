#!/usr/bin/env python3
"""Flash Tasmota onto an ESP32 board over USB.

Commands:
  ports     list serial ports
  info      identify the connected chip (read-only)
  download  fetch the matching Tasmota factory image (no board needed with --chip)
  flash     identify, download, optionally erase, then write Tasmota
  wifi      send Wi-Fi credentials to a flashed board over serial
  monitor   print the board's serial output
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

RELEASE_URL = "https://github.com/arendst/Tasmota/releases/latest/download"
FIRMWARE_DIR = Path(__file__).resolve().parent / "firmware"
CONSOLE_BAUD = 115200
IMAGE_MAGIC = 0xE9

# Tried in order. Lower speeds and the ROM loader (--no-stub) are slower, but
# survive poor cables and unstable USB-UART bridges.
ATTEMPTS = (
    ("115200 baud", ["--baud", "115200"]),
    ("57600 baud", ["--baud", "57600"]),
    ("115200 baud, no stub", ["--baud", "115200", "--no-stub"]),
)

BOOT_HELP = """\
Put the board into download mode:
  1. Hold BOOT (may be labelled IO0 or FLASH).
  2. Tap EN (may be labelled RST).
  3. Release BOOT after about a second.
No EN button? Unplug USB, hold BOOT, plug USB back in, release BOOT."""


@dataclass(frozen=True)
class Target:
    firmware: str
    bootloader_offset: int  # where the first image header sits in the file
    image_chip_id: int  # chip id stored in that header


TARGETS = {
    "esp32": Target("tasmota32.factory.bin", 0x1000, 0),
    "esp32solo1": Target("tasmota32solo1.factory.bin", 0x1000, 0),
    "esp32s2": Target("tasmota32s2.factory.bin", 0x1000, 2),
    "esp32s3": Target("tasmota32s3.factory.bin", 0x0, 9),
    "esp32c2": Target("tasmota32c2.factory.bin", 0x0, 12),
    "esp32c3": Target("tasmota32c3.factory.bin", 0x0, 5),
    "esp32c5": Target("tasmota32c5.factory.bin", 0x2000, 23),
    "esp32c6": Target("tasmota32c6.factory.bin", 0x0, 13),
    "esp32c61": Target("tasmota32c61.factory.bin", 0x0, 20),
}


class FlashError(Exception):
    """An expected failure, reported without a traceback."""


# --- chip detection ---------------------------------------------------------


def parse_chip(output: str) -> str:
    """Return the TARGETS key for the chip named in esptool output."""
    family = re.search(r"^Connected to (\S+) on ", output, re.MULTILINE)
    if not family:
        raise FlashError("Could not read the chip type from esptool output.")
    name = family.group(1)
    key = name.lower().replace("-", "")
    # Single-core ESP32 chips need their own build.
    if key == "esp32" and re.search(r"^Chip type:\s*ESP32-S0WD", output, re.MULTILINE):
        key = "esp32solo1"
    if key not in TARGETS:
        raise FlashError(
            f"{name} is not supported here. Supported: {', '.join(TARGETS)}."
        )
    return key


def parse_flash_mb(output: str) -> float | None:
    match = re.search(r"Detected flash size:\s*(\d+)(KB|MB)", output)
    if not match:
        return None
    size = int(match.group(1))
    return size if match.group(2) == "MB" else size / 1024


# --- esptool ----------------------------------------------------------------


def run_esptool(port: str, options: list[str], command: list[str]) -> tuple[int, str]:
    """Run esptool, echoing its output live, and return (exit code, output)."""
    cmd = [sys.executable, "-m", "esptool", "--port", port, *options, *command]
    print("$ " + " ".join(cmd[1:]), flush=True)
    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    lines = []
    for line in process.stdout:
        print(line, end="", flush=True)
        lines.append(line)
    return process.wait(), "".join(lines)


def esptool_with_retries(port: str, command: list[str], last: bool = True) -> str:
    """Run an esptool command, retrying with safer settings.

    Unless this is the last step, the chip stays in the bootloader so that the
    BOOT button is not needed again before the next step.
    """
    after = ["--after", "hard-reset" if last else "no-reset"]
    for number, (label, options) in enumerate(ATTEMPTS, start=1):
        print(f"\n[{command[0]}] attempt {number}/{len(ATTEMPTS)}: {label}")
        code, output = run_esptool(port, [*options, *after], command)
        if code == 0:
            return output
        lowered = output.lower()
        if "no module named esptool" in lowered:
            raise FlashError("esptool is missing. Run: pip install -r requirements.txt")
        if "could not open" in lowered or "port is busy" in lowered:
            raise FlashError(
                f"Cannot open {port}. Close the web installer, Arduino IDE and any "
                "serial monitor, then check the port with: python flash.py ports"
            )
        if number < len(ATTEMPTS):
            if sys.stdin.isatty():
                print("\n" + BOOT_HELP)
                input("Press Enter to retry...")
    print("\n" + BOOT_HELP)
    raise FlashError(
        f"{command[0]} failed after {len(ATTEMPTS)} attempts. Try another USB data "
        "cable and a port directly on the computer, and disconnect everything "
        "wired to the board's pins."
    )


# --- firmware ---------------------------------------------------------------


def verify_image(path: Path, chip: str) -> None:
    """Check that path is a factory image built for chip."""
    target = TARGETS[chip]
    with path.open("rb") as file:
        file.seek(target.bootloader_offset)
        header = file.read(24)
    if len(header) < 24 or header[0] != IMAGE_MAGIC:
        raise FlashError(f"{path.name} is not a factory image for {chip}.")
    chip_id = int.from_bytes(header[12:14], "little")
    if chip_id != target.image_chip_id:
        raise FlashError(f"{path.name} was built for a different chip than {chip}.")


def download_firmware(chip: str, refresh: bool = False) -> Path:
    name = TARGETS[chip].firmware
    path = FIRMWARE_DIR / name
    if path.exists() and not refresh:
        print(f"Using cached {path} (--refresh downloads it again)")
    else:
        FIRMWARE_DIR.mkdir(exist_ok=True)
        partial = path.with_name(name + ".part")
        url = f"{RELEASE_URL}/{name}"
        print(f"Downloading {url}")
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                expected = response.headers.get("Content-Length")
                with partial.open("wb") as file:
                    shutil.copyfileobj(response, file)
            if expected and partial.stat().st_size != int(expected):
                raise FlashError("The download was cut short. Try again.")
            partial.replace(path)
        except OSError as error:  # URLError and timeouts are OSErrors
            raise FlashError(f"Download failed: {error}") from error
        finally:
            partial.unlink(missing_ok=True)
    verify_image(path, chip)
    print(f"Firmware OK: {path} ({path.stat().st_size / 1024:.0f} KB)")
    return path


# --- serial -----------------------------------------------------------------


def serial_ports() -> list:
    from serial.tools import list_ports

    return sorted(list_ports.comports(), key=lambda port: port.device)


def resolve_port(requested: str | None) -> str:
    if requested:
        return requested
    ports = [port for port in serial_ports() if port.vid is not None]
    if len(ports) == 1:
        print(f"Using {ports[0].device} ({ports[0].description})")
        return ports[0].device
    if not ports:
        raise FlashError(
            "No USB serial port found. Use a USB data cable, and install the CP210x "
            "or CH340 driver if the board needs one."
        )
    names = ", ".join(port.device for port in ports)
    raise FlashError(f"Several USB serial ports found ({names}). Choose one with --port.")


def open_console(port: str):
    import serial

    console = serial.Serial()
    console.port = port
    console.baudrate = CONSOLE_BAUD
    console.timeout = 0.5
    # Keep the auto-reset lines released so that opening the port does not hold
    # the board in reset or download mode.
    console.dtr = False
    console.rts = False
    try:
        console.open()
    except serial.SerialException as error:
        raise FlashError(f"Cannot open {port}: {error}") from error
    return console


def wifi_command(ssid: str, password: str) -> str:
    """Build the Tasmota command that stores both values with one restart."""
    for label, value in (("SSID", ssid), ("password", password)):
        if any(char in value for char in ";\r\n"):
            raise FlashError(
                f"The {label} contains a character this command cannot send. Use the "
                "tasmota-XXXXXX access point and http://192.168.4.1 instead."
            )
    if not ssid:
        raise FlashError("The SSID is empty.")
    if len(password) < 8:
        raise FlashError("The Wi-Fi password must have at least 8 characters.")
    return f"Backlog SSID1 {ssid}; Password1 {password}"


# --- commands ---------------------------------------------------------------


def cmd_ports(_args) -> None:
    ports = serial_ports()
    if not ports:
        print("No serial ports found.")
    for port in ports:
        kind = "USB" if port.vid is not None else "other"
        print(f"{port.device:<16}{kind:<8}{port.description}")


def identify(port: str, last: bool = True) -> str:
    output = esptool_with_retries(port, ["flash-id"], last)
    chip = parse_chip(output)
    flash_mb = parse_flash_mb(output)
    size = f"{flash_mb:g} MB" if flash_mb else "unknown"
    print(f"\nChip: {chip}, flash: {size}, firmware: {TARGETS[chip].firmware}")
    if flash_mb and flash_mb < 4:
        raise FlashError("Tasmota for ESP32 needs at least 4 MB of flash.")
    return chip


def cmd_info(args) -> None:
    identify(resolve_port(args.port))


def cmd_download(args) -> None:
    chip = args.chip or identify(resolve_port(args.port))
    download_firmware(chip, args.refresh)


def cmd_flash(args) -> None:
    port = resolve_port(args.port)
    chip = identify(port, last=False)
    if args.firmware:
        image = args.firmware
        if not image.is_file():
            raise FlashError(f"File not found: {image}")
        verify_image(image, chip)
    else:
        image = download_firmware(chip, args.refresh)

    action = "ERASE ALL FLASH and write" if args.erase else "Overwrite the firmware with"
    print(f"\n{action} {image.name} on {port} ({chip}).")
    if not args.yes:
        if not sys.stdin.isatty():
            raise FlashError("Confirmation needed: run it in a terminal or pass --yes.")
        if input("Type 'yes' to continue: ").strip().lower() != "yes":
            raise FlashError("Cancelled. Nothing was written.")

    if args.erase:
        esptool_with_retries(port, ["erase-flash"], last=False)
    esptool_with_retries(port, ["write-flash", "0x0", str(image)])
    print(
        "\nDone. Press EN (RST) once, then either run 'python flash.py wifi' or join "
        "the tasmota-XXXXXX network and open http://192.168.4.1"
    )


def cmd_wifi(args) -> None:
    if not sys.stdin.isatty():
        raise FlashError("Run this yourself in a terminal: it asks for a password.")
    port = resolve_port(args.port)
    ssid = input("Wi-Fi name (2.4 GHz): ")
    command = wifi_command(ssid, getpass.getpass("Wi-Fi password (hidden): "))
    with open_console(port) as console:
        time.sleep(1)
        console.reset_input_buffer()
        console.write((command + "\n").encode("utf-8"))
        console.flush()
    print("Sent. The board restarts; run 'python flash.py monitor' to see its IP address.")


def cmd_monitor(args) -> None:
    port = resolve_port(args.port)
    deadline = time.monotonic() + args.seconds if args.seconds else None
    print(f"Reading {port} at {CONSOLE_BAUD} baud. Ctrl+C stops.")
    with open_console(port) as console:
        while deadline is None or time.monotonic() < deadline:
            line = console.readline()
            if line:
                print(line.decode("utf-8", errors="replace").rstrip(), flush=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler, port: bool = True) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        sub.set_defaults(handler=handler)
        if port:
            sub.add_argument("--port", help="e.g. COM5 or /dev/ttyUSB0")
        return sub

    add("ports", cmd_ports, port=False)
    add("info", cmd_info)

    download = add("download", cmd_download)
    download.add_argument("--chip", choices=TARGETS, help="skip chip detection")
    download.add_argument("--refresh", action="store_true", help="ignore the cached file")

    flash = add("flash", cmd_flash)
    flash.add_argument("--erase", action="store_true", help="erase all flash first")
    flash.add_argument("--firmware", type=Path, help="use a local factory image")
    flash.add_argument("--refresh", action="store_true", help="ignore the cached file")
    flash.add_argument("--yes", action="store_true", help="skip the confirmation")

    add("wifi", cmd_wifi)
    monitor = add("monitor", cmd_monitor)
    monitor.add_argument("--seconds", type=float, help="stop after this many seconds")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Avoid crashes on characters that a redirected Windows console cannot encode.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        args.handler(args)
    except FlashError as error:
        print(f"\nError: {error}", file=sys.stderr)
        return 1
    except ModuleNotFoundError as error:
        print(f"\nError: {error}. Run: pip install -r requirements.txt", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
