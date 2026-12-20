import { configureStore } from '@reduxjs/toolkit'
import { apiClient, apiConfigured } from '../data/api'
import authReducer, { signOut } from './authSlice'
import workspaceReducer, { readWorkspace, replaceWorkspace, workspaceKey } from './workspaceSlice'

export const store = configureStore({ reducer: { auth: authReducer, workspace: workspaceReducer } })

if (apiConfigured) {
  apiClient.interceptors.response.use(
    (response) => response,
    (error) => {
      if (error.response?.status === 401 && !error.config?.url?.startsWith('/p/')) store.dispatch(signOut())
      return Promise.reject(error)
    },
  )
} else {
  let last = store.getState().workspace
  function save() {
    try {
      localStorage.setItem(workspaceKey, JSON.stringify(last))
      document.body.removeAttribute('data-storage-error')
    } catch {
      document.body.setAttribute('data-storage-error', 'true')
    }
  }
  save()
  store.subscribe(() => {
    const { workspace } = store.getState()
    if (workspace === last) return
    last = workspace
    save()
  })
  window.addEventListener('storage', (event) => {
    if (event.key !== workspaceKey) return
    // Между записью и доставкой события другая вкладка могла сохранить ещё одну версию.
    let updated
    try {
      updated = readWorkspace(localStorage.getItem(workspaceKey))
    } catch {
      return
    }
    if (updated) {
      last = updated
      store.dispatch(replaceWorkspace(updated))
    }
  })
}

export type RootState = ReturnType<typeof store.getState>
export type AppDispatch = typeof store.dispatch
