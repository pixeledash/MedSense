// 16 kHz context: sends 32 ms frames of mono PCM16 to the page.
const FRAME = 512

class Mic extends AudioWorkletProcessor {
  frame = new Int16Array(FRAME)
  n = 0

  process([[input]]) {
    if (!input) return true
    for (const s of input) {
      this.frame[this.n++] = Math.max(-1, Math.min(1, s)) * 32767
      if (this.n === FRAME) {
        this.port.postMessage(this.frame.buffer, [this.frame.buffer])
        this.frame = new Int16Array(FRAME)
        this.n = 0
      }
    }
    return true
  }
}

registerProcessor('mic', Mic)
