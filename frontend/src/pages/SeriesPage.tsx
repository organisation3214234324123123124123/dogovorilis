import { useState } from 'react'
import { Alert, Button, Empty, Input, Tag } from 'antd'
import { Link, useNavigate, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { selectMeetings, selectSeries } from '../redux/selectors'
import { putMeeting } from '../redux/workspaceSlice'
import { apiConfigured, getApiError, startRemoteMeeting } from '../data/api'
import { formatMeetingDate, itemCount } from '../utils/format'
import styles from './SeriesPage.module.css'

const filters = ['Все', 'Активные', 'Архив']
const status = { sent: 'Итог отправлен', live: 'Идёт', closing: 'Проверка', planned: 'Запланирована' }

export default function SeriesPage() {
  const navigate = useNavigate()
  const dispatch = useAppDispatch()
  const { seriesId } = useParams()
  const series = useAppSelector(selectSeries)
  const meetings = useAppSelector(selectMeetings)
  const [filter, setFilter] = useState('Все')
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const current = series.find((entry) => entry.id === seriesId)
  const history = meetings.filter((m) => m.seriesId === seriesId)
  const active = history.find((m) => m.status === 'live' || m.status === 'closing')

  async function start() {
    if (!current || pending) return
    if (active) return navigate('/meetings/' + active.id)
    setPending(true)
    try {
      const meeting = apiConfigured
        ? await startRemoteMeeting(current.id)
        : {
            id: crypto.randomUUID(),
            seriesId: current.id,
            title: current.title,
            startedAt: new Date().toISOString(),
            status: 'live' as const,
            items: [],
          }
      dispatch(putMeeting(meeting))
      navigate('/meetings/' + meeting.id)
    } catch (reason) {
      setError(getApiError(reason))
    } finally {
      setPending(false)
    }
  }

  if (seriesId && !current)
    return (
      <PageFrame>
        <Empty description="Серия не найдена">
          <Link to="/series">К списку серий</Link>
        </Empty>
      </PageFrame>
    )
  if (current)
    return (
      <PageFrame>
        <section className={'panel stack ' + styles.list}>
          <div className="actions">
            <Link to="/series">К списку серий</Link>
            <Link to={'/series/' + current.id}>Настройки серии</Link>
          </div>
          <h1>{current.title}</h1>
          <p className="muted">
            Участников — {current.members.length} / {current.durationMinutes} мин
          </p>
          {error && <Alert type="error" title={error} />}
          {!current.archived && (
            <div>
              <Button type="primary" loading={pending} onClick={start}>
                {active ? 'Продолжить встречу' : 'Начать встречу'}
              </Button>
            </div>
          )}
          <h3>Встречи серии</h3>
          {!history.length && (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="В этой серии пока нет встреч" />
          )}
          {history.map((m) => (
            <div key={m.id} className={styles.row}>
              <div>{formatMeetingDate(m.startedAt)}</div>
              <Tag>{status[m.status]}</Tag>
              <Button
                onClick={() =>
                  navigate('/meetings/' + m.id + (m.status === 'sent' ? '/outcome/success' : ''))
                }
              >
                Открыть
              </Button>
            </div>
          ))}
        </section>
      </PageFrame>
    )

  const filtered = series.filter((entry) => {
    const matches = filter === 'Все' || entry.archived === (filter === 'Архив')
    return matches && entry.title.toLowerCase().includes(query.trim().toLowerCase())
  })

  return (
    <PageFrame>
      <div className={styles.toolbar}>
        <Button type="primary" onClick={() => navigate('/series/new')}>
          Создать серию
        </Button>
        <div className="actions">
          {filters.map((name) => (
            <Button
              key={name}
              aria-pressed={filter === name}
              type={filter === name ? 'primary' : 'default'}
              onClick={() => setFilter(name)}
            >
              {name}
            </Button>
          ))}
        </div>
      </div>
      <section className={'panel stack ' + styles.list}>
        <h3>
          {filter === 'Архив'
            ? 'Архив серий'
            : filter === 'Все' && series.some((s) => s.archived)
              ? 'Все серии'
              : 'Активные серии'}
        </h3>
        {series.length > 5 && (
          <Input
            allowClear
            placeholder="Найти серию"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        )}
        {filtered.map((entry) => {
          const related = meetings.filter((m) => m.seriesId === entry.id)
          const open =
            entry.openCount ??
            related.flatMap((m) => m.items).filter((i) => ['draft', 'pending', 'disputed'].includes(i.status))
              .length
          const live =
            entry.activeMeetingId ?? related.find((m) => m.status === 'live' || m.status === 'closing')?.id
          const date = entry.nextMeetingAt ?? related[0]?.startedAt ?? entry.lastMeetingAt
          return (
            <div key={entry.id} className={styles.row}>
              <div>
                <Link to={'/series/' + entry.id} className={styles.title} title="Настроить серию">
                  {entry.title}
                </Link>
                <p className="muted">
                  {date &&
                    (entry.nextMeetingAt ? 'Следующая' : 'Последняя') +
                      ' — ' +
                      formatMeetingDate(date) +
                      ' / '}
                  {entry.durationMinutes} мин
                </p>
              </div>
              <Tag>{entry.archived ? 'В архиве' : 'Открыто / ' + itemCount(open)}</Tag>
              <Button
                onClick={() =>
                  navigate(
                    live && !entry.archived ? '/meetings/' + live : '/series/' + entry.id + '/meetings',
                  )
                }
              >
                Открыть
              </Button>
            </div>
          )
        })}
        {!filtered.length && (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              query ? 'По запросу ничего не найдено' : filter === 'Архив' ? 'Архив пуст' : 'Серий пока нет'
            }
          />
        )}
      </section>
    </PageFrame>
  )
}
