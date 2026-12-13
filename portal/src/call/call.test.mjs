import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { JSDOM } from 'jsdom'
import { Latency } from './latency.ts'

// What Vite does for main.ts: extensionless imports, `?url` imports and import.meta.env.
registerHooks({
  resolve: (specifier, context, next) => next(specifier === './latency' ? './latency.ts' : specifier, context),
  load(url, context, next) {
    if (url.endsWith('?url')) return { format: 'module', source: `export default ${JSON.stringify(url)}`, shortCircuit: true }
    const r = next(url, context)
    if (!url.includes('/src/call/main.ts')) return r
    return { ...r, source: String(r.source).replace('import.meta.env.VITE_CALL_WS_URL', "'wss://call.test/ws'") }
  },
})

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

test('after end, the player says drained once the queued goodbye has played, and not before', async () => {
  const { p, posted, quantum, send } = await player()
  send(3, 200, 100)
  p.port.onmessage({ data: 'end' })
  quantum()
  assert.deepEqual(posted, [{ playing: true, turn: 3 }]) // 72 samples still queued
  quantum()
  quantum()
  assert.deepEqual(posted.slice(1), [{ playing: false }, { drained: true }])
  quantum()
  assert.equal(posted.length, 3)
})

test('end with nothing queued drains at the next quantum', async () => {
  const { p, posted, quantum } = await player()
  p.port.onmessage({ data: 'end' })
  quantum()
  assert.deepEqual(posted, [{ drained: true }])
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

// ---- the page --------------------------------------------------------------------------------------
const tick = () => new Promise((r) => setImmediate(r))

/** call.html with main.ts loaded, over fake audio, microphone and WebSocket. */
async function page({ hash = '#c=call_1&t=tok_SECRET', mic = async () => undefined } = {}) {
  const dom = new JSDOM(readFileSync(new URL('../../call.html', import.meta.url), 'utf8'), {
    url: `https://medsense.example/call.html${hash}`,
  })
  const f = { dom, sockets: [], nodes: {}, track: { stopped: false, stop() { this.stopped = true } }, timers: [] }
  const doc = dom.window.document
  Object.assign(globalThis, { document: doc, location: dom.window.location, history: dom.window.history })
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      mediaDevices: {
        getUserMedia: async () => {
          await mic()
          return { getTracks: () => [f.track], getAudioTracks: () => [f.track] }
        },
      },
    },
  })
  globalThis.AudioContext = class {
    audioWorklet = { addModule: async () => {} }
    destination = {}
    createMediaStreamSource() {
      return (f.source = { connect() {}, disconnect() { f.source.disconnected = true } })
    }
    close() {}
  }
  globalThis.AudioWorkletNode = class {
    constructor(_, name) {
      this.port = { posted: [], postMessage(m) { this.posted.push(m) } }
      f.nodes[name] = this
    }
    connect() {}
  }
  globalThis.WebSocket = class {
    static OPEN = 1
    readyState = 1
    sent = []
    constructor(url) {
      this.url = url
      f.sockets.push(this)
    }
    send(m) { this.sent.push(m) }
    close() { this.closed = true }
  }
  await import(`./main.ts?${Math.random()}`)
  const $ = (id) => doc.getElementById(id)
  f.status = () => $('status').textContent
  f.answerShown = () => !$('answer').hidden
  f.answer = async () => {
    $('answer').click()
    for (let i = 0; i < 5; i++) await tick()
    return f.sockets.at(-1)
  }
  return f
}

test('the token leaves the address bar and history as soon as the page reads it', async () => {
  const f = await page()
  assert.equal(f.dom.window.location.href, 'https://medsense.example/call.html')
  assert.equal(f.dom.window.history.length, 1)
  const ws = await f.answer()
  ws.onopen()
  assert.deepEqual(JSON.parse(ws.sent[0]), { type: 'join', callId: 'call_1', token: 'tok_SECRET' })
})

test('an incomplete link connects nowhere', async () => {
  const f = await page({ hash: '#c=call_1' })
  assert.equal(await f.answer(), undefined)
  assert.match(f.status(), /incomplete/)
})

test('a booking link (k=b) gets the booking heading; any other or no k keeps the report text', async () => {
  const text = (f) => {
    const d = f.dom.window.document
    return [d.title, d.querySelector('.bar span').textContent, d.querySelector('h1').textContent, d.querySelector('.intro').textContent]
  }
  const booking = await page({ hash: '#c=call_1&t=tok_SECRET&k=b' })
  assert.deepEqual(text(booking), ['Booking call · MedSense', 'Booking call', 'About your booking',
    'An AI assistant from your lab will confirm the day and time of your booking.'])
  assert.equal(booking.dom.window.location.href, 'https://medsense.example/call.html')
  const report = ['Lab report call · MedSense', 'Lab report call', 'Your lab report is ready',
    'An AI assistant from your lab will go through it with you on this call.']
  for (const hash of ['#c=call_1&t=tok_SECRET', '#c=call_1&t=tok_SECRET&k=r', '#c=call_1&t=tok_SECRET&k=B'])
    assert.deepEqual(text(await page({ hash })), report, hash)
})

test('ended stops the microphone at once, lets the goodbye play, then the call is over for good', async () => {
  const f = await page()
  const timer = globalThis.setTimeout
  globalThis.setTimeout = (fn) => f.timers.push(fn)
  try {
    const ws = await f.answer()
    ws.onopen()
    ws.onmessage({ data: JSON.stringify({ type: 'ended', reason: 'agent_ended' }) })
    assert.equal(f.track.stopped, true) // the browser's microphone light goes off now, not after the goodbye
    assert.equal(f.source.disconnected, true)
    assert.deepEqual(f.nodes.player.port.posted, ['end'])
    ws.onclose({ code: 1000 })
    assert.equal(f.status(), 'Connected. The assistant will speak first.') // still playing the goodbye
    f.nodes.player.port.onmessage({ data: { drained: true } })
    assert.equal(f.status(), 'The call has ended. Thank you.')
    assert.equal(f.answerShown(), false)
  } finally {
    globalThis.setTimeout = timer
  }
})

test('a refused or dropped call does not offer Answer again; a server error before the call does', async () => {
  for (const [code, again] of [[4403, false], [4409, false], [4410, false], [1006, false], [1011, true]]) {
    const f = await page()
    const ws = await f.answer()
    ws.onopen()
    ws.onclose({ code })
    assert.equal(f.answerShown(), again, `code ${code}`)
  }
})

test('hanging up ends the call for good once it has joined, but a refused microphone can try again', async () => {
  let f = await page()
  ;(await f.answer()).onopen()
  f.dom.window.document.getElementById('hangup').click()
  assert.equal(f.answerShown(), false)
  f = await page({ mic: async () => { throw Object.assign(new Error('no'), { name: 'NotAllowedError' }) } })
  assert.equal(await f.answer(), undefined)
  assert.equal(f.answerShown(), true)
})

test('each finished caption carries the language its script shows, for screen readers; the speaker stays English', async () => {
  const f = await page()
  const ws = await f.answer()
  ws.onopen()
  for (const text of ['നമസ്കാരം, report ready aanu', 'வணக்கம்', 'नमस्ते', 'Hello'])
    ws.onmessage({ data: JSON.stringify({ type: 'caption', who: 'agent', text, final: true }) })
  ws.onmessage({ data: JSON.stringify({ type: 'caption', who: 'patient', text: ' ശരി ', final: true }) })
  const lines = [...f.dom.window.document.querySelectorAll('#captions p')]
  assert.deepEqual(lines.map((p) => [p.lang, p.querySelector('span')?.lang]), [['', 'ml'], ['', 'ta'], ['', 'hi'], ['', ''], ['', 'ml']])
  assert.equal(lines[0].textContent, 'Assistant: നമസ്കാരം, report ready aanu')
  assert.equal(lines[4].textContent, 'You: ശരി')
})
