"""Sound: voice clean-up, generated music and effects, ducking, loudness."""
import json, re, subprocess, wave
import numpy as np

SR = 48000
TARGET_LUFS, PEAK_DB = -14.0, -1.5
CHORDS = {  # semitones from A3, one chord per bar
    "calm": (84, [(0, 3, 7), (-4, 0, 3), (3, 7, 10), (-2, 2, 5)]),
    "upbeat": (112, [(3, 7, 10), (-2, 2, 5), (0, 3, 7), (-4, 0, 3)]),
    "dark": (92, [(-5, -2, 2), (-5, -2, 2), (-9, -5, -2), (-7, -3, 0)]),
}

def read_audio(path, channels=1, filters=None):
    cmd = ["ffmpeg", "-v", "error", "-i", path] + (["-af", filters] if filters else [])
    r = subprocess.run(cmd + ["-ac", str(channels), "-ar", str(SR), "-f", "f32le", "-"], capture_output=True)
    if r.returncode: raise SystemExit(f"Cannot read audio from {path}: {r.stderr.decode()[-300:]}")
    x = np.frombuffer(r.stdout, np.float32).astype(np.float64)
    return x.reshape(-1, channels) if channels > 1 else x

def write_wav(path, x):
    x = x if x.ndim == 2 else x[:, None]
    with wave.open(path, "wb") as w:
        w.setnchannels(x.shape[1]); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())

def loudness(path):
    """Integrated LUFS and true peak of a file."""
    e = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr.split("Summary:")[-1]
    i, p = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", e), re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", e)
    return (float(i[1]) if i else -99.0), (float(p[1]) if p else -99.0)

def quiet_spans(x, shortest=0.5, pad=0.14):
    """Real pauses heard in the audio, in seconds. Speech timestamps alone hide most of them."""
    k = SR // 50; m = len(x) // k
    if m < 50: return []
    db = 20 * np.log10(np.sqrt((x[:m * k].reshape(m, k) ** 2).mean(1)) + 1e-6)
    noise, speech = np.percentile(db, 5), np.percentile(db, 90)
    if speech < -65: return []
    q = np.concatenate([[0], (db < min(speech - 18, max(noise + 6, speech - 32))).astype(int), [0]])
    d = np.diff(q); a, b = np.where(d == 1)[0] / 50, np.where(d == -1)[0] / 50
    return [(float(s + pad), float(e - pad)) for s, e in zip(a, b) if e - s >= shortest]

def clean_voice(src, dst, denoise=True):
    """High-pass, light noise reduction, presence, de-ess, compression. Same length and timing as src."""
    lufs, _ = loudness(src)
    gain = max(-20.0, min(30.0, -20 - lufs)) if lufs > -70 else 0
    chain = ["highpass=f=80"] + (["afftdn=nr=10:nf=-45:tn=1"] if denoise else []) + [
        f"volume={gain:.2f}dB", "equalizer=f=250:t=q:w=1.0:g=-2", "equalizer=f=3500:t=q:w=1.2:g=2.5", "deesser=i=0.25",
        "acompressor=threshold=-22dB:ratio=3:attack=8:release=140:makeup=1.6"]
    x, y = read_audio(src), read_audio(src, filters=",".join(chain))
    y = np.pad(y, (0, max(0, len(x) - len(y))))[:len(x)]
    # some builds delay the denoiser output; line the result up with the original again
    m = min(len(x), 20 * SR)
    if m > SR and np.any(x[:m]):
        c = np.fft.irfft(np.fft.rfft(y[:m], 2 * m) * np.conj(np.fft.rfft(x[:m], 2 * m)))
        lag = int(np.argmax(np.abs(c[:4800])))
        if lag: y = np.concatenate([y[lag:], np.zeros(lag)])
    write_wav(dst, y)

# ---------- effects ----------
def env(n, attack, decay):
    t = np.arange(n) / SR
    return np.minimum(1, t / attack) * np.exp(-t / decay)

def band(x, lo, hi):
    f = np.fft.rfftfreq(len(x), 1 / SR); mid = np.sqrt(lo * hi)
    return np.fft.irfft(np.fft.rfft(x) * np.exp(-(np.log2(np.maximum(f, 1) / mid) / np.log2(hi / lo)) ** 2 * 4), len(x))

def sfx(kind, v=0):
    """v picks a variation so repeated effects never sound copy-pasted."""
    rng = np.random.default_rng(100 + v); k = 1 + 0.08 * ((v * 2) % 5 - 2)
    if kind == "whoosh":
        n = int((0.5 + 0.06 * (v % 3)) * SR); noise = rng.standard_normal(n); p = np.linspace(0, 1, n); out = np.zeros(n)
        for i, c in enumerate((300, 700, 1600, 3600)):  # the noise sweeps upward
            out += band(noise, c * k * 0.6, c * k * 1.6) * np.exp(-((p - (0.3 + 0.17 * i)) / 0.2) ** 2)
        return out / (np.abs(out).max() + 1e-9) * np.sin(np.pi * p) ** 0.7 * 0.20
    if kind == "boom":
        n = int(0.7 * SR); f = np.geomspace(120 * k, 42, n)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * env(n, 0.004, 0.17) * 0.30
    if kind == "tick":
        n = int(0.06 * SR); t = np.arange(n) / SR
        return (np.sin(2 * np.pi * 1900 * k * t) + 0.4 * np.sin(2 * np.pi * 3100 * k * t)) * env(n, 0.001, 0.009) * 0.12
    if kind == "pop":
        n = int(0.12 * SR); f = np.geomspace(320 * k, 900 * k, n)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * env(n, 0.003, 0.03) * 0.20
    if kind == "riser":
        n = int(0.9 * SR); p = np.linspace(0, 1, n)
        return band(rng.standard_normal(n), 900, 5000) * p ** 3 * np.minimum(1, (1 - p) * 40) * 0.12
    n = int(1.1 * SR); t = np.arange(n) / SR  # ding
    return sum(np.sin(2 * np.pi * f * k * t) * g for f, g in ((1568, 1), (2349, .5), (3136, .25))) * env(n, 0.004, 0.25) * 0.07

# ---------- music ----------
def music(n, mood="calm"):
    """Simple stereo bed: pad, bass, plucks, soft drums."""
    bpm, prog = CHORDS[mood]; beat = int(60 / bpm * SR); bar = beat * 4
    hz = lambda s: 220 * 2 ** (s / 12)
    out = np.zeros((n + bar + SR, 2)); rng = np.random.default_rng(5); t = np.arange(bar + SR // 2) / SR
    fade = np.minimum(1, np.minimum(np.arange(len(t)) / (0.4 * SR), (len(t) - np.arange(len(t))) / (0.5 * SR)))
    pads, pl_n = {}, int(0.5 * SR); tp = np.arange(pl_n) / SR
    for c in set(prog):
        side = []
        for det in (0.997, 1.003):
            side.append(sum(np.sin(2 * np.pi * hz(s) * det * h * t) / h ** 2 for s in c for h in (1, 2, 3)) / 6 * fade)
        pads[c] = np.stack(side, 1)
    hat = band(rng.standard_normal(int(0.05 * SR)), 6000, 14000) * env(int(0.05 * SR), 0.001, 0.012) * 0.25
    kick = sfx("boom", 0)[:int(0.3 * SR)] * (1.0 if mood != "calm" else 0.6)
    def add(i, x, g=1.0, pan=0.0):
        m = min(len(x), len(out) - i)
        if m <= 0: return
        if x.ndim == 1: x = np.stack([x * (1 - pan) , x * (1 + pan)], 1)
        out[i:i + m] += x[:m] * g
    for b, i in enumerate(range(0, n, bar)):
        c = prog[b % len(prog)]; add(i, pads[c], 0.5)
        for q in range(4):
            j = i + q * beat
            add(j, np.sin(2 * np.pi * hz(c[0] - 24) * tp) * env(pl_n, 0.01, 0.22), 0.45)
            if q % 2 == 0 or mood == "upbeat": add(j, kick)
            add(j + beat // 2, hat, 0.5 if mood == "calm" else 1)
            for e in (0, 1):
                note = c[(q * 2 + e + b) % 3] + 12
                add(j + e * beat // 2, (np.sin(2 * np.pi * hz(note) * tp) + 0.3 * np.sin(4 * np.pi * hz(note) * tp)) * env(pl_n, 0.004, 0.12), 0.18, 0.4 if e else -0.4)
    return out[:n]

# ---------- mix ----------
def mix(voice, events, plan, path):
    """voice: mono array already cut to the edit. events: (seconds, kind). Writes a loudness-matched stereo wav."""
    n = len(voice); speech = voice[np.abs(voice) > 0.01]
    voice = voice * (0.12 / np.sqrt(np.mean(speech ** 2))) if len(speech) else voice
    out = np.stack([voice, voice], 1)
    src = plan.get("music")
    if src != "none":
        bed = read_audio(src, 2) if src else music(n, plan.get("mood", "calm"))
        if len(bed) < n: bed = np.tile(bed, (int(np.ceil(n / max(1, len(bed)))), 1))
        bed = bed[:n] / (np.sqrt(np.mean(bed[:n] ** 2)) + 1e-9) * 0.030 * float(plan.get("music_volume", 1.0))
        k = 480; m = n // k + 1  # duck on a 10 ms envelope: fast down, slow up
        lv = np.sqrt(np.pad(voice, (0, m * k - n)).reshape(m, k).__pow__(2).mean(1)); g = 0.0; duck = np.zeros(m)
        for i, x in enumerate(np.clip(lv / 0.05, 0, 1)):
            g += (x - g) * (0.30 if x > g else 0.03); duck[i] = g
        duck = np.interp(np.arange(n), np.arange(m) * k, duck)
        ends = np.minimum(1, np.minimum(np.arange(n) / (0.4 * SR), (n - np.arange(n)) / (1.0 * SR)))
        out += bed * ((1 - 0.55 * duck) * ends)[:, None]
    seen = {}
    for t, kind in sorted(events):
        v = seen.get(kind, 0); seen[kind] = v + 1
        i = max(0, int(t * SR)); s = sfx(kind, v)[:max(0, n - i)]
        out[i:i + len(s)] += s[:, None] * float(plan.get("sfx_volume", 1.0))
    peak = np.abs(out).max()
    raw = path + ".raw.wav"; write_wav(raw, out / max(1.0, peak))
    lufs, gain = loudness(raw)[0], 0.0
    if lufs < -70: return write_wav(path, out / max(1.0, peak))
    for _ in range(3):  # the limiter eats a little loudness, so correct and repeat
        gain += TARGET_LUFS - lufs
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", raw, "-af",
                        f"volume={gain:.2f}dB,aresample=192000,alimiter=limit={10 ** (PEAK_DB / 20):.4f}:level=false:attack=3:release=60:latency=1,aresample={SR}",
                        "-c:a", "pcm_s16le", path], check=True)
        lufs = loudness(path)[0]
        if abs(lufs - TARGET_LUFS) < 0.4: break
