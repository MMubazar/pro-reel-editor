"""Everything drawn on a frame: captions, scenes, hook, CTA. Times are on the edited timeline."""
import os, random, re
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
SAFE_TOP, SAFE_BOTTOM = 210, 1580  # outside this, Instagram / TikTok put their own buttons and text
CAP_Y, HOOK_END = 1480, 2.2
FONTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "fonts")
CREAM, INK, DARK, WHITE = (248, 239, 226), (24, 20, 18), (16, 7, 3), (255, 255, 255)
FULL = ("full_dark", "full_cream", "stat", "compare", "screenshot")
SCENES = FULL + ("card", "behind", "broll")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")

@lru_cache(None)
def font(size, serif=False, weight=800):
    f = ImageFont.truetype(os.path.join(FONTS, "InstrumentSerif-Italic.ttf" if serif else "InterTight.ttf"), size)
    if not serif: f.set_variation_by_axes([weight])
    return f

@lru_cache(None)
def fit(s, size, maxw, serif=False, weight=800):
    while size > 24 and font(size, serif, weight).getlength(s) > maxw: size -= 2
    return font(size, serif, weight)

clamp = lambda x: max(0.0, min(1.0, x))
ease = lambda x: 1 - (1 - clamp(x)) ** 3
def back(x):
    x = clamp(x) - 1
    return 1 + 2.7 * x ** 3 + 1.7 * x ** 2

def on_color(c):
    """Readable text colour on top of c."""
    return INK if 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] > 165 else WHITE

def fade(img, a):
    if a < 1: img.putalpha(img.getchannel("A").point(lambda v: int(v * max(0, a))))
    return img

@lru_cache(256)
def text_patch(s, f, fill, shadow, anchor):
    x0, y0, x1, y1 = f.getbbox(s, anchor=anchor); pad = 28
    ox, oy = int(x0) - pad, int(y0) - pad
    l = Image.new("RGBA", (int(x1 - x0) + 2 * pad, int(y1 - y0) + 2 * pad), (0, 0, 0, 0))
    if shadow:
        ImageDraw.Draw(l).text((-ox, 5 - oy), s, font=f, fill=(0, 0, 0, 215), anchor=anchor, stroke_width=3)
        l = l.filter(ImageFilter.GaussianBlur(7))
    ImageDraw.Draw(l).text((-ox, -oy), s, font=f, fill=fill + (255,), anchor=anchor)
    return l, ox, oy

def paste(img, l, x, y):
    """alpha_composite that accepts positions partly outside the frame."""
    x, y = int(x), int(y); cx, cy = max(0, -x), max(0, -y)
    if cx < l.width and cy < l.height and x < img.width and y < img.height:
        img.alpha_composite(l, (max(0, x), max(0, y)), (cx, cy))

def text(img, xy, s, f, fill, alpha=1.0, shadow=False, anchor="mm", scale=1.0, blur=0):
    if alpha <= 0 or not s: return
    l, ox, oy = text_patch(s, f, fill, shadow, anchor)
    if alpha < 1 or blur: l = l.copy()
    if blur: l = l.filter(ImageFilter.GaussianBlur(blur))
    fade(l, alpha)
    if scale != 1:
        l = l.resize((max(1, int(l.width * scale)), max(1, int(l.height * scale))), Image.BICUBIC); ox, oy = ox * scale, oy * scale
    paste(img, l, xy[0] + ox, xy[1] + oy)

def pop(img, xy, s, f, fill, p):
    """Entrance: vertical stretch + blur that settles in 6 frames."""
    if p <= 0 or not s: return
    if p >= 1: return text(img, xy, s, f, fill, 1, True)
    l, ox, oy = text_patch(s, f, fill, True, "mm"); k = 1 + 0.9 * (1 - ease(p))
    l = l.resize((l.width, int(l.height * k)), Image.BILINEAR).filter(ImageFilter.BoxBlur(int(10 * (1 - p))))
    paste(img, fade(l, p), xy[0] + ox, xy[1] + oy * k)

def panel(img, box, r, fill, outline=None, width=0):
    """Anti-aliased, properly blended rounded rectangle."""
    x0, y0, x1, y1 = (int(v) for v in box); w, h = x1 - x0, y1 - y0
    if w < 4 or h < 4: return
    paste(img, _panel(w, h, int(min(r, w / 2, h / 2)), tuple(fill), outline and tuple(outline), width), x0, y0)

@lru_cache(64)
def _panel(w, h, r, fill, outline, width):
    m = Image.new("L", (w * 2, h * 2), 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), r * 2, fill=255)
    a = fill[3] if len(fill) > 3 else 255
    l = Image.new("RGBA", (w, h), (outline or fill)[:3] + (255,)); l.putalpha(m.resize((w, h), Image.LANCZOS))
    if outline and w > 2 * width + 4 and h > 2 * width + 4:
        i = _panel(w - 2 * width, h - 2 * width, max(1, r - width), fill[:3] + (255,), None, 0)
        l.paste(i.convert("RGB"), (width, width), i.getchannel("A"))
    return fade(l, a / 255)

# ---------- captions ----------
norm = lambda s: re.sub(r"[^\w]", "", s.lower())

def mark_keywords(words, keywords):
    """Sets w['key'] on every word of a keyword or key phrase."""
    toks = [norm(w["w"]) for w in words]
    for k in keywords:
        ks = [norm(x) for x in k.split() if norm(x)]
        for i in range(len(toks) - len(ks) + 1):
            if ks and toks[i:i + len(ks)] == ks:
                for j in range(i, i + len(ks)): words[j]["key"] = True

def group_words(words, breaks=()):
    """Short readable lines; never spans a pause, a sentence end or a scene change."""
    groups, g = [], []
    for w in words:
        if g and (len(g) >= 4 or w["s"] - g[-1]["e"] > 0.45 or sum(len(x["w"]) + 1 for x in g) + len(w["w"]) > 20
                  or g[-1]["w"][-1:] in ".?!۔؟" or any(g[0]["s"] < b - 0.05 <= w["s"] for b in breaks)):
            groups.append(g); g = []
        g.append(w)
    if g: groups.append(g)
    return groups

def captions(img, t, groups, accent, style="box", pill=False):
    cur = None
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0]["s"] if i + 1 < len(groups) else 1e9
        if g[0]["s"] - 0.04 <= t < min(nxt - 0.04, g[-1]["e"] + 0.5): cur = g
    if not cur: return
    size, gap = 74, 20
    width = lambda: sum(font(size).getlength(w["w"]) for w in cur) + gap * (len(cur) - 1)
    while width() > 840 and size > 34: size -= 2
    f, total = font(size), width(); x = (W - total) / 2
    y = CAP_Y + 18 * (1 - ease((t - cur[0]["s"] + 0.04) / 0.13))
    if pill: panel(img, (x - 34, y - size * 0.85, x + total + 34, y + size * 0.85), 28, INK + (235,))
    live = max((w for w in cur if t >= w["s"] - 0.04), key=lambda w: w["s"], default=None)
    for w in cur:
        wl = f.getlength(w["w"]); c = x + wl / 2; p = clamp((t - w["s"] + 0.04) / 0.12)
        col = accent if w.get("key") else WHITE
        if w is live and style == "box":
            grow = 6 * (1 - ease(p))
            panel(img, (x - 13 - grow, y - size * 0.62 - grow, x + wl + 13 + grow, y + size * 0.62 + grow), 18, accent + (255,))
            text(img, (c, y), w["w"], f, on_color(accent), 1, False)
        elif w is live: text(img, (c, y), w["w"], f, col, 1, not pill, scale=1 + 0.10 * (1 - ease(p)))
        else: text(img, (c, y), w["w"], f, col, 1.0 if t >= w["s"] else 0.62, not pill)
        x += wl + gap

# ---------- scenes ----------
def card_box(sc, face):
    """Above the head when it fits, otherwise on the chest. Never on the face."""
    h = 250 + 82 * len(sc["items"]); low = CAP_Y - 90 - h
    if sc.get("y") is not None: return int(sc["y"]), h
    if not face: return SAFE_TOP, h
    top_hit, low_hit = SAFE_TOP + h - face[1], face[3] - low  # pixels of face covered
    return (SAFE_TOP if top_hit <= max(0, low_hit) else low), h

def card(img, sc, t, accent, face):
    p = ease((t - sc["start"]) / 0.3) * ease((sc["end"] - t) / 0.25)
    top, full_h = sc["_box"] if "_box" in sc else card_box(sc, face)
    cw, ch = 220 + 740 * p, 20 + (full_h - 20) * p
    panel(img, ((W - cw) / 2, top, (W + cw) / 2, top + ch), 36, CREAM + (242,))
    a = clamp((p - 0.8) / 0.2); L = 100
    if a <= 0: return
    text(img, (L, top + 68), sc.get("title", ""), fit(sc.get("title", ""), 68, 880), INK, a, anchor="lm")
    text(img, (L, top + 150), sc.get("accent", ""), fit(sc.get("accent", ""), 82, 880, True), accent, a, anchor="lm")
    for i, (it, at) in enumerate(zip(sc["items"], sc["_at"])):
        q = ease((t - at) / 0.25)
        if q <= 0: continue
        y = top + 235 + i * 82 + 20 * (1 - q); al = q * a
        panel(img, (L, y - 34, W - L, y + 34), 18, (255, 252, 247, int(255 * al)))
        panel(img, (L + 22, y - 11, L + 44, y + 11), 11, accent + (int(255 * al),))
        text(img, (L + 68, y), it, fit(it, 40, 780, weight=600), INK, al, anchor="lm")
    prog = clamp((t - sc["start"]) / (sc["end"] - sc["start"]))
    panel(img, (L, top + full_h - 24, L + 880 * prog, top + full_h - 16), 4, accent + (int(255 * a),))

@lru_cache(None)
def background(dark, accent):
    bg = Image.new("RGB", (W, H), tuple(8 + c // 28 for c in accent) if dark else CREAM)
    g = Image.new("L", (W // 4, H // 4), 0)
    ImageDraw.Draw(g).ellipse((22, 10, 247, 225), fill=105 if dark else 45)
    g = g.filter(ImageFilter.GaussianBlur(47)).resize((W, H), Image.BICUBIC)
    bg.paste(Image.new("RGB", (W, H), accent), (0, 0), g)
    noise = Image.effect_noise((W, H), 5)  # hides banding in the gradient
    return Image.blend(bg, Image.merge("RGB", (noise,) * 3), 0.03).convert("RGBA")

@lru_cache(None)
def rounded_mask(w, h, r):
    m = Image.new("L", (w * 2, h * 2), 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), r * 2, fill=255)
    return m.resize((w, h), Image.LANCZOS)

def pip(img, frame, face, top, q, accent, bottom=CAP_Y - 90):
    """Speaker window, framed on the face, between the content and the captions."""
    ph = min(600, bottom - top)
    if ph < 200 or q <= 0: return
    pw = int(ph * 0.8)
    if face:
        fh = face[3] - face[1]; ch = min(H, max(fh * 2.4, 500)); cw = ch * 0.8
        if cw > W: cw, ch = W, W / 0.8
        cx, cy = (face[0] + face[2]) / 2, face[1] + fh * 0.75
    else: cw, ch, cx, cy = 860, 1075, W / 2, 700
    x0, y0 = max(0, min(W - cw, cx - cw / 2)), max(0, min(H - ch, cy - ch / 2))
    p = frame.resize((pw, ph), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch)).convert("RGBA"); p.putalpha(rounded_mask(pw, ph, 40))
    fade(p, clamp(q * 1.5)); y = int(top + (bottom - top - ph) / 2 + 260 * (1 - q)); x = (W - pw) // 2
    panel(img, (x - 5, y - 5, x + pw + 5, y + ph + 5), 44, accent + (int(255 * clamp(q * 1.5)),)); paste(img, p, x, y)

def count_up(value, p):
    """'10,000+' at p=0.5 -> '5,000+'. Text without a number is returned as is."""
    m = re.search(r"\d[\d,]*(\.\d+)?", value)
    if not m or p >= 1: return value
    dec = len(m[1]) - 1 if m[1] else 0; v = float(m[0].replace(",", "")) * p
    return value[:m.start()] + (f"{v:,.{dec}f}" if "," in m[0] else f"{v:.{dec}f}") + value[m.end():]

def heading(img, sc, a, dark, accent):
    for s, serif, y, delay in ((sc.get("title", ""), False, 285, 0.05), (sc.get("accent", ""), True, 400, 0.35)):
        q = ease((a - delay) / 0.35)
        if q <= 0 or not s: continue
        col = ((255, 228, 205) if dark else accent) if serif else (WHITE if dark else INK)
        text(img, (W / 2, y + 30 * (1 - q)), s, fit(s, 118 if serif else 84, 940, serif), col, q, blur=12 * (1 - q) if q < 1 else 0)
    lw = 160 * ease((a - 0.6) / 0.4); y = 480 if sc.get("accent") else 370
    if lw > 3: panel(img, (W / 2 - lw, y - 4, W / 2 + lw, y + 4), 4, accent + (255,))

def full(sc, t, accent, frame, face, asset=None):
    kind = sc["type"]; dark = sc.get("dark", kind != "full_cream"); a = t - sc["start"]
    img = background(dark, accent).copy(); fg = WHITE if dark else INK
    tile = tuple(int(d * 0.85 + c * 0.13) for d, c in zip(INK, accent)) + (255,) if dark else (255, 252, 247, 255); pq = ease((a - 0.2) / 0.4)
    heading(img, sc, a, dark, accent)
    if kind == "stat":
        p = ease((a - 0.3) / 1.1); f = fit(sc["value"], 300, 940)
        text(img, (W / 2, 680), count_up(sc["value"], p), f, accent, clamp((a - 0.25) / 0.2), scale=0.85 + 0.15 * back((a - 0.25) / 0.4))
        text(img, (W / 2, 860), sc.get("label", ""), fit(sc.get("label", ""), 62, 900, weight=600), fg, ease((a - 0.9) / 0.3))
        pip(img, frame, face, 940, pq, accent)
    elif kind == "compare":
        rows = max(len(sc[s]["items"]) for s in ("left", "right")); bot = 640 + rows * 96
        for i, side in enumerate(("left", "right")):
            sd, hot = sc[side], side == "right"; q = back((a - 0.4 - 0.25 * i) / 0.4)
            if q <= 0: continue
            x = (70 if i == 0 else 555) + (-160 if i == 0 else 160) * (1 - q)
            panel(img, (x, 530, x + 455, bot), 30, tile, accent if hot else (128, 118, 110), 4 if hot else 2)
            text(img, (x + 228, 592), sd.get("title", ""), fit(sd.get("title", ""), 50, 400), accent if hot else fg, anchor="mm")
            for j, (it, at) in enumerate(zip(sd["items"], sd["_at"])):
                r = ease((t - at) / 0.25)
                text(img, (x + 34, 680 + j * 96 + 16 * (1 - r)), it, fit(it, 40, 390, weight=600), fg, r if hot else r * 0.8, anchor="lm")
        pip(img, frame, face, bot + 30, pq, accent)
    elif kind == "screenshot":
        bw, bh = 940, 800 if sc.get("title") else 1000; top = 520 if sc.get("title") else 260
        dur = sc["end"] - sc["start"]; z = 1 + (float(sc.get("zoom", 1.5)) - 1) * ease((a - 0.8) / min(1.2, dur * 0.4))
        k = min(bw / asset.width, bh / asset.height); w, h = int(asset.width * k), int(asset.height * k)
        fx, fy = sc.get("point", (0.5, 0.5)); cw, ch = asset.width / z, asset.height / z
        x0, y0 = max(0, min(asset.width - cw, fx * asset.width - cw / 2)), max(0, min(asset.height - ch, fy * asset.height - ch / 2))
        s = asset.resize((w, h), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch)).convert("RGBA"); s.putalpha(rounded_mask(w, h, 28))
        q = ease((a - 0.1) / 0.35); x, y = (W - w) // 2, top + 60 * (1 - q)
        panel(img, (x - 4, y - 4, x + w + 4, y + h + 4), 32, accent + (int(255 * q),)); paste(img, fade(s, q), x, y)
        pip(img, frame, face, top + h + 40, pq, accent)
    else:
        n = len(sc["items"])
        for i, (it, at) in enumerate(zip(sc["items"], sc["_at"])):
            q = back((t - at) / 0.35)
            if q <= 0: continue
            y, x, al = 570 + i * 116, 90 + 140 * (1 - q), int(255 * clamp((t - at) / 0.12))
            panel(img, (x, y - 48, x + 900, y + 48), 26, tile[:3] + (al,), accent, 3)
            text(img, (x + 50, y), f"{i + 1:02d}", font(40), accent, al / 255, anchor="lm")
            text(img, (x + 140, y), it, fit(it, 46, 720, weight=600), fg, al / 255, anchor="lm")
        pip(img, frame, face, 530 + (n * 116 + 10 if n else 40), pq, accent)
    return img

def place_behind(sc, mask):
    """Lowest spot where the head hides only part of the word. Without such a spot the word goes in front, on the chest."""
    if sc.get("y") is not None: return int(sc["y"]), False
    f = fit(sc["word"], 340, 1000, True); l, ox, oy = text_patch(sc["word"], f, WHITE, False, "mm")
    if mask is not None:
        word = Image.new("L", (W, H), 0); best = None
        for y in range(SAFE_TOP + (60 + int(f.size * 0.45) + 40 if sc.get("small") else int(f.size * 0.4)), 900, 20):
            word.paste(0, (0, 0, W, H)); word.paste(l.getchannel("A"), (W // 2 + ox, y + oy))
            box = word.getbbox(); a = word.crop(box).histogram(); b = Image.composite(word, Image.new("L", (W, H), 0), mask).crop(box).histogram()
            hidden = sum(b[128:]) / max(1, sum(a[128:]))
            if hidden <= 0.30: best = y
        if best: return best, False
    return 1130, True

def behind(img, sc, t, accent, cut):
    a = t - sc["start"]; big, small = sc.get("word", ""), sc.get("small", "")
    f = fit(big, 340, 1000, True); y, front = sc.get("_place", (430, False))
    if front: cut = None
    pop(img, (W / 2, y), big, f, accent, a / 0.2)
    if cut is not None: img.alpha_composite(cut)
    pop(img, (W / 2, y - 60 - f.size * 0.45), small, fit(small, 72, 940), WHITE, (a - 0.12) / 0.2)

def cover(asset, p, zoom=0.05):
    """Fill the frame with a picture, slowly pushing in (p = seconds since start)."""
    k = max(W / asset.width, H / asset.height) * (1 + zoom * min(p, 5)); w, h = W / k, H / k
    x0, y0 = (asset.width - w) / 2, (asset.height - h) / 2
    return asset.resize((W, H), Image.LANCZOS, box=(x0, y0, x0 + w, y0 + h)).convert("RGBA")

def hook(img, plan, t, accent, face):
    h = plan.get("hook")
    if not h or t > HOOK_END: return
    out = ease((HOOK_END - t) / 0.25); rnd = random.Random(3); l = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for _ in range(14):
        x, y, r = rnd.choice((rnd.randrange(30, 200), rnd.randrange(880, 1050))), rnd.randrange(H), rnd.randrange(6, 22)
        panel(l, (x - r, y - t * 90 - r, x + r, y - t * 90 + r), r, accent + (130,))
    y = 1130 if not face or face[3] < 1040 else SAFE_TOP + 90
    a, b = h.get("line1", ""), h.get("line2", "")
    pop(l, (W / 2, y), a, fit(a, 140, 960), WHITE, (t + 0.17) / 0.2)  # already readable on frame 0 (the cover)
    pop(l, (W / 2, y + 145), b, fit(b, 160, 960, True), accent, (t - 0.12) / 0.2)
    img.alpha_composite(fade(l, out))

def cta(img, plan, t, accent):
    c = plan.get("cta")
    if not c or t < c["start"]: return
    a = t - c["start"]; q = back(a / 0.4); kw = c.get("keyword", ""); y = 1060 + 300 * (1 - q); al = clamp(a / 0.15)
    panel(img, (120, y - 60, 960, y + 60), 60, (255, 255, 255, int(240 * al)))
    panel(img, (145, y - 36, 217, y + 36), 36, accent + (int(255 * al),))
    typed = kw[:max(0, int((a - 0.4) * 10))]
    text(img, (250, y), typed + "|" if typed else c.get("hint", "Add a comment..."), font(46, weight=600), INK, al, anchor="lm")
    pop(img, (W / 2, y + 185), f"“{kw}”", fit(f"“{kw}”", 150, 900), WHITE, (a - 0.5) / 0.2)

@lru_cache(None)
def shade():
    s = Image.new("RGBA", (W, 860), (0, 0, 0, 0)); s.putalpha(Image.linear_gradient("L").resize((W, 860)).point(lambda v: int(v * 0.6)))
    return s
