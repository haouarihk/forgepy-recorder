# forgepy-recorder

**Make narrated explainer videos from a text file.** Write a script, read it into the built-in recorder, and `forge` cleans your voice, times the animations to your words and writes a finished MP4. No video editor.

![Example video built by forge](docs/screenshots/demo.gif)

*The example project, narrated by a synthetic voice.*

## What it does

- **Teleprompter recorder** that follows your reading with offline speech recognition. Press Space once and read straight through.
- **Re-takes without fuss:** read a line again, or select it and press R.
- **Audio cleanup:** removes clicks, evens out levels, gates noise and sets loudness to -18 LUFS.
- **Animations in Python** (Cairo), pinned to the words you say.
- **Checks every build:** loudness, peaks, audio/video length and blank frames.
- **Everything runs on your machine.** Nothing is uploaded.

![The recorder following along](docs/screenshots/recorder-recording.png)

## Install (Linux)

You need Python 3.11+, `ffmpeg`, `curl`, `unzip`, and the PortAudio, libsndfile and Cairo libraries (with headers, to build `pycairo`).

| Distro | Command |
|---|---|
| Arch | `sudo pacman -S python ffmpeg portaudio libsndfile cairo pkgconf curl unzip` |
| Debian / Ubuntu | `sudo apt install python3-venv python3-dev ffmpeg libportaudio2 libsndfile1 libcairo2-dev pkg-config build-essential curl unzip` |
| Fedora | `sudo dnf install python3-devel ffmpeg-free portaudio libsndfile cairo-devel pkgconf-pkg-config gcc curl unzip` |

```bash
git clone https://github.com/haouarihk/forgepy-recorder
cd forgepy-recorder
./install.sh        # Python environment, speech model (about 40 MB), `forge` in ~/.local/bin
```

`mpv` is optional and is used by `--open`.

## Your first video

```bash
forge new ~/videos/my-video --title "My first video"
# edit ~/videos/my-video/script.txt
forge record ~/videos/my-video                     # read your script
forge build ~/videos/my-video                      # -> build/chapter.mp4
```

No microphone yet? Try the example with a synthetic voice (needs `espeak-ng`):

```bash
.venv/bin/python scripts/demo_voice.py examples/hello
forge build examples/hello
```

## Writing the script

```text
# Title (not read)

[intro]
Each sentence becomes one take.
Headings and [stage directions] are skipped.

[how]
A new block marks a place to pause and breathe.
```

## Recording

| Key | Action |
|---|---|
| Space | start or stop |
| Down | next line, if it did not move on by itself |
| R | re-record the selected line |
| Shift+R | record from the selected line onward |
| P | play the selected line |

The latest attempt of each line is used. Aim for peaks between -12 and -6 dB.

![Attempts and waveform for one line](docs/screenshots/recorder-takes.png)

## Making it move

A video folder has three files:

| File | What it holds |
|---|---|
| `script.txt` | what you say |
| `scenes.py` | what is drawn: `render(ctx, t, rt)` |
| `chapter.toml` | settings, and `events` that pin drawing moments to words |

```toml
# keep `events` above any [section]
events = [
  { design = 4.0, len = 0.5, at = 'take 2' },            # when line 2 starts
  { design = 6.0, len = 0.4, at = 'take 2 "cleans"' },   # when a word is said
]
```

You draw on a fixed "design" timeline, and `forge` stretches it to fit your voice. `vf/draw.py` has text, boxes, lines, icons and moving packets. See [`examples/hello`](examples/hello).

![A frame from the example](docs/screenshots/video-steps.png)

## Commands

| Command | What it does |
|---|---|
| `forge new DIR` | create a video folder |
| `forge takes DIR` | list the numbered lines |
| `forge record DIR` | open the recorder |
| `forge preview DIR` | silent preview, no recording needed |
| `forge stills DIR 3 8.5` | render single frames |
| `forge build DIR` | make the video (only redoes what changed) |
| `forge status DIR` | show what needs rebuilding |
| `forge join out.mp4 DIR1 DIR2 --music song.mp3` | join videos, with optional background music |

Check `build/report.md` after a build. Listen to the result too: the checks cannot judge pacing or wording.

## Use it with an AI agent

A coding agent can write the script and scenes and run the builds; you do the reading. Point it at [`AGENTS.md`](AGENTS.md), or paste this:

```text
Use the forge tool in this repository to make me a video about <TOPIC>.
Read AGENTS.md first. Write the script in short, plain sentences and show it to me
before going further. Then open the recorder, wait for me to say "done", write the
scenes, build, and check the report and a few still frames before showing me the result.
```

## Extras

- **Sound effects:** see [`sfx/README.md`](sfx/README.md).
- **Fonts:** scenes use Adwaita Sans and JetBrainsMono Nerd Font, with a system fallback. Change `SANS` and `MONO` in `vf/draw.py`.
- **Language:** the bundled setup follows English only.
- **Tests:** `cd recorder && ../.venv/bin/python tests/test_all.py` (needs `espeak-ng`).

## Credits and license

MIT, see [LICENSE](LICENSE). Speech recognition by [Vosk](https://alphacephei.com/vosk/) (its model is downloaded separately under its own license). PyQt6 is GPL or commercial; keep that in mind if you redistribute a bundled app.
