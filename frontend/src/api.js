// Every request to the FastAPI backend goes through apiFetch, so the login token,
// JSON handling and error messages are dealt with in one place.

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api'
const TOKEN_KEY = 'uor_hedge_token'

// Fired when the backend rejects the saved token (e.g. it expired), so the app can log the user out
export const AUTH_EXPIRED_EVENT = 'auth:expired'
// Fired when a gateway 502/503/504 indicates Render is waking up or restarting mid-session
export const BACKEND_SLEEP_EVENT = 'backend:sleep'
// Fired once GET /health confirms the backend is awake
export const BACKEND_AWAKE_EVENT = 'backend:awake'

export function getToken() {
  return localStorage.getItem(TOKEN_KEY)
}

export function saveToken(token) {
  localStorage.setItem(TOKEN_KEY, token)
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY)
}

// An error from the backend, carrying the HTTP status and FastAPI's message
export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

export async function apiFetch(path, { method = 'GET', body, form } = {}) {
  const headers = {}
  const token = getToken()
  if (token) {
    headers.Authorization = `Bearer ${token}`
  }

  let requestBody
  if (form) {
    requestBody = new URLSearchParams(form) // /login expects form fields, not JSON
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    requestBody = JSON.stringify(body)
  }

  let response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, { method, headers, body: requestBody })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Is the backend running?')
  }

  const data = await response.json().catch(() => null)

  if (!response.ok) {
    if (response.status === 401 && token) {
      clearToken() // only an explicit 401 clears the saved token
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    } else if (response.status === 502 || response.status === 503 || response.status === 504) {
      window.dispatchEvent(new Event(BACKEND_SLEEP_EVENT))
    }
    throw new ApiError(response.status, errorMessage(data, response.status))
  }
  return data
}

function errorMessage(data, status) {
  const detail = data?.detail
  if (typeof detail === 'string') {
    return detail // HTTPException(detail="...")
  }
  if (Array.isArray(detail)) {
    return detail.map((error) => error.msg).join('; ') // 422 validation errors
  }
  if (status >= 500) {
    return 'The server is not responding right now. Please try again shortly.'
  }
  return `Request failed (${status})`
}