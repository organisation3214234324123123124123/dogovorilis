import { useEffect, useRef, useState } from 'react'
import {
  Alert,
  Button,
  Checkbox,
  DatePicker,
  Empty,
  Form,
  Input,
  Pagination,
  Popconfirm,
  Select,
  Tag,
  message,
} from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, Navigate, useBlocker, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import VoicePanel from '../voice/VoicePanel'
import { useRecorder, type Proposal } from '../voice/useRecorder'
import PageFrame from '../components/PageFrame'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { putItem, putMeeting, removeItem } from '../redux/workspaceSlice'
import { store } from '../redux/store'
import { isVersionConflict } from '../data/api'
import {
  apiClient,
  apiConfigured,
  closeMeeting,
  getApiError,
  getMeeting,
  versionHeader,
  watchMeeting,
  writeItem,
} from '../data/api'
import { formatDate, getItemStatus } from '../utils/format'
import type { ItemDraft, MeetingItem } from '../types/models'
import styles from './MeetingPage.module.css'

type Fields = Omit<ItemDraft, 'dueDate'> & { dueDate?: Dayjs }

function Countdown({ end }: { end: number }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  const left = Math.max(0, Math.ceil((end - now) / 1000))
  const time = String(Math.floor(left / 60)).padStart(2, '0') + ':' + String(left % 60).padStart(2, '0')
  return (
    <Tag color={left <= 300 ? 'warning' : 'processing'}>
      {left ? time + ' осталось' : 'Время встречи истекло'}
    </Tag>
  )
}

export default function MeetingPage() {
  const { meetingId = '' } = useParams()
  const [params, setParams] = useSearchParams()
  const meeting = useAppSelector((state) => state.workspace.meetings.find((m) => m.id === meetingId))
  const series = useAppSelector((state) => state.workspace.series.find((s) => s.id === meeting?.seriesId))
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const [form] = Form.useForm<Fields>()
  const [toast, context] = message.useMessage()
  const [editingId, setEditingId] = useState<string | null>(params.get('edit'))
  const [dirty, setDirty] = useState(false)
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const audio = useRecorder(meetingId)
  const [voiceTranscript, setVoiceTranscript] = useState('')
  const pending = audio.phase !== 'idle'
  const protect = (pending || dirty) && !!meeting && meeting.status !== 'sent'
  useBlocker(({ currentLocation, nextLocation }) =>
    protect && currentLocation.pathname !== nextLocation.pathname &&
    !window.confirm('Несохранённые изменения и голосовой фрагмент будут потеряны. Покинуть встречу?'))
  useEffect(() => {
    if (!protect) return
    function warn(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [protect])
  const editing = meeting?.items.find((i) => i.id === editingId)
  // Версия пункта, с которой начали правку: чужое изменение даст конфликт, а не затрётся формой.
  const base = useRef<MeetingItem | undefined>(editing)
  const loads = useRef(0)

  useEffect(() => {
    if (!apiConfigured) return
    let active = true
    let timer: number | undefined
    const stop = watchMeeting(
      meetingId,
      () => {
        window.clearTimeout(timer)
        timer = window.setTimeout(async () => {
          const load = ++loads.current
          try {
            const fresh = await getMeeting(meetingId)
            if (active && load === loads.current) dispatch(putMeeting(fresh))
          } catch {
            /* Следующее событие или переподключение повторит загрузку. */
          }
        }, 300)
      },
      () => store.getState().workspace.meetings.find((m) => m.id === meetingId)?.eventsVersion ?? 0,
    )
    return () => {
      active = false
      window.clearTimeout(timer)
      stop()
    }
  }, [meetingId, dispatch])

  function fill(item: MeetingItem) {
    form.setFieldsValue({
      text: item.text,
      assigneeId: item.assigneeId,
      doneCriteria: item.doneCriteria,
      dueDate: item.dueDate ? dayjs(item.dueDate) : undefined,
      consentedInMeeting: item.consentedInMeeting,
    })
  }
  if (!meeting || !series)
    return (
      <PageFrame>
        <Empty description="Встреча не найдена">
          <Link to="/series">К списку серий</Link>
        </Empty>
      </PageFrame>
    )
  const path = '/meetings/' + meetingId
  if (meeting.status === 'sent') return <Navigate to={path + '/outcome/success'} replace />
  const items = meeting.items.filter((i) => i.text.toLowerCase().includes(query.trim().toLowerCase()))
  const currentPage = Math.min(page, Math.max(1, Math.ceil(items.length / 6)))
  const end = meeting.plannedEnd
    ? Date.parse(meeting.plannedEnd)
    : Date.parse(meeting.startedAt) + series.durationMinutes * 60000

  function reset() {
    setVoiceTranscript('')
    base.current = undefined
    form.setFieldsValue({
      text: '',
      dueDate: undefined,
      assigneeId: undefined,
      doneCriteria: '',
      consentedInMeeting: false,
    })
    setDirty(false)
    setEditingId(null)
    if (params.has('edit')) setParams({}, { replace: true })
    setError('')
  }

  function choose(proposal: Proposal, accept: boolean) {
    if (busy || dirty || editingId) return
    const fields: Fields = {
      text: proposal.text,
      assigneeId: series?.members.find((m) => m.id === proposal.assignee_id)?.id,
      dueDate: proposal.due_date ? dayjs(proposal.due_date) : undefined,
      doneCriteria: proposal.done_criteria ?? undefined,
      consentedInMeeting: false,
    }
    setVoiceTranscript(proposal.transcript)
    form.setFieldsValue(fields)
    setDirty(true)
    setError('')
    audio.dismiss(proposal)
    if (accept) void save(fields, true)
    else form.scrollToField('text', { focus: true })
  }

  async function save(values: Fields, fromVoice = Boolean(voiceTranscript)) {
    if (busy) return
    if (editingId && (!editing || editing.version !== base.current?.version)) {
      setError(
        editing
          ? 'Решение изменилось. Ваш ввод остался в форме. Сравните его с карточкой и откройте актуальную версию.'
          : 'Решение удалено. Скопируйте нужный текст и очистите форму, чтобы начать новое решение.',
      )
      return
    }
    const draft = {
      text: values.text.trim(),
      assigneeId: values.assigneeId,
      doneCriteria: values.doneCriteria?.trim(),
      dueDate: values.dueDate?.format('YYYY-MM-DD'),
      dueText: values.dueDate ? undefined : editing?.dueText,
      consentedInMeeting: Boolean(values.consentedInMeeting),
    }
    if (draft.consentedInMeeting && (!draft.dueDate || !draft.assigneeId || !draft.doneCriteria)) {
      setError('Для согласования укажите исполнителя, срок и критерий готовности.')
      return
    }
    setBusy(true)
    setError('')
    try {
      if (apiConfigured) {
        let saved: MeetingItem | undefined
        try {
          await writeItem(
            meetingId,
            draft,
            (item) => {
              ++loads.current
              dispatch(putItem({ meetingId, item }))
              saved = item
            },
            base.current ?? editing,
            fromVoice,
          )
        } catch (reason) {
          if (saved) {
            setEditingId(saved.id)
            base.current = saved
            // Пункт уже создан: показываем распознанное сервером, иначе повтор сотрёт пустые поля.
            if (!editing)
              fill({
                ...saved,
                assigneeId: draft.assigneeId ?? saved.assigneeId,
                dueDate: draft.dueDate ?? saved.dueDate,
                doneCriteria: draft.doneCriteria || saved.doneCriteria,
                consentedInMeeting: draft.consentedInMeeting,
              })
            if (isVersionConflict(reason)) throw reason
            setError(
              'Пункт сохранён частично. Уточните оставшиеся поля и повторите сохранение. ' +
                getApiError(reason),
            )
            return
          }
          throw reason
        }
      } else {
        const item: MeetingItem = {
          ...editing,
          ...draft,
          id: editing?.id || crypto.randomUUID(),
          version: (editing?.version ?? 0) + 1,
          gapDismissed: false,
          status: draft.consentedInMeeting ? 'accepted' : 'draft',
        }
        dispatch(putItem({ meetingId, item }))
      }
      reset()
      setQuery('')
      setPage(1)
      toast.success(editing ? 'Решение изменено' : 'Решение добавлено')
    } catch (reason) {
      if (isVersionConflict(reason)) {
        const load = ++loads.current
        const fresh = await getMeeting(meetingId).catch(() => undefined)
        if (fresh && load === loads.current) dispatch(putMeeting(fresh))
        setError(
          fresh
            ? 'Решение изменилось. Ваш ввод остался в форме. Сравните его с обновлённой карточкой.'
            : 'Не удалось обновить решение. Ваш ввод сохранён в форме. Повторите попытку.',
        )
      } else setError(getApiError(reason))
    } finally {
      setBusy(false)
    }
  }

  async function remove(item: MeetingItem) {
    try {
      if (apiConfigured) await apiClient.delete('/items/' + item.id, versionHeader(item.version))
      ++loads.current
      dispatch(removeItem({ meetingId, itemId: item.id }))
      if (item.id === editingId) reset()
    } catch (reason) {
      setError(getApiError(reason))
    }
  }

  async function review() {
    if (!meeting) return
    if (pending) {
      setError('Завершите запись и проверьте предложение или отмените фрагмент.')
      return
    }
    if (dirty) {
      setError('Сохраните решение или очистите форму перед закрытием встречи.')
      return
    }
    setBusy(true)
    try {
      if (apiConfigured && meeting.status === 'live') dispatch(putMeeting(await closeMeeting(meetingId)))
      navigate(path + '/review')
    } catch (reason) {
      // Встречу мог уже закрыть таймер на сервере.
      const fresh = apiConfigured ? await getMeeting(meetingId).catch(() => undefined) : undefined
      if (fresh) dispatch(putMeeting(fresh))
      if (fresh?.status === 'closing') navigate(path + '/review')
      else setError(getApiError(reason))
    } finally {
      setBusy(false)
    }
  }

  return (
    <PageFrame>
      {context}
      <section className="stack">
        <h1>Панель встречи</h1>
        <div className={styles.header}>
          <Link to={'/series/' + series.id + '/meetings'}>
            <Tag>{series.title}</Tag>
          </Link>
          <Countdown end={end} />
          <Tag color={error ? 'error' : dirty || pending ? 'warning' : 'success'}>
            {busy ? 'Сохранение…' : error ? 'Ошибка' : dirty || pending ? 'Есть изменения' : 'Сохранено'}
          </Tag>
          <Button className={styles.review} onClick={review} disabled={busy || pending}>
            К закрытию
          </Button>
        </div>
        {error && <Alert type="error" title={error} role="alert" />}
        {editing && editing.version !== base.current?.version && (
          <Alert
            type="warning"
            title="Есть новая версия решения"
            description={editing.text}
            action={
              <Button
                disabled={busy}
                onClick={() => {
                  base.current = editing
                  fill(editing)
                  setDirty(false)
                  setError('')
                }}
              >
                Заменить мой ввод новой версией
              </Button>
            }
          />
        )}
        <div className={'workspace ' + styles.columns}>
          <section className="panel stack">
            <h3>{editing ? 'Изменить решение' : 'Новое решение'}</h3>
            {voiceTranscript && (
              <details className="muted">
                <summary>Исходная расшифровка</summary>
                <p>{voiceTranscript}</p>
              </details>
            )}
            {!editingId && <VoicePanel audio={audio} members={series.members} disabled={busy || dirty}
              live={meeting.status === 'live'} onChoose={choose} />}
            <Form
              layout="vertical"
              form={form}
              onFinish={save}
              onValuesChange={() => setDirty(true)}
              requiredMark={false}
              disabled={busy || (pending && !dirty && !editingId)}
              initialValues={
                editing && { ...editing, dueDate: editing.dueDate ? dayjs(editing.dueDate) : undefined }
              }
            >
              <Form.Item
                label="Что нужно сделать"
                name="text"
                rules={[{ required: true, whitespace: true, message: 'Запишите решение' },
                  { max: editing && apiConfigured ? 500 : 1000, message: 'Сократите текст решения' }]}
              >
                <Input.TextArea
                  aria-label="Решение"
                  autoSize={{ minRows: 1, maxRows: 5 }}
                  placeholder="Решение одной строкой"
                  maxLength={editing && apiConfigured ? 500 : 1000}
                />
              </Form.Item>
              <div className={styles.fields}>
                <Form.Item label="Исполнитель" name="assigneeId">
                  <Select
                    allowClear
                    placeholder="Выберите участника"
                    options={series.members.map((m) => ({ value: m.id, label: m.name }))}
                  />
                </Form.Item>
                <Form.Item label="Срок" name="dueDate">
                  <DatePicker
                    style={{ width: '100%' }}
                    format="D MMMM YYYY"
                    disabledDate={(date) => date.isBefore(dayjs(), 'day')}
                    placeholder="Выберите дату"
                  />
                </Form.Item>
              </div>
              <Form.Item label="Критерий готовности" name="doneCriteria">
                <Input placeholder="Как поймём, что задача выполнена?" maxLength={500} />
              </Form.Item>
              <Form.Item
                extra="Отметьте, если исполнитель подтвердил поручение во время встречи."
                name="consentedInMeeting"
                valuePropName="checked"
              >
                <Checkbox>Согласовано на встрече</Checkbox>
              </Form.Item>
              <div className="actions">
                <Button type="primary" htmlType="submit" loading={busy}>
                  {editing ? 'Сохранить изменения' : 'Добавить решение'}
                </Button>
                {editing ? (
                  <Button onClick={reset}>Отменить</Button>
                ) : (
                  <Button
                    onClick={() => {
                      form.setFieldValue('consentedInMeeting', false)
                      form.submit()
                    }}
                  >
                    Сохранить черновик
                  </Button>
                )}
                {dirty && (
                  <Button type="text" onClick={reset}>
                    Очистить
                  </Button>
                )}
              </div>
            </Form>
          </section>
          <section className="panel stack">
            <h3>
              Пункты этой встречи <Tag>{meeting.items.length}</Tag>
            </h3>
            {(meeting.items.length > 6 || query) && (
              <Input
                allowClear
                placeholder="Найти решение"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value)
                  setPage(1)
                }}
              />
            )}
            {!items.length && (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description={query ? 'Ничего не найдено' : 'Пока нет решений'}
              />
            )}
            {items.slice((currentPage - 1) * 6, currentPage * 6).map((item) => {
              const status = getItemStatus(item)
              const member = series.members.find((m) => m.id === item.assigneeId)
              return (
                <article key={item.id} className={'panel ' + styles.item}>
                  <div className="actions">
                    <span>{item.text}</span>
                    <Tag color={status.color}>{status.label}</Tag>
                  </div>
                  <div className="muted">
                    {member?.name || 'Без исполнителя'} /{' '}
                    {item.dueDate ? formatDate(item.dueDate) : item.dueText || 'Срок не указан'}
                  </div>
                  {item.doneCriteria && <p className="muted">{item.doneCriteria}</p>}
                  {item.responseComment && <p>Ответ / {item.responseComment}</p>}
                  <div className="actions">
                    <Button
                      size="small"
                      type="link"
                      disabled={busy || dirty || pending}
                      onClick={() => {
                        setEditingId(item.id)
                        base.current = item
                        fill(item)
                        window.scrollTo(0, 0)
                      }}
                    >
                      Изменить
                    </Button>
                    {!apiConfigured && member && (
                      <Link to={'/p/demo-' + meetingId + '-' + item.id} state={{ from: path }}>
                        Ссылка исполнителю
                      </Link>
                    )}
                    <Popconfirm
                      title="Удалить решение?"
                      okText="Удалить"
                      cancelText="Отмена"
                      onConfirm={() => remove(item)}
                    >
                      <Button size="small" danger type="text">
                        Удалить
                      </Button>
                    </Popconfirm>
                  </div>
                </article>
              )
            })}
            <Pagination
              hideOnSinglePage
              showSizeChanger={false}
              current={currentPage}
              pageSize={6}
              total={items.length}
              onChange={setPage}
            />
          </section>
        </div>
        <div className="actions">
          <Link to={'/series/' + series.id + '/meetings'}>Назад к встречам</Link>
          <Link to="/series">К списку серий</Link>
        </div>
      </section>
    </PageFrame>
  )
}
