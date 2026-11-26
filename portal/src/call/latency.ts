// Finds speech by microphone energy, so each reply is timed from the last loud moment of the patient's speech.
const MIN_FRAMES = 3 // about 100 ms, so a click is not speech
const GAP_MS = 500 // a shorter pause is still the same stretch of speech
const RESTART_MS = 300 // audio this soon after a natural silence is the same playback (an underrun)

type Kind = 'greeting' | 'reply' | 'barge_in'

export class Latency {
  private noise = 0.002
  private loudFrames = 0
  private loudStart = 0
  private speechStart = -Infinity
  private lastLoud = -Infinity
  private awaitingReply = false
  private greeted = false
  private isPlaying = false
  private turn = -1 // turn of the current playback
  private playingSince = 0 // start of the current playback, kept across underruns
  private audibleSince = 0 // start of the current stretch of sound
  private silentAt = -Infinity
  private naturalSilence = false
  private clearing = false
  private joinedAt: number
  private send: (kind: Kind, ms: number) => void

  constructor(joinedAt: number, send: (kind: Kind, ms: number) => void) {
    this.joinedAt = joinedAt
    this.send = send
  }

  mic(frame: Int16Array, now: number) {
    let sum = 0
    for (const s of frame) sum += (s / 32768) ** 2
    const rms = Math.sqrt(sum / frame.length)
    // The noise floor falls at once and rises slowly, so it follows the room and not the speech.
    this.noise = Math.max(0.002, Math.min(rms, this.noise * 1.002))
    if (rms < this.noise * 4) {
      this.loudFrames = 0
      return
    }
    if (this.loudFrames++ === 0) this.loudStart = now - frame.length / 16 // the frame began this many ms ago
    if (this.loudFrames < MIN_FRAMES) return
    if (this.loudStart - this.lastLoud > GAP_MS) this.speechStart = this.loudStart
    this.lastLoud = now
    this.awaitingReply = true
  }

  /** The player started a chunk of `turn` after silence, or a chunk of a new turn. */
  playing(now: number, turn: number) {
    const same = this.greeted && (turn === this.turn || (this.naturalSilence && now - this.silentAt < RESTART_MS))
    this.isPlaying = true
    this.turn = turn
    this.audibleSince = now
    if (same) return
    this.playingSince = now
    if (!this.greeted) this.send('greeting', now - this.joinedAt)
    // A start while the caller is still speaking answers part of the speech, so it has no honest reply time.
    else if (this.awaitingReply && now - this.lastLoud >= GAP_MS) this.send('reply', now - this.lastLoud)
    this.greeted = true
    this.awaitingReply = false
  }

  silent(now: number) {
    this.isPlaying = false
    this.silentAt = now
    this.naturalSilence = !this.clearing
    if (this.clearing) this.bargeIn(now)
    // Speech that ended while the agent was audibly speaking has no honest reply time.
    else if (this.lastLoud > this.audibleSince) this.awaitingReply = false
    this.clearing = false
  }

  /** The server says the caller interrupted. */
  clear(now: number) {
    if (this.isPlaying) this.clearing = true // timed when the player reports silence
    // It ran dry while the caller spoke: time it to now, the later and less flattering moment.
    else if (this.speechStart < this.silentAt) this.bargeIn(now)
  }

  private bargeIn(now: number) {
    if (now - this.lastLoud >= 1000) return
    this.send('barge_in', now - Math.max(this.speechStart, this.playingSince))
    this.awaitingReply = true
  }
}
