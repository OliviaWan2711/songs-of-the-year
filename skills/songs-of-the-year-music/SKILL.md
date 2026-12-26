---
name: songs-of-the-year-music
description: Add the user's own music to a silent vertical video exported by the Songs of the Year tool (年度歌单视频), following its timeline.json. Use when the user has a songs-of-the-year*.mp4 plus timeline.json and audio files and wants the songs mixed in, or asks to adjust a transition, offset or volume in such a video.
---

# Songs of the Year · 配乐 skill

The Songs of the Year tool (https://github.com/OliviaWan2711/songs-of-the-year) exports a **silent** 1080×1920 video and a `timeline.json`. This skill mixes the user's own audio files into that video, exactly following the timeline, with the same rules as the tool's in-browser mixer.

Reply to the user in their language (usually Chinese).

## What the user provides

In one folder:
- the silent video, e.g. `songs-of-the-year-2026.mp4`
- `timeline.json`
- one audio file per song (mp3, m4a, flac, wav, ogg …)

Never download music from the internet. Only use files the user supplies. Files from music apps in encrypted formats (`.ncm`, `.qmc*`, `.mflac`, `.kgm`, `.kwm` …) cannot be read; ask the user for an unencrypted file instead. Do not offer ways to decrypt them.

## Requirements

- `python3` (3.8+) and `ffmpeg` / `ffprobe` on PATH. If ffmpeg is missing, offer to install it (macOS: `brew install ffmpeg`; Windows: `winget install ffmpeg`; Linux: the package manager).
- The script `scripts/mix_audio.py` next to this file. If you only have this SKILL.md, download the script from
  https://raw.githubusercontent.com/OliviaWan2711/songs-of-the-year/main/skills/songs-of-the-year-music/scripts/mix_audio.py

## Workflow

1. **Read the timeline.** Open `timeline.json` and list the songs in play order (rank #N down to #1) with title, artist and clip times, so the user can see what will be mixed.

2. **Match files to songs.**
   ```
   python3 scripts/mix_audio.py init --timeline timeline.json --audio-dir . --out mapping.json
   ```
   It guesses from file names, embedded title/artist tags and durations, and writes `mapping.json`. **Show the guesses and ask the user to confirm or correct every row.** Never mix with an unconfirmed guess. Edit `mapping.json` with their answers. Songs without a file stay silent; tell the user.

3. **Check versions.**
   ```
   python3 scripts/mix_audio.py check --timeline timeline.json --map mapping.json
   ```
   If a file's duration differs from `source_duration` by more than 1.5 s, it is probably a different version (live, remaster, radio edit…), so the lyrics may not line up. Tell the user; after they listen to the result they may want an `offset` for that song.

4. **Mix.**
   ```
   python3 scripts/mix_audio.py mix --timeline timeline.json --map mapping.json \
       --video songs-of-the-year-2026.mp4 --out songs-of-the-year-2026-with-music.mp4
   ```
   Output: the video with an AAC track (video stream copied, not re-encoded), plus `…-music.wav`, the full soundtrack aligned from 0 s. Show the user the printed report: for each song, the file used, where in the original song it starts, and its place in the video.

5. **Adjust on request**, edit `mapping.json`, and run `mix` again:
   - "第 3 首歌声晚了 1 秒 / the singing comes 1 s late" → that song's `offset` += 1 (positive = take audio from later in the file).
   - "这首太大声 / too loud" → `volume_db` −3 (applied on top of loudness matching).
   - "#4 到 #3 交叉淡化 1 秒" → `"transitions": {"4>3": {"style": "cross", "length": 1.0}}`.
   - Global defaults: `intro_fade_in`, `outro_fade_out`, `transition` (`fade` | `cross` | `cut`, `length` in seconds, max 4).
   - `"normalize": false` turns off loudness matching (default target −16 LUFS).

## Mixing rules (what the script does)

- Each song plays from `clip.from` (+ offset) in its file and fills its `duration` in the video.
- Intro: the first song's audio starts early, so the intro carries its lead-in, fading in over `intro_fade_in`.
- Between songs, per transition: `fade` = previous fades out before the boundary and the next fades in after it; `cross` = previous runs `length/2` past the boundary while the next starts `length/2` before it; `cut` = hard cut.
- Outro: the last song (#1) keeps playing to the end of the video, fading out over `outro_fade_out`.
- Each song's clip is measured (EBU R128) and gained toward the target loudness (±12 dB max), then a limiter prevents clipping.

## If the script cannot be used

Implement the same rules with ffmpeg directly: cut each piece with `-ss/-t`, apply `volume` and `afade`, place pieces with `adelay`, sum with `amix=normalize=0`, limit with `alimiter`, pad/trim to the video duration, then mux with `-c:v copy -c:a aac`.
