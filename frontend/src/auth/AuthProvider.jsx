import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AUTH_EXPIRED_EVENT,
  BACKEND_AWAKE_EVENT,
  apiFetch,
  clearToken,
  getToken,
  saveToken,
} from '../api.js'
import { useBackendWake } from '../hooks/useBackendWake.js'
import { AuthContext } from './AuthContext.js'

function isTransientWakeError(error) {
  const status = error?.status
  return status === 0 || status === 502 || status === 503 || status === 504
}

export default function AuthProvider({ children }) {
  const { triggerWakeCheck } = useBackendWake()
  const [user, setUser] = useState(null)
  // If a token was saved earlier, we don't know who is logged in until /me answers
  const [checking, setChecking] = useState(() => Boolean(getToken()))

  const verifySavedToken = useCallback(() => {
    if (!getToken()) {
      return
    }
    apiFetch('/me')
      .then((profile) => {
        setUser(profile)
        setChecking(false)
      })
      .catch((err) => {
        // Never wipe a valid saved session or redirect to /login on transient wake/gateway errors
        if (getToken() && isTransientWakeError(err)) {
          triggerWakeCheck()
          return
        }
        setUser(null)
        setChecking(false)
      })
  }, [triggerWakeCheck])

  // On initial mount (once BackendWakeProvider confirms /health is 200 OK), restore saved session
  useEffect(() => {
    verifySavedToken()
  }, [verifySavedToken])

  // Retry /me automatically once the server finishes waking from a transient 502/503/504
  useEffect(() => {
    const handleAwake = () => {
      if (getToken() && !user) {
        verifySavedToken()
      }
    }
    window.addEventListener(BACKEND_AWAKE_EVENT, handleAwake)
    return () => window.removeEventListener(BACKEND_AWAKE_EVENT, handleAwake)
  }, [user, verifySavedToken])

  // Any request that comes back 401 means the token has expired: log the user out
  useEffect(() => {
    const handleExpired = () => {
      setUser(null)
      setChecking(false)
    }
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpired)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpired)
  }, [])

  const login = useCallback(async (username, password) => {
    const { access_token } = await apiFetch('/login', {
      method: 'POST',
      form: { username, password },
    })
    saveToken(access_token)
    setUser(await apiFetch('/me'))
  }, [])

  const register = useCallback(
    async ({ username, email, password }) => {
      await apiFetch('/register', {
        method: 'POST',
        body: { username, email, password },
      })
      await login(username, password) // log straight in after creating the account
    },
    [login],
  )

  const logout = useCallback(() => {
    clearToken()
    setUser(null)
  }, [])

  const value = useMemo(
    () => ({ user, checking, login, register, logout }),
    [user, checking, login, register, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
