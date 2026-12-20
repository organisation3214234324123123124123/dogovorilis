import { useState } from 'react'
import { Alert, Button, Checkbox, Form, Input } from 'antd'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import { apiClient, apiConfigured, getApiError, login } from '../data/api'
import { demoUser } from '../data/demoData'
import { useAppDispatch } from '../hooks/redux'
import { signIn } from '../redux/authSlice'
import styles from './LoginPage.module.css'

const titles = {
  login: 'Войти',
  register: 'Зарегистрироваться',
  recover: 'Восстановить пароль',
  reset: 'Сохранить новый пароль',
}
type Mode = keyof typeof titles
type Fields = { email: string; password: string; name: string; consent: boolean }

export default function LoginPage() {
  const [params] = useSearchParams()
  const token = params.get('token')
  const [mode, setMode] = useState<Mode>(token ? 'reset' : 'login')
  const [show, setShow] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const location = useLocation()
  const [info, setInfo] = useState<string>(location.state?.info || '')

  function changeMode(next: Mode, note = '') {
    setMode(next)
    setError('')
    setInfo(note)
    setShow(false)
  }

  async function submit(values: Fields) {
    setError('')
    setPending(true)
    try {
      if (mode !== 'login' && !apiConfigured) {
        changeMode(
          'login',
          'Для управления аккаунтом нужен сервер. Для демонстрации уже заполнены e-mail и пароль.',
        )
        return
      }
      if (mode === 'recover') {
        await apiClient.post('/auth/password-reset', { email: values.email })
        changeMode('login', 'Если адрес зарегистрирован, на него придёт ссылка для восстановления.')
        return
      }
      if (mode === 'reset') {
        await apiClient.post('/auth/password-reset/confirm', { token, new_password: values.password })
        const note = 'Пароль изменён. Войдите с новым паролем.'
        changeMode('login', note)
        navigate('/login', { replace: true, state: { info: note } })
        return
      }
      if (mode === 'register') {
        await apiClient.post('/auth/register', {
          full_name: values.name.trim(),
          email: values.email,
          password: values.password,
          pd_consent: values.consent,
        })
        changeMode('login', 'Аккаунт создан. Введите e-mail и пароль.')
        return
      }
      if (!apiConfigured && (values.email !== demoUser.email || values.password !== 'demo1234')) {
        setError('Неверный e-mail или пароль. Для демо используйте lead@example.com и demo1234.')
        return
      }
      const user = apiConfigured ? await login(values.email, values.password) : demoUser
      if (!apiConfigured) {
        try {
          sessionStorage.setItem('demo-session', 'active')
        } catch {
          /* Работа до перезагрузки */
        }
      }
      dispatch(signIn(user))
      navigate(location.state?.from || '/series', { replace: true })
    } catch (reason) {
      setError(getApiError(reason))
    } finally {
      setPending(false)
    }
  }

  return (
    <main className={styles.page}>
      <section className={styles.card}>
        <h1>{titles[mode]}</h1>
        <p className={styles.subtitle}>В рабочее пространство серии встреч</p>
        {info && <Alert type="info" title={info} className={styles.alert} />}
        <Form<Fields>
          key={mode}
          layout="vertical"
          onFinish={submit}
          requiredMark={false}
          initialValues={
            mode === 'login' && !apiConfigured ? { email: demoUser.email, password: 'demo1234' } : {}
          }
        >
          {mode === 'register' && (
            <Form.Item
              name="name"
              label="Имя и фамилия"
              rules={[{ required: true, whitespace: true, message: 'Укажите имя' }]}
            >
              <Input maxLength={200} autoComplete="name" />
            </Form.Item>
          )}
          {mode !== 'reset' && (
            <Form.Item
              label="E-mail"
              name="email"
              rules={[{ required: true, type: 'email', message: 'Введите корректный e-mail' }]}
            >
              <Input autoComplete="username" maxLength={254} />
            </Form.Item>
          )}
          {mode !== 'recover' && (
            <>
              <Form.Item
                label={mode === 'reset' ? 'Новый пароль' : 'Пароль'}
                name="password"
                rules={[
                  { required: true, message: 'Введите пароль' },
                  { min: mode === 'login' ? 1 : 8, message: 'Минимум 8 символов' },
                ]}
              >
                <Input
                  type={show ? 'text' : 'password'}
                  maxLength={128}
                  autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                />
              </Form.Item>
              <div className={styles.passwordLinks}>
                <Checkbox checked={show} onChange={(e) => setShow(e.target.checked)}>
                  Показать пароль
                </Checkbox>
                {mode === 'login' && (
                  <Button type="link" onClick={() => changeMode('recover')}>
                    Забыли пароль?
                  </Button>
                )}
              </div>
            </>
          )}
          {mode === 'register' && (
            <Form.Item
              name="consent"
              valuePropName="checked"
              rules={[
                {
                  validator: (_, value) =>
                    value ? Promise.resolve() : Promise.reject(new Error('Подтвердите согласие')),
                },
              ]}
            >
              <Checkbox>Согласен на обработку персональных данных</Checkbox>
            </Form.Item>
          )}
          {error && <Alert role="alert" type="error" title={error} className={styles.alert} />}
          <Button type="primary" htmlType="submit" loading={pending}>
            {titles[mode]}
          </Button>
        </Form>
        {mode === 'login' ? (
          <Button type="link" onClick={() => changeMode('register')}>
            Нет аккаунта? Зарегистрироваться
          </Button>
        ) : (
          <Button type="link" onClick={() => changeMode('login')}>
            Вернуться ко входу
          </Button>
        )}
        {!apiConfigured && (
          <p className="muted">
            {mode === 'login'
              ? 'Демо / Данные сохраняются в этом браузере.'
              : 'Управление аккаунтом доступно при подключении API.'}
          </p>
        )}
      </section>
    </main>
  )
}
