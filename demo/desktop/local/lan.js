const $ = (id) => document.getElementById(id)
let cur
const draw = () => {
  const port = $('port').value
  $('addr').replaceChildren(...(cur.addresses.length ? cur.addresses : []).map((a) => {
    const url = `http://${a}:${port}`
    const d = document.createElement('div'), c = document.createElement('code'), b = document.createElement('button')
    d.className = 'addr'; c.textContent = url; b.textContent = '复制'
    b.onclick = async () => { await window.local.copy(url); b.textContent = '已复制'; setTimeout(() => { b.textContent = '复制' }, 1500) }
    d.append(c, b)
    return d
  }))
  if (!cur.addresses.length) $('addr').textContent = '本机没有可用的局域网地址'
}
window.local.lanGet().then((s) => {
  cur = s
  $('enabled').checked = s.enabled
  $('port').value = s.port
  $('hint').textContent = (s.passcode ? '已设置口令，留空表示不修改。' : '首次开启须设置口令，至少 6 位。') + '其他电脑用 Chrome 或 Edge 打开下面的地址，输入口令即可使用。'
  draw()
}).catch((e) => { $('err').textContent = e.message; $('save').disabled = true })
$('port').oninput = draw
$('cancel').onclick = () => window.close()
$('save').onclick = async () => {
  $('err').textContent = ''
  $('save').disabled = true
  const r = await window.local.lanSave({ enabled: $('enabled').checked, port: $('port').value, passcode: $('passcode').value })
  $('save').disabled = false
  if (r.error) $('err').textContent = r.error
  else window.close()
}
