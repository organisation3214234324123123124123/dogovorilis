import { useEffect, useState } from 'react'
import { Alert, Skeleton, Tag } from 'antd'
import { Link, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { apiConfigured, getApiError, getItemCard, type ItemCard } from '../data/api'
import { useAppSelector } from '../hooks/redux'
import { formatDate, getItemStatus } from '../utils/format'

const answers: Record<string, string> = {
  accept: 'Принял поручение',
  reschedule: 'Перенёс срок',
  not_mine: 'Ответил: «Это не моё»',
  done: 'Отметил выполнение',
}

// Страница пункта, на которую ведёт письмо ведущему об ответе исполнителя.
export default function ItemPage() {
  const { itemId = '' } = useParams()
  const [remote, setCard] = useState<ItemCard>()
  const meeting = useAppSelector((s) =>
    s.workspace.meetings.find((m) => m.items.some((i) => i.id === itemId)),
  )
  const series = useAppSelector((s) => s.workspace.series.find((entry) => entry.id === meeting?.seriesId))
  const item = meeting?.items.find((i) => i.id === itemId)
  const card: ItemCard | undefined = apiConfigured
    ? remote
    : meeting && series && item
      ? {
          item,
          meetingId: meeting.id,
          seriesTitle: series.title,
          assigneeName: series.members.find((member) => member.id === item.assigneeId)?.name,
        }
      : undefined
  const [error, setError] = useState('')

  useEffect(() => {
    if (!apiConfigured) return
    let active = true
    setCard(undefined)
    setError('')
    getItemCard(itemId)
      .then((value) => {
        if (active) setCard(value)
      })
      .catch((reason) => {
        if (active) setError(getApiError(reason))
      })
    return () => {
      active = false
    }
  }, [itemId])

  if (!card)
    return (
      <PageFrame>
        {error || !apiConfigured ? (
          <Alert type="error" title={error || 'Решение не найдено'} />
        ) : (
          <Skeleton active />
        )}
        <Link to="/series">К списку серий</Link>
      </PageFrame>
    )
  const status = getItemStatus(card.item)
  return (
    <PageFrame>
      <section className="panel stack">
        <h1>{card.item.text}</h1>
        <div>
          <Tag color={status.color}>{status.label}</Tag>
        </div>
        <p className="muted">{card.seriesTitle}</p>
        <p>
          {card.assigneeName || 'Без исполнителя'} / {formatDate(card.item.dueDate)}
        </p>
        {card.item.doneCriteria && <p>Готово, когда / {card.item.doneCriteria}</p>}
        {card.response && (
          <Alert
            type="info"
            title={[answers[card.response.kind], card.response.dueDate && formatDate(card.response.dueDate)]
              .filter(Boolean)
              .join(': ')}
            description={card.response.comment}
          />
        )}
        <div className="actions">
          <Link to={'/meetings/' + card.meetingId}>Открыть встречу</Link>
          <Link to="/series">К списку серий</Link>
        </div>
      </section>
    </PageFrame>
  )
}
