"""Tests that need neither a board nor a network connection."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import flash


def make_image(folder: str, chip: str) -> Path:
    target = flash.TARGETS[chip]
    header = bytearray(24)
    header[0] = flash.IMAGE_MAGIC
    header[12:14] = target.image_chip_id.to_bytes(2, "little")
    path = Path(folder) / target.firmware
    path.write_bytes(b"\xff" * target.bootloader_offset + bytes(header))
    return path


class ParseTests(unittest.TestCase):
    def test_chip_names(self):
        cases = [
            ("ESP32", "ESP32-D0WD-V3 (revision v3.1)", "esp32"),
            ("ESP32", "ESP32-PICO-D4 (revision v1.1)", "esp32"),
            ("ESP32", "ESP32-S0WD (revision v1.0)", "esp32solo1"),
            ("ESP32-S2", "ESP32-S2FNR2 (revision v1.0)", "esp32s2"),
            ("ESP32-S3", "ESP32-S3 (QFN56) (revision v0.2)", "esp32s3"),
            ("ESP32-C61", "ESP32-C61 (revision v1.0)", "esp32c61"),
        ]
        for family, name, expected in cases:
            with self.subTest(name):
                output = f"Connected to {family} on COM5:\nChip type:          {name}\n"
                self.assertEqual(flash.parse_chip(output), expected)

    def test_unsupported_and_missing_chip(self):
        for output in ("Connected to ESP32-H2 on COM5:", "Connected to ESP8266 on COM5:", ""):
            with self.subTest(output), self.assertRaises(flash.FlashError):
                flash.parse_chip(output)

    def test_flash_size(self):
        self.assertEqual(flash.parse_flash_mb("Detected flash size: 4MB"), 4)
        self.assertEqual(flash.parse_flash_mb("Detected flash size: 512KB"), 0.5)
        self.assertIsNone(flash.parse_flash_mb("Detected flash size: Unknown"))


class ImageTests(unittest.TestCase):
    def test_accepts_matching_image_and_rejects_others(self):
        with tempfile.TemporaryDirectory() as folder:
            image = make_image(folder, "esp32s3")
            flash.verify_image(image, "esp32s3")
            for chip in ("esp32", "esp32c3"):
                with self.subTest(chip), self.assertRaises(flash.FlashError):
                    flash.verify_image(image, chip)


class WifiTests(unittest.TestCase):
    def test_command(self):
        self.assertEqual(
            flash.wifi_command("Home Net", "example-pass"),
            "Backlog SSID1 Home Net; Password1 example-pass",
        )

    def test_rejects_unsafe_values(self):
        for ssid, password in (("a;b", "12345678"), ("a", "1234;5678"), ("", "12345678"), ("a", "short")):
            with self.subTest(ssid=ssid), self.assertRaises(flash.FlashError):
                flash.wifi_command(ssid, password)


class RetryTests(unittest.TestCase):
    def test_retries_then_succeeds(self):
        results = [(2, "Timed out waiting for packet header"), (0, "ok")]
        with mock.patch.object(flash, "run_esptool", side_effect=results) as run, \
                mock.patch.object(flash.sys.stdin, "isatty", return_value=False):
            self.assertEqual(flash.esptool_with_retries("COM5", ["erase-flash"]), "ok")
        self.assertEqual(run.call_args_list[1].args[1], ["--baud", "57600", "--after", "hard-reset"])

    def test_busy_port_fails_immediately(self):
        result = (2, "Could not open COM5, the port is busy or doesn't exist.")
        with mock.patch.object(flash, "run_esptool", return_value=result) as run:
            with self.assertRaises(flash.FlashError):
                flash.esptool_with_retries("COM5", ["flash-id"])
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
