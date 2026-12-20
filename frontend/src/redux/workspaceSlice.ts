import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import { apiConfigured } from '../data/api'
import { initialMeetings, initialSeries } from '../data/demoData'
import type { Meeting, MeetingItem, Series, WorkspaceState } from '../types/models'
import { signOut } from './authSlice'

export const workspaceKey = 'dogovorilis-workspace'
export function readWorkspace(raw: string | null): WorkspaceState | undefined {
  if (!raw) return
  try {
    const data = JSON.parse(raw)
    if (
      Array.isArray(data?.series) &&
      Array.isArray(data.meetings) &&
      data.series.every((s: Series) => Array.isArray(s?.members)) &&
      data.meetings.every((m: Meeting) => Array.isArray(m?.items))
    )
      return data
  } catch {
    return
  }
}

function initialWorkspace(): WorkspaceState {
  if (apiConfigured) return { series: [], meetings: [] }
  try {
    const saved = readWorkspace(localStorage.getItem(workspaceKey))
    if (saved) return saved
  } catch {
    /* Доступ к хранилищу может быть отключён. */
  }
  return { series: initialSeries, meetings: initialMeetings }
}

function upsert<T extends { id: string }>(rows: T[], entry: T) {
  const index = rows.findIndex((row) => row.id === entry.id)
  if (index >= 0) rows[index] = entry
  else rows.unshift(entry)
}

const workspaceSlice = createSlice({
  name: 'workspace',
  initialState: initialWorkspace(),
  reducers: {
    replaceWorkspace: (_, action: PayloadAction<WorkspaceState>) => action.payload,
    putSeries(state, action: PayloadAction<Series>) {
      upsert(state.series, action.payload)
    },
    putMeeting(state, action: PayloadAction<Meeting>) {
      upsert(state.meetings, action.payload)
    },
    putItem(state, action: PayloadAction<{ meetingId: string; item: MeetingItem }>) {
      const meeting = state.meetings.find((m) => m.id === action.payload.meetingId)
      const current = meeting?.items.find((i) => i.id === action.payload.item.id)
      if (meeting && (!current || current.version <= action.payload.item.version))
        upsert(meeting.items, action.payload.item)
    },
    removeItem(state, action: PayloadAction<{ meetingId: string; itemId: string }>) {
      const meeting = state.meetings.find((m) => m.id === action.payload.meetingId)
      if (meeting && meeting.status !== 'sent')
        meeting.items = meeting.items.filter((i) => i.id !== action.payload.itemId)
    },
    sendOutcome(state, action: PayloadAction<{ meetingId: string; recipientIds: string[] }>) {
      const meeting = state.meetings.find((m) => m.id === action.payload.meetingId)
      if (!meeting || meeting.status === 'sent') return
      meeting.status = 'sent'
      meeting.recipientIds = action.payload.recipientIds
      for (const item of meeting.items) {
        if (item.consentedInMeeting && item.status === 'draft') item.status = 'accepted'
        if (item.status === 'draft' && item.assigneeId && meeting.recipientIds.includes(item.assigneeId))
          item.status = 'pending'
      }
    },
  },
  extraReducers: (builder) => {
    if (apiConfigured) builder.addCase(signOut, () => ({ series: [], meetings: [] }))
  },
})

export const { replaceWorkspace, putSeries, putMeeting, putItem, removeItem, sendOutcome } =
  workspaceSlice.actions
export default workspaceSlice.reducer
