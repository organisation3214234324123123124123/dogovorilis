export type Member = {
  id: string
  name: string
  email: string
  organization?: string
  role: 'Ведущий' | 'Участник' | 'Внешний участник'
}

export type Series = {
  id: string
  title: string
  timezone: string
  durationMinutes: number
  members: Member[]
  archived: boolean
  nextMeetingAt?: string
  activeMeetingId?: string
  openCount?: number
  lastMeetingAt?: string
}

export type TaskStatus = 'draft' | 'pending' | 'accepted' | 'disputed' | 'done' | 'cancelled'
export type ResponseAction = 'accept' | 'reschedule' | 'decline' | 'done'
export type MeetingItem = {
  id: string
  text: string
  assigneeId?: string
  dueDate?: string
  dueText?: string
  doneCriteria?: string
  status: TaskStatus
  consentedInMeeting: boolean
  gapDismissed?: boolean
  responseComment?: string
  version: number
  gaps?: { id: string; question: string; blocking: boolean }[]
  acceptBlocked?: string
  allowedActions?: ResponseAction[]
  maxDueDate?: string
}

export type Meeting = {
  id: string
  seriesId: string
  title: string
  startedAt: string
  plannedEnd?: string
  eventsVersion?: number
  status: 'live' | 'closing' | 'sent' | 'planned'
  items: MeetingItem[]
  recipientIds?: string[]
}

export type AuthUser = { id: string; name: string; email: string }
export type WorkspaceState = { series: Series[]; meetings: Meeting[] }
export type ItemDraft = Pick<
  MeetingItem,
  'text' | 'assigneeId' | 'dueDate' | 'dueText' | 'doneCriteria' | 'consentedInMeeting'
>
export type SeriesDraft = Omit<Series, 'id' | 'archived'>
