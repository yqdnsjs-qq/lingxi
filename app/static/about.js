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
  let source = false;
  let managed = false;
  let lastCheck = '';
  let lastNotice = '';
  const noticeKey = 'lingxi-update-notice';

  async function notify(result) {
    const id = result.session + '/' + result.latest;
    if (lastNotice === id || result.installing || !auto.checked) return;
    if (document.hidden || document.querySelector('dialog[open]')) {
      setTimeout(() => {
        if (result.latest === latest && !install.disabled) notify(result);
      }, 3000);
      return;
    }
    try { if (localStorage.getItem(noticeKey) === id) return; } catch {}
    lastNotice = id;
    try { localStorage.setItem(noticeKey, id); } catch {}
    const answer = await lxDialog('灵犀 v' + result.latest + ' 已发布',
      '你正在使用 v' + result.current + '。' + (result.reason ||
       '可以在「关于软件」里查看更新。安装时会重启灵犀，请先保存手头的内容。'),
      [['查看更新', 'view'], ['稍后再说', '']]);
    if (answer === 'view') selectTab('about');
  }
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
      lastCheck = result.session + '/' + result.checked;
      latest = result.latest;
      source = !!result.source;
      const date = new Date(result.checked * 1000).toLocaleString('zh-CN', {hour12:false});
      title.textContent = result.available ? '有新版本 v' + latest :
        (latest === result.current ? '已是最新正式版' : '没有更高版本');
      info.textContent = '最新正式版 v' + latest + '  ·  上次检查 ' + date;
      badge.classList.toggle('has-update', result.available);
      if (result.available) {
        get('update-action').hidden = false;
        get('update-note').textContent = result.reason || (source
          ? '当前是源码版：只下载压缩包更新（源码更新包），核对本地改动后合并，不会运行安装程序。遇到无法合并会停止并保留原文件。'
          : '当前是 EXE 安装版：只下载并运行新版安装程序（setup.exe）升级，不做源码合并。请先保存正在编辑的内容。');
        install.hidden = !!result.reason;
        install.disabled = result.installing;
        if (result.installing) title.textContent = '安装程序已启动';
        else if (!force) notify(result);
      }
    } catch (e) {
      title.textContent = '检查未完成';
      info.textContent = '暂时无法获取正式版信息，请检查网络或稍后重试。';
    } finally { checking = button.disabled = false; }
  }

  install.onclick = async () => {
    const target = latest;
    const note = source
      ? '源码版会用压缩包更新：先备份程序，再按版本差异合并本地改动，遇到冲突保留原文件。'
      : 'EXE 安装版会下载并校验新版安装程序，由安装程序备份、停服、覆盖并重启。';
    if (!await lxConfirm('更新到 v' + target + '？' + note + '请先保存正在编辑的内容。')) return;
    checking = button.disabled = install.disabled = true;
    title.textContent = source ? '正在下载压缩包并核对本地改动…' : '正在下载并校验新版安装程序…';
    info.textContent = '网络较慢时这一步可能要几分钟，请保持本页打开。';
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
      title.textContent = '更新未完成';
      info.textContent = e.message || '请查看安装窗口或稍后重试。';
      checking = button.disabled = install.disabled = false;
    }
  };

  const key = 'lingxi-check-updates';
  async function savePreference(enabled) {
    if (managed) {
      const me = await request('/api/auth/status');
      await request('/api/updates/preferences?enabled=' + enabled,
        {method:'POST', headers:{'X-EG2-CSRF':me.csrf}});
    }
    try { localStorage.setItem(key, enabled ? 'on' : 'off'); } catch {}
  }

  auto.onchange = async () => {
    auto.disabled = true;
    try {
      await savePreference(auto.checked);
      if (auto.checked) check(false);
    } catch {
      auto.checked = !auto.checked;
      lxNotice('没能保存自动检查设置，请稍后再试。');
    } finally { auto.disabled = false; }
  };
  button.onclick = () => check(true);

  // 每分钟只读本机已缓存的检查时间。重启服务后，已打开的窗口也能收到提醒。
  let refreshing = false;
  async function refresh() {
    if (refreshing || checking || auto.disabled || document.hidden) return;
    refreshing = true;
    try {
      const state = await request('/api/updates/preferences');
      managed = state.manage;
      if (managed) {
        auto.checked = state.enabled;
      } else {
        try { auto.checked = localStorage.getItem(key) !== 'off'; } catch {}
        auto.closest('.setting-row').querySelector('p').textContent =
          '打开此页面时检查更新，之后每 6 小时检查一次。发现新版时会弹窗提醒你。';
      }
      if (!auto.checked) return;
      if (!lastCheck || (state.checked && state.session + '/' + state.checked !== lastCheck)
          || (!managed && Date.now() / 1000 - state.checked >= 21600)) await check(false);
    } catch { /* 重启期间稍后重试，手动检查仍可使用。 */ }
    finally { refreshing = false; }
  }
  refresh();
  setInterval(refresh, 60000);
  document.addEventListener('visibilitychange', refresh);
})();
