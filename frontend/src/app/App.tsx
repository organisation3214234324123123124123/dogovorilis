import { lazy, Suspense, useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { Spin } from 'antd'
import { useAppDispatch } from '../hooks/redux'
import { currentUser, apiConfigured } from '../data/api'
import { demoUser } from '../data/demoData'
import { signIn } from '../redux/authSlice'
import LoginPage from '../pages/LoginPage'
import OutcomePage from '../pages/OutcomePage'
import WorkspaceRoute from '../routes/WorkspaceRoute'

const SeriesPage = lazy(() => import('../pages/SeriesPage'))
const SeriesFormPage = lazy(() => import('../pages/SeriesFormPage'))
const MeetingPage = lazy(() => import('../pages/MeetingPage'))
const ReviewPage = lazy(() => import('../pages/ReviewPage'))
const ItemPage = lazy(() => import('../pages/ItemPage'))
const PublicTaskPage = lazy(() => import('../pages/PublicTaskPage'))

export default function App() {
  const dispatch = useAppDispatch()
  const { pathname, search } = useLocation()
  const [ready, setReady] = useState(false)
  const publicLink = pathname.startsWith('/p/')
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])
  useEffect(() => {
    if (publicLink || ready) return
    let active = true
    async function restore() {
      try {
        const user = apiConfigured
          ? await currentUser()
          : sessionStorage.getItem('demo-session')
            ? demoUser
            : null
        if (active && user) dispatch(signIn(user))
      } catch {
        /* После истечения сессии показываем вход. */
      } finally {
        if (active) setReady(true)
      }
    }
    void restore()
    return () => {
      active = false
    }
  }, [dispatch, publicLink, ready])

  if (!ready && !publicLink) return <Spin fullscreen />
  return (
    <>
      <div className="storageError" role="alert">
        Браузер запретил сохранение. Изменения доступны только в этой вкладке.
      </div>
      <Suspense fallback={<Spin fullscreen />}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/reset-password" element={<LoginPage />} />
          <Route path="/p/:token" element={<PublicTaskPage key={pathname + search} />} />
          <Route element={<WorkspaceRoute />}>
            <Route path="/series" element={<SeriesPage />} />
            <Route path="/series/new" element={<SeriesFormPage />} />
            <Route path="/series/:seriesId" element={<SeriesFormPage />} />
            <Route path="/series/:seriesId/meetings" element={<SeriesPage />} />
            <Route path="/items/:itemId" element={<ItemPage key={pathname} />} />
            <Route path="/meetings/:meetingId" element={<MeetingPage key={pathname} />} />
            <Route path="/meetings/:meetingId/review" element={<ReviewPage />} />
            <Route path="/meetings/:meetingId/outcome/:result" element={<OutcomePage />} />
          </Route>
          <Route path="*" element={<Navigate to="/series" replace />} />
        </Routes>
      </Suspense>
    </>
  )
}
