"""Windows microphone capture with bounded, local 80 ms PCM packets."""

import asyncio
from contextlib import asynccontextmanager
from threading import Event

import numpy as np


def input_devices():
    import sounddevice as sd

    devices = sd.query_devices()
    endpoints = sd.query_hostapis()
    names = {}
    for api in sorted(endpoints, key=lambda item: "WASAPI" not in item["name"]):
        if "WDM-KS" in api["name"]:
            continue
        for index in api["devices"]:
            info = devices[index]
            if info["max_input_channels"]:
                names.setdefault(info["name"], (index, info))
    return names


def amplify(packet, gain):
    if gain <= 1:
        return packet
    pcm = np.frombuffer(packet, dtype="<i2")
    return (pcm * gain).clip(-32768, 32767).astype("<i2").tobytes()


class SpeechDetector:
    def __init__(self):
        from webrtcvad import Vad

        self.vad = Vad(2)
        self.noise = 28.0

    def sample(self, packet):
        pcm = np.frombuffer(packet, dtype="<i2").astype("float32")
        rms = float(np.sqrt(np.mean(pcm * pcm)))
        # WO Mic and other virtual inputs can deliver good speech at a low PCM level.
        conditioned = amplify(packet, min(24, 900 / max(rms, 1)))
        frames = (conditioned[i:i + 640] for i in range(0, len(conditioned), 640))
        votes = sum(self.vad.is_speech(frame, 16000) for frame in frames)
        speech = votes >= 2 and rms >= max(18, self.noise * 1.16)
        loud = rms >= max(68, self.noise * 2.4)
        if not (speech or loud):
            self.noise += .06 * (rms - self.noise)
        return rms, speech or loud


@asynccontextmanager
async def input_packets(device_name=""):
    import sounddevice as sd

    loop = asyncio.get_running_loop()
    packets = asyncio.Queue(maxsize=24)
    ready = loop.create_future()
    closed = Event()

    def enqueue(packet):
        if not closed.is_set():
            if packets.full():
                packets.get_nowait()
            packets.put_nowait(packet)

    def started(source):
        if not ready.done():
            ready.set_result(source)

    def capture():
        announced = False
        try:
            endpoints = sd.query_hostapis()
            wasapi = next((api["default_input_device"] for api in endpoints
                           if "WASAPI" in api["name"] and api["default_input_device"] >= 0), None)
            selection = input_devices().get(device_name) if device_name else None
            if device_name and selection is None:
                raise RuntimeError(f"{device_name} is unavailable. Select another microphone in Settings.")
            candidates = (selection[0],) if selection else (wasapi, sd.default.device[0])
            error = None
            for device in dict.fromkeys(candidates):
                try:
                    info = sd.query_devices(device, "input")
                    rate = round(info["default_samplerate"])
                    block = round(rate * .08)
                    with sd.RawInputStream(device=device, samplerate=rate, channels=1, dtype="int16") as stream:
                        chunk, _ = stream.read(block)
                        loop.call_soon_threadsafe(started, (info["name"], rate))
                        announced = True
                        while not closed.is_set():
                            loop.call_soon_threadsafe(enqueue, bytes(chunk))
                            chunk, _ = stream.read(block)
                    return
                except (sd.PortAudioError, ValueError) as failure:
                    error = failure
                    if announced:
                        raise
            raise RuntimeError(f"Windows could not start the microphone. {error}")
        except sd.PortAudioError as error:
            raise RuntimeError(f"Windows microphone error. {error}") from error
        finally:
            loop.call_soon_threadsafe(started, None)

    worker = asyncio.create_task(asyncio.to_thread(capture))
    try:
        source = await ready
        if source is None:
            await worker
            raise RuntimeError("The Windows input stream stopped.")
        name, rate = source

        async def frames():
            if rate != 16000:
                block = round(rate * .08)
                positions = np.arange(1280) * (rate / 16000)
                source = np.arange(block)
            while True:
                try:
                    packet = await asyncio.wait_for(packets.get(), 2)
                except TimeoutError:
                    if worker.done():
                        raise RuntimeError("The Windows input stream disconnected.")
                    continue
                if rate == 16000:
                    yield packet
                    continue
                data = np.frombuffer(packet, dtype="<i2")
                if rate % 16000 == 0 and len(data) == 1280 * (rate // 16000):
                    resampled = data.reshape(1280, -1).mean(axis=1)
                else:
                    resampled = np.interp(positions, source, data)
                yield resampled.astype("<i2").tobytes()

        yield name, frames()
    finally:
        closed.set()
        await asyncio.gather(worker, return_exceptions=True)
