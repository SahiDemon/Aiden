// Microphone capture for Aiden Live: mono float samples -> 16 kHz PCM16 frames (~40 ms).
class LiveCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.ratio = sampleRate / 16000
    this.acc = 0
    this.sum = 0
    this.count = 0
    this.out = new Int16Array(640)
    this.filled = 0
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0]
    if (!channel) return true
    // Box-filter decimation to 16 kHz (handles fractional ratios such as 44.1 kHz).
    for (let i = 0; i < channel.length; i++) {
      this.sum += channel[i]
      this.count += 1
      this.acc += 1
      if (this.acc >= this.ratio) {
        this.acc -= this.ratio
        const value = Math.max(-1, Math.min(1, this.sum / this.count))
        this.out[this.filled++] = value < 0 ? value * 0x8000 : value * 0x7fff
        this.sum = 0
        this.count = 0
        if (this.filled === this.out.length) {
          this.port.postMessage(this.out.buffer.slice(0))
          this.filled = 0
        }
      }
    }
    return true
  }
}

registerProcessor('live-capture', LiveCaptureProcessor)
