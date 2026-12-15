# Helldive

A local, low-latency Windows copilot that sees your screen, hears your voice on demand, and takes supervised action with LFM3-Omni-2B.

## Run on Windows

1. Double-click [start.bat](start.bat). Helldive places an ember at the top center of the desktop. The mark is opaque, with a transparent surround.
2. Click the ember or press **Ctrl+Shift+Space** to open the command bar. The screen icon shares the selected monitor. **… → Settings** lets you select a monitor or a window to control.
3. Review a proposed action and choose **Apply**. **Auto in window** opts into lower-risk actions in Notepad, Calculator, or Paint.
4. The mic, hands-free listening, and spoken replies start off. The mic button starts and finishes a spoken turn. **Hands-free** and **Speak replies** are in Settings. Say “apply action,” “dismiss action,” or “stop Helldive” when hands-free listening is enabled.
5. Press **Esc** inside Helldive to interrupt, or **Ctrl+Alt+Space** anywhere to stop the session and release screen and microphone capture. Run [stop.bat](stop.bat) to shut down Helldive and its GPU worker.

Try **Describe my screen**, **Open Notepad**, or **Go to a click speed test website and test how fast you can click.** When approved, the last request runs a five-second round in an isolated Chromium session, makes one model decision per click, and reads the site's final count. This test needs internet access. [Click Speed Test](https://click-speed-test.com/)

## Engine

Helldive runs [Liquid AI's LFM3-Omni-2B](https://huggingface.co/LiquidAI/LFM3-Omni-2B) through the CUDA build of [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#websocket-v1realtime-realtime-transcription). This machine's existing weights and engine are detected automatically. The launcher prefers the locally derived Q8_0 backbone with the original F16 audio/vision projector, with BF16 available as a fallback.

For a fresh checkout, use Python 3.11+ with Tk and the Microsoft Edge WebView2 Runtime, then run `python -m pip install -r requirements.txt`. Place a Windows CUDA build of llama.cpp with LFM3-Omni streaming support on disk, along with a compatible backbone and projector from the [GGUF repository](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF). Set `HELLDIVE_ENGINE`, `HELLDIVE_MODEL`, and `HELLDIVE_PROJECTOR` to those files before launching. The tested llama.cpp build is 12633.

The worker uses greedy text decoding with temperature 0, top-k 1, top-p 1, min-p 0, and a text repetition penalty of 1. Reasoning and reasoning preservation are disabled. The Q8_0 and BF16 configurations use the original F16 projector's audio settings. I verified audio temperature 0.4 and repetition penalty 1.2 in the actual GGUF header. The text sampling settings stay at their greedy defaults when the speech decoder runs. [Liquid AI's sampling guidance](https://huggingface.co/LiquidAI/LFM3-Omni-2B#sampling-parameters)

The app and worker listen on loopback. Frames, microphone audio, and conversation state are held in memory for the active session. The app keeps worker startup and runtime diagnostic logs in `.runtime`. The online click test is optional and receives browser clicks without access to the shared screen or microphone.

## How it overlaps work

- The Windows capture lane keeps the latest desktop frame available and updates the preview about five times a second.
- The browser sends 16 kHz microphone PCM in 80 ms chunks. llama.cpp prefills audio as it arrives. While the utterance is open, a second inference slot analyzes changing screen snapshots and keeps up to two recent observations in memory.
- At the end of the utterance, Helldive uses the transcript, the latest screen frame, and any recent observations to propose the next action. After an action succeeds, it can read the changed desktop and plan another step. A new request interrupts an active plan.
- Automatic review uses a small CPU-only naïve Bayes classifier trained from bundled examples. Deterministic checks independently enforce target window identity, supported actions, expiry, and freshness at the click location.

LFM3-Omni generates a response after the audio turn ends. The overlap comes from the streaming audio encoder, periodic visual inference, and cancellable action planning. It uses separate inference sequences and does not provide Skydive's single-stream full-duplex behavior. [OpenAI's Skydive announcement](https://openai.com/index/meet-skydive/)

## Reproduce the speed test

Run `python benchmark.py --weights q8 --clicks 300` on an interactive Windows desktop. A test window changes which of two targets is green. LFM3-Omni sees a fresh image and makes one choice per target, the CPU reviewer checks it, Windows receives a click, and the fixture validates the hit. **Ctrl+Alt+Space** aborts the benchmark. Use `python benchmark.py --weights bf16` for the text decode comparison.

The RTX 3080 Ti produced a median **257 tok/s** with Q8_0 and **181 tok/s** with BF16 on three 120-token warmed runs per variant. The native click test verified **300/300** hits at **440 clicks/min**, including capture, model selection, review, Windows input, and fixture verification. Median response was **137 ms** per click and **0.013 ms** for the CPU reviewer. Those results cover a controlled two-target test. General desktop tasks depend on visual complexity and app response time.
