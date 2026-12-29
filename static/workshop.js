/* ============================================================
   片炉 PianForge · 模板换背景工坊
   只需换背景：模板里的主角、贴纸、文字、特效节奏、原声都不动。
   ============================================================ */
(function () {
  'use strict';

  const ICON = (name, cls = '') =>
    `<svg class="ic ${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;

  const esc = (v) =>
    String(v == null ? '' : v).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const fmtDur = (s) => {
    const n = Number(s);
    if (!isFinite(n) || n <= 0) return '—';
    if (n < 60) return n.toFixed(n < 10 ? 1 : 0) + 's';
    const m = Math.floor(n / 60), r = Math.round(n % 60);
    return `${m}:${String(r).padStart(2, '0')}`;
  };
  const fmtBytes = (n) => {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  };
  const fmtPct = (n) => (n == null || !isFinite(Number(n)) ? '—' : Number(n).toFixed(1) + '%');
  const fmtSec = (n) => (n == null || !isFinite(Number(n)) ? '—' : Number(n).toFixed(1) + 's');
  const pad2 = (n) => String(n).padStart(2, '0');
  const fmtTime = (ts) => {
    if (!ts) return '—';
    const d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '—';
    return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  };
  const shortId = (id) => String(id || '');

  const TPL_STATUS = {
    pending: ['待准备', 'badge-muted'],
    queued: ['排队中', 'badge-violet'],
    extracting: ['拆层中', 'badge-orange'],
    ready: ['模板就绪', 'badge-green'],
    failed: ['准备失败', 'badge-pink'],
  };
  const JOB_STATUS = {
    queued: ['排队中', 'badge-violet'],
    running: ['生成中', 'badge-orange'],
    done: ['已完成', 'badge-green'],
    partial: ['部分完成', 'badge-orange'],
    failed: ['失败', 'badge-pink'],
  };
  const ITEM_STATUS = {
    pending: '排队中',
    running: '渲染中',
    done: '完成',
    failed: '失败',
  };

  const OUTPUT_LIST_LIMIT = 600;
  const S = {
    tab: 'templates',
    overview: null,
    templates: [],
    tplTotal: 0,
    tMap: new Map(),
    bgs: [],
    jobs: [],
    outputs: [],
    storage: null,
    storageError: '',
    storageBusy: false,
    storageTask: null,
    exportSelection: new Set(),
    trashItems: [],
    trashSelection: new Set(),
    trashLoaded: false,
    trashLoading: null,
    trashBusy: false,
    trashError: '',
    trashResult: null,
    purgePreview: null,
    mcpEnabled: null,
    mcpConfig: '',
    mcpBusy: false,
    mcpError: '',
    exportJob: null,
    exportBusy: false,
    exportError: '',
    exportTimer: null,
    exportRequesting: false,
    exportRevision: 0,
    outputCardSignatures: new Map(),
    selT: new Set(),
    selB: new Set(),
    search: '',
    tplStatus: '',
    sortNew: false,
    limit: 24,
    motion: 3.5,
    busyGen: false,
    genError: '',
    scanning: false,
    scanningBg: false,
    picking: false,
    uploading: false,
    detail: null,
    sig: {},
    inFlight: false,
    refreshAgain: false,
    pollTimer: null,
    searchTimer: null,
    jobsInit: false,
    hidden: false,
  };

  let root = null;

  // ------------------------------------------------------------ API
  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: { ...(opts.headers || {}) } };
    if (opts.body instanceof FormData) {
      init.body = opts.body;
    } else if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      throw new Error('无法连接本地服务，请确认启动脚本仍在运行');
    }
    let data = null;
    const text = await res.text();
    if (text) {
      try { data = JSON.parse(text); } catch (_) { data = null; }
    }
    if (!res.ok) {
      let detail = data && data.detail;
      if (typeof detail !== 'string') {
        detail = detail ? JSON.stringify(detail) : (text || `请求失败（HTTP ${res.status}）`);
      }
      throw new Error(detail);
    }
    return data || {};
  }

  function toast(msg, kind = 'info', ms = 4200) {
    const box = document.getElementById('toasts');
    if (!box) return;
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    const icon = kind === 'ok' ? 'check' : kind === 'err' ? 'warn' : 'spark';
    el.innerHTML = `${ICON(icon)}<div>${esc(msg)}</div>`;
    box.appendChild(el);
    while (box.children.length > 4) box.removeChild(box.firstElementChild);
    setTimeout(() => {
      el.classList.add('out');
      setTimeout(() => el.remove(), 260);
    }, ms);
  }

  // ------------------------------------------------------------ helpers
  const $ = (sel, scope = root) => (scope ? scope.querySelector(sel) : null);
  const $$ = (sel, scope = root) => (scope ? Array.from(scope.querySelectorAll(sel)) : []);

  function readySelectedIds() {
    return [...S.selT].filter((id) => {
      const t = S.tMap.get(id);
      return t && t.status === 'ready' && t.source_exists !== false;
    });
  }
  function selectedBgIds() {
    return [...S.selB].filter((id) => S.bgs.some((b) => b.id === id && b.exists !== false));
  }
  function selectedBgCount() {
    const ids = new Set(S.bgs.filter((b) => b.exists !== false).map((b) => b.id));
    return [...S.selB].filter((id) => ids.has(id)).length;
  }

  // ------------------------------------------------------------ shell
  function panelClass(tab) {
    return `ws-panel${S.tab === tab ? '' : ' hidden'}`;
  }
  function tabClass(tab) {
    return `ws-tab${S.tab === tab ? ' active' : ''}`;
  }
  function tabSel(tab) {
    return S.tab === tab ? 'true' : 'false';
  }

  function storagePanel(kind, suffix) {
    const stem = kind === 'template' ? 'TemplateDir' : 'OutputDir' + suffix;
    const title = kind === 'template' ? '模板与素材存储位置' : '新成片自动保存位置';
    const hint = kind === 'template'
      ? '改变位置后只影响此后登记的新模板，已存在模板和原视频不会搬动。'
      : '生成完成后自动复制成片到此位置；未设置则仅保存在内部成片库，导出失败也保留内部原件。';
    return '<div class="desktop-only pf-storage-card" data-storage-kind="' + kind + '">' +
      '<div class="pf-storage-main"><strong>' + title + '</strong>' +
      '<div id="ws' + stem + '" class="pf-storage-path"><span data-storage-value>正在读取…</span></div>' +
      '<span class="pf-storage-hint">' + hint + '</span><small data-storage-space></small>' +
      '<span data-storage-error class="pf-storage-error" role="status"></span></div>' +
      '<div class="pf-storage-actions"><button class="btn btn-ghost btn-sm" type="button" id="wsChoose' + stem + '" data-action="choose-storage" data-kind="' + kind + '">选择文件夹</button>' +
      '<button class="btn btn-ghost btn-sm" type="button" id="wsReset' + stem + '" data-action="reset-storage" data-kind="' + kind + '">恢复默认</button>' +
      '<button class="btn btn-ghost btn-sm" type="button" data-action="reload-storage" data-storage-retry hidden>重试读取</button></div></div>';
  }
  function buildShell() {
    root.innerHTML = `
<div id="workshopRoot" class="ws-page">
  <div id="wsOffline" class="ws-offline hidden" role="alert"></div>

  <header class="ws-hero">
    <div class="ws-hero-copy">
      <span class="ws-eyebrow">${ICON('layers', 'ic-sm')} LOCAL TEMPLATE REMIX · 整帧换底，只迁移后加层</span>
      <h1>换上全新底图，<em>接住原来的节奏。</em></h1>
      <p>把参考短视频拆成可复用的图文包装与声音模板：新背景整幅铺底，后续弹出的贴纸、文字、图片与特效按原节奏叠回。所有计算都在本机完成，源视频只读、不改。</p>
    </div>
    <div class="ws-hero-side">
      <div id="wsOverviewStats" class="ws-stats"></div>
      <button id="wsRefreshBtn" class="btn btn-ghost btn-sm" type="button">${ICON('refresh', 'ic-sm')}刷新状态</button>
    </div>
  </header>

  <nav class="ws-tabs" role="tablist" aria-label="工坊步骤">
    <button class="${tabClass('templates')}" data-ws-tab="templates" role="tab" aria-selected="${tabSel('templates')}" type="button">
      <span class="ws-tab-no">1</span><span class="ws-tab-label">模板库</span><span class="ws-tab-sub">导入 · 拆层</span>
      <span class="ws-tab-count" id="wsTabCountTemplates">—</span>
    </button>
    <button class="${tabClass('generate')}" data-ws-tab="generate" role="tab" aria-selected="${tabSel('generate')}" type="button">
      <span class="ws-tab-no">2</span><span class="ws-tab-label">换背景生成</span><span class="ws-tab-sub">选模板 × 选背景</span>
      <span class="ws-tab-count hidden" id="wsTabCountGenerate"></span>
    </button>
    <button class="${tabClass('outputs')}" data-ws-tab="outputs" role="tab" aria-selected="${tabSel('outputs')}" type="button">
      <span class="ws-tab-no">3</span><span class="ws-tab-label">成片与任务</span><span class="ws-tab-sub">进度 · 预览 · 下载</span>
      <span class="ws-tab-count" id="wsTabCountOutputs">—</span>
    </button>
  </nav>
  <nav class="desktop-only pf-manage-nav" role="tablist" aria-label="本地库与代理管理">
    <button class="btn btn-ghost btn-sm" data-ws-tab="trash" role="tab" aria-selected="false" type="button"><svg class="ic"><use href="#i-trash"/></svg>回收站</button>
    <button class="btn btn-ghost btn-sm" data-ws-tab="mcp" role="tab" aria-selected="false" type="button"><svg class="ic"><use href="#i-layers"/></svg>Agent / MCP</button>
  </nav>
  <div id="wsTrashActionResult" class="desktop-only pf-trash-result" role="status" aria-live="polite" hidden></div>

  <div class="desktop-only pf-novice-guide" aria-label="初次使用操作指南">
    <div><strong>① 导入参考片</strong><span>选视频或文件夹，原视频不移动</span></div>
    <div><strong>② 选模板和新背景</strong><span>等待自动拆层就绪，再进入生成页</span></div>
    <div><strong>③ 生成并保存</strong><span>成片库预览，保存到自己选择的位置</span></div>
  </div>
  <!-- ============ 1. 模板库 ============ -->
  <section class="${panelClass('templates')}" data-panel="templates" role="tabpanel">
    ${storagePanel('template','')}
    <div class="desktop-only pf-trash-tools">
      <span>选择模板后可批量移入回收站，不会删除源视频或释放磁盘空间。</span>
      <button id="wsTrashTemplates" type="button" class="btn btn-ghost btn-sm pf-danger" disabled>移入回收站（所选模板）</button>
    </div>
    <div class="ws-tools">
      <div class="ws-card ws-import-card">
        <div class="ws-card-head">
          <div><span class="ws-kicker">01 · 登记模板</span><h3>导入参考短视频</h3></div>
          <span class="badge badge-muted">只引用，不复制</span>
        </div>
        <div class="desktop-only pf-native-actions">
          <button id="wsPickTemplateFiles" class="btn btn-primary" type="button"><svg class="ic"><use href="#i-file"/></svg>选择参考视频</button>
          <button id="wsPickTemplateFolder" class="btn btn-ghost" type="button"><svg class="ic"><use href="#i-folder"/></svg>选择文件夹</button>
        </div>
        <label class="ws-field">
          <span>本机文件夹或单个视频路径</span>
          <div class="ws-input-row">
            <input id="wsImportPath" class="text-input" type="text" placeholder="例如 E:\\素材\\参考视频（也可以填单个 .mp4）" autocomplete="off" spellcheck="false">
            <button id="wsScanBtn" class="btn btn-primary" type="button">${ICON('folder')}扫描并登记</button>
          </div>
        </label>
        <div class="ws-options">
          <label class="ws-check"><input id="wsRecursive" type="checkbox" checked> 递归子文件夹</label>
          <label class="ws-check"><input id="wsAutoPrepare" type="checkbox" checked> 新登记 ≤ 20 条时自动拆层</label>
          <span class="ws-hint">整库最多一次扫描 20,000 个文件，原始视频留在原地。</span>
        </div>
        <div class="ws-import-foot">
          <span class="ws-hint">支持 mp4 / mov / m4v / webm / mkv；单个文件不超过 800MB。</span>
          <label class="btn btn-ghost btn-sm ws-file-label">${ICON('upload', 'ic-sm')}上传参考视频<input id="wsTemplateFiles" type="file" accept="video/mp4,video/quicktime,video/webm,video/x-matroska,.mp4,.mov,.m4v,.webm,.mkv" multiple hidden></label>
        </div>
      </div>

      <div class="ws-card ws-prep-card">
        <div class="ws-card-head">
          <div><span class="ws-kicker">02 · 拆出叠加层</span><h3>准备模板</h3></div>
          <span class="badge badge-violet">首帧差异分析</span>
        </div>
        <p class="ws-copy">只拆一次：记下参考片首帧作为底帧，把后加的贴纸、文字、图片与特效层烘成透明快渲层。原片里的动物、人物、旧场景与旧界面会整帧换掉，不保留主体。一次性烘焙单条约 2 分钟起（CPU 独占；多模板并发会争用 CPU 而变慢）；就绪后每次换背景只做透明合成，约十几秒。</p>
        <div class="ws-prep-actions">
          <button id="wsPrepareBatchBtn" class="btn btn-primary" type="button">${ICON('scissors')}准备所选</button>
          <button id="wsPrepareAllBtn" class="btn btn-ghost" type="button">准备全部待处理</button>
        </div>
        <div id="wsPrepStatus" class="ws-prep-status"></div>
      </div>
    </div>

    <div class="ws-section-head">
      <div><span class="ws-kicker">模板库</span><h3>参考模板 <small id="wsTplMetaCount" class="ws-count"></small></h3></div>
      <div class="ws-filter-row">
        <div class="ws-search-wrap">${ICON('file', 'ic-sm')}<input id="wsSearchInput" class="text-input ws-search" type="search" placeholder="搜索模板名称 / 文件名…" autocomplete="off"></div>
        <select id="wsTplStatus" class="select ws-status-select" aria-label="按状态筛选模板">
          <option value="">全部状态</option>
          <option value="ready">已就绪</option>
          <option value="extracting">拆层中</option>
          <option value="queued">排队中</option>
          <option value="pending">待准备</option>
          <option value="failed">失败</option>
        </select>
        <label class="ws-check ws-check-pill"><input id="wsSortNew" type="checkbox"> 最新登记在前</label>
        <button id="wsSelectReadyBtn" class="btn btn-ghost btn-sm" type="button">${ICON('check', 'ic-sm')}选中本页就绪</button>
        <button id="wsClearSelBtn" class="btn btn-ghost btn-sm" type="button">清空已选</button>
      </div>
    </div>
    <div id="wsTplEmpty" class="ws-empty hidden"></div>
    <div id="wsTemplateGrid" class="ws-tpl-grid" aria-live="polite"></div>
    <div class="ws-load-more-wrap"><button id="wsLoadMoreBtn" class="btn btn-ghost" type="button" hidden></button></div>
  </section>

  <!-- ============ 2. 换背景生成 ============ -->
  <section class="${panelClass('generate')}" data-panel="generate" role="tabpanel">
    ${storagePanel('output','Generate')}
    <div class="ws-gen-layout">
      <div class="ws-gen-main">
        <div class="ws-card">
          <div class="ws-card-head">
            <div><span class="ws-kicker">01 · 选择模板</span><h3>要换背景的模板 <small id="wsSelTCount" class="ws-count"></small></h3></div>
            <button id="wsToTemplatesBtn" class="btn btn-ghost btn-sm" type="button">${ICON('plus', 'ic-sm')}添加模板</button>
          </div>
          <div id="wsSelTemplateChips" class="ws-chips"></div>
        </div>

        <div class="ws-card">
          <div class="ws-card-head">
            <div><span class="ws-kicker">02 · 新背景</span><h3>替换成哪个场景 <small id="wsSelBCount" class="ws-count"></small></h3></div>
            <label class="btn btn-ghost btn-sm ws-file-label">${ICON('upload', 'ic-sm')}上传背景<input id="wsBgFiles" type="file" accept="image/*,video/*" multiple hidden></label>
          </div>
          <div class="desktop-only pf-native-actions">
            <button id="wsPickBgFiles" class="btn btn-primary btn-sm" type="button"><svg class="ic ic-sm"><use href="#i-file"/></svg>选择背景文件</button>
            <button id="wsPickBgFolder" class="btn btn-ghost btn-sm" type="button"><svg class="ic ic-sm"><use href="#i-folder"/></svg>选择文件夹</button>
          </div>
          <div class="ws-inline-form">
            <input id="wsBgPath" class="text-input" type="text" placeholder="本机图片 / 视频 / 文件夹路径（多行可批量）" autocomplete="off" spellcheck="false">
            <button id="wsBgImportPathBtn" class="btn btn-ghost btn-sm" type="button">从路径添加</button>
          </div>
          <p class="ws-hint ws-hint-block">图片背景会做轻微缓推；视频背景按模板时长取帧。支持 jpg / png / webp / mp4 / mov / webm。</p>
          <div class="desktop-only pf-trash-tools">
            <span>勾选背景后可移入回收站，原素材保留。</span>
            <button id="wsTrashBackgrounds" type="button" class="btn btn-ghost btn-sm pf-danger" disabled>移入回收站（所选背景）</button>
          </div>
          <div id="wsBgGrid" class="ws-bg-grid" role="group" aria-label="背景素材"></div>
        </div>
      </div>

      <aside class="ws-card ws-summary-card">
        <div class="ws-card-head"><div><span class="ws-kicker">03 · 生成</span><h3>本次配方</h3></div></div>
        <div id="wsGenSummary" class="ws-gen-summary"></div>
        <label class="ws-field">
          <span>背景缓推幅度 <b id="wsMotionLabel">3.5%</b></span>
          <input id="wsMotionRange" class="ws-range" type="range" min="0" max="8" step="0.5" value="3.5" aria-label="背景缓推幅度百分比">
          <small>只缓推新背景；原片主体不保留，仅迁移后续出现的贴纸、文字、图片与特效层（含弹出节奏）。</small>
        </label>
        <label class="ws-field">
          <span>任务名称 <small class="ws-optional">可选</small></span>
          <input id="wsGenTitle" class="text-input" type="text" placeholder="例如：狗狗 × 城市夜景 第一批" maxlength="60" autocomplete="off">
        </label>
        <button id="wsGenerateBtn" class="btn btn-primary btn-lg btn-block" type="button" disabled>${ICON('flame')}选择模板和背景后生成</button>
        <div id="wsGenError" class="ws-gen-error hidden" role="status"></div>
        <ul class="ws-note-list">
          <li>${ICON('check', 'ic-sm')}<span>保留模板原声与节奏，成片做音频哈希校验</span></li>
          <li>${ICON('check', 'ic-sm')}<span>输出竖屏 H.264 + AAC，MP4 可直接发布</span></li>
          <li>${ICON('check', 'ic-sm')}<span>单个任务最多 <b id="wsMaxBatch">120</b> 条成片</span></li>
        </ul>
      </aside>
    </div>
  </section>

  <!-- ============ 3. 成片与任务 ============ -->
  <section class="${panelClass('outputs')}" data-panel="outputs" role="tabpanel">
    <div class="ws-card ws-jobs-card">
      <div class="ws-card-head">
        <div><span class="ws-kicker">后台队列</span><h3>生成任务 <small id="wsJobsCount" class="ws-count"></small></h3></div>
        <span class="ws-hint">进度实时更新；完成的成片自动进入下方成片库。</span>
      </div>
      <div id="wsJobsList" class="ws-jobs-list" aria-live="polite"></div>
    </div>

    <div class="ws-section-head">
      <div><span class="ws-kicker">成片库</span><h3>已生成的成片 <small id="wsOutputsCount" class="ws-count"></small></h3></div>
      <span class="ws-hint">点击播放器预览；下载的 MP4 已做原声校验。</span>
    </div>
    ${storagePanel('output','Outputs')}
    <div class="desktop-only pf-batch-export" aria-label="批量导出">
      <div class="pf-export-toolbar">
        <strong>批量导出成片</strong><span id="wsExportSelected" aria-live="polite">已选 0 条</span>
        <button class="btn btn-ghost btn-sm" id="wsExportSelectAll" type="button">全选当前列表</button>
        <button class="btn btn-ghost btn-sm" id="wsExportClear" type="button">清空选择</button>
        <button class="btn btn-primary btn-sm" id="wsBatchExportBtn" type="button">导出所选成片</button>
        <button class="btn btn-ghost btn-sm pf-danger" id="wsTrashOutputs" type="button" disabled>移入回收站（所选）</button>
      </div>
      <p class="pf-storage-hint">勾选下方成片，选择导出文件夹。同名文件会另外命名，不会覆盖已有文件；内部成片不受影响。</p>
      <div id="wsExportJob" class="pf-export-job" hidden>
        <div id="wsExportProgressText" role="status" aria-live="polite"><span></span></div>
        <progress id="wsExportProgress" max="100" value="0" aria-label="批量导出进度"></progress>
        <div id="wsExportDirectory" class="pf-storage-path"></div>
        <div id="wsExportFailures" class="pf-export-errors"></div>
        <div class="pf-export-job-actions">
          <button id="wsExportCancelBtn" class="btn btn-ghost btn-sm" type="button" hidden>取消未完成导出</button>
          <button id="wsExportRetryBtn" class="btn btn-ghost btn-sm" type="button" hidden>重试失败／取消项</button>
          <button id="wsExportPollRetryBtn" class="btn btn-ghost btn-sm" type="button" hidden>重新读取进度</button>
        </div>
      </div>
      <div id="wsExportError" class="pf-storage-error" role="status"></div>
    </div>
    <div id="wsOutputsEmpty" class="ws-empty hidden"></div>
    <div id="wsOutputsGrid" class="ws-out-grid"></div>
  </section>

  <section class="${panelClass('trash')} desktop-only pf-management-panel" data-panel="trash" role="tabpanel" aria-label="回收站">
    <div class="ws-card pf-manage-card">
      <div class="ws-card-head"><div><span class="ws-kicker">可恢复操作</span><h3>回收站 <small id="wsTrashCount"></small></h3></div>
        <button class="btn btn-ghost btn-sm" id="wsTrashRefresh" type="button">重新读取</button></div>
      <p class="ws-copy">移入回收站仅隐藏库条目，可恢复，不释放空间。需要释放磁盘空间时可在此彻底删除，但仅删除确认归属片炉的本地文件；外置源视频、原始素材、已经导出的独立副本等均受保护。彻底删除后不可恢复。</p>
      <div class="pf-trash-controls">
        <button id="wsTrashSelectAll" type="button" class="btn btn-ghost btn-sm" disabled>全选当前回收站</button>
        <button id="wsTrashClear" type="button" class="btn btn-ghost btn-sm" disabled>清空选择</button>
        <button id="wsRestoreSelected" type="button" class="btn btn-primary btn-sm" disabled>恢复所选（0）</button>
        <button id="wsPurgeSelected" type="button" class="btn btn-ghost btn-sm pf-danger pf-permanent" disabled>彻底删除所选（0）</button>
        <button id="wsPurgeAll" type="button" class="btn btn-ghost btn-sm pf-danger pf-permanent" disabled>清空回收站</button>
      </div>
      <div id="wsTrashError" class="pf-storage-error" role="status"></div>
      <div id="wsPurgePreview" class="pf-purge-preview" aria-label="彻底删除确认" hidden>
        <h4>核对范围后再确认彻底删除</h4>
        <div id="wsPurgePreviewSummary" role="status"></div>
        <p>本次将永久删除预览所列的片炉自有文件及库条目，操作不可撤销。预计释放空间不是实际结果；外置源文件、用户原始素材和已导出的独立副本不会删除。</p>
        <div id="wsPurgePreviewItems"></div>
        <div id="wsPurgePreviewRetained"></div>
        <div class="pf-trash-controls">
          <button id="wsPurgeCancel" type="button" class="btn btn-ghost btn-sm">取消</button>
          <button id="wsPurgeConfirm" type="button" class="btn btn-ghost btn-sm pf-purge-confirm">确认彻底删除</button>
        </div>
      </div>
      <div id="wsTrashEmpty" class="pf-trash-empty" hidden>回收站为空。</div>
      <div id="wsTrashList" class="pf-trash-list"></div>
    </div>
  </section>
  <section class="${panelClass('mcp')} desktop-only pf-management-panel" data-panel="mcp" role="tabpanel" aria-label="Agent / MCP">
    <div class="ws-card pf-manage-card">
      <div class="ws-card-head"><div><span class="ws-kicker">本机代理接入 · 可选功能</span><h3>Agent / MCP</h3></div>
        <button id="wsMcpRefresh" class="btn btn-ghost btn-sm" type="button">重新检查</button></div>
      <div id="wsMcpStatus" class="pf-mcp-status" role="status"><span>正在检查…</span></div>
      <p class="ws-copy">每次启动片炉默认关闭。你可以主动启用 MCP，让本机支持 MCP 的 Agent 读取素材库编号、准备模板、生成视频，以及导出到你设置的默认成片目录。不能删除素材、指定任意导出路径或获取密钥。关闭此功能或退出片炉即撤销授权。</p>
      <div class="pf-trash-controls">
        <button class="btn btn-primary btn-sm" type="button" id="wsMcpEnable" disabled>启用 MCP</button>
        <button class="btn btn-ghost btn-sm pf-danger" type="button" id="wsMcpDisable" disabled>关闭 MCP</button>
      </div>
      <div id="wsMcpError" class="pf-storage-error" role="status"></div>
      <div class="pf-mcp-steps">
        <h4>如何连接你的 Agent</h4>
        <ol><li>保持片炉打开并启用 MCP；</li><li>复制下方配置 JSON，粘贴到支持本地 MCP 的 Agent 配置中；</li><li>按该 Agent 的提示重新加载配置，就能调用片炉。按需关闭此连接。</li></ol>
        <button id="wsMcpCopy" class="btn btn-ghost btn-sm" type="button" disabled>复制 MCP 配置</button>
        <pre id="wsMcpConfig" class="pf-mcp-config" aria-label="MCP 配置 JSON"></pre>
      </div>
      <p class="pf-storage-hint">配置只包含本机程序与启动参数，不需要填写 API 密钥，也不连接外部收费服务。</p>
    </div>
  </section>

  <footer class="ws-foot">
    <span>${ICON('shield', 'ic-sm')} 全部处理在本机完成 · 模板缓存与成片存放在 data/workshop/ · 源视频与背景原文件不会被修改</span>
  </footer>

  <div id="wsModal" class="ws-modal hidden" role="dialog" aria-modal="true" aria-label="模板分层预览">
    <div class="ws-modal-backdrop" data-action="close-detail"></div>
    <div id="wsModalBody" class="ws-modal-body"></div>
  </div>
</div>`;
    syncTabUI();
  }

  function syncTabUI() {
    $$('[data-ws-tab]', root).forEach((b) => {
      const on = b.dataset.wsTab === S.tab;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    $$('[data-panel]', root).forEach((p) => p.classList.toggle('hidden', p.dataset.panel !== S.tab));
  }

  function setTab(tab) {
    if (!['templates', 'generate', 'outputs', 'trash', 'mcp'].includes(tab)) return;
    if (['trash','mcp'].includes(tab) && !desktopReady()) return;
    if (tab !== 'trash' && !S.trashBusy) S.purgePreview = null;
    S.tab = tab;
    syncTabUI();
    if (desktopReady() && !S.storage) loadStorage();
    const main = document.getElementById('main');
    if (main) main.scrollTop = 0;
    if (tab === 'generate') renderGenerate(true);
    if (tab === 'trash') loadTrash(true);
    if (tab === 'mcp') loadMcp();
    if (tab === 'outputs') { renderJobs(true); renderOutputs(true); }
    schedulePoll();
  }

  // ------------------------------------------------------------ loading / polling
  async function loadAll() {
    if (S.inFlight) { S.refreshAgain = true; return; }
    if (!root || !$('#workshopRoot')) return;
    S.inFlight = true;
    try {
      const q = new URLSearchParams();
      q.set('limit', String(S.limit));
      q.set('offset', '0');
      if (S.search) q.set('q', S.search);
      if (S.tplStatus) q.set('status', S.tplStatus);
      if (S.sortNew) q.set('sort', 'new');
      const parts = [
        api('/api/workshop/overview'),
        api('/api/workshop/templates?' + q.toString()),
      ];
      const hasSel = S.selT.size > 0;
      if (hasSel) parts.push(api('/api/workshop/templates?limit=0&ids=' + encodeURIComponent([...S.selT].join(','))));
      parts.push(api('/api/workshop/backgrounds'));
      parts.push(api('/api/workshop/jobs?limit=30'));
      parts.push(api('/api/workshop/outputs?limit=' + OUTPUT_LIST_LIMIT));

      const res = await Promise.all(parts);
      if (!root || !$('#workshopRoot')) return;
      let i = 0;
      const ov = res[i++];
      const page = res[i++];
      const selRes = hasSel ? res[i++] : null;
      const bgRes = res[i++];
      const jobsRes = res[i++];
      const outsRes = res[i++];

      const first = !S.overview;
      const oldJobs = S.jobs;
      S.overview = ov || {};
      S.templates = Array.isArray(page.items) ? page.items : [];
      S.tplTotal = Number(page.total != null ? page.total : S.templates.length) || 0;
      for (const t of S.templates) S.tMap.set(t.id, t);
      if (selRes && Array.isArray(selRes.items)) for (const t of selRes.items) S.tMap.set(t.id, t);
      S.bgs = Array.isArray(bgRes.items) ? bgRes.items : [];
      const newJobs = Array.isArray(jobsRes.items) ? jobsRes.items : [];
      S.outputs = Array.isArray(outsRes.items) ? outsRes.items : [];

      if (first) {
        const m = Number(S.overview.default_motion != null ? S.overview.default_motion : 0.035);
        S.motion = Math.round(m * 1000) / 10;
        const range = $('#wsMotionRange');
        if (range) range.value = String(S.motion);
        const label = $('#wsMotionLabel');
        if (label) label.textContent = Number(S.motion).toFixed(1) + '%';
      }

      // 清理已失效的选择
      for (const id of [...S.selT]) if (!S.tMap.has(id)) S.selT.delete(id);
      const bSet = new Set(S.bgs.map((b) => b.id));
      for (const id of [...S.selB]) if (!bSet.has(id)) S.selB.delete(id);

      notifyJobChanges(oldJobs, newJobs);
      S.jobs = newJobs;
      setOffline('');
      renderAll();
    } catch (e) {
      const msg = e && e.message ? e.message : String(e);
      setOffline(msg);
    } finally {
      S.inFlight = false;
      schedulePoll();
      if (S.refreshAgain) {
        S.refreshAgain = false;
        setTimeout(loadAll, 0);
      }
    }
  }

  function isBusy() {
    if (!S.overview) return false;
    const by = S.overview.templates_by_status || {};
    if ((by.queued || 0) + (by.extracting || 0) > 0) return true;
    if ((S.overview.running_jobs || 0) > 0) return true;
    if (S.jobs.some((j) => j.status === 'queued' || j.status === 'running')) return true;
    if (S.templates.some((t) => t.status === 'queued' || t.status === 'extracting')) return true;
    return false;
  }

  function schedulePoll() {
    if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
    if (!root || S.hidden || !$('#workshopRoot')) return;
    const delay = isBusy() ? 1100 : 6500;
    S.pollTimer = setTimeout(async () => {
      S.pollTimer = null;
      await loadAll();
    }, delay);
  }

  function notifyJobChanges(oldJobs, newJobs) {
    if (!S.jobsInit) { S.jobsInit = true; return; }
    const oldMap = new Map((oldJobs || []).map((j) => [j.id, j]));
    for (const j of newJobs) {
      const prev = oldMap.get(j.id);
      if (!prev) continue;
      if ((prev.status === 'queued' || prev.status === 'running') && j.status !== prev.status) {
        if (j.status === 'done') toast(`「${j.title || '未命名任务'}」生成完成：${j.done} 条成片已入成片库`, 'ok', 5000);
        else if (j.status === 'partial') toast(`「${j.title || '未命名任务'}」完成 ${j.done} 条，失败 ${j.failed} 条；失败原因见任务列表`, 'err', 6500);
        else if (j.status === 'failed') toast(`「${j.title || '未命名任务'}」生成失败，展开任务查看原因`, 'err', 6500);
      }
    }
  }

  function setOffline(msg) {
    const el = $('#wsOffline');
    if (!el) return;
    if (!msg) { el.classList.add('hidden'); el.textContent = ''; return; }
    el.classList.remove('hidden');
    el.innerHTML = `${ICON('warn', 'ic-sm')} 本地服务连接失败：${esc(msg)}。将自动重试…`;
  }

  // ------------------------------------------------------------ rendering root
  function renderAll() {
    if (!root || !$('#workshopRoot')) return;
    renderTop();
    renderTemplates(false);
    renderBackgrounds(false);
    renderGenerate(false);
    renderJobs(false);
    renderOutputs(false);
    if (S.detail) renderDetail();
    renderTrashControls(); renderTrashFeedback();
  }

  function renderTop() {
    renderTrashControls();
    const ov = S.overview || {};
    const by = ov.templates_by_status || {};
    const ready = by.ready || 0;
    const total = ov.templates != null ? ov.templates : S.tMap.size;
    const running = ov.running_jobs || 0;
    const outs = ov.outputs != null ? ov.outputs : S.outputs.length;
    const stats = $('#wsOverviewStats');
    if (stats) {
      stats.innerHTML = `
        <div class="ws-stat"><span class="ws-stat-ic orange">${ICON('layers', 'ic-sm')}</span><div><b>${ready}<small> / ${total}</small></b><span>就绪模板</span></div></div>
        <div class="ws-stat"><span class="ws-stat-ic green">${ICON('image', 'ic-sm')}</span><div><b>${S.bgs.length}</b><span>背景素材</span></div></div>
        <div class="ws-stat"><span class="ws-stat-ic violet">${ICON('flame', 'ic-sm')}</span><div><b>${running}</b><span>正在生成</span></div></div>
        <div class="ws-stat"><span class="ws-stat-ic pink">${ICON('film', 'ic-sm')}</span><div><b>${outs}</b><span>已出成片</span></div></div>`;
    }
    const ct = $('#wsTabCountTemplates');
    if (ct) ct.textContent = String(total);
    const cg = $('#wsTabCountGenerate');
    if (cg) {
      const rt = readySelectedIds().length, bc = selectedBgCount();
      if (rt > 0 && bc > 0) { cg.textContent = `${rt}×${bc}`; cg.classList.remove('hidden'); }
      else { cg.textContent = ''; cg.classList.add('hidden'); }
    }
    const co = $('#wsTabCountOutputs');
    if (co) co.innerHTML = `${outs}${running > 0 ? ' <i class="ws-live-dot" title="有任务正在生成"></i>' : ''}`;
  }

  // ------------------------------------------------------------ templates
  function prepCandidates() {
    return [...S.selT].filter((id) => {
      const t = S.tMap.get(id);
      return t && t.status !== 'ready' && t.status !== 'queued' && t.status !== 'extracting' && t.source_exists !== false;
    });
  }

  function renderPrepStatus() {
    const ov = S.overview || {};
    const by = ov.templates_by_status || {};
    const st = $('#wsPrepStatus');
    if (st) {
      const bits = [];
      if (by.extracting) bits.push(`<b class="orange">${by.extracting}</b> 拆层中`);
      if (by.queued) bits.push(`<b class="violet">${by.queued}</b> 排队`);
      bits.push(`<b class="green">${by.ready || 0}</b> 就绪`);
      if (by.pending) bits.push(`<b>${by.pending}</b> 待准备`);
      if (by.failed) bits.push(`<b class="pink">${by.failed}</b> 失败`);
      const extra = by.pending > 20 ? ' · 全量准备较耗时，可分批进行' : '';
      st.innerHTML = `<div class="ws-prep-line">${bits.join('<i>·</i>')}</div><div class="ws-hint">${extra ? extra.replace(/^ · /, '') : `并发 ${ov.prep_concurrency || 2} · 拆层结果缓存后无需重复计算`}</div>`;
    }
    const b1 = $('#wsPrepareBatchBtn');
    if (b1) {
      const n = prepCandidates().length;
      b1.disabled = n === 0;
      b1.innerHTML = n ? `${ICON('scissors')}准备所选（${n}）` : `${ICON('scissors')}准备所选`;
    }
    const b2 = $('#wsPrepareAllBtn');
    if (b2) {
      const n = (by.pending || 0) + (by.failed || 0);
      b2.disabled = n === 0;
      b2.textContent = n ? `准备全部待处理（${n}）` : '准备全部待处理';
    }
  }

  function templateCard(t) {
    const ready = t.status === 'ready';
    const active = t.status === 'extracting' || t.status === 'queued';
    const sm = TPL_STATUS[t.status] || ['未知', 'badge-muted'];
    const selected = S.selT.has(t.id);
    const pct = Math.max(0, Math.min(100, Number(t.progress) || 0));
    const missing = t.source_exists === false;
    const canPrep = !ready && !active && !missing;
    const canDel = !active;
    const sub = ready
      ? `${t.width || '—'}×${t.height || '—'} · ${t.fps ? Math.round(Number(t.fps)) + 'fps' : '—'} · ${t.has_audio ? '含原声' : '无音轨'}`
      : esc(t.filename || '');
    return `<article class="ws-card ws-template-card${selected ? ' selected' : ''}${ready ? ' ready' : ''}" data-tid="${esc(t.id)}">
      <div class="ws-tpl-thumb">
        ${ready && t.thumb_url
          ? `<img src="${esc(t.thumb_url)}" alt="${esc(t.name)} 预览" loading="lazy">`
          : `<div class="ws-tpl-placeholder">${ICON(active ? 'scissors' : 'film', 'ic-lg')}<span>${active ? '正在拆层…' : (missing ? '源文件不在原路径' : '等待准备')}</span></div>`}
        <label class="ws-card-check" title="选择模板"><input type="checkbox" data-action="select" data-tid="${esc(t.id)}" ${selected ? 'checked' : ''} aria-label="选择模板 ${esc(t.name)}"></label>
        <span class="ws-status-badge ${sm[1]}">${active ? '<i class="pulse"></i>' : ''}${sm[0]}${active ? ` ${Math.round(pct)}%` : ''}</span>
        ${ready && t.duration ? `<span class="ws-duration">${fmtDur(t.duration)}</span>` : ''}
        ${selected ? `<span class="ws-selected-mark">${ICON('check', 'ic-sm')}已选</span>` : ''}
      </div>
      <div class="ws-tpl-body">
        <h4 title="${esc(t.name)}">${esc(t.name)}</h4>
        <div class="ws-tpl-sub">${sub}${missing && ready ? ' · <span class="ws-warn-text">源文件丢失</span>' : ''}</div>
        ${active ? `<div class="ws-progress"><i style="width:${pct}%"></i></div><div class="ws-tpl-stage">${esc(t.stage || '准备中…')}</div>` : ''}
        ${t.status === 'failed' ? `<div class="ws-tpl-error" title="${esc(t.error || '')}">${esc(t.error || '准备失败')}</div>` : ''}
        ${ready ? `<div class="ws-tpl-facts"><span>${ICON('scissors', 'ic-sm')}首帧就绪</span><span>拆层 ${fmtSec(t.matte_seconds)}</span>${t.pack_ready ? `<span title="已烘成预制透明层，换背景时不再逐帧抠像">${ICON('check', 'ic-sm')}快渲就绪</span>` : '<span title="尚未烘焙预制层，生成时逐帧实时抠像">实时抠像</span>'}</div>` : ''}
        <div class="ws-card-actions">
          ${ready
            ? `<button class="btn btn-primary btn-sm" data-action="quick-generate" data-tid="${esc(t.id)}" type="button" ${missing ? 'disabled' : ''}>${ICON('wand', 'ic-sm')}换背景</button>
               <button class="btn btn-ghost btn-sm" data-action="detail" data-tid="${esc(t.id)}" type="button">${ICON('layers', 'ic-sm')}看模板</button>`
            : canPrep
              ? `<button class="btn btn-ghost btn-sm" data-action="prepare" data-tid="${esc(t.id)}" type="button">${ICON('scissors', 'ic-sm')}${t.status === 'failed' ? '重试准备' : '准备模板'}</button>`
              : `<button class="btn btn-ghost btn-sm" type="button" disabled><span class="spin"></span>${t.status === 'queued' ? '排队中' : '拆层中'}</button>`}
          ${canDel ? `<button class="btn btn-ghost btn-sm btn-icon ws-icon-btn" data-action="delete-template" data-tid="${esc(t.id)}" type="button" title="移入回收站" aria-label="移入回收站：模板 ${esc(t.name)}">${ICON('trash', 'ic-sm')}</button>` : ''}
        </div>
      </div>
    </article>`;
  }

  function renderTemplates(force = false) {
    const sig = JSON.stringify([S.templates, [...S.selT], S.tplTotal, S.limit, S.search, S.tplStatus, S.sortNew]);
    if (!force && S.sig.tpl === sig) { renderPrepStatus(); return; }
    S.sig.tpl = sig;
    const grid = $('#wsTemplateGrid');
    const empty = $('#wsTplEmpty');
    const more = $('#wsLoadMoreBtn');
    const meta = $('#wsTplMetaCount');
    if (!grid) return;
    if (meta) {
      const shown = S.templates.length;
      meta.textContent = S.tplTotal > 0 ? `显示 ${shown} / 共 ${S.tplTotal} 条` : '';
    }
    if (!S.templates.length) {
      grid.innerHTML = '';
      if (empty) {
        empty.classList.remove('hidden');
        const ovTotal = S.overview && S.overview.templates != null ? S.overview.templates : 0;
        if (!ovTotal && !S.search && !S.tplStatus) {
          empty.innerHTML = `<div class="ws-empty-inner"><span class="ws-empty-ic">${ICON('film', 'ic-lg')}</span><b>模板库还是空的</b><p>在上方选择视频 / 文件夹，或粘贴路径、上传视频；导入少量模板后会自动准备，无需重复拆层。</p><button class="btn btn-ghost btn-sm" type="button" data-action="load-demos">${ICON('spark', 'ic-sm')}检查预置样例</button></div>`;
        } else {
          empty.innerHTML = `<div class="ws-empty-inner"><span class="ws-empty-ic">${ICON('file', 'ic-lg')}</span><b>没有符合条件的模板</b><p>换个关键词或状态筛选试试；也可以清空筛选查看全部模板。</p><button class="btn btn-ghost btn-sm" type="button" data-action="clear-template-filter">清空筛选</button></div>`;
        }
      }
      if (more) more.hidden = true;
    } else {
      if (empty) empty.classList.add('hidden');
      grid.innerHTML = S.templates.map(templateCard).join('');
      if (more) {
        const left = Math.max(0, S.tplTotal - S.templates.length);
        more.hidden = left <= 0;
        more.innerHTML = left > 0 ? `${ICON('chev', 'ic-sm')}加载更多（还有 ${left} 条）` : '';
      }
    }
    renderPrepStatus();
  }

  function toggleTemplate(tid, force) {
    const next = force === undefined ? !S.selT.has(tid) : !!force;
    if (next) S.selT.add(tid); else S.selT.delete(tid);
    S.genError = '';
    renderTop();
    renderTemplates(true);
    renderGenerate(true);
  }

  function quickGenerate(tid) {
    const t = S.tMap.get(tid);
    if (!t || t.status !== 'ready' || t.source_exists === false) {
      toast('模板尚未就绪或源视频不在原路径', 'info');
      return;
    }
    S.selT = new Set([tid]);
    if (selectedBgIds().length === 0) {
      const first = S.bgs.find((b) => b.exists !== false);
      if (first) S.selB.add(first.id);
    }
    S.genError = '';
    setTab('generate');
    renderTemplates(true);
    renderBackgrounds(true);
    renderTop();
  }

  function openDetail(tid) {
    const t = S.tMap.get(tid);
    if (!t || t.status !== 'ready') { toast('模板尚未就绪，暂时没有预览', 'info'); return; }
    S.detail = { tid, view: 'clean' };
    renderDetail();
    const modal = $('#wsModal');
    if (modal) {
      modal.classList.remove('hidden');
      setTimeout(() => {
        const btn = modal.querySelector('.ws-modal-close');
        if (btn) btn.focus();
      }, 30);
    }
  }

  function closeDetail() {
    S.detail = null;
    const modal = $('#wsModal');
    if (modal) modal.classList.add('hidden');
  }

  function renderDetail() {
    const modal = $('#wsModal');
    const body = $('#wsModalBody');
    if (!modal || !body) return;
    if (!S.detail) { modal.classList.add('hidden'); return; }
    const t = S.tMap.get(S.detail.tid);
    if (!t || t.status !== 'ready') { closeDetail(); return; }
    const view = S.detail.view || 'clean';
    let media = '';
    if (view === 'source') {
      media = `<video src="${esc(t.source_url)}" controls autoplay playsinline poster="${esc(t.thumb_url || '')}"></video>`;
    } else if (view === 'matte') {
      media = `<img src="${esc(t.matte_url)}" alt="主体轮廓分析预览：不参与换背景渲染">`;
    } else {
      media = `<img src="${esc(t.clean_url)}" alt="模板首帧（整帧换底的参考底帧）">`;
    }
    const desc = view === 'matte'
      ? '白色 = 首帧被识别为前景的区域，黑色 = 背景；此蒙版仅用于拆解分析与素材参考，换背景渲染改为整帧换底，不使用这张蒙版。'
      : view === 'source'
        ? '原始参考短视频（只读预览，不会修改源文件）。贴纸弹出、文字、特效节奏与原声均以这条为准。'
        : '模板第 0 帧原画，仅作为帧差与叠加层迁移的参考底帧；成片时旧画面与其中的主体会被整帧替换为新背景，不会保留。';
    body.innerHTML = `<div class="ws-modal-card">
      <div class="ws-modal-head">
        <div><span class="ws-kicker">模板参考预览</span><h3>${esc(t.name)}</h3></div>
        <button class="ws-modal-close" type="button" data-action="close-detail" aria-label="关闭预览">${ICON('x')}</button>
      </div>
      <div class="ws-detail-tabs" role="tablist">
        <button type="button" data-detail-view="clean" class="${view === 'clean' ? 'active' : ''}">${ICON('layers', 'ic-sm')}首帧参考</button>
        <button type="button" data-detail-view="matte" class="${view === 'matte' ? 'active' : ''}">${ICON('scissors', 'ic-sm')}主体轮廓（分析）</button>
        <button type="button" data-detail-view="source" class="${view === 'source' ? 'active' : ''}">${ICON('play', 'ic-sm')}原视频</button>
      </div>
      <div class="ws-detail-media ${view === 'matte' ? 'matte' : ''}">${media}</div>
      <p class="ws-detail-desc">${desc}</p>
      <div class="ws-detail-meta">
        <span>${t.width || '—'}×${t.height || '—'}</span><i>·</i><span>${fmtDur(t.duration)}</span><i>·</i>
        <span>首帧主体分析 ${fmtPct(t.subject_area_pct)}</span><i>·</i><span>准备 ${fmtSec(t.matte_seconds)}</span><i>·</i>
        <span>${t.has_audio ? '保留原声' : '无音轨'}</span>
      </div>
    </div>`;
  }

  // ------------------------------------------------------------ backgrounds
  function renderBackgrounds(force = false) {
    const sig = JSON.stringify([S.bgs.map((b) => [b.id, b.name, b.thumb_url, b.exists, b.kind, b.builtin]), [...S.selB]]);
    if (!force && S.sig.bg === sig) return;
    S.sig.bg = sig;
    const grid = $('#wsBgGrid');
    const cnt = $('#wsSelBCount');
    if (cnt) cnt.textContent = S.bgs.length ? `已选 ${selectedBgCount()} / 共 ${S.bgs.length}` : '';
    if (!grid) return;
    if (!S.bgs.length) {
      grid.innerHTML = `<div class="ws-bg-empty ws-hint">还没有背景素材。点右上角「上传背景」或粘贴本机路径添加一张。</div>`;
      return;
    }
    grid.innerHTML = S.bgs.map((b) => {
      const sel = S.selB.has(b.id) && b.exists !== false;
      const missing = b.exists === false;
      return `<article class="ws-bg-card${sel ? ' selected' : ''}${missing ? ' missing' : ''}" data-bid="${esc(b.id)}" tabindex="0" role="checkbox" aria-checked="${sel}" aria-label="背景 ${esc(b.name)}">
        <div class="ws-bg-thumb">
          ${b.thumb_url ? `<img src="${esc(b.thumb_url)}" alt="" loading="lazy">` : `<div class="ws-bg-placeholder">${ICON('image', 'ic-lg')}</div>`}
          <span class="ws-bg-check">${ICON('check', 'ic-sm')}</span>
          ${b.kind === 'video' ? '<span class="ws-bg-kind">视频</span>' : ''}
          ${missing ? '<span class="ws-bg-missing">文件丢失</span>' : ''}
          ${!b.builtin ? `<button class="ws-bg-del" type="button" data-action="delete-bg" data-bid="${esc(b.id)}" title="移入回收站" aria-label="移入回收站：背景 ${esc(b.name)}">${ICON('x', 'ic-sm')}</button>` : ''}
        </div>
        <div class="ws-bg-name" title="${esc(b.name)}">${esc(b.name)}</div>
      </article>`;
    }).join('');
  }

  function toggleBg(bid) {
    const b = S.bgs.find((x) => x.id === bid);
    if (!b) return;
    if (b.exists === false) { toast('这个背景文件已不在原路径，请重新添加', 'info'); return; }
    if (S.selB.has(bid)) S.selB.delete(bid); else S.selB.add(bid);
    S.genError = '';
    renderTop();
    renderBackgrounds(true);
    renderGenerate(true);
  }

  // ------------------------------------------------------------ generate
  function estimateText(combos) {
    if (!combos) return '—';
    const concurrency = Number(S.overview && S.overview.gen_concurrency ? S.overview.gen_concurrency : 3);
    // 按历史已完成条目的真实中位耗时估算；没有历史时用预制快渲层 CPU 实测基准（约 15 秒/条）。
    // 渲染是逐帧重编码，任务是每批并发 concurrency 条，因此按轮次计算更诚实。
    const doneElapsed = (S.outputs || []).map((o) => Number(o.elapsed)).filter((v) => Number.isFinite(v) && v > 0).sort((a, b) => a - b);
    let perItem = 15;
    if (doneElapsed.length) {
      const mid = Math.floor(doneElapsed.length / 2);
      perItem = doneElapsed.length % 2 ? doneElapsed[mid] : (doneElapsed[mid - 1] + doneElapsed[mid]) / 2;
      perItem = Math.min(180, Math.max(12, perItem));
    }
    const waves = Math.ceil(combos / Math.max(1, concurrency));
    const sec = waves * perItem;
    if (sec < 60) return `约 ${Math.max(5, Math.ceil(sec))} 秒`;
    return `约 ${(sec / 60).toFixed(1)} 分钟`;
  }

  function renderGenerate(force = false) {
    const readyIds = readySelectedIds();
    const bgIds = selectedBgIds();
    const selTState = [...S.selT].map((id) => {
      const t = S.tMap.get(id);
      return [id, t ? t.name : '', t ? t.status : 'missing', t ? t.thumb_url : '', t ? t.source_exists : false];
    });
    const sig = JSON.stringify([
      readyIds, bgIds, selTState,
      S.bgs.map((b) => [b.id, b.name, b.exists]),
      S.busyGen, S.overview && S.overview.max_batch_items, S.genError,
    ]);
    if (!force && S.sig.gen === sig) return;
    S.sig.gen = sig;

    const chips = $('#wsSelTemplateChips');
    const count = $('#wsSelTCount');
    if (chips) {
      if (!S.selT.size) {
        chips.innerHTML = `<div class="ws-inline-empty">还没选模板。<button class="ws-link" type="button" data-action="goto-templates">去模板库挑一个 →</button></div>`;
      } else {
        chips.innerHTML = [...S.selT].map((id) => {
          const t = S.tMap.get(id);
          const ready = t && t.status === 'ready';
          const sm = t ? (TPL_STATUS[t.status] || ['未知', 'badge-muted']) : ['已删除', 'badge-muted'];
          return `<div class="ws-chip${ready ? '' : ' pending'}">
            ${t && ready && t.thumb_url ? `<img src="${esc(t.thumb_url)}" alt="">` : `<span class="ws-chip-ph">${ICON('film', 'ic-sm')}</span>`}
            <div class="ws-chip-txt"><b title="${esc(t ? t.name : id)}">${esc(t ? t.name : id)}</b><span>${sm[0]}</span></div>
            <button type="button" data-remove-template="${esc(id)}" aria-label="移除模板 ${esc(t ? t.name : id)}">${ICON('x', 'ic-sm')}</button>
          </div>`;
        }).join('');
      }
    }
    if (count) count.textContent = S.selT.size ? `已选 ${S.selT.size} 条 · 就绪 ${readyIds.length} 条` : '';

    const combos = readyIds.length * bgIds.length;
    const maxBatch = Number(S.overview && S.overview.max_batch_items ? S.overview.max_batch_items : 120);
    const sum = $('#wsGenSummary');
    if (sum) {
      sum.innerHTML = `<div class="ws-formula">
          <div><b>${readyIds.length}</b><span>就绪模板</span></div><i>×</i>
          <div><b>${bgIds.length}</b><span>新背景</span></div><i>=</i>
          <div class="ws-formula-total"><b>${combos}</b><span>条成片</span></div>
        </div>
        <div class="ws-sum-row"><span>输出规格</span><b>跟随模板竖屏</b></div>
        <div class="ws-sum-row"><span>原声音轨</span><b>保留并校验</b></div>
        <div class="ws-sum-row"><span>预计耗时</span><b>${estimateText(combos)}</b></div>`;
    }
    const maxEl = $('#wsMaxBatch');
    if (maxEl) maxEl.textContent = String(maxBatch);

    let baseMsg = '';
    if (combos > maxBatch) baseMsg = `本次 ${combos} 条超过单批上限 ${maxBatch} 条，请减少已选模板或背景。`;
    else if (!readyIds.length && S.selT.size) baseMsg = '所选模板还没准备好，请先到模板库完成拆层。';
    else if (!readyIds.length) baseMsg = '还没选已就绪模板，先去模板库选一条。';
    else if (!bgIds.length) baseMsg = '再选至少 1 个新背景，就可以生成。';
    else if (S.selT.size > readyIds.length) baseMsg = `有 ${S.selT.size - readyIds.length} 条已选模板未就绪或源文件丢失，将只生成就绪的 ${readyIds.length} 条。`;
    const msg = baseMsg || S.genError;
    const err = $('#wsGenError');
    if (err) {
      if (msg) {
        err.textContent = msg;
        err.classList.remove('hidden');
        err.classList.toggle('warn', !!(baseMsg && combos > 0 && combos <= maxBatch));
      } else {
        err.classList.add('hidden');
      }
    }
    const btn = $('#wsGenerateBtn');
    if (btn) {
      btn.disabled = combos < 1 || combos > maxBatch || !!S.busyGen;
      btn.innerHTML = S.busyGen
        ? `<span class="spin"></span>正在提交任务…`
        : `${ICON('flame')}${combos > 0 && combos <= maxBatch ? `批量生成 ${combos} 条成片` : '选择模板和背景后生成'}`;
    }
  }

  async function generateNow() {
    if (S.busyGen) return;
    const tids = readySelectedIds();
    const bids = selectedBgIds();
    const maxBatch = Number(S.overview && S.overview.max_batch_items ? S.overview.max_batch_items : 120);
    if (!tids.length || !bids.length || tids.length * bids.length > maxBatch) return;
    S.busyGen = true;
    S.genError = '';
    renderGenerate(true);
    try {
      const titleEl = $('#wsGenTitle');
      const title = titleEl ? titleEl.value.trim() : '';
      const motion = Math.round(Number(S.motion) * 10) / 1000;
      await api('/api/workshop/generate', { method: 'POST', body: { template_ids: tids, background_ids: bids, motion, title } });
      toast(`已提交生成任务：${tids.length} × ${bids.length} = ${tids.length * bids.length} 条成片`, 'ok');
      if (titleEl) titleEl.value = '';
      S.busyGen = false;
      await loadAll();
      setTab('outputs');
    } catch (e) {
      S.busyGen = false;
      S.genError = '提交失败：' + (e.message || String(e));
      toast(S.genError, 'err', 7000);
      renderGenerate(true);
    }
  }

  // ------------------------------------------------------------ jobs
  function jobItemRow(it) {
    const label = ITEM_STATUS[it.status] || it.status || '';
    let detail = '';
    if (it.status === 'failed') {
      detail = `<span class="ws-ji-err" title="${esc(it.error || '')}">${esc(it.error || '渲染失败')}</span>`;
    } else if (it.status === 'running') {
      const p = Math.max(0, Math.min(100, Number(it.progress) || 0));
      detail = `<span class="ws-ji-progress" title="${esc(it.stage || '')}"><i style="width:${p}%"></i></span><span class="ws-ji-pct">${Math.round(p)}%</span>`;
    } else {
      detail = `<span class="ws-ji-state">${esc(it.stage || label)}</span>`;
    }
    return `<div class="ws-job-item ${it.status}">
      <span class="ws-ji-dot"></span>
      <span class="ws-ji-name" title="${esc((it.template_name || '') + ' → ' + (it.background_name || ''))}">${esc(it.template_name || '模板')} → ${esc(it.background_name || '背景')}</span>
      ${detail}
    </div>`;
  }

  function jobCard(j) {
    const sm = JOB_STATUS[j.status] || ['未知', 'badge-muted'];
    const total = Number(j.total) || (j.items ? j.items.length : 0);
    const done = Number(j.done) || 0;
    const failed = Number(j.failed) || 0;
    const pct = j.status === 'done' ? 100 : Math.max(0, Math.min(100, Number(j.progress) || 0));
    const items = Array.isArray(j.items) ? j.items : [];
    const active = j.status === 'queued' || j.status === 'running';
    let picks = [];
    const runningItems = items.filter((it) => it.status === 'running');
    const pendingItems = items.filter((it) => it.status === 'pending');
    const failedItems = items.filter((it) => it.status === 'failed');
    const doneItems = items.filter((it) => it.status === 'done');
    if (active) {
      picks = runningItems.slice(0, 6);
      picks = picks.concat(pendingItems.slice(0, Math.max(0, 5 - picks.length)));
      if (picks.length < 10) picks = picks.concat(failedItems.slice(0, 10 - picks.length));
      if (!picks.length && doneItems.length) picks = doneItems.slice(-3);
    } else if (failedItems.length) {
      picks = failedItems.slice(0, 10);
    }
    const pickSet = new Set(picks.map((it) => it.idx));
    const hiddenPending = pendingItems.filter((it) => !pickSet.has(it.idx)).length;
    const hiddenFailed = failedItems.filter((it) => !pickSet.has(it.idx)).length;
    const moreBits = [];
    if (hiddenPending) moreBits.push(`${hiddenPending} 条排队中`);
    if (hiddenFailed) moreBits.push(`${hiddenFailed} 条失败未展开`);
    const statusLabel = j.status === 'partial' || j.status === 'failed'
      ? `<span class="ws-ji-err">失败项详见展开行</span>`
      : '';
    return `<article class="ws-job-card ${esc(j.status)}" data-jid="${esc(j.id)}">
      <div class="ws-job-head">
        <div class="ws-job-title-wrap">
          <div class="ws-job-title"><span class="ws-job-name">${esc(j.title || '未命名任务')}</span><span class="badge ${sm[1]}">${active ? '<i class="pulse"></i>' : ''}${sm[0]}</span></div>
          <div class="ws-job-meta">${fmtTime(j.created_at)} · 完成 ${done}/${total}${failed ? ` · 失败 ${failed}` : ''} · 背景缓推 ${(Number(j.motion || 0) * 100).toFixed(1)}%</div>
        </div>
        <div class="ws-job-side">
          <span class="ws-job-pct">${pct.toFixed(0)}%</span>
          ${!active ? `<button class="btn btn-ghost btn-sm btn-icon ws-icon-btn" type="button" data-action="delete-job" data-jid="${esc(j.id)}" title="任务及成片移入回收站" aria-label="删除任务 ${esc(j.title || '')}">${ICON('trash', 'ic-sm')}</button>` : ''}
        </div>
      </div>
      <div class="ws-progress ws-job-progress"><i style="width:${pct}%"></i></div>
      ${(active && items.length <= 4 && doneItems.length) ? `<div class="ws-job-summary">${ICON('check', 'ic-sm')}${doneItems.length} 条已完成，成片已进入成片库</div>` : ''}
      ${picks.length ? `<div class="ws-job-items">${picks.map(jobItemRow).join('')}</div>` : (j.status === 'done' ? `<div class="ws-job-summary">${ICON('check', 'ic-sm')}${done} 条成片已完成，可在下方成片库预览下载</div>` : '')}
      ${moreBits.length ? `<div class="ws-job-more">另有 ${moreBits.join('、')}</div>` : ''}
    </article>`;
  }

  function renderJobs(force = false) {
    const sig = JSON.stringify([S.jobs, S.tab]);
    if (!force && S.sig.jobs === sig) return;
    S.sig.jobs = sig;
    const box = $('#wsJobsList');
    const count = $('#wsJobsCount');
    if (count) count.textContent = S.jobs.length ? `${S.jobs.length} 个任务` : '';
    if (!box) return;
    if (!S.jobs.length) {
      box.innerHTML = `<div class="ws-jobs-empty"><span class="ws-empty-ic">${ICON('flame', 'ic-lg')}</span><b>还没有生成任务</b><p>到「换背景生成」勾选模板和新背景，提交后进度会实时显示在这里。</p><button class="btn btn-ghost btn-sm" type="button" data-action="goto-generate">去配一个背景</button></div>`;
      return;
    }
    box.innerHTML = S.jobs.map(jobCard).join('');
  }

  // ------------------------------------------------------------ desktop storage / export
  function desktopReady() { return !!window.PianforgeDesktopUI?.available(); }

  // ------------------------------------------------------------ recoverable library actions
  function trashBlocked() {
    return S.busyGen || S.exportBusy || !!exportActive() ||
      (S.overview?.running_jobs || 0) > 0 || S.jobs.some(j => ['queued','running'].includes(j.status)) ||
      S.outputs.some(it => ['queued','running','pending','copying'].includes(it.export_status));
  }
  function trashRef(item) {
    if (!item || !['template','background','output','job'].includes(item.kind)) return null;
    if (item.kind === 'output') {
      const ref = exportRef(item);
      return ref ? {kind:'output',...ref} : null;
    }
    return typeof item.id === 'string' && item.id ? {kind:item.kind,id:item.id} : null;
  }
  function trashKey(ref) {
    const clean = trashRef(ref);
    return clean ? JSON.stringify(clean) : '';
  }
  function trashLabel(ref) {
    if (ref.kind === 'output') {
      return S.outputs.find(it=>it.job_id===ref.job_id && Number(it.idx)===Number(ref.idx))?.download_name ||
        '成片 ' + ref.job_id + ' / ' + ref.idx;
    }
    const names = ref.kind === 'template' ? [...S.tMap.values()] : ref.kind === 'background' ? S.bgs : S.jobs;
    return names.find(it=>it.id===ref.id)?.name || names.find(it=>it.id===ref.id)?.title || ref.id;
  }
  function selectedTrashRefs(kind) {
    if (kind === 'template') return [...S.selT].map(id=>({kind,id}));
    if (kind === 'background') return [...S.selB].map(id=>({kind,id}));
    return S.outputs.filter(it=>S.exportSelection.has(outputKey(it))).map(it=>trashRef({kind:'output',...it})).filter(Boolean);
  }
  function renderTrashControls() {
    if (!root || !desktopReady()) return;
    const blocked = !!trashBlocked() || S.trashBusy || !!S.purgePreview;
    for (const [kind,id] of [['template','wsTrashTemplates'],['background','wsTrashBackgrounds'],['output','wsTrashOutputs']]) {
      const btn = $('#'+id);
      if (!btn) continue;
      const count = selectedTrashRefs(kind).length;
      btn.disabled = blocked || !count;
      btn.textContent = '移入回收站（所选 ' + count + '）';
      btn.title = blocked ? '等生成、导出或当前操作结束后再试' : '保留原件，可从回收站恢复';
    }
    for (const btn of $$('[data-action="trash-output"]',root)) {
      btn.disabled = blocked;
      btn.title = blocked ? '等生成或导出结束后再试' : '可从回收站恢复，不会删除成片文件';
    }
    for (const btn of $$('[data-action="delete-template"],[data-action="delete-bg"],[data-action="delete-job"]',root)) {
      btn.disabled = blocked;
    }
    renderTrashSelection(); renderPurgePreview();
  }
  function renderTrashFeedback() {
    const box = $('#wsTrashActionResult');
    if (!box) return;
    const result = S.trashResult;
    box.hidden = !result;
    if (!result) return;
    box.replaceChildren();
    const title = document.createElement('strong');
    title.textContent = result.uncertain
      ? '彻底删除结果未确认，请刷新回收站确认当前状态；无法确认实际释放空间。'
      : (result.purge ? '彻底删除结果：' : (result.restore ? '恢复结果：' : '回收站操作结果：')) +
        '成功 ' + result.done + ' 条，失败 ' + result.failed + ' 条。' +
        (result.purge ? '实际释放 ' + fmtBytes(result.releasedBytes) + '。' : '未释放磁盘空间。');
    box.append(title);
    for (const item of (result.items || []).filter(x=>x.status==='failed')) {
      const line = document.createElement('p');
      line.textContent = (item.label || trashLabel(item)) + '：' + (item.message || '未成功，稍后重试');
      box.append(line);
    }
    if (result.purge && result.retained?.length) {
      for (const item of result.retained) {
        const line = document.createElement('p');
        line.textContent = '保护保留：' + (item.label || trashLabel(item)) + ' — ' +
          (item.reason || item.message || '受保护文件未删除') + (item.path ? ' · ' + item.path : '');
        box.append(line);
      }
    }
    if (result.error) {
      const line = document.createElement('p'); line.textContent = result.error; box.append(line);
    }
  }
  function renderTrashSelection() {
    if (!root) return;
    const list = $('#wsTrashList');
    if (!list) return;
    const keys = new Set(S.trashItems.map(trashKey).filter(Boolean));
    for (const key of [...S.trashSelection]) if (!keys.has(key)) S.trashSelection.delete(key);
    for (const box of $$('input[data-trash-key]',list)) box.checked = S.trashSelection.has(box.dataset.trashKey);
    const unavailable = S.trashBusy || !!S.purgePreview;
    const blocked = unavailable || !!trashBlocked();
    $('#wsTrashSelectAll').disabled = unavailable || !keys.size;
    $('#wsTrashClear').disabled = unavailable || !S.trashSelection.size;
    const restore = $('#wsRestoreSelected'); restore.disabled = unavailable || !S.trashSelection.size;
    restore.textContent = '恢复所选（' + S.trashSelection.size + '）';
    for (const input of $$('input[data-trash-key]',list)) input.disabled = unavailable;
    for (const button of $$('[data-action="restore-trash-one"]',list)) button.disabled = unavailable;
    const selected = $('#wsPurgeSelected'); selected.disabled = blocked || !S.trashSelection.size;
    selected.textContent = '彻底删除所选（' + S.trashSelection.size + '）';
    $('#wsPurgeAll').disabled = blocked || !S.trashLoaded || !keys.size;
    for (const button of $$('[data-action="purge-trash-one"]',list)) button.disabled = blocked;
    for (const button of [selected,$('#wsPurgeAll'),...$$('[data-action="purge-trash-one"]',list)]) {
      button.title = trashBlocked() ? '请等待生成或导出结束后再彻底删除' : '需要预览并明确确认；不可撤销';
    }
  }
  function trashDate(value) {
    if (!value) return '时间未记录';
    const date = Number.isFinite(Number(value)) ? new Date(Number(value)*1000) : new Date(value);
    return Number.isNaN(date.getTime()) ? '时间未记录' : date.toLocaleString('zh-CN');
  }
  function renderTrash() {
    const list = $('#wsTrashList');
    if (!list) return;
    const kindNames={template:'模板',background:'背景',output:'成片',job:'生成任务'};
    $('#wsTrashCount').textContent = S.trashLoaded ? '共 ' + S.trashItems.length + ' 条' : '';
    $('#wsTrashError').textContent = S.trashError;
    $('#wsTrashEmpty').hidden = !S.trashLoaded || !!S.trashItems.length;
    list.innerHTML = S.trashItems.map(item => {
      const key = trashKey(item);
      if (!key) return '';
      return '<article class="pf-trash-item"><label><input type="checkbox" data-trash-key="' + esc(key) + '"> ' +
        '<strong>' + esc(item.name || trashLabel(item)) + '</strong></label><div>' +
        esc(kindNames[item.kind] || '') + ' · ' + esc(trashDate(item.deleted_at)) + '</div>' +
        (item.original_path ? '<div class="pf-original-path">原位置：' + esc(item.original_path) + '</div>' : '') +
        '<div class="pf-trash-row-actions"><button type="button" class="btn btn-ghost btn-sm" data-action="restore-trash-one" data-trash-key="' + esc(key) + '">恢复</button>' +
        '<button type="button" class="btn btn-ghost btn-sm pf-danger pf-permanent" data-action="purge-trash-one" data-trash-key="' + esc(key) + '">彻底删除</button></div></article>';
    }).join('');
    renderTrashSelection();
    renderPurgePreview();
    renderTrashFeedback();
  }
  async function loadTrash(force = false) {
    if (!desktopReady() || (S.trashLoaded && !force)) return;
    if (S.trashLoading) return S.trashLoading;
    S.trashLoading = (async () => {
      try {
        const data = await api('/api/workshop/trash');
        S.trashItems = Array.isArray(data.items) ? data.items : [];
        S.trashLoaded = true;
        S.trashError = '';
      } catch (err) {
        S.trashError = '读取回收站失败：' + (err.message || String(err)) + '。请重试读取。';
      } finally {
        S.trashLoading = null; renderTrash();
      }
    })();
    return S.trashLoading;
  }
  async function applyTrash(refs, restore = false) {
    if (!desktopReady() || S.trashBusy || S.purgePreview) return;
    const clean = [...new Map(refs.map(trashRef).filter(Boolean).map(ref=>[trashKey(ref),ref])).values()];
    if (!clean.length) return;
    if (!restore) {
      if (trashBlocked()) { toast('有生成或导出任务在运行，请完成后再移入回收站。','info'); return; }
      if (!window.confirm('将选中的 ' + clean.length + ' 条移入回收站？\n源视频、外置素材和原成片保留，可恢复，不释放磁盘空间。')) return;
    }
    if (S.trashLoading) await S.trashLoading;
    if (S.trashBusy) return;
    if (!restore && trashBlocked()) { toast('有生成或导出任务在运行，请稍后重试。','info'); return; }
    const labels = new Map(clean.map(ref=>[trashKey(ref),restore ? S.trashItems.find(it=>trashKey(it)===trashKey(ref))?.name : trashLabel(ref)]));
    S.trashBusy = true;
    renderTrashControls(); renderTrashSelection();
    try {
      const data = await api('/api/workshop/trash' + (restore ? '/restore' : ''),{method:'POST',body:{items:clean}});
      const items = (Array.isArray(data.items) ? data.items : []).map(it=>({...it,label:labels.get(trashKey(it))}));
      S.trashResult = {restore,done:Number(data.done)||0,failed:Number(data.failed)||0,items};
      for (const it of items) if (it.status==='done') {
        if (restore) S.trashSelection.delete(trashKey(it));
        else if (it.kind==='template') { S.selT.delete(it.id); S.tMap.delete(it.id); }
        else if (it.kind==='background') S.selB.delete(it.id);
        else if (it.kind==='output') S.exportSelection.delete(outputKey(it));
      }
      toast((restore ? '恢复' : '移入回收站') + '：成功 ' + S.trashResult.done + ' 条，失败 ' + S.trashResult.failed + ' 条',
        S.trashResult.failed ? 'err' : 'ok',6500);
      await loadAll();
      if (S.tab==='trash' || S.trashLoaded) await loadTrash(true);
    } catch (err) {
      S.trashResult = {restore,done:0,failed:clean.length,items:[],error:'操作未完成：' + (err.message || String(err)) + '。请刷新回收站确认状态后重试。'};
    } finally {
      S.trashBusy = false;
      renderTrashFeedback(); renderTrashControls(); renderTrashSelection();
    }
  }

  // ------------------------------------------------------------ one-time permanent deletion preview
  function purgeLabel(item) {
    return item.name || item.label || S.trashItems.find(it=>trashKey(it)===trashKey(item))?.name || trashLabel(item);
  }
  function renderPurgePreview() {
    const box = $('#wsPurgePreview');
    if (!box) return;
    const snapshot = S.purgePreview;
    box.hidden = !snapshot;
    if (!snapshot) return;
    $('#wsPurgePreviewSummary').textContent = '本次快照：' + snapshot.items.length + ' 条 · 预计释放 ' +
      fmtBytes(snapshot.estimatedBytes) + ' · ' + snapshot.protected + ' 条涉及受保护或保留文件。';
    $('#wsPurgePreviewItems').innerHTML = '<p>待彻底删除的快照条目：</p><ul>' +
      snapshot.items.map(item=>'<li>' + esc(purgeLabel(item)) + '</li>').join('') + '</ul>';
    $('#wsPurgePreviewRetained').innerHTML = snapshot.retained.length
      ? '<p>受保护、不会删除的内容：</p><ul>' + snapshot.retained.map(item =>
        '<li>' + esc(purgeLabel(item)) + ' — ' + esc(item.reason || item.message || '受保护') +
        (item.path ? ' · ' + esc(item.path) : '') + '</li>').join('') + '</ul>'
      : '';
    const confirm = $('#wsPurgeConfirm');
    confirm.disabled = S.trashBusy || !!trashBlocked();
    confirm.title = trashBlocked() ? '生成或导出仍在运行，请稍后重新预览' : '仅删除本次快照中的条目';
    $('#wsPurgeCancel').disabled = S.trashBusy;
  }
  async function previewPurge(refs = [], all = false) {
    if (!desktopReady() || S.trashBusy || S.purgePreview || trashBlocked()) return;
    const clean = [...new Map(refs.map(trashRef).filter(Boolean).map(ref=>[trashKey(ref),ref])).values()];
    if (!all && !clean.length) return;
    S.trashBusy = true;
    S.trashError = '';
    renderTrashControls();
    try {
      const data = await api('/api/workshop/trash/purge-preview',{method:'POST',body:all ? {all:true} : {all:false,items:clean}});
      // The server normalizes scope. Reject invalid/ambiguous preview data, and never
      // convert an "all" preview back into an "all" destructive request.
      const snapshot = Array.isArray(data.items) ? data.items.map(trashRef) : [];
      const count = Number(data.count), estimated = Number(data.estimated_bytes), protectedCount = Number(data.protected);
      if (snapshot.some(ref=>!ref) || new Set(snapshot.map(trashKey)).size !== snapshot.length ||
          count !== snapshot.length || !Number.isFinite(estimated) || estimated < 0 ||
          !Number.isFinite(protectedCount) || protectedCount < 0 ||
          typeof data.preview_token !== 'string' || !data.preview_token) throw new Error('服务没有返回完整有效的删除快照，未执行删除');
      if (!all && snapshot.some(ref=>!clean.some(x=>trashKey(x)===trashKey(ref)))) throw new Error('预览包含未选择的条目，已停止');
      if (!snapshot.length) {
        toast('回收站没有可彻底删除的条目','info');
        await loadTrash(true);
        return;
      }
      if (S.tab !== 'trash') return;
      S.purgePreview = {items:snapshot,estimatedBytes:estimated,protected:protectedCount,
        retained:Array.isArray(data.retained) ? data.retained : [],token:data.preview_token};
    } catch (err) {
      S.trashError = '无法准备彻底删除：' + (err.message || String(err)) + '。未执行永久删除，请刷新后重试。';
    } finally {
      S.trashBusy = false;
      renderTrash(); renderTrashControls();
      if (S.purgePreview) $('#wsPurgeCancel')?.focus();
    }
  }
  function cancelPurge() {
    if (S.trashBusy) return;
    S.purgePreview = null;
    renderTrashSelection(); renderTrashControls(); renderPurgePreview();
  }
  async function applyPurge() {
    const snapshot = S.purgePreview;
    if (!desktopReady() || !snapshot?.items.length || S.trashBusy || trashBlocked()) return;
    const labels = new Map(snapshot.items.map(ref=>[trashKey(ref),purgeLabel(ref)]));
    S.trashBusy = true;
    S.trashError = '';
    renderTrashControls();
    try {
      const result = await api('/api/workshop/trash/purge',{method:'POST',
        body:{items:snapshot.items,confirm:true,preview_token:snapshot.token}});
      const released = Number(result.released_bytes ?? result.space_freed_bytes);
      if (!Array.isArray(result.removed) || !Array.isArray(result.failed) ||
          !Number.isFinite(released) || released < 0) throw new Error('删除结果缺少有效的实盘统计');
      const removed = result.removed.map(trashRef).filter(Boolean);
      const failed = result.failed.map(item=>({...item,status:'failed',label:labels.get(trashKey(item))}));
      const retained = (Array.isArray(result.retained) ? result.retained : []).map(item=>({...item,label:labels.get(trashKey(item))}));
      const removedKeys = new Set(removed.map(trashKey));
      S.trashItems = S.trashItems.filter(item=>!removedKeys.has(trashKey(item)));
      for (const item of removed) S.trashSelection.delete(trashKey(item));
      for (const item of failed) if (trashKey(item)) S.trashSelection.add(trashKey(item));
      S.trashResult = {purge:true,done:removed.length,failed:failed.length,items:failed,releasedBytes:released,retained};
      toast('彻底删除：成功 ' + removed.length + ' 条，失败 ' + failed.length + ' 条；实际释放 ' + fmtBytes(released),
        failed.length ? 'err' : 'ok',7500);
    } catch (err) {
      // A connection failure may occur after server execution. Never imply that no
      // files were deleted or that the estimated amount was released.
      S.trashResult = {purge:true,uncertain:true,items:[],error:'请求结果未确认：' + (err.message || String(err)) + '。请重新读取后再发起新的预览。'};
    } finally {
      S.purgePreview = null;
      try { await loadTrash(true); await loadAll(); }
      finally {
        S.trashBusy = false;
        renderTrash(); renderTrashControls(); renderTrashFeedback();
      }
    }
  }

  // ------------------------------------------------------------ explicitly enabled local MCP
  function safeMcpConfig(raw) {
    try {
      const parsed = JSON.parse(raw);
      const item = parsed?.mcpServers?.pianforge;
      if (Object.keys(parsed).length !== 1 || Object.keys(parsed.mcpServers).length !== 1 ||
          Object.keys(item).some(key=>!['command','args'].includes(key)) ||
          typeof item.command !== 'string' || !Array.isArray(item.args) ||
          item.args.length !== 2 || item.args[0] !== '-u' || typeof item.args[1] !== 'string' ||
          !/mcp_server\.py$/i.test(item.args[1])) return '';
      return JSON.stringify({mcpServers:{pianforge:{command:item.command,args:item.args}}},null,2);
    } catch (_) { return ''; }
  }
  function renderMcp() {
    const box = $('#wsMcpStatus');
    if (!box) return;
    box.querySelector('span').textContent = S.mcpEnabled === null ? '状态尚未读取' : (S.mcpEnabled ? '已启用 · 本机 Agent 可连接' : '未启用（默认关闭）');
    box.classList.toggle('enabled',S.mcpEnabled===true);
    $('#wsMcpError').textContent = S.mcpError;
    $('#wsMcpEnable').disabled = S.mcpBusy || S.mcpEnabled !== false;
    $('#wsMcpDisable').disabled = S.mcpBusy || S.mcpEnabled !== true;
    $('#wsMcpCopy').disabled = S.mcpBusy || S.mcpEnabled !== true || !S.mcpConfig;
    $('#wsMcpRefresh').disabled = S.mcpBusy;
    $('#wsMcpConfig').textContent = S.mcpConfig || '暂未取得有效配置。请重新检查。';
  }
  async function readMcpStatus() {
    const response = await window.PianforgeDesktopUI.request('mcpStatus',{});
    if (typeof response?.enabled !== 'boolean') throw new Error('未收到有效连接状态');
    S.mcpEnabled = response.enabled;
    S.mcpConfig = safeMcpConfig(response.config);
    S.mcpError = S.mcpConfig ? '' : '配置格式异常，为安全起见不显示或复制，请重新检查。';
  }
  async function loadMcp() {
    if (!desktopReady() || S.mcpBusy) return;
    S.mcpBusy = true; S.mcpError = ''; renderMcp();
    try { await readMcpStatus(); }
    catch (err) { S.mcpError = '无法读取桌面 MCP 状态：' + (err.message || String(err)) + '。请保持片炉打开并重试。'; }
    finally { S.mcpBusy = false; renderMcp(); }
  }
  async function changeMcp(action) {
    if (!desktopReady() || S.mcpBusy) return;
    S.mcpBusy = true; S.mcpError = ''; renderMcp();
    try {
      if (action === 'mcpCopyConfig') {
        if (!S.mcpConfig || !S.mcpEnabled) return;
        const result = await window.PianforgeDesktopUI.request(action,{});
        if (!result?.copied) throw new Error('未成功写入剪贴板');
        toast('MCP 配置已复制，可粘贴到本地 Agent。','ok');
      } else {
        const result = await window.PianforgeDesktopUI.request(action,{});
        if (typeof result?.enabled !== 'boolean') throw new Error('未收到明确的授权状态');
        S.mcpEnabled = result.enabled;
        await readMcpStatus();
      }
    } catch (err) { S.mcpError = 'MCP 操作未完成：' + (err.message || String(err)) + '。请检查状态后重试。'; }
    finally { S.mcpBusy = false; renderMcp(); }
  }

  function renderStorage() {
    if (!root) return;
    for (const card of $$('[data-storage-kind]', root)) {
      const kind = card.dataset.storageKind;
      const current = S.storage?.[kind + '_dir'] || '';
      const custom = !!S.storage?.[kind + '_custom'];
      const readable = card.querySelector('[data-storage-value]');
      readable.textContent = !S.storage
        ? (S.storageError ? '暂时无法读取' : '正在读取…')
        : (current || (kind === 'output' ? '仅保存在内部成片库' : '应用默认位置'));
      readable.title = current;
      const free = S.storage?.[kind + '_free_bytes'];
      card.querySelector('[data-storage-space]').textContent = Number.isFinite(free)
        ? '可用空间：' + fmtBytes(free) : '';
      card.querySelector('[data-storage-error]').textContent = S.storageError;
      card.querySelector('[data-storage-retry]').hidden = !S.storageError;
      card.querySelector('[data-action="choose-storage"]').disabled = S.storageBusy || !S.storage;
      card.querySelector('[data-action="reset-storage"]').disabled = S.storageBusy || !custom;
    }
  }

  async function loadStorage(force = false) {
    if (!desktopReady() || S.storageBusy || (S.storage && !force)) return S.storage;
    if (S.storageTask) return S.storageTask;
    S.storageTask = (async () => {
      try {
        S.storage = await api('/api/workshop/storage');
        S.storageError = '';
      } catch (err) { S.storageError = '读取存储设置失败：' + (err.message || String(err)); }
      finally { S.storageTask = null; renderStorage(); }
      return S.storage;
    })();
    return S.storageTask;
  }

  async function changeStorage(kind, reset = false) {
    if (!desktopReady() || S.storageBusy || !['template','output'].includes(kind)) return;
    if (S.storageTask) await S.storageTask;
    if (!S.storage) await loadStorage(true);
    if (!S.storage || S.storageBusy) return;
    S.storageBusy = true;
    S.storageError = '';
    renderStorage();
    try {
      const key = kind + '_dir';
      let path = '';
      if (!reset) {
        const result = await window.PianforgeDesktopUI.request('pickStorageFolder', {
          kind, current: S.storage[key] || S.storage['default_' + key] || ''
        });
        path = typeof result?.path === 'string' ? result.path : '';
        if (!path) return;
      }
      const result = await api('/api/workshop/storage', {method:'PUT', body:{[key]:path}});
      S.storage = result;
      toast(reset ? '已恢复默认存储' : '存储位置已更新', 'ok');
    } catch (err) {
      S.storageError = '保存失败：' + (err.message || String(err)) + '。原设置保留，请检查磁盘和权限后重试。';
    } finally {
      S.storageBusy = false;
      renderStorage();
    }
  }

  function exportRef(it) {
    const idx = it.idx;
    return typeof it.job_id === 'string' && it.job_id && idx !== null && idx !== undefined &&
      Number.isInteger(Number(idx)) && Number(idx) >= 0 ? {job_id:it.job_id,idx:Number(idx)} : null;
  }
  function outputKey(it) {
    const ref = exportRef(it);
    return ref ? JSON.stringify([ref.job_id,ref.idx]) : JSON.stringify(['legacy',it.id || it.output_url || it.download_url || '']);
  }
  function exportActive(job = S.exportJob) {
    return job && ['queued','running','cancelling'].includes(job.status);
  }
  function exportMarkup(it) {
    const key = outputKey(it);
    return '<div class="desktop-only pf-export-select">' +
      '<label class="ws-check"><input type="checkbox" data-export-key="' + esc(key) + '"' +
      (exportRef(it) ? '' : ' disabled') + '> 选中导出：' + esc(it.download_name || it.template_name || '成片') + '</label></div>' +
      '<div class="desktop-only pf-auto-export" data-auto-export="' + esc(key) + '" hidden></div>';
  }

  function renderExportSelection() {
    if (!root) return;
    const current = new Map(S.outputs.map(it => [outputKey(it),it]));
    for (const key of [...S.exportSelection]) if (!current.has(key)) S.exportSelection.delete(key);
    for (const box of $$('input[data-export-key]',root)) {
      box.checked = S.exportSelection.has(box.dataset.exportKey);
      box.disabled = !exportRef(current.get(box.dataset.exportKey) || {});
      box.closest('label')?.classList.toggle('selected',box.checked);
    }
    for (const box of $$('[data-auto-export]',root)) {
      const item = current.get(box.dataset.autoExport);
      const status = item?.export_status;
      const path = item?.export_path || '';
      const error = item?.export_error || '';
      let msg = '';
      if (status === 'done' || status === 'completed' || status === 'success' || status === 'exported') msg = '自动保存完成：' + path;
      else if (status === 'failed' || status === 'error') msg = '自动保存失败（内部成片仍在）：' + (error || '可选择后批量重新导出');
      else if (status === 'queued' || status === 'running' || status === 'pending') msg = '正在自动保存…';
      else if (path) msg = '自动保存位置：' + path;
      box.textContent = msg;
      box.title = msg;
      box.hidden = !msg;
      box.classList.toggle('failed',status === 'failed' || status === 'error');
    }
    const count = S.exportSelection.size;
    const available = S.outputs.reduce((n,it)=>n+(exportRef(it)?1:0),0);
    if ($('#wsExportSelected')) $('#wsExportSelected').textContent = '已选 ' + count + ' 条 / 当前列表 ' + available + ' 条';
    if ($('#wsExportSelectAll')) $('#wsExportSelectAll').disabled = !available;
    if ($('#wsExportClear')) $('#wsExportClear').disabled = !count;
    if ($('#wsBatchExportBtn')) $('#wsBatchExportBtn').disabled = !count || S.exportBusy || !!exportActive();
    renderTrashControls();
  }

  function renderExportJob() {
    if (!root) return;
    const box = $('#wsExportJob'), errorBox = $('#wsExportError'), job = S.exportJob;
    if (!box || !errorBox) return;
    errorBox.textContent = S.exportError;
    box.hidden = !job;
    if (!job) { renderExportSelection(); return; }
    const done = Number(job.done) || 0;
    const total = Number(job.total) || 0;
    const failed = Number(job.failed) || 0;
    const cancelled = Number(job.cancelled) || 0;
    const labels = {queued:'排队中',running:'正在导出',cancelling:'正在取消',completed:'导出结束',failed:'导出结束',cancelled:'已停止剩余导出'};
    const summary = (labels[job.status] || '正在读取') + ' · 成功 ' + done + ' / ' + total + ' 条' +
      (failed ? ' · 失败 ' + failed + ' 条' : '') + (cancelled ? ' · 取消 ' + cancelled + ' 条' : '');
    const text = $('#wsExportProgressText span');
    if (text.textContent !== summary) text.textContent = summary;
    // Percent complete may mean processed, not all copied; the success count above stays explicit.
    $('#wsExportProgress').value = Math.max(0,Math.min(100,Number(job.progress)||0));
    $('#wsExportDirectory').textContent = '目标：' + (job.directory || '');
    const rows = (job.items || []).filter(it => ['failed','cancelled','done'].includes(it.status)).map(it => {
      const success = it.status === 'done';
      return '<li class="' + (success ? 'pf-export-success' : 'pf-export-failure') + '">' +
        esc(it.name || '成片') + '：' + esc(success ? '已保存 ' + (it.output_name || '') :
        (it.status === 'cancelled' ? '已取消' : (it.error || '失败'))) + '</li>';
    });
    const details = $('#wsExportFailures');
    const detailsHtml = rows.length ? '<ul>' + rows.join('') + '</ul>' : '';
    if (details.innerHTML !== detailsHtml) details.innerHTML = detailsHtml;
    const cancel = $('#wsExportCancelBtn'), retry = $('#wsExportRetryBtn'), refresh = $('#wsExportPollRetryBtn');
    cancel.hidden = !exportActive(job); cancel.disabled = S.exportBusy;
    retry.hidden = !!exportActive(job) || !(failed || cancelled); retry.disabled = S.exportBusy;
    refresh.hidden = !S.exportError; refresh.disabled = S.exportBusy || S.exportRequesting;
    renderExportSelection();
  }
  function restoreExportId() {
    try { return sessionStorage.getItem('pianforge-last-export') || ''; } catch (_) { return ''; }
  }
  function rememberExport(job) {
    if (!job?.id) throw new Error('导出服务未返回有效任务编号');
    S.exportJob = job;
    try { sessionStorage.setItem('pianforge-last-export', job.id); } catch (_) {}
    S.exportError = '';
    renderExportJob();
    scheduleExportPoll();
  }
  function scheduleExportPoll() {
    if (S.exportTimer) clearTimeout(S.exportTimer);
    S.exportTimer = null;
    if (!S.hidden && exportActive() && desktopReady()) {
      S.exportTimer = setTimeout(pollExport,1100);
    }
  }
  async function pollExport() {
    const id = S.exportJob?.id || restoreExportId();
    if (!desktopReady() || !id || S.exportBusy || S.exportRequesting) return;
    S.exportRequesting = true;
    const revision = S.exportRevision;
    try {
      const job = await api('/api/workshop/exports/' + encodeURIComponent(id));
      if (revision === S.exportRevision) rememberExport(job);
    } catch (err) {
      if (revision === S.exportRevision) S.exportError = '读取导出进度失败：' + (err.message || String(err)) + '。可以重试读取。';
    } finally {
      S.exportRequesting = false;
      renderExportJob();
      scheduleExportPoll();
    }
  }

  async function startBatchExport() {
    if (!desktopReady() || S.exportBusy || exportActive()) return;
    const refs = S.outputs.filter(it => S.exportSelection.has(outputKey(it))).map(exportRef).filter(Boolean);
    if (!refs.length) return;
    ++S.exportRevision;
    S.exportBusy = true;
    S.exportError = '';
    renderExportJob();
    try {
      if (!S.storage) { await loadStorage(true); }
      const result = await window.PianforgeDesktopUI.request('pickStorageFolder', {
        kind:'output', current:S.storage?.output_dir || S.storage?.default_output_dir || ''
      });
      if (!result?.path) return;
      rememberExport(await api('/api/workshop/exports',{method:'POST',body:{items:refs,directory:result.path}}));
    } catch (err) { S.exportError = '未能启动批量导出：' + (err.message || String(err)) + '。请检查磁盘后重试。'; }
    finally { S.exportBusy = false; renderExportJob(); scheduleExportPoll(); }
  }
  async function exportCommand(action) {
    if (!S.exportJob?.id || S.exportBusy || !['cancel','retry'].includes(action)) return;
    ++S.exportRevision;
    S.exportBusy = true;
    S.exportError = '';
    renderExportJob();
    try {
      rememberExport(await api('/api/workshop/exports/' + encodeURIComponent(S.exportJob.id) + '/' + action,{method:'POST'}));
    } catch (err) { S.exportError = '导出操作失败：' + (err.message || String(err)) + '。可以重试。'; }
    finally { S.exportBusy = false; renderExportJob(); scheduleExportPoll(); }
  }

  // ------------------------------------------------------------ outputs
  function outputCard(it) {
    const matting = it.matting_mode === 'baked_pack'
      ? '<span class="badge badge-green" title="本片由模板预制透明层直接合成，跳过逐帧抠像；画面与实时 BGM 渲染一致">预制快渲</span>'
      : it.matting_mode === 'background_matting'
      ? '<span class="badge badge-green" title="本片使用 BackgroundMattingV2-HD 背景引导抠像 + 清晰叠加层回贴">智能抠像</span>'
      : it.matting_mode === 'classic_fallback'
        ? `<span class="badge badge-pink" title="抠像模型未生效，已回退经典算法：${esc(it.matting_error || '未知原因')}">兼容回退</span>`
        : '';
    const audio = it.audio_status === 'no_audio'
      ? '<span class="badge badge-muted" title="参考视频与成片均没有音轨">无音轨</span>'
      : it.audio_ok === true
      ? '<span class="badge badge-green">原声校验一致</span>'
      : it.audio_ok === false
        ? '<span class="badge badge-pink" title="成片音轨哈希与模板不一致">音频校验异常</span>'
        : '<span class="badge badge-muted">保留原声</span>';
    const vp = it.output_url || '';
    const poster = it.poster_url || '';
    const dl = it.download_url || it.output_url || '';
    return `<article class="ws-card ws-output-card">
      <div class="ws-out-video">
        <video controls preload="none" playsinline${poster ? ` poster="${esc(poster)}"` : ''} src="${esc(vp)}" aria-label="成片预览：${esc((it.template_name || '') + ' → ' + (it.background_name || ''))}"></video>
        <span class="ws-out-format">MP4 · 竖屏</span>
      </div>
      <div class="ws-out-body">
        ${exportMarkup(it)}
        <h4>${esc(it.template_name || '模板')} <span class="ws-out-arrow">→</span> ${esc(it.background_name || '背景')}</h4>
        <p class="ws-out-job" title="${esc(it.job_title || '')}">${esc(it.job_title || '未命名任务')}</p>
        <div class="ws-out-meta">${fmtTime(it.finished_at || it.created_at)} · ${fmtDur(it.duration)} · ${fmtBytes(it.output_size)}${it.width ? ` · ${it.width}×${it.height}` : ''}</div>
        <div class="ws-out-tags">${matting}${audio}<span class="badge badge-muted">缓推 ${(Number(it.motion || 0) * 100).toFixed(1)}%</span>${it.audio_ok === true && it.audio_md5_out ? `<span class="ws-out-md5 mono" title="成片音频 MD5：${esc(it.audio_md5_out)}">${esc(String(it.audio_md5_out).slice(0, 8))}</span>` : ''}</div>
        <div class="ws-out-actions">
          <a class="btn btn-primary btn-sm" href="${esc(dl)}" download="${esc(it.download_name || 'pianforge.mp4')}">${ICON('download', 'ic-sm')}下载成片</a>
          ${exportRef(it) ? '<button type="button" class="desktop-only pf-trash-single btn btn-ghost btn-sm pf-danger" data-action="trash-output" data-job-id="' + esc(it.job_id) + '" data-idx="' + esc(it.idx) + '">移入回收站</button>' : ''}
          <button class="btn btn-ghost btn-sm" type="button" data-action="reuse-output" data-tid="${esc(it.template_id)}" data-bid="${esc(it.background_id)}">${ICON('refresh', 'ic-sm')}再配一版</button>
        </div>
      </div>
    </article>`;
  }

  function renderOutputs(force = false) {
    const grid = $('#wsOutputsGrid');
    const empty = $('#wsOutputsEmpty');
    const count = $('#wsOutputsCount');
    if (count) {
      const shown = S.outputs.length;
      const total = Math.max(shown, Number(S.overview?.outputs) || 0);
      count.textContent = '当前列表 ' + shown + ' 条 / 成片库 ' + total + ' 条（最多显示最近 ' + OUTPUT_LIST_LIMIT + ' 条）';
    }
    if (!grid) return;
    if (!S.outputs.length) {
      grid.replaceChildren();
      S.outputCardSignatures.clear();
      if (empty) {
        empty.classList.remove('hidden');
        empty.innerHTML = '<div class="ws-empty-inner"><span class="ws-empty-ic">' + ICON('film','ic-lg') +
          '</span><b>成片库还是空的</b><p>先给模板挑一个新背景，生成完成后这里就能直接播放、下载。</p>' +
          '<button class="btn btn-ghost btn-sm" type="button" data-action="goto-generate">' + ICON('wand','ic-sm') + '去换背景</button></div>';
      }
      renderExportSelection();
      return;
    }
    if (empty) empty.classList.add('hidden');
    // Keyed reconciliation: export metadata updates and polling do not reset a playing preview.
    const prior = new Map([...grid.children].map(el=>[el.dataset.outputCardKey,el]));
    const keys = new Set();
    for (let i=0; i<S.outputs.length; i++) {
      const item = S.outputs[i], key = outputKey(item);
      keys.add(key);
      const {export_status,export_path,export_error,...visual} = item;
      const signature = JSON.stringify(visual);
      let card = prior.get(key);
      if (!card || S.outputCardSignatures.get(key) !== signature) {
        const tpl = document.createElement('template'); tpl.innerHTML = outputCard(item);
        const fresh = tpl.content.firstElementChild;
        fresh.dataset.outputCardKey = key;
        if (card) card.replaceWith(fresh);
        card = fresh;
        S.outputCardSignatures.set(key,signature);
      }
      if (grid.children[i] !== card) grid.insertBefore(card,grid.children[i] || null);
    }
    for (const el of [...grid.children]) if (!keys.has(el.dataset.outputCardKey)) {
      S.outputCardSignatures.delete(el.dataset.outputCardKey);
      el.remove();
    }
    renderExportSelection();
  }

  async function reuseOutput(tid, bid) {
    let t = S.tMap.get(tid);
    if (!t) {
      try {
        const r = await api('/api/workshop/templates?limit=0&ids=' + encodeURIComponent(tid));
        t = (r.items || [])[0];
        if (t) S.tMap.set(t.id, t);
      } catch (_) { /* ignore */ }
    }
    if (!t || t.status !== 'ready' || t.source_exists === false) {
      toast('对应模板已删除、未就绪或源视频不在原路径，无法复用组合', 'info', 5000);
      return;
    }
    S.selT = new Set([tid]);
    const hasBg = S.bgs.some((b) => b.id === bid && b.exists !== false);
    S.selB = new Set(hasBg ? [bid] : []);
    S.genError = '';
    setTab('generate');
    renderTemplates(true);
    renderBackgrounds(true);
    renderTop();
    if (!hasBg) toast('原背景已删除，请重新选一个新背景', 'info');
  }

  // ------------------------------------------------------------ actions
  async function pickWorkshop(kind, folder) {
    const desktop = window.PianforgeDesktopUI;
    if (!desktop?.available() || S.picking) return;
    S.picking = true;
    try {
      const paths = await desktop.paths(kind, folder);
      if (!paths.length) return;
      if (kind === 'background') await importBackgroundsPath(paths);
      else await scanTemplates(paths);
    } catch (e) {
      toast('选择文件失败：' + (e.message || String(e)) + '。请重试。', 'err', 7000);
    } finally { S.picking = false; }
  }
  async function scanTemplates(selectedPaths = null) {
    if (S.scanning) return;
    const pathEl = $('#wsImportPath');
    const paths = selectedPaths || (pathEl?.value.trim() ? [pathEl.value.trim()] : []);
    if (!paths.length) { toast('请先选择参考视频 / 文件夹，或填写本机路径', 'info'); return; }
    S.scanning = true;
    const btn = $('#wsScanBtn');
    if (btn) { btn.disabled = true; btn.textContent = '扫描登记中…'; }
    try {
      const recursive = $('#wsRecursive') ? $('#wsRecursive').checked : true;
      const autoPrepare = (paths.length <= 20) && ($('#wsAutoPrepare') ? $('#wsAutoPrepare').checked : true);
      let added = 0, skipped = 0, scanned = 0;
      const notes = [], errors = [];
      if (paths.length > 20) notes.push('本次选择超过20个源，导入后请分批准备模板。');
      for (const path of paths) {
        try {
          const res = await api('/api/workshop/templates/import_path', {method:'POST', body:{path,recursive,auto_prepare:autoPrepare}});
          added += Number(res.added) || 0;
          skipped += Number(res.skipped) || 0;
          scanned += Number(res.scanned) || 0;
          if (res.note) notes.push(res.note);
          if (selectedPaths) for (const id of (res.added_ids || [])) S.selT.add(id);
        } catch (err) { errors.push(err.message || String(err)); }
      }
      if (errors.length) toast('有 ' + errors.length + ' 项未导入：' + errors[0] + '。可以重新选择失败文件重试。', 'err', 8000);
      if (errors.length === paths.length) return;
      const note = notes.length ? '。' + notes.join('；') : '';
      if (added > 0) {
        S.sortNew = true; S.tplStatus = ''; S.search = ''; S.limit = 24;
        const sortEl = $('#wsSortNew'); if (sortEl) sortEl.checked = true;
        const st = $('#wsTplStatus'); if (st) st.value = '';
        const sr = $('#wsSearchInput'); if (sr) sr.value = '';
        toast('已登记 ' + added + ' 条模板，跳过已登记 ' + skipped + ' 条（共扫描 ' + scanned + ' 个视频）' + note, 'ok', 6500);
      } else {
        toast('扫描了 ' + scanned + ' 个视频，没有新增（跳过已登记 ' + skipped + ' 条）' + note, 'info', 5500);
      }
      await loadAll();
    } finally {
      S.scanning = false;
      const b2 = $('#wsScanBtn');
      if (b2) { b2.disabled = false; b2.innerHTML = ICON('folder') + '扫描并登记'; }
    }
  }

  async function uploadTemplates(input) {
    const files = Array.from(input.files || []);
    if (!files.length || S.uploading) return;
    S.uploading = true;
    const fd = new FormData();
    for (const f of files) fd.append('files', f, f.name);
    input.value = '';
    toast(`正在上传 ${files.length} 个参考视频并登记…`, 'info', 3500);
    try {
      const res = await api('/api/workshop/templates/upload', { method: 'POST', body: fd });
      const added = Number(res.added) || 0;
      const errs = Array.isArray(res.errors) ? res.errors : [];
      if (added > 0) {
        S.sortNew = true; S.tplStatus = ''; S.search = ''; S.limit = 24;
        const sortEl = $('#wsSortNew'); if (sortEl) sortEl.checked = true;
        const st = $('#wsTplStatus'); if (st) st.value = '';
        const sr = $('#wsSearchInput'); if (sr) sr.value = '';
        toast(`已上传并登记 ${added} 条模板${errs.length ? `，${errs.length} 个失败` : ''}，正在自动拆层`, 'ok', 5500);
      } else {
        toast(`上传失败：${errs[0] || '没有可用文件'}`, 'err', 6500);
      }
      if (errs.length && added > 0) toast(errs.slice(0, 2).join('；'), 'err', 6500);
      await loadAll();
    } catch (e) {
      toast('上传失败：' + (e.message || String(e)), 'err', 7000);
    } finally {
      S.uploading = false;
    }
  }

  async function prepareOne(tid) {
    try {
      const res = await api(`/api/workshop/templates/${encodeURIComponent(tid)}/prepare`, { method: 'POST' });
      if (res.queued) toast('已加入拆层队列', 'ok', 2600);
      else toast('这条模板已在队列中或已就绪', 'info');
      await loadAll();
    } catch (e) {
      toast('准备失败：' + (e.message || String(e)), 'err', 6500);
    }
  }

  async function prepareBatchSelected() {
    const ids = prepCandidates();
    if (!ids.length) { toast('所选模板都已就绪或正在准备', 'info'); return; }
    try {
      const res = await api('/api/workshop/templates/prepare_batch', { method: 'POST', body: { ids } });
      toast(`已提交 ${Number(res.queued) || 0} 条模板加入拆层队列`, 'ok');
      await loadAll();
    } catch (e) {
      toast('准备失败：' + (e.message || String(e)), 'err', 6500);
    }
  }

  async function prepareAllPending() {
    const by = (S.overview && S.overview.templates_by_status) || {};
    const n = (by.pending || 0) + (by.failed || 0);
    if (!n) { toast('没有待处理或失败的模板', 'info'); return; }
    if (n > 10 && !window.confirm(`将把全部 ${n} 条待处理 / 失败模板加入拆层队列。\n全量拆层较耗时（约 25–40 秒/条），期间可以继续使用页面，之后也能按状态筛选查看进度。\n\n继续？`)) return;
    try {
      const res = await api('/api/workshop/templates/prepare_batch', { method: 'POST', body: { ids: [] } });
      toast(`已提交 ${Number(res.queued) || 0} 条模板加入拆层队列`, 'ok', 5000);
      await loadAll();
    } catch (e) {
      toast('提交失败：' + (e.message || String(e)), 'err', 6500);
    }
  }

  async function deleteTemplate(tid) {
    if (desktopReady()) return applyTrash([{kind:'template',id:tid}]);
    if (trashBlocked()) { toast('生成或导出仍在运行，请稍后重试。','info'); return; }
    const name = S.tMap.get(tid)?.name || tid;
    if (!window.confirm('将模板「' + name + '」移入回收站？原视频和缓存保留，不释放空间；可用桌面应用恢复。')) return;
    try {
      await api('/api/workshop/templates/' + encodeURIComponent(tid), {method:'DELETE'});
      S.selT.delete(tid); S.tMap.delete(tid);
      toast('模板已移入回收站','ok'); await loadAll();
    } catch (e) { toast('操作失败：' + (e.message || String(e)), 'err', 6500); }
  }

  async function importBackgroundsPath(selectedPaths = null) {
    if (S.scanningBg) return;
    const input = $('#wsBgPath');
    const raw = input ? input.value : '';
    const paths = selectedPaths || raw.split(/\r?\n/).map(s => s.trim().replace(/^"|"$/g, '')).filter(Boolean);
    if (!paths.length) { toast('请先选择背景文件 / 文件夹，或填写本机路径', 'info'); return; }
    S.scanningBg = true;
    const btn = $('#wsBgImportPathBtn');
    if (btn) btn.disabled = true;
    let added = 0, failed = [];
    try {
      for (const p of paths) {
        try {
          const res = await api('/api/workshop/backgrounds/import_path', {method:'POST', body:{path:p}});
          added += Number(res.added) || 0;
          if (selectedPaths) for (const item of (res.items || [])) if (item.id) S.selB.add(item.id);
        } catch (e) { failed.push(e.message || String(e)); }
      }
      if (added > 0) {
        if (input) input.value = '';
        toast('已添加 ' + added + ' 个背景素材', 'ok');
      }
      if (failed.length) toast('有 ' + failed.length + ' 条路径未导入：' + failed[0] + '。可重新选择这些文件重试。', 'err', 7500);
      await loadAll();
    } finally {
      S.scanningBg = false;
      if (btn) btn.disabled = false;
    }
  }

  async function uploadBackgrounds(input) {
    const files = Array.from(input.files || []);
    if (!files.length || S.uploading) return;
    S.uploading = true;
    const fd = new FormData();
    for (const f of files) fd.append('files', f, f.name);
    input.value = '';
    try {
      const res = await api('/api/workshop/backgrounds/upload', { method: 'POST', body: fd });
      const added = Number(res.added) || 0;
      const errs = Array.isArray(res.errors) ? res.errors : [];
      if (added > 0) toast(`已添加 ${added} 个背景素材${errs.length ? `，${errs.length} 个失败` : ''}`, 'ok');
      else toast(`上传失败：${errs[0] || '没有可用图片'}`, 'err', 6000);
      await loadAll();
    } catch (e) {
      toast('上传失败：' + (e.message || String(e)), 'err', 6500);
    } finally {
      S.uploading = false;
    }
  }

  async function deleteBackground(bid) {
    const b = S.bgs.find(x=>x.id===bid);
    if (!b) return;
    if (desktopReady()) return applyTrash([{kind:'background',id:bid}]);
    if (trashBlocked()) { toast('生成或导出仍在运行，请稍后重试。','info'); return; }
    if (b.builtin) { toast('内置样例背景不可删除','info'); return; }
    if (!window.confirm('将背景「' + b.name + '」移入回收站？原素材保留，不释放空间；可用桌面应用恢复。')) return;
    try {
      await api('/api/workshop/backgrounds/' + encodeURIComponent(bid), {method:'DELETE'});
      S.selB.delete(bid);
      toast('背景已移入回收站','ok'); await loadAll();
    } catch (e) { toast('操作失败：' + (e.message || String(e)), 'err', 6500); }
  }

  async function deleteJob(jid) {
    if (desktopReady()) return applyTrash([{kind:'job',id:jid}]);
    if (trashBlocked()) { toast('生成或导出仍在运行，请稍后重试。','info'); return; }
    const label = S.jobs.find(x=>x.id===jid)?.title || '这个任务';
    if (!window.confirm('将「' + label + '」及已生成成片移入回收站？文件保留、不释放空间；可用桌面应用恢复。')) return;
    try {
      await api('/api/workshop/jobs/' + encodeURIComponent(jid), {method:'DELETE'});
      toast('任务及成片已移入回收站','ok'); await loadAll();
    } catch (e) { toast('操作失败：' + (e.message || String(e)), 'err', 6500); }
  }

  async function refreshNow() {
    const btn = $('#wsRefreshBtn');
    if (btn) btn.disabled = true;
    await loadAll();
    if (btn) btn.disabled = false;
  }

  function clearTemplateFilter() {
    S.search = ''; S.tplStatus = ''; S.limit = 24;
    const sr = $('#wsSearchInput'); if (sr) sr.value = '';
    const st = $('#wsTplStatus'); if (st) st.value = '';
    loadAll();
  }

  // ------------------------------------------------------------ events
  function onClick(e) {
    const el = e.target instanceof Element ? e.target : (e.target && e.target.parentElement);
    if (!el) return;

    const tabBtn = el.closest('[data-ws-tab]');
    if (tabBtn) { setTab(tabBtn.dataset.wsTab); return; }

    const dv = el.closest('[data-detail-view]');
    if (dv) {
      if (S.detail) { S.detail.view = dv.dataset.detailView; renderDetail(); }
      return;
    }

    const actionEl = el.closest('[data-action]');
    if (actionEl) {
      const action = actionEl.dataset.action;
      if (action === 'select') return;
      if (action === 'close-detail') { closeDetail(); return; }
      if (action === 'delete-bg') { e.stopPropagation(); deleteBackground(actionEl.dataset.bid); return; }
      if (action === 'quick-generate') { quickGenerate(actionEl.dataset.tid); return; }
      if (action === 'detail') { openDetail(actionEl.dataset.tid); return; }
      if (action === 'prepare') { prepareOne(actionEl.dataset.tid); return; }
      if (action === 'delete-template') { deleteTemplate(actionEl.dataset.tid); return; }
      if (action === 'delete-job') { deleteJob(actionEl.dataset.jid); return; }
      if (action === 'trash-output') { applyTrash([{kind:'output',job_id:actionEl.dataset.jobId,idx:Number(actionEl.dataset.idx)}]); return; }
      if (action === 'restore-trash-one') {
        const item = S.trashItems.find(it=>trashKey(it)===actionEl.dataset.trashKey);
        if (item) applyTrash([item],true);
        return;
      }
      if (action === 'purge-trash-one') {
        const item = S.trashItems.find(it=>trashKey(it)===actionEl.dataset.trashKey);
        if (item) previewPurge([item]);
        return;
      }
      if (action === 'reuse-output') { reuseOutput(actionEl.dataset.tid, actionEl.dataset.bid); return; }
      if (action === 'choose-storage') { changeStorage(actionEl.dataset.kind); return; }
      if (action === 'reset-storage') { changeStorage(actionEl.dataset.kind,true); return; }
      if (action === 'reload-storage') { loadStorage(true); return; }
      if (action === 'goto-templates') { setTab('templates'); return; }
      if (action === 'goto-generate') { setTab('generate'); return; }
      if (action === 'clear-template-filter') { clearTemplateFilter(); return; }
      if (action === 'load-demos') { setTab('templates'); refreshNow(); return; }
    }

    const rmTpl = el.closest('[data-remove-template]');
    if (rmTpl) {
      const tid = rmTpl.dataset.removeTemplate;
      S.selT.delete(tid);
      S.genError = '';
      renderTop(); renderTemplates(true); renderGenerate(true);
      return;
    }

    if (el.closest('#wsTrashTemplates')) { applyTrash(selectedTrashRefs('template')); return; }
    if (el.closest('#wsTrashBackgrounds')) { applyTrash(selectedTrashRefs('background')); return; }
    if (el.closest('#wsTrashOutputs')) { applyTrash(selectedTrashRefs('output')); return; }
    if (el.closest('#wsTrashRefresh')) { loadTrash(true); return; }
    if (el.closest('#wsTrashSelectAll')) {
      for (const it of S.trashItems) if (trashKey(it)) S.trashSelection.add(trashKey(it));
      renderTrashSelection(); return;
    }
    if (el.closest('#wsTrashClear')) { S.trashSelection.clear(); renderTrashSelection(); return; }
    if (el.closest('#wsRestoreSelected')) {
      applyTrash(S.trashItems.filter(it=>S.trashSelection.has(trashKey(it))),true); return;
    }
    if (el.closest('#wsPurgeSelected')) {
      previewPurge(S.trashItems.filter(it=>S.trashSelection.has(trashKey(it)))); return;
    }
    if (el.closest('#wsPurgeAll')) { previewPurge([],true); return; }
    if (el.closest('#wsPurgeCancel')) { cancelPurge(); return; }
    if (el.closest('#wsPurgeConfirm')) { applyPurge(); return; }
    if (el.closest('#wsMcpRefresh')) { loadMcp(); return; }
    if (el.closest('#wsMcpEnable')) { changeMcp('mcpEnable'); return; }
    if (el.closest('#wsMcpDisable')) { changeMcp('mcpDisable'); return; }
    if (el.closest('#wsMcpCopy')) { changeMcp('mcpCopyConfig'); return; }
    if (el.closest('#wsExportSelectAll')) {
      for (const it of S.outputs) if (exportRef(it)) S.exportSelection.add(outputKey(it));
      renderExportSelection(); return;
    }
    if (el.closest('#wsExportClear')) { S.exportSelection.clear(); renderExportSelection(); return; }
    if (el.closest('#wsBatchExportBtn')) { startBatchExport(); return; }
    if (el.closest('#wsExportCancelBtn')) { exportCommand('cancel'); return; }
    if (el.closest('#wsExportRetryBtn')) { exportCommand('retry'); return; }
    if (el.closest('#wsExportPollRetryBtn')) { pollExport(); return; }
    if (el.closest('#wsRefreshBtn')) {
      refreshNow(); loadStorage(true); pollExport();
      if (S.tab==='trash') loadTrash(true);
      if (S.tab==='mcp') loadMcp();
      return;
    }
    if (el.closest('#wsPickTemplateFiles')) { pickWorkshop('video', false); return; }
    if (el.closest('#wsPickTemplateFolder')) { pickWorkshop('video', true); return; }
    if (el.closest('#wsPickBgFiles')) { pickWorkshop('background', false); return; }
    if (el.closest('#wsPickBgFolder')) { pickWorkshop('background', true); return; }
    if (el.closest('#wsScanBtn')) { scanTemplates(); return; }
    if (el.closest('#wsLoadMoreBtn')) {
      if (S.limit < S.tplTotal) { S.limit = Math.min(S.tplTotal, S.limit + 24); loadAll(); }
      return;
    }
    if (el.closest('#wsSelectReadyBtn')) {
      const ready = S.templates.filter((t) => t.status === 'ready');
      if (!ready.length) { toast('本页没有已就绪的模板', 'info'); return; }
      for (const t of ready) S.selT.add(t.id);
      S.genError = '';
      renderTop(); renderTemplates(true); renderGenerate(true);
      return;
    }
    if (el.closest('#wsClearSelBtn')) {
      S.selT.clear(); S.genError = '';
      renderTop(); renderTemplates(true); renderGenerate(true);
      return;
    }
    if (el.closest('#wsPrepareBatchBtn')) { prepareBatchSelected(); return; }
    if (el.closest('#wsPrepareAllBtn')) { prepareAllPending(); return; }
    if (el.closest('#wsToTemplatesBtn')) { setTab('templates'); return; }
    if (el.closest('#wsBgImportPathBtn')) { importBackgroundsPath(); return; }
    if (el.closest('#wsGenerateBtn')) { generateNow(); return; }

    const bgCard = el.closest('.ws-bg-card');
    if (bgCard) {
      if (el.closest('button')) return;
      toggleBg(bgCard.dataset.bid);
      return;
    }

    const tplCard = el.closest('.ws-template-card');
    if (tplCard) {
      if (el.closest('input,label,a,button')) return;
      toggleTemplate(tplCard.dataset.tid);
    }
  }

  function onChange(e) {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if (el.matches('input[data-trash-key]')) {
      const key = el.dataset.trashKey;
      if (el.checked) S.trashSelection.add(key); else S.trashSelection.delete(key);
      renderTrashSelection(); return;
    }
    if (el.matches('input[data-export-key]')) {
      const key = el.dataset.exportKey;
      if (el.checked) S.exportSelection.add(key); else S.exportSelection.delete(key);
      renderExportSelection(); return;
    }
    if (el.matches('input[data-action="select"]')) {
      toggleTemplate(el.dataset.tid, el.checked);
      return;
    }
    if (el.id === 'wsTplStatus') {
      S.tplStatus = el.value; S.limit = 24; loadAll(); return;
    }
    if (el.id === 'wsSortNew') {
      S.sortNew = el.checked; S.limit = 24; loadAll(); return;
    }
    if (el.id === 'wsTemplateFiles') { uploadTemplates(el); return; }
    if (el.id === 'wsBgFiles') { uploadBackgrounds(el); return; }
  }

  function onInput(e) {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if (el.id === 'wsMotionRange') {
      S.motion = Number(el.value);
      const label = $('#wsMotionLabel');
      if (label) label.textContent = Number(S.motion).toFixed(1) + '%';
      return;
    }
    if (el.id === 'wsSearchInput') {
      if (S.searchTimer) clearTimeout(S.searchTimer);
      S.searchTimer = setTimeout(() => {
        S.searchTimer = null;
        S.search = el.value.trim();
        S.limit = 24;
        loadAll();
      }, 280);
    }
  }

  function onKeydown(e) {
    if (e.key === 'Escape' && S.detail) { closeDetail(); return; }
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    if (el.classList.contains('ws-bg-card') && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      toggleBg(el.dataset.bid);
    }
  }

  function bindEvents() {
    root.addEventListener('click', onClick);
    root.addEventListener('change', onChange);
    root.addEventListener('input', onInput);
    root.addEventListener('keydown', onKeydown);
    if (!bindEvents._docBound) {
      bindEvents._docBound = true;
      window.addEventListener('pianforge-desktop-ready', () => {
        if (!S.hidden && root && $('#workshopRoot')) {
          loadStorage(true);
          renderExportJob();
          if (S.exportJob || restoreExportId()) pollExport();
        }
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && S.detail && $('#workshopRoot')) closeDetail();
      });
    }
  }

  // ------------------------------------------------------------ public API
  function mount(el) {
    if (!el) return;
    root = el;
    if (!$('#workshopRoot', root)) {
      buildShell();
      bindEvents();
      S.sig = {};
      S.detail = null;
    } else {
      syncTabUI();
    }
    S.hidden = false;
    loadAll();
    if (desktopReady()) {
      loadStorage(true);
      renderStorage();
      renderExportJob();
      if (S.exportJob || restoreExportId()) pollExport();
    }
  }

  function onShow() {
    S.hidden = false;
    if (root && $('#workshopRoot')) {
      schedulePoll();
      if (desktopReady()) { loadStorage(true); if (S.exportJob || restoreExportId()) pollExport(); }
    }
  }

  function onHide() {
    S.hidden = true;
    if (S.pollTimer) { clearTimeout(S.pollTimer); S.pollTimer = null; }
    if (S.searchTimer) { clearTimeout(S.searchTimer); S.searchTimer = null; }
    if (S.exportTimer) { clearTimeout(S.exportTimer); S.exportTimer = null; }
    closeDetail();
  }

  window.PFWorkshop = { mount, onShow, onHide, leave: onHide };
})();
