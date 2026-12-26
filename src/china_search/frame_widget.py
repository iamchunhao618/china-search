"""ChatGPT's preview and image handoff for Bilibili frame sampling."""

URI = "ui://china-search/bilibili-frames.html"

HTML = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>B 站画面</title>
<style>
  :root { color-scheme: light dark; font: 14px system-ui, sans-serif; }
  body { margin: 0; padding: 12px; }
  #frames { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
  figure { margin: 0; min-width: 0; }
  img { border-radius: 6px; display: block; width: 100%; }
  figcaption { padding: 4px 0; }
  button { font: inherit; min-height: 36px; padding: 5px 12px; cursor: pointer; }
  #status { margin: 8px 0; }
</style>
<div id="frames" aria-label="B 站预览帧"></div>
<p id="status" role="status">正在加载画面…</p>
<button id="analyze" type="button" hidden>让 ChatGPT 分析画面</button>
<script>
  const gallery = document.getElementById('frames');
  const status = document.getElementById('status');
  const analyze = document.getElementById('analyze');
  let files = [];
  let times = [];
  let fileIds = [];

  function render(output, jpegFrames) {
    if (files.length || !output) return;
    if (!Array.isArray(output.frames) || !output.frames.length) {
      status.textContent = '本次未读到可用预览帧。';
      return;
    }
    if (!Array.isArray(jpegFrames) || jpegFrames.length !== output.frames.length) return;
    for (const [offset, frame] of output.frames.entries()) {
      const seconds = Number(frame.seconds);
      const jpeg = jpegFrames[offset];
      if (!Number.isFinite(seconds) || typeof jpeg !== 'string' || jpeg.length > 220000 ||
          !jpeg.startsWith('/9j/')) continue;
      let bytes;
      try { bytes = Uint8Array.from(atob(jpeg), char => char.charCodeAt(0)); }
      catch { continue; }
      const time = String(Math.floor(seconds / 60)).padStart(2, '0') + ':' +
        String(Math.floor(seconds % 60)).padStart(2, '0');
      const file = new File([bytes], 'bilibili-frame-' + seconds + 's.jpg', {type: 'image/jpeg'});
      const figure = document.createElement('figure');
      const image = document.createElement('img');
      image.src = 'data:image/jpeg;base64,' + jpeg;
      image.alt = time + ' 的 B 站预览帧';
      const caption = document.createElement('figcaption');
      caption.textContent = time;
      figure.append(image, caption);
      gallery.append(figure);
      files.push(file);
      times.push(time);
    }
    status.textContent = files.length ? '取自 B 站视频进度条。' : '本次未读到可用预览帧。';
    analyze.hidden = !files.length;
  }

  function readHost() {
    const host = window.openai;
    const envelope = host?.toolResponseMetadata;
    const result = envelope?.mcp_tool_result || envelope?.call_tool_result;
    const meta = result?._meta || envelope?._meta || envelope;
    render(host?.toolOutput || result?.structuredContent, meta?.frames_jpeg);
  }

  window.addEventListener('openai:set_globals', readHost);
  window.addEventListener('message', ({source, data}) => {
    if (source !== window.parent || data?.jsonrpc !== '2.0') return;
    if (data.method === 'ui/notifications/tool-result')
      render(data.params?.structuredContent, data.params?._meta?.frames_jpeg);
    if (data.id === 'initialize-frames' && data.result)
      window.parent.postMessage({jsonrpc: '2.0', method: 'ui/notifications/initialized'}, '*');
  });
  window.parent.postMessage({jsonrpc: '2.0', id: 'initialize-frames', method: 'ui/initialize',
    params: {appInfo: {name: 'China Search 帧预览', version: '1.0.0'},
      appCapabilities: {}, protocolVersion: '2026-01-26'}}, '*');
  readHost();

  analyze.addEventListener('click', async () => {
    const host = window.openai;
    if (!host?.uploadFile || !host.setWidgetState || !host.sendFollowUpMessage) {
      status.textContent = '当前客户端不支持把预览图添加到对话。';
      return;
    }
    analyze.disabled = true;
    status.textContent = '正在把预览图添加到这条对话…';
    try {
      for (let i = fileIds.length; i < files.length; i++) {
        const result = await host.uploadFile(files[i]);
        if (!result?.fileId) throw new Error('未收到附件标识');
        fileIds.push(result.fileId);
      }
      const labels = times.join('、');
      host.setWidgetState({modelContent: 'B 站预览帧按下列时间排序：' + labels, imageIds: fileIds});
      await host.sendFollowUpMessage({prompt: '请分析已附加的 B 站画面。图片按 ' + labels +
        ' 排序。分别说明各帧可见细节，只根据图片下结论。如果没有看到图片，请直接说明。'});
      status.textContent = '已将画面添加到对话。';
    } catch {
      status.textContent = '添加图片失败，可以再试一次。';
      analyze.disabled = false;
    }
  });
</script>
</html>
"""
