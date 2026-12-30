#!/usr/bin/env python3
"""One raw video in, one edited 1080x1920 30fps reel out.
  edit.py transcribe RAW -o words.json [--language ur] [--vocab "Meta Ads, Claude"] [--model large-v3]
  edit.py srt FILE.srt -o words.json
  edit.py check RAW words.json plan.json
  edit.py render RAW words.json plan.json -o final.mp4 [--preview auto | --preview 1,5,9] [--budget 200]
All times in words.json and plan.json are seconds in the RAW video."""
import argparse, difflib, hashlib, json, math, os, re, shutil, subprocess, sys, tempfile, time
import multiprocessing as mp
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
import audio, graphics as G
from graphics import W, H, FPS, ease

HERE = os.path.dirname(os.path.abspath(__file__))
FACE_MODEL = os.path.join(HERE, "..", "assets", "models", "face_yunet.onnx")
CHUNK = 90
TAG709 = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
FILLERS = {"um", "umm", "ummm", "uh", "uhh", "uhm", "erm", "hmm", "hmmm", "mmm", "aah", "aaa", "aaah"}

def run(*cmd):
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, cmd)], capture_output=True, text=True)
    if r.returncode: sys.exit("ffmpeg failed: " + r.stderr[-800:])

def dump(obj, path):
    with open(path + ".tmp", "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)

def load(path):
    with open(path, encoding="utf-8") as f: return json.load(f)

def probe(path):
    d = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if not v: sys.exit(f"{path} has no video.")
    rot = next((s["rotation"] for s in v.get("side_data_list", []) if "rotation" in s), 0)
    w, h = v["width"], v["height"]
    n, m = (v.get("sample_aspect_ratio") or "1:1").split(":")
    if int(n) and int(m): w = round(w * int(n) / int(m))
    if round(abs(rot)) % 180 == 90: w, h = h, w
    return {"w": w, "h": h, "dur": float(d["format"]["duration"]), "trc": v.get("color_transfer"),
            "audio": any(s["codec_type"] == "audio" for s in d["streams"])}

# ---------- transcription ----------
def transcribe(a):
    from faster_whisper import WhisperModel
    model = a.model or ("large-v3" if a.language in ("ur", "hi", "pa") else "large-v3-turbo")
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "a.wav")  # same zero point as the edit, whatever the container's offsets are
        run("-i", a.video, "-vn", "-ac", 1, "-ar", 16000, "-af", "aresample=async=1:first_pts=0", wav)
        m = WhisperModel(model, device="auto", compute_type="int8")
        segs, info = m.transcribe(wav, word_timestamps=True, language=a.language, vad_filter=True, beam_size=5,
                                  condition_on_previous_text=False, initial_prompt=a.vocab, hotwords=a.vocab)
        words = [{"w": w.word.strip(), "s": round(w.start, 3), "e": round(w.end, 3), "p": round(w.probability, 2)}
                 for s in segs for w in (s.words or []) if w.word.strip()]
    dump_words(words, a.out)
    print(f"{len(words)} words -> {a.out} (model {model}, language {info.language} {info.language_probability:.0%})")
    review(words)

def dump_words(words, path):
    with open(path, "w", encoding="utf-8") as f:
        f.write("[\n" + ",\n".join(" " + json.dumps(w, ensure_ascii=False) for w in words) + "\n]\n")

def review(words):
    """Points at the places worth a second look before planning."""
    low = [w for w in words if w.get("p", 1) < 0.5]
    if low: print("CHECK low confidence:", ", ".join(f"{w['w']}@{w['s']}" for w in low[:40]))
    toks = [G.norm(w["w"]) for w in words]; i = 0
    while i < len(toks) - 7:
        j = next((j for j in range(i + 4, min(i + 25, len(toks) - 3)) if toks[i:i + 4] == toks[j:j + 4] and words[j]["s"] - words[i]["s"] < 15), None)
        if j is None: i += 1; continue
        print(f"CHECK possible retake: \"{' '.join(w['w'] for w in words[i:i + 4])}\" said at {words[i]['s']} and {words[j]['s']}; "
              f'to drop the first take add {{"start": {words[i]["s"]}, "end": {words[j]["s"]}}} to "cuts"'); i = j
    print(f"Filler sounds that will be cut: {sum(t in FILLERS for t in toks)}")

def srt(a):
    words = []
    sec = lambda t: sum(float(x) * k for x, k in zip(t.replace(",", ".").split(":"), (3600, 60, 1)))
    for block in re.split(r"\n\s*\n", open(a.file, encoding="utf-8-sig").read().replace("\r", "")):
        m = re.search(r"([\d:,.]+)\s*-->\s*([\d:,.]+)[^\n]*\n(.+)", block, re.S)
        if not m: continue
        s, e, toks = sec(m[1]), sec(m[2]), re.sub(r"<[^>]+>", "", m[3]).split()
        total, t = sum(len(x) for x in toks), s
        for x in toks:
            d = (e - s) * len(x) / total
            words.append({"w": x, "s": round(t, 3), "e": round(t + d, 3)}); t += d
    dump_words(words, a.out)
    print(len(words), "words ->", a.out, "(timing inside each subtitle line is estimated)")

# ---------- timeline ----------
def keep_frames(words, dur, plan, quiet=()):
    """Kept parts of the raw video as whole frames [a, b). Audio is cut on the same frames, so sync cannot drift."""
    n = int(dur * FPS + 1e-6); on = plan.get("cut_silence", True)
    drop = [(c["start"], c["end"]) for c in plan.get("cuts", [])]
    if plan.get("cut_fillers", True): drop += [(w["s"], w["e"]) for w in words if G.norm(w["w"]) in FILLERS]
    ws = [w for w in words if not any(a <= (w["s"] + w["e"]) / 2 < b for a, b in drop)]
    out = [[0.0, dur]]
    if on and ws:
        out = [[max(0, ws[0]["s"] - 0.15), ws[0]["e"] + 0.2]]
        for w in ws[1:]:
            if w["s"] - 0.12 <= out[-1][1] + 0.12: out[-1][1] = max(out[-1][1], w["e"] + 0.2)
            else: out.append([w["s"] - 0.12, w["e"] + 0.2])
        out[-1][1] = min(dur, out[-1][1] + 0.6)
    for a, b in drop + (list(quiet) if on else []):
        out = [r for x, y in out for r in ((x, min(y, a)), (max(x, b), y)) if r[1] > r[0]]
    fr = [(max(0, round(a * FPS)), min(n, round(b * FPS))) for a, b in sorted(out)]
    return [(a, b) for a, b in fr if b - a >= 3]

def remap(t, keep):
    acc = 0
    for a, b in keep:
        if t * FPS < a: return acc / FPS
        if t * FPS <= b: return acc / FPS + t - a / FPS
        acc += b - a
    return acc / FPS

def norm_items(items):
    return [({"text": i} if isinstance(i, str) else dict(i)) for i in items or []]

def align_items(items, words, s, e, keep, gap):
    """When each item appears: its own "at", else the moment it is spoken, else spread evenly."""
    ats, last = [], s
    for it in items:
        at = remap(it["at"], keep) if it.get("at") is not None else None
        if at is None:
            toks = [t for t in (G.norm(x) for x in it["text"].split()) if len(t) >= 3]
            at = next((w["s"] for w in words if last - 0.3 <= w["s"] < e - 0.3 and
                       any(difflib.SequenceMatcher(None, t, G.norm(w["w"])).ratio() >= 0.82 for t in toks)), None)
        if at is not None: last = at + 0.01
        ats.append(at)
    known = [(-1, s + gap)] + [(i, x) for i, x in enumerate(ats) if x is not None] + [(len(ats), max(s + gap, e - 0.8))]
    ats = [float(np.interp(i, [k for k, _ in known], [x for _, x in known])) for i in range(len(ats))]
    if all(i.get("at") is None for i in items) and len(known) == 2:
        ats = [s + gap + i * (max(0, e - s - gap - 0.8) / max(1, len(ats))) for i in range(len(ats))]
    for i in range(len(ats)): ats[i] = max(ats[i], s + gap + i * 0.15, ats[i - 1] + 0.12 if i else 0)
    return ats

def validate(plan, words, dur):
    err, warn, sc = [], [], sorted(plan.get("scenes", []), key=lambda s: s.get("start", 0))
    need = {"stat": ["value"], "compare": ["left", "right"], "screenshot": ["image"], "behind": ["word"], "broll": []}
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", plan.get("accent", "#FF6A1F")): err.append("accent must look like #FF6A1F")
    if plan.get("grade", "auto") not in ("auto", "warm", "cool", "none"): err.append("grade must be auto, warm, cool or none")
    if plan.get("mood", "calm") not in audio.CHORDS: err.append("mood must be calm, upbeat or dark")
    if plan.get("caption_style", "box") not in ("box", "clean"): err.append("caption_style must be box or clean")
    m = plan.get("music")
    if m and m != "none" and not os.path.exists(m): err.append(f"missing music file: {m}")
    said = {G.norm(w["w"]) for w in words} | {re.sub(r"\D", "", w["w"]) for w in words}
    for i, s in enumerate(sc):
        n = f"scene {i + 1} ({s.get('type')} at {s.get('start')})"
        if s.get("type") not in G.SCENES: err.append(f"{n}: unknown type, use one of {', '.join(G.SCENES)}"); continue
        if not all(isinstance(s.get(k), (int, float)) for k in ("start", "end")): err.append(f"{n}: start and end are required"); continue
        for k in need.get(s["type"], []):
            if not s.get(k): err.append(f"{n}: '{k}' is required")
        if s["type"] == "broll" and not (s.get("image") or s.get("video")): err.append(f"{n}: needs image or video")
        for k in ("image", "video"):
            if s.get(k) and not os.path.exists(s[k]): err.append(f"{n}: missing file {s[k]}")
        if s["end"] > dur + 0.05 or s["end"] - s["start"] < 0.8: err.append(f"{n}: must be at least 0.8 s long and inside the {dur:.1f} s video")
        if i and s["start"] < sc[i - 1]["end"] - 0.01: err.append(f"{n}: overlaps the scene before it")
        if plan.get("hook") and s["start"] < G.HOOK_END: warn.append(f"{n}: starts while the hook is still on screen")
        if plan.get("cta") and s["end"] > plan["cta"]["start"]: err.append(f"{n}: must end before the CTA")
        shown = [s.get(k) for k in ("title", "accent", "value", "label", "word", "small")]
        for src in (s, s.get("left") or {}, s.get("right") or {}):
            its = [x["text"] for x in norm_items(src.get("items"))]; shown += its + ([src.get("title")] if src is not s else [])
            lim = 3 if src is not s else 4
            if len(its) > lim: err.append(f"{n}: at most {lim} items")
        for x in " ".join(str(v) for v in shown if v).split():
            d = re.sub(r"\D", "", x)
            if d and d not in said: warn.append(f"{n}: '{x}' is on screen but that number is not in the transcript; make sure it was said")
    if sc:
        share = sum(s.get("end", 0) - s.get("start", 0) for s in sc if s.get("type") in G.FULL + ("broll",)) / dur
        if share > 0.5: warn.append(f"full-screen scenes cover {share:.0%} of the video; show the speaker more")
    for x in warn: print("WARNING", x)
    if err: sys.exit("PLAN ERRORS\n- " + "\n- ".join(err))

def resolve(plan, words, keep):
    """Plan and words moved to the edited timeline, with every derived time filled in."""
    plan = json.loads(json.dumps(plan)); total = sum(b - a for a, b in keep) / FPS
    gone = [(c["start"], c["end"]) for c in plan.get("cuts", [])]; fill = plan.get("cut_fillers", True)
    words = [{"w": w["w"], "s": remap(w["s"], keep), "e": remap(w["e"], keep)} for w in words
             if not any(a <= (w["s"] + w["e"]) / 2 < b for a, b in gone) and not (fill and G.norm(w["w"]) in FILLERS)]
    G.mark_keywords(words, plan.get("keywords", [])); scenes = sorted(plan.get("scenes", []), key=lambda s: s["start"])
    for s in scenes:
        s["start"], s["end"] = remap(s["start"], keep), remap(s["end"], keep)
        if s["end"] - s["start"] < 0.5: sys.exit(f"Scene {s['type']} is almost empty after cutting silence. Move or lengthen it.")
        gap = 0.5 if s["type"] == "compare" else 0.4 if s["type"] == "card" else 0.7
        parts = [s["left"], s["right"]] if s["type"] == "compare" else [s]
        its = [norm_items(p.get("items")) for p in parts]
        ats = align_items([i for x in its for i in x], words, s["start"], s["end"], keep, gap)
        for p, x in zip(parts, its):
            p["items"], p["_at"], ats = [i["text"] for i in x], ats[:len(x)], ats[len(x):]
        if s["type"] == "stat": s["value"] = str(s["value"])
    plan["scenes"] = scenes
    if plan.get("cta"): plan["cta"]["start"] = remap(plan["cta"]["start"], keep)
    breaks = [x for s in scenes for x in (s["start"], s["end"])]
    marks = [0.0]; cuts = list(np.cumsum([b - a for a, b in keep])[:-1] / FPS)
    for m in sorted([(b, 0) for b in breaks] + [(c, 1.2) for c in cuts]):  # no zoom flicker when cuts come close together
        if m[0] - marks[-1] > max(m[1], 0.01): marks.append(float(m[0]))
    return plan, words, G.group_words(words, breaks), marks, total

# ---------- analysis of the raw video ----------
def make_base(raw, info, d):
    """Constant 30 fps, upright, BT.709, never enlarged. Every later step can seek in it frame-accurately."""
    base, voice = os.path.join(d, "base.mp4"), os.path.join(d, "voice.wav")
    k = min(1.0, max(W / info["w"], H / info["h"])); bw, bh = (int(info[x] * k / 2 + 0.5) * 2 for x in "wh")
    if not os.path.exists(base):
        print("preparing video...", flush=True); vf = f"fps={FPS}:start_time=0,"
        if info["trc"] in ("arib-std-b67", "smpte2084"):
            if " zscale " not in subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout:
                print("WARNING: HDR video, but this ffmpeg has no zscale filter; colours will look flat")
            else: vf += "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"
        vf += f"scale={bw}:{bh}:flags=lanczos:out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p,{TAG709}"
        run("-i", raw, "-map", "0:v:0", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", 13, "-g", 15, "-bf", 0, "-f", "mp4", base + ".tmp")
        os.replace(base + ".tmp", base)
    if not os.path.exists(voice):
        run("-i", raw, "-map", "0:a:0", "-ac", 1, "-ar", audio.SR, "-af", "aresample=async=1:first_pts=0", "-f", "wav", voice + ".tmp")
        os.replace(voice + ".tmp", voice)
    return base, voice, bw, bh

def follow(seen):
    """Picks the face that is there most of the time and follows only that one, ignoring posters, helmets and passers-by."""
    mid = lambda f: (f[0] + f[2]) / 2; wide = lambda f: f[2] - f[0]
    near = lambda f, g, k: abs(mid(f) - mid(g)) < k * wide(g) and 0.6 < wide(f) / wide(g) < 1.7
    every = [(k, f) for k, fs in seen.items() for f in fs]
    if not every: return {}
    def support(f): return sum(max((g[4] - 0.6 for g in fs if near(g, f, 0.6)), default=0) for fs in seen.values()) * wide(f) ** 0.5
    k0, f0 = max(every[:: max(1, len(every) // 150)], key=lambda x: support(x[1])); got = {k0: f0}
    for ks in (sorted(k for k in seen if k > k0), sorted((k for k in seen if k < k0), reverse=True)):
        cur, miss = f0, 0
        for k in ks:
            ok = [f for f in seen[k] if near(f, cur, 0.8 + 0.4 * min(miss, 5))]; miss += 1
            if ok: cur, miss = min(ok, key=lambda f: abs(mid(f) - mid(cur))), 0; got[k] = cur
    return got

def analyse(base, bw, bh, d):
    """Shots, a steady face track and brightness. Boxes are fractions of the base frame."""
    path = os.path.join(d, f"track-{int(os.path.getmtime(__file__))}.json")  # new code, new analysis
    if os.path.exists(path): return load(path)
    import cv2
    print("finding the speaker's face...", flush=True)
    w = 480 if bw < bh else 854; h = int(w * bh / bw / 2) * 2
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", base, "-vf", f"scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    det = cv2.FaceDetectorYN.create(FACE_MODEL, "", (w, h), 0.7)
    shots, faces, hist, prev, n = [0], {}, np.zeros(256), None, 0; recent = [2.0]
    while len(buf := p.stdout.read(w * h * 3)) == w * h * 3:
        im = np.frombuffer(buf, np.uint8).reshape(h, w, 3); g = cv2.cvtColor(cv2.resize(im, (64, 64)), cv2.COLOR_BGR2GRAY)
        if prev is not None:
            diff = np.abs(g.astype(int) - prev).mean()  # a cut is a jump compared with the frames just before it
            if n - shots[-1] > 5 and (diff > 28 or diff > max(6, 5 * np.median(recent))): shots.append(n)
            recent = (recent + [diff])[-15:]
        prev = g.astype(int)
        if (n - shots[-1]) % 6 == 0:
            f = det.detect(im)[1]; hist += np.bincount(g.ravel(), minlength=256)
            faces[n] = [[float(v) for v in (b[0] / w, b[1] / h, (b[0] + b[2]) / w, (b[1] + b[3]) / h, b[14])]
                        for b in (f if f is not None else []) if b[3] > 0.05 * h]
        n += 1
    if p.wait() or not n: sys.exit("Could not read the prepared video.")
    track = []
    for a, b in zip(shots, shots[1:] + [n]):
        got = follow({k: faces.get(k, []) for k in range(a, b, 6)}); ks = sorted(got)
        if len(ks) < max(1, 0.3 * len(range(a, b, 6))): track.append(None); continue
        v = np.array([got[k][:4] for k in ks]); cx = (v[:, 0] + v[:, 2]) / 2
        if np.ptp(np.percentile(cx, [5, 95])) < 0.35 * np.median(v[:, 2] - v[:, 0]) or b - a < 30:
            track.append([[round(float(x), 4) for x in np.median(v, 0)]])  # tripod shot: keep the camera still
        else:
            f = np.stack([np.interp(range(a, b), ks, v[:, i]) for i in range(4)], 1)
            r = 45; kern = np.exp(-0.5 * (np.arange(-r, r + 1) / 18) ** 2); kern /= kern.sum()
            f = np.stack([np.convolve(np.pad(f[:, i], r, "edge"), kern, "valid") for i in range(4)], 1)
            track.append(np.round(f, 4).tolist())
    for i, tr in enumerate(track):  # a fade or a blink of a shot borrows the framing next to it
        ends = shots[1:] + [n]
        if tr is None and ends[i] - shots[i] < 20:
            if i + 1 < len(track) and track[i + 1]: track[i] = [track[i + 1][0]]
            elif i and track[i - 1]: track[i] = [track[i - 1][-1]]
    c = np.cumsum(hist) / hist.sum()
    out = {"n": n, "shots": shots, "track": track, "lo": int(np.searchsorted(c, 0.02)), "hi": int(np.searchsorted(c, 0.98)),
           "mean": float((hist * np.arange(256)).sum() / hist.sum())}
    dump(out, path); return out

def face_at(an, i):
    k = int(np.searchsorted(an["shots"], i, "right")) - 1; tr = an["track"][k]
    return tr and tr[min(len(tr) - 1, i - an["shots"][k])]

def make_grade(style, an):
    """Returns (lookup table for R, G, B; saturation)."""
    v = np.arange(256) / 255
    if style == "none": return None
    if style == "auto":  # gentle: half-way to full range, small exposure correction
        lo, hi = min(16, an["lo"] * 0.5) / 255, max(225, 255 - (255 - an["hi"]) * 0.5) / 255
        mean = min(0.9, max(0.1, (an["mean"] / 255 - lo) / (hi - lo)))
        x = np.clip((v - lo) / (hi - lo), 0, 1) ** np.clip(math.log(0.44) / math.log(mean), 0.88, 1.10)
        rgb, sat = (1, 1, 1), 1.06
    else: x, sat = np.clip((v - 0.5) * 1.07 + 0.5, 0, 1), 1.10; rgb = (1.03, 1, 0.96) if style == "warm" else (0.97, 1, 1.03)
    return [int(round(min(1, max(0, y)) * 255)) for g in rgb for y in x * g], sat

# ---------- composing frames ----------
class Reel:
    """Everything a worker needs to draw any output frame on its own."""
    def __init__(self, c):
        self.__dict__.update(c); self.index = [i for a, b in self.keep for i in range(a, b)]
        self.accent = tuple(int(self.plan.get("accent", "#FF6A1F")[i:i + 2], 16) for i in (1, 3, 5)); self.assets = {}
        for i, s in enumerate(self.plan["scenes"]):
            s["_i"] = i
            if s["type"] == "card":  # one steady position per scene, taken from where the face is on screen
                n0, n1 = int(s["start"] * FPS), min(len(self.index), int(s["end"] * FPS))
                fs = [f for f in (self.view(n)[1] for n in range(n0, n1, 6)) if f]
                s["_face"] = [float(x) for x in np.median(fs, 0)] if fs else None
                s["_box"] = G.card_box(s, s["_face"])

    def view(self, n):
        """Crop box in the base for output frame n, and the face box on the 1080x1920 output."""
        t, i, bw, bh = n / FPS, self.index[n], self.bw, self.bh; f = face_at(self.an, i)
        wh = min(bh, bw * H / W); ww = wh * W / H; focus = self.plan.get("focus_x")
        fx = (f[0] + f[2]) / 2 * bw if f else bw / 2
        x0 = (bw - ww) * float(focus) if focus is not None else max(0, min(bw - ww, fx - ww / 2)); y0 = (bh - wh) / 2
        k = int(np.searchsorted(self.marks, t + 1e-6, "right")) - 1; since = t - self.marks[k]
        z = 1 + min(since, 6) * 0.006
        if k % 2: z += 0.12 + 0.05 * (1 - ease(since / 0.25))
        ax = max(x0, min(x0 + ww, fx)); ay = max(y0, min(y0 + wh, (f[1] + f[3]) / 2 * bh)) if f else y0 + 0.35 * wh
        x0, y0, ww, wh = ax - (ax - x0) / z, ay - (ay - y0) / z, ww / z, wh / z; q = W / ww
        face = f and [(f[0] * bw - x0) * q, (f[1] * bh - y0) * q, (f[2] * bw - x0) * q, (f[3] * bh - y0) * q]
        if face and (face[2] < 100 or face[0] > W - 100): face = None
        return (x0, y0, x0 + ww, y0 + wh), face

    def frames(self, ns):
        """Yields (n, base image) for increasing output frame numbers."""
        size, i = self.bw * self.bh * 3, 0
        while i < len(ns):
            j = i + 1
            while j < len(ns) and self.index[ns[j]] == self.index[ns[j - 1]] + 1: j += 1
            p = subprocess.Popen(["ffmpeg", "-v", "error", "-threads", "2", "-ss", f"{max(0, self.index[ns[i]] - 0.5) / FPS:.5f}", "-i", self.base,
                                  "-frames:v", str(j - i), "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
            try:
                for n in ns[i:j]:
                    buf = p.stdout.read(size)
                    if len(buf) < size: raise RuntimeError(f"base video ended early at output frame {n}")
                    yield n, Image.frombytes("RGB", (self.bw, self.bh), buf)
            finally: p.kill(); p.stdout.close(); p.wait()
            i = j

    def crop(self, n, im, size=(W, H)):
        return im.resize(size, Image.BICUBIC, box=self.view(n)[0])

    def scene(self, n): return next((s for s in self.plan["scenes"] if s["start"] <= n / FPS < s["end"]), None)

    def asset(self, s, t):
        if s.get("video"):
            d = os.path.join(self.segs, f"broll{s['_i']}"); m = len(os.listdir(d))
            return Image.open(os.path.join(d, f"{min(m, int((t - s['start']) * FPS) + 1):05d}.jpg"))
        if s["_i"] not in self.assets: self.assets[s["_i"]] = Image.open(s["image"]).convert("RGB")
        return self.assets[s["_i"]]

    def cutout(self, n, frame):
        """Speaker with transparent background. The mask is averaged with its neighbours, which removes edge flicker."""
        get = lambda k: np.asarray(Image.open(p), np.float32) / 255 if os.path.exists(p := os.path.join(self.segs, f"matte{k:06d}.png")) else None
        m = get(n)
        if m is None: return None
        acc, w = m * 2, 2
        for k in (n - 1, n + 1):
            o = get(k)
            if o is not None and np.abs(o - m).mean() < 0.04: acc, w = acc + o, w + 1
        m = np.clip((acc / w - 0.12) / 0.76, 0, 1)
        cut = frame.convert("RGBA"); cut.putalpha(Image.fromarray((m * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC)); return cut

    def draw(self, n, im):
        t, plan, accent = n / FPS, self.plan, self.accent; frame, face = self.crop(n, im), self.view(n)[1]
        if self.grade: frame = ImageEnhance.Color(frame.point(self.grade[0])).enhance(self.grade[1])
        sc = self.scene(n); kind = sc["type"] if sc else "talk"
        if kind == "broll": img = G.cover(self.asset(sc, t), 0 if sc.get("video") else t - sc["start"])
        elif kind in G.FULL:
            img = G.full(sc, t, accent, frame, face, self.asset(sc, t) if kind == "screenshot" else None)
            edge = min(t - sc["start"], sc["end"] - t)
            if edge < 0.27:
                q = ease(edge / 0.27)
                if kind == "full_cream":  # morph out of a pill
                    bw, bh = 200 + (W - 200) * q, 30 + (H - 30) * q; m = Image.new("L", (W, H), 0); y = 210 * (1 - q)
                    ImageDraw.Draw(m).rounded_rectangle(((W - bw) / 2, y, (W + bw) / 2, y + bh), int(40 * (1 - q)), fill=255)
                    img = Image.composite(img, frame.convert("RGBA"), m)
                else: img = Image.blend(frame.filter(ImageFilter.GaussianBlur(22 * q)).convert("RGBA"), img, q)
        else:
            img = frame.convert("RGBA")
            if kind == "behind": G.behind(img, sc, t, accent, self.cutout(n, frame))
        if kind not in G.FULL: img.alpha_composite(G.shade(), (0, H - 860))
        if kind == "card": G.card(img, sc, t, accent, sc["_face"])
        G.hook(img, plan, t, accent, face); G.cta(img, plan, t, accent)
        if plan.get("captions", True): G.captions(img, t, self.groups, accent, plan.get("caption_style", "box"), kind in G.FULL)
        if sc and kind in ("behind", "broll") and t - sc["start"] < 0.2:
            img = Image.blend(img, Image.new("RGBA", (W, H), (255, 248, 235, 255)), 0.6 * (1 - (t - sc["start"]) / 0.2))
        return img.convert("RGB")

_reel = None
def _init(c):
    global _reel; _reel = Reel(c)

def _chunk(k):
    """Renders one independent piece of the video."""
    r, dst = _reel, os.path.join(_reel.segs, f"seg{k:04d}.mp4")
    ns = list(range(k * CHUNK, min(len(r.index), (k + 1) * CHUNK)))
    e = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                          "-vf", f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,{TAG709}", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                          "-threads", "2", "-video_track_timescale", "30000", "-f", "mp4", dst + ".tmp"], stdin=subprocess.PIPE)
    for n, im in r.frames(ns): e.stdin.write(r.draw(n, im).tobytes())
    e.stdin.close()
    if e.wait(): raise RuntimeError("video encoding failed")
    os.replace(dst + ".tmp", dst); return k

def _still(n):
    im = next(_reel.frames([n]))[1]; return n, _reel.draw(n, im)

def make_mattes(reel, ns, stop):
    """Person masks for 'behind' scenes, computed on the exact crop that will be shown. Returns False when out of time."""
    path = lambda n: os.path.join(reel.segs, f"matte{n:06d}.png"); ns = [n for n in ns if not os.path.exists(path(n))]
    if not ns: return True
    try:
        import cv2
        from rembg import new_session, remove
        ses = new_session("u2net_human_seg")
    except Exception as e:
        print("WARNING: person cut-out unavailable, big words will sit in front of the speaker:", e); return True
    print(f"cutting out the speaker ({len(ns)} frames)...", flush=True)
    for n, im in reel.frames(ns):
        if stop(): return False
        m = np.asarray(remove(reel.crop(n, im, (540, 960)), session=ses, only_mask=True).convert("L")); f = reel.view(n)[1]
        if f:  # keep only the person whose face it is
            lab = cv2.connectedComponents((m > 100).astype(np.uint8))[1]
            k = lab[min(959, max(0, int((f[1] + f[3]) / 4))), min(539, max(0, int((f[0] + f[2]) / 4)))]
            if k: m = np.where(cv2.dilate((lab == k).astype(np.uint8), np.ones((9, 9))) > 0, m, 0).astype(np.uint8)
        Image.fromarray(m).save(path(n) + ".tmp", "PNG"); os.replace(path(n) + ".tmp", path(n))
    return True

middle = lambda s: int((s["start"] + s["end"]) / 2 * FPS)

def place_words(reel):
    """Chooses where each 'behind' word sits, using the finished person masks."""
    for s in reel.plan["scenes"]:
        if s["type"] != "behind": continue
        f = os.path.join(reel.segs, f"matte{middle(s):06d}.png")
        s["_place"] = G.place_behind(s, Image.open(f).resize((W, H)) if os.path.exists(f) else None)
        if s["_place"][1]: print(f"NOTE: no room behind the head for '{s['word']}', it is shown in front on the chest")

def worker_count(asked):
    n = max(1, min(6, (os.cpu_count() or 2) - 2))
    try: n = min(n, max(1, int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 0.9e9)))
    except (ValueError, OSError, AttributeError): pass
    return asked or n

def events(plan):
    ev = [(0.0, "boom"), (0.15, "ding")] if plan.get("hook") else []
    for s in plan["scenes"]:
        a, b, k = s["start"], s["end"], s["type"]
        if k in G.FULL: ev += [(a - 0.3, "whoosh"), (a, "boom"), (b - 0.3, "whoosh")]
        else: ev += [(a - 0.05, "whoosh")] if k == "card" else [(a - 0.25, "whoosh"), (a, "boom" if k == "behind" else "pop")]
        if k == "stat": ev += [(a + 0.3 + i * 0.09, "tick") for i in range(11)] + [(a + 1.4, "ding")]
        for p in ([s["left"], s["right"]] if k == "compare" else [s]): ev += [(x, "pop") for x in p["_at"]]
    if plan.get("cta"):
        c = plan["cta"]; ev += [(c["start"] - 0.8, "riser"), (c["start"], "pop"), (c["start"] + 0.5, "ding")]
        ev += [(c["start"] + 0.4 + i / 10, "tick") for i in range(len(c.get("keyword", "")))]
    return ev

def previews(reel, spec):
    N = len(reel.index)
    if spec != "auto": ts = [float(x) for x in spec.split(",")]
    else:
        ts = [1.2] + [s["end"] - min(0.4, 0.3 * (s["end"] - s["start"])) for s in reel.plan["scenes"]]
        if reel.plan.get("cta"): ts.append(min(N / FPS - 0.1, reel.plan["cta"]["start"] + 1.8))
        free = [n for n in range(int(G.HOOK_END * FPS) + 5, N, 45) if not reel.scene(n)]; ts += [n / FPS for n in free[:: max(1, len(free) // 3)][:3]]
    return sorted({min(N - 1, max(0, int(t * FPS))) for t in ts})

def pauses(video, plan):
    return audio.quiet_spans(audio.read_audio(video, filters="aresample=async=1:first_pts=0")) if plan.get("cut_silence", True) else []

def prepare(a):
    words, plan, info = load(a.words), load(a.plan), probe(a.video)
    if not info["audio"]: sys.exit("The raw video has no audio track.")
    if not words: sys.exit("words.json is empty.")
    validate(plan, words, info["dur"]); return words, plan, info

def check(a):
    words, plan, info = prepare(a); keep = keep_frames(words, info["dur"], plan, pauses(a.video, plan)); p, *_, total = resolve(plan, words, keep)
    print(f"PLAN OK: {info['dur']:.1f}s raw -> {total:.1f}s edited, {len(keep) - 1} cuts")
    for s in p["scenes"]:
        its = list(zip(s["items"], s["_at"])) if "_at" in s else [x for k in ("left", "right") for x in zip(s[k]["items"], s[k]["_at"])]
        print(f"  {s['start']:6.2f}-{s['end']:6.2f} {s['type']:11}", ", ".join(f"{t}@{x:.2f}" for t, x in its))

def render(a):
    began = time.time(); stop = lambda: bool(a.budget) and time.time() - began > a.budget
    def pause(msg): print(f"PAUSED {msg}. Run the same command again to continue."); sys.exit(3)
    words, plan, info = prepare(a); st = os.stat(a.video); work = a.out + ".work"
    d = os.path.join(work, "src-" + hashlib.md5(f"{os.path.abspath(a.video)}{st.st_size}{st.st_mtime}".encode()).hexdigest()[:8]); os.makedirs(d, exist_ok=True)
    base, voice, bw, bh = make_base(a.video, info, d); an = analyse(base, bw, bh, d)
    if not any(an["track"]): print("WARNING: no face found; framing uses the centre. Set focus_x / y by hand if needed.")
    keep = [(x, min(y, an["n"])) for x, y in keep_frames(words, info["dur"], plan, pauses(a.video, plan)) if x < an["n"]]
    rplan, _, groups, marks, total = resolve(plan, words, keep)
    files = [s[k] for s in rplan["scenes"] for k in ("image", "video") if s.get(k)] + [os.path.join(HERE, x) for x in ("edit.py", "graphics.py")]
    sig = json.dumps([words, plan, d, [(f, os.path.getmtime(f)) for f in files]], sort_keys=True)
    segs = os.path.join(work, "cut-" + hashlib.md5(sig.encode()).hexdigest()[:8]); os.makedirs(segs, exist_ok=True)
    for i, s in enumerate(rplan["scenes"]):
        b = os.path.join(segs, f"broll{i}")
        if s.get("video") and not os.path.exists(b):
            shutil.rmtree(b + ".tmp", ignore_errors=True); os.makedirs(b + ".tmp")
            run("-ss", s.get("from", 0), "-i", s["video"], "-t", s["end"] - s["start"] + 0.1, "-vf",
                f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", "-q:v", 2, os.path.join(b + ".tmp", "%05d.jpg"))
            if not os.listdir(b + ".tmp"): sys.exit(f"No frames in {s['video']}")
            os.replace(b + ".tmp", b)
    ctx = {"plan": rplan, "groups": groups, "marks": marks, "keep": keep, "an": an, "base": base, "bw": bw, "bh": bh, "segs": segs,
           "grade": make_grade(plan.get("grade", "auto"), an)}
    reel = Reel(ctx); N = len(reel.index); jobs = worker_count(a.workers); pool = mp.get_context("spawn")
    mids = sorted(middle(s) for s in rplan["scenes"] if s["type"] == "behind")
    is_behind = lambda n: (s := reel.scene(n) or {}).get("type") == "behind" and not s.get("_place", (0, False))[1]

    if a.preview:
        ns = previews(reel, a.preview); make_mattes(reel, mids, lambda: False); place_words(reel)
        make_mattes(reel, [n for n in ns if is_behind(n)], lambda: False)
        with pool.Pool(min(jobs, len(ns)), _init, (ctx,)) as p: stills = p.map(_still, ns, 1)
        cols = min(5, len(stills)); sheet = Image.new("RGB", (cols * 370, math.ceil(len(stills) / cols) * 680), (40, 40, 40))
        for i, (n, im) in enumerate(stills):
            im = im.resize((360, 640)); dr = ImageDraw.Draw(im)
            for y in (G.SAFE_TOP, G.SAFE_BOTTOM): dr.line((0, y / 3, 360, y / 3), fill=(0, 255, 255))
            sheet.paste(im, (i % cols * 370 + 5, i // cols * 680 + 35))
            ImageDraw.Draw(sheet).text((i % cols * 370 + 10, i // cols * 680 + 5), f"{n / FPS:.1f}s {(reel.scene(n) or {'type': 'talk'})['type']}", font=G.font(22), fill=(255, 255, 255))
        out = os.path.splitext(a.out)[0] + "_preview.jpg"; sheet.save(out, quality=90); print("PREVIEW:", out, "(cyan lines = app buttons beyond them)"); return

    if not make_mattes(reel, mids, stop): pause("while cutting out the speaker")
    place_words(reel)
    if not make_mattes(reel, [n for n in range(N) if is_behind(n)], stop): pause("while cutting out the speaker")
    todo = [k for k in range(math.ceil(N / CHUNK)) if not os.path.exists(os.path.join(segs, f"seg{k:04d}.mp4"))]
    if todo:
        print(f"rendering {total:.1f}s with {min(jobs, len(todo))} workers", flush=True)
        with pool.Pool(min(jobs, len(todo)), _init, (ctx,)) as p:
            left, live, done = todo[:], [], 0
            while left or live:
                while left and len(live) < jobs and not stop(): live.append(p.apply_async(_chunk, (left.pop(0),)))
                if not live: pause(f"with {len(left)} of {math.ceil(N / CHUNK)} parts left")
                for r in [r for r in live if r.ready()]:
                    r.get(); live.remove(r); done += 1; print(f"part {done}/{len(todo)}", flush=True)
                time.sleep(0.05)
    lst, silent, wav = (os.path.join(segs, x) for x in ("list.txt", "video.mp4", "mix.wav"))
    with open(lst, "w") as f: f.writelines(f"file 'seg{k:04d}.mp4'\n" for k in range(math.ceil(N / CHUNK)))
    run("-f", "concat", "-safe", 0, "-i", lst, "-c", "copy", silent)
    clean = os.path.join(d, f"voice-{'clean' if plan.get('denoise', True) else 'soft'}.wav")
    if not os.path.exists(clean): audio.clean_voice(voice, clean + ".tmp", plan.get("denoise", True)); os.replace(clean + ".tmp", clean)
    full, sp, parts = audio.read_audio(clean), audio.SR // FPS, []
    for x, y in keep:
        v = full[x * sp:y * sp]; v = np.pad(v, (0, (y - x) * sp - len(v))).copy(); r = np.linspace(0, 1, 240); v[:240] *= r; v[-240:] *= r[::-1]; parts.append(v)
    audio.mix(np.concatenate(parts), events(rplan), plan, wav)
    tmp = os.path.splitext(a.out)[0] + ".part.mp4"
    run("-i", silent, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-t", f"{N / FPS:.4f}", "-movflags", "+faststart", tmp)
    os.replace(tmp, a.out); qa(a.out, N)
    if not a.keep_work: shutil.rmtree(work)
    print(f"DONE: {a.out} ({total:.1f}s, took {time.time() - began:.0f}s)")

def qa(path, frames):
    s = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-count_packets", "-show_streams", "-of", "json", path]))["streams"]
    v, u = (next(x for x in s if x["codec_type"] == k) for k in ("video", "audio")); lufs, peak = audio.loudness(path)
    gap = abs(float(v["duration"]) - float(u["duration"])); bad = []
    if int(v["nb_read_packets"]) != frames: bad.append(f"{v['nb_read_packets']} frames, expected {frames}")
    if gap > 0.06: bad.append(f"audio and video lengths differ by {gap:.2f}s")
    if abs(lufs - audio.TARGET_LUFS) > 1.5: bad.append(f"loudness {lufs}")
    if peak > -0.3: bad.append(f"peak {peak}")
    if v.get("color_space") != "bt709": bad.append("colour tag missing")
    print(f"QA {'PROBLEM: ' + '; '.join(bad) if bad else 'OK'} | {v['width']}x{v['height']} {v['color_space']} | {lufs} LUFS, peak {peak} dB | length gap {gap * 1000:.0f} ms")

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = p.add_subparsers(required=True)
    x = sp.add_parser("transcribe"); x.add_argument("video"); x.add_argument("-o", "--out", default="words.json"); x.add_argument("--language")
    x.add_argument("--model", help="default: large-v3 for ur/hi/pa, else large-v3-turbo; 'small' is quick but weak"); x.add_argument("--vocab", help="names and terms said in the video"); x.set_defaults(fn=transcribe)
    x = sp.add_parser("srt"); x.add_argument("file"); x.add_argument("-o", "--out", default="words.json"); x.set_defaults(fn=srt)
    x = sp.add_parser("check"); x.add_argument("video"); x.add_argument("words"); x.add_argument("plan"); x.set_defaults(fn=check)
    x = sp.add_parser("render"); x.add_argument("video"); x.add_argument("words"); x.add_argument("plan"); x.add_argument("-o", "--out", default="final.mp4")
    x.add_argument("--preview", help="'auto' or edited-timeline seconds like 1,5,9"); x.add_argument("--budget", type=float, help="seconds per run; pauses and resumes")
    x.add_argument("--workers", type=int); x.add_argument("--keep-work", action="store_true"); x.set_defaults(fn=render)
    a = p.parse_args(); a.fn(a)

if __name__ == "__main__": main()
