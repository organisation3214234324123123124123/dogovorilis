import CopyOutcome from '../components/CopyOutcome'
import { useState } from 'react'
import { Alert, Button, Empty, Tag } from 'antd'
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { apiClient, apiConfigured, getApiError } from '../data/api'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { sendOutcome } from '../redux/workspaceSlice'
import { formatDate, getItemStatus } from '../utils/format'

export default function OutcomePage() {
  const { meetingId = '', result } = useParams()
  const meeting = useAppSelector((state) => state.workspace.meetings.find((m) => m.id === meetingId))
  const series = useAppSelector((state) => state.workspace.series.find((s) => s.id === meeting?.seriesId))
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const location = useLocation()
  const [error, setError] = useState<string>(location.state?.error || '')
  const [sending, setSending] = useState(false)
  if (!meeting || !series)
    return (
      <PageFrame>
        <Empty description="Встреча не найдена">
          <Link to="/series">К списку серий</Link>
        </Empty>
      </PageFrame>
    )
  const sent = meeting.status === 'sent'
  const path = '/meetings/' + meetingId
  if (!sent && (result !== 'error' || !location.state?.error))
    return <Navigate to={path + '/review'} replace />
  const recipients = series.members.filter((person) =>
    meeting.recipientIds
      ? meeting.recipientIds.includes(person.id)
      : !location.state?.excluded?.includes(person.id),
  )
  const remaining = meeting.items.filter(
    (item) => !recipients.some((person) => person.id === item.assigneeId),
  )

  async function retry() {
    setSending(true)
    try {
      if (apiConfigured) await apiClient.post(path + '/send', { confirm_open_gaps: location.state?.confirm })
      else if (!navigator.onLine) throw new Error('Проверьте подключение и повторите отправку.')
      dispatch(sendOutcome({ meetingId, recipientIds: recipients.map((r) => r.id) }))
      navigate(path + '/outcome/success', { replace: true })
    } catch (reason) {
      setError(getApiError(reason))
    } finally {
      setSending(false)
    }
  }

  return (
    <PageFrame narrow>
      <section className="panel stack">
        <div>
          <Tag color={sent ? 'success' : 'warning'}>{sent ? 'Отправлено' : 'Черновик сохранён'}</Tag>
        </div>
        <h1>
          {sent
            ? (apiConfigured ? 'Итог встречи отправлен' : 'Итог встречи готов') +
              ' / Получателей — ' +
              recipients.length
            : 'Не удалось отправить итог'}
        </h1>
        <p className="muted">
          {formatDate(meeting.startedAt)} / {series.title}
        </p>
        {!sent && <Alert type="error" title={error} />}
        <h3>Получатели и статусы задач</h3>
        {recipients.map((person) => {
          const tasks = meeting.items.filter((i) => i.assigneeId === person.id)
          return (
            <article key={person.id} style={{ borderBottom: '1px solid #eee', paddingBottom: 8 }}>
              <p>
                {person.name} /{' '}
                {person.role === 'Ведущий' || !tasks.length ? 'Итог встречи' : 'Персональная ссылка'}
              </p>
              {sent &&
                tasks.map((item) => (
                  <div className="actions" key={item.id}>
                    {apiConfigured || person.role === 'Ведущий' ? (
                      <span>{item.text}</span>
                    ) : (
                      <Link to={'/p/demo-' + meetingId + '-' + item.id} state={{ from: location.pathname }}>
                        {item.text}
                      </Link>
                    )}
                    <Tag color={getItemStatus(item).color}>{getItemStatus(item).label}</Tag>
                    {item.responseComment && <span className="muted">{item.responseComment}</span>}
                  </div>
                ))}
            </article>
          )
        })}
        {sent && remaining.length > 0 && (
          <article>
            <h3>Без персональной ссылки</h3>
            {remaining.map((item) => (
              <p key={item.id}>{item.text}</p>
            ))}
          </article>
        )}
        {!apiConfigured && (
          <p className="muted">
            Демо / Письма не отправляются. Откройте поручение, чтобы ответить от имени исполнителя.
          </p>
        )}
        <div className="actions">
          {sent ? (
            <Button type="primary" onClick={() => navigate('/series')}>
              Закрыть
            </Button>
          ) : (
            <>
              <Button type="primary" loading={sending} onClick={retry}>
                Повторить отправку
              </Button>
              <Button onClick={() => navigate(path + '/review')}>К проверке</Button>
            </>
          )}
          <CopyOutcome meeting={meeting} series={series} />
        </div>
      </section>
    </PageFrame>
  )
}
