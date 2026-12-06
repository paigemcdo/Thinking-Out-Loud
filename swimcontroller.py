import json
import os
import time
import urllib.error
import urllib.request

import serial
from serial.tools import list_ports

BAUD_RATE = 1000000
RECONNECT_INTERVAL = 2
EMOTE_PORT = int(os.environ.get("EMOTE_PORT", "5000"))
EMOTE_URL = f"http://127.0.0.1:{EMOTE_PORT}/emote"

expression_commands = {
    "neutral": "N",
    "happy": "H",
    "sad": "S",
    "angry": "A",
    "surprised": "U",
    "fearful": "F",
    "disgusted": "D"
}


def find_teensy_port():
    configured_port = os.environ.get("SWIM_SERIAL_PORT")
    if configured_port:
        return configured_port

    ports = list(list_ports.comports())
    for port in ports:
        if port.vid == 0x16C0 or "teensy" in port.description.lower():
            return port.device

    for port in ports:
        if "usbmodem" in port.device.lower():
            return port.device
    return None


def main():
    teensy = None
    teensy_port = None
    last_command = None

    try:
        while True:
            if teensy is None:
                teensy_port = find_teensy_port()
                if teensy_port is None:
                    print("Waiting for Teensy serial port...")
                    time.sleep(RECONNECT_INTERVAL)
                    continue

                try:
                    teensy = serial.Serial(teensy_port, BAUD_RATE, timeout=1)
                    time.sleep(2)
                    print("Connected to Teensy on", teensy_port)
                except serial.SerialException as error:
                    print(f"Could not open {teensy_port}: {error}")
                    time.sleep(RECONNECT_INTERVAL)
                    continue

            try:
                # Retrieve data from the Python server
                with urllib.request.urlopen(EMOTE_URL, timeout=2) as response:
                    data = json.load(response)

                expression = data.get("expression")
                confidence = data.get("confidence")
                timestamp = data.get("time")

                # Ignore old or missing measurements
                if timestamp is None or (
                    time.time() * 1000 - timestamp > 5000
                ):
                    last_command = None
                    time.sleep(1)
                    continue

                command = expression_commands.get(expression)

                # Only send when expression changes
                if command and command != last_command:
                    teensy.write(command.encode("ascii"))

                    print(
                        "Expression:", expression,
                        "| Score:", confidence,
                        "| Sent:", command
                    )

                    last_command = command

            except (urllib.error.URLError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                print("Error:", error)
            except (serial.SerialException, OSError) as error:
                print("Teensy disconnected:", error)
                teensy.close()
                teensy = None
                last_command = None

            time.sleep(1)
    finally:
        if teensy is not None:
            teensy.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopping SWIM controller")
