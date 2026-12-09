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
The first pulse estimate needs about 12 seconds of a visible face in steady,
diffuse lighting. The app checks brightness and stability in the face regions
and pauses pulse sampling when they are too dark or changing, with a message
suggesting what to adjust. Small head movements no longer restart sampling.
After a brief face-detection gap, the last estimate stays visible while the
signal is reacquired; gaps longer than 6 seconds restart calibration. Values
are experimental and may be wrong. No medical or psychological inference.
Export CSV saves readings for the current session.