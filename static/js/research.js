/* 需求调研看板：状态摘要 → 分批计划 → 人物池与名单由来 → 采集留痕 → 截图 → 提及 */
let DATA = null;
let tier = 'all';

const els = {};

async function init() {
  const res = await fetch('/api/research');
  DATA = await res.json();
  cache();
  renderCounts();
  renderStats();
  renderStatusCards();
  renderVerification();
  renderExcluded();
  renderEvidence();
  renderShots();
  renderMentions();
  renderCandidates();
  renderPlanMeta();
  renderGroups();
  bindFilters();
  initPageNav();

  const note = document.getElementById('rsEvidenceNote');
  if (note) {
    note.textContent = `共 ${DATA.meta.sources} 条采集记录，其中 ${DATA.meta.shot_ok} 条抓取成功。`;
  }
}

function cache() {
  ['rsStats', 'rsStatusCards', 'rsVerify', 'rsExcluded',
    'rsEvidence', 'rsShots', 'rsMentions', 'rsCandidates', 'rsPlanMeta', 'rsGroups'].forEach((id) => {
    els[id] = document.getElementById(id);
  });
}

function initPageNav() {
  const nav = document.getElementById('rsPageNav');
  const container = document.getElementById('research');
  if (!nav || !container) return;

  const links = [...nav.querySelectorAll('a')];
  const targets = links
    .map((a) => document.getElementById(a.getAttribute('href').slice(1)))
    .filter(Boolean);
  if (!targets.length) return;

  const toggle = nav.querySelector('.rs-nav-toggle');
  const setOpen = (open) => {
    nav.classList.toggle('open', open);
    if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  };
  if (toggle) {
    toggle.addEventListener('click', (event) => {
      event.stopPropagation();
      setOpen(!nav.classList.contains('open'));
    });
  }
  document.addEventListener('click', (event) => {
    if (!nav.contains(event.target)) setOpen(false);
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') setOpen(false);
  });

  // 宽屏是右侧竖排固定章节导航，滚动落点只需让开固定 header；窄屏是右下角展开按钮。
  const isVertical = () => window.matchMedia('(min-width: 960px)').matches;

  const scrollOffset = () => (isVertical() ? 82 : 74);

  links.forEach((link) => {
    link.addEventListener('click', (event) => {
      const target = document.getElementById(link.getAttribute('href').slice(1));
      if (!target) return;
      event.preventDefault();
      const top = target.getBoundingClientRect().top
        - container.getBoundingClientRect().top
        + container.scrollTop
        - scrollOffset();
      container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
      links.forEach((item) => item.classList.toggle('active', item === link));
      setOpen(false);
    });
  });

  const sync = () => {
    const threshold = container.getBoundingClientRect().top + scrollOffset();
    let current = targets[0];
    targets.forEach((target) => {
      if (target.getBoundingClientRect().top <= threshold) current = target;
    });
    if (container.scrollTop + container.clientHeight >= container.scrollHeight - 2) {
      current = targets[targets.length - 1];
    }
    links.forEach((link) => {
      link.classList.toggle('active', link.getAttribute('href') === `#${current.id}`);
    });
  };

  container.addEventListener('scroll', sync, { passive: true });
  window.addEventListener('resize', sync);
  sync();
}

function renderCounts() {
  const m = DATA.meta;
  [['rsBatchCount', m.batches],
    ['rsPoolIntro', m.candidates],
    ['rsPoolSize', m.candidates],
    ['rsExcludedInline', m.excluded]].forEach(([id, value]) => {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  });
}

function renderStats() {
  const m = DATA.meta;
  const v = DATA.verification;
  const items = [
    ['人物库记录', `${m.records} 条`],
    ['上线核对通过', `${v.passed}/${v.total}`],
    ['候选表人数', `${m.candidates} 人`],
    ['排除政治人物', `${m.excluded} 位`],
    ['进入批次', `${m.grouped} 人 / ${m.batches} 批`],
  ];
  els.rsStats.innerHTML = items.map(([label, value]) => `
    <div class="rs-stat"><b>${value}</b><span>${label}</span></div>`).join('');
}

function renderStatusCards() {
  const groups = DATA.groups || [];
  const last = groups[groups.length - 1];
  const lastMembers = last
    ? last.members_detail.map((m) => m.name).join('、')
    : '';

  els.rsStatusCards.innerHTML = `
    <div class="rs-card rs-status-card">
      <h3>当前批次</h3>
      <p>共 <b>${groups.length}</b> 批，覆盖 <b>${DATA.meta.grouped}</b> 人，全部已上线。
        编号是优先级序号，不代表上线时间。最后一批是
        <b>${last ? esc(last.name) : '—'}</b>（${esc(lastMembers) || '—'}），全部能在人物库查到。</p>
    </div>`;
}

function renderVerification() {
  const v = DATA.verification;
  const verdict = v.failed
    ? `<span class="rs-badge warn">${v.failed} 条未通过</span>`
    : '<span class="rs-badge ok">全部通过</span>';

  let html = `
    <div class="rs-verify-head">
      <span>通过 <b>${v.passed}/${v.total}</b> 条 ${verdict}</span>
    </div>
    <ul class="rs-criteria">
      ${v.criteria.map((item) => `<li><b>${esc(item.label)}</b><span>${esc(item.detail)}</span></li>`).join('')}
    </ul>`;

  if (v.failures.length) {
    html += `<p class="rs-note"><span class="rs-verdict bad">未通过 ${v.failures.length} 条：</span>`
      + v.failures.map((item) => `${esc(item.name)}（${item.problems.map(esc).join('；')}）`).join('；')
      + '</p>';
  } else {
    html += `<p class="rs-note"><span class="rs-verdict ok">✓ ${v.passed} 条记录全部通过</span>：`
      + '页面能打开、转折故事 ≥2 条、对话能应答。</p>';
  }

  els.rsVerify.innerHTML = html;
}

function renderExcluded() {
  const rows = (DATA.candidates || []).filter((row) => row.status.startsWith('排除'));
  const head = '<thead><tr><th>人物</th><th>时代</th><th>地域</th><th>领域</th>'
    + '<th>政治身份</th><th>状态</th></tr></thead>';
  const body = rows.map((row) => `<tr>
      <td><b>${esc(row.name)}</b></td>
      <td>${esc(row.era)}</td>
      <td>${esc(row.region)}</td>
      <td>${esc(row.field)}</td>
      <td>${row.political ? '是' : '否'}</td>
      <td><span class="rs-badge warn">${esc(row.status)}</span></td>
    </tr>`).join('');
  els.rsExcluded.innerHTML = head + `<tbody>${body}</tbody>`;
}

function renderEvidence() {
  const rows = DATA.evidence || [];
  const head = '<thead><tr><th>编号</th><th>来源</th><th>主题</th><th>采集时间</th><th>字数</th><th>状态</th><th>原文 / 截图</th></tr></thead>';
  const body = rows.map((r) => `<tr>
      <td class="mono">${esc(r.id)}</td>
      <td>${esc(r.source)}</td>
      <td>${esc(r.topic)}</td>
      <td class="mono">${esc(r.time)}</td>
      <td class="num">${r.chars}</td>
      <td><span class="rs-badge ${r.status === '成功' ? 'ok' : 'warn'}">${esc(r.status)}</span></td>
      <td><a href="${esc(r.url)}" target="_blank" rel="noopener">原文 ↗</a>
          ${r.shot ? ` · <a href="${r.shot}" target="_blank" rel="noopener">截图 ↗</a>` : ''}</td>
    </tr>`).join('');
  els.rsEvidence.innerHTML = head + `<tbody>${body}</tbody>`;
}

function renderShots() {
  const shots = (DATA.evidence || []).filter((r) => r.shot);
  els.rsShots.innerHTML = shots.map((r) => `
    <a class="rs-shot" href="${r.shot}" target="_blank" rel="noopener">
      <img src="${r.shot}" alt="${esc(r.topic)} 截图" loading="lazy">
      <span>${esc(r.source)} · ${esc(r.id)}</span>
    </a>`).join('');
}

function renderMentions() {
  const rows = DATA.mentions || [];
  const max = Math.max(1, ...rows.map((r) => r.count));
  els.rsMentions.innerHTML = rows.map((r) => `
    <div class="rs-bar">
      <span class="rs-bar-name">${esc(r.name)}</span>
      <span class="rs-bar-track"><i style="width:${(r.count / max * 100).toFixed(1)}%"></i></span>
      <span class="rs-bar-val">${r.count} 次 / ${r.sources} 源</span>
    </div>`).join('');
}

function renderCandidates() {
  const rows = (DATA.candidates || []).filter((r) => {
    if (tier === 'all') return true;
    if (tier === 'excluded') return r.status.startsWith('排除');
    if (tier === 'offline') return r.status === '未上线';
    return r.status === '已上线';
  });
  const head = '<thead><tr><th>#</th><th>人物</th><th>维度</th><th>状态</th></tr></thead>';
  const body = rows.map((r, i) => `<tr>
      <td class="num">${i + 1}</td>
      <td><b>${esc(r.name)}</b></td>
      <td><span class="rs-tag">${esc(r.era)}</span><span class="rs-tag">${esc(r.region)}</span><span class="rs-tag">${esc(r.field)}</span><span class="rs-tag">${esc(r.gender)}</span></td>
      <td><span class="rs-badge ${r.status === '已上线' ? 'ok' : 'warn'}">${esc(r.status)}</span></td>
    </tr>`).join('');
  els.rsCandidates.innerHTML = head + `<tbody>${body}</tbody>`;
}

function renderPlanMeta() {
  const p = DATA.plan || {};
  const groups = DATA.groups || [];
  const lastSize = groups.length ? groups[groups.length - 1].members_detail.length : 0;
  els.rsPlanMeta.innerHTML = `数据来源：${esc(p.source)} ＋ 站点人物库（上线核对）`
    + `｜候选表 ${p.candidate_total} 人，排除 ${p.excluded_total} 位政治人物，纳入 ${p.grouped} 人`
    + `，分 ${groups.length} 批（末批 ${lastSize} 人）。`;
}

function renderGroups() {
  const groups = DATA.groups || [];
  const head = '<thead><tr><th>批次</th><th>状态</th><th>人数</th>'
    + '<th>这批的共性</th><th>成员</th><th>完成条件核对</th></tr></thead>';
  const body = groups.map((g) => {
    const members = g.members_detail
      .map((m) => `<b>${esc(m.name)}</b>`)
      .join('　');
    const failed = g.checks.filter((c) => !c.ok);
    const verdict = failed.length
      ? `<span class="rs-verdict bad">× ${failed.map((c) => esc(c.label)).join('、')}</span>`
      : '<span class="rs-verdict ok">✓ 达成</span>';
    const detail = g.checks.map((c) => `${c.label}：${c.value}`).join('；');
    const traits = (g.traits || [])
      .filter((t) => t.values.length)
      .map((t) => {
        const values = t.values.slice(0, 2).map((v) => `${esc(v.value)} ×${v.count}`).join('、');
        return `<span class="rs-tag">${esc(t.label)}：${values}</span>`;
      })
      .join(' ') || '<span class="rs-verdict none">—</span>';
    return `<tr>
      <td class="mono">${esc(g.name)}</td>
      <td><span class="rs-badge ${g.status === '已上线' ? 'ok' : 'warn'}">${esc(g.status)}</span></td>
      <td class="num">${g.members_detail.length}</td>
      <td class="rs-batch-traits">${traits}</td>
      <td class="rs-batch-members">${members}</td>
      <td title="${esc(detail)}">${verdict}</td>
    </tr>`;
  }).join('');
  els.rsGroups.innerHTML = head + `<tbody>${body}</tbody>`;
}

function bindFilters() {
  document.querySelectorAll('#rsFilters button').forEach((btn) => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('#rsFilters button').forEach((b) => b.classList.toggle('active', b === btn));
      tier = btn.dataset.tier;
      renderCandidates();
    });
  });
}

function esc(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

init();
