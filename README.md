# note-and-summarize

Record a meeting (MS Teams or anything else) on Windows, transcribe it locally with
[faster-whisper](https://github.com/SYSTRAN/faster-whisper), and optionally summarize it with a
local LLM through [Ollama](https://ollama.com). No bot joins the meeting, and by default nothing
leaves your PC.

Two tracks are recorded at the same time: your microphone (`Me`) and the system audio you hear
(`Others`, all remote participants merged). Afterwards they are transcribed and merged into one
time-stamped transcript.

> Only record meetings where all participants know about it and your employer's policy (and GDPR)
> allows it.

## Requirements

- **Windows 10/11.** Capture uses WASAPI loopback through PyAudioWPatch, which is Windows-only.
- **Python 3.** Tested with 3.14.
- **NVIDIA GPU (recommended).** With CUDA, transcription uses Whisper `large-v3`. Without it,
  the script falls back to the much smaller `small` model on the CPU, which is slower and less accurate.
- **A headset.** With speakers, your microphone picks up the remote audio and it is transcribed twice.
- **Ollama** (only for summaries). The default model `gemma4:31b` needs about 20 GB of VRAM. It
  runs split across two GPUs (tested on an RTX 5080 16 GB + RTX 3080 Ti 12 GB). Use a smaller model
  with `--llm` if you have less VRAM.

## Installation

```powershell
git clone https://github.com/cbonami/note-and-summarize.git
cd note-and-summarize
python -m pip install -r requirements.txt
```

`requirements.txt` handles two pitfalls:

- `av<19`: PyAV 19 breaks faster-whisper 1.2.1 (`open() got an unexpected keyword argument 'metadata_errors'`).
- `nvidia-cublas-cu12`: ctranslate2 bundles cuDNN but not cuBLAS. Without it, GPU transcription fails
  with `cublas64_12.dll is not found` and the script falls back to the CPU. The script adds the DLL
  folder to the search path itself, so no CUDA Toolkit install is needed.

For local summaries, install [Ollama](https://ollama.com/download) and pull the model:

```powershell
ollama pull gemma4:31b
```

The first transcription downloads the Whisper model (about 3 GB for `large-v3`) into
`%USERPROFILE%\.cache\huggingface`. A warning about symlinks during that download is harmless.

## Choosing audio devices

List the capture devices:

```powershell
python meeting_notes.py --list-devices
```

Two kinds of devices show up:

- **input (microphone)**: pick the microphone Teams uses.
- **loopback (system audio)**: pick the output device Teams plays to.

Select them by (part of) their name. Names stay the same when devices are plugged in or out, unlike indexes:

```powershell
python meeting_notes.py --mic "Sonar - Microphone" --loopback "Sonar - Chat"
```

The match ignores case. If a name matches several devices, the script lists them and stops, so you
can make it more specific. Without `--mic`/`--loopback`, the script uses the Windows default input and the
loopback of the Windows default output.

The default output is not always where Teams plays. With SteelSeries Sonar, for example, the Windows
default is "Sonar - Gaming", while Teams plays to "Sonar - Chat". Check the speaker and microphone in
Teams under **Settings → Devices**.

`record_meeting.bat` has the device names built in. **Edit them to match your devices.**

## Usage

### With the launcher (recommended)

Double-click `record_meeting.bat`, or a shortcut to it (see below). It:

1. asks `Summarize the meeting locally afterwards? [Y/n]` (Enter = yes),
2. starts recording. Start it a few seconds before you join the meeting,
3. stops when you press **Enter** in the window after the meeting,
4. transcribes, summarizes if you said yes, and shows where the files are.

Don't close the window to stop. The WAV files would then not be finalized.

### From the command line

```powershell
python meeting_notes.py --mic "Sonar - Microphone" --loopback "Sonar - Chat"             # record + transcribe
python meeting_notes.py --mic "..." --loopback "..." --summarize                         # + local summary
python meeting_notes.py --mic "..." --loopback "..." --summarize --summarize-with claude # summary via Claude
python meeting_notes.py --from-folder "C:\Users\me\Documents\MeetingNotes\meeting_2026-10-23_1206" --summarize
```

### Output

Each meeting gets its own folder, `Documents\MeetingNotes\meeting_<YYYY-MM-DD_HHMM>\`:

| File | Contents |
|---|---|
| `transcript.txt` | `[hh:mm:ss] Me: ...` / `[hh:mm:ss] Others: ...` lines, sorted by time |
| `summary.md` | Decisions, action items (owner and deadline) and open questions, in the language of the meeting. Only with `--summarize`. |
| `mic.wav`, `loopback.wav` | Only kept with `--keep-audio`, or when the summary failed so you can retry |

### Options

| Option | Meaning |
|---|---|
| `--list-devices` | Show capture devices and exit |
| `--mic NAME`, `--loopback NAME` | Select devices by name (part of the name, any case) |
| `--mic-index N`, `--loopback-index N` | Select devices by index (indexes can change) |
| `--model NAME` | Whisper model (default `large-v3` on GPU, `small` on CPU) |
| `--language CODE` | Force the language, e.g. `nl` or `en` (default: auto-detect per track) |
| `--prompt TEXT` | Vocabulary hint for Whisper, e.g. names and jargon: `"DmfA, RSZ, Kafka"` |
| `--out-dir PATH` | Base folder for output (default `Documents\MeetingNotes`) |
| `--keep-audio` | Keep the WAV files |
| `--summarize` | Write `summary.md` |
| `--summarize-with ollama\|claude` | `ollama` (default): local. `claude`: sends the transcript to Anthropic via the [Claude Code](https://claude.com/claude-code) CLI (`claude -p`) |
| `--llm MODEL` | Ollama model for the summary (default `gemma4:31b`) |
| `--ollama-url URL` | Ollama server (default `http://localhost:11434`) |
| `--from-folder PATH` | Skip recording; transcribe (and summarize) the WAVs in that folder |

## Desktop shortcut and taskbar pin

The taskbar refuses shortcuts that point straight at a `.bat` file, so point the shortcut at `cmd.exe`
instead. Run this from the repository folder in PowerShell:

```powershell
$repo = (Get-Location).Path
$lnk  = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Meeting Notes.lnk'
$sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$sc.TargetPath       = "$env:SystemRoot\System32\cmd.exe"
$sc.Arguments        = "/c `"$repo\record_meeting.bat`""
$sc.WorkingDirectory = $repo
$sc.IconLocation     = "$repo\meeting_notes.ico,0"
$sc.Description      = 'Record and transcribe a meeting locally'
$sc.Save()
```

Then drag the shortcut to the taskbar, or right-click it and choose **Pin to taskbar**. If the icon
shows up blank, Windows' icon cache is behind; logging off and on fixes it.

`meeting_notes.ico` is generated by `make_icon.py` (`python -m pip install pillow`, then
`python make_icon.py`).

## Privacy

- Recording, transcription and the default summary (Ollama) run entirely on your PC.
- `--summarize-with claude` sends the transcript text to Anthropic. Check your employer's policy
  before using it on work meetings.
- Audio is deleted after a successful run unless you use `--keep-audio`.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Others` is empty | The loopback device is not the one Teams plays to. Check Teams → Settings → Devices, then `--list-devices`. |
| Text appears twice (`Me` and `Others`) | Speakers instead of a headset: the microphone hears the remote audio. |
| `Transcription on cuda failed: ... cublas64_12.dll` | `nvidia-cublas-cu12` is missing: `python -m pip install -r requirements.txt`. |
| `unexpected keyword argument 'metadata_errors'` | PyAV 19 is installed: `python -m pip install "av<19"`. |
| `Model 'gemma4:31b' is not installed` | `ollama pull gemma4:31b` |
| `Could not reach Ollama` | Start Ollama. The audio is kept, so rerun with the printed `--from-folder` command. |
| Wrong language detected | Force it with `--language nl`. Auto-detection is unreliable on short or quiet tracks. |
| Names or jargon misspelled | Add them with `--prompt "..."`. |
| `'...' matches several devices` | Use a longer part of the device name. |

## Known limitations

- Remote speakers are not separated; everyone except you is `Others`.
- Whisper detects one language per track. Meetings that mix Dutch and English work in practice,
  but code-switching may occasionally be transcribed in the wrong language.
- If the output device changes during the meeting (e.g. a headset is plugged in), the loopback track
  can stay silent for the rest of the meeting.

See `HANDOFF.md` for design notes, test results and possible next steps.
