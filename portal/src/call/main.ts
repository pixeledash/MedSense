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
  agent_ended: 'The call has ended.',
  error: 'Something went wrong on our side. Press Answer to try again.',
}

let stop = () => {}

async function start() {
  // Contexts are made inside the click, so the browser allows sound.
  const micCtx = new AudioContext({ sampleRate: 16000 })
  const playCtx = new AudioContext({ sampleRate: 24000 })
  let stream: MediaStream | undefined
  let source: MediaStreamAudioSourceNode
  let ws: WebSocket | undefined
  let finished = false

  function finish(message: string) {
    if (finished) return
    finished = true
    stream?.getTracks().forEach((t) => t.stop())
    void micCtx.close()
    void playCtx.close()
    ws?.close()
    live.textContent = ''
    status.textContent = message
    hangup.hidden = true
    answer.hidden = false
    answer.focus()
  }

  stop = () => finish('You hung up. Press Answer to call again.')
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
    stream.getAudioTracks()[0].onended = () => finish('The microphone was disconnected. Press Answer to call again.')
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
    socket.send(JSON.stringify({ type: 'join', key: location.hash.slice(1) }))
    const latency = new Latency(performance.now(), (kind, ms) => socket.send(JSON.stringify({ type: 'latency', kind, ms })))
    let turn = 0 // turn_complete events so far; tags each audio chunk

    mic.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
      latency.mic(new Int16Array(data), performance.now())
      if (socket.readyState === WebSocket.OPEN) socket.send(data)
    }
    source.connect(mic) // only now, so no stale audio is sent
    status.textContent = 'Connected. The assistant will speak first.'

    player.port.onmessage = ({ data }: MessageEvent<{ playing: boolean; turn: number }>) => {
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
      else if (e.type === 'ended') finish(ENDED[e.reason] ?? 'The call has ended.')
    }
  }

  socket.onclose = ({ code }) =>
    finish(
      code === 4403
        ? 'This link was not accepted. Check that you opened the full link, including the part after #.'
        : 'The connection dropped. Press Answer to call again.',
    )
}

function caption({ who, text, final }: { who: 'agent' | 'patient'; text: string; final: boolean }) {
  if (!final) {
    live.textContent += text
    return
  }
  if (who === 'agent') live.textContent = ''
  const line = document.createElement('p')
  line.textContent = `${who === 'agent' ? 'Assistant' : 'You'}: ${text.trim()}`
  captions.append(line)
}

answer.onclick = () => void start()
hangup.onclick = () => stop()
