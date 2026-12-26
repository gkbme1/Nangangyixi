import { useEffect, useState } from 'react'
import { Link, NavLink, Route, Routes, useLocation } from 'react-router-dom'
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
import { online } from './api'
import { ConnBar, LoginPage, WaitPage } from './components/ConnBar'
import { AiDialog } from './components/AiSettings'
import { useConn } from './lib/conn'

function Home() {
  const items = [
    { t: '离线', d: '批次总览、详情、跨批次对比、经验库、工况场景', s: '已可用', href: '/batches' },
    { t: '在线', d: '导航、建议卡、约束面板、模拟 DCS、自动演示', s: '已可用', href: '/online' },
    { t: '本体浏览', d: '对象、关系、判据 / 规则 / 经验、版本', s: '已可用', href: '/ontology' },
    { t: '策略与机制', d: '阶段怎么切分、经验怎么提炼、建议怎么选、哪些可以改', s: '只读说明', href: '/mechanisms' },
  ]
  const [live, setLive] = useState<any | null>(null)
  useEffect(() => { online.sessions().then((r) => setLive(r.find((x) => x.live) ?? null)).catch(() => {}) }, [])
  return (
    <div className="home">
      <h2>裂解炉投料导航 Demo</h2>
      <p className="muted">F-001 · 模拟数据 · 按开发说明 v0.2 分步实现</p>
      <div className="tiles">
        {items.map((i) => (
          <a key={i.t} className={`tile ${i.href ? '' : 'disabled'}`} href={`#${i.href}`}>
            <b>{i.t}</b>
            <span>{i.d}</span>
            <small className="muted">{i.s}</small>
          </a>
        ))}
      </div>
      <div className="panel home-live">
        <b>模拟器</b>{' '}
        {live ? <>导航会话 #{live.id}（{live.scenario}，本体 {live.onto_version}）运行中 · <Link to={`/online/${live.id}`}>进入导航</Link> · <a href={`#/dcs/${live.id}`} target={`dcs-${live.id}`}>模拟 DCS 面板</a></>
          : <span className="muted">当前没有运行的导航会话 · <Link to="/online">选择场景启动</Link></span>}
      </div>
    </div>
  )
}

export default function App() {
  const loc = useLocation()
  const { phase, me } = useConn()
  const [aiOpen, setAiOpen] = useState(false)
  if (phase === 'login') return <LoginPage />
  if (phase !== 'ready') return <WaitPage />
  if (loc.pathname.startsWith('/dcs/')) {
    return <><ConnBar /><Routes><Route path="/dcs/:id" element={<DcsPage />} /></Routes></>   // 独立页面，扮演 DCS
  }
  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">投料导航 Demo</span>
        <NavLink to="/" end>首页</NavLink>
        <NavLink to="/batches">批次</NavLink>
        <NavLink to="/compare">对比</NavLink>
        <NavLink to="/experiences">经验库</NavLink>
        <NavLink to="/scenes">工况场景</NavLink>
        <NavLink to="/online">在线</NavLink>
        <NavLink to="/ontology">本体浏览</NavLink>
        <NavLink to="/mechanisms">策略与机制</NavLink>
        <span className="spacer" />
        {me?.can_admin && <button className="top-btn" onClick={() => setAiOpen(true)}>AI 设置</button>}
      </header>
      {aiOpen && <AiDialog onClose={() => setAiOpen(false)} />}
      <ConnBar />
      <main>
        <Routes>
          <Route path="/" element={<Home />} />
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
