---
name: songs-of-the-year-music
description: Add the user's own music to a silent vertical video exported by the Songs of the Year tool (年度歌单视频), following its timeline.json; also adjust offsets, volumes and transitions in such a video. Use for requests like 给年度歌单视频配乐、按 timeline.json 配音乐、调整衔接/偏移/音量, or when a folder has songs-of-the-year*.mp4, timeline.json and audio files.
---

# Songs of the Year · 配乐 skill

The Songs of the Year tool (https://github.com/OliviaWan2711/songs-of-the-year) exports a **silent** 1080×1920 video and a `timeline.json`. This skill mixes the user's own audio files into that video, following the timeline, with the same rules as the tool's in-browser mixer.

Reply to the user in their language (usually Chinese). Keep questions few: collect what you need in one table and let the user answer in one message.

## Files and paths

- **Work in the user's folder** (the one with the video, `timeline.json` and audio files). Run every command there.
- **The script lives next to this SKILL.md**: `scripts/mix_audio.py`. Resolve its absolute path from the directory of this SKILL.md and call it by that path, e.g. `python3 "/abs/path/to/songs-of-the-year-music/scripts/mix_audio.py" check`. Do not copy it into the user's folder.
- If you only have this SKILL.md, download the script from
  https://raw.githubusercontent.com/OliviaWan2711/songs-of-the-year/main/skills/songs-of-the-year-music/scripts/mix_audio.py
  into a temporary location and run it from there.

Never download music. Only use files the user supplies. Encrypted music-app downloads (`.ncm`, `.qmc*`, `.mflac`, `.kgm`, `.kwm` …) can't be read: ask for an unencrypted file, and don't offer ways to decrypt them. Never overwrite the user's silent video or an output they have already approved.

## Workflow

0. **Environment.** `mix_audio.py doctor`. It finds ffmpeg/ffprobe on PATH and in common install folders (Homebrew, `~/.local/bin`, `C:\ffmpeg\bin` …). Only if ffmpeg is truly missing, offer to install it (macOS `brew install ffmpeg`, Windows `winget install ffmpeg`). ffprobe is optional; without it the script reads durations with ffmpeg but can't read title/artist tags.

1. **Existing work first.** If `mapping.json` already exists, it holds the user's confirmed choices. Read it, summarize it, and continue from it. Do **not** run `init` again (it refuses to overwrite unless `--force`, which you should only use if the user asks to start over).

2. **Match files to songs** (only when there is no `mapping.json`): `mix_audio.py init`. It prints, for every song, the guessed file, a confidence (高/中/低, "有歧义" when two files are almost equally likely) with its evidence (title, artist, duration difference, version words like Live/Remaster/伴奏), and alternatives. Show this as one table and ask the user to confirm or correct it in one reply, e.g. "其他都对，#8 换成 xxx.mp3". Never mix with unconfirmed guesses. Write their answers into `mapping.json` (`file` paths are relative to mapping.json; keys starting with `_` are notes and are ignored).

3. **Check.** `mix_audio.py check --video <silent video>`. It checks the real mixing ranges, not just the clips:
   - `✗` problems (exit code 1): missing/unreadable files, and places where the audio runs out: the intro lead-in needs audio before 0 s, a crossfade needs audio before or after the clip, or the outro needs more audio than the file has. Each line says which seconds of the video would be silent and how to fix it (shorter fade or crossfade, an offset, or a different clip in the web tool).
   - `!` notes: a file whose duration differs from `source_duration` by >1.5 s (probably another version, lyrics may not line up), or a video whose length doesn't match the timeline.
   Explain problems to the user and agree on a fix, or get their OK to accept the silence.

4. **Mix.** `mix_audio.py mix --video <silent video> --out <name>-with-music.mp4` (add `--allow-issues` only if the user accepted the `✗` items). Outputs never overwrite: an existing name gets `-v2`, `-v3`…. You get the video with an AAC track (picture copied, not re-encoded), a full `…-music.wav` aligned from 0 s, and a `….mix.json` record of the exact settings. Show the printed report: per song, the file, where in the original it starts, and its place in the video.

5. **Adjust** by editing `mapping.json`, then preview or re-mix:
   - Quick listen to one transition: `mix_audio.py preview --at "4>3" --video <silent video>` (a small 540p clip, ±5 s around it; `--start/--end` for any range).
   - "歌声比歌词晚了 1 秒" → that song's `offset` += 1 (positive = take audio from later in the file). "早了" → negative.
   - "这首太大声" → `volume_db` −3 (on top of loudness matching).
   - "#4 到 #3 交叉淡化 1 秒" → `"transitions": {"4>3": {"style": "cross", "length": 1.0}}`.
   - Defaults: `intro_fade_in`, `outro_fade_out`, `transition` (`fade` | `cross` | `cut`, `length` 0–4 s). `"normalize": false` turns off loudness matching.
   Then `check` again and `mix` (a new `-vN` file appears; earlier versions stay).

## Mixing rules

- Each song plays from `clip.from` + `offset` in its file and fills its `duration` in the video.
- Intro: the first song starts early so the intro carries its lead-in, fading in over `intro_fade_in`.
- Transitions: `fade` = previous song fades out before the boundary, next fades in after it (a short dip in volume, by design); `cross` = centered on the boundary, previous runs `length/2` past it while the next starts `length/2` before it, so the picture/lyrics timing stays exact; `cut` = 30 ms fades to avoid clicks.
- Outro: the last song (#1) keeps playing to the end of the video, fading out over `outro_fade_out`.
- Loudness: each clip is measured (EBU R128) and gained toward −16 LUFS (±12 dB max), then `volume_db`. All processing is 32-bit float; a limiter at −0.45 dBFS comes last, then 16-bit output.

## Limits to tell the user about

- `offset` is a fixed shift for the whole song. It can't fix a version that drifts or has an extra line in the middle (a live version, a different edit). Suggest a file of the same version as the lyrics, or a different clip.
- The script doesn't judge whether a transition *sounds* good. Use `preview`, listen with the user, and adjust.

## If the script can't be used

Implement the same rules with ffmpeg: cut each piece with `-ss/-t`, apply `volume` and `afade` in float (`pcm_f32le`), place pieces with `adelay`, sum with `amix=normalize=0`, limit with `alimiter`, pad/trim to the actual video duration, then mux with `-c:v copy -c:a aac`.
