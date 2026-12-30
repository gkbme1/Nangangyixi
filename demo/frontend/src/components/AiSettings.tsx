import { useEffect, useState } from 'react'
import { ai, type AiSettings, type DistillSummary } from '../api'
import { Help } from './Help'
import { Modal } from './Review'

const origin = (u: string) => { try { return new URL(u.trim()).origin } catch { return u.trim() } }

/** AI 服务设置。保存后下一次调用即生效；密钥只提交、不回显。 */
export function AiDialog({ onClose, onSaved }: { onClose: () => void; onSaved?: (ai: DistillSummary['ai']) => void }) {
  const [old, setOld] = useState<AiSettings | null>(null)
  const [f, setF] = useState({ enabled: false, base_url: '', model: '', timeout_s: '60', share_stats: false, share_stage: false })
  const [key, setKey] = useState('')
  const [clear, setClear] = useState(false)
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const load = (s: AiSettings) => { setOld(s); setF({ enabled: s.enabled === true, base_url: s.base_url, model: s.model, timeout_s: String(s.timeout_s), share_stats: s.share_stats === true, share_stage: s.share_stage === true }); setKey(''); setClear(false) }
  useEffect(() => { ai.get().then(load).catch((e) => setMsg({ ok: false, text: String(e) })) }, [])

  const edit = (p: Partial<typeof f>) => { setF({ ...f, ...p }); setMsg(null) }
  const input = () => ({ ...f, timeout_s: Number(f.timeout_s), key: key || (clear ? '' : null) })
  const run = async (label: string, go: () => Promise<{ ok: boolean; text: string }>) => {
    setBusy(label); setMsg(null)
    try { setMsg(await go()) } catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : String(e) }) } finally { setBusy('') }
  }
  const has = old && old.key_state !== 'none'
  const moved = !!has && !!old.base_url && !!f.base_url.trim() && origin(f.base_url) !== origin(old.base_url)
  const keyHint = !old ? '' : clear || moved ? '未设置' : {
    saved: '已保存，留空表示不改', env: `取自环境变量 ${old.api_key_env}，填写后以这里为准`, unreadable: '读不出已保存的密钥，请重新填写', none: '服务不需要密钥时留空' }[old.key_state]

  return (
    <Modal title="AI 设置" onClose={onClose}>
      <form className="ai-form" autoComplete="off" onSubmit={(e) => {
        e.preventDefault()
        run('正在保存…', async () => {
          const r = await ai.save(input())
          load(r); onSaved?.(r.ai)
          return { ok: true, text: r.ai.enabled ? '已保存，AI 已开启，立即生效' : '已保存，AI 未开启。总结和规则由系统生成，不受影响' }
        })
      }}>
        <fieldset disabled={!old || !!busy}>
          <label className="check"><input type="checkbox" checked={f.enabled} onChange={(e) => edit({ enabled: e.target.checked })} /> 开启 AI：把改过的总结文字解析成规则<small className="muted">发送：框里的总结文字，问题轮还包括核实原因</small></label>
          <label className="check"><input type="checkbox" checked={f.share_stats} disabled={!f.enabled} onChange={(e) => edit({ share_stats: e.target.checked })} /> 允许 AI 解读做法差异<small className="muted">发送：两组的批次数、每轮幅度和工况范围</small></label>
          <label className="check"><input type="checkbox" checked={f.share_stage} disabled={!f.enabled} onChange={(e) => edit({ share_stage: e.target.checked })} /> 允许 AI 做阶段综合诊断<small className="muted">发送：各批次的工况、做法和结果，各条经验的条件和幅度，以及统计结果</small></label>
          <label htmlFor="ai-url">服务地址</label>
          <input id="ai-url" value={f.base_url} placeholder="如 http://10.0.0.8:8000/v1" onChange={(e) => edit({ base_url: e.target.value })} />
          <label htmlFor="ai-model">模型名</label>
          <input id="ai-model" value={f.model} placeholder="服务提供的模型名" onChange={(e) => edit({ model: e.target.value })} />
          <label htmlFor="ai-key">密钥</label>
          <span className="toolbar small">
            <input id="ai-key" type="password" autoComplete="new-password" value={key} placeholder={keyHint} onChange={(e) => { setKey(e.target.value); setMsg(null) }} />
            {old?.key_state !== 'none' && old?.key_state !== 'env' && !clear && !moved && <button type="button" className="btn small" onClick={() => { setKey(''); setClear(true); setMsg(null) }}>清除密钥</button>}
          </span>
          <label htmlFor="ai-timeout">超时（秒）</label>
          <input id="ai-timeout" type="number" min={5} max={300} value={f.timeout_s} onChange={(e) => edit({ timeout_s: e.target.value })} />
        </fieldset>
        {moved && !key && <p className="warn-text">△ 服务地址换了，原来的密钥不会发给新地址；新服务需要密钥时请重新填写</p>}
        {old?.key_state === 'unreadable' && !key && !clear && !moved && <p className="warn-text">△ 已保存的密钥读不出来（可能换了 Windows 用户），请重新填写</p>}
        <p className="muted">只在点了 AI 按钮时才发送，操作日志、曲线、位号和批次号都不发送。<Help>“AI 解读”“AI 综合诊断”里批次和经验用代号，不含手工填写的文字。测试连接只发一句固定的话。服务要提供 /chat/completions 接口。</Help></p>
        <div className="toolbar small">
          <button className="btn primary" disabled={!old || !!busy}>保存</button>
          <button type="button" className="btn" disabled={!old || !!busy || !f.base_url.trim() || !f.model.trim()}
            onClick={() => run('正在测试…', async () => { const r = await ai.test(input()); return { ok: r.ok, text: r.message } })}>测试连接</button>
          {busy && <span className="muted">{busy}</span>}
        </div>
        {msg && <p className={msg.ok ? 'ok' : 'error'}>{msg.text}</p>}
      </form>
    </Modal>
  )
}
