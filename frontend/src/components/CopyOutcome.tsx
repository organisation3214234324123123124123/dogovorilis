import { useState } from 'react'
import { Button } from 'antd'
import type { Meeting, Series } from '../types/models'
import { formatDate, getItemStatus } from '../utils/format'

export default function CopyOutcome({
  meeting,
  series,
  block = false,
}: {
  meeting: Meeting
  series: Series
  block?: boolean
}) {
  const [result, setResult] = useState('')
  async function copy() {
    const lines = meeting.items.map((item, i) => {
      const name = series.members.find((m) => m.id === item.assigneeId)?.name || 'Без исполнителя'
      const due = item.dueDate ? formatDate(item.dueDate) : item.dueText || 'Без срока'
      return [
        i + 1 + '. ' + item.text,
        name + ' / ' + due + ' / ' + getItemStatus(item).label,
        item.doneCriteria,
      ]
        .filter(Boolean)
        .join('\n')
    })
    try {
      await navigator.clipboard.writeText(
        [series.title + ' / ' + formatDate(meeting.startedAt), ...lines].join('\n\n'),
      )
      setResult('Итог скопирован')
    } catch {
      setResult('Не удалось скопировать. Проверьте доступ к буферу обмена.')
    }
  }
  return (
    <>
      <Button block={block} type={block ? 'default' : 'link'} onClick={copy}>
        Скопировать итог
      </Button>
      {result && (
        <span role="status" className="muted">
          {result}
        </span>
      )}
    </>
  )
}
