/* ========== 片炉 PianForge · 前端交互 ========== */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const state = {
    projects: [],
    project: null,
    voices: [],
    recipe: null,
    recipes: {},      // project id -> unsaved recipe draft, kept while switching projects
    activeTab: 'texts',
    jobs: {},         // "pid:an" | "pid:gen" -> job
    jobErrors: {},    // "pid:an" | "pid:gen" -> message
    cutOpen: false,
    view: 'home',
    online: true,
  };
  const cutState = { frame: null, rect: null, t: 2, busy: false, dragging: false, start: null };
  let dragDepth = 0;
  let booted = false;
  const pollTickets = new Set();
  const videoExtRe = /\.(mp4|mov|mkv|avi|webm|m4v|flv)$/i;

  /* ---------- 基础工具 ---------- */
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (name, extra = '') => `<svg class="ic ${extra}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const mediaUrl = (pid, rel) => `/media/${pid}/` + String(rel || '').split('/').map(encodeURIComponent).join('/');
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const isHashName = (s) => /^[a-f0-9]{24,}$/i.test(String(s || ''));
  const prettyName = (p) => {
    if (!p) return '';
    const raw = String(p.name || p.id || '未命名参考片');
    return isHashName(raw) ? `爆款参考 · ${raw.slice(0, 6)}` : raw;
  };
  const fmtDur = (sec) => {
    const s = Math.max(0, Number(sec) || 0);
    if (s < 60) return `${s.toFixed(1)}s`;
    return `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  };
  const fmtClock = (sec) => {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  const fmtT = (t) => `${(Number(t) || 0).toFixed(2)}s`;
  const fmtSize = (bytes) => {
    const b = Number(bytes) || 0;
    if (b >= 1024 * 1024) return `${(b / 1024 / 1024).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(b / 1024))} KB`;
  };
  const fmtDate = (s) => String(s || '').slice(0, 16);
  const jobKey = (pid, kind) => `${pid}:${kind === 'analyze' ? 'an' : 'gen'}`;
  const keyOfJob = (job) => jobKey(job.project_id, job.kind);
  const errorText = (j, fallback = '请求失败') => {
    if (!j) return fallback;
    if (typeof j.detail === 'string') return j.detail;
    if (Array.isArray(j.detail)) return j.detail.map((x) => x.msg || JSON.stringify(x)).join('；');
    return j.message || fallback;
  };

  async function api(path, opts = {}) {
    let res;
    try { res = await fetch(path, opts); }
    catch (e) { throw new Error('无法连接本地服务，请确认片炉仍在运行'); }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) throw new Error(errorText(data, `请求失败（${res.status}）`));
    return data;
  }

  function toast(msg, kind = 'info', ms = 4600) {
    const box = $('#toasts');
    if (!box) return;
    const ic = kind === 'ok' ? 'check' : kind === 'err' ? 'warn' : 'spark';
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.innerHTML = `${icon(ic)}<span>${esc(msg)}</span>`;
    box.appendChild(el);
    setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 260); }, ms);
  }

  // Optional native bridge, absent in regular browsers.
  const desktop = {
    available: () => typeof window.pianforgeDesktop?.request === 'function',
    request: async (action, payload) => {
      if (!desktop.available()) throw new Error('桌面功能暂未连接，请稍后重试。');
      return await window.pianforgeDesktop.request(action, payload);
    },
    paths: async (kind, folder = false) => {
      const result = await desktop.request(folder ? 'pickFolder' : 'pickFiles', {kind});
      return folder
        ? (typeof result?.path === 'string' && result.path ? [result.path] : [])
        : (Array.isArray(result?.paths) ? result.paths.filter(p => typeof p === 'string' && p) : []);
    },
    updateMode: () => document.documentElement.classList.toggle('desktop-mode', desktop.available())
  };
  window.PianforgeDesktopUI = desktop;
  desktop.updateMode();
  window.addEventListener('pianforge-desktop-ready', desktop.updateMode);
  // In the native app every existing output download becomes a Save dialog.
  // Cancel / error never opens a browser or destroys the generated local file.
  document.addEventListener('click', async (event) => {
    if (!desktop.available()) return;
    const link = event.target?.closest?.('a[download]');
    if (!link) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (link.dataset.saving) return;
    try {
      const url = new URL(link.getAttribute('href') || '', window.location.href);
      if (url.origin !== window.location.origin || !/^\/(media|workshop_media)\//.test(url.pathname))
        throw new Error('只允许保存片炉生成的本地文件');
      link.dataset.saving = 'true';
      link.setAttribute('aria-busy', 'true');
      const result = await desktop.request('saveOutput', {url: url.pathname + url.search, name: link.getAttribute('download') || 'pianforge.mp4'});
      if (result?.saved) toast('已保存：' + (result.path || link.getAttribute('download') || '成片'), 'ok', 6000);
    } catch (err) {
      toast('保存失败：' + (err.message || String(err)) + '。请检查目标磁盘空间/权限后重试。', 'err', 8000);
    } finally {
      delete link.dataset.saving;
      link.removeAttribute('aria-busy');
    }
  }, true);
  async function pickLegacyProject(folder = false) {
    if (!desktop.available()) {
      if (!folder) $('#fileRef')?.click();
      return;
    }
    if (pickLegacyProject.busy) return;
    pickLegacyProject.busy = true;
    try {
      const paths = await desktop.paths('video', folder);
      for (const path of paths) await importFromPath(folder, path);
    } catch (err) {
      toast('选择文件失败：' + (err.message || String(err)) + '。请重试。', 'err', 7000);
    } finally { pickLegacyProject.busy = false; }
  }

  function showBusy(title, sub = '') {
    const v = $('#busyVeil'); if (!v) return;
    $('#busyTitle').textContent = title; $('#busySub').textContent = sub;
    v.classList.remove('hidden');
  }
  function hideBusy() { $('#busyVeil')?.classList.add('hidden'); }
  function setEngineStatus(ok) {
    const el = $('#engineStatus'); if (!el) return;
    el.classList.toggle('off', !ok);
    el.innerHTML = `<i class="dot"></i><span>${ok ? '本地引擎就绪 · 拆解与合成在本机' : '无法连接本地引擎'}</span>`;
  }

  const V_STARTER = {
    '倒计时悬念': '给你三秒钟，猜猜看，它到底能撑多久？答案可能和你想的完全不一样。',
    '二选一互动': '只能选一个，左边还是右边？想好了再回答——选错，可就回不来了。',
    '亲情共鸣': '你认真算过吗？那些习以为常的陪伴，其实正在一天天变少。',
    '脑洞整活': '别眨眼，下一秒就要出手了——你能撑到第几秒？我反正是没撑住。',
    '悬念钩子': '别眨眼，接下来这一幕，可能会颠覆你的想象。',
  };
  function starterHook(format) {
    return V_STARTER[format] || V_STARTER['悬念钩子'];
  }

  function buildInitialRecipe(p) {
    const texts = (p.texts || []).slice(0, 12);
    const firstStyle = texts[0]?.style || {};
    return {
      hook: starterHook(p.effects?.format || ''),
      title: '',
      labels: texts.map((t) => t.text || ''),
      background: { kind: 'reference' },
      sprite_ids: (p.sprites || []).map((s) => s.id),
      voice: { provider: 'edge', voice: 'zh-CN-XiaoxiaoNeural', rate: '+10%', pitch: '+0Hz' },
      bgm: { source: p.audio?.bgm_clip ? 'ref' : 'none' },
      sfx: true,
      sync_timing: true,
      duration: Number(p.meta?.duration || 8),
      fill: firstStyle.fill || '#FFD84A',
      stroke: firstStyle.stroke || '#231735',
      seed: '',
      text_size_scale: 1,
      _activeAssetTab: 'ref',
    };
  }

  /* ---------- 启动 ---------- */
  async function boot() {
    if (booted) return;
    booted = true;
    bindStaticEvents();
    renderLoading();
    try {
      const [health, voices, pj] = await Promise.all([api('/api/health'), api('/api/voices'), api('/api/projects')]);
      state.online = true;
      state.voices = voices.voices || [];
      state.projects = pj.projects || [];
      setEngineStatus(!!health.ok);
      renderProjectList();
      const params = new URLSearchParams(location.search);
      if (params.get('workshop') === '1' || (!params.get('p') && window.PFWorkshop)) {
        showWorkshop();
        return;
      }
      let target = params.get('p');
      if (!target || !state.projects.some((p) => p.id === target)) {
        const analyzed = state.projects.find((p) => p.status === 'analyzed');
        target = analyzed ? analyzed.id : null;
      }
      if (target) await selectProject(target);
      else { state.view = 'home'; state.project = null; render(); }
    } catch (e) {
      state.online = false;
      setEngineStatus(false);
      renderProjectList();
      state.view = 'home'; render();
      toast(e.message || '连接本地服务失败', 'err', 7000);
    }
  }

  /* ---------- 素材库列表 ---------- */
  function renderProjectList() {
    const list = $('#projectList'), count = $('#libCount');
    if (!list) return;
    if (count) count.textContent = `${state.projects.length} 条参考片`;
    if (!state.projects.length) {
      list.innerHTML = `<div class="empty-lib">素材库还是空的。<br>导入参考片，或填入本机的视频文件夹路径。</div>`;
      return;
    }
    list.innerHTML = state.projects.map((p) => {
      const running = !!state.jobs[jobKey(p.id, 'analyze')];
      const active = state.view === 'work' && state.project?.id === p.id;
      const dur = Number(p.meta?.duration) || 0;
      const statusHtml = running
        ? `<span class="badge badge-orange"><i class="pulse"></i>拆解中</span>`
        : p.status === 'analyzed'
          ? `<span class="badge badge-green">已拆解</span>`
          : `<span class="badge badge-muted">待拆解</span>`;
      let subExtra = '';
      if (p.status === 'analyzed') {
        subExtra = `${p.texts || 0} 字槽 · ${p.sprites || 0} 图层`;
        if (p.output_count) subExtra += ` · ${p.output_count} 成片`;
      } else if (!running) subExtra = `${fmtDur(dur)} · 等待拆解`;
      else subExtra = '正在读画面、抠图层…';
      const img = p.thumb ? `<img src="${mediaUrl(p.id, p.thumb)}" alt="" loading="lazy">` : '';
      return `<button type="button" class="proj-item ${active ? 'active' : ''}" data-pid="${p.id}" title="${esc(prettyName(p))}">
        <span class="proj-thumb">${img}<span class="proj-dur">${fmtClock(dur)}</span></span>
        <span class="proj-info"><span class="proj-name">${esc(prettyName(p))}</span><span class="proj-sub">${statusHtml}<span>${esc(subExtra)}</span></span></span>
      </button>`;
    }).join('');
  }

  /* ---------- 视图切换 ---------- */
  function renderLoading() {
    const main = $('#main'); if (main) main.innerHTML = `<div class="page-loading"><span class="spinner"></span>正在点燃炉火…</div>`;
  }

  function render() {
    const main = $('#main'); if (!main) return;
    if (state.view === 'workshop' && window.PFWorkshop) window.PFWorkshop.mount(main);
    else if (state.view === 'work' && state.project) renderWork();
    else renderHome();
  }

  async function refreshProjects() {
    try {
      const pj = await api('/api/projects');
      state.projects = pj.projects || [];
      renderProjectList();
    } catch (e) { /* 列表刷新失败不打断当前工作 */ }
  }

  function resetCutState(p) {
    cutState.frame = null; cutState.rect = null; cutState.busy = false; cutState.dragging = false; cutState.start = null;
    cutState.t = p ? Math.round(clamp((Number(p.meta?.duration) || 8) * 0.35, 0.2, 8) * 10) / 10 : 2;
  }

  function showHome() {
    state.view = 'home'; state.project = null; state.recipe = null; state.cutOpen = false;
    renderProjectList(); render();
    const main = $('#main'); if (main) main.scrollTop = 0;
    try { history.replaceState(null, '', location.pathname); } catch (e) {}
  }

  function showWorkshop() {
    if (state.view !== 'workshop' && window.PFWorkshop?.onHide) window.PFWorkshop.onHide();
    state.view = 'workshop'; state.project = null; state.recipe = null; state.cutOpen = false;
    renderProjectList(); render();
    const main = $('#main'); if (main) main.scrollTop = 0;
    try { history.replaceState(null, '', '?workshop=1'); } catch (e) {}
    window.PFWorkshop?.onShow?.();
  }

  async function selectProject(pid) {
    if (state.view === 'workshop' && window.PFWorkshop?.onHide) window.PFWorkshop.onHide();
    state.view = 'work';
    renderLoading();
    try {
      const p = await api(`/api/projects/${pid}`);
      state.project = p;
      if (!state.recipes[p.id]) state.recipes[p.id] = buildInitialRecipe(p);
      state.recipe = state.recipes[p.id];
      state.activeTab = 'texts';
      state.cutOpen = false;
      resetCutState(p);
      render(); renderProjectList();
      const main = $('#main'); if (main) main.scrollTop = 0;
      try { history.replaceState(null, '', `?p=${pid}`); } catch (e) {}
    } catch (e) {
      toast('打开项目失败：' + e.message, 'err');
      showHome();
    }
  }

  async function loadProject(pid, { keepRecipe = false } = {}) {
    try {
      const p = await api(`/api/projects/${pid}`);
      state.project = p;
      state.view = 'work';
      if (!keepRecipe || !state.recipe || !state.recipes[pid]) {
        state.recipe = buildInitialRecipe(p);
        state.recipes[pid] = state.recipe;
        state.activeTab = 'texts';
        state.cutOpen = false;
        resetCutState(p);
      } else state.recipe = state.recipes[pid];
      render(); renderProjectList();
    } catch (e) { toast('刷新项目失败：' + e.message, 'err'); }
  }

  /* ---------- 首页 ---------- */
  function renderHome() {
    const main = $('#main'); if (!main) return;
    const projects = state.projects;
    const analyzed = projects.filter((p) => p.status === 'analyzed');
    const totalOut = projects.reduce((a, p) => a + (p.output_count || 0), 0);
    const featured = analyzed[0] || projects[0] || null;
    const refThumb = featured && featured.thumb ? mediaUrl(featured.id, featured.thumb) : '';
    let afterPoster = '';
    if (featured && featured.status === 'analyzed' && featured.first_output?.poster) afterPoster = mediaUrl(featured.id, featured.first_output.poster);

    const totalSlots = featured?.texts ?? 0;
    const totalSprites = featured?.sprites ?? 0;
    const art = `
      <div class="hero-art">
        <div class="art-glow"></div>
        <span class="art-spark s1">✦</span><span class="art-spark s2">✦</span>
        <div class="art-phone ref">${refThumb ? `<img src="${esc(refThumb)}" alt="参考画面">` : `<div style="width:100%;height:100%;background:linear-gradient(160deg,#34243d,#18121f)"></div>`}<span class="art-label">${icon('film')} 原片</span></div>
        <div class="art-phone after">${afterPoster ? `<img src="${esc(afterPoster)}" alt="新片画面">` : `<div style="width:100%;height:100%;background:linear-gradient(150deg,#4a2a22,#24162b 60%,#14101c)"></div>`}<span class="art-label">${icon('spark')} 重炼新片</span></div>
        <div class="art-chip c1">${icon('scissors')} ${totalSlots ? `拆出 ${totalSlots} 个文字槽` : '自动拆解配方'}</div>
        <div class="art-chip c2">${icon('layers')} ${totalSprites ? `抠出 ${totalSprites} 个图层` : '透明贴纸抠图'}</div>
        <div class="art-chip c3">${icon('mic')} 新口播 · 新音色</div>
        <div class="art-chip c4">${icon('music')} 沿用节奏尾乐</div>
        <div class="art-chip c5">${icon('spark')} 一键重炼</div>
      </div>`;

    const offlineBanner = state.online === false
      ? `<div class="empty-home" style="margin-bottom:18px;border-color:rgba(255,98,111,.35)"><b>${icon('warn')} 暂时连不上本地引擎</b>请确认片炉服务已启动，然后刷新本页。</div>` : '';

    const cards = projects.map((p) => {
      const analyzedP = p.status === 'analyzed';
      const cover = p.thumb ? `<img src="${mediaUrl(p.id, p.thumb)}" alt="" loading="lazy">` : '';
      const badge = analyzedP ? `<span class="badge badge-green">已拆解</span>` : `<span class="badge badge-muted">待拆解</span>`;
      const desc = p.transcript ? `原片口播识别：「${p.transcript}」` : (p.style_label || '导入完成，等待自动拆解。拆开看看它用了什么钩子、贴纸和节奏。');
      const fmt = analyzedP ? (p.format || p.style_label || '已生成配方') : '自动识别文案 / 贴纸 / 口播 / 配乐';
      return `<article class="ref-card">
        <div class="rc-cover">${cover}<div class="rc-badge">${badge}</div><div class="rc-time">${fmtClock(p.meta?.duration)}</div><div class="rc-play">${icon('play')}</div></div>
        <div class="rc-body">
          <div class="rc-title">${esc(prettyName(p))}</div>
          <div class="rc-badges" style="display:flex;gap:5px;flex-wrap:wrap">${analyzedP ? `<span class="badge badge-orange">${esc(fmt)}</span>` : ''}${p.output_count ? `<span class="badge badge-violet">${p.output_count} 条成片</span>` : ''}${analyzedP ? `<span class="badge badge-muted">${p.texts} 字槽 · ${p.sprites} 图层</span>` : ''}</div>
          <p class="rc-desc">${esc(desc)}</p>
          <div class="rc-meta"><span>${p.meta?.width || '?'}×${p.meta?.height || '?'}</span><span>${Number(p.meta?.duration || 0).toFixed(1)}s</span><span>${fmtSize(p.meta?.size)}</span></div>
          <div class="rc-actions"><button type="button" class="btn ${analyzedP ? 'btn-primary' : 'btn-outline'} btn-sm" data-action="open" data-pid="${p.id}">${analyzedP ? '进入工作台' : '去拆解'} ${icon('arrow', 'ic-sm')}</button></div>
        </div>
      </article>`;
    }).join('');

    const featuredAnalyzed = analyzed[0] || null;
    main.innerHTML = `<div class="home">
      ${offlineBanner}
      <section class="hero">
        <div class="hero-copy">
          <span class="eyebrow">${icon('spark')} 本地 AI 爆款拆解 · 一键重炼</span>
          <h1>把一条爆款，<br><em>拆成一炉新片。</em></h1>
          <p class="lead">丢进一条参考片，片炉自动拆出<b>文字槽、透明贴纸、动态轨迹、口播与配乐节奏</b>。换上你的文案、底图、配音和素材，沿用它的爆款骨架，炼出一条属于你的新视频。</p>
          <div class="hero-actions">
            <button type="button" class="btn btn-primary btn-lg" data-action="pick">${icon('upload')} 导入参考片，开炉</button>
            ${featuredAnalyzed ? `<button type="button" class="btn btn-ghost btn-lg" data-action="open" data-pid="${featuredAnalyzed.id}">${icon('play')} 打开已拆解的参考片</button>` : ''}
          </div>
          <div class="trust-row">
            <span>${icon('shield')} 拆解与合成在本机完成</span>
            <span>${icon('mic')} AI 配音由 Edge TTS 提供，需联网</span>
            <span>${icon('folder')} 支持拖入视频 / 本机路径导入</span>
          </div>
        </div>
        ${art}
      </section>

      <section class="home-stats">
        <div class="stat-card">${icon('film')}<div><b>${projects.length}</b><span>素材库参考片</span></div></div>
        <div class="stat-card">${icon('scissors')}<div><b>${analyzed.length}</b><span>已拆出可复用的配方</span></div></div>
        <div class="stat-card">${icon('flame')}<div><b>${totalOut}</b><span>重炼出炉的成片</span></div></div>
      </section>

      <section>
        <div class="home-section-head"><div><h2>素材库</h2><p>每一条参考片，都是一份可以拆开重炼的配方。</p></div><button type="button" class="btn btn-ghost btn-sm" data-action="pick">${icon('plus', 'ic-sm')} 添加参考片</button></div>
        <div class="home-grid">${cards || `<div class="empty-home" style="grid-column:1/-1"><b>还没有参考片</b>点击「导入参考片」选择视频，或把视频文件直接拖到这个窗口。</div>`}</div>
      </section>

      <section class="how">
        <div class="home-section-head"><div><h2>它是怎么炼成的</h2><p>不套模板，拆的是这条片子本身的骨架。</p></div></div>
        <div class="how-grid">
          <div class="how-card"><span class="num">01</span><div class="how-step-ico">${icon('scissors')}</div><h3>拆 <em>ANALYZE</em></h3><p>逐帧看画面节奏，OCR 认出文字槽，差分 + 模板跟踪抓出贴纸与移动轨迹；Whisper 听写口播，再把尾段配乐分离出来。</p></div>
          <div class="how-card"><span class="num">02</span><div class="how-step-ico">${icon('spark')}</div><h3>炼 <em>REMIX</em></h3><p>保留原片的槽位与卡点：换上新钩子文案、AI 配音、新底图，挑选要沿用的贴纸和尾乐，再加上每一下弹出的「啵」声。</p></div>
          <div class="how-card"><span class="num">03</span><div class="how-step-ico">${icon('film')}</div><h3>出 <em>RENDER</em></h3><p>把文字弹性弹出、贴纸轻浮动与漂移轨迹、分层混音全部渲染成一条竖屏新成片，在线预览，一键下载视频与封面。</p></div>
        </div>
      </section>

      <div class="home-foot"><span><b>片炉 PianForge</b> · 把爆款，拆开重炼。</span><span>核心拆解、抠图与合成在本机完成 · AI 配音走 Edge TTS，需要联网 · 音效为合成「啵」声</span></div>
    </div>`;
  }

  /* ---------- 工作台 ---------- */
  function renderWork() {
    const main = $('#main'); if (!main) return;
    const p = state.project;
    if (!p) { showHome(); return; }
    const d = p.meta || {};
    const anKey = jobKey(p.id, 'analyze'), genKey = jobKey(p.id, 'gen');
    const anJob = state.jobs[anKey];
    const genJob = state.jobs[genKey];
    const analyzing = !!anJob;
    const analyzed = p.status === 'analyzed' && !analyzing;
    const anErr = state.jobErrors[anKey] || '';
    const genErr = state.jobErrors[genKey] || '';
    const statusBadge = analyzing
      ? `<span class="badge badge-orange"><i class="pulse"></i>拆解中</span>`
      : analyzed ? `<span class="badge badge-green">已拆解</span>` : `<span class="badge badge-muted">待拆解</span>`;
    const headerActions = `${analyzed ? `<button type="button" class="btn btn-ghost btn-sm" data-action="analyze" title="按当前参考片重新拆解，已有成片会保留">${icon('refresh', 'ic-sm')} 重新拆解</button>` : ''}${!analyzing ? `<button type="button" class="btn btn-danger btn-sm" data-action="delete">${icon('trash', 'ic-sm')} 移除</button>` : ''}`;
    const refSrc = mediaUrl(p.id, p.reference?.file || '');
    const poster = p.thumb ? mediaUrl(p.id, p.thumb) : '';
    const metaChips = `<span class="meta-chip">${icon('film')} <b>${d.width || '?'}×${d.height || '?'}</b></span><span class="meta-chip">${icon('clock')} <b>${Number(d.duration || 0).toFixed(2)}s</b></span><span class="meta-chip">${Number(d.fps || 0).toFixed(0)} fps</span><span class="meta-chip">${fmtSize(d.size)}</span>${d.has_audio ? `<span class="meta-chip">${icon('sound')} 有声</span>` : `<span class="meta-chip">静音素材</span>`}`;

    let analyzeZone = '';
    if (anJob) {
      const pct = clamp(Number(anJob.pct) || 0, 0, 100);
      analyzeZone = `<div class="jobbox" id="analyzeJob">
        <div class="jobbox-top"><b>${icon('refresh', 'ic-sm')} 正在自动拆解参考片…</b><span class="job-pct">${Math.round(pct)}%</span></div>
        <div class="jobbar"><div class="fill" style="width:${pct}%"></div></div>
        <div class="jobmsg">${esc(anJob.stage || '处理中')}${anJob.message ? ' · ' + esc(anJob.message) : ''}</div>
        <div class="jobsteps"><span class="jobstep">逐帧看节奏</span><span class="jobstep">OCR 文字槽</span><span class="jobstep">抠贴纸图层</span><span class="jobstep">听写口播</span><span class="jobstep">分离尾乐</span><span class="jobstep">生成配方</span></div>
        <div class="jobmsg" style="margin-top:9px;color:var(--dim)">全自动拆解大约需要 40–60 秒，请保持本页打开。</div>
      </div>`;
    } else if (!analyzed) {
      analyzeZone = `${anErr ? `<div class="jobbox err"><div class="jobbox-top"><b>${icon('warn', 'ic-sm')} 拆解没有完成</b></div><div class="jobmsg">${esc(anErr)}</div><div style="margin-top:10px"><button type="button" class="btn btn-outline btn-sm" data-action="analyze">${icon('refresh', 'ic-sm')} 再试一次</button></div></div>` : ''}
      <div class="empty-analyze">
        <div class="orb">${icon('scissors')}</div>
        <h3>先让炉子看懂这条参考片</h3>
        <p>自动拆出文字槽、贴纸图层与运动轨迹、口播片段和尾段配乐，再总结它属于什么类型、用了哪些节奏套路。</p>
        <button type="button" class="btn btn-primary btn-lg" data-action="analyze">${icon('spark')} 开始自动拆解</button>
        <div class="analyze-feature-row"><span>${icon('text')} OCR 文字槽</span><span>${icon('layers')} 透明贴纸 / 轨迹</span><span>${icon('mic')} 口播听写</span><span>${icon('music')} 尾段配乐</span></div>
      </div>`;
    }

    main.innerHTML = `<div class="work">
      <div class="wb-head">
        <button type="button" class="btn-back" data-action="back">${icon('back')} 素材库</button>
        <div class="wb-title-wrap"><h1 class="wb-title"><span class="name">${esc(prettyName(p))}</span>${statusBadge}</h1><div class="wb-sub">参考片 ${esc(p.reference?.original_name || p.reference?.file || '')} · 项目 ${p.id}</div></div>
        <div class="wb-actions">${headerActions}</div>
      </div>
      <div class="wb-grid">
        <section class="panel stage-panel">
          <div class="panel-head"><h2>${icon('scissors')} 拆解台</h2><span class="ph-sub">拆解配方 · 可复用骨架</span></div>
          <div class="ref-wrap">
            <div class="ref-frame"><video id="refVideo" src="${refSrc}" poster="${poster}" controls preload="metadata" playsinline></video></div>
            <div class="ref-meta">${metaChips}</div>
          </div>
          ${analyzeZone}
          ${analyzed ? renderAnalysis(p) : ''}
        </section>
        <section class="panel recipe-panel">
          <div class="panel-head"><h2>${icon('flame')} 重炼台</h2><span class="ph-sub">${analyzed ? '换文案 · 换声音 · 换画面' : '等待配方'}</span></div>
          ${analyzed ? renderRecipe(p, genJob, genErr) : `<div class="locked-recipe"><div class="orb">${icon('flame')}</div><h3>${analyzing ? '配方正在拆解中…' : '还差一步，先拆解参考片'}</h3><p>${analyzing ? '拆解完成后，这里会自动摆好文字槽、贴纸和声音配置。' : '只有拆出了原片的骨架，才能把新文案、新配音和新画面填进去。'}</p><div class="locked-steps"><div class="locked-step">${icon('text')} 文字槽 → 新钩子 / 标签</div><div class="locked-step">${icon('layers')} 贴纸 → 沿用 / 换底图</div><div class="locked-step">${icon('mic')} 口播 → AI 配音 / 上传</div><div class="locked-step">${icon('music')} 节奏 → 尾乐 + 音效</div></div></div>`}
        </section>
      </div>
      ${analyzed ? renderOutputs(p) : ''}
    </div>`;

    bindPaneEvents();
    restoreOutputVideos();
    if (genJob) updateJobUI(genJob);
    if (anJob) updateJobUI(anJob);
  }

  function renderAnalysis(p) {
    const fx = p.effects || {}, texts = p.texts || [], sprites = p.sprites || [], audio = p.audio || {};
    const moving = sprites.filter((s) => s.moving).length;
    const popCount = Number(fx.pop_count) || ((texts || []).filter((t) => t.source === 'event').length + sprites.length);
    const speech = Number(audio.speech_end || (audio.voice_clips || []).reduce((a, v) => Math.max(a, Number(v.end) || 0), 0));
    const tabs = [
      ['texts', '文字', 'text', texts.length],
      ['sprites', '图层', 'layers', sprites.length],
      ['audio', '声音', 'sound', null],
      ['timeline', '节奏', 'clock', null],
    ];
    return `<div class="analysis">
      <div class="style-card">
        <div class="sc-ico">${icon('flame')}</div>
        <div><div class="sc-label">片型判断</div><div class="sc-format">${esc(fx.format || '短视频 · 可拆解配方')}</div><div class="sc-detail">${esc(fx.style_label || '由画面文字、贴纸动效与音频节奏共同判断')}</div></div>
      </div>
      <div class="stat-grid">
        <div class="stat-mini"><b>${texts.length}</b><span>文字槽位</span></div>
        <div class="stat-mini"><b>${sprites.length}${moving ? `<em>${moving} 个漂移</em>` : ''}</b><span>贴纸图层</span></div>
        <div class="stat-mini"><b>${popCount}</b><span>弹出点位</span></div>
        <div class="stat-mini"><b>${speech ? speech.toFixed(1) : '0'}<em>s</em></b><span>原片口播</span></div>
      </div>
      <div class="style-note">${icon('check')}<span>拆解与判断全部在本机完成：OCR 认字、差分找图层、u2netp 抠图、Whisper 听写、能量切分配乐。结果可核对、可手动补抠。</span></div>
      <div class="inspector">
        <div class="tabs">${tabs.map(([key, label, ic, n]) => `<button type="button" class="tab-btn ${state.activeTab === key ? 'active' : ''}" data-tab="${key}">${icon(ic, 'ic-sm')}${label}${n != null ? `<span class="tab-count">${n}</span>` : ''}</button>`).join('')}</div>
        <div class="inspector-pane" id="inspectorPane">${renderPane(p, state.activeTab)}</div>
      </div>
    </div>`;
  }

  function renderPane(p, tab) {
    if (tab === 'sprites') return paneSprites(p);
    if (tab === 'audio') return paneAudio(p);
    if (tab === 'timeline') return paneTimeline(p);
    return paneTexts(p);
  }

  function paneTexts(p) {
    const texts = p.texts || [];
    if (!texts.length) return `<div class="pane-empty">没有在这条片子里识别到可替换的文字。<br>仍然可以在右侧写新标签，渲染器会自动排布到画面上。</div>`;
    return `<div class="slot-list">${texts.map((t, i) => {
      const st = t.style || {};
      const timing = t.source === 'event' ? `弹出 ${fmtT(t.t_start)}${t.t_end != null ? ` → ${fmtT(t.t_end)}` : ' · 持续至片尾'}` : '底图自带';
      return `<div class="slot-row"><span class="slot-idx">${String(i + 1).padStart(2, '0')}</span>
        <div class="slot-main"><div class="slot-text">“${esc(t.text || '')}”</div><div class="slot-meta"><span class="slot-src ${t.source === 'event' ? 'event' : 'base'}">${timing}</span><span class="slot-color"><i style="background:${esc(st.fill || '#FFD84A')}"></i>${esc(st.fill || '#FFD84A')}<i style="background:${esc(st.stroke || '#231735')}"></i>${esc(st.stroke || '#231735')}</span></div></div>
      </div>`;
    }).join('')}</div>
    <div class="pane-hint"><b>怎么用：</b>右侧「新标签」按这里的槽位从上到下填入。渲染器用系统粗黑体重新打字并描边，所以新字可以比原字更长；靠近边缘的槽位会自动缩小避免裁切。</div>`;
  }

  function paneSprites(p) {
    const sprites = p.sprites || [];
    const cards = sprites.length ? `<div class="sprite-strip">${sprites.map((sp) => `<div class="sprite-card">
      <div class="sprite-thumb"><img src="${mediaUrl(p.id, sp.url)}" alt="${esc(sp.id)}" loading="lazy"></div>
      <div class="sprite-info"><div class="sprite-name">${esc(sp.label || ('图层 ' + sp.id))} ${sp.kind === 'manual' ? `<span class="badge badge-violet">手动</span>` : sp.moving ? `<span class="badge badge-pink">漂移</span>` : ''}</div><div class="sprite-meta">${sp.moving ? '轨迹跟随 · ' : '弹出 · '}${fmtT(sp.t_start)} · ${sp.w || sp.bbox?.[2] || '?'}×${sp.h || sp.bbox?.[3] || '?'}px</div></div>
    </div>`).join('')}</div>` : `<div class="pane-empty">没有自动拆出贴纸图层。<br>可以在下面手动框选贴纸、表情或按钮，抠成透明图层。</div>`;

    let cutTool = '';
    if (!state.cutOpen) {
      cutTool = `<div class="cut-tool"><button type="button" class="btn-dashed" data-action="cut-open">${icon('plus')} 手动补一刀：框选补抠漏检的贴纸 / 表情</button></div>`;
    } else {
      const dur = Number(p.meta?.duration || 8);
      const W = Number(p.meta?.width || 720), H = Number(p.meta?.height || 1080);
      const canConfirm = !!(cutState.frame && cutState.rect && cutState.rect.w >= 8 && cutState.rect.h >= 8 && !cutState.busy);
      cutTool = `<div class="cut-tool"><div class="cut-studio">
        <div class="cut-head"><b>${icon('scissors', 'ic-sm')} 手动抠图台</b><button type="button" data-action="cut-close" title="收起">${icon('x', 'ic-sm')}</button></div>
        <p class="cut-tip">揪出自动拆解漏掉的图层：先截取一帧，再在画面上<b>按住拖拽框住目标</b>，炉子会用 u2netp 把它抠成透明贴纸。</p>
        <div class="cut-controls"><label>时间 <input type="number" id="cutTime" class="text-input mono" min="0" max="${Math.max(0, dur - 0.05).toFixed(2)}" step="0.1" value="${Number(cutState.t).toFixed(1)}"> s</label><button type="button" class="btn btn-ghost btn-xs" id="btnCutGrab" data-action="cut-grab">${icon('image', 'ic-sm')} 截取该帧</button></div>
        <div class="cut-canvas-wrap"><canvas id="cutCanvas" width="${W}" height="${H}"></canvas><div id="cutPlaceholder" class="cut-placeholder">点击「截取该帧」获取画面<br>然后按住鼠标拖拽框选要抠出的目标</div></div>
        <div class="cut-foot"><span class="cut-coords" id="cutCoords">尚未截帧</span><button type="button" class="btn btn-primary btn-sm" id="btnCutConfirm" data-action="cut-confirm" ${canConfirm ? '' : 'disabled'}>${cutState.busy ? '<span class="spin"></span>抠图中…' : '抠成透明图层'}</button></div>
      </div></div>`;
    }
    return `${cards}<div class="pane-hint"><b>说明：</b>自动图层来自 u2netp 前景抠图，透明度和发丝边缘可能不完美；按钮类组合（如「已关注 + 红心」）会被当成一个整体贴纸沿用。抠出的新图层会自动加入右侧贴纸配方，可随时取消勾选。</div>${cutTool}`;
  }

  function paneAudio(p) {
    const a = p.audio || {};
    const clips = a.voice_clips || [];
    const transcript = a.transcript || '';
    let html = '';
    html += `<div class="audio-block"><div class="audio-k">${icon('mic')} 口播听写 <small style="font-weight:400;color:var(--dim);letter-spacing:0">Whisper 本地识别，可能有误差</small></div>${transcript ? `<blockquote class="transcript">“${esc(transcript)}”</blockquote>` : `<div class="audio-empty">没有识别到清晰口播。你可以在右侧写新口播，用 AI 配音或上传自己的录音。</div>`}</div>`;
    if (clips.length) {
      html += `<div class="audio-block"><div class="audio-k">${icon('sound')} 口播片段 · ${clips.length} 段</div>${clips.map((c) => `<div class="audio-clip"><div class="acl-info"><b>voice_${esc(c.id || '')} ${esc((c.text || '').slice(0, 28))}${(c.text || '').length > 28 ? '…' : ''}</b><small>${fmtT(c.start)} → ${fmtT(c.end)} · ${c.duration || Math.max(0, (c.end || 0) - (c.start || 0)).toFixed(1)}s · RMS ${c.rms_db ?? '—'} dB</small>${c.url ? `<audio controls preload="none" src="${mediaUrl(p.id, c.url)}"></audio>` : ''}</div></div>`).join('')}</div>`;
    }
    const b = a.bgm_clip;
    html += `<div class="audio-block"><div class="audio-k">${icon('music')} 背景音乐切片</div>${b ? `<div class="audio-clip"><div class="acl-info"><b>尾段配乐循环素材</b><small>${fmtT(b.start)} → ${fmtT(b.end)} · 时长 ${Number(b.duration || 0).toFixed(2)}s · RMS ${b.rms_db ?? '—'} dB · 来源：口播结束后的尾段</small>${b.url ? `<audio controls preload="none" src="${mediaUrl(p.id, b.url)}"></audio>` : ''}</div></div>` : `<div class="audio-empty">没有分离出可用的尾段配乐。右侧可以把配乐关掉，或上传一首自己的 BGM。</div>`}</div>`;
    if (a.levels?.full_rms_db != null) html += `<div class="tl-extras"><span class="meta-chip">全片均值 <b>${a.levels.full_rms_db} dB</b></span>${a.speech_end != null ? `<span class="meta-chip">口播结束 <b>${fmtT(a.speech_end)}</b></span>` : ''}</div>`;
    html += `<div class="pane-hint"><b>注意：</b>这里拆出的原片配音/配乐是「节奏参考」，不会直接复制到新片里。新片会按你右侧的新配音和新配乐重新混音：口播结束后尾乐接管，每次弹出配轻「啵」声。</div>`;
    return html;
  }

  function paneTimeline(p) {
    const fx = p.effects || {};
    const dur = Math.max(0.1, Number(p.meta?.duration || 1));
    const pops = Array.isArray(fx.pop_events) ? fx.pop_events : [];
    const marks = pops.map((e) => `<span class="tl-mark" style="left:${clamp((Number(e.t) / dur) * 100, 0, 100).toFixed(2)}%" data-t="${Number(e.t || 0).toFixed(2)}s"></span>`).join('');
    const voicePct = clamp(((Number(fx.voice_lead_sec) || 0) / dur) * 100, 0, 100);
    return `<div class="timeline-bar">${marks}<span class="tl-voice" style="width:${voicePct.toFixed(1)}%"></span></div>
      <div class="tl-extras" style="margin-top:0;margin-bottom:10px">${fx.voice_lead_sec != null ? `<span class="meta-chip">口播铺底 <b>${Number(fx.voice_lead_sec).toFixed(1)}s</b></span>` : ''}${fx.bgm_tail_sec != null ? `<span class="meta-chip">尾乐 <b>${Number(fx.bgm_tail_sec).toFixed(1)}s</b></span>` : ''}${fx.bg_motion_mean != null ? `<span class="meta-chip">底图运动均值 <b>${fx.bg_motion_mean}</b></span>` : ''}${fx.burst_count != null ? `<span class="meta-chip">成组弹出 <b>${fx.burst_count} 波</b></span>` : ''}</div>
      ${pops.length ? `<div class="evt-list">${pops.slice().sort((a, b) => (a.t || 0) - (b.t || 0)).map((e) => `<div class="evt ${e.kind === 'text' ? 'text' : 'sprite'}"><time>${Number(e.t || 0).toFixed(2)}s</time><i class="ev-dot"></i><span>${e.kind === 'text' ? '文字弹出' : '贴纸出现'} · ${esc(e.label || '')}</span></div>`).join('')}</div>` : `<div class="pane-empty">没有检测到明显的弹出节奏点。</div>`}
      ${fx.timeline_summary ? `<div class="timeline-summary">${icon('clock', 'ic-sm')} ${esc(fx.timeline_summary)}</div>` : ''}
      ${fx.pop_animation ? `<div class="tl-extras"><span class="meta-chip">${esc(fx.pop_animation)}</span></div>` : ''}
      ${Array.isArray(fx.notes) && fx.notes.length ? `<ul class="tl-notes">${fx.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}`;
  }

  /* ---------- 右侧配方表单 ---------- */
  function renderRecipe(p, genJob, genErr) {
    const r = state.recipe || buildInitialRecipe(p);
    const texts = (p.texts || []).slice(0, 12);
    if (!Array.isArray(r.labels)) r.labels = texts.map((t) => t.text || '');
    const labelCount = r.labels.length;
    const labelRows = r.labels.map((value, i) => {
      const orig = i < texts.length ? texts[i] : null;
      return `<div class="slot-input ${orig ? '' : 'slot-extra'}"><span class="si-idx">${String(i + 1).padStart(2, '0')}</span><input type="text" class="text-input label-input" data-index="${i}" maxlength="40" value="${esc(value ?? '')}" placeholder="${orig ? '这个槽位的新标签' : '新标签（自动排到画面上）'}"><span class="si-orig" title="${orig ? `原片标签：${esc(orig.text || '')}` : '新增的标签，会出现在画面中部'}">${orig ? `原：${esc((orig.text || '').slice(0, 8))}` : '新增'}</span><button type="button" class="label-x" data-action="${orig ? 'label-clear' : 'label-remove'}" data-index="${i}" title="${orig ? '清空此槽位（保留位置，不改变后续标签）' : '删除这条新增标签'}" aria-label="${orig ? '清空此槽位' : '删除这条新增标签'}">×</button></div>`;
    }).join('');
    const labelEditor = `<div class="field"><div class="field-label"><span>${texts.length ? '新画面标签' : '画面新标签'}</span><small>${texts.length ? `原片 ${texts.length} 个槽位 · 可再加新标签` : '原片无文字，可手动添加'} · ${labelCount} / 12 条</small></div>
      ${labelRows ? `<div class="slot-inputs">${labelRows}</div>` : ''}
      <div class="label-tools"><button type="button" class="btn-dashed btn-label-add" data-action="label-add" ${labelCount >= 12 ? 'disabled' : ''}>${icon('plus', 'ic-sm')} ${labelCount >= 12 ? '已到 12 条上限' : '添加一条新标签'}</button><span class="asset-hint" style="margin:0">原片槽位清空后仍占位；新增标签按顺序自动排到画面中上部。</span></div>
      ${!texts.length && !labelRows ? `<p class="asset-hint">原片没有可替换的文字槽；标签为空时只生成画面与声音。你仍然可以填写上方口播，让 AI 说出新钩子。</p>` : ''}
    </div>`;
    const sprites = p.sprites || [];
    const assets = p.user_assets || [];
    const voices = state.voices.length ? state.voices : [{ id: 'zh-CN-XiaoxiaoNeural', name: '晓晓 · 元气女声' }];
    const fillSwatches = [['#FFD84A', '柠檬黄'], ['#FFFFFF', '纯白'], ['#FF8A3D', '炽橙'], ['#FF5C8A', '桃粉'], ['#7CF0E3', '薄荷青']];
    const strokeSwatches = [['#231735', '暗夜紫'], ['#000000', '墨黑'], ['#7A1E0E', '焦糖棕'], ['#0F3F5C', '深海蓝']];
    const previewLabel = (r.labels.find((x) => String(x || '').trim()) || r.hook || '新片标题').trim().slice(0, 12);
    const poster = p.thumb ? mediaUrl(p.id, p.thumb) : '';

    /* 01 文案 */
    const copyHtml = `<div class="sec">
      <div class="sec-head"><span class="sec-num">01</span><h3>口播钩子</h3><span class="sec-hint">新声音 · 新文案</span></div>
      <div class="field">
        <div class="field-label"><span>新口播文案</span><small>Edge TTS 配音 / 或只当画面字幕参考</small></div>
        <div class="text-wrap"><textarea id="hookInput" class="textarea" maxlength="400" rows="3" placeholder="写一句抓人的开场，例如：给你三秒钟，猜猜看它能撑多久？">${esc(r.hook || '')}</textarea><span class="char-count" id="hookCount">${String(r.hook || '').length} / 400</span></div>
        <div class="helper-row"><button type="button" class="link-btn" id="btnCopyHelper" data-action="copy-toggle">${icon('wand', 'ic-sm')} 文案助手 · 本地模板<span id="copyCaret" style="display:inline-block;transition:transform .2s">▾</span></button><span class="helper-note">不知道写什么？先选片型，让模板起个头</span></div>
        <div class="copy-helper hidden" id="copyHelper">
          <div class="copy-helper-head"><b>${icon('wand', 'ic-sm')} 爆款文案助手</b><span>本地模板 · 零成本</span></div>
          <div class="field-row" style="margin-bottom:8px"><label class="field" style="margin:0"><div class="field-label"><span>片型</span></div><select id="copyFormat" class="select"><option value="auto">自动判断</option><option value="countdown">倒计时悬念</option><option value="dilemma">二选一互动</option><option value="suspense">悬念钩子</option><option value="emotional">亲情共鸣</option><option value="brainrot">脑洞整活</option></select></label><label class="field" style="margin:0"><div class="field-label"><span>主题 / 话题</span></div><input id="copyTopic" class="text-input" type="text" placeholder="例如：手机电量 / 陪伴 / 这碗面"></label></div>
          <div class="field-row three"><input id="copyA" class="text-input" type="text" placeholder="选项 / 标签 A"><input id="copyB" class="text-input" type="text" placeholder="选项 / 标签 B"><input id="copyC" class="text-input" type="text" placeholder="标签 C（可选）"></div>
          <div class="helper-actions"><button type="button" class="btn btn-primary btn-sm" id="btnCopyRun" data-action="copy-run">${icon('spark', 'ic-sm')} 生成文案并填入</button><span class="helper-note">会把钩子填入左侧口播框；标签按返回顺序填入对应槽位，其余保持不动。</span></div>
        </div>
      </div>
      ${labelEditor}
      <div class="field" style="margin-top:10px"><div class="field-label"><span>成片标题</span><small>可选 · 列表里给这条新片起个名</small></div><input id="titleInput" class="text-input" type="text" maxlength="60" value="${esc(r.title || '')}" placeholder="例如：手机电量还能撑多久？"></div>
    </div>`;

    /* 02 画面 */
    const bgAssets = assets.filter((a) => a.kind === 'bg');
    const activeBgTab = r._activeAssetTab || (r.background.kind === 'asset' ? 'assets' : 'ref');
    let bgPane = '';
    if (activeBgTab === 'upload') {
      bgPane = `<div class="bg-preview"><div class="bg-thumb" style="display:grid;place-items:center;color:var(--dim)">${icon('image')}</div><div class="bg-info"><b>换一张干净底图 / 空镜视频</b><p>支持 JPG / PNG / WebP 与 MP4 / MOV / WebM；竖屏 9:16 效果最佳，画面会自动等比铺满。</p><label class="upload-btn">${icon('upload', 'ic-sm')} 选择底图文件<input type="file" id="bgFile" data-kind="bg" hidden accept=".jpg,.jpeg,.png,.webp,.bmp,.mp4,.mov,.mkv,.avi,.webm,.m4v,.flv"></label></div></div><p class="asset-hint">上传完成后会自动选用；你也可以在「我的素材」里切换已上传的底图。</p>`;
    } else if (activeBgTab === 'assets') {
      bgPane = `${bgAssets.length ? `<div class="user-assets">${bgAssets.map((a) => {
        const sel = r.background.kind === 'asset' && r.background.asset_id === a.id;
        const isVideo = /\.(mp4|mov|mkv|avi|webm|m4v|flv)$/i.test(a.ext || a.url || '');
        return `<button type="button" class="ua thumb ${sel ? 'selected' : ''}" data-action="pick-bg" data-id="${esc(a.id)}" title="${esc(a.name)}">${isVideo ? `<video src="${mediaUrl(p.id, a.url)}" muted preload="metadata" playsinline></video>` : `<img src="${mediaUrl(p.id, a.url)}" alt="${esc(a.name)}" loading="lazy">`}</button>`;
      }).join('')}</div>` : `<div class="audio-empty">我的素材里还没有底图。点击下面按钮上传第一张。</div>`}<div style="margin-top:9px;display:flex;align-items:center;gap:9px;flex-wrap:wrap"><label class="upload-btn">${icon('upload', 'ic-sm')} 上传新底图<input type="file" id="bgFile" data-kind="bg" hidden accept=".jpg,.jpeg,.png,.webp,.bmp,.mp4,.mov,.mkv,.avi,.webm,.m4v,.flv"></label>${bgAssets.length ? `<span class="asset-hint" style="margin:0">点缩略图选用 · 当前：${esc(r.background.kind === 'asset' ? (r.background.name || '已选素材') : '尚未选择')}</span>` : ''}</div>`;
    } else {
      bgPane = `<div class="bg-preview"><div class="bg-thumb"><img src="${mediaUrl(p.id, 'assets/background.jpg')}" alt="参考底图" onerror="this.src='${poster}'"></div><div class="bg-info"><b>沿用参考片的干净底图</b><p>自动去掉前景文字与弹出贴纸后的画面（${p.meta?.width || '?'}×${p.meta?.height || '?'}）。最省事，也最贴近原片的构图。</p><span class="badge badge-green">${icon('check', 'ic-sm')} 当前使用</span></div></div>`;
    }
    const bgHtml = `<div class="sec">
      <div class="sec-head"><span class="sec-num">02</span><h3>画面底图</h3><span class="sec-hint">沿用构图，或换成你的空镜</span></div>
      <div class="asset-tabs"><button type="button" class="asset-tab ${activeBgTab === 'ref' ? 'active' : ''}" data-action="bg-tab" data-mode="ref">${icon('image', 'ic-sm')} 参考底图</button><button type="button" class="asset-tab ${activeBgTab === 'upload' ? 'active' : ''}" data-action="bg-tab" data-mode="upload">${icon('upload', 'ic-sm')} 上传新底图</button><button type="button" class="asset-tab ${activeBgTab === 'assets' ? 'active' : ''}" data-action="bg-tab" data-mode="assets">${icon('layers', 'ic-sm')} 我的素材${bgAssets.length ? ` (${bgAssets.length})` : ''}</button></div>
      ${bgPane}
    </div>`;

    /* 03 贴纸图层 */
    const allSelected = sprites.length > 0 && r.sprite_ids.length >= sprites.length;
    const spriteHtml = `<div class="sec">
      <div class="sec-head"><span class="sec-num">03</span><h3>贴纸与动效</h3><span class="sec-hint">已抠透明 · 漂移轨迹保留</span></div>
      ${sprites.length ? `<div class="sprite-tools"><button type="button" class="mini-btn" data-action="sprite-all">${allSelected ? '全不选' : '全选'}</button><span class="st-count" id="spritePickCount">已选 ${r.sprite_ids.length} / ${sprites.length}</span></div><div class="sprite-pick-grid">${sprites.map((sp) => `<label class="sp-opt" title="${esc(sp.label || sp.id)}"><input type="checkbox" class="sp-check" data-id="${esc(sp.id)}" ${r.sprite_ids.includes(sp.id) ? 'checked' : ''}><span class="sp-img"><img src="${mediaUrl(p.id, sp.url)}" alt="${esc(sp.id)}" loading="lazy"></span><span class="sp-name">${sp.kind === 'manual' ? '手动图层' : sp.moving ? '动态贴纸' : '贴纸图层'} ${esc(sp.id)}</span><span class="sp-tag">${sp.kind === 'manual' ? '手动补抠' : sp.moving ? '漂移跟随' : '弹出'} · ${Number(sp.t_start || 0).toFixed(1)}s</span><span class="check">${icon('check')}</span></label>`).join('')}</div>` : `<div class="audio-empty">暂无可复用的贴纸图层。可以先在左侧「手动抠图台」补抠一个，或者直接生成无贴纸的干净版本。</div>`}
    </div>`;

    /* 04 声音 */
    const voiceAssets = assets.filter((a) => a.kind === 'voice');
    const bgmAssets = assets.filter((a) => a.kind === 'bgm');
    const vp = r.voice.provider || 'edge';
    const voiceEdgePane = `<div class="voice-pane ${vp === 'edge' ? '' : 'hidden'}" id="voiceEdgePane"><div class="voice-grid"><select id="voiceSelect" class="select" title="音色">${voices.map((v) => `<option value="${esc(v.id)}" ${v.id === r.voice.voice ? 'selected' : ''}>${esc(v.name || v.id)}</option>`).join('')}</select><select id="voiceRate" class="select" title="语速">${['-10%', '+0%', '+8%', '+10%', '+20%', '+30%'].map((x) => `<option value="${x}" ${x === r.voice.rate ? 'selected' : ''}>语速 ${x}</option>`).join('')}</select><select id="voicePitch" class="select" title="音调">${['-6Hz', '-3Hz', '+0Hz', '+3Hz', '+6Hz'].map((x) => `<option value="${x}" ${x === (r.voice.pitch || '+0Hz') ? 'selected' : ''}>音调 ${x}</option>`).join('')}</select></div><p class="asset-hint" style="margin-top:8px">Edge TTS 在线合成，需联网；音色与语速会改变口播长度，尾乐和成片时长会自动对齐。</p></div>`;
    const voiceUploadPane = `<div class="voice-pane ${vp === 'upload' ? '' : 'hidden'}" id="voiceUploadPane">${voiceAssets.length ? `<div class="user-assets" style="margin-top:0">${voiceAssets.map((a) => { const sel = r.voice.asset_id === a.id; return `<button type="button" class="ua audio ${sel ? 'selected' : ''}" data-action="pick-voice" data-id="${esc(a.id)}" title="${esc(a.name)}">${icon('mic', 'ic-sm')}<span>${esc(a.name)}</span></button>`; }).join('')}</div>` : `<div class="audio-empty">还没有上传配音音频。支持 MP3 / WAV / M4A / AAC / FLAC / OGG。</div>`}<div style="margin-top:9px"><label class="upload-btn">${icon('upload', 'ic-sm')} 上传我的配音<input type="file" id="voiceFile" data-kind="voice" hidden accept=".mp3,.wav,.m4a,.aac,.flac,.ogg,audio/*"></label></div></div>`;
    const audioHtml = `<div class="sec">
      <div class="sec-head"><span class="sec-num">04</span><h3>声音设计</h3><span class="sec-hint">口播 + 尾乐 + 卡点音效</span></div>
      <div class="field"><div class="field-label"><span>新口播声音</span><small>选 AI 配音、用你的录音，或不要口播</small></div>
        <div class="voice-pick"><label class="vp-opt"><input type="radio" name="voiceProvider" value="edge" ${vp === 'edge' ? 'checked' : ''}><span>${icon('spark', 'ic-sm')} AI 配音</span></label><label class="vp-opt"><input type="radio" name="voiceProvider" value="upload" ${vp === 'upload' ? 'checked' : ''}><span>${icon('upload', 'ic-sm')} 上传配音</span></label><label class="vp-opt"><input type="radio" name="voiceProvider" value="none" ${vp === 'none' ? 'checked' : ''}><span>${icon('x', 'ic-sm')} 不要口播</span></label></div>
        ${voiceEdgePane}${voiceUploadPane}
      </div>
      <div class="field"><div class="field-label"><span>配乐</span><small>${p.audio?.bgm_clip ? '可沿用原片切出的尾段配乐' : '原片没有可用尾乐，可上传自己的'}</small></div>
        <div class="bgm-row"><button type="button" class="asset-tab ${r.bgm.source === 'ref' ? 'active' : ''}" data-action="bgm-mode" data-mode="ref" ${p.audio?.bgm_clip ? '' : 'disabled style="opacity:.42;cursor:not-allowed"'}>${icon('music', 'ic-sm')} 原片尾乐</button><button type="button" class="asset-tab ${r.bgm.source === 'none' ? 'active' : ''}" data-action="bgm-mode" data-mode="none">${icon('x', 'ic-sm')} 不要配乐</button><button type="button" class="asset-tab ${r.bgm.source === 'asset' ? 'active' : ''}" data-action="bgm-mode" data-mode="asset">${icon('upload', 'ic-sm')} 我的配乐${bgmAssets.length ? ` (${bgmAssets.length})` : ''}</button></div>
        ${r.bgm.source === 'asset' ? `<div class="voice-pane" style="margin-top:8px">${bgmAssets.length ? `<div class="user-assets" style="margin-top:0">${bgmAssets.map((a) => { const sel = r.bgm.asset_id === a.id; return `<button type="button" class="ua audio ${sel ? 'selected' : ''}" data-action="pick-bgm" data-id="${esc(a.id)}" title="${esc(a.name)}">${icon('music', 'ic-sm')}<span>${esc(a.name)}</span></button>`; }).join('')}</div>` : `<div class="audio-empty" style="margin-top:0">还没有上传配乐。支持 MP3 / WAV / M4A 等音频。</div>`}<div style="margin-top:9px"><label class="upload-btn">${icon('upload', 'ic-sm')} 上传新配乐<input type="file" id="bgmFile" data-kind="bgm" hidden accept=".mp3,.wav,.m4a,.aac,.flac,.ogg,audio/*"></label></div></div>` : r.bgm.source === 'ref' ? `<p class="asset-hint">新片会从口播结束处接上原片尾段配乐并循环淡出（口播比原片长时会自动延长成片）。</p>` : `<p class="asset-hint">不配背景音乐，只保留口播（如果有）和卡点音效。</p>`}
      </div>
      <label class="check-row"><input type="checkbox" id="syncTimingInput" ${r.sync_timing !== false ? 'checked' : ''} ${vp === 'none' ? 'disabled' : ''}><span><b>按新口播同步节奏</b> · 文字弹出和贴纸轨迹随新配音长度自动伸缩（关闭则只对齐原片秒点；无口播时不生效）</span></label>
      <label class="check-row"><input type="checkbox" id="sfxInput" ${r.sfx ? 'checked' : ''}><span><b>卡点「啵」声</b> · 每次文字 / 贴纸弹出时配一个轻音效（本机合成，无需音效素材）</span></label>
    </div>`;

    /* 05 样式 */
    const styleHtml = `<div class="sec">
      <div class="sec-head"><span class="sec-num">05</span><h3>节奏与字色</h3><span class="sec-hint">时长 · 描边 · 随机种子</span></div>
      <div class="field"><div class="field-label"><span>文字配色</span><small>填充色 + 描边色，一键换风格</small></div>
        <div style="display:flex;gap:14px 18px;flex-wrap:wrap;align-items:center">
          <div class="swatches" id="fillSwatches"><span style="font-size:10.5px;color:var(--dim);margin-right:2px">填充</span>${fillSwatches.map(([hex, nm]) => `<button type="button" class="swatch ${r.fill.toUpperCase() === hex ? 'active' : ''}" style="background:${hex}" title="${nm} ${hex}" data-action="swatch-fill" data-color="${hex}" data-kind="fill"></button>`).join('')}<input type="color" id="fillInput" class="color-input" value="${esc(r.fill)}" title="自定义填充色"></div>
          <div class="swatches" id="strokeSwatches"><span style="font-size:10.5px;color:var(--dim);margin-right:2px">描边</span>${strokeSwatches.map(([hex, nm]) => `<button type="button" class="swatch ${r.stroke.toUpperCase() === hex ? 'active' : ''}" style="background:${hex}" title="${nm} ${hex}" data-action="swatch-stroke" data-color="${hex}" data-kind="stroke"></button>`).join('')}<input type="color" id="strokeInput" class="color-input" value="${esc(r.stroke)}" title="自定义描边色"></div>
        </div>
      </div>
      <div class="field"><div class="style-preview"><span class="preview-text" id="previewText" style="color:${esc(r.fill)};-webkit-text-stroke:3px ${esc(r.stroke)};font-size:${Math.round(23 * (Number(r.text_size_scale) || 1))}px">${esc(previewLabel)}</span></div></div>
      <div class="style-controls">
        <div class="inline-field"><label for="durationInput" style="font-size:11px;color:var(--dim);white-space:nowrap">成片时长</label><input type="number" id="durationInput" class="text-input mono" min="1.5" max="80" step="0.1" value="${Number(r.duration) || 8}" style="width:78px"><span style="font-size:11px;color:var(--dim)">秒</span></div>
        <div class="inline-field"><label for="textScaleInput" style="font-size:11px;color:var(--dim);white-space:nowrap">字号</label><input type="range" id="textScaleInput" min="0.8" max="1.3" step="0.05" value="${Number(r.text_size_scale) || 1}" style="flex:1;min-width:56px;accent-color:#ff8a3d"><span id="textScaleVal" style="font-size:10.5px;color:var(--muted);font-family:Bahnschrift,sans-serif;white-space:nowrap">${Number(r.text_size_scale || 1).toFixed(2)}×</span></div>
        <div class="inline-field"><label for="seedInput" style="font-size:11px;color:var(--dim);white-space:nowrap">随机种子</label><input type="number" id="seedInput" class="text-input mono" min="0" step="1" value="${esc(r.seed)}" placeholder="随机" style="width:100%;min-width:0"></div>
      </div>
      <p class="asset-hint">时长不够铺完口播或尾乐时，渲染器会自动延长；字号 1.0× 为原槽位比例，靠近边缘的标签会额外缩进防裁切。</p>
    </div>`;

    /* 生成按钮与进度 */
    const genBtnHtml = genJob ? `<button type="button" class="btn btn-primary btn-lg" id="btnGenerate" disabled><span class="spin"></span>正在重炼新片…</button>` : `<button type="button" class="btn btn-primary btn-lg" id="btnGenerate" data-action="gen-run">${icon('flame')} 开始重炼新片 ${icon('arrow', 'ic-sm')}</button>`;
    let genStatusHtml = '';
    if (genJob) {
      const pct = clamp(Number(genJob.pct) || 0, 0, 100);
      genStatusHtml = `<div class="gen-job" id="genJob"><div class="gen-job-top"><b>${esc(genJob.stage || '正在合成新片')}…</b><span class="job-pct">${Math.round(pct)}%</span></div><div class="jobbar"><div class="fill" style="width:${pct}%"></div></div><div class="jobmsg">${esc(genJob.message || '正在准备素材与音轨…')}</div></div>`;
    } else if (genErr) {
      genStatusHtml = `<div class="gen-job err"><div class="gen-job-top"><b>${icon('warn', 'ic-sm')} 这次没有炼成</b></div><div class="jobmsg">${esc(genErr)}</div></div>`;
    }
    return `<form class="recipe-form" id="recipeForm" autocomplete="off" novalidate>
      ${copyHtml}${bgHtml}${spriteHtml}${audioHtml}${styleHtml}
      <div class="gen-zone">
        <div class="gen-row">${genBtnHtml}<button type="button" class="btn btn-ghost btn-lg" data-action="analyze" ${genJob ? 'disabled' : ''} title="按当前参考片重新拆解">${icon('refresh', 'ic-sm')} 重拆</button></div>
        <p class="gen-hint"><b>会发生什么：</b>按你的文案重新生成口播 → 按原片槽位重排标签 → 逐帧合成贴纸与动效 → 重新混音并编码成竖屏 MP4。整个过程约 15–40 秒，原片与参考音频不会被改动。</p>
        ${genStatusHtml}
      </div>
    </form>`;
  }

  function renderOutputs(p) {
    const outs = (p.outputs || []).slice().reverse();
    const cards = outs.map((o, idx) => {
      const videoUrl = mediaUrl(p.id, o.url);
      const posterUrl = o.poster ? mediaUrl(p.id, o.poster) : '';
      const spec = o.spec || {};
      const bgName = spec.background?.kind === 'asset' ? '自定义底图' : '参考底图';
      const voiceName = spec.voice?.provider === 'upload' ? '上传配音' : spec.voice?.provider === 'none' ? '无口播' : 'AI 配音';
      const labels = (spec.labels || o.labels || []).filter(Boolean);
      const desc = labels.length ? `新标签：${labels.join(' / ')}` : (o.hook_text ? `新口播：${o.hook_text}` : '画面 + 音效重排');
      return `<article class="out-card ${idx === 0 ? 'latest' : ''}">
        <div class="out-head"><b>${idx === 0 ? icon('spark', 'ic-sm') : icon('film', 'ic-sm')} ${idx === 0 ? '最新出炉' : '历史成片'} · #${esc(o.id || '')}</b><span class="out-time">${esc(fmtDate(o.created_at))}</span></div>
        <div class="out-main">
          <div class="out-video"><video class="out-player" controls preload="none" poster="${posterUrl}" src="${videoUrl}" playsinline></video></div>
          <div class="out-side">
            <div class="out-title">${esc(o.title || '重炼新片')}</div>
            <div class="out-specs"><span class="meta-chip"><b>${o.width || '?'}×${o.height || '?'}</b></span><span class="meta-chip"><b>${Number(o.duration || 0).toFixed(1)}s</b></span><span class="meta-chip">${fmtSize(o.size)}</span><span class="meta-chip">${esc(bgName)}</span><span class="meta-chip">${esc(voiceName)}</span>${o.timing?.mode === 'voice' ? `<span class="meta-chip">节奏同步 <b>×${Number(o.timing.scale || 1).toFixed(2)}</b></span>` : ''}</div>
            <p class="out-desc">${esc(desc)}${o.audio?.sfx_count ? ` · ${o.audio.sfx_count} 个卡点音效` : ''}</p>
            <div class="out-actions"><a class="btn btn-primary btn-sm" href="${videoUrl}" download="${esc((o.title || 'pianforge').replace(/[\\\\/:*?"<>|]/g, '_').slice(0, 24) || 'pianforge')}_${esc(o.id || 'new')}.mp4" target="_blank" rel="noopener">${icon('download', 'ic-sm')} 下载成片</a>${o.poster ? `<a class="btn btn-ghost btn-sm" href="${posterUrl}" download="cover_${esc(o.id || 'new')}.jpg" target="_blank" rel="noopener">${icon('image', 'ic-sm')} 下载封面</a>` : ''}</div>
          </div>
        </div>
      </article>`;
    }).join('');
    return `<section class="outputs" id="outputsSection">
      <div class="outputs-head"><h2>${icon('flame')} 出炉成片 <span class="badge badge-orange">${outs.length} 条</span></h2><span>${outs.length ? '最新成片排在最前 · 点击播放器即可预览' : '第一条重炼成片会出现在这里'}</span></div>
      ${outs.length ? `<div class="outputs-grid">${cards}</div>` : `<div class="out-empty">还没有成片。配好右边的「重炼台」，点击「开始重炼新片」，约 15–40 秒后就能在这里预览、下载视频和封面。</div>`}
    </section>`;
  }

  function restoreOutputVideos() {
    $$('.out-player').forEach((v) => { /* 仅占位：让播放器保持无自动预加载，用户点击才拉流 */ });
  }

  /* ---------- 进度与任务 ---------- */
  function updateJobUI(job) {
    const isAn = job.kind === 'analyze';
    const boxId = isAn ? 'analyzeJob' : 'genJob';
    const box = document.getElementById(boxId);
    if (!box) return;
    const pct = clamp(Number(job.pct) || 0, 0, 100);
    const fill = box.querySelector('.fill'); if (fill) fill.style.width = `${pct}%`;
    const pctEl = box.querySelector('.job-pct'); if (pctEl) pctEl.textContent = `${Math.round(pct)}%`;
    const msg = box.querySelector('.jobmsg');
    if (msg) msg.textContent = `${job.stage || (isAn ? '正在拆解' : '正在合成')}${job.message ? ' · ' + job.message : ''}`;
    if (isAn) {
      const steps = box.querySelectorAll('.jobstep');
      const thresholds = [7, 20, 36, 52, 70, 86];
      steps.forEach((s, i) => s.classList.toggle('on', pct >= thresholds[i]));
    }
  }

  function onJobDone(job) {
    const pid = job.project_id;
    return (async () => {
      await refreshProjects();
      if (job.kind === 'analyze') delete state.recipes[pid];
      if (state.project?.id === pid) {
        if (job.kind === 'analyze') {
          await loadProject(pid, { keepRecipe: false });
          toast('拆解完成，配方已生成。可以开始调配新片了。', 'ok');
        } else {
          await loadProject(pid, { keepRecipe: true });
          toast('新片出炉！已加入下方成片列表。', 'ok');
          setTimeout(() => { const el = $('#outputsSection'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' }); }, 260);
        }
      } else {
        renderProjectList();
        toast(job.kind === 'analyze' ? '后台拆解完成：配方已生成' : '后台生成完成：新片已入炉', 'ok');
      }
    })();
  }

  async function pollJob(job) {
    const ticket = Symbol('poll');
    pollTickets.add(ticket);
    const key = keyOfJob(job);
    let failures = 0;
    try {
      while (pollTickets.has(ticket)) {
        await sleep(650);
        if (!pollTickets.has(ticket)) return;
        let cur;
        try {
          cur = await api(`/api/jobs/${job.id}`);
          failures = 0;
        } catch (e) {
          failures += 1;
          if (failures >= 4) throw new Error('任务状态丢失（服务可能已重启）');
          continue;
        }
        const holder = state.jobs[key];
        if (!holder || holder.id !== job.id) return;
        state.jobs[key] = { ...holder, ...cur };
        if (state.project?.id === job.project_id) updateJobUI(cur);
        if (cur.status === 'done' || cur.status === 'error') {
          delete state.jobs[key];
          delete state.jobErrors[key];
          if (cur.status === 'error') {
            if (state.project?.id === job.project_id && cur.kind === 'generate') syncRecipeFromDom();
            state.jobErrors[key] = cur.error || '任务执行失败';
            if (state.project?.id === job.project_id) render();
            toast(`${cur.kind === 'analyze' ? '拆解' : '生成'}失败：${state.jobErrors[key]}`, 'err', 7000);
          } else {
            await onJobDone({ ...job, ...cur });
          }
          return;
        }
      }
    } catch (e) {
      const holder = state.jobs[key];
      if (holder && holder.id === job.id) {
        delete state.jobs[key];
        state.jobErrors[key] = e.message || '任务状态丢失';
        if (state.project?.id === job.project_id) render();
        toast(e.message || '任务状态丢失', 'err');
      }
    } finally {
      pollTickets.delete(ticket);
    }
  }

  function adoptJob(job) {
    if (!job?.id) return;
    state.jobs[keyOfJob(job)] = job;
    renderProjectList();
    pollJob(job);
  }

  async function startAnalyze(pid) {
    pid = pid || state.project?.id;
    if (!pid) return;
    if (state.jobs[jobKey(pid, 'analyze')]) { toast('这条参考片正在拆解中，请稍候…', 'info'); return; }
    delete state.jobErrors[jobKey(pid, 'analyze')];
    try {
      const job = await api(`/api/projects/${pid}/analyze`, { method: 'POST' });
      if (state.project?.id === pid) { const probe = { ...job, kind: 'analyze', project_id: pid }; state.jobs[jobKey(pid, 'analyze')] = probe; render(); }
      else { state.jobs[jobKey(pid, 'analyze')] = { ...job, kind: 'analyze', project_id: pid }; }
      renderProjectList();
      pollJob({ ...job, kind: job.kind || 'analyze', project_id: job.project_id || pid });
      return job.id;
    } catch (e) {
      toast('无法启动拆解：' + e.message, 'err');
      return null;
    }
  }

  async function waitAutoAnalyze(jobId) {
    // 文件夹导入时一条接一条自动拆解；结果仍由 pollJob / onJobDone 统一刷新界面
    for (let i = 0; i < 2400; i += 1) {
      await sleep(750);
      try {
        const cur = await api(`/api/jobs/${jobId}`);
        if (cur.status === 'done' || cur.status === 'error') { await sleep(150); return cur; }
      } catch (e) { return null; }
    }
    return null;
  }

  async function autoAnalyzeQueue(ids) {
    const queue = [...new Set(ids || [])];
    for (const pid of queue) {
      const jobId = await startAnalyze(pid);
      if (jobId) await waitAutoAnalyze(jobId);
    }
  }

  async function deleteCurrentProject() {
    const p = state.project; if (!p) return;
    if (state.jobs[jobKey(p.id, 'analyze')] || state.jobs[jobKey(p.id, 'gen')]) { toast('这个项目还有任务在运行，请等它完成再移除。', 'info'); return; }
    if (!window.confirm(`移除「${prettyName(p)}」？\n\n会删除它的参考片副本、拆解配方和已生成成片，且不可恢复。`)) return;
    showBusy('正在移除项目…');
    try {
      await api(`/api/projects/${p.id}`, { method: 'DELETE' });
      delete state.recipes[p.id];
      hideBusy();
      await refreshProjects();
      showHome();
      toast('已移除「' + prettyName(p) + '」', 'ok');
    } catch (e) { hideBusy(); toast('移除失败：' + e.message, 'err'); }
  }

  /* ---------- 配方表单同步 ---------- */
  function syncRecipeFromDom() {
    const r = state.recipe;
    const form = $('#recipeForm');
    if (!r || !form) return;
    const hookEl = $('#hookInput'); if (hookEl) r.hook = hookEl.value;
    const titleEl = $('#titleInput'); if (titleEl) r.title = titleEl.value;
    const labelEls = $$('.label-input', form);
    if (labelEls.length) r.labels = labelEls.slice(0, 12).map((el) => el.value);
    const durEl = $('#durationInput'); if (durEl) r.duration = durEl.value;
    const seedEl = $('#seedInput'); if (seedEl) r.seed = seedEl.value;
    const tsEl = $('#textScaleInput'); if (tsEl) r.text_size_scale = Number(tsEl.value);
    const fillEl = $('#fillInput'); if (fillEl) r.fill = fillEl.value;
    const strokeEl = $('#strokeInput'); if (strokeEl) r.stroke = strokeEl.value;
    const spEls = $$('.sp-check', form);
    if (spEls.length) r.sprite_ids = spEls.filter((el) => el.checked).map((el) => el.dataset.id);
    else r.sprite_ids = [];
    const vp = $('input[name="voiceProvider"]:checked', form);
    if (vp) r.voice.provider = vp.value;
    const vs = $('#voiceSelect'); if (vs) r.voice.voice = vs.value;
    const vr = $('#voiceRate'); if (vr) r.voice.rate = vr.value;
    const vpitch = $('#voicePitch'); if (vpitch) r.voice.pitch = vpitch.value;
    const sfx = $('#sfxInput'); if (sfx) r.sfx = sfx.checked;
    const syncTiming = $('#syncTimingInput'); if (syncTiming) r.sync_timing = syncTiming.checked;
  }

  function updateCharCount() {
    const el = $('#hookInput'), c = $('#hookCount');
    if (el && c) c.textContent = `${el.value.length} / 400`;
  }
  function updatePreviewText() {
    const el = $('#previewText'), r = state.recipe;
    if (!el || !r) return;
    const first = (r.labels || []).find((x) => String(x || '').trim());
    const text = String(first || r.hook || '新片标题').trim().slice(0, 12) || '新片标题';
    el.textContent = text;
    el.style.color = r.fill;
    el.style.webkitTextStroke = `3px ${r.stroke}`;
    el.style.fontSize = `${Math.round(23 * (Number(r.text_size_scale) || 1))}px`;
  }
  function updateSwatches() {
    const r = state.recipe; if (!r) return;
    $$('.swatch[data-kind="fill"]').forEach((el) => el.classList.toggle('active', el.dataset.color.toUpperCase() === String(r.fill).toUpperCase()));
    $$('.swatch[data-kind="stroke"]').forEach((el) => el.classList.toggle('active', el.dataset.color.toUpperCase() === String(r.stroke).toUpperCase()));
  }
  function updateSpritePickCount() {
    const r = state.recipe; if (!r) return;
    const c = $('#spritePickCount'); const total = $$('.sp-check').length;
    if (c) c.textContent = `已选 ${r.sprite_ids.length} / ${total}`;
  }

  /* ---------- 文案助手 ---------- */
  async function runCopyGenerate(btn) {
    const fmt = $('#copyFormat')?.value || 'auto';
    const body = { format: fmt, topic: $('#copyTopic')?.value || '', option_a: $('#copyA')?.value || '', option_b: $('#copyB')?.value || '', option_c: $('#copyC')?.value || '' };
    if (fmt === 'auto' && !body.topic && !body.option_a && !body.option_b) { toast('先填一个主题或选项，文案助手才知道往哪个方向写。', 'info'); return; }
    const old = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>正在起稿…';
    try {
      syncRecipeFromDom();
      const data = await api('/api/copy/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const r = state.recipe;
      r.hook = data.hook_text || r.hook;
      const newLabels = data.labels || [];
      const filledCount = Math.min(newLabels.length, r.labels.length, 12);
      newLabels.slice(0, 12).forEach((v, i) => { if (i < r.labels.length) r.labels[i] = v; });
      const hookEl = $('#hookInput'); if (hookEl) hookEl.value = r.hook;
      $$('.label-input').forEach((inp) => { const i = Number(inp.dataset.index); if (i < r.labels.length) inp.value = r.labels[i]; });
      updateCharCount(); updatePreviewText();
      const toastEl = $('#toast');
      toast(`已生成「${data.format_label || '本地模板'}」文案，并填入口播与 ${filledCount} 个标签。`, 'ok');
    } catch (e) { toast('生成文案失败：' + e.message, 'err'); }
    finally { if (btn) { btn.disabled = false; btn.innerHTML = old; } }
  }

  /* ---------- 上传素材 ---------- */
  async function uploadProjectFile(file) {
    if (!file) return;
    if (!videoExtRe.test(file.name || '')) { toast('请选择视频文件（mp4 / mov / mkv / avi / webm / m4v / flv）。', 'err'); return; }
    showBusy('正在导入参考片…', file.name);
    try {
      const fd = new FormData(); fd.append('file', file);
      const proj = await api('/api/projects/upload', { method: 'POST', body: fd });
      hideBusy(); await refreshProjects(); toast(`已导入：${file.name}`, 'ok');
      await selectProject(proj.id);
      startAnalyze(proj.id);  // 导入完成即自动拆解，无需再点按钮
    } catch (e) { hideBusy(); toast('导入失败：' + e.message, 'err', 6500); }
  }

  async function importFromPath(asFolder, selectedPath = null) {
    const input = $('#pathInput'); const path = (selectedPath ?? input?.value ?? '').trim();
    if (!path) { toast('请先填写本机视频路径，例如 D:\\shipin', 'err'); return; }
    showBusy(asFolder ? '正在扫描并导入文件夹…' : '正在导入单个参考片…', path);
    try {
      let data;
      if (asFolder) data = await api('/api/projects/import-folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) });
      else data = await api('/api/projects/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path }) });
      hideBusy(); await refreshProjects();
      if (asFolder) {
        toast(`文件夹导入完成：${data.count} 条参考片（已导入过的自动跳过，不会重复复制）。`, 'ok');
        const freshIds = data.new_ids || [];
        const target = freshIds.length ? { id: freshIds[0] } : (data.projects || [])[0];
        if (target?.id) {
          // 先打开第一条新片，再在后台逐条自动拆解其余新片；重复导入的旧片不重跑
          if (freshIds.length) { await selectProject(freshIds[0]); autoAnalyzeQueue(freshIds); }
          else await selectProject(target.id);
        }
      } else {
        toast('导入成功：' + prettyName(data), 'ok');
        if (data.id) { await selectProject(data.id); startAnalyze(data.id); }
      }
    } catch (e) { hideBusy(); toast('导入失败：' + e.message, 'err', 6500); }
  }

  async function handleAssetUpload(kind, file) {
    if (!file) return;
    const p = state.project; if (!p) return;
    syncRecipeFromDom();
    const labelsMap = { bg: '底图', voice: '配音', bgm: '配乐' };
    showBusy(`正在上传${labelsMap[kind] || '素材'}…`, file.name);
    try {
      const fd = new FormData(); fd.append('file', file);
      const asset = await api(`/api/projects/${p.id}/assets?kind=${kind}`, { method: 'POST', body: fd });
      const fresh = await api(`/api/projects/${p.id}`);
      state.project = fresh;
      const r = state.recipe;
      if (kind === 'bg') { r.background = { kind: 'asset', asset_id: asset.id, name: asset.name }; r._activeAssetTab = 'assets'; }
      else if (kind === 'voice') { r.voice = { ...r.voice, provider: 'upload', asset_id: asset.id, name: asset.name }; }
      else if (kind === 'bgm') { r.bgm = { source: 'asset', asset_id: asset.id, name: asset.name }; }
      hideBusy(); render(); renderProjectList();
      toast(`已上传${labelsMap[kind] || '素材'}并自动选用：${asset.name}`, 'ok');
    } catch (e) { hideBusy(); toast('上传失败：' + e.message, 'err', 6500); }
  }

  /* ---------- 生成新片 ---------- */
  async function handleGenerate() {
    const p = state.project; if (!p) return;
    if (p.status !== 'analyzed') { toast('请先完成拆解，再重炼新片。', 'info'); return; }
    const key = jobKey(p.id, 'gen');
    if (state.jobs[key]) { toast('已经有一锅在炼了，等它出炉再开下一锅吧。', 'info'); return; }
    syncRecipeFromDom();
    const r = state.recipe;
    // 保留空串占位：清空原槽只隐藏该条，不让后面的标签顶到前一个槽位；末尾空串由渲染器忽略
    const rawLabels = (r.labels || []).map((x) => String(x || '').trim()).slice(0, 12);
    const labels = rawLabels.filter(Boolean);
    const hook = String(r.hook || '').trim();
    if (r.background.kind === 'asset' && !r.background.asset_id) { toast('还没有选中底图素材，请重新选择或上传一张。', 'err'); return; }
    if (r.voice.provider === 'upload' && !r.voice.asset_id) { toast('请先上传并选中一段配音音频，或切换成 AI 配音。', 'err'); return; }
    if (r.bgm.source === 'asset' && !r.bgm.asset_id) { toast('请先上传并选中一首配乐，或切换成原片尾乐 / 不要配乐。', 'err'); return; }
    if (!/^#[0-9a-fA-F]{6}$/.test(String(r.fill)) || !/^#[0-9a-fA-F]{6}$/.test(String(r.stroke))) { toast('文字填充色或描边色格式不对，请重新选择颜色。', 'err'); return; }
    const dur = Number(r.duration);
    if (!isFinite(dur) || dur < 1.5 || dur > 80) { toast('成片时长需要在 1.5–80 秒之间。', 'err'); return; }
    const voice = r.voice.provider === 'upload'
      ? { provider: 'upload', asset_id: r.voice.asset_id }
      : r.voice.provider === 'edge' ? { provider: 'edge', voice: r.voice.voice || 'zh-CN-XiaoxiaoNeural', rate: r.voice.rate || '+10%', pitch: r.voice.pitch || '+0Hz' } : { provider: 'none' };
    const background = r.background.kind === 'asset' ? { kind: 'asset', asset_id: r.background.asset_id } : { kind: 'reference' };
    const bgm = r.bgm.source === 'asset' ? { source: 'asset', asset_id: r.bgm.asset_id } : { source: r.bgm.source || 'ref' };
    const spriteIds = new Set((p.sprites || []).map((s) => s.id));
    const payload = {
      hook_text: hook, title: String(r.title || '').trim(), labels: rawLabels,
      background, sprite_ids: (r.sprite_ids || []).filter((id) => spriteIds.has(id)),
      voice, bgm, sfx: !!r.sfx, sync_timing: r.sync_timing !== false, duration: Math.round(dur * 100) / 100,
      fill: r.fill, stroke: r.stroke, text_size_scale: Number(r.text_size_scale) || 1,
    };
    if (String(r.seed || '').trim() !== '' && isFinite(Number(r.seed))) payload.seed = Number(r.seed);
    if (!hook && !labels.length) { toast('新口播和新标签都是空的，成片会只有画面和配乐。', 'info'); }

    delete state.jobErrors[key];
    const btn = $('#btnGenerate');
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span>正在排队…'; }
    try {
      const job = await api(`/api/projects/${p.id}/generate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
      const fullJob = { ...job, kind: 'generate', project_id: job.project_id || p.id };
      state.jobs[key] = fullJob;
      render();
      pollJob(fullJob);
    } catch (e) {
      state.jobErrors[key] = e.message || '生成请求失败';
      render(); toast('生成失败：' + state.jobErrors[key], 'err', 6500);
    }
  }

  /* ---------- 手动抠图台 ---------- */
  function refreshInspector() {
    const p = state.project; if (!p) return;
    const pane = $('#inspectorPane'); if (!pane) return;
    $$('.tab-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === state.activeTab));
    pane.innerHTML = renderPane(p, state.activeTab);
    bindPaneEvents();
  }

  function bindPaneEvents() {
    if (state.activeTab !== 'sprites') return;
    const c = $('#cutCanvas');
    if (c) {
      bindCutPointer(c);
      if (cutState.frame) { const ph = $('#cutPlaceholder'); if (ph) ph.classList.add('hidden'); redrawCutout(); updateCutControls(); }
    }
  }

  function closeCutStudio() {
    state.cutOpen = false; cutState.frame = null; cutState.rect = null; cutState.busy = false; cutState.dragging = false;
    refreshInspector();
  }

  function openCutStudio() {
    const p = state.project; if (!p) return;
    syncRecipeFromDom();
    resetCutState(p);
    state.cutOpen = true; state.activeTab = 'sprites';
    refreshInspector();
    setTimeout(() => { const el = $('.cut-studio'); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' }); }, 80);
  }

  function updateCutControls() {
    const info = $('#cutCoords'); const btn = $('#btnCutConfirm');
    const r = cutState.rect;
    if (info) {
      if (!cutState.frame) info.textContent = '尚未截帧';
      else if (!r || r.w < 6 || r.h < 6) info.textContent = '在画面上按住拖拽，框住目标';
      else info.textContent = `X ${Math.round(r.x)} · Y ${Math.round(r.y)} · ${Math.round(r.w)}×${Math.round(r.h)} px`;
    }
    if (btn && !cutState.busy) btn.disabled = !(cutState.frame && r && r.w >= 8 && r.h >= 8);
  }

  function redrawCutout() {
    const c = $('#cutCanvas'); if (!c || !cutState.frame) return;
    const ctx = c.getContext('2d');
    const W = c.width, H = c.height;
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(cutState.frame, 0, 0, W, H);
    const r = cutState.rect;
    if (r && r.w > 0 && r.h > 0) {
      ctx.save();
      ctx.fillStyle = 'rgba(255,122,47,.16)'; ctx.fillRect(r.x, r.y, r.w, r.h);
      ctx.setLineDash([11, 8]); ctx.lineWidth = Math.max(4, W / 140); ctx.strokeStyle = '#ff9d52'; ctx.strokeRect(r.x, r.y, r.w, r.h);
      ctx.setLineDash([]); ctx.fillStyle = '#ffb066';
      const hs = Math.max(10, W / 48);
      [[r.x, r.y], [r.x + r.w, r.y], [r.x, r.y + r.h], [r.x + r.w, r.y + r.h]].forEach(([x, y]) => { ctx.fillRect(x - hs / 2, y - hs / 2, hs, hs); });
      ctx.restore();
    }
  }

  function bindCutPointer(canvas) {
    if (canvas.dataset.bound === '1') { if (cutState.frame) { updateCutControls(); if (cutState.rect) updateCutControls(); } return; }
    canvas.dataset.bound = '1';
    const pos = (e) => {
      const r = canvas.getBoundingClientRect();
      return { x: clamp((e.clientX - r.left) * canvas.width / Math.max(1, r.width), 0, canvas.width), y: clamp((e.clientY - r.top) * canvas.height / Math.max(1, r.height), 0, canvas.height) };
    };
    canvas.addEventListener('pointerdown', (e) => {
      if (!cutState.frame || cutState.busy) return;
      e.preventDefault();
      try { canvas.setPointerCapture(e.pointerId); } catch (err) {}
      cutState.dragging = true; cutState.start = pos(e); cutState.rect = { x: cutState.start.x, y: cutState.start.y, w: 0, h: 0 };
      redrawCutout(); updateCutControls();
    });
    canvas.addEventListener('pointermove', (e) => {
      if (!cutState.dragging || !cutState.start) return;
      const q = pos(e), s = cutState.start;
      cutState.rect = { x: Math.min(s.x, q.x), y: Math.min(s.y, q.y), w: Math.abs(q.x - s.x), h: Math.abs(q.y - s.y) };
      redrawCutout(); updateCutControls();
    });
    const finish = (e) => {
      if (!cutState.dragging) return;
      cutState.dragging = false;
      if (e && e.clientX != null) { const q = pos(e), s = cutState.start; if (s) cutState.rect = { x: Math.min(s.x, q.x), y: Math.min(s.y, q.y), w: Math.abs(q.x - s.x), h: Math.abs(q.y - s.y) }; }
      if (cutState.rect && (cutState.rect.w < 6 || cutState.rect.h < 6)) cutState.rect = null;
      redrawCutout(); updateCutControls();
    };
    canvas.addEventListener('pointerup', finish);
    canvas.addEventListener('pointercancel', finish);
  }

  function seekMedia(video, t) {
    return new Promise((resolve) => {
      let done = false;
      const finish = () => { if (!done) { done = true; resolve(); } };
      video.addEventListener('seeked', finish, { once: true });
      try { video.currentTime = t; } catch (e) { finish(); }
      setTimeout(finish, 1600);
    });
  }

  async function grabCutFrame() {
    const p = state.project; if (!p || cutState.busy) return;
    const timeEl = $('#cutTime');
    let t = timeEl ? parseFloat(timeEl.value) : cutState.t;
    const dur = Number(p.meta?.duration || 8);
    if (!isFinite(t)) t = Math.min(dur * 0.35, 2);
    t = clamp(t, 0, Math.max(0, dur - 0.05));
    cutState.t = t;
    const btn = $('#btnCutGrab'); const old = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 截帧中…'; }
    try {
      const v = document.createElement('video');
      v.src = mediaUrl(p.id, p.reference.file); v.muted = true; v.preload = 'auto'; v.playsInline = true;
      await new Promise((resolve, reject) => {
        let done = false;
        const ok = () => { if (!done) { done = true; resolve(); } };
        const bad = () => { if (!done) { done = true; reject(new Error('读取参考视频帧失败')); } };
        v.addEventListener('loadeddata', ok, { once: true }); v.addEventListener('error', bad, { once: true });
        v.load();
        setTimeout(ok, 4500);
      });
      await seekMedia(v, t);
      const W = Math.round(Number(p.meta.width) || v.videoWidth || 720);
      const H = Math.round(Number(p.meta.height) || v.videoHeight || 1080);
      const tmp = document.createElement('canvas'); tmp.width = W; tmp.height = H;
      tmp.getContext('2d').drawImage(v, 0, 0, W, H);
      cutState.frame = tmp; cutState.rect = null; cutState.t = t; cutState.dragging = false;
      if (timeEl) timeEl.value = t.toFixed(2);
      $('#cutPlaceholder')?.classList.add('hidden');
      redrawCutout(); updateCutControls();
      const tip = $('#cutCoords'); if (tip) tip.textContent = '在画面上按住拖拽，框住目标';
    } catch (e) {
      toast(e.message || '截帧失败', 'err');
    } finally {
      if (btn) { btn.disabled = false; btn.innerHTML = old; }
    }
  }

  async function confirmCutout() {
    const p = state.project; if (!p || cutState.busy) return;
    const r = cutState.rect;
    if (!cutState.frame || !r || r.w < 8 || r.h < 8) { toast('先在截出的画面上拖拽框住要抠出的目标。', 'info'); return; }
    cutState.busy = true;
    syncRecipeFromDom();
    const btn = $('#btnCutConfirm'); if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spin"></span>抠图中…'; }
    try {
      const box = [Math.round(r.x), Math.round(r.y), Math.round(r.w), Math.round(r.h)];
      const res = await api(`/api/projects/${p.id}/cutout`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ t: cutState.t, box }) });
      state.project = res.project;
      if (state.recipe && !state.recipe.sprite_ids.includes(res.sprite.id)) state.recipe.sprite_ids.push(res.sprite.id);
      state.cutOpen = false; cutState.frame = null; cutState.rect = null; cutState.busy = false;
      state.activeTab = 'sprites';
      render(); refreshProjects();
      toast(`已抠出图层 ${res.sprite.id}，自动勾选进新片配方。可以继续在左侧补抠，或直接开始重炼。`, 'ok', 6000);
    } catch (e) {
      cutState.busy = false;
      if (btn) { btn.innerHTML = '抠成透明图层'; }
      updateCutControls();
      toast('抠图失败：' + e.message, 'err', 6500);
    }
  }

  /* ---------- 事件委托 ---------- */
  function bindStaticEvents() {
    $('#brandHome')?.addEventListener('click', showWorkshop);
    $('#btnWorkshop')?.addEventListener('click', showWorkshop);
    $('#btnPick')?.addEventListener('click', () => pickLegacyProject(false));
    $('#btnPickNativeFolder')?.addEventListener('click', () => pickLegacyProject(true));
    $('#fileRef')?.addEventListener('change', (e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) uploadProjectFile(f); });
    $('#btnImportFile')?.addEventListener('click', () => importFromPath(false));
    $('#btnImportFolder')?.addEventListener('click', () => importFromPath(true));
    $('#pathInput')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); importFromPath(true); } });
    $('#projectList')?.addEventListener('click', (e) => { const el = e.target.closest('.proj-item'); if (el && el.dataset.pid) selectProject(el.dataset.pid); });

    const main = $('#main');
    main?.addEventListener('click', onMainClick);
    main?.addEventListener('input', onMainInput);
    main?.addEventListener('change', onMainChange);
    main?.addEventListener('submit', (e) => { e.preventDefault(); });

    window.addEventListener('dragenter', (e) => {
      if (state.view === 'workshop') return;
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes('Files')) return;
      e.preventDefault(); dragDepth += 1; showDropOverlay();
    });
    window.addEventListener('dragover', (e) => { if (state.view === 'workshop') return; if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
    window.addEventListener('dragleave', () => { if (state.view === 'workshop') return; dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) hideDropOverlay(); });
    window.addEventListener('drop', (e) => {
      if (state.view === 'workshop') return;
      if (!e.dataTransfer) return;
      e.preventDefault(); dragDepth = 0; hideDropOverlay();
      const f = Array.from(e.dataTransfer.files || []).find((x) => videoExtRe.test(x.name || '')) || e.dataTransfer.files?.[0];
      if (f) uploadProjectFile(f);
    });
  }

  function showDropOverlay() {
    if ($('#dropOverlay')) return;
    const d = document.createElement('div'); d.id = 'dropOverlay'; d.className = 'drop-overlay';
    d.innerHTML = `<div>${icon('upload')}松开鼠标，投进片炉<span>支持 MP4 / MOV / MKV / AVI / WebM 等视频格式</span></div>`;
    document.body.appendChild(d);
  }
  function hideDropOverlay() { $('#dropOverlay')?.remove(); }

  function onMainClick(e) {
    if (state.view === 'workshop') return;
    const tabBtn = e.target.closest('.tab-btn');
    if (tabBtn) { if (state.activeTab !== tabBtn.dataset.tab) { state.activeTab = tabBtn.dataset.tab; refreshInspector(); } return; }
    const el = e.target.closest('[data-action]'); if (!el) return;
    const act = el.dataset.action;
    if (act === 'pick') { pickLegacyProject(false); return; }
    if (act === 'open') { selectProject(el.dataset.pid); return; }
    if (act === 'back') { showHome(); return; }
    if (act === 'analyze') { startAnalyze(); return; }
    if (act === 'delete') { deleteCurrentProject(); return; }
    if (act === 'copy-toggle') {
      const box = $('#copyHelper'); if (!box) return;
      box.classList.toggle('hidden');
      const caret = $('#copyCaret'); if (caret) caret.style.transform = box.classList.contains('hidden') ? '' : 'rotate(180deg)';
      if (!box.classList.contains('hidden')) { const inp = $('#copyTopic'); if (inp) setTimeout(() => inp.focus(), 30); }
      return;
    }
    if (act === 'copy-run') { runCopyGenerate(el); return; }
    if (act === 'gen-run') { handleGenerate(); return; }
    if (act === 'label-add') {
      syncRecipeFromDom(); const r = state.recipe;
      if (r.labels.length >= 12) { toast('最多 12 条标签；可以清空不用的槽位再添加。', 'info'); return; }
      r.labels.push(''); render();
      setTimeout(() => { const inputs = $$('.label-input'); const last = inputs[inputs.length - 1]; if (last) { last.focus(); last.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); } }, 40);
      return;
    }
    if (act === 'label-clear' || act === 'label-remove') {
      syncRecipeFromDom(); const r = state.recipe; const idx = Number(el.dataset.index);
      const texts = (state.project?.texts || []);
      if (act === 'label-remove' && idx >= texts.length) r.labels.splice(idx, 1);
      else if (idx >= 0 && idx < r.labels.length) r.labels[idx] = '';
      render();
      setTimeout(() => { const inp = $$('.label-input')[Math.min(idx, r.labels.length - 1)]; if (inp) inp.focus(); }, 40);
      return;
    }
    if (act === 'bg-tab') {
      const mode = el.dataset.mode; syncRecipeFromDom();
      const r = state.recipe; r._activeAssetTab = mode;
      if (mode === 'ref') r.background = { kind: 'reference' };
      else if (mode === 'upload') r.background = { kind: 'upload' };
      else if (mode === 'assets') { if (!(r.background.kind === 'asset' && r.background.asset_id)) r.background = { kind: 'reference' }; }
      render(); return;
    }
    if (act === 'pick-bg') {
      syncRecipeFromDom(); const id = el.dataset.id;
      const a = (state.project.user_assets || []).find((x) => x.id === id && x.kind === 'bg');
      if (a) { state.recipe.background = { kind: 'asset', asset_id: a.id, name: a.name }; state.recipe._activeAssetTab = 'assets'; }
      render(); return;
    }
    if (act === 'bgm-mode') {
      const mode = el.dataset.mode; if (mode === 'ref' && !state.project.audio?.bgm_clip) return;
      syncRecipeFromDom(); const r = state.recipe;
      if (mode === 'ref') r.bgm = { source: 'ref' };
      else if (mode === 'none') r.bgm = { source: 'none' };
      else {
        const assets = (state.project.user_assets || []).filter((a) => a.kind === 'bgm');
        const keep = assets.find((a) => a.id === r.bgm.asset_id) || assets[0];
        r.bgm = keep ? { source: 'asset', asset_id: keep.id, name: keep.name } : { source: 'asset' };
      }
      render(); return;
    }
    if (act === 'pick-voice') {
      syncRecipeFromDom(); const id = el.dataset.id; const a = (state.project.user_assets || []).find((x) => x.id === id && x.kind === 'voice');
      if (a) state.recipe.voice = { ...state.recipe.voice, provider: 'upload', asset_id: a.id, name: a.name };
      render(); return;
    }
    if (act === 'pick-bgm') {
      syncRecipeFromDom(); const id = el.dataset.id; const a = (state.project.user_assets || []).find((x) => x.id === id && x.kind === 'bgm');
      if (a) state.recipe.bgm = { source: 'asset', asset_id: a.id, name: a.name };
      render(); return;
    }
    if (act === 'sprite-all') {
      syncRecipeFromDom(); const checks = $$('.sp-check');
      const allOn = checks.length > 0 && checks.every((c) => c.checked);
      checks.forEach((c) => { c.checked = !allOn; });
      state.recipe.sprite_ids = checks.filter((c) => c.checked).map((c) => c.dataset.id);
      el.textContent = allOn ? '全选' : '全不选';
      updateSpritePickCount(); return;
    }
    if (act === 'swatch-fill' || act === 'swatch-stroke') {
      const r = state.recipe; const color = el.dataset.color;
      if (act === 'swatch-fill') { r.fill = color; const inp = $('#fillInput'); if (inp) inp.value = color; }
      else { r.stroke = color; const inp = $('#strokeInput'); if (inp) inp.value = color; }
      updateSwatches(); updatePreviewText(); return;
    }
    if (act === 'cut-open') { openCutStudio(); return; }
    if (act === 'cut-close') { closeCutStudio(); return; }
    if (act === 'cut-grab') { grabCutFrame(); return; }
    if (act === 'cut-confirm') { confirmCutout(); return; }
  }

  function onMainInput(e) {
    if (state.view === 'workshop') return;
    const t = e.target; const r = state.recipe; if (!r) return;
    if (t.id === 'hookInput') { r.hook = t.value; updateCharCount(); updatePreviewText(); }
    else if (t.classList.contains('label-input')) { r.labels[Number(t.dataset.index)] = t.value; updatePreviewText(); }
    else if (t.id === 'titleInput') r.title = t.value;
    else if (t.id === 'durationInput') r.duration = t.value;
    else if (t.id === 'seedInput') r.seed = t.value;
    else if (t.id === 'textScaleInput') { r.text_size_scale = Number(t.value); const el = $('#textScaleVal'); if (el) el.textContent = Number(t.value).toFixed(2) + '×'; updatePreviewText(); }
    else if (t.id === 'fillInput' || t.id === 'strokeInput') {
      const f = $('#fillInput'), s = $('#strokeInput');
      if (f) r.fill = f.value; if (s) r.stroke = s.value;
      updateSwatches(); updatePreviewText();
    }
  }

  function onMainChange(e) {
    if (state.view === 'workshop') return;
    const t = e.target; const r = state.recipe; if (!r) return;
    if (t.type === 'file') {
      const kind = t.dataset.kind; const file = t.files && t.files[0]; const id = t.id;
      if (file) { syncRecipeFromDom(); handleAssetUpload(kind, file); }
      return;
    }
    if (!t.closest('#recipeForm')) return;
    syncRecipeFromDom();
    if (t.name === 'voiceProvider') {
      const val = t.value;
      if (val === 'upload' && !r.voice.asset_id) {
        const first = (state.project.user_assets || []).find((a) => a.kind === 'voice');
        if (first) r.voice = { ...r.voice, provider: 'upload', asset_id: first.id, name: first.name };
      }
      if (val === 'edge' && !r.voice.voice) r.voice.voice = state.voices[0]?.id || 'zh-CN-XiaoxiaoNeural';
      render(); return;
    }
    if (t.classList.contains('sp-check')) { updateSpritePickCount(); return; }
    if (t.id === 'sfxInput' || t.id === 'voiceSelect' || t.id === 'voiceRate' || t.id === 'voicePitch') { /* 已同步进 recipe */ return; }
  }

  document.addEventListener('DOMContentLoaded', boot);
  if (document.readyState !== 'loading') boot();
})();
