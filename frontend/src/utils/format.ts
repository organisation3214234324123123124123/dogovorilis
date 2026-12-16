import type { MeetingItem, TaskStatus } from '../types/models'
import dayjs from 'dayjs'

export const formatDate = (value?: string) => (value ? dayjs(value).format('D MMMM YYYY') : 'Без срока')
export const formatMeetingDate = (value: string) => dayjs(value).format('D MMMM, HH:mm')
export const itemCount = (n: number) => {
  const form = new Intl.PluralRules('ru').select(n)
  return n + ' ' + (form === 'one' ? 'пункт' : form === 'few' ? 'пункта' : 'пунктов')
}

export function questions(item: MeetingItem): string[] {
  if (item.gaps) return item.gaps.map((gap) => gap.question)
  if (item.gapDismissed || item.status === 'done') return []
  const result: string[] = []
  if (!item.assigneeId) result.push('Кто возьмёт этот пункт?')
  if (!item.dueDate && !item.dueText) result.push('К какому сроку нужен результат?')
  if (!item.doneCriteria) result.push('Как проверить готовность?')
  return result
}

export function getItemStatus(item: MeetingItem) {
  const labels: Record<TaskStatus, { label: string; color: string }> = {
    draft: { label: 'Черновик', color: 'default' },
    pending: { label: 'Ждёт ответа', color: 'warning' },
    accepted: { label: 'Подтверждено', color: 'success' },
    disputed: { label: 'Нужно обсудить', color: 'error' },
    done: { label: 'Выполнено', color: 'success' },
    cancelled: { label: 'Снято', color: 'default' },
  }
  if (item.status === 'done' || item.status === 'disputed' || item.status === 'cancelled')
    return labels[item.status]
  if (questions(item).length) return { label: 'Нужно уточнить', color: 'error' }
  if (item.consentedInMeeting) return { label: 'Согласовано на встрече', color: 'success' }
  return labels[item.status]
}
