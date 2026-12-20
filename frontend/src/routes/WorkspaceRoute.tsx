import { lazy, useEffect, useState } from 'react'
import { Alert, Button, Skeleton } from 'antd'
import { Navigate, Outlet, useLocation, useParams } from 'react-router-dom'
import { apiConfigured, getApiError, getMeeting, getSeries, listMeetings, listSeries } from '../data/api'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { replaceWorkspace } from '../redux/workspaceSlice'
import PageFrame from '../components/PageFrame'

const SeriesPage = lazy(() => import('../pages/SeriesPage'))

async function loadWorkspace(email: string, seriesId?: string, meetingId?: string) {
  if (meetingId) {
    const meeting = await getMeeting(meetingId)
    const series = await getSeries(meeting.seriesId, email)
    return { meetings: [meeting], series: [series] }
  }
  const series = await listSeries()
  if (!seriesId) return { series, meetings: [] }
  const current = await getSeries(seriesId, email)
  const meetings = await listMeetings(current)
  return { series: [current, ...series.filter((s) => s.id !== seriesId)], meetings }
}

export default function WorkspaceRoute() {
  const user = useAppSelector((state) => state.auth.user)
  const dispatch = useAppDispatch()
  const { seriesId, meetingId, itemId } = useParams()
  const location = useLocation()
  const [loaded, setLoaded] = useState('')
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const hasFailedDraft = useAppSelector(
    (state) =>
      location.pathname.endsWith('/outcome/error') &&
      state.workspace.meetings.some((m) => m.id === meetingId),
  )
  useEffect(() => {
    if (!user || !apiConfigured || hasFailedDraft || itemId) return
    let active = true
    setError('')
    setLoaded('')
    loadWorkspace(user.email, seriesId, meetingId)
      .then((workspace) => {
        if (active) {
          dispatch(replaceWorkspace(workspace))
          setLoaded(location.key)
        }
      })
      .catch((reason) => {
        if (active) setError(getApiError(reason))
      })
    return () => {
      active = false
    }
  }, [user, seriesId, meetingId, itemId, location.key, attempt, dispatch, hasFailedDraft])

  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  if (apiConfigured && !itemId && !hasFailedDraft && loaded !== location.key)
    return location.pathname === '/series' ? (
      <SeriesPage loadError={error} retry={() => setAttempt((n) => n + 1)} />
    ) : (
      <PageFrame>
        {error ? (
          <Alert
            type="error"
            title="Не удалось загрузить данные"
            description={error}
            action={<Button onClick={() => setAttempt((n) => n + 1)}>Повторить</Button>}
          />
        ) : (
          <Skeleton active />
        )}
      </PageFrame>
    )
  return <Outlet />
}
