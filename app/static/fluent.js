/* 各窗口共享外观，独立页和内嵌知识库随主窗口切换。 */
(() => {
  const scheme = matchMedia('(prefers-color-scheme: dark)');
  function updateTheme() {
    let choice = 'auto';
    try { choice = localStorage.getItem('eg2-theme') || choice; } catch {}
    document.documentElement.dataset.theme = choice === 'auto' ? (scheme.matches ? 'dark' : 'light') : choice;
  }
  updateTheme();
  scheme.addEventListener('change', updateTheme);
  window.addEventListener('storage', e => { if (e.key === 'eg2-theme') updateTheme(); });
  document.addEventListener('DOMContentLoaded', () => {
    const tools = document.querySelector('.hdr-links');
    const main = document.querySelector('.layout > main');
    if (main) {
      const measure = () => {
        const top = main.getBoundingClientRect().top + scrollY;
        document.documentElement.style.setProperty('--frame-top', top + 'px');
        window.__fitChatPane?.();
      };
      const resize = new ResizeObserver(measure);
      resize.observe(document.querySelector('body > header'));
      resize.observe(document.getElementById('tabbar'));
      measure();
    }
    document.addEventListener('click', e => {
      if (tools && !tools.contains(e.target)) tools.open = false;
      const example = e.target.closest('.example[data-query]');
      if (example) {
        const input = document.getElementById('q');
        input.value = example.dataset.query;
        input.dispatchEvent(new Event('input', {bubbles:true}));
        input.focus();
        input.select();
      }
    });
    const layers = new Map();
    function syncDialogs() {
      const shown = [...document.querySelectorAll('.modal.show, .coverov.show, #kb-admin-mask, #shares-dlg')].filter(el => el.getClientRects().length);
      for (const [dialog, origin] of [...layers].reverse()) {
        if (shown.includes(dialog)) continue;
        layers.delete(dialog);
        if (origin && origin.isConnected) origin.focus({preventScroll:true});
      }
      for (const dialog of shown) {
        if (layers.has(dialog)) continue;
        layers.set(dialog, document.activeElement);
        dialog.setAttribute('role','dialog');
        dialog.setAttribute('aria-modal','true');
        if (!dialog.hasAttribute('aria-label')) dialog.setAttribute('aria-label',dialog.querySelector('.head b, b')?.textContent || '灵犀');
        dialog.tabIndex = -1;
        dialog.focus({preventScroll:true});
      }
      document.body.classList.toggle('dialog-open', !!layers.size);
    }
    const observer = new MutationObserver(records => {
      if (records.some(r => r.target.matches?.('.modal, .coverov, #kb-admin-mask, #shares-dlg') || r.target === document.body)) syncDialogs();
    });
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['class','style']});
    syncDialogs();
    document.addEventListener('keydown', e => {
      if (e.key === 'Escape' && tools?.open) {
        tools.open = false;
        tools.querySelector('summary').focus();
      }
      const top = [...layers.keys()].at(-1);
      if (!top || e.key !== 'Tab' || document.querySelector('dialog[open]')) return;
      const order = [...top.querySelectorAll('a[href],button,input,textarea,select,iframe,summary,[tabindex]')]
        .filter(el => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length);
      const current = order.indexOf(document.activeElement);
      if (current < 0 || (e.shiftKey ? current === 0 : current === order.length - 1)) {
        e.preventDefault();
        (order[e.shiftKey ? order.length-1 : 0] || top).focus();
      }
    });
  });
})();



/* 用系统模态层承载提示和输入，文字一律按纯文本显示。 */
function lxDialog(title, message, choices, field) {
  return new Promise(resolve => {
    const box = document.createElement('dialog');
    box.className = 'lx-dialog';
    box.setAttribute('aria-label', title);
    const heading = document.createElement('h2');
    heading.textContent = title;
    const text = document.createElement('p');
    text.textContent = String(message ?? '');
    box.append(heading, text);
    let input;
    if (field) {
      input = document.createElement('input');
      input.type = field.secret ? 'password' : 'text';
      input.autocomplete = field.secret ? 'new-password' : 'off';
      input.value = field.value || '';
      input.setAttribute('aria-label', text.textContent);
      input.addEventListener('keydown', ev => {
        if (ev.key === 'Enter' && !ev.isComposing && ev.keyCode !== 229) box.close('ok');
      });
      box.appendChild(input);
    }
    const footer = document.createElement('footer');
    for (const [label, result] of choices) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      if (footer.childElementCount) button.className = 'ghost';
      button.onclick = () => box.close(result);
      footer.appendChild(button);
    }
    box.appendChild(footer);
    box.addEventListener('close', () => {
      const value = input ? (box.returnValue === 'ok' ? input.value : null) : box.returnValue;
      box.remove();
      resolve(value);
    }, {once:true});
    document.body.appendChild(box);
    box.showModal();
    (input || footer.lastElementChild).focus();
    if (input) input.select();
  });
}
function lxNotice(message) {
  return lxDialog('灵犀', message, [['知道了','ok']]);
}
async function lxConfirm(message) {
  return await lxDialog('确认操作', message, [['确定','ok'],['取消','']]) === 'ok';
}
function lxPrompt(message, value, secret = false) {
  return lxDialog(secret ? '重置密码' : '人物与照片', message, [['确定','ok'],['取消','']], {value,secret});
}
