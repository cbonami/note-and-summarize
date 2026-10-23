#!/usr/bin/env python3
"""
Record a meeting on Windows (system audio + microphone) and transcribe it
locally with faster-whisper. Optionally summarize with a local Ollama model
(default) or the Claude Code CLI.

Setup (once):
    pip install -r requirements.txt
    ollama pull gemma4:31b                       # only for --summarize

Usage:
    python meeting_notes.py                      # record, press Enter to stop, then transcribe
    python meeting_notes.py --list-devices       # show WASAPI devices and their indexes
    python meeting_notes.py --language nl        # force Dutch (default: auto-detect)
    python meeting_notes.py --summarize          # also summarize locally with Ollama
    python meeting_notes.py --summarize --summarize-with claude   # summarize with `claude -p` instead
    python meeting_notes.py --from-folder PATH   # transcribe an existing recording folder

Output goes to Documents\\MeetingNotes\\meeting_<date>_<time>\\ :
    transcript.txt  (always)
    summary.md      (with --summarize)
    mic.wav, loopback.wav  (only with --keep-audio, otherwise deleted after a successful transcript)

Only record meetings where all participants know about it and your employer's
policy allows it.
"""

import argparse
import datetime as dt
import queue
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

MIC_FILE = "mic.wav"
LOOP_FILE = "loopback.wav"
SAMPLE_WIDTH = 2  # 16-bit PCM
DEFAULT_LLM = "gemma4:31b"  # best Dutch of the local models tested (see HANDOFF.md)
OLLAMA_URL = "http://localhost:11434"


# --------------------------------------------------------------------------
# Recording
# --------------------------------------------------------------------------
class Track:
    """Streams one audio source to a WAV file via a writer thread.

    WASAPI loopback delivers no data while nothing is playing, which would make
    the file shorter than the meeting and break timestamps. The writer compares
    the wall clock with the number of frames written and inserts silence for gaps.
    """

    def __init__(self, path, rate, channels, t0):
        self.rate = rate
        self.channels = channels
        self.t0 = t0
        self.frames = 0
        self.q = queue.Queue()
        self.wf = wave.open(str(path), "wb")
        self.wf.setnchannels(channels)
        self.wf.setsampwidth(SAMPLE_WIDTH)
        self.wf.setframerate(rate)
        self.thread = threading.Thread(target=self._writer, daemon=True)
        self.thread.start()

    def callback(self, in_data, frame_count, time_info, status):
        import pyaudiowpatch as pyaudio

        self.q.put((time.monotonic(), in_data))
        return (None, pyaudio.paContinue)

    def _pad_to(self, target_frames):
        gap = target_frames - self.frames
        if gap > 0:
            self.wf.writeframes(b"\x00" * gap * self.channels * SAMPLE_WIDTH)
            self.frames += gap

    def _writer(self):
        while True:
            t, data = self.q.get()
            if data is None:  # end marker: pad to the total meeting length
                self._pad_to(int((t - self.t0) * self.rate))
                break
            n = len(data) // (self.channels * SAMPLE_WIDTH)
            expected = int((t - self.t0) * self.rate)
            if expected - (self.frames + n) > self.rate // 2:  # gap of more than 0.5 s
                self._pad_to(expected - n)
            self.wf.writeframes(data)
            self.frames += n

    def close(self):
        self.q.put((time.monotonic(), None))
        self.thread.join()
        self.wf.close()


def list_devices():
    import pyaudiowpatch as pyaudio

    p = pyaudio.PyAudio()
    try:
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            host = p.get_host_api_info_by_index(d["hostApi"])["name"]
            if d["maxInputChannels"] > 0 and "WASAPI" in host:
                kind = "loopback (system audio)" if d.get("isLoopbackDevice") else "input (microphone)"
                print(f"{i:3d}  {kind:24s}  {d['name']}  [{int(d['defaultSampleRate'])} Hz, {d['maxInputChannels']} ch]")
    finally:
        p.terminate()


def find_device(p, wasapi, name, loopback):
    """Return the WASAPI capture device whose name contains `name` (case-insensitive).

    Indexes change when devices are plugged in or out; names don't.
    """
    matches = []
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        if (
            d["hostApi"] == wasapi["index"]
            and d["maxInputChannels"] > 0
            and bool(d.get("isLoopbackDevice")) == loopback
            and name.lower() in d["name"].lower()
        ):
            matches.append(d)
    kind = "loopback" if loopback else "microphone"
    if not matches:
        raise RuntimeError(f"No {kind} device matching '{name}'. Try --list-devices.")
    if len(matches) > 1:
        names = "\n  ".join(d["name"] for d in matches)
        raise RuntimeError(f"'{name}' matches several {kind} devices; be more specific:\n  {names}")
    return matches[0]


def record(out_dir, mic_index, loop_index, mic_name=None, loop_name=None):
    import pyaudiowpatch as pyaudio

    out_dir.mkdir(parents=True, exist_ok=True)
    p = pyaudio.PyAudio()
    streams, tracks = [], []
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)

        if loop_name:
            loop_dev = find_device(p, wasapi, loop_name, loopback=True)
        elif loop_index is None:
            speakers = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if not speakers.get("isLoopbackDevice"):
                for lb in p.get_loopback_device_info_generator():
                    if speakers["name"] in lb["name"]:
                        speakers = lb
                        break
                else:
                    raise RuntimeError("No loopback device found for the default output device. Try --list-devices.")
            loop_dev = speakers
        else:
            loop_dev = p.get_device_info_by_index(loop_index)

        if mic_name:
            mic_dev = find_device(p, wasapi, mic_name, loopback=False)
        else:
            mic_dev = p.get_device_info_by_index(wasapi["defaultInputDevice"] if mic_index is None else mic_index)

        print(f"System audio : {loop_dev['name']}")
        print(f"Microphone   : {mic_dev['name']}")

        t0 = time.monotonic()
        for dev, filename in ((mic_dev, MIC_FILE), (loop_dev, LOOP_FILE)):
            rate = int(dev["defaultSampleRate"])
            channels = int(dev["maxInputChannels"])
            track = Track(out_dir / filename, rate, channels, t0)
            tracks.append(track)
            streams.append(
                p.open(
                    format=pyaudio.paInt16,
                    channels=channels,
                    rate=rate,
                    input=True,
                    input_device_index=dev["index"],
                    frames_per_buffer=2048,
                    stream_callback=track.callback,
                )
            )

        print("\nRecording... press Enter in this window to stop.\n")
        try:
            input()
        except (KeyboardInterrupt, EOFError):
            pass
    finally:
        for s in streams:
            try:
                s.stop_stream()
                s.close()
            except Exception:
                pass
        for t in tracks:
            t.close()
        p.terminate()
    print("Recording stopped.")


# --------------------------------------------------------------------------
# Transcription
# --------------------------------------------------------------------------
def fmt_time(seconds):
    s = int(seconds)
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def add_cuda_dll_dirs():
    """Make pip-installed NVIDIA DLLs (e.g. nvidia-cublas-cu12) loadable on Windows.

    ctranslate2 bundles cuDNN but not cuBLAS, and loads it lazily, so the folder
    goes on PATH as well as through os.add_dll_directory.
    """
    if sys.platform != "win32":
        return
    import os

    try:
        import nvidia
    except ImportError:
        return
    for root in nvidia.__path__:
        for bin_dir in Path(root).glob("*/bin"):
            os.add_dll_directory(str(bin_dir))
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


def transcribe_folder(folder, model_name, language, prompt):
    add_cuda_dll_dirs()
    from faster_whisper import WhisperModel
    import ctranslate2

    tracks = [("Me", folder / MIC_FILE), ("Others", folder / LOOP_FILE)]
    attempts = []
    if ctranslate2.get_cuda_device_count() > 0:
        attempts.append(("cuda", "float16", model_name or "large-v3"))
    attempts.append(("cpu", "int8", model_name or "small"))

    for device, compute, name in attempts:
        try:
            print(f"Loading model '{name}' on {device} ({compute})...")
            model = WhisperModel(name, device=device, compute_type=compute)
            lines = []
            for label, path in tracks:
                if not path.exists():
                    continue
                print(f"Transcribing {label} track...")
                segments, info = model.transcribe(
                    str(path),
                    language=language,
                    vad_filter=True,
                    initial_prompt=prompt,
                )
                for seg in segments:
                    text = seg.text.strip()
                    if text:
                        lines.append((seg.start, label, text))
                print(f"  detected language: {info.language} ({info.language_probability:.0%})")
            return sorted(lines)
        except Exception as exc:  # e.g. missing CUDA libraries -> fall back to CPU
            print(f"Transcription on {device} failed: {exc}")

    raise SystemExit("Transcription failed on all devices. The audio files were kept.")


def write_transcript(folder, lines):
    path = folder / "transcript.txt"
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"Meeting transcript - {folder.name}\n")
        f.write("'Me' = microphone track; 'Others' = all remote participants merged (speakers not separated).\n\n")
        for start, label, text in lines:
            f.write(f"[{fmt_time(start)}] {label}: {text}\n")
    return path


# --------------------------------------------------------------------------
# Optional summary: local Ollama model (default) or the Claude Code CLI
# --------------------------------------------------------------------------
SUMMARY_PROMPT = (
    "Summarize this meeting transcript with three sections: key decisions, action items, "
    "and open questions. Write everything, including the section headings and words like "
    "'unknown', in the language of the transcript (for a Dutch meeting: Beslissingen, "
    "Actiepunten, Open vragen, onbekend).\n"
    "- 'Me' is the user; 'Others' merges all remote participants, so speakers are not "
    "labelled. Infer names only from what is said (e.g. someone addressed by name).\n"
    "- Only list something as a decision if it was explicitly agreed. Topics left "
    "undecided go under open questions.\n"
    "- List every task as a separate action item with its owner and deadline as stated. "
    "Say so when the owner or deadline is not clear. Never invent names, dates "
    "or weekdays."
)


def summarize_with_ollama(text, model, url):
    import json
    import urllib.error
    import urllib.request

    # Ollama silently truncates prompts longer than num_ctx, so size it to the transcript
    # (roughly 3 characters per token for Dutch/English) with room for the answer.
    num_ctx = max(16384, (len(text) // 3 + 4096 + 4095) // 4096 * 4096)
    body = {
        "model": model,
        "prompt": f"{SUMMARY_PROMPT}\n\n{text}",
        "stream": False,
        "think": False,  # reasoning models are much slower and not better at this
        "keep_alive": 0,  # free the VRAM right after the summary
        "options": {"num_ctx": num_ctx},
    }
    req = urllib.request.Request(
        f"{url}/api/generate",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    print(f"Summarizing locally with {model} (context {num_ctx} tokens)...")
    try:
        with urllib.request.urlopen(req, timeout=1800) as resp:
            result = json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        if e.code == 404:
            print(f"Model '{model}' is not installed; run: ollama pull {model}")
        else:
            print(f"Ollama returned HTTP {e.code}: {detail}")
        return None
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"Could not reach Ollama at {url} ({e}). Is Ollama running?")
        return None
    if result.get("prompt_eval_count", 0) >= num_ctx:
        print("Warning: the transcript may have been truncated; the summary can miss the end.")
    return result["response"]


def summarize_with_claude(text):
    exe = shutil.which("claude")
    if not exe:
        print("Claude Code CLI ('claude') not found on PATH; skipping summary.")
        return None
    print("Sending the transcript to Claude for a summary...")
    result = subprocess.run([exe, "-p", SUMMARY_PROMPT], input=text, capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        print(f"Summary failed: {result.stderr.strip()}")
        return None
    return result.stdout


def summarize(transcript_path, backend, model, url):
    text = transcript_path.read_text(encoding="utf-8")
    if backend == "claude":
        summary, source = summarize_with_claude(text), "Claude (claude -p)"
    else:
        summary, source = summarize_with_ollama(text, model, url), f"{model} (local, Ollama)"
    if summary is None:
        print(f'No summary written. Retry with: python meeting_notes.py --from-folder "{transcript_path.parent}" --summarize')
        return False
    out = transcript_path.parent / "summary.md"
    out.write_text(f"{summary.strip()}\n\n---\n_Summary generated by {source}._\n", encoding="utf-8")
    print(f"Summary saved: {out}")
    return True


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Record and locally transcribe a meeting.")
    ap.add_argument("--list-devices", action="store_true", help="list WASAPI devices and exit")
    ap.add_argument("--mic-index", type=int, help="microphone device index (default: Windows default input)")
    ap.add_argument("--loopback-index", type=int, help="loopback device index (default: loopback of default output)")
    ap.add_argument("--mic", help="microphone by name substring, e.g. 'Sonar - Microphone' (overrides --mic-index)")
    ap.add_argument("--loopback", help="loopback device by name substring, e.g. 'Sonar - Chat' (overrides --loopback-index)")
    ap.add_argument("--model", help="Whisper model (default: large-v3 on GPU, small on CPU)")
    ap.add_argument("--language", help="language code such as nl or en (default: auto-detect)")
    ap.add_argument("--prompt", help="optional vocabulary hint, e.g. 'Axon Framework, Pulsar, Kubernetes'")
    ap.add_argument("--out-dir", type=Path, default=Path.home() / "Documents" / "MeetingNotes")
    ap.add_argument("--keep-audio", action="store_true", help="keep the WAV files after transcription")
    ap.add_argument("--summarize", action="store_true", help="summarize the transcript (locally by default)")
    ap.add_argument("--summarize-with", choices=("ollama", "claude"), default="ollama",
                    help="ollama = local model, nothing leaves the PC (default); claude = send to Anthropic via `claude -p`")
    ap.add_argument("--llm", default=DEFAULT_LLM, help=f"Ollama model for the summary (default: {DEFAULT_LLM})")
    ap.add_argument("--ollama-url", default=OLLAMA_URL, help=f"Ollama server (default: {OLLAMA_URL})")
    ap.add_argument("--from-folder", type=Path, help="skip recording; transcribe WAV files in this folder")
    args = ap.parse_args()

    if args.list_devices:
        list_devices()
        return

    if args.from_folder:
        folder = args.from_folder
    else:
        folder = args.out_dir / f"meeting_{dt.datetime.now():%Y-%m-%d_%H%M}"
        record(folder, args.mic_index, args.loopback_index, args.mic, args.loopback)

    lines = transcribe_folder(folder, args.model, args.language, args.prompt)
    transcript = write_transcript(folder, lines)
    print(f"Transcript saved: {transcript}")

    summary_ok = True
    if args.summarize:
        summary_ok = summarize(transcript, args.summarize_with, args.llm, args.ollama_url)

    if not summary_ok:
        print("Audio files kept so the retry above works.")
    elif not args.keep_audio:
        for name in (MIC_FILE, LOOP_FILE):
            (folder / name).unlink(missing_ok=True)
        print("Audio files deleted (use --keep-audio to keep them).")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(str(e))
