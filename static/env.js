/* ========== 片炉 PianForge · 运行组件自动体检与安装 ========== */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const svg = (name, extra = '') => `<svg class="ic ${extra}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const POLL_MS = 700;
  const state = {
    report: null,
    job: null,
    modalOpen: false,
    pollTimer: null,
    pollFails: 0,
    shownJobId: null,
    shownJobStatus: null,
    booted: false,
    checking: false,
  };

  async function api(path, opts = {}) {
    let res;
    try { res = await fetch(path, opts); }
    catch (e) { throw new Error('无法连接本地服务，请确认片炉仍在运行'); }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      const detail = data && data.detail;
      const msg = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((x) => x.msg || JSON.stringify(x)).join('；') : `请求失败（${res.status}）`;
      throw new Error(msg);
    }
    return data;
  }

  function notify(msg, kind = 'info', ms = 4800) {
    const box = $('#toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.innerHTML = `${svg(kind === 'ok' ? 'check' : kind === 'err' ? 'warn' : 'spark')}<span>${esc(msg)}</span>`;
    box.appendChild(el);
    setTimeout(() => el.remove(), ms);
  }

  const isBusy = (job) => !!job && (job.status === 'queued' || job.status === 'running');
  const isFinished = (job) => !!job && (job.status === 'done' || job.status === 'failed');

  function missingItems(report) {
    return report && Array.isArray(report.items) ? report.items.filter((it) => !it.ok) : [];
  }
  function installableMissing(report) {
    return missingItems(report).filter((it) => it.installable);
  }

  /* ---------- 侧栏入口 ---------- */
  function renderSidebar() {
    const btn = $('#btnEnvironment');
    const badge = $('#envBadge');
    const text = $('#envBadgeText');
    if (!btn || !badge || !text) return;
    badge.classList.remove('checking', 'ok', 'warn', 'installing', 'bad');
    const job = state.job;
    if (isBusy(job)) {
      badge.classList.add('installing');
      text.textContent = `安装中 ${Math.max(0, Math.min(100, Number(job.pct) || 0))}%`;
      btn.title = `正在安装运行组件：${job.stage || '处理中'}（点击查看进度与日志）`;
      return;
    }
    const report = state.report;
    if (!report) {
      badge.classList.add('checking');
      text.textContent = state.checking ? '检查中…' : '尚未检查';
      btn.title = '点击查看运行组件状态';
      return;
    }
    const s = report.summary || {};
    if (report.ready) {
      badge.classList.add('ok');
      text.textContent = '全部就绪';
      btn.title = `全部 ${s.total || 0} 项运行组件已就绪；点击查看详情`;
    } else if (!report.launch_ready) {
      badge.classList.add('bad');
      text.textContent = `启动缺 ${s.required_missing != null ? s.required_missing : s.missing} 项`;
      btn.title = '启动所需的运行组件未就绪，点击查看并安装';
    } else {
      badge.classList.add('warn');
      text.textContent = `缺 ${s.missing || 0} 项`;
      btn.title = `有 ${s.missing || 0} 项运行组件未就绪，点击查看并一键安装`;
    }
  }

  /* ---------- 弹窗静态框架渲染 ---------- */
  function renderSummary(report) {
    const s = report.summary || {};
    const py = report.python || {};
    const cls = report.ready ? 'ok' : (report.launch_ready ? 'warn' : 'bad');
    const iconName = report.ready ? 'check' : (report.launch_ready ? 'warn' : 'warn');
    const title = report.ready ? '全部组件已就绪' : (report.launch_ready ? '可以启动，仍有组件待补全' : '启动所需组件尚未就绪');
    const pyNote = py.ok ? `Python ${esc(py.version)}` : `Python ${esc(py.version)}（需要 ${esc(py.min || '3.11')}+，请先升级 Python）`;
    const sub = `${pyNote} · 已就绪 ${s.ok != null ? s.ok : 0}/${s.total != null ? s.total : 0} 项 · 缺失 ${s.missing != null ? s.missing : 0} 项`;
    return `<div class="env-overview ${cls}">
      <div class="env-overview-main">
        <span class="env-overview-title">${svg(iconName)}<span>${title}</span></span>
        <span class="env-overview-sub">${sub}</span>
      </div>
      <div class="env-overview-meta">模型目录：<b>${esc(report.models_dir || 'models/')}</b><br>检查于 ${esc(report.checked_at || '')}</div>
    </div>`;
  }

  function groupIcon(id) {
    return { core: 'shield', tools: 'film', ai: 'spark', models: 'layers' }[id] || 'layers';
  }

  function renderItem(it) {
    let statusText;
    let statusCls;
    if (it.ok) {
      statusCls = 'ok';
      if (it.kind === 'package') statusText = `已安装${it.version ? ' ' + it.version : ''}`;
      else statusText = '已就绪';
    } else if (it.installable) {
      statusCls = 'miss';
      statusText = '待安装';
    } else {
      statusCls = 'manual';
      statusText = '需手动安装';
    }
    const mark = it.ok ? '✓' : (it.installable ? '↓' : '!');
    let detail = it.detail || '';
    if (it.ok && it.kind === 'tool' && it.version) detail = it.version;
    if (!it.ok && !it.installable && it.error) detail = `${detail} · ${it.error}`;
    const tip = it.path || (it.ok ? '' : it.error || '');
    return `<div class="env-item" data-env-item="${esc(it.id)}" data-env-ok="${it.ok ? '1' : '0'}"${tip ? ` title="${esc(tip)}"` : ''}>
      <span class="env-item-mark ${it.ok ? 'ok' : it.installable ? 'miss' : 'manual'}">${mark}</span>
      <div class="env-item-main">
        <span class="env-item-name">${esc(it.name)}</span>
        <span class="env-item-detail">${esc(detail)}</span>
      </div>
      <span class="env-item-status ${statusCls}" title="${esc(statusText)}">${esc(statusText)}</span>
    </div>`;
  }

  function renderGroups(report) {
    const groups = report.groups || [];
    return groups.map((g) => {
      const pill = g.ok
        ? `<span class="env-pill ok">${svg('check')}已就绪</span>`
        : `<span class="env-pill miss">${svg('warn')}缺 ${g.missing} 项</span>`;
      return `<section class="env-group" data-env-group="${esc(g.id)}">
        <div class="env-group-head">
          <div>
            <div class="env-group-title">${svg(groupIcon(g.id))}<span>${esc(g.title)}</span></div>
            <div class="env-group-desc">${esc(g.description || '')}</div>
          </div>
          ${pill}
        </div>
        <div class="env-items">${(g.items || []).map(renderItem).join('')}</div>
      </section>`;
    }).join('');
  }

  function renderModal() {
    const report = state.report;
    const groups = $('#envGroups');
    const summary = $('#envSummary');
    if (!groups || !summary) return;
    if (!report) {
      summary.innerHTML = `<div class="env-overview"><div class="env-overview-main"><span class="env-overview-title">${svg('refresh')}<span>正在检查运行环境…</span></span><span class="env-overview-sub">读取 Python 组件、FFmpeg 与本地模型状态</span></div></div>`;
      groups.innerHTML = '';
      updateJobUI();
      return;
    }
    summary.innerHTML = renderSummary(report);
    groups.innerHTML = renderGroups(report);
    state.shownJobStatus = null;
    updateJobUI();
  }

  function updateJobUI() {
    const btn = $('#envInstallBtn');
    const recheck = $('#envRecheckBtn');
    const box = $('#envJobBox');
    const stage = $('#envJobStage');
    const pct = $('#envJobPct');
    const bar = $('#envProgressBar');
    const log = $('#envLog');
    const logWrap = $('#envLogWrap');
    const job = state.job;
    const busy = isBusy(job);
    const report = state.report || {};
    const missing = missingItems(report);
    const installable = installableMissing(report);

    if (recheck) {
      recheck.disabled = busy || state.checking;
      recheck.innerHTML = `${state.checking ? '<span class="spin"></span>' : svg('refresh')}<span>${state.checking ? '检查中…' : '重新检查'}</span>`;
    }
    if (btn) {
      btn.disabled = busy || state.checking || installable.length === 0;
      let label;
      if (busy) label = '<span class="spin"></span><span>正在安装…</span>';
      else if (state.checking) label = '<span class="spin"></span><span>检查中…</span>';
      else if (missing.length === 0) label = `${svg('check')}<span>全部组件已就绪</span>`;
      else if (installable.length > 0) label = `${svg('download')}<span>${job && job.status === 'failed' ? '重试安装' : '一键安装缺失组件'}（${installable.length}）</span>`;
      else label = `<span>无可自动安装项</span>`;
      btn.innerHTML = label;
    }
    if (!box || !stage || !pct || !bar) return;
    if (!job) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    box.classList.remove('done', 'failed', 'running');
    box.classList.add(job.status === 'done' ? 'done' : job.status === 'failed' ? 'failed' : 'running');
    const spin = busy ? '<span class="spin"></span>' : (job.status === 'done' ? `${svg('check')}` : `${svg('warn')}`);
    stage.className = `env-job-stage ${job.status === 'done' ? 'done' : job.status === 'failed' ? 'failed' : ''}`;
    stage.innerHTML = `${spin}<span>${esc(job.stage || (busy ? '正在安装…' : job.status === 'done' ? '安装完成' : '安装失败'))}</span>`;
    pct.textContent = `${Math.max(0, Math.min(100, Number(job.pct) || 0))}%`;
    bar.style.width = `${Math.max(0, Math.min(100, Number(job.pct) || 0))}%`;
    const changed = state.shownJobId !== job.id || state.shownJobStatus !== job.status;
    if (changed) {
      state.shownJobId = job.id;
      state.shownJobStatus = job.status;
      if (logWrap) logWrap.open = true;
    }
    if (log) {
      const text = (job.logs || []).join('\n');
      log.textContent = text || (busy ? '正在准备安装任务…' : '本次任务没有日志输出。');
      if (busy) log.scrollTop = log.scrollHeight;
      if (logWrap) logWrap.classList.toggle('hidden', !text && busy);
    }
  }

  function openModal() {
    const modal = $('#envModal');
    if (!modal) return;
    state.modalOpen = true;
    modal.classList.remove('hidden');
    document.body.classList.add('env-modal-open');
    renderModal();
    setTimeout(() => { const close = $('#envCloseBtn'); if (close) close.focus(); }, 30);
  }

  function closeModal() {
    const modal = $('#envModal');
    if (!modal) return;
    state.modalOpen = false;
    modal.classList.add('hidden');
    document.body.classList.remove('env-modal-open');
    const btn = $('#btnEnvironment');
    if (btn) btn.focus();
  }

  /* ---------- 数据与轮询 ---------- */
  async function loadEnvironment(keepJob = true) {
    const report = await api('/api/environment');
    state.report = report;
    if (report.active_job) state.job = report.active_job;
    else if (!keepJob) state.job = null;
    renderSidebar();
    if (state.modalOpen) renderModal();
    if (isBusy(state.job)) ensurePolling();
    return report;
  }

  function ensurePolling() {
    if (state.pollTimer || !isBusy(state.job)) return;
    const tick = async () => {
      state.pollTimer = null;
      const current = state.job;
      if (!current || !isBusy(current)) return;
      try {
        const data = await api(`/api/environment/jobs/${encodeURIComponent(current.id)}`);
        state.pollFails = 0;
        state.job = data.job;
        renderSidebar();
        updateJobUI();
        if (isBusy(state.job)) {
          state.pollTimer = setTimeout(tick, POLL_MS);
        } else {
          const ok = state.job && state.job.status === 'done';
          notify(ok ? '运行组件已全部就绪，可以开始使用了。' : '安装结束，但仍有组件未就绪；请查看安装日志。', ok ? 'ok' : 'err', 5600);
          await loadEnvironment(true).catch(() => {});
          renderModal();
        }
      } catch (e) {
        state.pollFails += 1;
        if (state.pollFails >= 5) {
          state.job = Object.assign({}, state.job, {
            status: 'failed', stage: '无法获取安装进度', error: e.message || String(e), pct: state.job.pct || 0,
            logs: (state.job.logs || []).concat([`[client] ${e.message || e}`]),
          });
          state.pollFails = 0;
          renderSidebar();
          updateJobUI();
          notify('无法获取安装进度，请点击「重新检查」查看最新状态。', 'err');
          return;
        }
        state.pollTimer = setTimeout(tick, 1400);
      }
    };
    state.pollTimer = setTimeout(tick, 250);
  }

  async function installMissing() {
    if (isBusy(state.job) || state.checking) return;
    const btn = $('#envInstallBtn');
    if (btn) btn.disabled = true;
    try {
      const data = await api('/api/environment/install', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({}),
      });
      state.job = data.job;
      state.shownJobId = null;
      if (!state.modalOpen) openModal(); else renderModal();
      renderSidebar();
      if (isBusy(state.job)) {
        notify('已开始自动安装缺失组件，进度和日志显示在窗口中。', 'info', 3600);
        ensurePolling();
      } else {
        await loadEnvironment(true);
        renderModal();
        notify(data.job && data.job.status === 'done' ? (state.report && state.report.ready ? '全部组件已就绪。' : '没有可自动安装的缺失项，请按提示手动处理。') : '安装任务已结束。', data.job && data.job.status === 'done' && state.report && state.report.ready ? 'ok' : 'info');
      }
    } catch (e) {
      notify(`启动安装失败：${e.message || e}`, 'err', 6000);
      updateJobUI();
    }
  }

  async function recheck() {
    if (isBusy(state.job) || state.checking) return;
    state.checking = true;
    updateJobUI();
    try {
      // 手动复查时丢弃已结束的旧任务；若服务端仍有进行中的任务，loadEnvironment 会自动接回。
      await loadEnvironment(false);
      renderModal();
      const r = state.report;
      notify(r && r.ready ? '重新检查完成：全部组件已就绪。' : `重新检查完成：仍有 ${r && r.summary ? r.summary.missing : '若干'} 项未就绪。`, r && r.ready ? 'ok' : 'info');
    } catch (e) {
      notify(`重新检查失败：${e.message || e}`, 'err', 5600);
    } finally {
      state.checking = false;
      updateJobUI();
    }
  }

  function bind() {
    const modal = $('#envModal');
    $('#btnEnvironment')?.addEventListener('click', openModal);
    $('#envCloseBtn')?.addEventListener('click', closeModal);
    $('#envCloseFootBtn')?.addEventListener('click', closeModal);
    modal?.addEventListener('click', (ev) => {
      if (ev.target && ev.target.closest('[data-env-close]')) closeModal();
    });
    $('#envInstallBtn')?.addEventListener('click', installMissing);
    $('#envRecheckBtn')?.addEventListener('click', recheck);
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && state.modalOpen) closeModal();
    });
  }

  async function boot() {
    if (state.booted) return;
    state.booted = true;
    renderSidebar();
    state.checking = true;
    renderSidebar();
    updateJobUI();
    let report = null;
    try {
      report = await loadEnvironment(true);
    } catch (e) {
      state.report = null;
      state.checking = false;
      const badge = $('#envBadge');
      const text = $('#envBadgeText');
      if (badge) { badge.classList.remove('checking'); badge.classList.add('bad'); }
      if (text) text.textContent = '无法检查';
      const btn = $('#btnEnvironment');
      if (btn) btn.title = '无法读取 /api/environment，请确认本地服务正在运行';
      return;
    }
    state.checking = false;
    renderSidebar();
    if (state.modalOpen) renderModal();
    const needsAttention = (report && report.summary && report.summary.missing > 0) || isBusy(report && report.active_job);
    if (needsAttention) {
      let seen = false;
      try { seen = sessionStorage.getItem('pf_env_autoshown') === '1'; } catch (e) { seen = false; }
      if (!seen || isBusy(report.active_job)) {
        try { sessionStorage.setItem('pf_env_autoshown', '1'); } catch (e) { /* ignore */ }
        openModal();
      }
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => { bind(); boot(); });
  else { bind(); boot(); }
})();
