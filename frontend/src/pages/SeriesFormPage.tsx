import { useState } from 'react'
import {
  Alert,
  Button,
  DatePicker,
  Form,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Tag,
  TimePicker,
} from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, useNavigate, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { apiClient, apiConfigured, getApiError, syncMembers, writeSeries } from '../data/api'
import { putSeries } from '../redux/workspaceSlice'
import type { Member, Series, SeriesDraft } from '../types/models'
import styles from './SeriesFormPage.module.css'

type Values = {
  title: string
  timezone: string
  durationMinutes: number
  nextMeetingAt?: Dayjs
  startTime?: Dayjs
}
const zones = [
  'Europe/Moscow',
  'Europe/Kaliningrad',
  'Asia/Yekaterinburg',
  'Asia/Novosibirsk',
  'Asia/Vladivostok',
  'UTC',
]

export default function SeriesFormPage() {
  const { seriesId } = useParams()
  const navigate = useNavigate()
  const all = useAppSelector((state) => state.workspace.series)
  const current = all.find((s) => s.id === seriesId)
  return (
    <PageFrame>
      <div className="pageTitle">
        <h1>
          {seriesId ? 'Настройка серии' : apiConfigured ? 'Создание серии' : 'Создание серии и встречи'}
        </h1>
        <Button onClick={() => navigate('/series')}>Вернуться к сериям</Button>
      </div>
      <div className={styles.grid}>
        <nav className={'panel ' + styles.sidebar}>
          <h3>Серии</h3>
          {!seriesId && <span aria-current="page">Новая серия</span>}
          {all
            .filter((s) => !s.archived || s.id === seriesId)
            .map((s) => (
              <Link key={s.id} aria-current={s.id === seriesId ? 'page' : undefined} to={'/series/' + s.id}>
                {s.title}
              </Link>
            ))}
          {seriesId && (
            <Button block onClick={() => navigate('/series/new')}>
              Создать серию
            </Button>
          )}
        </nav>
        {seriesId && !current ? (
          <Alert type="warning" title="Серия не найдена" />
        ) : (
          <SeriesEditor key={seriesId || 'new'} series={current} />
        )}
      </div>
    </PageFrame>
  )
}

function SeriesEditor({ series }: { series?: Series }) {
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const user = useAppSelector((state) => state.auth.user)!
  const meetings = useAppSelector((state) => state.workspace.meetings)
  const [members, setMembers] = useState<Member[]>(() => {
    // Сервер сам не добавляет ведущего в состав, а без этого ему нельзя назначить задачу.
    const list = series?.members ?? []
    const hasHost = list.some((m) => m.email.toLowerCase() === user.email.toLowerCase())
    return hasHost || series?.archived ? list : [{ ...user, role: 'Ведущий' }, ...list]
  })
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [organization, setOrganization] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [savedId, setSavedId] = useState(series?.id)
  const [form] = Form.useForm<Values>()

  function addMember() {
    const address = email.trim().toLowerCase()
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(address)) return setError('Введите корректный e-mail участника.')
    if (members.some((m) => m.email.toLowerCase() === address)) return setError('Этот участник уже добавлен.')
    setMembers([
      ...members,
      {
        id: crypto.randomUUID(),
        name: name.trim() || address.split('@')[0],
        email: address,
        organization: organization.trim(),
        role: organization.trim() ? 'Внешний участник' : 'Участник',
      },
    ])
    setError('')
    setEmail('')
    setName('')
    setOrganization('')
  }

  async function save(values: Values) {
    if (name || email || organization)
      return setError('Нажмите «Добавить» или очистите поля нового участника.')
    const draft: SeriesDraft = {
      title: values.title.trim(),
      timezone: values.timezone,
      durationMinutes: values.durationMinutes,
      members,
      nextMeetingAt:
        values.nextMeetingAt && values.startTime
          ? values.nextMeetingAt
              .hour(values.startTime.hour())
              .minute(values.startTime.minute())
              .format('YYYY-MM-DDTHH:mm')
          : undefined,
    }
    setSaving(true)
    setError('')
    try {
      const id = apiConfigured ? await writeSeries(draft, savedId) : savedId || crypto.randomUUID()
      setSavedId(id)
      if (apiConfigured) {
        try {
          await syncMembers(id, members, series?.members ?? [], user.email)
        } catch (reason) {
          setError('Серия сохранена. Проверьте участников и повторите сохранение. ' + getApiError(reason))
          return
        }
      } else dispatch(putSeries({ ...series, ...draft, id, archived: false }))
      navigate('/series/' + id + '/meetings')
    } catch (reason) {
      setError(getApiError(reason))
    } finally {
      setSaving(false)
    }
  }

  async function archive() {
    if (!series) return
    try {
      if (apiConfigured) await apiClient.post('/series/' + series.id + '/archive')
      else dispatch(putSeries({ ...series, archived: !series.archived }))
      navigate('/series')
    } catch (reason) {
      setError(getApiError(reason))
    }
  }

  const initialValues = {
    title: series?.title,
    durationMinutes: series?.durationMinutes ?? 45,
    timezone: series?.timezone ?? 'Europe/Moscow',
    startTime: series?.nextMeetingAt ? dayjs(series.nextMeetingAt) : undefined,
    nextMeetingAt: series?.nextMeetingAt ? dayjs(series.nextMeetingAt) : undefined,
  }
  return (
    <section className={'stack panel ' + styles.editor}>
      <h3>{series?.title ?? 'Новая серия'}</h3>
      <Form
        form={form}
        layout="vertical"
        disabled={series?.archived || saving}
        onFinish={save}
        requiredMark={false}
        initialValues={initialValues}
      >
        <Form.Item
          name="title"
          label="Название серии"
          rules={[{ required: true, whitespace: true, message: 'Введите название серии' }]}
        >
          <Input maxLength={200} placeholder="Планирование продукта" />
        </Form.Item>
        <div className={styles.pair}>
          <Form.Item name="timezone" label="Часовой пояс">
            <Select showSearch options={zones.map((value) => ({ value, label: value }))} />
          </Form.Item>
          <Form.Item
            name="durationMinutes"
            label="Длительность, мин"
            rules={[{ required: true, message: 'Укажите от 15 до 240 минут' }]}
          >
            <InputNumber min={15} max={240} precision={0} style={{ width: '100%' }} />
          </Form.Item>
        </div>
        <div className={styles.members}>
          <p>Участники</p>
          <div className="actions">
            {members.map((member) => (
              <div className={styles.member} key={member.id}>
                <div>
                  {member.name}
                  <div className="muted">{member.email}</div>
                </div>
                {member.role === 'Ведущий' ? (
                  <Tag>Ведущий</Tag>
                ) : (
                  <Button
                    size="small"
                    danger
                    type="text"
                    onClick={() => {
                      if (
                        meetings.some(
                          (m) => m.seriesId === series?.id && m.items.some((i) => i.assigneeId === member.id),
                        )
                      ) {
                        setError('Участнику назначены решения. Сначала проверьте его поручения.')
                      } else setMembers(members.filter((m) => m.id !== member.id))
                    }}
                  >
                    Убрать
                  </Button>
                )}
              </div>
            ))}
          </div>
          {!series?.archived && (
            <div className={styles.inputs}>
              <Input
                aria-label="E-mail участника"
                placeholder="E-mail участника"
                maxLength={254}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                onPressEnter={(e) => {
                  e.preventDefault()
                  addMember()
                }}
              />
              <Input
                aria-label="Имя участника"
                placeholder="Имя"
                maxLength={200}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <Input
                aria-label="Организация"
                placeholder="Организация (если внешняя)"
                maxLength={200}
                value={organization}
                onChange={(e) => setOrganization(e.target.value)}
              />
              <Button onClick={addMember}>Добавить</Button>
            </div>
          )}
        </div>
        {!apiConfigured && (
          <div className="panel">
            <h3>{series ? 'Следующая встреча' : 'Первая встреча'}</h3>
            <div className={styles.pair}>
              <Form.Item
                name="nextMeetingAt"
                label="Дата"
                dependencies={['startTime']}
                rules={[
                  ({ getFieldValue }) => ({
                    required: !!getFieldValue('startTime'),
                    message: 'Выберите дату',
                  }),
                ]}
              >
                <DatePicker format="DD.MM.YYYY" placeholder="Выберите дату" style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item
                name="startTime"
                label="Время начала"
                dependencies={['nextMeetingAt']}
                rules={[
                  ({ getFieldValue }) => ({
                    required: !!getFieldValue('nextMeetingAt'),
                    message: 'Выберите время',
                  }),
                ]}
              >
                <TimePicker format="HH:mm" placeholder="Выберите время" style={{ width: '100%' }} />
              </Form.Item>
            </div>
            <span className="muted">
              Участников — {members.length} / Ссылки формируются при отправке итога
            </span>
          </div>
        )}
      </Form>
      {error && <Alert role="alert" type="error" title={error} />}
      <div className="actions" style={{ justifyContent: 'flex-end' }}>
        {series && <Button onClick={() => navigate('/series/' + series.id + '/meetings')}>К встречам</Button>}
        {series && (!apiConfigured || !series.archived) && (
          <Popconfirm
            title={series.archived ? 'Восстановить серию?' : 'Архивировать серию?'}
            onConfirm={archive}
          >
            <Button danger={!series.archived}>{series.archived ? 'Восстановить' : 'В архив'}</Button>
          </Popconfirm>
        )}
        <Button onClick={() => navigate('/series')}>Отмена</Button>
        {!series?.archived && (
          <Button type="primary" loading={saving} onClick={() => form.submit()}>
            {series ? 'Сохранить' : 'Создать серию'}
          </Button>
        )}
      </div>
    </section>
  )
}
