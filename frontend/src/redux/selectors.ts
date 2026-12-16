import type { RootState } from './store'
export const selectSeries = (state: RootState) => state.workspace.series
export const selectMeetings = (state: RootState) => state.workspace.meetings
