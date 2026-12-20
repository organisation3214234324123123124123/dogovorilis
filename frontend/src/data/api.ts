import axios from 'axios'
import type {
  AuthUser,
  ItemDraft,
  Meeting,
  MeetingItem,
  Member,
  Series,
  SeriesDraft,
  ResponseAction,
} from '../types/models'

const baseURL = import.meta.env.VITE_API_URL?.trim().replace(/\/+$/, '')
export const apiConfigured = Boolean(baseURL)
export const apiClient = axios.create({ baseURL, withCredentials: true, timeout: 15000 })

export function isVersionConflict(error: unknown) {
  return (
    axios.isAxiosError(error) &&
    (error.response?.status === 412 || error.response?.data?.code === 'VERSION_CONFLICT')
  )
}

export function getApiError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    if (!error.response) return 'Нет связи с сервером. Проверьте подключение и повторите.'
    const problem = error.response.data ?? {}
    if (typeof problem.detail === 'string') return problem.detail
    if (problem.errors?.[0]?.message) return problem.errors[0].message
    if (error.response.status === 401) return 'Проверьте e-mail и пароль или войдите заново.'
    if ([409, 412].includes(error.response.status))
      return 'Данные уже изменены. Обновите страницу и проверьте результат.'
    return 'Не удалось выполнить запрос. Повторите попытку.'
  }
  return error instanceof Error ? error.message : 'Не удалось сохранить изменения.'
}

type UserDto = { id: string; full_name: string; email: string }
function user(dto: UserDto): AuthUser {
  return { id: dto.id, name: dto.full_name, email: dto.email }
}
export async function login(email: string, password: string) {
  return user((await apiClient.post<UserDto>('/auth/login', { email, password })).data)
}
export async function currentUser() {
  return user((await apiClient.get<UserDto>('/auth/me')).data)
}

type SeriesDto = {
  id: string
  title: string
  timezone: string
  planned_duration_min: number
  status: string
  open_items_count: number
  active_meeting_id?: string
  last_meeting_at?: string
  members?: {
    person_id: string
    full_name: string
    email?: string
    organization: { name: string; is_own: boolean }
  }[]
}
function fromSeries(s: SeriesDto, email: string): Series {
  return {
    id: s.id,
    title: s.title,
    timezone: s.timezone,
    durationMinutes: s.planned_duration_min,
    archived: s.status === 'archived',
    openCount: s.open_items_count,
    activeMeetingId: s.active_meeting_id,
    lastMeetingAt: s.last_meeting_at,
    members: (s.members ?? []).map((person) => ({
      id: person.person_id,
      name: person.full_name,
      email: person.email ?? '',
      organization: person.organization.name,
      role:
        email && person.email?.toLowerCase() === email.toLowerCase()
          ? 'Ведущий'
          : person.organization.is_own
            ? 'Участник'
            : 'Внешний участник',
    })),
  }
}

export async function listSeries() {
  const lists = await Promise.all(
    ['active', 'archived'].map((status) => apiClient.get<SeriesDto[]>('/series', { params: { status } })),
  )
  return lists.flatMap((list) => list.data.map((s) => fromSeries(s, '')))
}
export async function getSeries(id: string, email: string) {
  return fromSeries((await apiClient.get<SeriesDto>('/series/' + id)).data, email)
}
export async function writeSeries(draft: SeriesDraft, id?: string) {
  const body = { title: draft.title, timezone: draft.timezone, planned_duration_min: draft.durationMinutes }
  return (
    id
      ? await apiClient.patch<SeriesDto>('/series/' + id, body)
      : await apiClient.post<SeriesDto>('/series', body)
  ).data.id
}
// Так бэкенд называет свою организацию ведущего; другое название сделало бы коллег внешними.
const OWN_ORGANIZATION = 'Моя команда'

export async function syncMembers(id: string, members: Member[], original: Member[], email: string) {
  const existing = (await getSeries(id, email)).members
  const path = '/series/' + id + '/members'
  for (const member of members) {
    // Участника могли удалить параллельно. Возвращаем только явно добавленных людей.
    if (original.some((p) => p.id === member.id)) continue
    if (existing.some((p) => p.email.toLowerCase() === member.email.toLowerCase())) continue
    await apiClient.post(path, {
      email: member.email,
      full_name: member.name,
      organization_name: member.organization || OWN_ORGANIZATION,
    })
  }
  for (const member of existing) {
    if (member.role === 'Ведущий' || !original.some((p) => p.id === member.id)) continue
    if (members.some((p) => p.id === member.id || p.email === member.email)) continue
    await apiClient.delete(path + '/' + member.id)
  }
}

type ItemDto = {
  id: string
  what?: string
  raw_text: string
  assignee?: { person_id: string }
  status: MeetingItem['status']
  due_date?: string
  due_text?: string
  done_criteria?: string
  accepted_in_meeting: boolean
  version: number
  gaps: MeetingItem['gaps']
  accept_blocked_reason?: string
  allowed_actions?: ResponseAction[]
  max_due_date?: string
}
export function fromItem(dto: ItemDto): MeetingItem {
  return {
    id: dto.id,
    text: dto.what || dto.raw_text,
    assigneeId: dto.assignee?.person_id,
    dueDate: dto.due_date,
    dueText: dto.due_text,
    doneCriteria: dto.done_criteria,
    status: dto.status,
    consentedInMeeting: dto.accepted_in_meeting,
    version: dto.version,
    gaps: dto.gaps ?? [],
    acceptBlocked: dto.accept_blocked_reason,
    allowedActions: dto.allowed_actions,
    maxDueDate: dto.max_due_date,
  }
}

type MeetingDto = {
  id: string
  series_id: string
  series_title: string
  status: Meeting['status']
  started_at?: string
  planned_start: string
  planned_end: string
  events_version?: number
  items?: ItemDto[]
}
function fromMeeting(dto: MeetingDto): Meeting {
  return {
    id: dto.id,
    seriesId: dto.series_id,
    title: dto.series_title,
    status: dto.status,
    startedAt: dto.started_at || dto.planned_start,
    plannedEnd: dto.planned_end,
    eventsVersion: dto.events_version,
    items: (dto.items ?? []).map(fromItem),
  }
}
export async function listMeetings(series: Series) {
  const list = await apiClient.get<MeetingDto[]>('/series/' + series.id + '/meetings')
  return list.data.map((dto) => fromMeeting({ ...dto, series_title: series.title }))
}
export async function startRemoteMeeting(seriesId: string) {
  const response = await apiClient.post<{ meeting: MeetingDto }>('/series/' + seriesId + '/meetings', {})
  return fromMeeting(response.data.meeting)
}
export async function getMeeting(id: string) {
  return fromMeeting((await apiClient.get<MeetingDto>('/meetings/' + id)).data)
}
export async function closeMeeting(id: string) {
  return fromMeeting((await apiClient.post<MeetingDto>('/meetings/' + id + '/closure')).data)
}

// Изменения встречи приходят по WebSocket. Любое событие просто перечитывает встречу.
export function watchMeeting(id: string, onChange: () => void, getVersion: () => number) {
  let socket: WebSocket | undefined
  let retry: number | undefined
  let stopped = false
  function connect() {
    const url = new URL(baseURL + '/ws/meetings/' + id, window.location.href)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    socket = new WebSocket(url)
    socket.onopen = () => {
      if (stopped) return
      socket?.send(JSON.stringify({ type: 'resync', since_version: getVersion() }))
      onChange()
    }
    socket.onmessage = onChange
    socket.onclose = (event) => {
      // 44xx: нет сессии или доступа, повторять бесполезно.
      if (!stopped && (event.code < 4400 || event.code >= 4500)) retry = window.setTimeout(connect, 3000)
    }
  }
  connect()
  return () => {
    stopped = true
    window.clearTimeout(retry)
    socket?.close()
  }
}

export type ItemCard = {
  item: MeetingItem
  meetingId: string
  seriesTitle: string
  assigneeName?: string
  response?: { kind: string; comment?: string; dueDate?: string }
}
export async function getItemCard(id: string): Promise<ItemCard> {
  const { data } = await apiClient.get<
    ItemDto & {
      meeting_id: string
      series_title: string
      assignee?: { full_name: string }
      last_response?: { kind: string; comment?: string; due_date?: string }
    }
  >('/items/' + id)
  return {
    item: fromItem(data),
    meetingId: data.meeting_id,
    seriesTitle: data.series_title,
    assigneeName: data.assignee?.full_name,
    response: data.last_response && {
      kind: data.last_response.kind,
      comment: data.last_response.comment,
      dueDate: data.last_response.due_date,
    },
  }
}

export const versionHeader = (version: number) => ({ headers: { 'If-Match': String(version) } })

// Отправляем только то, что ведущий изменил сам. Сервер помечает переданные поля как ручные
// и больше не дополняет их, а null стирает исполнителя и срок, распознанные в тексте.
function itemChanges(draft: ItemDraft, item: MeetingItem, created: boolean) {
  const changes: Record<string, string | null> = {}
  function put(field: string, next?: string, current?: string) {
    // У нового пункта пустое поле формы значит «не заполнено», а не «очистить».
    if (created && !next) return
    if ((next || null) !== (current || null)) changes[field] = next || null
  }
  if (!created) put('what', draft.text, item.text)
  put('assignee_person_id', draft.assigneeId, item.assigneeId)
  put('due_date', draft.dueDate, item.dueDate)
  put('done_criteria', draft.doneCriteria, item.doneCriteria)
  // Срок словами относится к прежней дате и теряет смысл, когда выбрана другая.
  if (changes.due_date && item.dueText) changes.due_text = null
  return changes
}

export async function writeItem(
  meetingId: string,
  draft: ItemDraft,
  onSaved: (item: MeetingItem) => void,
  previous?: MeetingItem,
  reviewedVoice = false,
) {
  // Создание и уточнение — отдельные запросы. Сохраняем версию после каждого шага для повтора.
  let item = previous
  if (!item) {
    const created = await apiClient.post<ItemDto>('/meetings/' + meetingId + '/items', {
      raw_text: draft.text,
      reviewed_voice: reviewedVoice ? {
        assignee_person_id: draft.assigneeId ?? null,
        due_date: draft.dueDate ?? null,
        done_criteria: draft.doneCriteria || null,
      } : undefined,
    })
    item = fromItem(created.data)
    onSaved(item)
  }
  const path = '/items/' + item.id
  const changes = itemChanges(draft, item, !previous)
  if (Object.keys(changes).length) {
    const updated = await apiClient.patch<ItemDto>(path, changes, versionHeader(item.version))
    item = fromItem(updated.data)
    onSaved(item)
  }
  if (draft.consentedInMeeting !== item.consentedInMeeting) {
    const result = await apiClient.post<ItemDto>(
      path + '/accept-in-meeting',
      { value: draft.consentedInMeeting },
      versionHeader(item.version),
    )
    onSaved(fromItem(result.data))
  }
}

export type PublicPageDto = {
  csrf_token: string
  host_name: string
  items: ItemDto[]
  recipient_name: string
  series_title: string
  meeting_date: string
  today: string
  preselected_action?: ResponseAction | null
}
export async function openPublicPage(token: string, params: URLSearchParams) {
  const { data } = await apiClient.get<PublicPageDto>('/p/' + encodeURIComponent(token), {
    params: { n: params.get('n'), action: params.get('action') },
  })
  return data
}
export async function respond(
  token: string,
  itemId: string,
  action: ResponseAction,
  csrf: string,
  dueDate?: string,
  comment?: string,
) {
  const body =
    action === 'reschedule' ? { due_date: dueDate, comment } : action === 'decline' ? { comment } : undefined
  const path = '/p/' + encodeURIComponent(token) + '/items/' + itemId + '/' + action
  const result = await apiClient.post<PublicPageDto>(path, body, { headers: { 'X-CSRF-Token': csrf } })
  return result.data
}
