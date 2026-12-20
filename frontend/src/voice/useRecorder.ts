import { useEffect, useRef, useState } from 'react'
import { apiClient, getApiError } from '../data/api'

export type Proposal = {
  transcript: string
  text: string
  assignee_id: string | null
  due_date: string | null
  done_criteria: string | null
  manual: boolean
}

type Phase = 'idle' | 'permission' | 'recording' | 'paused' | 'processing' | 'review' | 'failed'
export const limit = 55
const maxSize = 10 * 1024 * 1024
const maxClips = 4

type Session = {
  controller: AbortController
  stream?: MediaStream
  media?: MediaRecorder
  timer?: number
  continuous: boolean
  stopping: boolean
  working: boolean
  failure: string
  clips: Blob[]
  drafts: Proposal[]
}

function release(s: Session) {
  clearInterval(s.timer)
  s.stream?.getTracks().forEach((track) => track.stop())
  s.stream = undefined
}

function dispose(s: Session | null) {
  if (!s) return
  s.controller.abort()
  release(s)
  if (s.media && s.media.state !== 'inactive') s.media.stop()
  s.clips.length = 0
  s.drafts.length = 0
}

export function useRecorder(meetingId: string) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [seconds, setSeconds] = useState(0)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [proposal, setProposal] = useState<Proposal>()
  const [counts, setCounts] = useState({ ready: 0, queued: 0 })
  const session = useRef<Session | null>(null)

  function cancel() {
    dispose(session.current)
    session.current = null
    setProposal(undefined)
    setError('')
    setNotice('')
    setSeconds(0)
    setCounts({ ready: 0, queued: 0 })
    setPhase('idle')
  }

  useEffect(() => {
    window.addEventListener('pagehide', cancel)
    return () => {
      window.removeEventListener('pagehide', cancel)
      dispose(session.current)
    }
  }, [])

  function refresh(s: Session) {
    if (s.controller.signal.aborted) return
    setCounts({ ready: s.drafts.length, queued: s.clips.length })
    if (s.stream || s.media) return
    setProposal(s.drafts[0])
    setError(s.failure)
    if (s.drafts.length) setPhase('review')
    else if (s.failure) setPhase('failed')
    else if (s.clips.length) setPhase('processing')
    else cancel()
  }

  function finish() {
    const s = session.current
    if (!s || s.stopping) return
    s.stopping = true
    setPhase('processing')
    if (s.media && s.media.state !== 'inactive') s.media.stop()
    release(s)
  }

  async function drain(s: Session) {
    if (s.working || s.failure || !s.clips.length) return
    s.working = true
    const { signal } = s.controller
    try {
      while (s.clips.length && !signal.aborted) {
        const blob = s.clips[0]
        const body = new FormData()
        const ext = blob.type.includes('mp4') ? 'mp4' : blob.type.includes('ogg') ? 'ogg' : 'webm'
        body.append('audio', blob, 'meeting.' + ext)
        const { data } = await apiClient.post<Proposal>('/meetings/' + meetingId + '/voice', body, {
          signal, timeout: 180000,
        })
        if (signal.aborted) return
        if (!data?.transcript?.trim() || !data.text?.trim()) throw new Error('Речь не распознана.')
        s.clips.shift()
        s.drafts.push(data)
        refresh(s)
      }
    } catch (reason) {
      if (signal.aborted) return
      s.failure = getApiError(reason)
      if (s.stream) {
        setNotice('Обработка прервалась. Запись остановлена, фрагменты остались в очереди.')
        finish()
      }
    } finally {
      s.working = false
      refresh(s)
    }
  }

  function next() {
    const s = session.current
    if (!s) return
    s.drafts.shift()
    refresh(s)
  }

  function retry(skip = false) {
    const s = session.current
    if (!s || s.working) return
    if (skip) s.clips.shift()
    s.failure = ''
    refresh(s)
    void drain(s)
  }

  async function start(continuous: boolean) {
    if (session.current) return
    const s: Session = {
      controller: new AbortController(), continuous, stopping: false, working: false,
      clips: [], drafts: [], failure: '',
    }
    session.current = s
    const { signal } = s.controller
    setPhase('permission')
    function fail(message: string) {
      if (signal.aborted) return
      s.stopping = true
      release(s)
      const media = s.media
      s.media = undefined
      if (media && media.state !== 'inactive') media.stop()
      setNotice(message)
      if (!s.clips.length && !s.drafts.length) s.failure = message
      refresh(s)
    }
    function begin(stream: MediaStream, mimeType: string) {
      let media: MediaRecorder
      try {
        media = new MediaRecorder(stream, { mimeType })
        s.media = media
        media.start(1000)
      } catch {
        fail('Не удалось начать запись. Проверьте микрофон и настройки браузера.')
        return
      }
      setSeconds(0)
      setPhase('recording')
      const chunks: Blob[] = []
      let size = 0
      let elapsed = 0
      let last = performance.now()
      s.timer = window.setInterval(() => {
        const now = performance.now()
        if (media.state === 'recording') elapsed += now - last
        last = now
        setSeconds(Math.floor(elapsed / 1000))
        if (elapsed >= limit * 1000 && media.state !== 'inactive') {
          clearInterval(s.timer)
          if (s.continuous) media.stop()
          else finish()
        }
      }, 200)
      media.onerror = () => fail('Запись прервалась. Последний фрагмент не удалось получить.')
      media.ondataavailable = ({ data }) => {
        if (signal.aborted || s.media !== media) return
        size += data.size
        if (size > maxSize) return fail('Последний фрагмент больше 10 МБ. Запись остановлена.')
        chunks.push(data)
      }
      media.onstop = () => {
        if (signal.aborted || s.media !== media) return
        clearInterval(s.timer)
        s.media = undefined
        if (size) s.clips.push(new Blob(chunks, { type: mimeType.split(';')[0] }))
        else return fail('Последний фрагмент пуст. Проверьте микрофон.')
        if (s.continuous && !s.stopping && s.clips.length < maxClips) begin(stream, mimeType)
        else {
          if (!s.stopping && s.continuous) setNotice('В очереди четыре фрагмента. Запись остановлена, чтобы обработать их без потерь.')
          s.stopping = true
          release(s)
        }
        refresh(s)
        void drain(s)
      }
    }

    try {
      if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)
        return fail('Для записи нужен HTTPS или localhost и браузер с поддержкой микрофона.')
      const mimeType = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4', 'audio/webm']
        .find((type) => MediaRecorder.isTypeSupported(type))
      if (!mimeType) return fail('Браузер не поддерживает подходящий формат аудио.')
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      s.stream = stream
      if (signal.aborted) return release(s)
      stream.getAudioTracks()[0].onended = () => fail('Микрофон отключён. Последний фрагмент не сохранён.')
      begin(stream, mimeType)
    } catch (reason) {
      fail(reason instanceof DOMException && reason.name === 'NotAllowedError'
        ? 'Доступ к микрофону запрещён. Разрешите его в настройках сайта или введите решение вручную.'
        : 'Не удалось включить микрофон. Проверьте подключение и доступ к устройству.')
    }
  }

  function pause() {
    const media = session.current?.media
    if (!media || media.state === 'inactive') return
    const resume = media.state === 'paused'
    if (resume) media.resume()
    else media.pause()
    media.stream.getTracks().forEach((track) => { track.enabled = resume })
    setPhase(resume ? 'recording' : 'paused')
  }
  return { phase, seconds, error, notice, proposal, start, finish, pause, cancel, retry, next, ...counts }
}
