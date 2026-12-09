# Thinking Out Loud

An experimental biofeedback project that combines webcam-based pulse estimation, visible facial-expression classification, Muse EEG band power, and a real-time audio synthesizer. A local dashboard displays the incoming telemetry, and an optional Teensy controller can react to expression changes.

## What it includes

- `synth_emote.py` serves the webcam app locally and combines Emote readings with Muse EEG data for audio synthesis.
- `dashboard.py` displays EEG band power, heart rate, connection status, and the current visible-expression estimate.
- `swimcontroller.py` optionally forwards expression changes to a Teensy over serial.
- `run_biofeedback.py` starts the synthesizer, controller, and dashboard together.
- `emote_webcam/` contains the browser-based webcam interface and pulse-estimation code.

## Requirements

- Python 3 and the project's Python dependencies:

  ```sh
  python3 -m pip install -r requirements.txt
  ```

- An audio output device. A Muse device is needed for live EEG data.
- A webcam and a modern browser for the Emote interface.
- A Teensy is only needed for the optional serial controller.
- Internet access is currently needed to load face-api.js and its pretrained models from CDNs.

## Run

From the project directory:

```sh
python3 run_biofeedback.py
```

The webcam app opens at `http://127.0.0.1:5000`. Allow camera access and select **Start camera**. The first pulse estimate needs approximately 12 seconds of a visible face under steady, diffuse lighting. The app checks brightness and stability in the face regions and pauses pulse sampling when they are too dark or changing, with a message suggesting what to adjust. Small head movements no longer restart sampling. After a brief face-detection gap, the last estimate remains visible while the signal is reacquired; gaps longer than 6 seconds restart calibration.

To run only the synthesizer and webcam app:

```sh
python3 synth_emote.py
```

If port 5000 is already in use, choose another local port:

```sh
EMOTE_PORT=5001 python3 run_biofeedback.py
```

The dashboard receives telemetry on UDP port 5005. `run_biofeedback.py` checks that the webcam server port is available before starting.

### Run without a Muse headset

The included `muse_sample.wav` can be used to simulate EEG input. In `synth.py`, change:

```python
SIMULATION_FILE = ''
```

to:

```python
SIMULATION_FILE = 'muse_sample.wav'
```

Then start the project with `python3 run_biofeedback.py`. The recording loops as simulated EEG; it is not live sensor data. An audio output device is still required. The webcam can be started separately if you also want live pulse estimates.

The bundled WAV is a self-recorded sample provided by the project author for offline demonstration. It is a physiological recording; see the privacy notice below before redistributing it.

## Public demo notice and privacy

This is an experimental project, not a medical device. Heart rate is estimated from facial skin-colour fluctuations, while visible-expression categories are classified from facial appearance. Both can be inaccurate: expression scores are model outputs, not calibrated probabilities, and do not establish a person's mood or internal emotions. Do not use the estimates for diagnosis or consequential decisions.

When camera access is enabled, frames are processed in the browser on the same device. The app does not send or save camera frames. It sends the estimated BPM, dominant visible-expression label, and that label's score to the local Python service. Derived colour samples, estimates, and per-category expression scores are held in memory during the session and are not written to disk by default; selecting **Export CSV** downloads a readings file to the user's device.

The browser downloads face-api.js and its model files from third-party CDNs. Those services receive ordinary connection metadata when the files are requested, but the app does not send them camera frames or readings. Participation should be voluntary and based on informed consent. Treat exported CSV files and the included EEG sample as personal physiological data.

## Additional limitations

- Expression scores are short-term averages of model outputs; two decimal places are display formatting, not a measure of accuracy.
- The project is not validated for medical use and must not be used for diagnosis or treatment.
- The optional swim controller waits for a connected Teensy. Set `SWIM_SERIAL_PORT` to select a serial port explicitly.
