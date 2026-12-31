/* 灵犀 4.0 · 分类知识库管理（纯前端，接口见 app/kbapi.py） */
(function () {
  'use strict';

  const $ = (s) => document.querySelector(s);
  const el = (tag, props, kids) => {
    const n = document.createElement(tag);
    Object.assign(n, props || {});
    (kids || []).forEach((k) => n.append(k));
    return n;
  };
  const fmtSize = (b) => (b >= 1048576 ? (b / 1048576).toFixed(2) + ' MB' : (b / 1024).toFixed(0) + ' KB');
  const say = (t) => { $('#msg').textContent = t || ''; };

  async function api(method, path, body) {
    const opt = { method, headers: {} };
    if (body !== undefined) {
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body);
    }
    const r = await fetch(path, opt);
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }
    if (!r.ok) {
      const d = (data && (data.detail || data.detail === 0)) ? data.detail : ('HTTP ' + r.status);
      throw new Error(typeof d === 'string' ? d : JSON.stringify(d));
    }
    return data;
  }

  let current = '';

  async function pollIndex(slug) {
    const line = () => document.getElementById('idx-state');
    for (let i = 0; i < 900; i++) {
      let s = null;
      try { s = await api('GET', `/api/kb/${encodeURIComponent(slug)}/index`); } catch (e) { return; }
      const node = line();
      if (node) {
        const txt = s.running
          ? `${s.phase || '索引中'} 文件 ${s.done || 0}/${s.total || 0} · 片段 ${s.chunks || 0}${s.current ? ' · ' + s.current : ''}`
          : (s.state === 'idle' ? '' : `结束：${s.phase || ''} 文件 ${s.done || 0}/${s.total || 0} · 片段 ${s.chunks || 0}`);
        node.textContent = txt;
      }
      if (!s.running) { await loadList(); return; }
      await new Promise((r) => setTimeout(r, 2000));
    }
  }

  async function loadList() {
    const data = await api('GET', '/api/kb');
    const box = $('#kb-list');
    box.innerHTML = '';
    (data.kbs || []).forEach((kb) => {
      const st = kb.stats || {};
      const off = !!(kb.policy && kb.policy.offline);
      const item = el('div', { className: 'kb' + (kb.slug === current ? ' active' : '') }, [
        el('div', {}, [
          el('b', { textContent: (off ? '🔒 ' : '') + kb.title }),
          el('small', { textContent: `${kb.slug} · ${st.files || 0} 文件 / ${st.chunks || 0} 片段 / ${kb.folder_count || 0} 文件夹` }),
        ]),
        el('span', { className: 'tag', textContent: off ? '不联网' : fmtSize(kb.bytes || 0) }),
      ]);
      item.onclick = () => select(kb.slug);
      box.append(item);
    });
    if (!data.kbs || !data.kbs.length) box.append(el('p', { className: 'muted', textContent: '还没有知识库' }));
  }

  async function select(slug) {
    current = slug;
    await loadList();
    const d = await api('GET', '/api/kb/' + encodeURIComponent(slug));
    const box = $('#detail');
    box.innerHTML = '';

    const title = el('input', { type: 'text', value: d.title, id: 'kb-title', style: 'flex:1' });
    const btnRename = el('button', { textContent: '改名' });
    btnRename.onclick = async () => {
      try {
        await api('PUT', '/api/kb/' + encodeURIComponent(slug), { title: title.value });
        say('已改名');
        await loadList();
        await select(slug);
      } catch (e) { say('改名失败：' + e.message); }
    };
    const btnDel = el('button', { className: 'danger', textContent: '删除这个库' });
    btnDel.onclick = async () => {
      if (!await lxConfirm(`删掉「${d.title}」？库文件会一起删除，主库里的文件夹和文件不动。`)) return;
      try {
        await api('DELETE', '/api/kb/' + encodeURIComponent(slug));
        current = '';
        say('已删除');
        await loadList();
        $('#detail').innerHTML = '<p class="muted">选择知识库，查看文件夹、索引和访问权限。</p>';
      } catch (e) { say('删除失败：' + e.message); }
    };

    box.append(el('div', { className: 'row' }, [title, btnRename, btnDel]));

    const st = d.stats || {};
    box.append(el('p', { className: 'muted', innerHTML:
      `文件 <b>${st.files || 0}</b> · 片段 <b>${st.chunks || 0}</b> · 文件夹 <b>${d.folder_count || 0}</b> · 占用 <b>${fmtSize(d.bytes || 0)}</b> · 维度 <b>${d.dim}</b>` }));

    // 4.0 隐私：🔒 不联网（内容不出本机，只能本地检索查看）
    const pol = d.policy || {};
    const lock = el('input', { type: 'checkbox', id: 'kb-offline' });
    lock.checked = !!pol.offline;
    lock.onchange = async () => {
      try {
        const r = await api('PUT', `/api/kb/${encodeURIComponent(slug)}/policy`,
          { policy: Object.assign({}, pol, { offline: lock.checked }) });
        say(lock.checked ? '已设为「不联网」：问答/联网搜索/外部模型都会拒绝这个库'
                         : '已取消「不联网」');
        await select(slug);
      } catch (e) { lock.checked = !lock.checked; say('设置失败：' + e.message); }
    };
    const lockLabel = el('label', { className: 'muted', style: 'display:flex;gap:6px;align-items:center;margin-top:6px' },
      [lock, el('span', { textContent: '🔒 不联网（存档资料 / 隐私资料）' })]);
    box.append(lockLabel);
    if (pol.offline) {
      box.append(el('p', { className: 'muted', textContent:
        '这个库只在本机检索与查看；用它做问答会被拒绝，也不会发往联网搜索、Dify 或外部模型。拦截记录在 logs/offline-audit.log。' }));
      // 允许作答的模型地址：本机永远放行，其余由用户自己定（支持网段）
      const hosts = (pol.allow_hosts || []).join(', ');
      const hostInput = el('input', { type: 'text', id: 'kb-hosts', value: hosts, style: 'flex:1' });
      const hostSave = el('button', { textContent: '保存地址' });
      hostSave.onclick = async () => {
        try {
          const list = hostInput.value.split(/[,，\s]+/).filter(Boolean);
          await api('PUT', `/api/kb/${encodeURIComponent(slug)}/policy`,
            { policy: Object.assign({}, pol, { offline: true, allow_hosts: list }) });
          say('允许名单已保存：' + (list.join('、') || '（空，只允许本机）'));
          await select(slug);
        } catch (e) { say('保存失败：' + e.message); }
      };
      box.append(el('div', { className: 'row', style: 'margin-top:6px' }, [hostInput, hostSave]));
      box.append(el('p', { className: 'muted', textContent:
        '允许的模型地址：127.0.0.1、192.168.1.10、192.168.1.0/24、10.0.0.0/8、*.lan 都行；本机（loopback）永远放行，公网域名默认拒绝。' }));
    }

    box.append(el('div', { className: 'row', style: 'margin-top:6px' }, [
      (function () {
        const b = el('button', { textContent: '索引这个库' });
        b.onclick = async () => {
          try {
            await api('POST', `/api/kb/${encodeURIComponent(slug)}/index`);
            say('开始索引…（下图刷新进度）');
            pollIndex(slug);
          } catch (e) { say('索引失败：' + e.message); }
        };
        return b;
      })(),
      el('span', { id: 'idx-state', className: 'muted', textContent: '' }),
    ]));

    // ---- 挂载文件夹 ----
    box.append(el('h3', { textContent: '属于这个库的文件夹', style: 'font-size:14px;margin:16px 0 6px' }));
    const table = el('table', {}, [
      el('thead', {}, [el('tr', {}, [
        el('th', { textContent: '挂' }), el('th', { textContent: '文件夹' }),
        el('th', { textContent: '状态' }), el('th', { textContent: '' }),
      ])]),
    ]);
    const tbody = el('tbody');
    table.append(tbody);
    (d.folders || []).forEach((f) => {
      const cb = el('input', { type: 'checkbox', checked: !!f.in_kb });
      cb.onchange = async () => {
        try {
          if (cb.checked) await api('POST', `/api/kb/${encodeURIComponent(slug)}/folders`, { folder_id: f.id });
          else await api('DELETE', `/api/kb/${encodeURIComponent(slug)}/folders/${f.id}`);
          say(cb.checked ? '已挂上，接下来点「索引这个库」' : '已移出');
          await select(slug);
        } catch (e) { cb.checked = !cb.checked; say('操作失败：' + e.message); }
      };
      tbody.append(el('tr', {}, [
        el('td', {}, [cb]),
        el('td', { textContent: f.path }),
        el('td', { className: 'muted', textContent: f.in_kb ? (f.indexed ? '已挂 / 已索引' : '已挂 / 未索引') : '—' }),
        el('td', {}, []),
      ]));
    });
    box.append(table);
    box.append(el('p', { className: 'muted', style: 'font-size:12px', textContent:
      '提示：勾上只是「归到这个库」，还要点上面的「索引这个库」把内容抽进来（重建也点它）。' }));
  }

  $('#btn-new').onclick = async () => {
    const title = ($('#new-title').value || '').trim();
    if (!title) { say('先给知识库起个名字'); return; }
    const slug = (title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')) || ('kb' + Date.now().toString(36));
    try {
      await api('POST', '/api/kb', { slug, title });
      $('#new-title').value = '';
      say('已新建：' + title);
      await loadList();
      await select(slug);
    } catch (e) { say('新建失败：' + e.message); }
  };

  loadList().then(() => {
    const first = document.querySelector('.kb');
    if (first) first.click();
  }).catch((e) => say('加载失败：' + e.message));
})();
