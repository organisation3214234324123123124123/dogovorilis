import { useState } from 'react'
import { Alert, Button, Checkbox, Popconfirm, Segmented, Spin, Tag } from 'antd'
import { AudioOutlined } from '@ant-design/icons'
import { apiConfigured } from '../data/api'
import type { Member } from '../types/models'
import { formatDate } from '../utils/format'
import { type Proposal, type useRecorder } from './useRecorder'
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
  const { phase, drafts } = audio
  const recording = phase === 'recording' || phase === 'paused'
  const active = phase !== 'idle'
  const name = (id: string | null) => members.find((member) => member.id === id)?.name
  return (
    <div className={styles.wrap}>
      <Segmented block options={['Вручную', 'Голосом']} value={voice ? 'Голосом' : 'Вручную'}
        disabled={active || disabled}
        onChange={(mode) => { setVoice(mode === 'Голосом'); setConsent(false) }} />
      {voice && <section className={styles.box} aria-label="Голосовое решение">
        {!apiConfigured ? <p>Для распознавания нужен сервер. В деморежиме доступен ручной ввод.</p>
          : !live && !active ? <p>Запись доступна только во время встречи.</p>
          : !active ? <>
            <p>Говорите как обычно, хоть всю встречу. Как только в речи прозвучит поручение, здесь появится карточка: примите её одним нажатием, запись при этом продолжится. Аудио не сохраняется на диск.</p>
            <Checkbox checked={consent} onChange={(e) => setConsent(e.target.checked)}>
              Участники согласны на запись и обработку речи
            </Checkbox>
            <Button type="primary" icon={<AudioOutlined />} disabled={!consent || disabled} onClick={() => audio.start()}>
              Начать запись
            </Button>
          </> : null}
        {recording && <div className="actions">
          <Tag color={phase === 'paused' ? 'warning' : 'red'}>{phase === 'paused' ? 'Пауза' : 'Идёт запись'}</Tag>
          <Button onClick={audio.pause}>{phase === 'paused' ? 'Продолжить' : 'Пауза'}</Button>
          <Button onClick={audio.finish}>Остановить запись</Button>
        </div>}
        {(phase === 'permission' || (active && audio.queued > 0)) && <div role="status" className="actions">
          <Spin size="small" />
          {phase === 'permission' ? 'Разрешите доступ к микрофону' : 'Слушаем и ищем поручения…'}
        </div>}
        {audio.notice && audio.notice !== audio.error && <Alert type="warning" title={audio.notice} />}
        {audio.error && !drafts.length && <Alert type="error" title={audio.error} role="alert" />}
        {drafts.length > 0 && disabled && <p>Сохраните или отмените текущее решение, чтобы принять следующую карточку.</p>}
        {drafts.map((proposal, index) => (
          <article key={proposal.text + index} className={styles.card} aria-label="Предложенное поручение">
            <strong>{proposal.text}</strong>
            <span>{name(proposal.assignee_id) || 'Исполнитель не указан'} · {proposal.due_date ? formatDate(proposal.due_date) : 'Срок не указан'}</span>
            {proposal.done_criteria && <span>Готово, когда {proposal.done_criteria}</span>}
            <small>Сказано: {proposal.transcript}</small>
            {proposal.manual && <small>Недостающие поля можно заполнить через «Изменить».</small>}
            <div className="actions">
              <Button type="primary" onClick={() => onChoose(proposal, true)} disabled={disabled || proposal.text.length > 1000}>Принять</Button>
              <Button onClick={() => onChoose(proposal, false)} disabled={disabled}>Изменить</Button>
              <Button onClick={() => audio.dismiss(proposal)}>Отклонить</Button>
            </div>
          </article>
        ))}
        {active && <div className="actions">
          {phase === 'failed' && audio.queued > 0 && <>
            <Button onClick={() => audio.retry()}>Повторить распознавание</Button>
            <Button onClick={() => audio.retry(true)}>Пропустить фрагмент</Button>
          </>}
          {drafts.length + audio.queued > 0 || recording
            ? <Popconfirm title="Остановить запись и удалить непринятые карточки?" okText="Удалить" cancelText="Оставить" onConfirm={audio.cancel}>
                <Button danger>Отменить запись</Button>
              </Popconfirm>
            : <Button onClick={audio.cancel}>Закрыть</Button>}
        </div>}
      </section>}
    </div>
  )
}
