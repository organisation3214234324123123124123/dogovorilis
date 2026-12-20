import CopyOutcome from '../components/CopyOutcome'
import { useState } from 'react'
import { Alert, Button, Checkbox, Empty, Modal, Tag } from 'antd'
import { Link, Navigate, useNavigate, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { apiClient, apiConfigured, fromItem, getApiError } from '../data/api'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { putItem, sendOutcome } from '../redux/workspaceSlice'
import { formatDate, getItemStatus, itemCount, questions } from '../utils/format'
import type { MeetingItem } from '../types/models'
import styles from './ReviewPage.module.css'

export default function ReviewPage() {
  const { meetingId = '' } = useParams()
  const meeting = useAppSelector((state) => state.workspace.meetings.find((m) => m.id === meetingId))
  const series = useAppSelector((state) => state.workspace.series.find((s) => s.id === meeting?.seriesId))
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [excluded, setExcluded] = useState<string[]>([])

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
  const items = meeting.items
  const gaps = items.filter((item) => questions(item).length)
  const recipients = series.members.filter((person) => !excluded.includes(person.id))
  const agreed = items.filter((item) => item.consentedInMeeting || item.status === 'accepted').length

  async function send() {
    if (sending) return
    setSending(true)
    try {
      if (apiConfigured) await apiClient.post(path + '/send', { confirm_open_gaps: Boolean(gaps.length) })
      else if (!navigator.onLine) throw new Error('Проверьте подключение и повторите отправку.')
      dispatch(sendOutcome({ meetingId, recipientIds: recipients.map((p) => p.id) }))
      navigate(path + '/outcome/success', { replace: true })
    } catch (reason) {
      navigate(path + '/outcome/error', {
        state: { error: getApiError(reason), excluded, confirm: Boolean(gaps.length) },
      })
    } finally {
      setSending(false)
      setConfirmOpen(false)
    }
  }

  async function dismiss(item: MeetingItem) {
    try {
      const gap = item.gaps?.[0]
      if (apiConfigured && !gap) return
      const updated = gap
        ? fromItem((await apiClient.post('/items/' + item.id + '/gaps/' + gap.id + '/dismiss')).data)
        : { ...item, version: item.version + 1, gapDismissed: !item.gapDismissed }
      dispatch(putItem({ meetingId, item: updated }))
    } catch (reason) {
      setError(getApiError(reason))
    }
  }

  return (
    <PageFrame>
      <h1>Проверка перед отправкой</h1>
      <div className={styles.counts}>
        <Tag>{itemCount(items.length)}</Tag>
        <Tag color={gaps.length ? 'error' : 'success'}>Уточнить / {gaps.length}</Tag>
        <Tag color="warning">Ожидают ответа / {items.filter((i) => i.status === 'pending').length}</Tag>
        <Tag color="success">Согласовано / {agreed}</Tag>
      </div>
      <section className="workspace stack">
        {error && <Alert type="error" title={error} />}
        <div className={styles.columns}>
          <section className="panel stack">
            <h3>Решения встречи</h3>
            {!items.length && <Empty description="В этой встрече нет решений" />}
            {[...gaps, ...items.filter((i) => !questions(i).length)].map((item) => {
              const assignee = series.members.find((m) => m.id === item.assigneeId)
              const status = getItemStatus(item)
              const missing = questions(item)
              return (
                <article key={item.id} className={'panel ' + styles.item}>
                  <div className="actions">
                    <p>{item.text}</p>
                    <Tag color={status.color}>{status.label}</Tag>
                  </div>
                  <div className="muted">
                    {assignee?.name || 'Без исполнителя'} /{' '}
                    {item.dueDate ? formatDate(item.dueDate) : item.dueText || 'Срок не указан'}
                  </div>
                  {missing.length > 0 && <p className={styles.missing}>{missing.join(' ')}</p>}
                  <div className="actions">
                    {missing.length > 0 && (
                      <Button onClick={() => navigate(path + '?edit=' + item.id)}>
                        {!item.dueDate ? 'Добавить срок' : 'Уточнить'}
                      </Button>
                    )}
                    {(missing.length > 0 || item.gapDismissed) && (
                      <Button onClick={() => dismiss(item)}>
                        {item.gapDismissed ? 'Вернуть на проверку' : 'Это не пробел'}
                      </Button>
                    )}
                  </div>
                </article>
              )
            })}
          </section>
          <section className="panel stack">
            <h3>Кому уйдёт итог</h3>
            <p className="muted">Исполнители получат ссылку на свои поручения.</p>
            {series.members.map((person) => {
              const count = items.filter((item) => item.assigneeId === person.id).length
              return (
                <Checkbox
                  className={styles.recipient}
                  key={person.id}
                  checked={!excluded.includes(person.id)}
                  disabled={apiConfigured || person.role === 'Ведущий' || sending}
                  onChange={(e) =>
                    setExcluded(
                      e.target.checked ? excluded.filter((id) => id !== person.id) : [...excluded, person.id],
                    )
                  }
                >
                  {person.name} /{' '}
                  {person.role !== 'Ведущий' && count ? 'Ссылка на ' + itemCount(count) : 'Итог встречи'}
                </Checkbox>
              )
            })}
            <p className="muted">
              {apiConfigured
                ? 'Рассылку участникам встречи формирует сервер.'
                : 'Демо / Итог и ссылки будут доступны в этом браузере. Письма не отправляются.'}
            </p>
            {gaps.length > 0 && <p className="muted">Для отправки с пропусками потребуется подтверждение.</p>}
            <div className={'stack ' + styles.preview}>
              <strong>Черновик итога</strong>
              <p className="muted">
                {itemCount(items.length)} / Получателей — {recipients.length}
              </p>
              <CopyOutcome meeting={meeting} series={series} block />
            </div>
            <div className="actions" style={{ justifyContent: 'flex-end' }}>
              <Button onClick={() => navigate(path)}>Вернуться к правкам</Button>
              <Button
                type="primary"
                onClick={() => (gaps.length || !items.length ? setConfirmOpen(true) : void send())}
                loading={sending}
              >
                Разослать итог
              </Button>
            </div>
          </section>
        </div>
      </section>
      <Modal
        title={items.length ? 'Отправить итог с пропусками?' : 'Закрыть встречу без решений?'}
        open={confirmOpen}
        onCancel={() => setConfirmOpen(false)}
        onOk={send}
        okText="Отправить итог"
        cancelText="Вернуться к проверке"
        confirmLoading={sending}
      >
        {items.length ? (
          <>
            <p>Останутся открытые вопросы. Пункты без исполнителя попадут только в общий итог.</p>
            <ul>
              {gaps.map((item) => (
                <li key={item.id}>
                  {item.text} / {questions(item).join(' ')}
                </li>
              ))}
            </ul>
          </>
        ) : (
          'В итог не попадёт ни одного поручения.'
        )}
      </Modal>
    </PageFrame>
  )
}
