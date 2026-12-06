import os
import socket
import subprocess
import sys
import time
from pathlib import Path

PROGRAMS = (
    "synth_emote.py",
    "swimcontroller.py",
    "dashboard.py",
)


def stop_processes(processes):
    for name, process in reversed(processes):
        if process.poll() is None:
            print(f"Stopping {name}...")
            process.terminate()

    for name, process in reversed(processes):
        if process.poll() is None:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                print(f"{name} did not stop cleanly; killing it.")
                process.kill()
                process.wait()


def main():
    root = Path(__file__).resolve().parent
    processes = []
    emote_port = int(os.environ.get("EMOTE_PORT", "5000"))

    with socket.socket() as port_check:
        try:
            port_check.bind(("127.0.0.1", emote_port))
        except OSError as error:
            raise RuntimeError(
                f"Local webcam app port {emote_port} is already in use. "
                "On macOS, disable AirPlay Receiver to free port 5000, or set "
                "EMOTE_PORT to a free port."
            ) from error

    try:
        for program in PROGRAMS:
            path = root / program
            process = subprocess.Popen([sys.executable, "-u", str(path)], cwd=root)
            processes.append((program, process))
            print(f"Started {program} (PID {process.pid})")
            time.sleep(0.5)
            if process.poll() is not None:
                raise RuntimeError(
                    f"{program} exited during startup with code {process.returncode}"
                )

        print("\nAll biofeedback programs are running. Press Ctrl+C to stop them.")
        while True:
            for name, process in processes:
                return_code = process.poll()
                if return_code is not None:
                    raise RuntimeError(
                        f"{name} exited with code {return_code}; stopping the other programs."
                    )
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping biofeedback programs...")
    finally:
        stop_processes(processes)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        print(f"Startup error: {error}", file=sys.stderr)
        sys.exit(1)
