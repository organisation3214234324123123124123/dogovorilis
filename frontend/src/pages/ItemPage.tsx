import { useEffect, useState } from 'react'
import { Alert, Skeleton, Tag } from 'antd'
import { Link, useParams } from 'react-router-dom'
import PageFrame from '../components/PageFrame'
import { getApiError, getItemCard, type ItemCard } from '../data/api'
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
  const [card, setCard] = useState<ItemCard>()
  const [error, setError] = useState('')

  useEffect(() => {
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
        {error ? <Alert type="error" title={error} /> : <Skeleton active />}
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
