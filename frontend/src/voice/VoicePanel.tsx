import { useState } from 'react'
import { Alert, Button, Checkbox, Popconfirm, Segmented, Spin, Tag } from 'antd'
import { AudioOutlined } from '@ant-design/icons'
import { apiConfigured } from '../data/api'
import type { Member } from '../types/models'
import { formatDate } from '../utils/format'
import { limit, type Proposal, type useRecorder } from './useRecorder'
import styles from './VoicePanel.module.css'

type Props = {
  audio: ReturnType<typeof useRecorder>
  members: Member[]
  disabled: boolean
  live: boolean
  onChoose: (proposal: Proposal, save: boolean) => void
}

export default function VoicePanel({ audio, members, disabled, live, onChoose }: Props) {
  const [voice, setVoice] = useState(false)
  const [consent, setConsent] = useState(false)
  const [continuous, setContinuous] = useState(false)
  const { phase, proposal } = audio
  const recording = phase === 'recording' || phase === 'paused'
  const active = phase !== 'idle'
  const assignee = members.find((member) => member.id === proposal?.assignee_id)
  return (
    <div className={styles.wrap}>
      <Segmented block options={['Вручную', 'Голосом']} value={voice ? 'Голосом' : 'Вручную'}
        disabled={active || disabled}
        onChange={(mode) => { setVoice(mode === 'Голосом'); setConsent(false) }} />
      {voice && <section className={styles.box} aria-label="Голосовое решение">
        {!apiConfigured ? <p>Для распознавания нужен сервер. В деморежиме доступен ручной ввод.</p>
          : !live && !active ? <p>Запись доступна только во время встречи.</p>
          : !active ? <>
            <Checkbox checked={continuous} disabled={disabled} onChange={(e) => setContinuous(e.target.checked)}>Записывать встречу</Checkbox>
            <p>{continuous
              ? 'Каждые 55 секунд фрагмент отправляется на ваш сервер. Проверка после остановки, до одного предложения на фрагмент. На стыках возможны короткие пропуски.'
              : 'Запишите одно решение. Через 55 секунд запись завершится и уйдёт на ваш сервер для распознавания.'} Аудио не сохраняется на диск.</p>
            <Checkbox checked={consent} onChange={(e) => setConsent(e.target.checked)}>
              Участники согласны на запись и обработку речи
            </Checkbox>
            <Button type="primary" icon={<AudioOutlined />} disabled={!consent || disabled} onClick={() => audio.start(continuous)}>
              Начать запись
            </Button>
            <small>После проверки решения можно записать следующий фрагмент.</small>
          </> : null}
        {recording && <>
          <div className="actions">
            <Tag color={phase === 'paused' ? 'warning' : 'red'}>{phase === 'paused' ? 'Пауза' : 'Идёт запись'}</Tag>
            <span>00:{String(audio.seconds).padStart(2, '0')} / 00:{limit}</span>
          </div>
          <div className="actions">
            <Button onClick={audio.pause}>{phase === 'paused' ? 'Продолжить' : 'Пауза'}</Button>
            <Button type="primary" onClick={audio.finish}>{continuous ? 'Остановить запись' : 'Завершить и распознать'}</Button>
          </div>
        </>}
        {(phase === 'permission' || phase === 'processing') && <div role="status" className="actions">
          <Spin size="small" />{phase === 'permission' ? 'Разрешите доступ к микрофону' : 'Распознаём речь и выделяем решение…'}
        </div>}
        {continuous && active && <p>Готово предложений — {audio.ready}. В обработке и очереди — {audio.queued} из 4.</p>}
        {audio.notice && audio.notice !== audio.error && <Alert type="warning" title={audio.notice} />}
        {audio.error && !proposal && <Alert type="error" title={audio.error} role="alert" />}
        {proposal && disabled && <p>Завершите правку текущего решения, чтобы перейти к следующему предложению.</p>}
        {proposal && !disabled && <>
          <h3>Проверьте предложение</h3>
          <p className="muted">Распознано · {proposal.transcript}</p>
          <strong>{proposal.text}</strong>
          <p>{assignee?.name || 'Исполнитель не указан'} · {proposal.due_date ? formatDate(proposal.due_date) : 'Срок не указан'}</p>
          {proposal.done_criteria && <p>Готово, когда {proposal.done_criteria}</p>}
          {proposal.manual && <Alert type="warning" title="Проверьте текст и заполните недостающие поля вручную." />}
          <div className="actions">
            <Button type="primary" onClick={() => onChoose(proposal, true)} disabled={disabled || proposal.text.length > 1000}>Принять</Button>
            <Button onClick={() => onChoose(proposal, false)} disabled={disabled}>Изменить</Button>
            <Button onClick={audio.next} disabled={disabled}>Отклонить</Button>
          </div>
        </>}
        {active && !proposal && <div className="actions">
          {phase === 'failed' && audio.queued > 0 && <>
            <Button onClick={() => audio.retry()}>Повторить распознавание</Button>
            <Button onClick={() => audio.retry(true)}>Пропустить фрагмент</Button>
          </>}
          {audio.ready + audio.queued > 0 || recording
            ? <Popconfirm title="Удалить всю запись и непроверенные предложения?" okText="Удалить" cancelText="Оставить" onConfirm={audio.cancel}>
                <Button>Отменить запись</Button>
              </Popconfirm>
            : <Button onClick={audio.cancel}>Отменить</Button>}
        </div>}
      </section>}
    </div>
  )
}
