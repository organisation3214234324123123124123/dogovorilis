import { useState } from 'react'
import { Button, message } from 'antd'
import { Link, useNavigate } from 'react-router-dom'
import { useAppDispatch, useAppSelector } from '../hooks/redux'
import { apiClient, apiConfigured, getApiError } from '../data/api'
import { signOut } from '../redux/authSlice'
import styles from './AppHeader.module.css'

export default function AppHeader() {
  const user = useAppSelector((state) => state.auth.user)
  const dispatch = useAppDispatch()
  const navigate = useNavigate()
  const [busy, setBusy] = useState(false)
  const [toast, context] = message.useMessage()

  async function logout() {
    setBusy(true)
    try {
      if (apiConfigured) await apiClient.post('/auth/logout')
      else sessionStorage.removeItem('demo-session')
      dispatch(signOut())
      navigate('/login', { replace: true })
    } catch (error) {
      toast.error(getApiError(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <header className={styles.header}>
      {context}
      <Link className={styles.brand} to="/series">
        Договорились
      </Link>
      {!apiConfigured && <span className={styles.demo}>Демо</span>}
      <span className={styles.user}>{user?.name}</span>
      <Button type="text" size="small" onClick={logout} loading={busy}>
        Выйти
      </Button>
    </header>
  )
}
