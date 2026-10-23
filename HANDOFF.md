# HANDOFF: local meeting recorder + transcriber (Windows)

## Goal
Record an MS Teams meeting locally on Windows (no bot joins the meeting), transcribe it
with faster-whisper, and optionally summarize it with Claude. Started via a Windows
shortcut before the meeting, stopped with Enter, transcript produced afterwards.

## Why this design
- A visible third-party notetaker bot sends meeting audio to an external vendor. The user works
  at a Belgian payroll company, where that needs security/privacy approval, so a local pipeline
  was preferred.
- Whisper and faster-whisper are MIT-licensed, free, and run locally. Only the optional summary
  step sends text to an external service.
- Alternatives considered and not built: Teams built-in transcription + Copilot recap
  (easiest to get approved, includes speaker labels); a meeting-bot API (Recall.ai, Attendee, Vexa);
  a custom Teams bot via Microsoft Graph (heavy: Azure setup and tenant admin consent).

## Files
- `meeting_notes.py` is the whole implementation (single file).
- `record_meeting.bat` is the launcher for a desktop shortcut. It asks "Summarize the meeting locally afterwards? [Y/n]" (default Y),
  then runs `python meeting_notes.py` with the Sonar devices, `--summarize` if chosen, and `%*`, then pauses.
- `requirements.txt` lists the dependencies (see Status for why `av<19` and `nvidia-cublas-cu12`).
- `meeting_notes.ico` is the icon of the "Meeting Notes" desktop shortcut. `make_icon.py` regenerates it
  (needs Pillow, which is deliberately not in `requirements.txt`).

## How it works
1. **Capture** uses PyAudioWPatch (WASAPI). Two streams are opened at once: the default
   microphone and the loopback of the default output device (what the user hears).
   Each stream uses its device's native sample rate and channel count and is written to
   its own WAV (`mic.wav`, `loopback.wav`) by a writer thread via a queue.
2. **Gap padding.** WASAPI loopback delivers no frames while nothing is playing. `Track._writer`
   compares `time.monotonic()` against frames written and inserts silence for gaps over
   0.5 s, and pads to the full duration at stop. This keeps both tracks aligned with
   wall-clock time so merged timestamps are correct.
3. **Stop** on Enter (not Ctrl+C, because cmd shows "Terminate batch job?" with .bat launchers).
4. **Transcribe** with faster-whisper, per track, `vad_filter=True`. On a CUDA device it uses
   `large-v3` with float16, otherwise `small` with int8. If the GPU attempt raises (for
   example missing CUDA libs), it retries on CPU. `--model` overrides both.
5. **Merge** segments from both tracks sorted by start time, labelled `Me` (mic) and
   `Others` (loopback, all remote speakers merged). Written to `transcript.txt`.
6. **Cleanup.** WAVs are deleted after a successful transcript unless `--keep-audio`.
7. **Summary** (`--summarize`, off by default) writes `summary.md`, with a footer naming the model used.
   - Default `--summarize-with ollama`: local, nothing leaves the PC. It POSTs to Ollama's `/api/generate` with
     `think: false`, `keep_alive: 0` (frees VRAM right away) and `num_ctx` sized to the transcript (min 16k;
     Ollama silently truncates past it). Model: `--llm`, default `gemma4:31b`.
   - `--summarize-with claude` pipes the transcript to `claude -p` (sends it to Anthropic).
   - Both use the same `SUMMARY_PROMPT`. It asks for decisions, action items and open questions,
     written entirely in the transcript's language, and forbids invented owners and dates.
   - If the summary fails (Ollama down, model missing), the WAVs are kept and a `--from-folder` retry command is printed.
   - Model choice (2026-10-23, fake Dutch payroll meeting): gemma4:31b had the best Dutch and invented no facts.
     qwen3.8:27b was faster and more complete but used wrong words. qwen3.6:27b invented a weekday.
     EuroEval's Dutch board ranks Qwen3.6-27B and Gemma-4-31B as the top open models.

Output folder: `~/Documents/MeetingNotes/meeting_<YYYY-MM-DD_HHMM>/`.

## CLI options
`--list-devices`, `--mic-index`, `--loopback-index`, `--mic NAME`, `--loopback NAME` (case-insensitive
substring; overrides the index; errors if no device or several devices match), `--model`, `--language` (default auto-detect),
`--prompt` (vocabulary hint passed as `initial_prompt`), `--out-dir`, `--keep-audio`,
`--summarize`, `--summarize-with {ollama,claude}`, `--llm MODEL`, `--ollama-url`,
`--from-folder PATH` (skip recording, transcribe existing WAVs).

## Status
- **Tested on Windows 11 (2026-10-23)** with a Teams test call, Python 3.14, RTX 5080:
  capture, device selection by name, track alignment, CUDA `large-v3` and Dutch auto-detect work.
- Install with `pip install -r requirements.txt`. It pins `av<19` (PyAV 19 breaks faster-whisper 1.2.1:
  `unexpected keyword argument 'metadata_errors'`) and adds `nvidia-cublas-cu12`; ctranslate2 bundles
  cuDNN but not cuBLAS. `add_cuda_dll_dirs()` puts the pip-installed NVIDIA DLLs on the search path.
- This machine uses SteelSeries Sonar: Teams audio goes to "Sonar - Chat", while the Windows default output is
  "Sonar - Gaming" (96 kHz, 8 ch). The `.bat` therefore passes `--mic "Sonar - Microphone" --loopback "Sonar - Chat"`.
- Both summary backends are tested: Ollama/gemma4 (including missing-model and Ollama-down errors) and `claude -p`.
- Still untested: gap padding (Sonar Chat delivers continuous frames), `--from-folder` on killed recordings,
  and a full-length (1 h+) meeting through Gemma, which would show VRAM use and speed at larger context.

## Risks and things to verify first
1. **Loopback device matching.** The default speaker is matched to a loopback device by
   `speakers["name"] in lb["name"]`. Headsets/Bluetooth/docks may name things differently; `--list-devices` plus
   `--loopback-index` is the fallback.
2. **Channel count.** Streams open with the device's `maxInputChannels` (WASAPI shared mode
   needs the mix format). Devices with many channels produce big multichannel WAVs;
   faster-whisper downmixes via PyAV. Check this works.
3. **Output device changes mid-meeting** (headset plugged in, Teams switches device) can leave the
   loopback silent. Not handled.
4. **Killed process.** If the window is closed instead of pressing Enter, WAV headers are not
   finalized. `--from-folder` may fail on such files. A recovery step (for example ffmpeg re-mux) is not implemented.
5. **CUDA on Windows** needs matching cuBLAS/cuDNN for the installed ctranslate2 version.
   Check the faster-whisper README for current requirements rather than assuming.
6. **Language.** Dutch + English technical jargon mixed in one meeting; faster-whisper detects one
   language per file. Test auto vs `--language nl`, and `--prompt` for terms.
7. **Echo.** With speakers instead of a headset the mic re-captures remote audio, so text appears twice.
8. **Speakers are not separated** within `Others`.

## Possible next steps
- Run on a short test call and fix whatever breaks (device selection first).
- Add speaker diarization (WhisperX with pyannote; gated models need a Hugging Face token) or
  compare against the Teams-generated transcript, which already has speaker labels.
- Handle device changes by reopening the loopback stream, or finalize partial WAVs on crash.
- Add a small tray/GUI start-stop instead of the console window; optionally a global hotkey.
- Add a `requirements.txt` and a venv-aware launcher (`.bat` currently calls system `python`).
- Add tests for the merge/format logic (`fmt_time`, segment sorting) and for gap padding using synthetic input.

## Constraints and preferences
- Target: Windows work laptop. GPU availability there is unknown; the user may also have an NVIDIA GPU at home.
- Recording colleagues' voices needs participant awareness and compliance with employer policy and GDPR.
  The default `--summarize` (Ollama) stays local. Only `--summarize-with claude` sends transcript text to Anthropic,
  so check policy before using that on company meetings.
  Subscription terms for scripted `claude -p` use should be checked.
- Keep answers direct and technically precise. Do not invent API details or use placeholder
  syntax in commands; verify library APIs against installed versions or the docs.
