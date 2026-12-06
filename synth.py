from collections import deque
import json
import socket
import threading
import time
import numpy as np
import serial
import sounddevice as sd
from scipy.signal import butter, sosfiltfilt, decimate
import mne
from scipy.io import wavfile

# Set to "muse_sample.wav" for offline testing, or None for live hardware
SIMULATION_FILE = ''
mne.set_log_level('ERROR')

# ==========================================
# CONFIGURATION
# ==========================================
ESP32_PORT = '/dev/cu.usbserial-0001'
ESP32_BAUD = 115200
MUSE_DEVICE_SUBSTRING = "usb uac"

UDP_IP = "127.0.0.1"
UDP_PORT = 5005

RAW_SR = 48000
EEG_SR = 250
WINDOW_SECONDS = 2.0
SYNTH_SR = 44100

# --- BLINK TUNING PARAMETERS ---
# Blink spikes must exceed BOTH this z-score (in the 1-10 Hz blink band) AND the minimum amplitude floor.
BLINK_Z_THRESHOLD = 4.5      # Lower = more sensitive (try 3.8 - 5.5)
BLINK_MIN_AMP = 0.015        # Prevents tiny static noise from triggering drums
BLINK_COOLDOWN_SEC = 0.40    # Minimum time between drum hits

# --- HEART RATE SANITY BOUNDS ---
MIN_VALID_BPM = 35.0
MAX_VALID_BPM = 160.0
DEFAULT_BPM = 70.0
MAX_SINGLE_JUMP = 25.0       # Reject sudden single-beat double-counts (e.g., 70 -> 140)

BAND_NOTES = {
    "Delta": 130.81,  # C3
    "Theta": 146.83,  # D3
    "Alpha": 164.81,  # E3
    "Beta":  196.00,  # G3
    "Gamma": 220.00,  # A3
}

BANDS = {
    "Delta": (0.5, 4.0),
    "Theta": (4.0, 8.0),
    "Alpha": (8.0, 12.0),
    "Beta":  (12.0, 30.0),
    "Gamma": (30.0, 50.0),
}

# Precompute 1-10 Hz bandpass filter for clean eye-blink isolation
BLINK_SOS = butter(3, [1.0, 10.0], btype='bandpass', fs=EEG_SR, output='sos')

# ==========================================
# SHARED BIO-STATE
# ==========================================
state_lock = threading.Lock()
shared_state = {
    "bpm": DEFAULT_BPM,
    "esp_connected": False,
    "muse_connected": False,
    "powers": {b: 0.2 for b in BANDS},
    "blink_trigger": False,
    "last_blink_time": 0.0,
    "last_blink_z": 0.0,
}

# ==========================================
# THREAD 1: ESP32 HEART RATE READER (NORMALIZED)
# ==========================================
def heartbeat_worker():
    bpm_window = deque(maxlen=5)
    last_good_bpm = DEFAULT_BPM

    while True:
        try:
            ser = serial.Serial(ESP32_PORT, ESP32_BAUD, timeout=1)
            time.sleep(1.5)
            ser.reset_input_buffer()
            with state_lock:
                shared_state["esp_connected"] = True
            print(f"\n[ESP32] Connected on {ESP32_PORT}")

            while True:
                raw_line = ser.readline()
                if not raw_line:
                    continue
                line = raw_line.decode('utf-8', errors='ignore').strip()
                parts = line.split(',')
                if len(parts) == 2:
                    try:
                        raw_bpm = float(parts[0].strip())

                        # 1. Reject out-of-range spikes (<35 or >160 BPM)
                        if not (MIN_VALID_BPM <= raw_bpm <= MAX_VALID_BPM):
                            continue

                        # 2. Reject impossible single-frame double-beats once locked on
                        if len(bpm_window) >= 3 and abs(raw_bpm - last_good_bpm) > MAX_SINGLE_JUMP:
                            continue

                        # 3. Use rolling median of recent valid beats for smooth normalization
                        bpm_window.append(raw_bpm)
                        clean_bpm = float(np.median(bpm_window))
                        last_good_bpm = clean_bpm

                        with state_lock:
                            shared_state["bpm"] = clean_bpm

                    except ValueError:
                        continue

        except (serial.SerialException, OSError):
            with state_lock:
                shared_state["esp_connected"] = False
                # Keep last_good_bpm if we had one, otherwise fall back to 70.0
                shared_state["bpm"] = last_good_bpm
            time.sleep(1.5)

# ==========================================
# THREAD 2: MUSE EEG + BAND-ISOLATED BLINK DETECTOR
# ==========================================
def find_muse_device():
    while True:
        for idx, dev in enumerate(sd.query_devices()):
            if dev['max_input_channels'] > 0 and MUSE_DEVICE_SUBSTRING in dev['name'].lower():
                return idx
        time.sleep(1.5)

def find_output_device():
    default_out = sd.default.device[1] # 0 is usually my airpods, 1 is speakers
    if default_out is not None and default_out >= 0:
        dev = sd.query_devices(default_out)
        if dev['max_output_channels'] > 0:
            return default_out, int(dev['default_samplerate'])

    for idx, dev in enumerate(sd.query_devices()):
        if dev['max_output_channels'] > 0:
            return idx, int(dev['default_samplerate'])
    raise RuntimeError("No audio output device found!")

def analyze_eeg_and_blinks(audio_buffer_48k):
    # Downsample 48 kHz -> 250 Hz
    stage1 = decimate(audio_buffer_48k, 16, ftype='iir', zero_phase=True)
    eeg_signal = decimate(stage1, 12, ftype='iir', zero_phase=True)

    # 1. Isolate 1-10 Hz blink band so slow drift & high-freq static don't fool detector
    blink_band = sosfiltfilt(BLINK_SOS, eeg_signal)
    median_val = np.median(blink_band)
    mad = np.median(np.abs(blink_band - median_val)) + 1e-6
    robust_z = np.abs(blink_band - median_val) / (1.4826 * mad)

    # Check newest 0.25s tail (excluding last 10 samples to avoid filter edge ripple)
    tail_z = robust_z[-int(EEG_SR * 0.28):-10]
    tail_amp = np.abs(blink_band[-int(EEG_SR * 0.28):-10])

    peak_z = float(np.max(tail_z)) if len(tail_z) > 0 else 0.0
    peak_amp = float(np.max(tail_amp)) if len(tail_amp) > 0 else 0.0
    blink_detected = (peak_z > BLINK_Z_THRESHOLD) and (peak_amp > BLINK_MIN_AMP)

    # 2. MNE Spectral Band Powers
    info = mne.create_info(ch_names=['EEG1'], sfreq=EEG_SR, ch_types=['eeg'])
    raw = mne.io.RawArray(eeg_signal[np.newaxis, :], info)
    raw.filter(l_freq=0.5, h_freq=50.0, fir_design='firwin')
    raw.notch_filter(freqs=60.0)

    psd = raw.compute_psd(method='welch', fmin=0.5, fmax=50.0, n_fft=len(eeg_signal))
    psds, freqs = psd.get_data(return_freqs=True)
    psds = psds[0]

    band_powers = {}
    for band_name, (fmin, fmax) in BANDS.items():
        mask = (freqs >= fmin) & (freqs < fmax)
        band_powers[band_name] = float(np.trapezoid(psds[mask], freqs[mask]))

    total = sum(band_powers.values()) + 1e-12
    return {k: v / total for k, v in band_powers.items()}, blink_detected, peak_z

def muse_worker():
    step_samples = int(RAW_SR * 0.25)
    ring_buffer = np.zeros(int(RAW_SR * WINDOW_SECONDS), dtype=np.float32)

    # --- OFFLINE / TEAMMATE PLAYBACK MODE ---
    if SIMULATION_FILE:
        sr, recorded_data = wavfile.read(SIMULATION_FILE)
        recorded_data = recorded_data.astype(np.float32)
        with state_lock:
            shared_state["muse_connected"] = True
        print(f"\n[MUSE ] Offline playback mode using '{SIMULATION_FILE}' ({len(recorded_data)/sr:.1f}s loop)")

        cursor = 0
        while True:
            # Grab next 0.25s chunk (wrap around seamlessly at end of file)
            end = cursor + step_samples
            if end <= len(recorded_data):
                flat_chunk = recorded_data[cursor:end]
                cursor = end % len(recorded_data)
            else:
                part1 = recorded_data[cursor:]
                part2 = recorded_data[:end - len(recorded_data)]
                flat_chunk = np.concatenate([part1, part2])
                cursor = len(part2)

            ring_buffer = np.roll(ring_buffer, -len(flat_chunk))
            ring_buffer[-len(flat_chunk):] = flat_chunk

            powers, blink, peak_z = analyze_eeg_and_blinks(ring_buffer)
            now = time.time()

            with state_lock:
                shared_state["powers"] = powers
                shared_state["last_blink_z"] = peak_z
                if blink and (now - shared_state["last_blink_time"] > BLINK_COOLDOWN_SEC):
                    shared_state["blink_trigger"] = True
                    shared_state["last_blink_time"] = now

            time.sleep(0.25)  # Match real-time 0.25s pacing

    # --- LIVE HARDWARE MODE ---
    while True:
        try:
            dev_idx = find_muse_device()
            with state_lock:
                shared_state["muse_connected"] = True
            print(f"\n[MUSE ] Connected to audio device [{dev_idx}]")

            with sd.InputStream(device=dev_idx, channels=1, samplerate=RAW_SR, dtype='float32') as stream:
                while True:
                    chunk, _ = stream.read(step_samples)
                    flat_chunk = chunk.flatten()
                    ring_buffer = np.roll(ring_buffer, -len(flat_chunk))
                    ring_buffer[-len(flat_chunk):] = flat_chunk

                    powers, blink, peak_z = analyze_eeg_and_blinks(ring_buffer)
                    now = time.time()

                    with state_lock:
                        shared_state["powers"] = powers
                        shared_state["last_blink_z"] = peak_z
                        if blink and (now - shared_state["last_blink_time"] > BLINK_COOLDOWN_SEC):
                            shared_state["blink_trigger"] = True
                            shared_state["last_blink_time"] = now
        except sd.PortAudioError:
            with state_lock:
                shared_state["muse_connected"] = False
            time.sleep(1.5)

# ==========================================
# THREAD 3: REAL-TIME AUDIO SYNTH + KICK DRUM
# ==========================================
phases = {b: 0.0 for b in BANDS}
lfo_phase = 0.0
smoothed_gains = {b: 0.2 for b in BANDS}
smoothed_bpm = DEFAULT_BPM

drum_active = False
drum_sample_idx = 0
drum_phase = 0.0
DRUM_DURATION_SAMPLES = int(SYNTH_SR * 0.28)

def synth_callback(outdata, frames, time_info, status):
    global lfo_phase, smoothed_bpm, drum_active, drum_sample_idx, drum_phase

    with state_lock:
        target_bpm = shared_state["bpm"]
        target_powers = shared_state["powers"].copy()
        if shared_state["blink_trigger"]:
            drum_active = True
            drum_sample_idx = 0
            drum_phase = 0.0
            shared_state["blink_trigger"] = False

    smoothed_bpm += 0.05 * (target_bpm - smoothed_bpm)
    semitone_shift = (smoothed_bpm - DEFAULT_BPM) / 10.0
    pitch_multiplier = 2.0 ** (semitone_shift / 12.0)

    mix = np.zeros(frames, dtype=np.float32)
    for band, base_freq in BAND_NOTES.items():
        smoothed_gains[band] += 0.1 * (target_powers[band] - smoothed_gains[band])
        freq = base_freq * pitch_multiplier

        phase_inc = 2.0 * np.pi * freq / SYNTH_SR
        phase_array = phases[band] + phase_inc * np.arange(frames, dtype=np.float32)
        phases[band] = float((phase_array[-1] + phase_inc) % (2.0 * np.pi))

        wave = 0.8 * np.sin(phase_array) + 0.2 * np.sin(2.0 * phase_array)
        mix += smoothed_gains[band] * wave

    heart_hz = smoothed_bpm / 60.0
    lfo_inc = 2.0 * np.pi * heart_hz / SYNTH_SR
    lfo_array = lfo_phase + lfo_inc * np.arange(frames, dtype=np.float32)
    lfo_phase = float((lfo_array[-1] + lfo_inc) % (2.0 * np.pi))
    tremolo = 0.85 + 0.15 * np.sin(lfo_array)

    output = 0.30 * mix * tremolo

    if drum_active:
        n = min(frames, DRUM_DURATION_SAMPLES - drum_sample_idx)
        if n > 0:
            t_idx = np.arange(drum_sample_idx, drum_sample_idx + n, dtype=np.float32)
            progress = t_idx / DRUM_DURATION_SAMPLES
            inst_freq = 45.0 + 115.0 * np.exp(-18.0 * progress)
            envelope = np.exp(-9.0 * progress)

            phase_incs = 2.0 * np.pi * inst_freq / SYNTH_SR
            drum_phases = drum_phase + np.cumsum(phase_incs)
            drum_phase = float(drum_phases[-1] % (2.0 * np.pi))

            output[:n] += 0.75 * envelope * np.sin(drum_phases)
            drum_sample_idx += n

        if drum_sample_idx >= DRUM_DURATION_SAMPLES:
            drum_active = False

    outdata[:, 0] = np.clip(output, -1.0, 1.0)

# ==========================================
# MAIN ENTRYPOINT + UDP BROADCASTER
# ==========================================
if __name__ == "__main__":
    threading.Thread(target=heartbeat_worker, daemon=True).start()
    threading.Thread(target=muse_worker, daemon=True).start()

    out_dev, SYNTH_SR = find_output_device()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    print(f"Starting Biofeedback Synthesizer on output [{out_dev}] @ {SYNTH_SR}Hz (Ctrl+C to quit)...")
    try:
        with sd.OutputStream(device=out_dev, channels=1, samplerate=SYNTH_SR, blocksize=1024, callback=synth_callback):
            while True:
                with state_lock:
                    payload = {
                        "bpm": shared_state["bpm"],
                        "esp_connected": shared_state["esp_connected"],
                        "muse_connected": shared_state["muse_connected"],
                        "powers": shared_state["powers"].copy(),
                        "last_blink_time": shared_state["last_blink_time"],
                    }
                    bz = shared_state["last_blink_z"]

                sock.sendto(json.dumps(payload).encode('utf-8'), (UDP_IP, UDP_PORT))

                esp = "OK" if payload["esp_connected"] else "WAIT"
                muse = "OK" if payload["muse_connected"] else "WAIT"
                p = payload["powers"]
                dom = max(p, key=p.get)
                bands_str = " ".join([f"{k[0]}:{v*100:2.0f}%" for k, v in p.items()])
                print(f"\r[ESP:{esp} | MUSE:{muse}] BPM:{payload['bpm']:5.1f} | BlinkZ:{bz:4.1f} | Dom:{dom:5s} ({bands_str})", end="", flush=True)
                time.sleep(0.25)
    except KeyboardInterrupt:
        print("\nStopped.")

