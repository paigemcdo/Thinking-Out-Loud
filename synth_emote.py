import json
import os
import socket
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.error
import urllib.request

import synth

EMOTE_PORT = int(os.environ.get("EMOTE_PORT", "5000"))
EMOTE_URL = f"http://127.0.0.1:{EMOTE_PORT}/emote"
EMOTE_WEB_DIR = Path(__file__).resolve().parent / "emote_webcam"
EMOTE_POLL_INTERVAL = 0.5
EMOTE_TIMEOUT_SECONDS = 2

latest_emote = {
    "time": None,
    "bpm": None,
    "expression": None,
    "confidence": None,
}
emote_data_lock = threading.Lock()

synth.shared_state.update({
    "emote_connected": False,
    "expression": None,
    "confidence": None,
})


class EmoteRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(EMOTE_WEB_DIR), **kwargs)

    def do_GET(self):
        if self.path.partition("?")[0] == "/emote":
            with emote_data_lock:
                body = json.dumps(latest_emote).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        super().do_GET()

    def do_POST(self):
        if self.path.partition("?")[0] != "/emote":
            self.send_error(404)
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400, "Invalid content length")
            return
        if not 0 < content_length <= 64 * 1024:
            self.send_error(400, "Invalid request size")
            return

        try:
            data = json.loads(self.rfile.read(content_length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_error(400, "Invalid JSON")
            return

        if not isinstance(data, dict):
            self.send_error(400, "Expected a JSON object")
            return

        with emote_data_lock:
            latest_emote.update(data)

        self.send_response(204)
        self.end_headers()


def emote_worker(emote_url=EMOTE_URL):
    last_error = None
    while True:
        try:
            with urllib.request.urlopen(
                emote_url, timeout=EMOTE_TIMEOUT_SECONDS
            ) as response:
                data = json.load(response)

            if not isinstance(data, dict):
                raise ValueError("Emote endpoint returned a non-object response")

            last_error = None
            try:
                timestamp = float(data.get("time"))
                timestamp_seconds = (
                    timestamp / 1000
                    if timestamp > 100_000_000_000
                    else timestamp
                )
                age_seconds = time.time() - timestamp_seconds
                is_fresh = -5 <= age_seconds <= 5
            except (TypeError, ValueError):
                is_fresh = False

            try:
                bpm = float(data["bpm"])
                is_valid_bpm = synth.MIN_VALID_BPM <= bpm <= synth.MAX_VALID_BPM
            except (KeyError, TypeError, ValueError):
                bpm = None
                is_valid_bpm = False

            with synth.state_lock:
                synth.shared_state["emote_connected"] = is_fresh and is_valid_bpm
                synth.shared_state["expression"] = (
                    data.get("expression") if is_fresh else None
                )
                synth.shared_state["confidence"] = (
                    data.get("confidence") if is_fresh else None
                )
                if is_fresh and is_valid_bpm:
                    synth.shared_state["bpm"] = bpm

        except (
            urllib.error.URLError,
            TimeoutError,
            KeyError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            with synth.state_lock:
                synth.shared_state["emote_connected"] = False
                synth.shared_state["expression"] = None
                synth.shared_state["confidence"] = None
            error_message = str(error)
            if error_message != last_error:
                print(f"\n[EMOTE] Unable to read Emote data: {error_message}")
                last_error = error_message

        time.sleep(EMOTE_POLL_INTERVAL)


def main():
    out_dev, synth.SYNTH_SR = synth.find_output_device()
    server = ThreadingHTTPServer(("127.0.0.1", EMOTE_PORT), EmoteRequestHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    app_url = f"http://127.0.0.1:{server.server_port}/"
    emote_url = f"http://127.0.0.1:{server.server_port}/emote"
    threading.Thread(
        target=emote_worker, args=(emote_url,), daemon=True
    ).start()
    threading.Thread(target=synth.muse_worker, daemon=True).start()

    telemetry_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    webbrowser.open(app_url)

    print(
        f"Starting Emote/Muse Biofeedback Synthesizer on output "
        f"[{out_dev}] @ {synth.SYNTH_SR}Hz (Ctrl+C to quit)...\n"
        f"Local webcam app: {app_url}"
    )
    try:
        with synth.sd.OutputStream(
            device=out_dev,
            channels=1,
            samplerate=synth.SYNTH_SR,
            blocksize=1024,
            callback=synth.synth_callback,
        ):
            while True:
                with synth.state_lock:
                    payload = {
                        "bpm": synth.shared_state["bpm"],
                        "emote_connected": synth.shared_state["emote_connected"],
                        "muse_connected": synth.shared_state["muse_connected"],
                        "powers": synth.shared_state["powers"].copy(),
                        "last_blink_time": synth.shared_state["last_blink_time"],
                        "expression": synth.shared_state["expression"],
                        "confidence": synth.shared_state["confidence"],
                    }

                telemetry_socket.sendto(
                    json.dumps(payload).encode("utf-8"),
                    (synth.UDP_IP, synth.UDP_PORT),
                )

                emote = "LIVE" if payload["emote_connected"] else "WAIT"
                muse = "LIVE" if payload["muse_connected"] else "WAIT"
                expression = payload["expression"] or "--"
                print(
                    f"\r[EMOTE:{emote} | MUSE:{muse}] "
                    f"BPM:{payload['bpm']:5.1f} | Mood:{expression}",
                    end="",
                    flush=True,
                )
                time.sleep(0.25)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        telemetry_socket.close()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
