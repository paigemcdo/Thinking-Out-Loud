from collections import deque
import json
import socket
import time
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation

UDP_IP = "127.0.0.1"
UDP_PORT = 5005

BANDS = ["Delta", "Theta", "Alpha", "Beta", "Gamma"]
BAND_NOTES = {"Delta": 131, "Theta": 147, "Alpha": 165, "Beta": 196, "Gamma": 220}
BAND_COLORS = {
    "Delta": "#e53935",
    "Theta": "#fb8c00",
    "Alpha": "#43a047",
    "Beta": "#1e88e5",
    "Gamma": "#8e24aa",
}

# Non-blocking UDP socket to listen for telemetry from synth_emote.py
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind((UDP_IP, UDP_PORT))
sock.setblocking(False)

latest_state = {
    "bpm": 70.0,
    "muse_connected": False,
    "powers": {b: 0.2 for b in BANDS},
    "last_blink_time": 0.0,
    "synth_online": False,
}
last_packet_time = 0.0

# Setup 2-panel dark dashboard
plt.style.use('dark_background')
fig, (ax_eeg, ax_bpm) = plt.subplots(2, 1, figsize=(9, 6.5))
fig.canvas.manager.set_window_title("ECE446 Biofeedback Dashboard")
plt.subplots_adjust(hspace=0.42, top=0.84)

band_labels = [f"{b}\n({BAND_NOTES[b]}Hz)" for b in BANDS]
bar_colors = [BAND_COLORS[b] for b in BANDS]
bars = ax_eeg.bar(band_labels, [20]*5, color=bar_colors, width=0.55)
for label, band in zip(ax_eeg.get_xticklabels(), BANDS):
    label.set_color(BAND_COLORS[band])

ax_eeg.set_ylim(0, 100)
ax_eeg.set_ylabel("Relative Power / %")
ax_eeg.set_title("Live Brainwave Band Distribution & Note Mapping", fontweight='bold')
ax_eeg.grid(axis='y', alpha=0.2)

status_text = fig.suptitle("Waiting for synth telemetry...", fontsize=12, fontweight='bold')
blink_banner = ax_eeg.text(
    0.98, 0.88, "BLINK -> KICK!", transform=ax_eeg.transAxes,
    ha='right', va='top', fontsize=11, fontweight='bold',
    color='#111111', bbox=dict(boxstyle='round,pad=0.3', facecolor='#ffbe0b', alpha=0.0)
)

# 60-second scrolling BPM plot
history_len = 240
time_axis = np.linspace(-60, 0, history_len)
bpm_history = deque([70.0] * history_len, maxlen=history_len)
display_bpm = 70.0

bpm_line, = ax_bpm.plot(time_axis, list(bpm_history), color='#ff4d6d', linewidth=2.2)
ax_bpm.axhline(70, color='gray', linestyle='--', alpha=0.4, label='Baseline (70 BPM)')
ax_bpm.set_ylim(45, 160)
ax_bpm.set_xlim(-60, 0)
ax_bpm.set_xlabel("Time / (seconds ago)")
ax_bpm.set_ylabel("Heart Rate / BPM")
ax_bpm.set_title("Live Heart Rate (Modulating Synth Pitch & Tremolo)", fontweight='bold')
ax_bpm.legend(loc='upper left', fontsize=8)
ax_bpm.grid(alpha=0.2)

def update_dashboard(frame):
    global last_packet_time, display_bpm

    # Drain all pending UDP packets to grab the freshest reading
    while True:
        try:
            data, _ = sock.recvfrom(4096)
            latest_state.update(json.loads(data.decode('utf-8')))
            last_packet_time = time.time()
        except BlockingIOError:
            break

    synth_online = (time.time() - last_packet_time) < 1.5
    bpm = latest_state["bpm"]
    powers = latest_state["powers"]
    since_blink = time.time() - latest_state["last_blink_time"]
    expression = latest_state.get("expression")
    confidence = latest_state.get("confidence")

    for bar, b in zip(bars, BANDS):
        bar.set_height(powers.get(b, 0.0) * 100.0)

    if since_blink < 0.4:
        blink_banner.get_bbox_patch().set_alpha(1.0)
        blink_banner.set_alpha(1.0)
    else:
        blink_banner.get_bbox_patch().set_alpha(0.0)
        blink_banner.set_alpha(0.0)

    display_bpm += 0.2 * (bpm - display_bpm)
    bpm_history.append(display_bpm)
    bpm_line.set_ydata(list(bpm_history))

    if not synth_online:
        status_text.set_text("SYNTH: OFFLINE (Run python3 run_biofeedback.py)")
    else:
        emote_label = f"EMOTE BPM: {bpm:.0f}" if latest_state.get("emote_connected") else "EMOTE BPM: WAITING"
        if expression:
            mood_label = f"MOOD: {expression}"
            if confidence is not None:
                mood_label += f" ({confidence:.2%})"
        else:
            mood_label = "MOOD: WAITING"
        muse_label = "MUSE: LIVE" if latest_state["muse_connected"] else "MUSE: WAITING"
        status_text.set_text(f"{emote_label}   |   {mood_label}   |   {muse_label}")

    return list(bars) + [bpm_line, status_text, blink_banner]

ani = FuncAnimation(fig, update_dashboard, interval=250, blit=False, cache_frame_data=False)
plt.show()