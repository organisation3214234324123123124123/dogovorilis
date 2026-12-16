import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import type { AuthUser } from '../types/models'

type AuthState = { user: AuthUser | null }
const initialState: AuthState = { user: null }

const authSlice = createSlice({
  name: 'auth',
  initialState,
  reducers: {
    signIn(state, action: PayloadAction<AuthUser>) {
      state.user = action.payload
    },
    signOut(state) {
      state.user = null
    },
  },
})

export const { signIn, signOut } = authSlice.actions
export default authSlice.reducer
