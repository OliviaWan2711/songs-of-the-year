# Songs of the Year · 年度歌单视频

Turn your favorite songs of the year into a vertical short video (made with Xiaohongshu / RedNote in mind):

- **Intro**: a tilted, drifting wall of album covers; the last-ranked cover flies out of the wall
- **One page per song**: rank, cover, album, your own note (month · what you were doing), play count, and synced lyrics scrolling with the clip
- **Outro**: a ranking list from #1 down
- **Music**: add it in CapCut, hand it to an AI agent, or mix it right in the page

Everything runs in the browser and exports a 1080×1920, 30 fps MP4. Your data is never uploaded. The interface is in Chinese.

[中文说明](README.md)

![Frames: cover-wall intro, cover flying in, song page, ranking outro (sample project, all content made up)](docs/preview-frames.png)

## Web version vs. local version

| | Web | Local |
|---|---|---|
| Setup | Open the link | Download, double-click a launcher |
| Song search & covers | Apple, Deezer | + NetEase Cloud Music, QQ Music |
| Synced lyrics | LRCLIB (good for English songs, often missing for Chinese songs) | + NetEase, QQ Music |
| No lyrics found | Paste LRC, or tap along to the song | Same |
| Video export, in-page mixing | ✅ | ✅ |
| Progress and audio saved in | This browser only | Browser + the tool's folder (automatic backups with history) |

### Web version

👉 **[songs-of-the-year.olivia-gre-study.workers.dev](https://songs-of-the-year.olivia-gre-study.workers.dev)**

### Local version

1. Click **Code → Download ZIP** at the top of this page and unzip it.
2. Double-click the launcher:
   - **macOS**: `启动-Mac.command`. If macOS says it can't verify the developer, **right-click → Open → Open**.
   - **Windows**: `启动-Windows.bat`.
3. The tool opens in your browser. Close the terminal window when you're done.

Requires Python 3 (standard library only). On macOS you may be asked to install the Command Line Developer Tools on first run. On Windows, install from [python.org](https://www.python.org/downloads/) and tick *Add Python to PATH*. You can also run `python3 server.py`.

## Making a video

1. Add songs to the list. The top is #1; drag to reorder. The video counts down from the last rank to #1.
2. Search each song and pick a version. Cover, album and year are filled in, and synced lyrics are looked up.
3. Click one lyric line as the start and another as the end of the clip. For instrumentals, type start and end times.
4. Optionally fill in the month, a short "在…" note and the play count.
5. Set the intro text. The cover wall has 35 slots; fill the rest automatically with other albums by your artists, or search a list of songs.
6. Preview a single song or the whole video. Dashed areas show where the app's UI will cover the video; they are not exported.

Click **载入示例** (Load sample) in the top right to try it with a made-up project.

## Adding music

After the video, click **下一步：配乐** (Next: music) and choose:

1. **CapCut**: download the silent video and add the songs yourself.
2. **AI agent** (Codex, Claude Code, …): download the silent video and `timeline.json`, put them in a folder with your audio files, and open that folder in the agent.
   - Without installing anything: paste the copyable prompt ([prompts/配乐提示词.md](prompts/配乐提示词.md)); the agent needs GitHub access.
   - Or install the skill: copy the whole `skills/songs-of-the-year-music/` folder to `~/.agents/skills/` (Codex) or `~/.claude/skills/` (Claude Code), restart the agent, and ask it to "use $songs-of-the-year-music to add music to this video following timeline.json".
   - The agent checks the environment (Python 3.8+, ffmpeg; ffprobe recommended), proposes a song-to-file table with confidence and evidence for you to confirm in one reply, checks that every intro lead-in, crossfade and outro has enough audio, then mixes. Outputs are never overwritten (-v2, -v3…), and your confirmed choices are kept in `mapping.json`. Once files and offsets are confirmed, the mix follows the timeline exactly, with the same rules as the web page.
3. **In the page**: pick an audio file per song, adjust offset and volume, set intro fade-in, outro fade-out and each transition (fade out/in, crossfade or cut, with length), then export the video with music plus an aligned WAV soundtrack.

Audio must be unencrypted (mp3, m4a, wav, flac …). Encrypted downloads from music apps (.ncm, .qmc, .mflac …) can't be read.

## Privacy

All data stays in your browser (the local version also backs it up in its own folder). The tool queries Apple, Deezer and LRCLIB (and, locally, NetEase and QQ Music) with the song titles and artists you type, to get song info, covers and lyrics.

## Copyright and disclaimer

This tool does not provide or download any music. Songs, covers and lyrics belong to their owners; make sure you have the right to use and publish them. Videos with copyrighted music may be muted or limited by platforms.

Not affiliated with Xiaohongshu, Apple, Deezer, LRCLIB, NetEase Cloud Music or QQ Music. The local version uses unofficial NetEase and QQ Music endpoints for personal use; they may stop working at any time.

## Credits

- [mp4-muxer](https://github.com/Vanilagy/mp4-muxer) (MIT), see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
- [LRCLIB](https://lrclib.net) for synced lyrics
- iTunes Search API and Deezer API for song info and covers

## License

[MIT](LICENSE) · Made by **Olivia Wan**
