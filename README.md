# Helldive

A local Windows accessibility assistant that uses LFM3-Omni-2B to see your screen and control your mouse and keyboard by voice.

## Run on Windows

1. Double-click [start.bat](start.bat). Drag the ember anywhere on the desktop. Helldive remembers where you leave it.
2. Say **“Could you refresh this Chrome tab?”** or click the ember to type a request. **Ctrl+Shift+Space** also opens the command bar.
3. Use the mic and screen buttons to control capture. Both start enabled. **… → Settings** lets you select a microphone, check the input level, select a monitor, or pin a window. **Speak replies** starts off.
4. If an action needs review, choose **Apply** or say **“Apply action.”**
5. Say **“Wait”** or **“Cancel that”** to interrupt. **“Stop listening,”** the Stop button, and **Ctrl+Alt+Space** also release screen and microphone capture. Run [stop.bat](stop.bat) to shut down Helldive and its GPU worker.

Say **“Write ‘check this’ near the top of the screen”**, **“Draw an arrow pointing at this button”**, or **“Draw a blue circle here.”** Follow up with **“Move the note left,”** **“Change it to ‘done’,”** or **“Erase all annotations.”** The notes and drawings float above your apps and pass mouse input through to them.

Try **Describe my screen**, **Open Notepad**, or **Go to a click speed test website and test how fast you can click.** When approved, the last request runs a five-second round in an isolated Chromium session, makes one model decision per click, and reads the site's final count. This test needs internet access. [Click Speed Test](https://click-speed-test.com/)

## Engine

Helldive runs [Liquid AI's LFM3-Omni-2B](https://huggingface.co/LiquidAI/LFM3-Omni-2B) through the CUDA build of [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#websocket-v1realtime-realtime-transcription). The launcher uses the first available backbone in this order: local Q5_K_M, local Q8_0, and BF16. All three use the original F16 audio and vision projector.

For a fresh checkout, use Python 3.11+ with Tk and the Microsoft Edge WebView2 Runtime, then run `python -m pip install -r requirements.txt`. Place a Windows CUDA build of llama.cpp with LFM3-Omni streaming support on disk, along with a compatible backbone and projector from the [GGUF repository](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF). Set `HELLDIVE_ENGINE`, `HELLDIVE_MODEL`, and `HELLDIVE_PROJECTOR` to those files before launching. The tested llama.cpp build is 12633.

The worker uses greedy text decoding with temperature 0, top-k 1, top-p 1, min-p 0, and a text repetition penalty of 1. Reasoning and reasoning preservation are disabled. The F16 projector uses its GGUF audio settings, with temperature 0.4 and repetition penalty 1.2. The worker keeps CUDA graph replay enabled on compatible builds, uses 1,024-token prefill microbatches, and lets the backend choose Flash Attention by operator support. [Liquid AI's sampling guidance](https://huggingface.co/LiquidAI/LFM3-Omni-2B#sampling-parameters)

The app and worker listen on loopback. Frames, microphone audio, and conversation state are held in memory for the active session. The app keeps worker startup and runtime diagnostic logs in `.runtime`. The online click test is optional and receives browser clicks without access to the shared screen or microphone.

## How it overlaps work

- The Windows capture lane keeps the latest desktop frame available and updates the preview about five times a second.
- Native Windows capture delivers 16 kHz microphone PCM in 80 ms chunks. llama.cpp prefills the utterance as it arrives. Separate slots let the same LFM3-Omni checkpoint transcribe partial speech while the screen observation and action loop runs.
- The model can inspect Windows accessibility controls and choose keyboard shortcuts, clicks, scrolls, or drags. It sees the result after each step. A complete initial clause can start a reversible action before you finish speaking.
- A local LFM3-Omni classification call uses the utterance and active window to decide if speech is directed at the computer. A new directed command cancels running work. Input already delivered to Windows stays applied.
- Automatic review uses a small CPU-only naïve Bayes classifier trained from bundled examples. Deterministic checks independently enforce target window identity, supported actions, expiry, and freshness at the click location.

LFM3-Omni’s native audio turns end before it generates a response. Helldive runs separate transcription and action sequences so it can act on partial speech while the complete utterance still streams. [llama.cpp realtime documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#realtime-conversation)

## Reproduce the speed test

Run `python benchmark.py --weights q5 --clicks 300` on an interactive Windows desktop. A test window changes which of two targets is green. LFM3-Omni sees a fresh image and makes one choice per target, the CPU reviewer checks it, Windows receives a click, and the fixture validates the hit. **Ctrl+Alt+Space** aborts the benchmark. Use `--weights q8` or `--weights bf16` for comparison. The inference rows report prompt tokens, prefill time, first-token latency, and decode rate.

The RTX 3080 Ti produced a median **257 tok/s** with Q8_0 and **181 tok/s** with BF16 on three 120-token warmed runs per variant. The native click test verified **300/300** hits at **440 clicks/min**, including capture, model selection, review, Windows input, and fixture verification. Median response was **137 ms** per click and **0.013 ms** for the CPU reviewer. Those results cover a controlled two-target test. General desktop tasks depend on visual complexity and app response time.
