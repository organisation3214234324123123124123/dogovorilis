import type { ReactNode } from 'react'
import AppHeader from './AppHeader'
import styles from './PageFrame.module.css'

export default function PageFrame({ children, narrow = false }: { children: ReactNode; narrow?: boolean }) {
  return (
    <div className={styles.frame}>
      <AppHeader />
      <main className={`${styles.main} ${narrow ? styles.narrow : ''}`}>{children}</main>
    </div>
  )
}
