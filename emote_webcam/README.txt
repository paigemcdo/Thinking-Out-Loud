Run the integrated synthesizer from the project folder:

    python synth_emote.py for standalone music synthesis
        or
    python run_biofeedback.py for music synthesis with dashboard

The synthesizer serves this webcam app locally at http://127.0.0.1:5000 and
opens it in your default browser. Click Start camera and allow webcam access.
The browser sends readings directly to the local synthesizer. Set EMOTE_PORT 
to change the local port.

The webcam app still downloads face-api.js and its pretrained models from
jsDelivr, so an internet connection is currently needed to start facial
expression detection. Video processing runs in the browser on this device.
Sit still in steady, diffuse lighting for at least 12–16 seconds. Values are
experimental and may be wrong. No medical or psychological inference. Export
CSV saves readings for the current session.