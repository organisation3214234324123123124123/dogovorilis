import { useEffect, useState } from 'react'
import { Alert, Button, DatePicker, Input, Spin, Tag } from 'antd'
import dayjs from 'dayjs'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import {
  apiConfigured,
  fromItem,
  getApiError,
  openPublicPage,
  respond,
  type PublicPageDto,
} from '../data/api'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { putItem } from '../redux/workspaceSlice'
import type { MeetingItem, ResponseAction } from '../types/models'
import { formatDate, getItemStatus } from '../utils/format'
import styles from './PublicTaskPage.module.css'

const results: Record<ResponseAction, string> = {
  accept: 'Поручение принято',
  reschedule: 'Новый срок предложен',
  decline: 'Ведущий увидит ваш отказ',
  done: 'Выполнение отмечено',
}

export default function PublicTaskPage() {
  const { token = '' } = useParams()
  const [params] = useSearchParams()
  const location = useLocation()
  const dispatch = useAppDispatch()
  const meetings = useAppSelector((state) => state.workspace.meetings)
  const meeting = meetings.find((m) => m.items.some((i) => 'demo-' + m.id + '-' + i.id === token))
  const demoItem = meeting?.items.find((i) => 'demo-' + meeting.id + '-' + i.id === token)
  const series = useAppSelector((state) => state.workspace.series.find((s) => s.id === meeting?.seriesId))
  const [remote, setRemote] = useState<PublicPageDto>()
  const [loading, setLoading] = useState(apiConfigured)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [result, setResult] = useState<{ text: string; action: ResponseAction; date: string }>()
  const [busy, setBusy] = useState(false)
  const [form, setForm] = useState<{ id: string; action: 'reschedule' | 'decline' }>()
  const [date, setDate] = useState('')
  const [comment, setComment] = useState('')

  useEffect(() => {
    setResult(undefined)
    clearForm()
    if (!apiConfigured) return
    let current = true
    setLoading(true)
    setError('')
    setRemote(undefined)
    openPublicPage(token, params)
      .then((response) => {
        if (!current) return
        setRemote(response)
        // Кнопка из письма открывает форму нужного пункта. Ответ всё равно подтверждает человек.
        const id = params.get('item')
        const action = response.preselected_action
        if (
          id &&
          (action === 'reschedule' || action === 'decline') &&
          response.items.find((item) => item.id === id)?.allowed_actions?.includes(action)
        )
          setForm({ id, action })
      })
      .catch((reason) => {
        if (current && ![404, 410].includes(reason.response?.status)) setError(getApiError(reason))
      })
      .finally(() => {
        if (current) setLoading(false)
      })
    return () => {
      current = false
    }
  }, [token, params, attempt])

  const tasks = apiConfigured
    ? remote?.items.map(fromItem)
    : demoItem?.assigneeId && (!meeting?.recipientIds || meeting.recipientIds.includes(demoItem.assigneeId))
      ? [demoItem]
      : undefined
  // Пункт, по которому нажали кнопку в письме, показываем первым.
  const target = params.get('item')
  tasks?.sort((a, b) => Number(b.id === target) - Number(a.id === target))
  const host = remote?.host_name ?? series?.members.find((m) => m.role === 'Ведущий')?.name
  const today = remote?.today ?? dayjs().format('YYYY-MM-DD')

  function clearForm() {
    setForm(undefined)
    setDate('')
    setComment('')
    setError('')
  }

  async function answer(item: MeetingItem, action: ResponseAction) {
    if (busy) return
    setBusy(true)
    try {
      if (apiConfigured && remote) {
        setRemote(
          await respond(
            token,
            item.id,
            action,
            remote.csrf_token,
            date || undefined,
            comment.trim() || undefined,
          ),
        )
      } else if (meeting) {
        const updated: MeetingItem = { ...item, version: item.version + 1 }
        if (action === 'accept') updated.status = 'accepted'
        if (action === 'done') updated.status = 'done'
        if (action === 'decline' || action === 'reschedule') {
          updated.status = 'disputed'
          updated.consentedInMeeting = false
          const note = action === 'decline' ? 'Это не моё' : 'Предложен срок ' + formatDate(date)
          updated.responseComment = [note, comment.trim()].filter(Boolean).join('. ')
        }
        dispatch(putItem({ meetingId: meeting.id, item: updated }))
      }
      clearForm()
      setResult({ text: item.text, action, date })
    } catch (reason) {
      setError(getApiError(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className={styles.page}>
      <h1>Ответ исполнителя</h1>
      {loading ? (
        <Spin />
      ) : !tasks ? (
        <section className="panel stack">
          <h3>{error ? 'Не удалось открыть поручения' : 'Ссылка больше не действует'}</h3>
          <p>{error || 'Попросите ведущего встречи прислать новую ссылку.'}</p>
          {apiConfigured ? (
            <Button onClick={() => setAttempt((n) => n + 1)}>Проверить снова</Button>
          ) : (
            <Link to="/series">К списку серий</Link>
          )}
        </section>
      ) : result ? (
        <section className="panel stack">
          <Tag color="success">Ответ сохранён</Tag>
          <h3>{results[result.action]}</h3>
          <p>Пункт / {result.text}</p>
          {result.date && <p>Предложенный срок / {formatDate(result.date)}</p>}
          <p className="muted">Ответ доступен ведущему встречи.</p>
          <Button type="primary" onClick={() => setResult(undefined)}>
            К моим поручениям
          </Button>
        </section>
      ) : (
        <section className={'panel stack ' + styles.sheet}>
          <h3>Договорились</h3>
          <p className="muted">
            {remote?.series_title ?? series?.title} / {formatDate(remote?.meeting_date ?? meeting?.startedAt)}
          </p>
          {!tasks.length && <p>Поручений по этой ссылке пока нет.</p>}
          {tasks.map((item) => {
            const allowed =
              item.allowedActions ??
              (item.status === 'accepted'
                ? ['done', 'reschedule', 'decline']
                : ['draft', 'pending'].includes(item.status)
                  ? ['accept', 'reschedule', 'decline']
                  : [])
            const limit =
              item.maxDueDate ||
              (item.dueDate ? dayjs(item.dueDate).add(60, 'day').format('YYYY-MM-DD') : undefined)
            return (
              <article className="stack" key={item.id}>
                <div className="panel stack">
                  <p>{item.text}</p>
                  <div className={styles.detail}>
                    <span>Кто назначил</span>
                    <span>{host}</span>
                  </div>
                  <div className={styles.detail}>
                    <span>Срок</span>
                    <span>{formatDate(item.dueDate)}</span>
                  </div>
                  {item.doneCriteria && <p className="muted">Готово, когда / {item.doneCriteria}</p>}
                  {item.responseComment && <p>{item.responseComment}</p>}
                  {(item.status === 'accepted' || !allowed.length) && (
                    <div>
                      <Tag color={getItemStatus(item).color}>{getItemStatus(item).label}</Tag>
                    </div>
                  )}
                </div>
                {form?.id === item.id ? (
                  <>
                    {form.action === 'reschedule' && (
                      <DatePicker
                        format="D MMMM YYYY"
                        placeholder="Новый срок"
                        aria-label="Новый срок"
                        disabledDate={(value) =>
                          value.format('YYYY-MM-DD') < today ||
                          Boolean(limit && value.format('YYYY-MM-DD') > limit)
                        }
                        onChange={(value) => setDate(value?.format('YYYY-MM-DD') || '')}
                      />
                    )}
                    <Input.TextArea
                      rows={3}
                      maxLength={500}
                      placeholder="Комментарий (необязательно)"
                      value={comment}
                      onChange={(e) => setComment(e.target.value)}
                    />
                    <div className="actions">
                      <Button
                        type="primary"
                        loading={busy}
                        disabled={form.action === 'reschedule' && !date}
                        onClick={() => answer(item, form.action)}
                      >
                        {form.action === 'decline' ? 'Отклонить' : 'Предложить срок'}
                      </Button>
                      <Button onClick={clearForm}>Отмена</Button>
                    </div>
                  </>
                ) : (
                  allowed.length > 0 && (
                    <div className={styles.buttons}>
                      <p>Выберите ответ</p>
                      {allowed.includes('accept') && (
                        <Button
                          type="primary"
                          disabled={busy || !!form}
                          onClick={() => answer(item, 'accept')}
                        >
                          Подтверждаю
                        </Button>
                      )}
                      {allowed.includes('done') && (
                        <Button type="primary" disabled={busy || !!form} onClick={() => answer(item, 'done')}>
                          Сделано
                        </Button>
                      )}
                      {allowed.includes('reschedule') && (
                        <Button
                          disabled={busy || !!form}
                          onClick={() => setForm({ id: item.id, action: 'reschedule' })}
                        >
                          Предложить срок
                        </Button>
                      )}
                      {allowed.includes('decline') && (
                        <Button
                          disabled={busy || !!form}
                          onClick={() => setForm({ id: item.id, action: 'decline' })}
                        >
                          Это не моё
                        </Button>
                      )}
                    </div>
                  )
                )}
              </article>
            )
          })}
          {error && <Alert type="error" title={error} />}
          <p className="muted">Аккаунт не нужен. Видны только пункты по персональной ссылке.</p>
        </section>
      )}
      {location.state?.from && !apiConfigured && <Link to={location.state.from}>Вернуться к встрече</Link>}
    </main>
  )
}
