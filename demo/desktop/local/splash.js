window.local.onProgress(({ progress, message }) => {
  document.getElementById('msg').textContent = `${message || '正在初始化'}… ${progress}%`
  document.getElementById('bar').value = progress
  document.getElementById('hint').textContent = '正在准备演示数据，只在首次启动或恢复演示数据时进行'
})
