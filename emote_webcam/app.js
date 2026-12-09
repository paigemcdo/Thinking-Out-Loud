'use strict';

const $ = (id) => document.getElementById(id);
const video = $('video');
const overlay = $('overlay');
const capture = document.createElement('canvas');
const ctx = capture.getContext('2d', { willReadFrequently: true });

const labels = [
    'neutral',
    'happy',
    'sad',
    'angry',
    'fearful',
    'disgusted',
    'surprised',
];
const EXPRESSION_HISTORY_SIZE = 8;
const MIN_DOMINANT_SCORE = 0.6;
const MIN_DOMINANT_MARGIN = 0.15;
const FACE_LOSS_RESET_MS = 6000;
const MAX_SAMPLE_GAP_MS = 1500;
const FACE_SAMPLE_GRACE_MS = 600;
const MIN_FACE_LUMINANCE = 45;
const LIGHTING_WINDOW_MS = 1200;
const MIN_LIGHTING_SAMPLES = 12;
const MAX_LIGHTING_VARIATION = 0.1;

let stream;
let running = false;
let generation = 0;
let models = false;
let modelPromise;
let face = null;
let samples = [];
let lightingSamples = [];
let lightingStatus = { ok: false, message: 'Checking face lighting' };
let history = [];
let rows = [];
let expressionHistory = [];
let scores = {};
let dominantExpression = null;
let bpm = null;
let lastFace = 0;
let lastSample = 0;
let lastEstimate = 0;
let lastDetect = 0;
let pending = false;
let t0 = 0;
let bridgeError = null;

updateScores();

const mean = (values) =>
    values.reduce((sum, value) => sum + value, 0) / values.length;
const sd = (values) => {
    const average = mean(values);
    return Math.sqrt(
        mean(values.map((value) => (value - average) ** 2)),
    );
};

function clearSamples() {
    samples = [];
    plot('pulse', []);
}

function checkLighting() {
    if (lightingSamples.length < MIN_LIGHTING_SAMPLES) {
        return { ok: false, message: 'Checking face lighting' };
    }

    const luminance = lightingSamples.map((sample) => sample.luminance);
    const average = mean(luminance);
    if (average < MIN_FACE_LUMINANCE) {
        return { ok: false, message: 'Low light on face; add steady light' };
    }
    if (sd(luminance) / average > MAX_LIGHTING_VARIATION) {
        return {
            ok: false,
            message: 'Light is changing; use steady, even lighting',
        };
    }

    return { ok: true, message: '' };
}

function resetSignal() {
    clearSamples();
    bpm = null;
    $('bpm').textContent = '—';
}

function updateScores(expressions) {
    if (expressions) {
        expressionHistory.push(expressions);
        if (expressionHistory.length > EXPRESSION_HISTORY_SIZE) {
            expressionHistory.shift();
        }

        scores = Object.fromEntries(
            labels.map((label) => [
                label,
                mean(
                    expressionHistory.map(
                        (sample) => sample[label] ?? 0,
                    ),
                ),
            ]),
        );
    } else {
        expressionHistory = [];
        scores = {};
    }

    const sorted = Object.entries(scores).sort((a, b) => b[1] - a[1]);
    const [top, score] = sorted[0] || [];
    const margin = score - (sorted[1]?.[1] ?? 0);
    dominantExpression =
        score >= MIN_DOMINANT_SCORE && margin >= MIN_DOMINANT_MARGIN
            ? top
            : null;

    $('dominant').textContent = sorted.length
        ? dominantExpression || 'Uncertain'
        : '—';
    $('scores').innerHTML = labels
        .map((label) => {
            const value = scores[label];
            const formattedValue =
                value == null ? '—' : `${(value * 100).toFixed(2)}%`;
            return `<div class="line"><span>${label}</span><span>${formattedValue}</span></div><div class="bar"><div class="fill" style="width:${(value || 0) * 100}%"></div></div>`;
        })
        .join('');
}

function publishReading(data) {
    fetch('/emote', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            time: Date.now(),
            bpm: data.bpm,
            expression: data.dominant,
            confidence: data.dominant
                ? data.expressions[data.dominant]
                : null,
        }),
    })
        .then((response) => {
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            if (bridgeError) {
                bridgeError = null;
                $('status').textContent =
                    'Camera active. Sit still in steady, diffuse lighting.';
            }
        })
        .catch((error) => {
            const message = `Local synth connection failed: ${error.message}`;
            if (bridgeError !== message) {
                bridgeError = message;
                $('status').textContent = message;
            }
        });
}

async function loadModels() {
    if (!modelPromise) {
        const url =
            'https://cdn.jsdelivr.net/gh/justadudewhohacks/face-api.js@master/weights';
        modelPromise = Promise.all([
            faceapi.nets.tinyFaceDetector.loadFromUri(url),
            faceapi.nets.faceLandmark68TinyNet.loadFromUri(url),
            faceapi.nets.faceExpressionNet.loadFromUri(url),
        ]).catch((error) => {
            modelPromise = null;
            throw error;
        });
    }

    await modelPromise;
    models = true;
}

$('start').onclick = async () => {
    const id = ++generation;
    $('start').disabled = true;
    $('stop').disabled = false;

    try {
        $('status').textContent = 'Loading face models…';
        if (!models) {
            await loadModels();
        }
        if (id !== generation) {
            return;
        }

        stream = await navigator.mediaDevices.getUserMedia({
            video: {
                width: { ideal: 640 },
                height: { ideal: 480 },
                frameRate: { ideal: 30 },
            },
            audio: false,
        });
        if (id !== generation) {
            stream.getTracks().forEach((track) => track.stop());
            return;
        }

        video.srcObject = stream;
        await video.play();
        if (id !== generation) {
            return;
        }

        capture.width = overlay.width = video.videoWidth;
        capture.height = overlay.height = video.videoHeight;
        running = true;
        face = null;
        history = [];
        rows = [];
        resetSignal();
        lightingSamples = [];
        lightingStatus = {
            ok: false,
            message: 'Checking face lighting',
        };
        updateScores();
        t0 = performance.now();
        lastSample = 0;
        lastEstimate = 0;
        lastDetect = 0;
        lastFace = 0;
        $('status').textContent =
            'Camera active. Sit still in steady, diffuse lighting.';
        requestAnimationFrame((time) => tick(time, id));
    } catch (error) {
        if (id === generation) {
            stop();
            $('status').textContent = `Startup failed: ${error.message}`;
        }
    }
};

function stop() {
    generation++;
    running = false;
    stream?.getTracks().forEach((track) => track.stop());
    video.srcObject = null;
    face = null;
    resetSignal();
    lightingSamples = [];
    lightingStatus = { ok: false, message: 'Camera stopped' };
    updateScores();
    overlay
        .getContext('2d')
        .clearRect(0, 0, overlay.width, overlay.height);
    $('start').disabled = false;
    $('stop').disabled = true;
    $('status').textContent = 'Stopped.';
    $('quality').textContent = 'Camera stopped';
}

$('stop').onclick = stop;

async function detect(id) {
    pending = true;
    try {
        const result = await faceapi
            .detectSingleFace(
                video,
                new faceapi.TinyFaceDetectorOptions({
                    inputSize: 224,
                    scoreThreshold: 0.5,
                }),
            )
            .withFaceLandmarks(true)
            .withFaceExpressions();
        if (id !== generation) {
            return;
        }
        if (!result) {
            face = null;
            updateScores();
            return;
        }

        face = result.detection.box;
        lastFace = performance.now();
        updateScores(result.expressions);
    } catch (error) {
        if (id === generation) {
            $('status').textContent = `Detection error: ${error.message}`;
        }
    } finally {
        pending = false;
    }
}

function regions(box) {
    return [
        [0.30, 0.12, 0.40, 0.15],
        [0.16, 0.51, 0.19, 0.15],
        [0.65, 0.51, 0.19, 0.15],
    ]
        .map(([x, y, width, height]) => [
            Math.max(0, Math.round(box.x + x * box.width)),
            Math.max(0, Math.round(box.y + y * box.height)),
            Math.round(width * box.width),
            Math.round(height * box.height),
        ])
        .map(([x, y, width, height]) => [
            x,
            y,
            Math.min(width, capture.width - x),
            Math.min(height, capture.height - y),
        ])
        .filter((region) => region[2] > 0 && region[3] > 0);
}

function sample(time) {
    ctx.drawImage(video, 0, 0, capture.width, capture.height);

    let red = 0;
    let green = 0;
    let blue = 0;
    let pixelCount = 0;
    const overlayContext = overlay.getContext('2d');
    overlayContext.clearRect(0, 0, overlay.width, overlay.height);
    overlayContext.strokeStyle = '#73e0bd';
    overlayContext.lineWidth = 2;

    for (const box of regions(face)) {
        overlayContext.strokeRect(...box);
        const data = ctx.getImageData(...box).data;
        for (let i = 0; i < data.length; i += 4) {
            red += data[i];
            green += data[i + 1];
            blue += data[i + 2];
            pixelCount++;
        }
    }

    if (pixelCount) {
        const averageRed = red / pixelCount;
        const averageGreen = green / pixelCount;
        const averageBlue = blue / pixelCount;
        const luminance =
            0.2126 * averageRed +
            0.7152 * averageGreen +
            0.0722 * averageBlue;

        lightingSamples.push({ t: time, luminance });
        lightingSamples = lightingSamples.filter(
            (value) => time - value.t <= LIGHTING_WINDOW_MS,
        );
        lightingStatus = checkLighting();

        if (lightingStatus.ok) {
            samples.push({
                t: time,
                r: averageRed,
                g: averageGreen,
                b: averageBlue,
            });
        }
    }
    samples = samples.filter((value) => time - value.t <= 16000);
}

function currentSampleWindow() {
    let start = 0;
    for (let i = 1; i < samples.length; i++) {
        if (samples[i].t - samples[i - 1].t > MAX_SAMPLE_GAP_MS) {
            start = i;
        }
    }
    return samples.slice(start);
}

// Resample irregular webcam timestamps to a uniform 20 Hz grid, then use
// sliding-window POS to estimate the pulse from the color signal.
function estimate() {
    const signalSamples = currentSampleWindow();
    if (signalSamples.length < 100) {
        return null;
    }

    const duration =
        (signalSamples.at(-1).t - signalSamples[0].t) / 1000;
    if (duration < (bpm == null ? 12 : 6)) {
        return null;
    }

    const sampleRate = 20;
    const sampleCount = Math.floor(duration * sampleRate) + 1;
    const rgb = [[], [], []];
    let sampleIndex = 0;

    for (let i = 0; i < sampleCount; i++) {
        const time = signalSamples[0].t + (i * 1000) / sampleRate;
        while (
            sampleIndex < signalSamples.length - 2 &&
            signalSamples[sampleIndex + 1].t < time
        ) {
            sampleIndex++;
        }

        const a = signalSamples[sampleIndex];
        const b = signalSamples[sampleIndex + 1];
        const fraction = (time - a.t) / (b.t - a.t || 1);
        ['r', 'g', 'b'].forEach((channel, index) => {
            rgb[index].push(a[channel] + fraction * (b[channel] - a[channel]));
        });
    }

    const output = Array(sampleCount).fill(0);
    const count = Array(sampleCount).fill(0);
    const windowSize = 32;

    for (let end = windowSize; end <= sampleCount; end++) {
        const [red, green, blue] = rgb.map((channel) => {
            const values = channel.slice(end - windowSize, end);
            const average = mean(values) || 1;
            return values.map((value) => value / average);
        });
        const x = green.map((value, i) => value - blue[i]);
        const y = green.map(
            (value, i) => value + blue[i] - 2 * red[i],
        );
        const alpha = sd(x) / (sd(y) + 1e-9);
        const h = x.map((value, i) => value + alpha * y[i]);
        const average = mean(h);

        h.forEach((value, i) => {
            output[end - windowSize + i] += value - average;
            count[end - windowSize + i]++;
        });
    }

    const signal = output.map((value, i) => value / (count[i] || 1));
    plot('pulse', signal.slice(-160));

    const average = mean(signal);
    const windowedSignal = signal.map(
        (value, i) =>
            (value - average) *
            (0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (sampleCount - 1))),
    );
    const powers = [];
    for (let frequency = 0.7; frequency <= 3.5; frequency += 0.025) {
        let real = 0;
        let imaginary = 0;
        for (let i = 0; i < sampleCount; i++) {
            const phase = (2 * Math.PI * frequency * i) / sampleRate;
            real += windowedSignal[i] * Math.cos(phase);
            imaginary += windowedSignal[i] * Math.sin(phase);
        }
        powers.push({ f: frequency, p: real * real + imaginary * imaginary });
    }

    const best = powers.reduce((a, b) => (a.p > b.p ? a : b));
    const noise = mean(
        powers
            .filter((value) => Math.abs(value.f - best.f) > 0.18)
            .map((value) => value.p),
    );
    const ratio = best.p / (noise + 1e-12);
    if (sd(signal) < 1e-5 || ratio < 5) {
        return null;
    }

    return { bpm: best.f * 60, ratio };
}

function plot(id, values, fixed) {
    const canvas = $(id);
    const context = canvas.getContext('2d');
    const width = canvas.width;
    const height = canvas.height;

    context.clearRect(0, 0, width, height);
    context.strokeStyle = '#344254';
    context.fillStyle = '#9aabbe';
    context.font = '11px system-ui';

    for (let i = 0; i <= 4; i++) {
        const y = 10 + (i * (height - 30)) / 4;
        context.beginPath();
        context.moveTo(34, y);
        context.lineTo(width - 8, y);
        context.stroke();
        if (fixed) {
            const label = Math.round(
                fixed[1] - (i * (fixed[1] - fixed[0])) / 4,
            );
            context.fillText(String(label), 2, y + 4);
        }
    }

    if (values.length < 2) {
        return;
    }

    const low = fixed?.[0] ?? Math.min(...values);
    const high = fixed?.[1] ?? Math.max(...values);
    context.strokeStyle = '#73e0bd';
    context.lineWidth = 2;
    context.beginPath();
    values.forEach((value, i) => {
        const x = 34 + (i / (values.length - 1)) * (width - 42);
        const y = 10 + ((high - value) / (high - low || 1)) * (height - 30);
        if (i === 0) {
            context.moveTo(x, y);
        } else {
            context.lineTo(x, y);
        }
    });
    context.stroke();
}

function tick(time, id) {
    if (!running || id !== generation) {
        return;
    }

    if (!pending && time - lastDetect > 250) {
        lastDetect = time;
        detect(id);
    }
    if (lastFace && time - lastFace > FACE_LOSS_RESET_MS && bpm !== null) {
        resetSignal();
    }

    const faceVisible = !!face && time - lastFace < FACE_SAMPLE_GRACE_MS;
    if (faceVisible) {
        if (time - lastSample >= 33) {
            lastSample = time;
            sample(time);
        }
    } else {
        overlay
            .getContext('2d')
            .clearRect(0, 0, overlay.width, overlay.height);
    }

    if (time - lastEstimate >= 1000) {
        lastEstimate = time;
        const result =
            faceVisible && lightingStatus.ok ? estimate() : null;
        if (result) {
            bpm = Math.round(
                bpm == null ? result.bpm : 0.65 * bpm + 0.35 * result.bpm,
            );
            $('bpm').textContent = bpm;
            $('quality').textContent = 'Pulse signal detected (experimental)';
            history.push(bpm);
            if (history.length > 60) {
                history.shift();
            }
            plot('history', history, [40, 220]);
        } else if (!faceVisible) {
            $('quality').textContent =
                bpm === null
                    ? 'No face detected'
                    : 'No face detected; holding last estimate';
        } else if (!lightingStatus.ok) {
            $('quality').textContent = lightingStatus.message;
        } else {
            const minSeconds = bpm === null ? 12 : 6;
            const signalSamples = currentSampleWindow();
            const duration = signalSamples.length
                ? Math.floor((time - signalSamples[0].t) / 1000)
                : 0;
            $('quality').textContent =
                bpm === null
                    ? samples.length
                        ? `Collecting / checking signal (${Math.min(minSeconds, duration)}/${minSeconds} s)`
                        : 'Collecting signal'
                    : `Holding ${bpm} BPM; checking signal (${Math.min(minSeconds, duration)}/${minSeconds} s)`;
        }

        const data = {
            time: (time - t0) / 1000,
            bpm,
            dominant: dominantExpression,
            expressions: { ...scores },
        };
        window.biofeedback = data;
        window.dispatchEvent(new CustomEvent('biofeedback', { detail: data }));
        publishReading(data);
        rows.push(data);
    }

    requestAnimationFrame((nextTime) => tick(nextTime, id));
}

$('export').onclick = () => {
    const csv = [
        `time_s,bpm,dominant,${labels.join(',')}`,
        ...rows.map((row) =>
            [
                row.time.toFixed(2),
                row.bpm ?? '',
                row.dominant ?? '',
                ...labels.map((label) => row.expressions[label]?.toFixed(4) ?? ''),
            ].join(','),
        ),
    ].join('\n');
    const url = URL.createObjectURL(
        new Blob([csv], { type: 'text/csv' }),
    );
    const link = document.createElement('a');
    link.href = url;
    link.download = 'biofeedback.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
};
