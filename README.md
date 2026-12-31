<div align="center">

# 🎬 Pro Reel Editor

### One raw talking video in. One finished reel out.

An AI agent skill that edits your talking-head video into a **1080×1920, 30 fps** reel for Instagram, TikTok and YouTube Shorts.<br>
Works with **Claude Code**, **Claude.ai** and **Antigravity**.

[![Demo: raw video on the left, finished reel on the right](docs/demo.gif)](docs/demo.mp4)

**[▶️ Watch the finished demo with sound](docs/demo.mp4)** · [See the raw input](docs/demo-raw.mp4)

</div>

---

## 🤔 What is this for?

You record yourself talking. Then come the hours of cutting pauses, typing captions, adding sound effects and making graphics.

This skill teaches your AI agent to do that work. Attach a video and say:

> 💬 *"Use pro-reel-editor to edit my video"*

**👥 Made for:** content creators, coaches, freelancers, small businesses and anyone who talks to a camera.

## ✨ What it does

| | Feature | Details |
|---|---|---|
| ✂️ | **Cuts the dead parts** | Removes long pauses and "umm"s, and helps the agent find repeated takes |
| 💬 | **Word-by-word captions** | Highlights each word as it is spoken |
| 🎯 | **Face tracking** | Keeps the speaker in frame, even from a landscape video |
| 🪝 | **Hook and CTA** | Opening title and an animated comment box at the end |
| 🧊 | **Text behind the speaker** | Big words sit between you and the background |
| 📊 | **Motion graphics** | Info cards, number counters, before/after and screenshot zooms |
| 🎙️ | **Cleaner voice** | Less noise, balanced loudness (−14 LUFS) |
| 🎵 | **Music and sound effects** | Generated for you, or use your own track |

## 📸 Screenshots

All of these are frames from the demo video above.

| 🪝 Hook | 🧾 Info card | 🔀 Before / after |
|:---:|:---:|:---:|
| <img src="docs/hook.jpg" width="230" alt="Hook title over the speaker"> | <img src="docs/card.jpg" width="230" alt="Info card listing captions, sound effects and music"> | <img src="docs/compare.jpg" width="230" alt="Before and after comparison"> |
| **🧊 Text behind speaker** | **🔢 Number counter** | **📣 Call to action** |
| <img src="docs/behind.jpg" width="230" alt="The word focus placed behind the speaker's head"> | <img src="docs/stat.jpg" width="230" alt="Animated number with a label"> | <img src="docs/cta.jpg" width="230" alt="Comment box call to action"> |

> 🎨 The presenter is an illustration and the voice is synthetic, so no real person appears in the demo. The edit itself was rendered by this skill.

## 📦 Install

You need **Python 3.10+** and **[FFmpeg](https://ffmpeg.org/download.html)** (with `ffprobe`).

**1. Download this repo.** Click **Code → Download ZIP** and unzip it, or clone it.

**2. Put the folder where your agent looks for skills**, named `pro-reel-editor`:

| Agent | Location |
|---|---|
| 🟠 Claude Code | `~/.claude/skills/pro-reel-editor/` |
| 🔵 Antigravity | `.agents/skills/pro-reel-editor/` inside your project |
| 🟣 Claude.ai | Upload the folder as a ZIP in **Settings → Capabilities → Skills**, with code execution turned on |

**3. Install the Python packages** from inside the folder:

```bash
pip install -r scripts/requirements.txt
```

> ⏳ The first run downloads speech and person cut-out models. The speech model alone is 1.6–3 GB and is slow without a GPU.

## 🚀 Use it

Give your agent a raw video and ask in plain words:

```text
Use pro-reel-editor to edit raw.mp4.
My brand color is #FF6A1F. Names I mention: Meta Ads, Claude.
```

💡 **For a better result**, also share your brand color, any special names you say, and screenshots or b-roll clips.

## ⚙️ How it works

```mermaid
flowchart LR
    A[🎥 Raw video] --> B[📝 Transcribe]
    B --> C[🧠 Agent writes<br>the edit plan]
    C --> D[👀 Preview<br>and fix]
    D --> E[🎬 Render]
    E --> F[✅ Quality check]
```

The agent writes the edit as a small `plan.json`, looks at preview frames, fixes problems, then renders. The last step checks length, sync, loudness and color tags.

<details>
<summary>🛠️ <b>Run it by hand, without an agent</b></summary>

```bash
python scripts/edit.py transcribe raw.mp4 -o words.json --language en
# write plan.json (format and example in SKILL.md)
python scripts/edit.py check  raw.mp4 words.json plan.json
python scripts/edit.py render raw.mp4 words.json plan.json -o final.mp4 --preview auto
python scripts/edit.py render raw.mp4 words.json plan.json -o final.mp4
```

Already have subtitles? Skip the speech model: `python scripts/edit.py srt subs.srt -o words.json`

Every plan option is documented in [SKILL.md](SKILL.md).

</details>

## 🌍 Languages

You can choose the spoken language when transcribing. Urdu and Hindi captions are written in **Roman letters**, because the bundled fonts only include Latin characters.

## 🇵🇰 Roman Urdu mein

Yeh skill aap ki raw talking video ko ek tayyar reel bana deti hai: pauses cut, captions, sound effects, music aur graphics ke sath. 🎉

1. 📁 Folder ko apne agent ki skills wali jagah par rakhein (upar table dekhein).
2. 🎥 Apni raw video dein.
3. 💬 Likhein: **"pro-reel-editor se meri video edit karo"**

## ⚠️ Good to know

- It makes **one** reel from **one** video of someone talking.
- Rendering runs on your CPU, so longer videos take longer.
- Only use music, clips and images you have the rights to.

## 🙏 Credits

- Fonts: [Inter Tight](https://github.com/rsms/inter-tight) and [Instrument Serif](https://github.com/Instrument/instrument-serif), SIL Open Font License
- Face detection: YuNet by Shiqi Yu, MIT License
- Speech: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) · Cut-out: [rembg](https://github.com/danielgatis/rembg)

---

<div align="center">

**⭐ If this saves you editing time, give the repo a star!**

</div>
