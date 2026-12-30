import { useEffect, useRef, useState } from 'react'
import { Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import OntologyPage from './pages/Ontology'
import BatchesPage from './pages/Batches'
import BatchDetailPage from './pages/BatchDetail'
import ComparePage from './pages/Compare'
import ExperiencesPage from './pages/Experiences'
import MechanismsPage from './pages/Mechanisms'
import ScenesPage from './pages/Scenes'
import OnlineStartPage from './pages/OnlineStart'
import NavigatePage from './pages/Navigate'
import DcsPage from './pages/Dcs'
import { ConnBar, LoginPage, WaitPage } from './components/ConnBar'
import { AiDialog } from './components/AiSettings'
import { useConn } from './lib/conn'

/** 设置：不是每天要用的都在这里 */
function SettingsMenu({ admin, onAi }: { admin: boolean; onAi: () => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const out = (e: Event) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', out); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc) }
  }, [open])
  const close = () => setOpen(false)
  return <div className="menu" ref={ref}>
    <button className="top-btn" aria-expanded={open} onClick={() => setOpen(!open)}>设置</button>
    {open && <div className="menu-list">
      <Link to="/experiences?setup=apply" onClick={close}>提取设置</Link>
      {admin && <button onClick={() => { close(); onAi() }}>AI 设置</button>}
      <Link to="/ontology" onClick={close}>本体浏览</Link>
      <Link to="/mechanisms" onClick={close}>策略与机制</Link>
    </div>}
  </div>
}

export default function App() {
  const loc = useLocation()
  const { phase, me } = useConn()
  const [aiOpen, setAiOpen] = useState(false)
  const on = (...ps: string[]) => () => (ps.some((p) => loc.pathname.startsWith(p)) ? 'active' : '')
  if (phase === 'login') return <LoginPage />
  if (phase !== 'ready') return <WaitPage />
  if (loc.pathname.startsWith('/dcs/')) {
    return <><ConnBar /><Routes><Route path="/dcs/:id" element={<DcsPage />} /></Routes></>   // 独立页面，扮演 DCS
  }
  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">投料导航 Demo</span>
        <NavLink to="/batches" className={on('/batches', '/compare')}>历史批次</NavLink>
        <NavLink to="/experiences" className={on('/experiences', '/scenes')}>经验库</NavLink>
        <NavLink to="/online" className={on('/online')}>在线导航</NavLink>
        <span className="spacer" />
        <SettingsMenu admin={!!me?.can_admin} onAi={() => setAiOpen(true)} />
      </header>
      {aiOpen && <AiDialog onClose={() => setAiOpen(false)} />}
      <ConnBar />
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/batches" replace />} />
          <Route path="/ontology" element={<OntologyPage />} />
          <Route path="/mechanisms" element={<MechanismsPage />} />
          <Route path="/batches" element={<BatchesPage />} />
          <Route path="/batches/:id" element={<BatchDetailPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/experiences" element={<ExperiencesPage />} />
          <Route path="/scenes" element={<ScenesPage />} />
          <Route path="/online" element={<OnlineStartPage />} />
          <Route path="/online/:id" element={<NavigatePage />} />
        </Routes>
      </main>
    </div>
  )
}
