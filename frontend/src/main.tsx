import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { installChunkErrorRecovery } from './utils/chunkRecovery'
import './index.css'
import './glass.css'

installChunkErrorRecovery()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
)
