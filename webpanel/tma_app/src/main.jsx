import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './app'
import './styles.css'

const app = window.Telegram && window.Telegram.WebApp
if (app) {
  app.ready()
  app.expand()
  app.setHeaderColor && app.setHeaderColor('#070912')
  app.setBackgroundColor && app.setBackgroundColor('#070912')
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <App />
  </StrictMode>
)
