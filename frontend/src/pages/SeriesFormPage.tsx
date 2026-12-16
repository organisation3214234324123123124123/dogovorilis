import { useState } from 'react'
import { Alert, Button, DatePicker, Form, Input, InputNumber, Popconfirm, Select, Tag } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, useNavigate, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { apiClient, apiConfigured, getApiError, syncMembers, writeSeries } from '../data/api'
import { putSeries } from '../redux/workspaceSlice'
import type { Member, Series, SeriesDraft } from '../types/models'
import styles from './SeriesFormPage.module.css'

type Values = { title: string; timezone: string; durationMinutes: number; nextMeetingAt?: Dayjs }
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
  const all = useAppSelector((state) => state.workspace.series)
  const current = all.find((s) => s.id === seriesId)
  return (
    <PageFrame>
      <div className={styles.grid}>
        <nav className={'panel ' + styles.sidebar}>
          <h3>Серии</h3>
          {all
            .filter((s) => !s.archived || s.id === seriesId)
            .map((s) => (
              <Link key={s.id} to={'/series/' + s.id}>
                <Tag color={s.id === seriesId ? 'processing' : 'default'}>{s.title}</Tag>
              </Link>
            ))}
          <Link to="/series/new">+ Создать серию</Link>
          <Link to="/series">К списку серий</Link>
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
      nextMeetingAt: values.nextMeetingAt?.format('YYYY-MM-DDTHH:mm'),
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
        <div className={styles.members}>
          <p>Участники</p>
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
            <h3>Следующая встреча</h3>
            <Form.Item name="nextMeetingAt" label="Дата и время">
              <DatePicker
                showTime
                format="D MMMM YYYY, HH:mm"
                placeholder="Выбрать дату и время"
                style={{ width: '100%' }}
              />
            </Form.Item>
            <span className="muted">
              Участников — {members.length} / Ссылки формируются при отправке итога
            </span>
          </div>
        )}
      </Form>
      {error && <Alert role="alert" type="error" title={error} />}
      <div className="actions">
        {!series?.archived && (
          <Button type="primary" loading={saving} onClick={() => form.submit()}>
            Сохранить
          </Button>
        )}
        {series && <Button onClick={() => navigate('/series/' + series.id + '/meetings')}>К встречам</Button>}
        {series && (!apiConfigured || !series.archived) && (
          <Popconfirm
            title={series.archived ? 'Восстановить серию?' : 'Архивировать серию?'}
            onConfirm={archive}
          >
            <Button danger={!series.archived}>{series.archived ? 'Восстановить' : 'В архив'}</Button>
          </Popconfirm>
        )}
      </div>
    </section>
  )
}
