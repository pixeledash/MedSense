import { Latency } from './latency'
import micUrl from './mic-worklet.js?url'
import playerUrl from './player-worklet.js?url'

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T
const status = $('status')
const answer = $<HTMLButtonElement>('answer')
const hangup = $<HTMLButtonElement>('hangup')
const captions = $('captions')
const live = $('live')

const ENDED: Record<string, string> = {
  time_limit: 'The call reached its 8 minute limit and ended.',
  agent_ended: 'The call has ended. Thank you.',
  error: 'Something went wrong on our side, and the call has ended.',
}
// Close codes from the server when it refuses the link.
const REFUSED: Record<number, string> = {
  4403: 'This link was not accepted. Open the full link from your message, including the part after #.',
  4409: 'This link has already been used, or the call is not open right now. Please contact your lab.',
  4410: 'This link has expired. Please contact your lab.',
  1011: 'Something went wrong on our side. Press Answer to try again.',
}
// The one-time link: call.html#c=<call id>&t=<token>. A fragment is never sent to a server.
const link = new URLSearchParams(location.hash.slice(1))
const callId = link.get('c')
const token = link.get('t')
history.replaceState(null, '', location.pathname + location.search) // the token stays in memory only
if (link.get('k') === 'b') {
  // A booking update call (k=b). Fixed text only: the link carries no patient data. Any other k is a report call.
  document.title = 'Booking call · MedSense'
  document.querySelector('.bar span')!.textContent = 'Booking call'
  document.querySelector('h1')!.textContent = 'About your booking'
  document.querySelector('.intro')!.textContent = 'An AI assistant from your lab will confirm the day and time of your booking.'
}

let stop = () => {}

async function start() {
  if (!callId || !token) {
    status.textContent = 'This link is incomplete. Open the full link from your message, including the part after #.'
    return
  }
  // Contexts are made inside the click, so the browser allows sound.
  const micCtx = new AudioContext({ sampleRate: 16000 })
  const playCtx = new AudioContext({ sampleRate: 24000 })
  let stream: MediaStream | undefined
  let source: MediaStreamAudioSourceNode
  let ws: WebSocket | undefined
  let finished = false
  let ending = '' // set when the server ends the call: the goodbye already received still plays
  let joined = false // once the join is sent, the link is spent: Answer is not offered again

  const stopMic = () => stream?.getTracks().forEach((t) => t.stop())

  function finish(message: string, again = !joined) {
    if (finished) return
    finished = true
    stopMic()
    void micCtx.close()
    void playCtx.close()
    ws?.close()
    live.textContent = ''
    status.textContent = message
    hangup.hidden = true
    answer.hidden = !again
    ;(again ? answer : status).focus()
  }

  stop = () => finish('You hung up, and the call has ended.')
  answer.hidden = true
  hangup.hidden = false
  hangup.focus()
  captions.replaceChildren()
  status.textContent = 'Waiting for your microphone. Allow it if your browser asks.'

  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    })
    if (finished) return stream.getTracks().forEach((t) => t.stop()) // hung up while the prompt was open
    stream.getAudioTracks()[0].onended = () =>
      finish(`The microphone was disconnected${joined ? ', and the call has ended.' : '. Press Answer to call again.'}`)
    // shortcut: a 16 kHz context fed by a microphone needs Chrome, Edge or Safari; resample in the worklet if another
    // browser must work.
    source = micCtx.createMediaStreamSource(stream)
    await Promise.all([micCtx.audioWorklet.addModule(micUrl), playCtx.audioWorklet.addModule(playerUrl)])
  } catch (e) {
    const name = e instanceof Error ? e.name : ''
    return finish(
      name === 'NotAllowedError'
        ? "The microphone was refused. Allow it in your browser's site settings, then press Answer."
        : name === 'NotFoundError'
          ? 'No microphone was found. Connect one, then press Answer.'
          : 'The microphone could not be started. Use Chrome, Edge or Safari, then press Answer.',
    )
  }
  if (finished) return

  const player = new AudioWorkletNode(playCtx, 'player', { numberOfInputs: 0, outputChannelCount: [1] })
  player.connect(playCtx.destination)
  const mic = new AudioWorkletNode(micCtx, 'mic', { numberOfOutputs: 0 })

  const url = import.meta.env.VITE_CALL_WS_URL
  if (!url) return finish('VITE_CALL_WS_URL is not set in portal/.env.local.')
  status.textContent = 'Connecting'
  const socket = (ws = new WebSocket(url))
  socket.binaryType = 'arraybuffer'

  socket.onopen = () => {
    socket.send(JSON.stringify({ type: 'join', callId, token }))
    joined = true
    const latency = new Latency(performance.now(), (kind, ms) => socket.send(JSON.stringify({ type: 'latency', kind, ms })))
    let turn = 0 // turn_complete events so far; tags each audio chunk

    mic.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
      latency.mic(new Int16Array(data), performance.now())
      if (socket.readyState === WebSocket.OPEN) socket.send(data)
    }
    source.connect(mic) // only now, so no stale audio is sent
    status.textContent = 'Connected. The assistant will speak first.'

    player.port.onmessage = ({ data }: MessageEvent<{ playing?: boolean; turn: number; drained?: boolean }>) => {
      if (data.drained) return finish(ending)
      const now = performance.now()
      if (!data.playing) return latency.silent(now)
      if (status.textContent !== 'In call') status.textContent = 'In call'
      latency.playing(now, data.turn)
    }

    socket.onmessage = ({ data }: MessageEvent<ArrayBuffer | string>) => {
      if (typeof data !== 'string') return player.port.postMessage({ pcm: data, turn }, [data])
      const e = JSON.parse(data)
      if (e.type === 'clear') {
        latency.clear(performance.now())
        player.port.postMessage('clear')
      } else if (e.type === 'turn_complete') turn++
      else if (e.type === 'caption') caption(e)
      else if (e.type === 'ended') {
        ending = ENDED[e.reason] ?? 'The call has ended.'
        stopMic() // the call is over: the microphone goes off now, not after the goodbye
        source.disconnect()
        player.port.postMessage('end') // finish once the player has played what it holds
        setTimeout(() => finish(ending), 30_000) // in case it never says so
      }
    }
  }

  socket.onclose = ({ code }) => {
    // 1011: the server failed before the call started, so the link still works.
    if (!ending) finish(REFUSED[code] ?? 'The connection dropped, and the call has ended.', code === 1011)
  }
}

// The page is lang="en": a screen reader reads Malayalam, Tamil or Hindi words with the right voice only if tagged.
const SCRIPTS: [RegExp, string][] = [[/[\u0D00-\u0D7F]/, 'ml'], [/[\u0B80-\u0BFF]/, 'ta'], [/[\u0900-\u097F]/, 'hi']]

function caption({ who, text, final }: { who: 'agent' | 'patient'; text: string; final: boolean }) {
  if (!final) {
    live.textContent += text
    return
  }
  if (who === 'agent') live.textContent = ''
  const line = document.createElement('p')
  line.className = who
  const said = document.createElement('span')  // only the words get the tag: "Assistant:" stays in the page's English
  said.textContent = text.trim()
  const lang = SCRIPTS.find(([script]) => script.test(text))?.[1]
  if (lang) said.lang = lang
  line.append(`${who === 'agent' ? 'Assistant' : 'You'}: `, said)
  captions.append(line)
}

answer.onclick = () => void start()
hangup.onclick = () => stop()
