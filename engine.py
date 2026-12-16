"""Own one warmed, GPU-resident llama.cpp worker on loopback."""

import asyncio
from base64 import b64encode
from contextlib import aclosing, nullcontext
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess

import aiohttp
from PIL import Image

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / ".runtime"
DEFAULT_ENGINE = ROOT.parent / "engines/llama.cpp-src/build-cuda/bin/llama-server.exe"
MODEL_DIR = ROOT.parent / "models/LiquidAI/LFM3-Omni-2B-GGUF"
BF16 = MODEL_DIR / "LFM3-Omni-2B-BF16.gguf"
Q8 = RUNTIME / "LFM3-Omni-2B-Q8_0.gguf"
Q5 = RUNTIME / "LFM3-Omni-2B-Q5_K_M.gguf"
PROJECTOR = MODEL_DIR / "mmproj-LFM3-Omni-2B-F16.gguf"


class Engine:
    def __init__(self):
        self.exe = Path(os.environ.get("HELLDIVE_ENGINE", DEFAULT_ENGINE))
        default_model = next((path for path in (Q5, Q8) if path.is_file()), BF16)
        self.model = Path(os.environ.get("HELLDIVE_MODEL", default_model))
        self.projector = Path(os.environ.get("HELLDIVE_PROJECTOR", PROJECTOR))
        self.error = ""
        self.ready = False
        self.process = None
        self.client = None
        self.gate = asyncio.Lock()
        self.url = ""
        self.alias = "lfm3-omni"

    async def start(self):
        try:
            for path in (self.exe, self.model, self.projector):
                if not path.is_file():
                    raise RuntimeError(f"Missing {path}. See README for local engine setup.")
            RUNTIME.mkdir(exist_ok=True)
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            self.url = f"http://127.0.0.1:{port}"
            token = secrets.token_urlsafe(32)
            self.client = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {token}"},
                timeout=aiohttp.ClientTimeout(total=100, sock_connect=2, sock_read=45),
            )
            worker_env = os.environ.copy()
            # The CUDA backend disables graphs when the variable exists, even at "0".
            worker_env.pop("GGML_CUDA_DISABLE_GRAPHS", None)
            worker_env.setdefault("GGML_CUDA_GRAPH_CHUNK_SIZE", "128")
            with (RUNTIME / "engine.log").open("wb") as log:
                self.process = await asyncio.create_subprocess_exec(
                    str(self.exe), "--model", str(self.model), "--mmproj", str(self.projector),
                    "--host", "127.0.0.1", "--port", str(port), "--alias", self.alias, "--api-key", token,
                    "--ctx-size", "24576", "--parallel", "3", "--n-gpu-layers", "99", "--ubatch-size", "1024",
                    "--flash-attn", "auto", "--reasoning", "off", "--no-reasoning-preserve",
                    "--temp", "0", "--top-k", "1", "--top-p", "1", "--min-p", "0", "--repeat-penalty", "1",
                    "--no-webui", "--no-slots", "--log-verbosity", "2",
                    env=worker_env, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            for _ in range(120):
                if self.process.returncode is not None:
                    raise RuntimeError("CUDA worker exited. See .runtime/engine.log.")
                try:
                    async with self.client.get(self.url + "/health") as response:
                        if response.status == 200:
                            break
                except aiohttp.ClientError:
                    pass
                await asyncio.sleep(.5)
            else:
                raise RuntimeError("CUDA worker startup timed out. See .runtime/engine.log.")
            image = BytesIO()
            Image.new("RGB", (1440, 810), "#62666a").save(image, "JPEG")
            warm = [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64encode(image.getvalue()).decode()}},
                {"type": "text", "text": "List ten common colors in one line."},
            ]}]
            async with aclosing(self.completion(warm, limit=12)) as completion:
                async for _ in completion:
                    pass
            self.ready = True
        except (OSError, RuntimeError, aiohttp.ClientError, TimeoutError) as error:
            self.error = str(error)

    async def close(self):
        if self.client:
            await self.client.close()
        if self.process and self.process.returncode is None:
            self.process.terminate()
            await self.process.wait()

    def state(self):
        dead = self.process is not None and self.process.returncode is not None
        weights = next((name for name in ("Q5_K_M", "Q8_0", "BF16") if self.model.stem.endswith(name)),
                       self.model.stem)
        return {
            "ready": self.ready and not dead,
            "error": self.error or ("CUDA worker exited. See .runtime/engine.log." if dead else ""),
            "weights": weights,
        }

    async def completion(self, messages, tools=None, limit=200, grammar=None, serialize=True):
        body = {
            "model": self.alias, "messages": messages, "stream": True,
            "max_tokens": limit, "temperature": 0, "cache_prompt": True,
            "timings_per_token": True,
        }
        if tools:
            body.update(tools=tools, tool_choice="auto")
        if grammar:
            body["grammar"] = grammar
        async with self.gate if serialize else nullcontext():
            async with self.client.post(self.url + "/v1/chat/completions", json=body) as response:
                if response.status != 200:
                    detail = await response.text()
                    raise RuntimeError(f"Model rejected the turn ({response.status}): {detail[:220]}")
                async for line in response.content:
                    if not line.startswith(b"data: "):
                        continue
                    value = line[6:].strip()
                    if value == b"[DONE]":
                        break
                    chunk = json.loads(value)
                    if chunk.get("error"):
                        raise RuntimeError(chunk["error"].get("message", "Generation failed."))
                    yield chunk

    async def speech(self, text):
        # With no sampler overrides, llama.cpp uses greedy backbone sampling and
        # the projector's native audio defaults (temperature 0.4, repeat penalty 1.2).
        payload = {
            "prompt": text, "response_format": "pcm16", "stream": True,
        }
        async with self.gate:
            async with self.client.post(self.url + "/tts", json=payload) as response:
                if response.status != 200:
                    raise RuntimeError(f"Voice output failed ({response.status}).")
                async for chunk in response.content.iter_chunked(8192):
                    yield chunk

    async def realtime(self):
        return await self.client.ws_connect(self.url + "/v1/realtime?intent=transcription",
                                            heartbeat=15, max_msg_size=400_000)

    async def preview_transcript(self, wav, language, timeout=2.5):
        body = aiohttp.FormData()
        body.add_field("file", wav, filename="speech.wav", content_type="audio/wav")
        body.add_field("model", self.alias)
        body.add_field("temperature", "0")
        if language:
            body.add_field("language", language)
        async with asyncio.timeout(timeout):
            async with self.client.post(self.url + "/v1/audio/transcriptions", data=body) as response:
                if response.status != 200:
                    raise RuntimeError(f"Live transcription failed ({response.status}).")
                return (await response.json())["text"].strip()


async def gpu_memory():
    try:
        proc = await asyncio.create_subprocess_exec(
            "nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            output, _ = await asyncio.wait_for(proc.communicate(), 2)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            return None
        used, total = map(int, output.decode().splitlines()[0].split(","))
        return {"used": used, "total": total}
    except (OSError, ValueError, IndexError):
        return None
