---
name: pro-reel-editor
description: Edits ONE raw talking video into ONE finished 1080x1920 30fps reel with face-tracked framing, word-by-word captions, hook title, info cards, number counters, before/after and screenshot scenes, b-roll, text behind the speaker, cleaned voice, sound effects and music. Use whenever the user attaches a raw video and asks to edit it, "make it professional", make a reel/short, add captions or sound effects, remove pauses or mistakes, or says "meri video edit karo".
compatibility: Python 3.10+, ffmpeg/ffprobe, pip packages in scripts/requirements.txt. First run downloads speech and person-segmentation models (needs internet).
---

# Pro Reel Editor

Deliver exactly **one** final video that blends three looks. Do not deliver three versions.

| Look | Scene types | Use for |
|---|---|---|
| Tech explainer | `card`, `full_cream`, `screenshot`, `compare` | lists, steps, app screens, before/after |
| Premium dark motion graphics | `full_dark`, `stat` | section titles, big promises, numbers |
| Cinematic typography | `behind`, `broll` | emotional or key single words, showing the thing |

## Workflow
Run from the user's working folder; `SKILL` is this folder.

1. `pip install -r SKILL/scripts/requirements.txt` and check `ffmpeg -version`.
2. Transcribe: `python SKILL/scripts/edit.py transcribe raw.mp4 -o words.json --language ur --vocab "Meta Ads, Claude"`.
   Use the language actually spoken, and list names and technical terms in `--vocab`. The default model is `large-v3` for ur/hi/pa and `large-v3-turbo` otherwise (1.6-3 GB download, slow on CPU); `--model small` is faster but noticeably worse for Urdu. If no model can download, ask the user for an SRT and run `edit.py srt file.srt -o words.json`. Never invent the words.
3. Read `words.json` and the `CHECK` lines that were printed. Fix misheard words, keeping timings. If the speech is Urdu/Hindi, rewrite each word in **Roman Urdu** (the bundled fonts have Latin letters only). Look for false starts and repeated sentences and put the bad take in `cuts`.
4. Write `plan.json` from what is actually said (format below).
5. `edit.py check raw.mp4 words.json plan.json`. Fix errors, read warnings, and compare the item times it prints with the transcript.
6. Preview: `edit.py render raw.mp4 words.json plan.json -o final.mp4 --preview auto`, then **look at** `final_preview.jpg`: one frame per scene. Nothing important may sit beyond the cyan lines or cover the face, and text must be readable. Fix the plan and repeat. For exact moments use `--preview 5,9.2` (edited-timeline seconds).
7. Render: same command without `--preview`. If commands have a time limit (claude.ai stops them at 300 s), add `--budget 200` and repeat the same command while it prints PAUSED (exit code 3). The first step on a long video cannot be paused.
8. The last lines must say `QA OK`. If they say `QA PROBLEM`, tell the user what it is or fix it.
9. Give the user only `final.mp4`.

## plan.json
All times are seconds in the raw video (take them from words.json).

```json
{
  "accent": "#FF6A1F",
  "keywords": ["free", "Meta Ads"],
  "hook": {"line1": "3 EDITING", "line2": "secrets"},
  "cuts": [{"start": 11.2, "end": 14.0}],
  "scenes": [
    {"type": "card", "start": 3.0, "end": 7.5, "title": "What you get", "accent": "for free", "items": ["Captions", {"text": "Sound effects", "at": 5.8}]},
    {"type": "full_dark", "start": 9.0, "end": 11.0, "title": "Step one", "accent": "smooth motion", "items": []},
    {"type": "behind", "start": 15.0, "end": 17.5, "word": "focus", "small": "the real secret is"},
    {"type": "stat", "start": 18.0, "end": 21.0, "title": "In one month", "value": "10,000+", "label": "new followers"},
    {"type": "compare", "start": 22.0, "end": 26.0, "title": "The change", "left": {"title": "Before", "items": ["3 hours"]}, "right": {"title": "After", "items": ["10 minutes"]}},
    {"type": "screenshot", "start": 27.0, "end": 31.0, "title": "Click here", "image": "app.png", "point": [0.7, 0.3], "zoom": 1.8},
    {"type": "broll", "start": 32.0, "end": 34.0, "video": "clip.mp4", "from": 2.0}
  ],
  "cta": {"start": 36.0, "keyword": "CLAUDE"}
}
```

Optional top-level settings (default first):

| Key | Values |
|---|---|
| `caption_style` | `box` (accent box jumps word to word), `clean` |
| `grade` | `auto`, `warm`, `cool`, `none` (use `none` for footage that is already graded) |
| `music` | `null` = simple generated bed, `"none"`, or a file the user has rights to |
| `mood` | `calm`, `upbeat`, `dark` (generated bed only) |
| `music_volume`, `sfx_volume` | `1.0` |
| `cut_silence`, `cut_fillers`, `denoise`, `captions` | `true` |
| `focus_x` | leave out: the face is tracked. `0`-`1` forces a fixed horizontal crop |

Scene notes
- Items appear when they are spoken. Matching is by similar spelling, so add `"at"` when the screen text differs from the speech, and check the times from `check`.
- `card` goes above the head or on the chest by itself; `behind` finds a spot where the head hides little of the word, and moves the word in front when there is no headroom. Set `y` only to override.
- `behind` looks best with one short word and space above the head.
- `screenshot`: `point` is the spot to zoom to, as fractions of width and height. `dark: false` gives `stat`, `compare` and `screenshot` the cream look.
- `broll`: `image` or `video` that the user supplied (its sound is not used).

## Editing rules
- The hook must state the payoff in 2-5 words. It is also the cover frame.
- Something should change every 2-5 s, but leave about half the video on the speaker's face.
- Start the first scene after 2.2 s so the hook has room. Scenes must not overlap and must end before the CTA.
- Start a scene on the word it illustrates. Cards and full screens need 2.5-6 s; `behind` 1.5-3 s.
- Do not use the same scene type twice in a row. Do not use every type just because it exists.
- One accent color for the whole video, ideally the user's brand color. At most 4 items (3 per side in `compare`), 2-4 words each.
- For a serious topic lower `sfx_volume` to about 0.5.
- Only put claims and numbers on screen that the speaker said.
