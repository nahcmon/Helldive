# Helldive

A local Windows accessibility assistant that uses LFM3-Omni-2B to see your screen and control your mouse and keyboard by voice.

## Run on Windows

1. Double-click [start.bat](start.bat). Drag the ember anywhere on the desktop. Helldive remembers where you leave it.
2. Click the ember or press **Ctrl+Shift+Space** to open the command bar. Click the microphone, say **“Could you refresh this Chrome tab?”**, then review the editable transcript and choose **Send**. You can also type a request.
3. **Always listen** starts enabled and can suggest a draft without a wake word. Click **Review voice command** to open that draft. **… → Settings** lets you change microphone and screen capture, choose an input device, or pin a window. Speech language is detected automatically and **Speak replies** starts off.
4. Choose **Apply** if an action needs review. Use the Stop button or **Ctrl+Alt+Space** to interrupt and release screen and microphone capture. Run [stop.bat](stop.bat) to shut down Helldive and its GPU worker.

Say **“Write ‘check this’ near the top of the screen”**, **“Draw an arrow pointing at this button”**, or **“Draw a blue circle here.”** Follow up with **“Move the note left,”** **“Change it to ‘done’,”** or **“Erase all annotations.”** The notes and drawings float above your apps and pass mouse input through to them.

Try **Describe my screen**, **Open Notepad**, or **Refresh this tab**. Helldive observes accessible controls and the shared screen, then uses ordinary Windows mouse and keyboard input.

## Engine

Helldive runs [Liquid AI's LFM3-Omni-2B](https://huggingface.co/LiquidAI/LFM3-Omni-2B) through the CUDA build of [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#websocket-v1realtime-realtime-transcription). The launcher uses the first available backbone in this order: local Q5_K_M, local Q8_0, and BF16. All three use the original F16 audio and vision projector.

For a fresh checkout, use Python 3.11+ with Tk and the Microsoft Edge WebView2 Runtime, then run `python -m pip install -r requirements.txt`. Run `python -m speech_asr` once to download the local speech model. Place a Windows CUDA build of llama.cpp with LFM3-Omni streaming support on disk, along with a compatible backbone and projector from the [GGUF repository](https://huggingface.co/LiquidAI/LFM3-Omni-2B-GGUF). Set `HELLDIVE_ENGINE`, `HELLDIVE_MODEL`, and `HELLDIVE_PROJECTOR` to those files before launching. The tested llama.cpp build is 12633.

Dictation uses FluidVoice Labs' [Fluid Speech Pro ONNX](https://huggingface.co/FluidVoice-Labs/fluid-speech-pro-onnx) under CC BY 4.0, the Windows-compatible export of the speech model used by Norio. Helldive runs the INT8 export locally on the CPU, leaving the GPU available for desktop control.

The worker uses greedy text decoding with temperature 0, top-k 1, top-p 1, min-p 0, and a text repetition penalty of 1. Reasoning and reasoning preservation are disabled. The F16 projector uses its GGUF audio settings, with temperature 0.4 and repetition penalty 1.2. The worker keeps CUDA graph replay enabled on compatible builds, uses 1,024-token prefill microbatches, and lets the backend choose Flash Attention by operator support. [Liquid AI's sampling guidance](https://huggingface.co/LiquidAI/LFM3-Omni-2B#sampling-parameters)

The app and worker listen on loopback. Frames, microphone audio, and conversation state are held in memory for the active session. The app keeps worker startup and runtime diagnostic logs in `.runtime`.

## How it overlaps work

- The Windows capture lane keeps the latest desktop frame available and updates the preview about five times a second.
- Native Windows capture delivers 16 kHz microphone PCM in 80 ms chunks. Fluid Speech Pro transcribes the finished utterance. While ambient capture is enabled, llama.cpp also processes the audio as it arrives and checks whether the confirmed transcript sounds like a command.
- Microphone input fills a draft. Sending the draft submits the edited text through the same desktop-control path as a typed request.
- The model can inspect Windows accessibility controls and choose keyboard shortcuts, clicks, scrolls, or drags. It sees the result after each step.
- Automatic review uses a small CPU-only naïve Bayes classifier trained from bundled examples. Deterministic checks independently enforce target window identity, supported actions, expiry, and freshness at the click location.

## Reproduce the speed test

Run `python benchmark.py --weights q5 --clicks 300` on an interactive Windows desktop. A test window changes which of two targets is green. LFM3-Omni sees a fresh image and makes one choice per target, the CPU reviewer checks it, Windows receives a click, and the fixture validates the hit. **Ctrl+Alt+Space** aborts the benchmark. Use `--weights q8` or `--weights bf16` for comparison. The inference rows report prompt tokens, prefill time, first-token latency, and decode rate.

The RTX 3080 Ti produced a median **257 tok/s** with Q8_0 and **181 tok/s** with BF16 on three 120-token warmed runs per variant. The native click test verified **300/300** hits at **440 clicks/min**, including capture, model selection, review, Windows input, and fixture verification. Median response was **137 ms** per click and **0.013 ms** for the CPU reviewer. Those results cover a controlled two-target test. General desktop tasks depend on visual complexity and app response time.
