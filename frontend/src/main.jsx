import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App.jsx'
import AuthProvider from './auth/AuthProvider.jsx'
import BackendWakeProvider from './components/BackendWakeProvider.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <BackendWakeProvider>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BackendWakeProvider>
    </BrowserRouter>
  </StrictMode>,
)
