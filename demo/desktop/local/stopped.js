document.getElementById('restart').onclick = (e) => { e.target.disabled = true; window.local.restart() }
document.getElementById('logs').onclick = () => window.local.openLogs()
