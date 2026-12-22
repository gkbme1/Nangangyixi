import { NavLink, Route, Routes } from 'react-router-dom'
import OntologyPage from './pages/Ontology'
import BatchesPage from './pages/Batches'
import BatchDetailPage from './pages/BatchDetail'
import ComparePage from './pages/Compare'
import ExperiencesPage from './pages/Experiences'

function Home() {
  const items = [
    { t: '离线', d: '批次总览、详情、跨批次对比、经验库', s: '已可用', href: '/batches' },
    { t: '在线', d: '导航、建议卡、约束面板、模拟 DCS', s: '步骤 7–8' },
    { t: '本体浏览', d: '对象、关系、判据 / 规则 / 经验、版本', s: '已可用', href: '/ontology' },
  ]
  return (
    <div className="home">
      <h2>裂解炉投料导航 Demo</h2>
      <p className="muted">F-001 · 模拟数据 · 按开发说明 v0.2 分步实现</p>
      <div className="tiles">
        {items.map((i) => (
          <a key={i.t} className={`tile ${i.href ? '' : 'disabled'}`} href={i.href}>
            <b>{i.t}</b>
            <span>{i.d}</span>
            <small className="muted">{i.s}</small>
          </a>
        ))}
      </div>
    </div>
  )
}

export default function App() {
  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">投料导航 Demo</span>
        <NavLink to="/" end>首页</NavLink>
        <NavLink to="/batches">批次</NavLink>
        <NavLink to="/compare">对比</NavLink>
        <NavLink to="/experiences">经验库</NavLink>
        <span className="nav-disabled" title="步骤 7–8">在线</span>
        <NavLink to="/ontology">本体浏览</NavLink>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/ontology" element={<OntologyPage />} />
          <Route path="/batches" element={<BatchesPage />} />
          <Route path="/batches/:id" element={<BatchDetailPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/experiences" element={<ExperiencesPage />} />
        </Routes>
      </main>
    </div>
  )
}
