import dayjs from 'dayjs'
import type { Meeting, Member, Series } from '../types/models'

const date = (days: number) => dayjs().add(days, 'day').format('YYYY-MM-DD')

export const demoUser = { id: 'member-host', name: 'Марина Петрова', email: 'lead@example.com' }
export const demoMembers: Member[] = [
  { ...demoUser, role: 'Ведущий' },
  { id: 'member-ilya', name: 'Илья Смирнов', email: 'ilya@example.com', role: 'Участник' },
  {
    id: 'member-anna',
    name: 'Анна Волкова',
    email: 'anna@example.com',
    role: 'Внешний участник',
    organization: 'Партнёр',
  },
]

export const initialSeries: Series[] = [
  {
    id: 'series-product',
    title: 'Планирование продукта',
    timezone: 'Europe/Moscow',
    durationMinutes: 45,
    members: demoMembers,
    archived: false,
    nextMeetingAt: date(0) + 'T10:00',
  },
  {
    id: 'series-campaign',
    title: 'Запуск кампании',
    timezone: 'Europe/Moscow',
    durationMinutes: 60,
    members: demoMembers.slice(0, 2),
    archived: false,
    nextMeetingAt: date(2) + 'T14:30',
  },
  {
    id: 'series-support',
    title: 'Партнёрский проект',
    timezone: 'Europe/Moscow',
    durationMinutes: 30,
    members: demoMembers,
    archived: false,
    nextMeetingAt: date(8) + 'T12:00',
  },
]

export const initialMeetings: Meeting[] = [
  {
    id: 'meeting-demo',
    seriesId: 'series-product',
    title: 'Планирование продукта',
    startedAt: dayjs().subtract(13, 'minute').toISOString(),
    status: 'live',
    items: [
      {
        id: 'task-3',
        text: 'Сверить запуск с поддержкой',
        assigneeId: 'member-host',
        dueDate: date(2),
        doneCriteria: 'Поддержка подтвердила готовность',
        status: 'accepted',
        consentedInMeeting: true,
        version: 1,
      },
      {
        id: 'task-2',
        text: 'Подготовить FAQ к запуску',
        assigneeId: 'member-ilya',
        dueDate: date(4),
        doneCriteria: 'Согласованный FAQ доступен команде',
        status: 'pending',
        consentedInMeeting: false,
        version: 1,
      },
      {
        id: 'task-1',
        text: 'Собрать обратную связь по пилоту',
        assigneeId: 'member-anna',
        doneCriteria: 'Список замечаний доступен команде',
        status: 'draft',
        consentedInMeeting: false,
        version: 1,
      },
    ],
  },
]
