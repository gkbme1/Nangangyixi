import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App'
import { loadSteps } from './lib/steps'

const render = () => createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </StrictMode>,
)

// 先取步序显示名再渲染；取不到时仍打开页面（显示内部代码）
loadSteps().catch((e) => console.error(e)).finally(render)
