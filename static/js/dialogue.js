/* 心声对话模块：名单 → 对话 */
const $ = (s) => document.querySelector(s);

let PEOPLE = [];
let FILTER = 'all';      // all / film / dialect（方言只认后端映射下发的 dialect）
let Q = '';
let CUR = null;
let CARD = null;
let HISTORY = [];
let LOG = [];          // 当前人物在内存里的记录，和 sessionStorage 同步
let SENDING = false;

/* 朗读状态：偏好记在本地；默认开启，用户手动关过（本地存过 '0'）就尊重他的选择。
 * 旧的 '1'/'0' 记录继续生效，不会因为改默认值把已关掉的人又打开。 */
let AUTO_SPEAK = true;
try {
  const savedAuto = localStorage.getItem('talkSpeechAuto');
  if (savedAuto === '0') AUTO_SPEAK = false;
  else if (savedAuto === '1') AUTO_SPEAK = true;
} catch (e) { /* 隐私模式：按默认开启 */ }
let VOICE_CLOUD = null;   // null=没试过；false=云端不可用
let VOICE_FAILS = 0;      // 连续失败次数，避免一次网络抖动就永久降级
let VOICE_AUDIO = null;
let VOICE_URL = null;     // 当前音频的 blob 地址，停播时释放
let VOICE_BTN = null;
let VOICE_ABORT = null;   // 正在进行的合成请求
let VOICE_TOKEN = 0;      // 每次停止/切换自增，用来丢弃过期响应
let VOICE_PENDING = false; // 是否正在合成
let VOICE_PENDING_BTN = null;
let VOICE_TIMERS = [];    // 朗读加载提示的定时器（0.5s 点点、2s 小字、8s 降级）
let VOICE_SEQ = 0;        // 每次停止自增，给浏览器朗读的回调兜底判断

const esc = (s) => String(s == null ? '' : s)
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/* 人物头像：地址由后端按 data/avatars.py 的对照表给出（p.avatar）。
 * 没有头像的人保持原来的「姓氏 + 人物色块」占位，不会出现空白或破图。 */
function avatarInner(p) {
  if (p && p.avatar) return `<img src="${esc(p.avatar)}" alt="">`;
  return esc(((p && p.name) || '?')[0]);
}

function paintPersonAvatar(el, p) {
  if (!el) return;
  if (p && p.avatar) {
    el.style.background = '';
    el.innerHTML = avatarInner(p);
  } else {
    el.style.background = (p && p.color) || 'var(--accent)';
    el.textContent = ((p && p.name) || '?')[0];
  }
}

/* ---------- 对话记录：按人物 id 各存一份，落在 localStorage ----------
 * 刷新、关掉页面再进来都还在；每个 id 一个键，切换人物互不串台。
 * 只留最近 60 条（约 30 轮），单条超过 2000 字就截断，
 * 避免记录越攒越大、页面越用越慢；存满时再退一步只留后 30 条。
 * 面板标题栏的「清空」只清当前这个人，人物包与影像都不受影响。 */
const LOG_PREFIX = 'xinji:dialogue:log:';
const LOG_MAX = 60;        // 每人最多留 60 条（约 30 轮），再多丢最早的
const LOG_TEXT_MAX = 2000; // 单条正文最多存 2000 字，超出截断

function logKey(id) { return LOG_PREFIX + id; }

function loadLog(id) {
  if (!id) return [];
  let raw = null;
  try { raw = localStorage.getItem(logKey(id)); } catch (e) { raw = null; }
  if (raw == null) {
    // 旧版本存在 sessionStorage：第一次读到时搬过来，之后统一走 localStorage
    try { raw = sessionStorage.getItem(logKey(id)); } catch (e) { raw = null; }
    if (raw != null) {
      try {
        localStorage.setItem(logKey(id), raw);
        sessionStorage.removeItem(logKey(id));
      } catch (e) { /* 隐私模式：这次先用着 */ }
    }
  }
  try {
    const list = JSON.parse(raw || '[]');
    return Array.isArray(list) ? list : [];
  } catch (e) {
    return [];   // 存坏了就当没有，别影响对话
  }
}

function saveLog(id, list) {
  if (!id) return;
  const cut = list.slice(-LOG_MAX).map((m) => (
    m && typeof m.text === 'string' && m.text.length > LOG_TEXT_MAX
      ? Object.assign({}, m, { text: m.text.slice(0, LOG_TEXT_MAX) + '…' })
      : m
  ));
  try {
    localStorage.setItem(logKey(id), JSON.stringify(cut));
  } catch (e) {
    // 配额满了也别拖垮页面：丢掉一半再试一次，还不行就这次不存
    try {
      localStorage.setItem(logKey(id), JSON.stringify(cut.slice(-Math.floor(LOG_MAX / 2))));
    } catch (e2) { /* 隐私模式 / 配额：放弃保存 */ }
  }
}

function pushLog(id, item) {
  if (!id) return null;
  const list = loadLog(id);
  list.push(item);
  const kept = list.slice(-LOG_MAX);
  saveLog(id, kept);
  if (CARD && CARD.id === id) LOG = kept;
  return item;
}

/* 原地改写某条回复后，把内存里的记录与 localStorage 对齐 */
function persistLog() {
  if (CARD) saveLog(CARD.id, LOG);
}

function rebuildHistory() {
  HISTORY = LOG.slice(-12).map((m) => ({
    role: m.role === 'me' ? 'user' : 'assistant',
    content: m.text,
  }));
}

function clearLog(id) {
  if (!id) return;
  try { localStorage.removeItem(logKey(id)); } catch (e) { /* 忽略 */ }
  try { sessionStorage.removeItem(logKey(id)); } catch (e) { /* 旧键也清掉 */ }
}

/* ---------- 人物专属影像（14 人） ----------
 * 只在有影像的人物对话里挂载；切到别人或退出聊天都会整个移除。
 * 伪满屏：主画面约占聊天区八成宽、垂直居中，两侧用同一段视频的模糊帧补齐，
 * 让人看成一块完整画面，而不是"视频 + 边框"。 */
const FILM_TPLS = {
  sushi: '#tcFilmTpl',
  'du-fu': '#tcFilmTplDuFu',
  'hua-tuo': '#tcFilmTplHuaTuo',
  curie: '#tcFilmTplCurie',
  kangxi: '#tcFilmTplKangxi',
  'napoleon-bonaparte': '#tcFilmTplNapoleon',
  libai: '#tcFilmTplLibai',
  'lin-huiyin': '#tcFilmTplLinHuiyin',
  'isaac-newton': '#tcFilmTplNewton',
  michelangelo: '#tcFilmTplMichelangelo',
  'lao-she': '#tcFilmTplLaoShe',
  'hua-mulan': '#tcFilmTplHuaMulan',
  elonmusk: '#tcFilmTplMusk',
  luxun: '#tcFilmTplLuxun',
  beethoven: '#tcFilmTplBeethoven',
  'cai-wenji': '#tcFilmTplCaiWenji',
  'cao-cao': '#tcFilmTplCaoCao',
  davinci: '#tcFilmTplDavinci',
  voltaire: '#tcFilmTplVoltaire',
  columbus: '#tcFilmTplColumbus',
  'lin-zexu': '#tcFilmTplLinZexu',
  'li-qingzhao': '#tcFilmTplLiQingzhao',
  'abraham-lincoln': '#tcFilmTplLincoln',
  plato: '#tcFilmTplPlato',
  'peter-the-great': '#tcFilmTplPeter',
  'ding-ling': '#tcFilmTplDingLing',
  'richard-feynman': '#tcFilmTplFeynman',
  'ernest-hemingway': '#tcFilmTplHemingway',
  'yuan-longping': '#tcFilmTplYuanLongping',
  zhangqian: '#tcFilmTplZhangQian',
  zhenghe: '#tcFilmTplZhengHe',
  'zhu-shuzhen': '#tcFilmTplZhuShuzhen',
  'zhu-yuanzhang': '#tcFilmTplZhuYuanzhang',
  'qin-shi-huang': '#tcFilmTplQinShiHuang',
  'qiu-jin': '#tcFilmTplQiuJin',
  'qu-yuan': '#tcFilmTplQuYuan',
  'shangguan-wan-er': '#tcFilmTplShangguan',
  'sima-qian': '#tcFilmTplSimaQian',
  'wang-wei': '#tcFilmTplWangWei',
  'wang-zhaojun': '#tcFilmTplWangZhaojun',
  'wu-zetian': '#tcFilmTplWuZetian',
  'eileen-chang': '#tcFilmTplEileenChang',
  'yue-fei': '#tcFilmTplYueFei',
  'zhuge-liang': '#tcFilmTplZhugeLiang',
  xuanzang: '#tcFilmTplXuanzang',
  'bing-xin': '#tcFilmTplBingXin',
  'cai-lun': '#tcFilmTplCaiLun',
  'charles-darwin': '#tcFilmTplDarwin',
  'vincent-van-gogh': '#tcFilmTplVanGogh',
  'galileo-galilei': '#tcFilmTplGalileo',
  'mahatma-gandhi': '#tcFilmTplGandhi',
  helenkeller: '#tcFilmTplHelenKeller',
  'li-shizhen': '#tcFilmTplLiShizhen',
  'li-shimin': '#tcFilmTplLiShimin',
  'liang-qichao': '#tcFilmTplLiangQichao',
  mandela: '#tcFilmTplMandela',
  'winston-churchill': '#tcFilmTplChurchill',
  'william-shakespeare': '#tcFilmTplShakespeare',
  socrates: '#tcFilmTplSocrates',
  'alan-turing': '#tcFilmTplTuring',
  'leo-tolstoy': '#tcFilmTplTolstoy',
  wangyangming: '#tcFilmTplWangYangming',
  'queen-victoria': '#tcFilmTplVictoria',
  'wen-tianxiang': '#tcFilmTplWenTianxiang',
  'xin-qiji': '#tcFilmTplXinQiji',
  'bai-juyi': '#tcFilmTplBaiJuyi',
  'ban-chao': '#tcFilmTplBanChao',
  'ban-gu': '#tcFilmTplBanGu',
  'ban-zhao': '#tcFilmTplBanZhao',
  'bi-sheng': '#tcFilmTplBiSheng',
  'emperor-wu-of-han': '#tcFilmTplHanWudi',
  'hua-luogeng': '#tcFilmTplHuaLuogeng',
  'stephen-hawking': '#tcFilmTplHawking',
  'li-siguang': '#tcFilmTplLiSiguang',
  'lin-qiaozhi': '#tcFilmTplLinQiaozhi',
  'liu-bang': '#tcFilmTplLiuBang',
  'liu-xiu': '#tcFilmTplLiuXiu',
  'liu-zongyuan': '#tcFilmTplLiuZongyuan',
  'franklin-d-roosevelt': '#tcFilmTplRoosevelt',
  magellan: '#tcFilmTplMagellan',
  'mei-lanfang': '#tcFilmTplMeiLanfang',
  'nan-rendong': '#tcFilmTplNanRendong',
  'ouyang-xiu': '#tcFilmTplOuyangXiu',
  jobs: '#tcFilmTplJobs',
  'shen-kuo': '#tcFilmTplShenKuo',
  'joan-of-arc': '#tcFilmTplJoanOfArc',
  stevejobs: '#tcFilmTplSteveJobs',
  'song-yingxing': '#tcFilmTplSongYingxing',
  'su-wu': '#tcFilmTplSuWu',
  'sun-simiao': '#tcFilmTplSunSimiao',
  'tang-yin': '#tcFilmTplTangYin',
  'mother-teresa': '#tcFilmTplMotherTeresa',
  'wang-anshi': '#tcFilmTplWangAnshi',
  'wang-xizhi': '#tcFilmTplWangXizhi',
  'wu-daozi': '#tcFilmTplWuDaozi',
  hippocrates: '#tcFilmTplHippocrates',
  'coco-chanel': '#tcFilmTplChanel',
  'xie-daoyun': '#tcFilmTplXieDaoyun',
  'xu-guangqi': '#tcFilmTplXuGuangqi',
  xuxiake: '#tcFilmTplXuXiake',
  'alexander-the-great': '#tcFilmTplAlexander',
  'yang-jiang': '#tcFilmTplYangJiang',
  'catherine-the-great': '#tcFilmTplCatherineII',
  battuta: '#tcFilmTplBattuta',
  'elizabeth-i': '#tcFilmTplElizabethI',
  'victor-hugo': '#tcFilmTplVictorHugo',
  'zhang-heng': '#tcFilmTplZhangHeng',
  'zhang-zhongjing': '#tcFilmTplZhangZhongjing',
  'zhuo-wenjun': '#tcFilmTplZhuoWenjun',
  'zu-chongzhi': '#tcFilmTplZuChongzhi',
};
let FILM_PID = null;      // 当前挂载影像的人物 id（面板版式按人分开记）
let FILM_EL = null;
let FILM_IO = null;

function filmVideos() {
  return FILM_EL ? Array.from(FILM_EL.querySelectorAll('video')) : [];
}

function playFilm() {
  filmVideos().forEach((v) => {
    v.muted = true;                                // 只做静音自动播放，避免被浏览器拦下
    const p = v.play();
    if (p && p.catch) p.catch(() => {});           // 被策略挡住就停在静帧，不报错
  });
}

function pauseFilm() {
  filmVideos().forEach((v) => v.pause());
}

function unmountFilm() {
  if (FILM_IO) { FILM_IO.disconnect(); FILM_IO = null; }
  if (PANEL_RO) { PANEL_RO.disconnect(); PANEL_RO = null; }
  const host = $('#talkChat');
  const page = $('#dialogue-page');
  if (host) host.classList.remove('film-mode', 'film-fixed');
  if (page) page.classList.remove('film-page');
  PANEL_DRAG = null;
  document.body.classList.remove('panel-dragging');
  clearPanelBox();                                  // 别人的页面用默认全高版式
  if (!FILM_EL) return;
  // 断源，释放解码（主画面 + 补边层两个 video）
  filmVideos().forEach((v) => { v.pause(); v.removeAttribute('src'); v.load(); });
  FILM_EL.remove();
  FILM_EL = null;
  FILM_PID = null;
}

function mountFilm(id) {
  if (FILM_EL) return;
  const tpl = $(FILM_TPLS[id]);
  const host = $('#talkChat');
  if (!tpl || !host) return;
  FILM_PID = id;
  FILM_EL = tpl.content.firstElementChild.cloneNode(true);
  host.insertBefore(FILM_EL, host.firstChild);   // 铺在聊天浮层下面
  host.classList.add('film-mode');
  const page = $('#dialogue-page');
  if (page) page.classList.add('film-page');     // 收起名单时视频不跟着变宽
  PANEL_SAVED = loadPanelBox();   // 进来就按本机记的版式还原
  syncPanelLayout();
  if ('ResizeObserver' in window) {   // 收/展开名单、改窗口大小都重新夹一遍
    PANEL_RO = new ResizeObserver(() => { if (!PANEL_DRAG) syncPanelLayout(); });
    PANEL_RO.observe(host);
  }
  if ('IntersectionObserver' in window) {
    FILM_IO = new IntersectionObserver((entries) => {
      const seen = entries.some((e) => e.isIntersecting);
      if (seen && !document.hidden) playFilm();
      else pauseFilm();               // 滚出视口就停，回来再续
    }, { threshold: 0.25 });
    FILM_IO.observe(FILM_EL);
  }
  playFilm();
}

function syncFilm(id) {
  if (!FILM_TPLS[id]) { unmountFilm(); return; }
  if (FILM_EL && FILM_PID !== id) unmountFilm();
  mountFilm(id);
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) pauseFilm();
  else if (FILM_EL) playFilm();
});

/* ---------- 人物影像浮层面板：拖动 / 四边缩放 / 复位（位置大小记在本机） ----------
 * 只挂在 film-mode（影像沉浸版）里；其他人的普通对话页完全不受影响。
 * 拖动完全自由：松手停在放下的位置，不吸附、不回弹；唯一的约束是不出可视区。
 * 不挡脸靠默认位置（贴着底部）和面板半透明兜底，不限制拖动。
 * 版式跨人物共享：切换人物、刷新页面都还原到同一份记录，不按人分开。 */
const PANEL_KEY = 'xinji:dialogue:panel:view';
// 旧版本按人物存过版式；第一次读不到共享记录时，沿用苏轼/杜甫那份，不让人白丢位置
const PANEL_LEGACY_KEYS = [
  'xinji:dialogue:panel:sushi:view',
  'xinji:dialogue:panel:du-fu:view',
];
const PANEL_MIN = { w: 260, h: 150 };
const PANEL_GAP = 8;      // 与可视区边缘至少留的空
let PANEL_BOX = null;     // 当前版式（视口坐标 px，fixed 定位）
let PANEL_SAVED = null;   // 本机记下的版式
let PANEL_DRAG = null;
let PANEL_RO = null;
let CHAT_FS = false;      // 聊天记录铺满态：只改临时版式，不动存档坐标

function panelEl() { return document.querySelector('#talkChat .tc-panel'); }
function panelHost() { return $('#talkChat'); }

/* 窄屏/矮窗判断按聊天区自身尺寸（不是窗口宽度）：浮层本来就快占满，
 * 再拖只会一路顶到边，索性锁回默认版式并收起把手。 */
function panelLocked() {
  const host = panelHost();
  if (!host) return true;
  return host.clientWidth < 520 || host.clientHeight < 420;
}

/* 可拖范围是整个窗口（可以压到左侧名单上面），只让出页头那 60px */
function panelBounds() {
  const page = $('#dialogue-page');
  const top = (page ? page.getBoundingClientRect().top : 0) + PANEL_GAP;
  return {
    left: PANEL_GAP,
    right: window.innerWidth - PANEL_GAP,
    top: top,
    bottom: window.innerHeight - PANEL_GAP,
  };
}

function readPanelBox() {
  const el = panelEl();
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, width: r.width, height: r.height };
}

/* 兜底：出界、小于最小尺寸，一律拉回来 */
function fitPanelBox(b) {
  if (!panelEl()) return b;
  const a = panelBounds();
  const maxW = Math.max(0, a.right - a.left);
  const maxH = Math.max(0, a.bottom - a.top);
  b.width = Math.min(Math.max(b.width, Math.min(PANEL_MIN.w, maxW)), maxW);
  b.height = Math.min(Math.max(b.height, Math.min(PANEL_MIN.h, maxH)), maxH);
  b.left = Math.min(Math.max(b.left, a.left), a.right - b.width);
  b.top = Math.min(Math.max(b.top, a.top), a.bottom - b.height);
  return b;
}

/* 移动：整块平移，越界就贴住可视区边界 */
function movePanelBox(base, dx, dy) {
  const a = panelBounds();
  return {
    left: Math.max(a.left, Math.min(base.left + dx, a.right - base.width)),
    top: Math.max(a.top, Math.min(base.top + dy, a.bottom - base.height)),
    width: base.width,
    height: base.height,
  };
}

/* 缩放：按抓的是哪条边/哪个角改对应的边，另一边钉住不动 */
function resizePanelBox(base, dir, dx, dy) {
  const a = panelBounds();
  const hz = dir.indexOf('w') >= 0;   // 拉左边
  const he = dir.indexOf('e') >= 0;   // 拉右边
  const vn = dir.indexOf('n') >= 0;   // 拉上边
  const vs = dir.indexOf('s') >= 0;   // 拉下边
  let L = base.left;
  let T = base.top;
  let R = base.left + base.width;
  let B = base.top + base.height;
  if (hz) L += dx;
  if (he) R += dx;
  if (vn) T += dy;
  if (vs) B += dy;

  // 边先不出可视区
  L = Math.max(a.left, L);
  R = Math.min(a.right, R);
  T = Math.max(a.top, T);
  B = Math.min(a.bottom, B);

  // 再保最小尺寸：往哪边拉就顶住另一边
  const minW = Math.min(PANEL_MIN.w, a.right - a.left);
  const minH = Math.min(PANEL_MIN.h, a.bottom - a.top);
  if (R - L < minW) { if (hz) L = R - minW; else R = L + minW; }
  if (B - T < minH) { if (vn) T = B - minH; else B = T + minH; }

  return { left: L, top: T, width: R - L, height: B - T };
}

function paintPanelBox(b) {
  const el = panelEl();
  if (!el || !b) return;
  PANEL_BOX = fitPanelBox({ left: b.left, top: b.top, width: b.width, height: b.height });
  el.classList.add('free');
  el.style.left = PANEL_BOX.left + 'px';
  el.style.top = PANEL_BOX.top + 'px';
  el.style.width = PANEL_BOX.width + 'px';
  el.style.height = PANEL_BOX.height + 'px';
  // 缩得很小时再省一行副标题和留白，让消息区还能露一行
  el.classList.toggle('compact', PANEL_BOX.height < 240 || PANEL_BOX.width < 340);
}

function clearPanelBox() {
  const el = panelEl();
  PANEL_BOX = null;
  if (!el) return;
  el.classList.remove('free', 'compact');
  ['left', 'top', 'width', 'height', 'right', 'bottom'].forEach((k) => { el.style[k] = ''; });
}

function loadPanelBox() {
  for (const key of [PANEL_KEY, ...PANEL_LEGACY_KEYS]) {
    try {
      const b = JSON.parse(localStorage.getItem(key) || 'null');
      if (b && ['left', 'top', 'width', 'height'].every((k) => typeof b[k] === 'number')) return b;
    } catch (e) { /* 隐私模式：当没存过 */ }
  }
  return null;
}

function savePanelBox() {
  if (!PANEL_BOX) return;
  PANEL_SAVED = Object.assign({}, PANEL_BOX);
  try { localStorage.setItem(PANEL_KEY, JSON.stringify(PANEL_SAVED)); } catch (e) { /* 隐私模式 */ }
}

function resetPanel() {
  if (CHAT_FS) setChatFullscreen(false);
  clearPanelBox();
  PANEL_SAVED = null;
  try {
    localStorage.removeItem(PANEL_KEY);
    PANEL_LEGACY_KEYS.forEach((k) => localStorage.removeItem(k));
  } catch (e) { /* 隐私模式 */ }
}

/* 聊天记录铺满：把面板临时撑到近全屏，只改显示，不动存档版式。
 * 退出时把拖动/缩放记下的坐标贴回去，所以原来的尺寸和位置不会被写坏。 */
function setChatFullscreen(on) {
  const host = panelHost();
  const el = panelEl();
  if (!host || !el) { CHAT_FS = false; return; }
  CHAT_FS = !!on;
  host.classList.toggle('chat-fs', CHAT_FS);
  if (CHAT_FS) {
    el.classList.remove('compact');          // 铺满后不再按小面板省行
  } else if (host.classList.contains('film-mode')) {
    syncPanelLayout();                       // 回到铺满前的尺寸与位置（有影像才有拖拽记录）
  }
  const btn = $('#tcFs');
  if (btn) {
    btn.classList.toggle('on', CHAT_FS);
    btn.setAttribute('aria-pressed', CHAT_FS ? 'true' : 'false');
    btn.title = CHAT_FS ? '退出铺满（Esc）' : '把对话铺满（影像继续播放）';
    const ic = btn.querySelector('.bi');
    if (ic) ic.textContent = CHAT_FS ? '⤡' : '⤢';
  }
}

/* 挂载/卸下、窗口变化都走这里：锁定就回默认版式，解锁再把记下的版式贴回去 */
function syncPanelLayout() {
  const host = panelHost();
  if (!host) return;
  if (CHAT_FS) return;              // 铺满时用临时版式，别覆盖
  const locked = panelLocked();
  host.classList.toggle('film-fixed', locked);
  if (locked) { clearPanelBox(); return; }
  const src = PANEL_BOX || PANEL_SAVED;
  if (src) paintPanelBox(src);
}

function bindPanelDrag(el) {
  if (!el) return;
  el.addEventListener('pointerdown', (e) => {
    const grip = e.target.closest('.tc-grip');
    const head = e.target.closest('.tc-head');
    if (!grip && !head) return;                        // 输入框、正文照常操作
    if (head && e.target.closest('button')) return;    // 标题栏按钮不被拖动抢走
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const host = panelHost();
    if (!host || host.classList.contains('film-fixed')) return;
    if (CHAT_FS) return;                              // 铺满时不允许拖动/缩放
    if (!PANEL_BOX) {
      const base = readPanelBox();   // 先把默认版式量成 px，再在此基础上拖
      if (!base) return;
      paintPanelBox(base);
    }
    PANEL_DRAG = {
      kind: grip ? 'size' : 'move',
      dir: grip ? (grip.dataset.dir || 'se') : '',
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      box: Object.assign({}, PANEL_BOX),
    };
    document.body.classList.add('panel-dragging');
    try { el.setPointerCapture(e.pointerId); } catch (err) { /* 忽略 */ }
    if (grip) e.preventDefault();   // 抓手上不触发其它默认行为；标题栏保留双击复位
  });

  el.addEventListener('pointermove', (e) => {
    if (!PANEL_DRAG || PANEL_DRAG.id !== e.pointerId) return;
    const d = PANEL_DRAG;
    const dx = e.clientX - d.x;
    const dy = e.clientY - d.y;
    const next = d.kind === 'move'
      ? movePanelBox(d.box, dx, dy)
      : resizePanelBox(d.box, d.dir, dx, dy);
    paintPanelBox(next);
  });

  const end = (e) => {
    if (!PANEL_DRAG || (e && PANEL_DRAG.id !== e.pointerId)) return;
    PANEL_DRAG = null;
    document.body.classList.remove('panel-dragging');
    if (PANEL_BOX) {
      paintPanelBox(PANEL_BOX);   // 松手就停在放下的位置，只保证不出界
      savePanelBox();
    }
  };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);

  const head = el.querySelector('.tc-head');
  if (head) {
    head.addEventListener('dblclick', (e) => {
      if (e.target.closest('button')) return;
      const host = panelHost();
      if (!host || host.classList.contains('film-fixed')) return;
      resetPanel();
    });
  }
}

window.addEventListener('resize', () => {
  if (FILM_EL) syncPanelLayout();
});


async function boot() {
  const res = await fetch('/api/dialogue/people');
  const data = await res.json();
  PEOPLE = data.people || [];
  $('#talkCount').textContent = `${data.ready} / ${data.total}`;
  paintList();

  const params = new URLSearchParams(location.search);
  const pre = params.get('char');
  if (pre) {
    const p = PEOPLE.find((x) => x.id === pre);
    if (p) select(p.id);
  }
  paintCfg();
}

/* ---------- 模型设置：只认访客自己填的 Key（存本机浏览器） ---------- */
const VKEY_STORE = 'xinji:llm:visitor-key';

function visitorKey() {
  try { return (localStorage.getItem(VKEY_STORE) || '').trim(); } catch (e) { return ''; }
}

function maskKey(k) {
  if (!k) return '';
  return k.length <= 10 ? '****' : `${k.slice(0, 3)}****${k.slice(-4)}`;
}

function paintCfg() {
  const my = visitorKey();
  ['#talkCfg', '#talkCfgFab'].forEach((sel) => {
    const btn = $(sel);
    if (!btn) return;
    const side = sel === '#talkCfg';
    btn.textContent = my ? (side ? '我的 Key' : maskKey(my)) : '模型设置';
    btn.classList.toggle('on', !!my);
    btn.title = my ? `正在用你自己的 Key：${maskKey(my)}（只存这台浏览器）`
      : '还没填 API Key，点这里填';
  });
  const st = $('#cfgState');
  if (st) {
    st.textContent = my ? `我的 Key ${maskKey(my)}（只存这台浏览器）` : '还没填，先去填一个 Key';
  }
}

function openCfg() {
  const v = $('#cfgVKey');
  if (v) v.value = '';
  const msg = $('#cfgVMsg');
  if (msg) msg.textContent = '';
  paintCfg();
  $('#talkCfgModal').hidden = false;
  if (v) v.focus();
}

function saveVisitorKey() {
  const input = $('#cfgVKey');
  const msg = $('#cfgVMsg');
  const key = (input ? input.value : '').trim();
  if (!key) { msg.textContent = '先粘贴一个 Key。'; return; }
  if (!/^[A-Za-z0-9._\-]{8,200}$/.test(key)) {
    msg.textContent = 'Key 格式不对：只允许字母、数字、. _ -，长度 8-200。';
    return;
  }
  try {
    localStorage.setItem(VKEY_STORE, key);
  } catch (e) {
    msg.textContent = '这个浏览器不允许本地存储，换个浏览器或关掉无痕模式。';
    return;
  }
  input.value = '';
  paintCfg();
  msg.textContent = `已保存到这台浏览器：${maskKey(key)}。刷新或换页面都还在。`;
}

function clearVisitorKey() {
  try { localStorage.removeItem(VKEY_STORE); } catch (e) { /* 忽略 */ }
  paintCfg();
  const msg = $('#cfgVMsg');
  if (msg) msg.textContent = '已清除。现在要重新填 Key 才能对话。';
}

function paintList() {
  const wrap = $('#talkPeople');
  wrap.innerHTML = '';
  const q = Q.trim();
  const list = PEOPLE.filter((p) => {
    if (FILTER === 'film') {
      if (!FILM_TPLS[p.id]) return false;       // 只看有专属影像的人
    } else if (FILTER === 'dialect') {
      if (!p.dialect) return false;             // 只认映射里的方言标记，前端不另存名单
    }
    if (!q) return true;
    return (p.name + p.role + (p.field || '') + (p.summary || '')).indexOf(q) >= 0;
  });
  list.forEach((p) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'pitem' + (CUR && CUR.id === p.id ? ' on' : '');
    b.innerHTML = `<span class="pa"${p.avatar ? '' : ` style="background:${p.color}"`}>${avatarInner(p)}</span>
      <span class="pn"><b>${esc(p.name)}</b><i>${esc(p.role)}</i></span>
      <span class="ps ready"></span>`;
    b.onclick = () => select(p.id);
    wrap.appendChild(b);
  });
  if (!list.length) {
    wrap.innerHTML = '<div class="character-empty">没有匹配的人。<button type="button" class="empty-act" id="talkClearFilter">显示全部</button></div>';
    const clear = document.getElementById('talkClearFilter');
    if (clear) clear.addEventListener('click', () => {
      Q = '';
      FILTER = 'all';
      const input = $('#talkSearch');
      if (input) input.value = '';
      document.querySelectorAll('#talkFilter button').forEach((b) => {
        b.classList.toggle('on', b.dataset.filter === 'all');
      });
      paintList();
    });
  }
}

function hideAll() {
  stopTyping();
  stopSpeak();      // 离开/切换人物时，把在途合成和正在播的音频一起停掉
  unmountFilm();
  ['#talkEmpty', '#talkChat'].forEach((s) => { $(s).hidden = true; });
}

function select(id) {
  const p = PEOPLE.find((x) => x.id === id);
  if (!p || !p.ready) return;   // 名单里只有已经做好包的人
  CUR = p;
  HISTORY = [];
  paintList();
  openChat(id);
  // 手机上名单是覆盖式抽屉：选完人就收起，让对话直接露出来
  if (window.matchMedia('(max-width: 900px)').matches) setSide(true);
}

/* ---------- 开场问题：从这张卡的真实往事里挑三段人生转折 ----------
 * 只用人物包已有的年份与标题，按人物各自生成，不编造；
 * 点击只把问题填进输入框（不自动发送）。 */
const QUIET_TITLE = /出生|生于|诞生|病逝|去世|早亡|母卒|父卒|葬|牺牲|殉|之死|临终/;

function openQuestions(card) {
  const list = (card.anecdotes || []).filter((a) => a && a.title);
  if (!list.length) return [];
  const yearOf = (a) => parseInt(String(a.year || '').replace(/[^\d]/g, ''), 10) || 0;
  const dated = list.filter((a) => yearOf(a) > 0);
  const minYear = dated.length ? Math.min(...dated.map(yearOf)) : 0;
  // 出生、病逝、下葬这类只说明时间，不适合拿来问"你当时怎么想"
  const adult = list.filter((a) => !QUIET_TITLE.test(a.title));
  // 早年童年的事也跳过：至少距最早年份 15 年，才算他自己拿得了主意的事
  const grown = minYear
    ? adult.filter((a) => { const y = yearOf(a); return !y || y - minYear >= 15; })
    : adult;
  const base = grown.length >= 3 ? grown : (adult.length ? adult : list.filter((a) => !QUIET_TITLE.test(a.title)));
  const pool = base.slice().sort((a, b) => (yearOf(a) || 9999) - (yearOf(b) || 9999));
  // 早年 / 中年 / 晚年各取一段，比随机取更像"按这个人的一生"来问
  const picks = pool.length <= 3
    ? pool
    : [pool[0], pool[Math.floor((pool.length - 1) / 2)], pool[pool.length - 1]];
  const forms = [
    (a) => `${a.year ? a.year + ' 年' : '那一年'}「${a.title}」的时候，你心里在想什么？`,
    (a) => `「${a.title}」之后，有没有哪个决定让你到现在还放不下？`,
    (a) => `要是回到「${a.title}」之前，你会对自己说什么？`,
  ];
  const seen = new Set();
  return picks.filter((a) => {
    if (seen.has(a.title)) return false;
    seen.add(a.title);
    return true;
  }).slice(0, 3).map((a, i) => forms[i % forms.length](a));
}

function addQuestions(card) {
  const qs = openQuestions(card);
  if (!qs.length) return;
  const box = document.createElement('div');
  box.className = 'tq';
  const tip = document.createElement('div');
  tip.className = 'tq-tip';
  tip.textContent = '不知从哪说起？可以点一个问：';
  box.appendChild(tip);
  qs.forEach((q) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'tq-btn';
    b.textContent = q;
    b.onclick = () => {
      const input = $('#tcInput');
      if (!input || input.disabled) return;
      input.value = q;
      input.focus();
      try { input.setSelectionRange(q.length, q.length); } catch (e) { /* 忽略 */ }
    };
    box.appendChild(b);
  });
  $('#tcStream').appendChild(box);
  scrollStream();
}

/* ---------- 收尾引导：聊过几轮后，递一句去地图/看其他人生节点的建议 ----------
 * 只推荐这张卡里真实存在的往事，链接到人生地图并预选当前人物；失败时不会走到这里。 */
const END_MIN_TURNS = 3;   // 至少三轮对话，才像"聊到这儿"而不是一上来就推销

function yearNum(a) {
  return parseInt(String((a && a.year) || '').replace(/[^\d]/g, ''), 10) || 0;
}

function endPick(card) {
  const list = ((card && card.anecdotes) || []).filter((a) => a && a.title);
  if (!list.length) return null;
  // 刚才聊到名字的节点不再推荐，避免"建议你再看看你刚讲的这段"
  const said = LOG.map((m) => m.text || '').join('\n');
  const fresh = list.filter((a) => !QUIET_TITLE.test(a.title) && said.indexOf(a.title) < 0);
  const pool = (fresh.length ? fresh : list).slice().sort((a, b) => yearNum(a) - yearNum(b));
  return pool[Math.min(pool.length - 1, Math.floor(pool.length * 0.75))];
}

function maybeShowEnd() {
  const stream = $('#tcStream');
  if (!stream || !CARD || !CARD.id) return;
  const old = stream.querySelector('.tend');
  if (old) old.remove();   // 每次聊完都只在最末尾留一条
  if (LOG.filter((m) => m.role === 'me').length < END_MIN_TURNS) return;
  const a = endPick(CARD);
  if (!a) return;
  const box = document.createElement('div');
  box.className = 'tend';
  const tip = document.createElement('div');
  tip.className = 'tend-tip';
  const when = a.year ? `${a.year} 年` : '';
  tip.textContent = `聊到这儿，要是还想走走${CARD.name}后来的路——${when ? when + '的' : ''}「${a.title}」，地图上标着。`;
  const link = document.createElement('a');
  link.className = 'tend-link';
  link.href = '/map?char=' + encodeURIComponent(CARD.id);
  link.textContent = '去人生地图看看';
  box.appendChild(tip);
  box.appendChild(link);
  stream.appendChild(box);
  scrollStream();
}

async function openChat(id) {
  const r = await fetch('/api/dialogue/card/' + encodeURIComponent(id));
  if (!r.ok) return;   // 名单只发有包的人，正常到不了这里
  CARD = await r.json();
  hideAll();
  $('#talkChat').hidden = false;
  // 影像先挂：不依赖后面的记录回放与标注，任何一侧出错都不会把画面一起带走
  syncFilm(id);

  paintPersonAvatar($('#tcAv'), CARD);
  $('#tcName').textContent = CARD.name;
  $('#tcRole').textContent = CARD.role || '';
  const mode = $('#tcMode');
  mode.hidden = !CARD.mode;
  mode.textContent = CARD.mode ? ('模式：' + CARD.mode) : '';
  const warn = $('#tcWarn');
  const complete = CARD.source ? CARD.source.complete !== false : true;
  warn.hidden = complete;
  warn.title = CARD.source ? (CARD.source.note || '') : '';

  LOG = loadLog(id);
  HISTORY = [];
  stopSpeak();
  stopTyping();
  $('#tcStream').innerHTML = '';
  // 模板可能还是旧版（服务没重启）：清空入口是新加的，取不到就当它不存在
  const clearBtn = $('#tcClear');
  if (clearBtn) clearBtn.hidden = false;
  addChar(CARD.greeting || '坐。说说你眼下的事。', null);
  // 逐条还原记录时，顺带给每条回复留下"它回答的是哪句话、当时的上文"，
  // 这样刷新后「重说一次」仍能发出真实请求。
  let lastAsk = null;
  const hist = [];
  try {
    LOG.forEach((m) => {
      if (!m || typeof m !== 'object') return;   // 坏记录跳过，不拖垮整页
      if (m.role === 'me') {
        addMe(m.text);
        lastAsk = m.text;
        hist.push({ role: 'user', content: m.text });
      } else {
        addChar(m.text, m.meta || null, { entry: m, ask: lastAsk, history: hist.slice(-6) });
        hist.push({ role: 'assistant', content: m.text });
      }
    });
  } catch (e) {
    console.warn('对话记录回放中断，已跳过异常记录', e);
  }
  HISTORY = hist.slice(-12);
  if (!LOG.length) addQuestions(CARD);
  try { maybeShowEnd(); } catch (e) { console.warn('收尾引导没能显示', e); }
  $('#tcInput').focus();
}

/* ---------- 朗读：优先浏览器语音，云端 TTS 可选 ---------- */
const SPEECH_TIERS = {
  elder:  { rate: 0.85, pitch: 0.80 },   // 老者：慢、低
  middle: { rate: 1.00, pitch: 0.95 },   // 中年：默认
  clear:  { rate: 1.06, pitch: 1.12 },   // 清朗：略快、亮
};

function speechCfg() {
  const s = (CARD && CARD.speech) || {};
  const tier = SPEECH_TIERS[s.tier] ? s.tier : 'middle';
  const base = SPEECH_TIERS[tier];
  const clamp = (v, lo, hi, dft) => {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 ? Math.min(hi, Math.max(lo, n)) : dft;
  };
  return {
    tier,
    rate: clamp(s.rate, 0.5, 2, base.rate),
    pitch: clamp(s.pitch, 0, 2, base.pitch),
  };
}

function clearVoiceTimers() {
  VOICE_TIMERS.forEach((t) => clearTimeout(t));
  VOICE_TIMERS = [];
}

/* 合成中：按钮就地变成三个缓动的点，不遮挡正文、不加浮层 */
function setPlayLoading(btn) {
  if (!btn) return;
  btn.classList.add('loading');
  btn.innerHTML = '<span class="tdots" aria-hidden="true"><span>●</span><span>●</span><span>●</span></span>';
  btn.setAttribute('aria-label', '正在生成声音');
}

function clearVoiceHint(btn) {
  if (!btn || !btn.parentElement) return;
  const hint = btn.parentElement.querySelector('.tplay-hint');
  if (hint) hint.remove();
}

/* 按钮旁的一行小字：2s 提示正在开口，8s 提示已降级 */
function setVoiceHint(btn, text) {
  if (!btn || !btn.parentElement) return;
  const row = btn.parentElement;
  let hint = row.querySelector('.tplay-hint');
  if (!text) {
    if (hint) hint.remove();
    return;
  }
  if (!hint) {
    hint = document.createElement('span');
    hint.className = 'tplay-hint';
    row.appendChild(hint);
  }
  hint.textContent = text;
}

function markSpeaking(btn, on) {
  if (VOICE_BTN && VOICE_BTN !== btn) {
    VOICE_BTN.classList.remove('on', 'loading');
    VOICE_BTN.textContent = '▶ 朗读';
    VOICE_BTN.setAttribute('aria-label', '朗读');
    clearVoiceHint(VOICE_BTN);
  }
  VOICE_BTN = on ? btn : null;
  if (btn) {
    btn.classList.toggle('on', on);
    btn.classList.remove('loading');
    btn.textContent = on ? '■ 停止' : '▶ 朗读';
    btn.setAttribute('aria-label', on ? '停止朗读' : '朗读');
    if (!on) clearVoiceHint(btn);
  }
}

function stopSpeak() {
  VOICE_TOKEN += 1;                       // 让在途请求的结果作废
  VOICE_SEQ += 1;                         // 浏览器朗读的迟到回调也一并作废
  clearVoiceTimers();
  if (VOICE_ABORT) {
    try { VOICE_ABORT.abort(); } catch (e) { /* 已经结束 */ }
    VOICE_ABORT = null;
  }
  const pendingBtn = VOICE_PENDING_BTN;
  VOICE_PENDING = false;
  VOICE_PENDING_BTN = null;
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (VOICE_AUDIO) {
    try { VOICE_AUDIO.pause(); } catch (e) { /* 已经结束 */ }
    VOICE_AUDIO = null;
  }
  if (VOICE_URL) {
    try { URL.revokeObjectURL(VOICE_URL); } catch (e) { /* 忽略 */ }
    VOICE_URL = null;
  }
  if (VOICE_BTN) markSpeaking(VOICE_BTN, false);
  if (pendingBtn) {
    clearVoiceHint(pendingBtn);
    if (pendingBtn !== VOICE_BTN) {      // 还在合成、没出声的这个按钮也要还原
      pendingBtn.classList.remove('loading', 'on');
      pendingBtn.textContent = '▶ 朗读';
      pendingBtn.setAttribute('aria-label', '朗读');
    }
  }
}

function browserSpeak(text, btn) {
  if (!('speechSynthesis' in window)) {
    markSpeaking(btn, false);              // 浏览器也没有语音：按钮复位，不留"正在读"
    return;
  }
  speechSynthesis.cancel();
  const seq = VOICE_SEQ;
  let started = false;
  const u = new SpeechSynthesisUtterance(text);
  const cfg = speechCfg();
  u.lang = 'zh-CN';
  u.rate = cfg.rate;
  u.pitch = cfg.pitch;
  const zh = speechSynthesis.getVoices()
    .filter((v) => /^zh|Chinese|中文/i.test(v.lang + v.name));
  if (zh.length) u.voice = zh[cfg.tier === 'elder' ? 0 : zh.length - 1];
  u.onstart = () => {
    if (seq !== VOICE_SEQ) return;
    started = true;
    markSpeaking(btn, true);
  };
  u.onend = () => { if (seq === VOICE_SEQ) markSpeaking(btn, false); };
  u.onerror = () => { if (seq === VOICE_SEQ) markSpeaking(btn, false); };
  // 被策略静默拦下时 onstart/onerror 都可能不来：1.5 秒还没开口就把按钮还原
  setTimeout(() => {
    if (seq === VOICE_SEQ && !started) markSpeaking(btn, false);
  }, 1500);
  speechSynthesis.speak(u);
}

async function speak(text, btn) {
  if (!text) return;
  // 同一个按钮：正在播或正在合成，再点一次就是停
  if (btn && (VOICE_BTN === btn || (VOICE_PENDING && VOICE_PENDING_BTN === btn))) {
    stopSpeak();
    return;
  }
  stopSpeak();                            // 换一段：先停旧音频、取消在途合成
  const token = VOICE_TOKEN;              // stopSpeak 里刚自增过
  VOICE_PENDING = true;
  VOICE_PENDING_BTN = btn || null;
  if (VOICE_CLOUD !== false) {
    const ctrl = new AbortController();
    VOICE_ABORT = ctrl;
    let timer = setTimeout(() => ctrl.abort(), 30000);   // 服务端 20s 超时 + 排队余量
    // 加载提示按三档推进：0.5s 起点点、2s 起小字、8s 还没出声就降级（快请求不会闪）
    VOICE_TIMERS.push(setTimeout(() => {
      if (token !== VOICE_TOKEN || !VOICE_PENDING) return;
      setPlayLoading(btn);
      liveSay('正在生成声音');             // 读屏只播报一次，不逐秒重复
    }, 500));
    VOICE_TIMERS.push(setTimeout(() => {
      if (token !== VOICE_TOKEN || !VOICE_PENDING) return;
      setVoiceHint(btn, '正在开口…');
    }, 2000));
    VOICE_TIMERS.push(setTimeout(() => {
      if (token !== VOICE_TOKEN || !VOICE_PENDING) return;
      // 8 秒仍没出声：放弃这条云端请求，立刻改用浏览器朗读
      VOICE_TOKEN += 1;                    // 让这条请求的回调全部作废
      clearVoiceTimers();
      try { ctrl.abort(); } catch (e) { /* 已经结束 */ }
      VOICE_ABORT = null;
      VOICE_PENDING = false;
      VOICE_PENDING_BTN = null;
      setVoiceHint(btn, '这次声音慢，先用机器音读给你听');
      browserSpeak(text, btn);
    }, 8000));
    try {
      const r = await fetch('/api/dialogue/tts', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, persona_id: (CUR && CUR.id) || '' }),
        signal: ctrl.signal,
      });
      if (token !== VOICE_TOKEN) return;   // 已被停止或换了一段
      if (r.ok) {
        const blob = await r.blob();
        if (token !== VOICE_TOKEN) return;
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        VOICE_AUDIO = audio;
        VOICE_URL = url;
        VOICE_CLOUD = true;
        VOICE_FAILS = 0;
        audio.onplay = () => {
          if (token !== VOICE_TOKEN) return;
          clearVoiceTimers();               // 出声了，点点/小字都收掉
          setVoiceHint(btn, '');
          markSpeaking(btn, true);
        };
        audio.onended = () => {
          URL.revokeObjectURL(url);
          if (VOICE_URL === url) VOICE_URL = null;
          if (VOICE_AUDIO === audio) VOICE_AUDIO = null;
          if (token === VOICE_TOKEN) markSpeaking(btn, false);
        };
        audio.onerror = () => {
          URL.revokeObjectURL(url);
          if (VOICE_AUDIO === audio) VOICE_AUDIO = null;
          if (token === VOICE_TOKEN) browserSpeak(text, btn);
        };
        audio.play().catch(() => {
          URL.revokeObjectURL(url);
          if (VOICE_AUDIO === audio) VOICE_AUDIO = null;
          if (token === VOICE_TOKEN) browserSpeak(text, btn);   // 自动播放被拦：静默走浏览器
        });
        return;
      }
      // 429 限流、413 超长都只是这一条不行，保留云端，下次继续试
      if (r.status !== 429 && r.status !== 413) VOICE_CLOUD = false;
    } catch (e) {
      if (token !== VOICE_TOKEN) return;   // 主动 abort，不算失败
      VOICE_FAILS += 1;
      if (VOICE_FAILS >= 2) VOICE_CLOUD = false;   // 连续两次不通才放弃
    } finally {
      if (timer) clearTimeout(timer);
      if (token === VOICE_TOKEN) {
        clearVoiceTimers();               // 请求已有结果：不再推进提示
        VOICE_ABORT = null;
        VOICE_PENDING = false;
        VOICE_PENDING_BTN = null;
      }
    }
  }
  if (token !== VOICE_TOKEN) return;
  VOICE_PENDING = false;
  VOICE_PENDING_BTN = null;
  browserSpeak(text, btn);
}

function paintAuto() {
  const b = $('#tcAuto');
  if (!b) return;
  const t = b.querySelector('.bt');
  if (t) t.textContent = '自动朗读：' + (AUTO_SPEAK ? '开' : '关');
  b.title = '自动朗读：' + (AUTO_SPEAK ? '已开（每条新回复自动读）' : '已关');
  b.classList.toggle('on', AUTO_SPEAK);
}

/* 消息操作图标：重说（刷新箭头）、复制（叠放矩形）、复制成功的对勾 */
const ICON_AGAIN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.73 10h-2.08A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4l-2.35 2.35z"/></svg>';
const ICON_COPY = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M16 1H4a2 2 0 0 0-2 2v14h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z"/></svg>';
const ICON_CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M9 16.2 4.8 12l-1.4 1.4L9 19 21 7l-1.4-1.4z"/></svg>';

function mkIconAct(label, icon, fn) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'tact ticon';
  b.innerHTML = icon;
  b.title = label;
  b.setAttribute('aria-label', label);
  b.onclick = () => fn(b);
  return b;
}

function paintCharActions(ctrls, bubble, ctx) {
  ctrls.innerHTML = '';
  ctrls.hidden = false;
  const play = document.createElement('button');
  play.type = 'button';
  play.className = 'tplay';
  play.textContent = '▶ 朗读';
  play.onclick = () => speak(bubble.textContent, play);
  ctrls.appendChild(play);
  // ctx 里带着"这句话回答的是哪个问题、当时的上文"；开场问候没有这两个，就不给改写
  if (ctx && ctx.ask) {
    ctrls.appendChild(mkIconAct('重说一次', ICON_AGAIN, () => rewrite(ctx, 'again', bubble, ctrls)));
    ctrls.appendChild(mkIconAct('复制', ICON_COPY, (b) => copyText(bubble.textContent, b)));
  }
}

/* ---------- 事实标注：只依据人物卡自带的来源，不做外部推断 ----------
 * 触发很克制：回复里出现具体年份、引文，或点名了本次用到的往事标题，才给一行小注。
 * 能对上人物卡条目/书名，写"参照…"；对不上就明确写"属推断"，绝不编书名。 */
function metaFrom(data) {
  const has = (data.matched && data.matched.length) || (data.used && data.used.length);
  if (!has) return null;
  return {
    matched: data.matched || [],
    used: (data.used || []).filter(Boolean),
    refs: data.refs || [],
    complete: data.complete !== false,
  };
}

/* 返回注的纯文本（不含外层容器）；空串表示这条不必标。
 * 判据只来自人物卡：used 是这次真正喂给模型的往事标题，refs 是卡上写出的书名。 */
function citeHtmlFor(text, meta) {
  if (!text) return '';
  const hasYear = /(公元前)?\d{3,4}\s*年/.test(text);
  const hasQuote = /[「“][^」”]{4,}[」”]/.test(text);
  const used = (meta && meta.used) || [];
  const named = used.filter((t) => t && text.indexOf(t) >= 0);
  if (!hasYear && !hasQuote && !named.length) return '';   // 闲聊不挂标签

  // 引文能和卡里的名句对上，也算"有据"
  let quoted = false;
  if (hasQuote) {
    const cards = (CARD && CARD.quotes) || [];
    const segs = text.match(/[「“][^」”]{4,}[」”]/g) || [];
    quoted = segs.some((raw) => {
      const probe = raw.slice(1, -1).slice(0, 8);
      return probe && cards.some((c) => String(c).indexOf(probe) >= 0);
    });
  }
  const grounded = named.length > 0 || (hasYear && used.length > 0) || quoted;
  if (!grounded) return '这段没有人物卡里的对应条目，属推断。';
  const refs = (meta && meta.refs) || [];
  const from = refs.length ? refs.map((r) => `《${r}》`).join('、') : '站内人物资料';
  // 只点名"回复里真的提到"的往事，不把检索候选全挂上去
  const picked = named.slice(0, 2).map((t) => `「${t}」`).join('');
  let s = `参照${from}${picked ? ' · ' + picked : ''}`;
  if (meta && meta.complete === false) s += '（卡内资料不全，细节可能是推断）';
  return s;
}

/* 标注与"认出的处境"都只占消息块里的一行，按需重画 */
function paintCite(box, text, meta) {
  if (!box) return;
  const cite = box.querySelector('.tcite');
  if (!cite) return;
  const s = citeHtmlFor(text, meta);
  cite.textContent = s;
  cite.hidden = !s;
}

function paintMeta(box, meta) {
  if (!box) return;
  const el = box.querySelector('.tmeta');
  if (!el) return;
  if (meta && meta.matched && meta.matched.length) {
    el.innerHTML = `认出的处境：<b>${esc(meta.matched.join(' · '))}</b>` +
      (meta.used && meta.used.length ? `　想起：${esc(meta.used.join('、'))}` : '');
    el.hidden = false;
  } else {
    el.textContent = '';
    el.hidden = true;
  }
}

function addChar(text, meta, ctx) {
  const el = document.createElement('div');
  el.className = 'tmsg';
  el.innerHTML = `<div class="tav"${CARD && CARD.avatar ? '' : ` style="background:${(CARD && CARD.color) || 'var(--accent)'}"`}>${avatarInner(CARD)}</div>
    <div><div class="tbubble"></div><div class="tctrls" hidden></div>
      <div class="tmeta" hidden></div><div class="tcite" hidden></div></div>`;
  const bubble = el.querySelector('.tbubble');
  const ctrls = el.querySelector('.tctrls');
  const box = bubble.parentElement;
  bubble.textContent = text;
  paintMeta(box, meta);
  const ok = text && text.indexOf('……（') !== 0;
  // 只有真回复才可能带来源注；问候语、占位、错误块一律不标
  const withCite = !!ctx;
  $('#tcStream').appendChild(el);
  if (ok && ctx && ctx.animate) {
    // 逐字出完再露标注，免得还没说到那段就先挂个出处
    typeReply(bubble, text, ctrls, ctx, (stopped, playBtn) => {
      if (withCite) paintCite(box, text, meta);
      if (ctx.done) ctx.done(stopped, playBtn);   // 把朗读按钮一起交给自动朗读
    });
  } else if (ok) {
    paintCharActions(ctrls, bubble, ctx);
    if (withCite) paintCite(box, text, meta);
  }
  scrollStream();
  return ctrls.querySelector('.tplay');
}

function addMe(text) {
  const el = document.createElement('div');
  el.className = 'tmsg me';
  el.innerHTML = `<div class="tav">我</div><div class="tbubble"></div>`;
  el.querySelector('.tbubble').textContent = text;
  $('#tcStream').appendChild(el);
  scrollStream();
}

function addLoading() {
  const el = document.createElement('div');
  el.className = 'tmsg'; el.id = 'talkLoading';
  el.innerHTML = `<div class="tav"${CARD && CARD.avatar ? '' : ` style="background:${(CARD && CARD.color) || 'var(--accent)'}"`}>${avatarInner(CARD)}</div>
    <div class="tbubble tdots"><span>●</span><span>●</span><span>●</span></div>`;
  $('#tcStream').appendChild(el);
  scrollStream();
}

function scrollStream() {
  const s = $('#tcStream');
  s.scrollTop = s.scrollHeight;
}

/* ---------- 逐字输出 ----------
 * 回复文字早就完整拿到了，这里只是按小块铺出来，首块立刻出现，不额外等接口。
 * 点气泡或「停止」都停在当前已显示的位置；出完才把完整整段播报一次，
 * 逐字期间不发 aria-live，避免读屏被一个字一个字轰炸。 */
let TYPE = null;

function liveSay(text) {
  const el = $('#tcLive');
  if (!el) return;
  el.textContent = '';
  setTimeout(() => { el.textContent = String(text || ''); }, 30);
}

function stopTyping() {
  if (TYPE) TYPE.finish(true);
}

function typeReply(bubble, text, ctrls, ctx, done) {
  stopTyping();   // 同一时间只留一段在出
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (!text || reduce) {
    bubble.textContent = text || '';
    paintCharActions(ctrls, bubble, ctx);
    scrollStream();
    if (text) liveSay(text);
    if (done) done(false, ctrls.querySelector('.tplay'));
    return;
  }
  bubble.textContent = '';
  bubble.classList.add('typing');
  bubble.title = '点一下：停在当前已显示的位置';
  // 打字期间只留一个「停止」，出完再换成完整操作
  ctrls.innerHTML = '';
  ctrls.hidden = false;
  const stop = mkTact('停止', () => stopTyping());
  stop.classList.add('tstop');
  ctrls.appendChild(stop);

  const step = Math.max(1, Math.ceil(text.length / 120));   // 长文约 2 秒出完
  const t = {
    bubble, ctrls, ctx, text, i: 0, done,
    finish(stopped) {
      if (TYPE !== t) return;
      clearInterval(t.timer);
      TYPE = null;
      bubble.classList.remove('typing');
      bubble.removeAttribute('title');
      bubble.onclick = null;
      if (!stopped) bubble.textContent = text;   // 中途停：就停在已经显示的位置
      paintCharActions(ctrls, bubble, ctx);
      scrollStream();
      if (!stopped) liveSay(text);
      if (done) done(!!stopped, ctrls.querySelector('.tplay'));
    },
  };
  bubble.onclick = () => stopTyping();
  TYPE = t;
  t.timer = setInterval(() => {
    t.i += step;
    bubble.textContent = text.slice(0, t.i);
    scrollStream();
    if (t.i >= text.length) t.finish(false);
  }, 16);
}

/* ---------- 请求、失败与重试 ----------
 * 一次对话请求统一走这里：60 秒不回来就中断，避免页面一直转圈。
 * 失败只在记录区落一块人话说明 +「重试」；重试用同一句话、同一段上下文真发一次。 */
const ASK_TIMEOUT = 60000;

async function askModel(id, text, history, style) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ASK_TIMEOUT);
  try {
    const headers = { 'Content-Type': 'application/json' };
    const vk = visitorKey();
    if (vk) headers['X-LLM-Key'] = vk;   // 只随本次请求走，URL 和服务端存储都不留
    const r = await fetch('/api/dialogue/chat', {
      method: 'POST', headers,
      body: JSON.stringify({ id, message: text, history, style: style || '' }),
      signal: ctrl.signal,
    });
    let data = null;
    try { data = await r.json(); } catch (e) { data = null; }   // 网关/500 页不是 JSON
    return { r, data };
  } finally {
    clearTimeout(timer);
  }
}

function failText(err, res, data) {
  if (err && err.name === 'AbortError') {
    return ['等了一分钟，模型那边一直没回话。可以再试一次。', 'timeout'];
  }
  if (err) return ['网络断了，或者本地服务没起来。检查一下网络再试一次。', 'net'];
  const raw = String((data && data.error) || '').trim();
  if (raw && /api\s*key|密钥|key/i.test(raw)) return [raw, 'key'];
  if (raw) return [raw, 'api'];
  if (res && res.status >= 500) return [`模型服务这会儿出错了（HTTP ${res.status}）。`, 'api'];
  if (res && res.status) return [`这次请求没被接受（HTTP ${res.status}）。`, 'api'];
  return ['这次没接上，再试一次看看。', 'api'];
}

function addFail(text, kind, onRetry) {
  const el = document.createElement('div');
  el.className = 'tfail';
  const tip = document.createElement('div');
  tip.className = 'tfail-tip';
  tip.textContent = text;
  el.appendChild(tip);
  const acts = document.createElement('div');
  acts.className = 'tfail-acts';
  if (onRetry) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = '重试';
    b.onclick = () => { el.remove(); onRetry(); };
    acts.appendChild(b);
  }
  if (kind === 'key') {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = '去填 Key';
    b.onclick = () => openCfg();
    acts.appendChild(b);
  }
  if (acts.childNodes.length) el.appendChild(acts);
  $('#tcStream').appendChild(el);
  scrollStream();
  return el;
}

function mkTact(label, fn) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'tact';
  b.textContent = label;
  b.onclick = () => fn(b);
  return b;
}

async function copyText(text, btn) {
  let done = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      done = true;
    }
  } catch (e) { /* 回落 */ }
  if (!done) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      done = document.execCommand('copy');
      ta.remove();
    } catch (e) { done = false; }
  }
  const old = btn.innerHTML;
  const oldTitle = btn.title;
  btn.innerHTML = done ? ICON_CHECK : old;
  btn.title = done ? '已复制' : '复制失败';
  btn.setAttribute('aria-label', btn.title);
  setTimeout(() => {
    btn.innerHTML = old;
    btn.title = oldTitle;
    btn.setAttribute('aria-label', oldTitle);
  }, 1500);
}

/* 重说：拿原问题重新请求，成功后原地替换气泡并同步记录 */
async function rewrite(ctx, style, bubble, ctrls) {
  if (!CARD || SENDING) return;
  const id = CARD.id;
  const oldText = bubble.textContent;
  stopSpeak();                          // 重说等于换一段内容，旧朗读先停
  const buttons = Array.from(ctrls.querySelectorAll('button'));
  buttons.forEach((b) => { b.disabled = true; });
  bubble.classList.add('waiting');
  bubble.textContent = '……（再想一遍）';
  setSending(true);
  try {
    const { r, data } = await askModel(id, ctx.ask, ctx.history, style);
    if (CARD && CARD.id !== id) return;   // 期间切了人：不往别人的窗口里塞
    if (!r.ok || !data || data.error) {
      bubble.textContent = oldText;
      const [tip, kind] = failText(null, r, data);
      addFail(tip, kind, () => rewrite(ctx, style, bubble, ctrls));
      return;
    }
    bubble.textContent = data.reply;
    const nextMeta = metaFrom(data);
    const box = bubble.parentElement;
    if (ctx.entry) { ctx.entry.text = data.reply; ctx.entry.meta = nextMeta; persistLog(); }
    paintMeta(box, nextMeta);
    rebuildHistory();
    // 重新请求回来的也逐字铺开；出完再自动朗读
    const actx = { entry: ctx.entry, ask: ctx.ask, history: ctx.history };
    typeReply(bubble, data.reply, ctrls, actx, (stopped, playBtn) => {
      paintCite(box, data.reply, nextMeta);
      if (AUTO_SPEAK && !stopped) speak(data.reply, playBtn || null);
    });
  } catch (e) {
    if (CARD && CARD.id !== id) return;
    bubble.textContent = oldText;
    const [tip, kind] = failText(e, null, null);
    addFail(tip, kind, () => rewrite(ctx, style, bubble, ctrls));
  } finally {
    bubble.classList.remove('waiting');
    buttons.forEach((b) => { b.disabled = false; });
    setSending(false);
  }
}

function setSending(on) {
  SENDING = on;
  const b = $('#tcSend');
  if (b) b.disabled = on;
}

/* 一次真实请求：成功落记录，失败落重试块 */
async function runAsk(ask) {
  const id = ask.id;
  addLoading();
  setSending(true);
  try {
    const { r, data } = await askModel(id, ask.text, ask.history, ask.style);
    const load = $('#talkLoading');
    if (load) load.remove();
    if (CARD && CARD.id !== id) return;   // 请求期间切了人：结果不往别人窗口里塞
    if (!r.ok || !data || data.error) {
      const [tip, kind] = failText(null, r, data);
      addFail(tip, kind, () => runAsk(ask));
      return;
    }
    const meta = metaFrom(data);
    const entry = pushLog(id, { role: 'char', text: data.reply, meta });
    const ctx = {
      entry, ask: ask.text, history: ask.history, animate: true,
      done: (stopped, playBtn) => {
        // 自动朗读也挂在这条回复的朗读按钮上：加载点点、停止状态和手动点一致
        if (AUTO_SPEAK && !stopped) speak(data.reply, playBtn || null);
        maybeShowEnd();
      },
    };
    addChar(data.reply, meta, ctx);
    HISTORY.push({ role: 'user', content: ask.text });
    HISTORY.push({ role: 'assistant', content: data.reply });
    if (HISTORY.length > 12) HISTORY = HISTORY.slice(-12);
    // 自动朗读交给 ctx.done：等逐字出完再开口
  } catch (e) {
    const load = $('#talkLoading');
    if (load) load.remove();
    if (CARD && CARD.id !== id) return;
    const [tip, kind] = failText(e, null, null);
    addFail(tip, kind, () => runAsk(ask));
  } finally {
    setSending(false);
  }
}

async function send() {
  const input = $('#tcInput');
  const text = input.value.trim();
  if (!text || !CARD || SENDING) return;
  const id = CARD.id;
  const history = HISTORY.slice(-6);   // 不含当前这一句的上文
  input.value = '';
  const qs = $('#tcStream .tq');
  if (qs) qs.remove();                 // 问过一次，开场引导就收起来
  const end = $('#tcStream .tend');
  if (end) end.remove();               // 又聊起来了，收尾引导先让开，答完再放回末尾
  stopSpeak();                          // 新问题发出，上一段朗读立刻停，不等它播完
  addMe(text);
  pushLog(id, { role: 'me', text });
  await runAsk({ id, text, history, style: '' });
}

/* 清空当前人物的记录：只动这个人存下来的对话，人物包与影像保持原样 */
function clearChatLog() {
  if (!CARD) return;
  if (SENDING) {
    liveSay('等这条回复说完再清空。');
    return;
  }
  if (!LOG.length) {
    liveSay('还没有可以清空的记录。');
    return;
  }
  if (!window.confirm(`清空与「${CARD.name}」的聊天记录？只清这个人，人物包和影像不受影响。`)) return;
  stopTyping();
  stopSpeak();
  clearLog(CARD.id);
  LOG = [];
  HISTORY = [];
  $('#tcStream').innerHTML = '';
  addChar(CARD.greeting || '坐。说说你眼下的事。', null);
  addQuestions(CARD);
  $('#tcInput').value = '';
  scrollStream();
  $('#tcInput').focus();
  liveSay('记录已清空。');
}

/* ---------- 观点卡 ---------- */
function openCard() {
  if (!CARD) return;
  const v = CARD.voice || {};
  const rows = [];
  rows.push(`<div class="tm-sec"><h4>开导方法（${esc(CARD.mode || '开解')}）</h4><p>${esc(CARD.method || '')}</p></div>`);
  rows.push(`<div class="tm-sec"><h4>世界观</h4><p>${esc(CARD.worldview || '')}</p></div>`);
  rows.push(`<div class="tm-sec"><h4>说话方式</h4>
    <p class="tm-kv">用词：${esc(v.diction || '')}</p>
    <p class="tm-kv">句长：${esc(v.sentence || '')}</p>
    <p class="tm-kv">口癖：${esc(v.habit || '')}</p>
    <p class="tm-kv">绝不说：${esc(v.never || '')}</p></div>`);
  const anec = (CARD.anecdotes || []).map((a) => {
    const chips = (a.dims && a.dims.length) ? a.dims : (a.tags || []);
    const tags = chips.map((t) => `<span class="tg">${esc(t)}</span>`).join('');
    return `<div class="tm-anec"><span class="ty">${a.year || ''}</span><b>${esc(a.title)}</b>${tags}
      <p>${esc(a.detail)}</p></div>`;
  }).join('');
  if (anec) rows.push(`<div class="tm-sec"><h4>论据 · ${(CARD.anecdotes || []).length} 段</h4>${anec}</div>`);
  if ((CARD.quotes || []).length) {
    rows.push(`<div class="tm-sec"><h4>名句</h4><ul class="tm-quotes">` +
      CARD.quotes.map((q) => `<li>${esc(q)}</li>`).join('') + '</ul></div>');
  }
  $('#tmBody').innerHTML = rows.join('');
  $('#tmTitle').textContent = CARD.name + ' · 观点卡';
  $('#talkModal').hidden = false;
}

/* ---------- 事件 ---------- */
document.querySelectorAll('#talkFilter button').forEach((b) => {
  b.onclick = () => {
    FILTER = b.dataset.filter;
    document.querySelectorAll('#talkFilter button').forEach((x) => x.classList.toggle('on', x === b));
    paintList();
  };
});
$('#talkSearch').oninput = (e) => { Q = e.target.value; paintList(); };
$('#tcSend').onclick = send;
$('#tcInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});
$('#tcView').onclick = openCard;
// 全屏按钮是后加的；万一拿到的是旧模板（没有这个按钮），也不能让绑定报错中断 boot()
const fsBtn = $('#tcFs');
if (fsBtn) fsBtn.onclick = () => setChatFullscreen(!CHAT_FS);
// 清空按钮同样做空值保护：旧模板没有它也不影响别的绑定
const clearBtn = $('#tcClear');
if (clearBtn) clearBtn.onclick = clearChatLog;
$('#tcReset').onclick = resetPanel;
$('#tcAuto').onclick = () => {
  AUTO_SPEAK = !AUTO_SPEAK;
  try { localStorage.setItem('talkSpeechAuto', AUTO_SPEAK ? '1' : '0'); } catch (e) { /* 隐私模式 */ }
  paintAuto();
  if (!AUTO_SPEAK) stopSpeak();
};
$('#tmClose').onclick = () => { $('#talkModal').hidden = true; };
$('#talkModal').addEventListener('click', (e) => {
  if (e.target.id === 'talkModal') $('#talkModal').hidden = true;
});
$('#talkCfg').onclick = openCfg;
$('#talkCfgFab').onclick = openCfg;
$('#cfgClose').onclick = () => { $('#talkCfgModal').hidden = true; };
$('#cfgVSave').onclick = saveVisitorKey;
$('#cfgVClear').onclick = clearVisitorKey;
$('#talkCfgModal').addEventListener('click', (e) => {
  if (e.target.id === 'talkCfgModal') $('#talkCfgModal').hidden = true;
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (CHAT_FS) { e.preventDefault(); setChatFullscreen(false); return; }
    $('#talkModal').hidden = true;
    $('#talkCfgModal').hidden = true;
  }
});

/* ---------- 左侧名单收起：默认展开，只有用户主动收起才收起 ----------
 * 只记「收起」这一种状态（'1'），没记过就按展开算；
 * 旧版本写进去的 'on'/'off' 一律不认，避免带着旧值进来变默认收起。 */
const SIDE_KEY = 'xinji:dialogue:side';

function setSide(off) {
  const page = $('#dialogue-page');
  if (page) page.classList.toggle('side-off', off);
  try { localStorage.setItem(SIDE_KEY, off ? '1' : '0'); } catch (e) { /* 隐私模式 */ }
}

function initSide() {
  const page = $('#dialogue-page');
  if (!page) return;
  const mobile = window.matchMedia('(max-width: 900px)').matches;
  // 手机上名单是覆盖式抽屉，默认收起，避免一进来就盖住对话
  let off = mobile;
  if (!mobile) {
    try { off = localStorage.getItem(SIDE_KEY) === '1'; } catch (e) { /* 隐私模式 */ }
  }
  page.classList.toggle('side-off', off);
  const fold = $('#talkSideToggle');
  if (fold) fold.onclick = () => setSide(true);
  const open = $('#talkSideOpen');
  if (open) open.onclick = () => setSide(false);
  const backdrop = $('#talkBackdrop');
  if (backdrop) backdrop.onclick = () => setSide(true);
}

paintAuto();
initSide();
bindPanelDrag(panelEl());
boot();
