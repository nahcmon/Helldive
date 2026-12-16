"""Windows microphone capture with bounded, local 80 ms PCM packets."""

import asyncio
from contextlib import asynccontextmanager
from threading import Event


@asynccontextmanager
async def input_packets():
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

    def started(rate):
        if not ready.done():
            ready.set_result(rate)

    def capture():
        announced = False
        try:
            endpoints = sd.query_hostapis()
            wasapi = next((api["default_input_device"] for api in endpoints
                           if "WASAPI" in api["name"] and api["default_input_device"] >= 0), None)
            for device in dict.fromkeys((wasapi, sd.default.device[0])):
                try:
                    rate = round(sd.query_devices(device, "input")["default_samplerate"])
                    block = round(rate * .08)
                    with sd.RawInputStream(device=device, samplerate=rate, channels=1, dtype="int16") as stream:
                        chunk, _ = stream.read(block)
                        loop.call_soon_threadsafe(started, rate)
                        announced = True
                        while not closed.is_set():
                            loop.call_soon_threadsafe(enqueue, bytes(chunk))
                            chunk, _ = stream.read(block)
                    return
                except (sd.PortAudioError, ValueError):
                    if announced:
                        raise
            raise RuntimeError("The default Windows input device could not start.")
        finally:
            loop.call_soon_threadsafe(started, None)

    worker = asyncio.create_task(asyncio.to_thread(capture))
    try:
        rate = await ready
        if rate is None:
            await worker
            raise RuntimeError("The Windows input stream stopped.")

        async def frames():
            if rate != 16000:
                import numpy as np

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

        yield frames()
    finally:
        closed.set()
        await asyncio.gather(worker, return_exceptions=True)
