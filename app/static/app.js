// 页面上的小交互，不依赖任何框架。带 data- 开头属性的按钮和表单由这里处理。

// 点按钮：打开弹窗、关闭弹窗、复制、关掉提示
document.addEventListener('click', async (event) => {
  const target = event.target.closest('[data-open], [data-close], [data-dialog], [data-copy], [data-dismiss]');
  document.querySelectorAll('details.menu[open]').forEach((menu) => {
    if (!menu.contains(event.target) || event.target.closest('.menu a, .menu button')) menu.open = false;
  });
  if (!target) {
    // 样本表格里点一行，展开或收起被截断的长文本
    const row = event.target.closest('table.items tbody tr');
    if (row && !String(getSelection())) row.classList.toggle('open');
    return;
  }
  if (target.dataset.open) document.getElementById(target.dataset.open).showModal();
  else if (target.hasAttribute('data-close')) target.closest('dialog').close();
  else if (target.dataset.dialog) openRemote(target.dataset.dialog);
  else if (target.dataset.copy) copy(target);
  else target.parentElement.remove();
});

// 内容要向服务器取的弹窗（编辑样本）
async function openRemote(url) {
  const dialog = document.getElementById('remote');
  const response = await fetch(url, { headers: { 'X-Fetch': '1' } });
  if ((response.headers.get('content-type') || '').includes('json')) {
    const data = await response.json();
    if (data.location) location.assign(data.location); // 登录过期了
    else alert(data.detail);
    return;
  }
  dialog.innerHTML = await response.text();
  dialog.showModal();
}

// 提交表单：出错时原地显示原因，已经填好的内容不会丢
document.addEventListener('submit', async (event) => {
  const form = event.target;
  if (form.method !== 'post') return;
  if (form.dataset.confirm && !confirm(form.dataset.confirm)) {
    event.preventDefault();
    return;
  }
  if ('native' in form.dataset) return;
  event.preventDefault();
  const button = event.submitter;
  const label = button?.textContent;
  if (button) {
    button.disabled = true;
    button.textContent = form.dataset.busy || '处理中…';
  }
  let message = '';
  try {
    const fields = new FormData(form);
    const body = form.enctype === 'multipart/form-data' ? fields : new URLSearchParams(fields);
    const response = await fetch(form.getAttribute('action'), { method: 'POST', body, headers: { 'X-Fetch': '1' } });
    const data = await response.json();
    if (data.location) {
      location.assign(data.location);
      return;
    }
    message = data.detail;
  } catch {
    message = '没有提交成功，可能是网络断了，或者文件太大被拦截，请重试';
  }
  if (button) {
    button.disabled = false;
    button.textContent = label;
  }
  showError(form, message);
});

function showError(form, message) {
  if (!form.querySelector('label, .drop')) return alert(message); // 只有一个按钮的小表单
  let box = form.querySelector('.form-error');
  if (!box) {
    box = document.createElement('p');
    box.className = 'form-error';
    box.setAttribute('role', 'alert');
    form.querySelector('footer').before(box);
  }
  box.textContent = message;
  box.scrollIntoView({ block: 'nearest' });
}

document.addEventListener('change', (event) => {
  const input = event.target;
  if ('autosubmit' in input.dataset) input.form.submit();
  if (input.type === 'file') showPicked(input);
});

// 选好文件后列出名字和大小，太大的直接提醒
function showPicked(input) {
  const files = [...input.files];
  const total = files.reduce((sum, file) => sum + file.size, 0);
  const limit = Number(input.dataset.maxMb);
  const list = input.parentElement.querySelector('.picked');
  list.replaceChildren(
    ...files.map((file) => {
      const line = document.createElement('li');
      const kb = file.size / 1024;
      line.textContent = `${file.name}（${kb < 1024 ? `${kb.toFixed(1)} KB` : `${(kb / 1024).toFixed(1)} MB`}）`;
      return line;
    }),
  );
  input.setCustomValidity(limit && total > limit * 1024 * 1024 ? `加起来超过 ${limit} MB 了，请压缩或分开上传` : '');
  input.reportValidity();
  const title = input.form.querySelector('[data-from-file]');
  if (title && !title.value && files[0]) title.value = files[0].name.replace(/\.[^.]+$/, '');
}

async function copy(button) {
  const source = document.getElementById(button.dataset.copy);
  if (navigator.clipboard) {
    await navigator.clipboard.writeText(source.textContent);
  } else {
    // 内网用 http 访问时浏览器不提供上面的接口，改用老办法
    getSelection().selectAllChildren(source);
    document.execCommand('copy');
    getSelection().removeAllRanges();
  }
  button.textContent = '已复制';
}

// 成功提示 6 秒后自动消失，出错提示留着
setTimeout(() => document.querySelectorAll('.flash.ok:not(.token)').forEach((flash) => flash.remove()), 6000);
