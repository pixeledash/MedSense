// 24 kHz context: plays queued PCM16 chunks, each tagged with its turn. 'clear' drops the queue at once.
// Posts {playing: true, turn} when output starts after silence or moves to a new turn, and {playing: false} when it stops.
// 'end' (the call is over): posts {drained: true} once everything queued before it has played.
class Player extends AudioWorkletProcessor {
  queue = []
  at = 0
  playing = false
  turn = -1
  ending = false

  constructor() {
    super()
    this.port.onmessage = ({ data }) => {
      if (data === 'end') return (this.ending = true)
      if (data !== 'clear') return this.queue.push({ pcm: new Int16Array(data.pcm), turn: data.turn })
      this.queue = []
      this.at = 0
      this.stop() // now, not at the next quantum, so audio queued right behind the clear reads as a new start
    }
  }

  stop() {
    if (this.playing) {
      this.playing = false
      this.port.postMessage({ playing: false })
    }
  }

  process(_, [[out]]) {
    let i = 0
    while (i < out.length && this.queue.length) {
      const { pcm, turn } = this.queue[0]
      if (!this.playing || turn !== this.turn) {
        this.playing = true
        this.turn = turn
        this.port.postMessage({ playing: true, turn })
      }
      out[i++] = pcm[this.at++] / 32768
      if (this.at >= pcm.length) {
        this.queue.shift()
        this.at = 0
      }
    }
    if (i === 0) {
      this.stop()
      if (this.ending) {
        this.ending = false
        this.port.postMessage({ drained: true })
      }
    }
    return true
  }
}

registerProcessor('player', Player)
