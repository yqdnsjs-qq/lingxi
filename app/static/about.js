/* 关于软件。关闭自动检查后，手动检查仍然可用。 */
(() => {
  const get = id => document.getElementById(id);
  const title = get('update-title');
  const info = get('update-info');
  const button = get('update-check');
  const install = get('update-install');
  const auto = get('update-auto');
  const badge = get('ver-chip');
  let checking = false;
  let latest = '';
  const version = 'v' + EG2_VER + '  ·  构建于 ' + EG2_BUILD.replace(/-(\d\d:\d\d)$/, ' $1');
  get('about-version').textContent = version;
  get('about-copy').onclick = async function () {
    try {
      await navigator.clipboard.writeText('宇之语 · 灵犀 ' + version);
      this.textContent = '已复制';
      setTimeout(() => { this.textContent = '复制版本信息'; }, 1800);
    } catch { lxNotice('请手动复制版本信息\n' + version); }
  };

  async function request(url, options = {}) {
    const response = await fetch(url, {cache:'no-store', ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '请稍后重试。');
    return data;
  }

  async function check(force) {
    if (checking) return;
    checking = button.disabled = true;
    title.textContent = '正在检查更新…';
    info.textContent = '正在连接 GitHub 原仓库。';
    get('update-action').hidden = true;
    try {
      const result = await request('/api/updates/check' + (force ? '?force=true' : ''));
      latest = result.latest;
      const date = new Date(result.checked * 1000).toLocaleString('zh-CN', {hour12:false});
      title.textContent = result.available ? '有新版本 v' + latest :
        (latest === result.current ? '已是最新正式版' : '没有更高版本');
      info.textContent = '最新正式版 v' + latest + '  ·  上次检查 ' + date;
      badge.classList.toggle('has-update', result.available);
      if (result.available) {
        get('update-action').hidden = false;
        get('update-note').textContent = result.reason || '更新会重启灵犀。请先保存正在编辑的内容。';
        install.hidden = !!result.reason;
        install.disabled = result.installing;
        if (result.installing) title.textContent = '安装程序已启动';
      }
    } catch (e) {
      title.textContent = '检查未完成';
      info.textContent = '暂时无法获取正式版信息，请检查网络或稍后重试。';
    } finally { checking = button.disabled = false; }
  }

  install.onclick = async () => {
    const target = latest;
    if (!await lxConfirm('更新到 v' + target + '？灵犀会下载并校验安装程序，然后重启服务。请先保存正在编辑的内容。')) return;
    checking = button.disabled = install.disabled = true;
    title.textContent = '正在下载并校验安装程序…';
    try {
      const me = await request('/api/auth/status');
      await request('/api/updates/install?version=' + encodeURIComponent(target),
        {method:'POST', headers:{'X-EG2-CSRF':me.csrf}});
      title.textContent = '安装程序已启动';
      info.textContent = '正在等待服务重启，完成后会自动刷新。';
      for (let i = 0; i < 100; i++) {
        await new Promise(resolve => setTimeout(resolve, 2000));
        try {
          const status = await request('/health');
          if (status.version === target) { location.reload(); return; }
        } catch { /* 正在重启 */ }
      }
      info.textContent = '尚未确认安装完成，请查看安装窗口和运行日志。';
      checking = button.disabled = false;
    } catch (e) {
      title.textContent = '未能确认安装状态';
      info.textContent = e.message || '请查看安装窗口或稍后重试。';
      checking = button.disabled = install.disabled = false;
    }
  };

  const key = 'lingxi-check-updates';
  try { auto.checked = localStorage.getItem(key) !== 'off'; } catch {}
  auto.onchange = () => {
    try { localStorage.setItem(key, auto.checked ? 'on' : 'off'); } catch {}
    if (auto.checked) check(false);
  };
  button.onclick = () => check(true);
  if (auto.checked) check(false);
  setInterval(() => { if (auto.checked) check(false); }, 6 * 3600000);
})();
