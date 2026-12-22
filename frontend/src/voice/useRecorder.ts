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
type Decision = Omit<Proposal, 'transcript'>
type Window = { before: string; text: string; after: string }

type Phase = 'idle' | 'permission' | 'recording' | 'paused' | 'processing' | 'review' | 'failed'

// Запись идёт, пока её не остановят. Под капотом она режется на фрагменты по 15 секунд
// с нахлёстом, чтобы на стыках не терялись слова: каждый фрагмент распознаётся сразу,
// и карточка поручения появляется через несколько секунд после сказанной фразы.
const segmentMs = 15_000
const overlapMs = 1_500
const maxSize = 10 * 1024 * 1024
// Каждая законченная фраза сразу уходит на разбор (до ~900 знаков за раз) вместе с двумя
// предыдущими предложениями и ещё не законченной фразой: так модель видит контекст.
const windowChars = 900
const contextSentences = 2

type Session = {
  controller: AbortController
  stream?: MediaStream
  media?: MediaRecorder
  closing: Set<MediaRecorder>
  mimeType: string
  rotation?: number
  stopping: boolean
  failure: string
  clips: Blob[]
  transcribing: boolean
  transcript: string
  consumed: number
  windows: Window[]
  extracting: boolean
  drafts: Proposal[]
  seen: Set<string>
  found: boolean
}

const flat = (text: string) => text.toLowerCase().replace(/ё/g, 'е').replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter(Boolean)

/** Склеивает расшифровки соседних фрагментов, убирая слова, повторённые из-за нахлёста. */
export function joinTranscripts(left: string, right: string): string {
  const a = left.trim()
  const b = right.trim()
  if (!a) return b
  if (!b) return a
  const tail = flat(a).slice(-12)
  const words = b.split(/\s+/)
  const head = words.map((w) => flat(w).join(' '))
  for (let size = Math.min(tail.length, head.length, 12); size > 0; size--) {
    if (tail.slice(-size).join(' ') !== head.slice(0, size).join(' ')) continue
    // точка могла попасть только в повтор: «…к среде» + «к среде. Анна…»
    const mark = /[.!?…]+$/.exec(words[size - 1])?.[0] ?? ''
    const joined = /[.!?…]$/.test(a) ? a : a + mark
    return (joined + ' ' + words.slice(size).join(' ')).trim()
  }
  return a + ' ' + b
}

/** Предложения расшифровки; слишком длинные куски без точек режутся по словам. */
export function sentences(text: string): string[] {
  const out: string[] = []
  for (const piece of text.trim().split(/(?<=[.!?…])\s+/)) {
    let rest = piece.trim()
    while (rest.length > 2 * windowChars / 3) {
      const cut = rest.lastIndexOf(' ', windowChars / 2)
      if (cut <= 0) break
      out.push(rest.slice(0, cut))
      rest = rest.slice(cut + 1)
    }
    if (rest) out.push(rest)
  }
  return out
}

/** Новые окна для разбора: все законченные фразы, которые ещё не разбирали.
 * Пока запись идёт, последнее предложение может дописаться в следующем фрагменте: его не трогаем,
 * но показываем модели как продолжение. */
export function nextWindows(text: string, consumed: number, final: boolean): { windows: Window[]; consumed: number } {
  const all = sentences(text)
  const ready = final ? all.length : Math.max(all.length - 1, 0)
  const windows: Window[] = []
  let start = consumed
  while (start < ready) {
    let end = start
    let size = 0
    while (end < ready && size < windowChars) size += all[end++].length + 1
    windows.push({
      before: all.slice(Math.max(start - contextSentences, 0), start).join(' '),
      text: all.slice(start, end).join(' '),
      after: all.slice(end, end + contextSentences).join(' '),
    })
    start = end
  }
  return { windows, consumed: start }
}

function release(s: Session) {
  clearInterval(s.rotation)
  s.stream?.getTracks().forEach((track) => track.stop())
  s.stream = undefined
}

function dispose(s: Session | null) {
  if (!s) return
  s.controller.abort()
  release(s)
  for (const media of [s.media, ...s.closing]) if (media && media.state !== 'inactive') media.stop()
  s.clips.length = 0
  s.windows.length = 0
  s.drafts.length = 0
}

export function useRecorder(meetingId: string) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [drafts, setDrafts] = useState<Proposal[]>([])
  const [queued, setQueued] = useState(0)
  const session = useRef<Session | null>(null)

  function cancel() {
    dispose(session.current)
    session.current = null
    setDrafts([])
    setError('')
    setNotice('')
    setQueued(0)
    setPhase('idle')
  }

  useEffect(() => {
    window.addEventListener('pagehide', cancel)
    return () => {
      window.removeEventListener('pagehide', cancel)
      dispose(session.current)
    }
  }, [])

  const recording = (s: Session) => Boolean(s.media || s.closing.size)
  const busy = (s: Session) => s.transcribing || s.extracting || s.clips.length > 0 || s.windows.length > 0

  function refresh(s: Session) {
    if (s.controller.signal.aborted) return
    // карточки видны сразу, ещё во время записи
    setDrafts([...s.drafts])
    setQueued(s.clips.length + s.windows.length + (s.transcribing || s.extracting ? 1 : 0))
    if (!s.stopping || recording(s)) return
    if (busy(s) && !s.failure) return setPhase('processing')
    setError(s.failure)
    if (s.drafts.length) setPhase('review')
    else if (s.failure) setPhase('failed')
    else if (!s.found) {
      s.failure = 'Поручений в записи не найдено. Запишите ещё раз или введите решение вручную.'
      setError(s.failure)
      setPhase('failed')
    } else cancel()  // все карточки разобраны
  }

  function plan(s: Session, final: boolean) {
    const next = nextWindows(s.transcript, s.consumed, final)
    s.consumed = next.consumed
    s.windows.push(...next.windows)
  }

  async function extract(s: Session) {
    if (s.extracting || !s.windows.length) return
    s.extracting = true
    const { signal } = s.controller
    try {
      while (s.windows.length && !signal.aborted) {
        const { data } = await apiClient.post<{ decisions: Decision[] }>(
          '/meetings/' + meetingId + '/voice/decisions', s.windows[0], { signal, timeout: 300000 },
        )
        if (signal.aborted) return
        const piece = s.windows.shift()!
        s.failure = ''
        for (const decision of data.decisions ?? []) {
          const key = decision.text.trim().toLowerCase()
          if (!key || s.seen.has(key)) continue
          s.seen.add(key)
          s.found = true
          s.drafts.push({ ...decision, transcript: piece.text })
        }
        refresh(s)
      }
    } catch (reason) {
      if (signal.aborted) return
      // Окно останется в очереди и уйдёт снова со следующим фрагментом или по кнопке «Повторить».
      s.failure = getApiError(reason)
      setNotice('Разбор прервался, текст ждёт в очереди.')
    } finally {
      s.extracting = false
      refresh(s)
    }
  }

  async function drain(s: Session) {
    if (s.transcribing) return
    s.transcribing = true
    const { signal } = s.controller
    try {
      while (s.clips.length && !signal.aborted) {
        const blob = s.clips[0]
        const body = new FormData()
        const ext = blob.type.includes('mp4') ? 'mp4' : blob.type.includes('ogg') ? 'ogg' : 'webm'
        body.append('audio', blob, 'meeting.' + ext)
        const { data } = await apiClient.post<{ transcript: string }>(
          '/meetings/' + meetingId + '/voice/transcript', body, { signal, timeout: 300000 },
        )
        if (signal.aborted) return
        s.clips.shift()
        s.failure = ''
        setNotice('')
        s.transcript = joinTranscripts(s.transcript, data?.transcript ?? '')
        plan(s, false)
        void extract(s)
        refresh(s)
      }
      if (s.stopping && !recording(s) && !s.clips.length) {
        plan(s, true)
        void extract(s)
      }
    } catch (reason) {
      if (signal.aborted) return
      // Фрагмент остаётся в очереди: запись продолжается, следующая попытка - со следующим фрагментом.
      s.failure = getApiError(reason)
      setNotice('Распознавание прервалось, фрагменты ждут в очереди. Запись продолжается.')
    } finally {
      s.transcribing = false
      refresh(s)
    }
  }

  function retry(skip = false) {
    const s = session.current
    if (!s || s.transcribing || s.extracting) return
    if (skip) {
      if (s.clips.length) s.clips.shift()
      else s.windows.shift()
    }
    s.failure = ''
    setNotice('')
    setError('')
    setPhase('processing')
    void drain(s).then(() => {
      if (!s.clips.length) {
        plan(s, true)
        void extract(s)
      }
    })
  }

  /** Карточка принята или отклонена: убираем её, запись и разбор идут дальше. */
  function dismiss(proposal: Proposal) {
    const s = session.current
    if (!s) return
    s.drafts = s.drafts.filter((draft) => draft !== proposal)
    refresh(s)
  }

  function finish() {
    const s = session.current
    if (!s || s.stopping) return
    s.stopping = true
    clearInterval(s.rotation)
    setPhase('processing')
    const media = s.media
    s.media = undefined
    if (media && media.state !== 'inactive') {
      s.closing.add(media)
      media.stop()
    }
    if (!recording(s)) release(s)
    refresh(s)
  }

  function record(s: Session): MediaRecorder | null {
    const { signal } = s.controller
    let media: MediaRecorder
    try {
      media = new MediaRecorder(s.stream!, { mimeType: s.mimeType })
      media.start(1000)
    } catch {
      return null
    }
    const chunks: Blob[] = []
    let size = 0
    media.ondataavailable = ({ data }) => {
      if (signal.aborted || !data.size) return
      size += data.size
      if (size <= maxSize) chunks.push(data)
    }
    media.onerror = () => {
      if (!signal.aborted) setNotice('Запись фрагмента прервалась. Остальная запись продолжается.')
    }
    media.onstop = () => {
      if (signal.aborted) return
      s.closing.delete(media)
      if (s.media === media) s.media = undefined
      if (size) s.clips.push(new Blob(chunks, { type: s.mimeType.split(';')[0] }))
      if (s.stopping && !recording(s)) release(s)
      void drain(s)
      refresh(s)
    }
    return media
  }

  function rotate() {
    const s = session.current
    const old = s?.media
    if (!s || s.stopping || !old || old.state !== 'recording') return
    const fresh = record(s)
    if (!fresh) return
    s.media = fresh
    s.closing.add(old)
    window.setTimeout(() => { if (old.state !== 'inactive') old.stop() }, overlapMs)
  }

  async function start() {
    if (session.current) return
    const s: Session = {
      controller: new AbortController(), closing: new Set(), mimeType: '', stopping: false, failure: '',
      clips: [], transcribing: false, transcript: '', consumed: 0, windows: [], extracting: false,
      drafts: [], seen: new Set(), found: false,
    }
    session.current = s
    const { signal } = s.controller
    setPhase('permission')
    function fail(message: string) {
      if (signal.aborted) return
      s.failure = message
      finish()
      setNotice(message)
    }
    try {
      if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)
        return fail('Для записи нужен HTTPS или localhost и браузер с поддержкой микрофона.')
      const mimeType = ['audio/webm;codecs=opus', 'audio/ogg;codecs=opus', 'audio/mp4', 'audio/webm']
        .find((type) => MediaRecorder.isTypeSupported(type))
      if (!mimeType) return fail('Браузер не поддерживает подходящий формат аудио.')
      s.mimeType = mimeType
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      s.stream = stream
      if (signal.aborted) return release(s)
      stream.getAudioTracks()[0].onended = () => fail('Микрофон отключён. Записанное до этого будет разобрано.')
      const media = record(s)
      if (!media) return fail('Не удалось начать запись. Проверьте микрофон и настройки браузера.')
      s.media = media
      s.rotation = window.setInterval(rotate, segmentMs)
      setPhase('recording')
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
  return { phase, error, notice, drafts, queued, start, finish, pause, cancel, retry, dismiss }
}
