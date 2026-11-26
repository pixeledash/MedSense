import assert from 'node:assert/strict'
import test from 'node:test'
import { Latency } from './latency.ts'

const loud = new Int16Array(512).fill(6000)
const quiet = new Int16Array(512).fill(20)

/** A call where the clock moves only with microphone frames (32 ms each). Samples are rounded to whole ms. */
function call() {
  const sent = []
  const l = new Latency(0, (kind, ms) => sent.push([kind, Math.round(ms)]))
  let t = 0
  const mic = (frame, n) => {
    for (let i = 0; i < n; i++) l.mic(frame, (t += 32))
  }
  return { l, sent, mic, now: () => t }
}

// Every scenario: greeting starts at 500 ms (turn 0), 30 quiet frames, so the caller's first loud frame covers 960-992.

test('greeting is timed from join, replies from the last loud frame', () => {
  const { l, sent, mic, now } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  l.silent(now())
  mic(loud, 20)
  mic(quiet, 10) // a short pause inside the sentence
  mic(loud, 20)
  const end = now()
  mic(quiet, 40)
  l.playing(end + 1280, 1)
  l.silent(end + 1300) // underrun
  l.playing(end + 1700, 1) // same turn: not a second reply
  assert.deepEqual(sent, [['greeting', 500], ['reply', 1280]])
})

test('a click is not speech', () => {
  const { l, sent, mic, now } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  l.silent(now())
  mic(loud, 2)
  mic(quiet, 30)
  l.playing(now(), 1)
  assert.deepEqual(sent, [['greeting', 500]])
})

test('barge-in is timed from the start of the first loud frame, then the reply from the end of speech', () => {
  const { l, sent, mic, now } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  mic(loud, 15) // 960 to 1440
  l.clear(now())
  l.silent(now() + 5)
  mic(quiet, 30)
  l.playing(now(), 1)
  assert.deepEqual(sent, [['greeting', 500], ['barge_in', 485], ['reply', 960]])
})

test('old audio after a clear is the same playback, whether 40 ms or 600 ms later', () => {
  for (const late of [40, 600]) {
    const { l, sent, mic, now } = call()
    l.playing(500, 0)
    mic(quiet, 30)
    mic(loud, 15)
    l.clear(now())
    l.silent(now() + 5)
    l.playing(now() + late, 0) // still turn 0: the server sent it before turn_complete
    l.silent(now() + late + 40)
    mic(quiet, 40)
    l.playing(now(), 1)
    assert.deepEqual(sent, [['greeting', 500], ['barge_in', 485], ['reply', 1280]], `late ${late}`)
  }
})

test('an underrun while the caller speaks is neither a reply nor a new start for barge-in', () => {
  const { l, sent, mic } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  mic(loud, 10) // speech from 960
  l.silent(1275)
  l.playing(1281, 0)
  mic(loud, 5)
  l.clear(1440)
  l.silent(1440)
  assert.deepEqual(sent, [['greeting', 500], ['barge_in', 480]])
})

test('a short "haan" during playback, then an underrun, is not a reply', () => {
  const { l, sent, mic } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  mic(loud, 6)
  mic(quiet, 6)
  l.silent(1340)
  l.playing(1344, 0)
  l.silent(2000) // the turn ends
  l.playing(3000, 1) // the agent speaks again unprompted
  assert.deepEqual(sent, [['greeting', 500]])
})

test('a clear after the player ran dry is timed to the clear, and leaves nothing pending', () => {
  const { l, sent, mic, now } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  mic(loud, 5) // 960 to 1120
  l.silent(1130) // ran dry just after the caller stopped
  mic(quiet, 5)
  l.clear(1300)
  mic(quiet, 35)
  l.playing(now(), 1)
  l.silent(now() + 100) // natural end: no second barge-in
  assert.deepEqual(sent, [['greeting', 500], ['barge_in', 340], ['reply', 1280]])
})

test('a clear after the player ran dry before the caller spoke is no barge-in', () => {
  const { l, sent, mic } = call()
  l.playing(500, 0)
  mic(quiet, 20)
  l.silent(800)
  mic(quiet, 10)
  mic(loud, 5)
  l.clear(1200)
  assert.deepEqual(sent, [['greeting', 500]])
})

test('a new turn soon after a natural silence is the same playback for barge-in', () => {
  const { l, sent, mic } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  mic(loud, 10) // speech from 960
  l.silent(1280)
  l.playing(1380, 1) // the next turn 100 ms later
  mic(loud, 5)
  l.clear(1440)
  l.silent(1440)
  assert.deepEqual(sent, [['greeting', 500], ['barge_in', 480]])
})

test('playback that starts while the caller is still speaking is no reply; barge-in counts from it', () => {
  const { l, sent, mic, now } = call()
  l.playing(500, 0)
  mic(quiet, 30)
  l.silent(now()) // 960
  mic(loud, 10) // speech from 960
  l.playing(now(), 1) // 1280, 320 ms after the silence
  mic(loud, 10)
  l.clear(now())
  l.silent(now())
  assert.deepEqual(sent, [['greeting', 500], ['barge_in', 320]])
})

async function player() {
  const posted = []
  let Player
  globalThis.AudioWorkletProcessor = class {
    port = { postMessage: (m) => posted.push(m) }
  }
  globalThis.registerProcessor = (_, c) => (Player = c)
  await import(`./player-worklet.js?${Math.random()}`)
  const p = new Player()
  const quantum = () => {
    const out = new Float32Array(128)
    p.process([], [[out]])
    return out
  }
  const send = (turn, n, value) => p.port.onmessage({ data: { pcm: new Int16Array(n).fill(value).buffer, turn } })
  return { p, posted, quantum, send }
}

test('the player plays in order and drops its queue at once on clear', async () => {
  const { p, posted, quantum, send } = await player()
  send(0, 100, 16384)
  send(0, 300, -16384)
  const first = quantum()
  assert.deepEqual([first[0], first[99], first[100]], [0.5, 0.5, -0.5])
  p.port.onmessage({ data: 'clear' })
  assert.deepEqual(posted, [{ playing: true, turn: 0 }, { playing: false }]) // silent at once, before the next quantum
  assert.ok(quantum().every((s) => s === 0))
  send(1, 128, 8192)
  assert.ok(quantum().every((s) => s === 0.25))
  quantum()
  assert.deepEqual(posted.slice(2), [{ playing: true, turn: 1 }, { playing: false }])
})

test('the player reports a new turn that follows without a gap', async () => {
  const { posted, quantum, send } = await player()
  send(0, 64, 100)
  send(1, 64, 100)
  quantum()
  assert.deepEqual(posted, [{ playing: true, turn: 0 }, { playing: true, turn: 1 }])
})

test('the microphone sends 32 ms frames of PCM16 and clips', async () => {
  let Mic
  const posted = []
  globalThis.AudioWorkletProcessor = class {
    port = { postMessage: (m) => posted.push(new Int16Array(m.slice(0))) }
  }
  globalThis.registerProcessor = (_, c) => (Mic = c)
  await import('./mic-worklet.js')
  const m = new Mic()
  for (let i = 0; i < 4; i++) m.process([[new Float32Array(128).fill(i < 2 ? 2 : -0.5)]])
  m.process([[]])
  assert.equal(posted.length, 1)
  assert.equal(posted[0].length, 512)
  assert.deepEqual([posted[0][0], posted[0][511]], [32767, -16383])
})
