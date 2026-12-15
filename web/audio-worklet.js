class HelldiveMic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Int16Array(1280);
    this.index = 0;
    this.clock = 0;
    this.sum = 0;
    this.count = 0;
    this.power = 0;
  }

  process(inputs) {
    const channel = inputs[0][0];
    if (!channel) return true;
    for (const sample of channel) {
      this.sum += sample;
      this.count++;
      this.clock += 16000;
      if (this.clock < sampleRate) continue;
      this.clock -= sampleRate;
      const value = this.sum / this.count;
      this.power += value * value;
      this.samples[this.index++] = Math.trunc(Math.max(-1, Math.min(1, value)) * 32767);
      this.sum = 0;
      this.count = 0;
      if (this.index === this.samples.length) {
        this.port.postMessage({ pcm: this.samples.buffer, rms: Math.sqrt(this.power / this.index) }, [this.samples.buffer]);
        this.samples = new Int16Array(1280);
        this.power = 0;
        this.index = 0;
      }
    }
    return true;
  }
}
registerProcessor("helldive-mic", HelldiveMic);
