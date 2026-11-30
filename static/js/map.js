// 人生地图：高德 JS API 2.0、人物轨迹、固定故事面板与人生时间轴
let CHARACTERS = [];
let map;
const ROUTE_COLOR = '#d63b27';
// 交互降级开关：默认开启；地址栏加 ?perf=0 或调用 window.lifeMapPerf.set(false) 可整体回退。
const PERF = {
  enabled: new URLSearchParams(location.search).get('perf') !== '0',
  restoreDelay: 160,
};
const gestureKinds = new Set();
let gestureRestoreTimer = 0;
// 未选中人物时的批次流动：一次 5 条，每 3 秒换下一批。
const BATCH_SIZE = 5;
const BATCH_SECONDS = 3;
// 路线显示范围：batch = 只看当前批次，all = 全部路线与节点；两个地图页共用同一个偏好。
const SCOPE_KEY = 'xji.mapScope';
let MAP_INK = '#433328';
let MAP_BORDER = '#594233';
const state = {
  current: null,
  currentYear: null,
  detailTab: 'turning',
  query: '',
  markers: {},
  allMarkers: [],
  journeyFrame: null,
  lastFrame: 0,
  journeyDistance: 0,
  journeyPauseUntil: 0,
  flowTime: 0,
  marginalia: [],
  districtLayers: [],
  gesturing: false,
  phaseCache: {},
  paperOffset: { x: 0, y: 0 },
  paperLastPixel: null,
  styledChar: null,
  batchSignature: '',
  batchList: [],
  batchIds: new Set(),
  batchIndex: 0,
  batchCount: 1,
  batchElapsed: 0,
  showAll: false,
};

async function init() {
  try {
    if (!window.AMAP_KEY) throw new Error('请先在 .env 中配置 AMAP_KEY');
    if (!window.AMap) throw new Error('高德地图加载失败，请检查网络、Key 和安全密钥');

    const response = await fetch('/api/characters');
    if (!response.ok) throw new Error('人物数据加载失败');
    CHARACTERS = await response.json();

    state.showAll = readScopePreference();
    initMap();
    renderChips();
    bindControls();

    const preselected = new URLSearchParams(location.search).get('char');
    if (preselected) selectChar(preselected);
  } catch (error) {
    document.getElementById('mapCount').textContent = '加载失败';
    document.getElementById('chips').innerHTML = '<div class="character-empty">高德地图暂时无法加载，请检查网络、Key 和安全密钥后刷新。</div>';
    console.error(error);
  }
}

function applyMapTheme() {
  const dark = document.documentElement.dataset.theme === 'dark';
  MAP_INK = dark ? '#d0bea2' : '#433328';
  MAP_BORDER = dark ? '#a28f73' : '#594233';
  if (!map) return;
  map.setMapStyle(dark ? 'amap://styles/dark' : 'amap://styles/light');
  state.districtLayers.forEach(({ layer, china }) => {
    if (typeof layer.setStyles !== 'function') return;
    const styles = china ? {
      'nation-stroke': MAP_INK,
      'coast-stroke': MAP_INK,
      'province-stroke': MAP_BORDER,
      'lineWidth': 1.15,
      'fill': 'rgba(0,0,0,0)',
    } : {
      'nation-stroke': MAP_BORDER,
      'coast-stroke': MAP_BORDER,
      'lineWidth': 1.1,
      'fill': 'rgba(0,0,0,0)',
    };
    layer.setStyles(styles);
  });
  // 主题切换后重画一次轨迹层。
  refreshRouteLayer();
}

window.addEventListener('themechange', applyMapTheme);

function initMap() {
  applyMapTheme();
  map = new AMap.Map('map', {
    viewMode: '2D',
    zoom: 2,
    center: [40, 25],
    mapStyle: document.documentElement.dataset.theme === 'dark' ? 'amap://styles/dark' : 'amap://styles/light',
    resizeEnable: true,
    rotateEnable: false,
    pitchEnable: false,
  });

  // 独立叠加行政区边界，确保轮廓为深褐墨色，而不影响朱砂节点。
  const worldBoundaries = new AMap.DistrictLayer.World({
    zIndex: 25,
    styles: {
      'nation-stroke': MAP_BORDER,
      'coast-stroke': MAP_BORDER,
      'lineWidth': 1.1,
      'fill': 'rgba(0,0,0,0)',
    },
  });
  worldBoundaries.setMap(map);

  const chinaBoundaries = new AMap.DistrictLayer.Country({
    SOC: 'CHN',
    depth: 1,
    zIndex: 26,
    styles: {
      'nation-stroke': MAP_INK,
      'coast-stroke': MAP_INK,
      'province-stroke': MAP_BORDER,
      'lineWidth': 1.15,
      'fill': 'rgba(0,0,0,0)',
    },
  });
  chinaBoundaries.setMap(map);
  state.districtLayers = [
    { layer: worldBoundaries, china: false },
    { layer: chinaBoundaries, china: true },
  ];

  // 首次适配可能早于底图和面板过渡，地图就绪后按当前人物重新校正视野。
  map.on('complete', () => {
    if (!state.current) return;
    fitMarkers(state.markers[state.current].map(item => item.marker), true);
  });

  // 两层轨迹画布都必须放进高德容器：lngLatToContainer 返回的是相对容器左上角的像素，
  // 画布若留在 body 上会以视口原点为基准（地图顶部还让出了 60px 页头），线和节点就会整体错位。
  const container = map.getContainer();
  container.appendChild(document.getElementById('flowCanvas'));
  container.appendChild(document.getElementById('flowActive'));
  container.appendChild(document.getElementById('traveler'));

  const getPixel = pixel => ({
    x: typeof pixel.getX === 'function' ? pixel.getX() : pixel.x,
    y: typeof pixel.getY === 'function' ? pixel.getY() : pixel.y,
  });
  map.on('dragstart', event => {
    state.paperLastPixel = event.pixel ? getPixel(event.pixel) : null;
  });
  map.on('dragging', event => {
    // 手势中跳过纸张纹理视差，避免整块底图逐帧重绘背景。
    if (state.gesturing || !state.paperLastPixel || !event.pixel) return;
    const currentPixel = getPixel(event.pixel);
    state.paperOffset.x += (currentPixel.x - state.paperLastPixel.x) * 0.12;
    state.paperOffset.y += (currentPixel.y - state.paperLastPixel.y) * 0.12;
    state.paperLastPixel = currentPixel;
    container.style.setProperty('--paper-x', `${state.paperOffset.x}px`);
    container.style.setProperty('--paper-y', `${state.paperOffset.y}px`);
  });
  map.on('dragend', () => {
    state.paperLastPixel = null;
  });
  // 交互降级：只有在「全部路线」全览模式下手势期间才暂停轨迹重绘；
  // 选中人物或只看本批时开销很小，继续逐帧跟随，避免拖动时路线停在原地。
  map.on('movestart', () => beginMapGesture('move'));
  map.on('zoomstart', () => beginMapGesture('zoom'));
  map.on('moveend', () => { endMapGesture('move'); settleMapView(); });
  map.on('zoomend', () => { endMapGesture('zoom'); settleMapView(); });

  CHARACTERS.forEach(c => {
    state.markers[c.id] = [];

    c.locations.forEach((location, locationIndex) => {
      const names = getLocationNames(location);
      const content = document.createElement('div');
      content.className = 'amap-life-marker';
      content.style.background = ROUTE_COLOR;
      content.setAttribute('aria-label', `${c.name}：${names.ancient}${names.modern ? `，今${names.modern}` : ''}`);

      const ripple = document.createElement('span');
      ripple.className = 'seal-ripple';
      ripple.style.animationDelay = `${-locationIndex * 0.42}s`;
      const note = document.createElement('span');
      note.className = 'location-note';
      note.setAttribute('aria-hidden', 'true');
      const ancientName = document.createElement('b');
      ancientName.textContent = names.ancient;
      const modernName = document.createElement('small');
      modernName.textContent = names.modern ? `今 · ${names.modern}` : `${location.year} 年 · 人生行迹`;
      note.append(ancientName, modernName);
      content.append(ripple, note);

      const marker = new AMap.Marker({
        position: [location.lng, location.lat],
        content,
        offset: new AMap.Pixel(-6, -6),
        title: `${c.name} · ${location.name}`,
        zIndex: 100,
      });
      marker.setMap(map);
      marker.on('click', () => {
        selectChar(c.id, { move: false, eventYear: location.year });
        openStoryPanel(c, location);
      });
      state.markers[c.id].push({ marker, location, visible: true });
      state.allMarkers.push(marker);
    });
  });

  [
    { position: [-38, 12], text: '行迹所至 · 山河有声' },
    { position: [155, -28], text: '云水相望 · 故事相连' },
    { position: [-15, 58], text: '人生逆旅 · 行藏有时' },
  ].forEach(item => {
    const content = document.createElement('div');
    content.className = 'map-marginalia';
    content.textContent = item.text;
    const marker = new AMap.Marker({
      position: item.position,
      content,
      anchor: 'center',
      zIndex: 35,
    });
    marker.setMap(map);
    state.marginalia.push({ marker, content });
  });

  showWorldView(false);
  updateMapEmphasis();
  startJourney();
}

// 交互降级：手势期间收起普通节点、暂停轨迹层重绘，只保留选中人物的节点与线路。
function beginMapGesture(kind) {
  if (!PERF.enabled || !map) return;
  clearTimeout(gestureRestoreTimer);
  gestureKinds.add(kind);
  if (state.gesturing) return;
  state.gesturing = true;
  const container = map.getContainer();
  // 只有「全部路线」全览时整图线条很密，手势期间才停掉重绘并收起画布；
  // 选中人物或只看本批时动画量很小，继续逐帧跟随，避免拖动时路线和行者停在原地。
  if (!state.current && state.showAll) {
    if (state.journeyFrame) {
      cancelAnimationFrame(state.journeyFrame);
      state.journeyFrame = null;
    }
    container.classList.add('is-gesturing-idle');
  }
  container.classList.add('is-gesturing');
}

function endMapGesture(kind) {
  if (!PERF.enabled || !map) return;
  gestureKinds.delete(kind);
  if (!state.gesturing || gestureKinds.size) return;
  state.gesturing = false;
  clearTimeout(gestureRestoreTimer);
  // 延迟 160ms 再移除降级类，等地图停稳后让普通节点短暂淡入，避免松手瞬间闪跳。
  gestureRestoreTimer = setTimeout(() => {
    if (state.gesturing || !map) return;
    map.getContainer().classList.remove('is-gesturing');
    map.getContainer().classList.remove('is-gesturing-idle');
    refreshRouteLayer();
  }, PERF.restoreDelay);
}

// 视口落定后按最终投影重画一次轨迹层。
function settleMapView() {
  if (!map) return;
  refreshRouteLayer();
}

// 运行时回退：window.lifeMapPerf.set(false) 或访问 ?perf=0 即恢复原始交互行为。
window.lifeMapPerf = {
  set(enabled) {
    PERF.enabled = Boolean(enabled);
    if (PERF.enabled || !map) return;
    gestureKinds.clear();
    clearTimeout(gestureRestoreTimer);
    state.gesturing = false;
    map.getContainer().classList.remove('is-gesturing');
    map.getContainer().classList.remove('is-gesturing-idle');
    refreshRouteLayer();
  },
};

function bindControls() {
  if (window.innerWidth <= 680) setMapPanelCollapsed(true);
  document.getElementById('toggleMapPanel').addEventListener('click', () => {
    const collapsed = document.getElementById('mapPanel').classList.contains('collapsed');
    setMapPanelCollapsed(!collapsed);
    if (state.current) {
      fitMarkers(state.markers[state.current].map(item => item.marker), false);
    }
  });

  document.getElementById('characterSearch').addEventListener('input', event => {
    state.query = event.target.value.trim().toLowerCase();
    renderChips();
    updateMapEmphasis();
  });

  document.querySelectorAll('[data-detail-tab]').forEach(button => {
    button.addEventListener('click', () => setDetailTab(button.dataset.detailTab));
  });
  window.addEventListener('resize', updateMapEmphasis);

  document.getElementById('resetMap').addEventListener('click', () => {
    closeDetail(true);
    showWorldView(true);
  });
  document.getElementById('toggleAllRoutes').addEventListener('click', () => {
    state.showAll = !state.showAll;
    writeScopePreference(state.showAll);
    updateScopeButton();
    updateMapEmphasis();
  });
  updateScopeButton();
  document.getElementById('closeDetail').addEventListener('click', () => closeDetail(false));

  // 固定故事面板统一处理时间轴、详情、对话和关闭按钮。
  document.getElementById('storyPanel').addEventListener('click', event => {
    const button = event.target.closest('[data-map-action]');
    if (!button) return;
    const { mapAction, char, year } = button.dataset;
    if (mapAction === 'close') closeStoryPanel(true);
    if (mapAction === 'event') showEvent(char, year);
    if (mapAction === 'details') {
      closeStoryPanel(false);
      selectChar(char, { eventYear: year });
    }
    if (mapAction === 'talk') location.href = '/dialogue?char=' + encodeURIComponent(char);
  });
}

function setMapPanelCollapsed(collapsed) {
  const panel = document.getElementById('mapPanel');
  const button = document.getElementById('toggleMapPanel');
  panel.classList.toggle('collapsed', collapsed);
  button.setAttribute('aria-expanded', String(!collapsed));
  button.setAttribute('aria-label', collapsed ? '展开人物面板' : '收起人物面板');
  button.title = collapsed ? '展开人物面板' : '收起人物面板';
}

// 「全部路线 / 只看本批」的偏好存在本地，刷新后沿用；隐私模式写不进去也不影响使用。
function readScopePreference() {
  try {
    return localStorage.getItem(SCOPE_KEY) === 'all';
  } catch (error) {
    return false;
  }
}

function writeScopePreference(showAll) {
  try {
    localStorage.setItem(SCOPE_KEY, showAll ? 'all' : 'batch');
  } catch (error) {
    // 存储不可用时退化为仅本次会话生效。
  }
}

function updateScopeButton() {
  const button = document.getElementById('toggleAllRoutes');
  if (!button) return;
  button.classList.toggle('active', state.showAll);
  button.setAttribute('aria-pressed', String(state.showAll));
  button.title = state.showAll
    ? '当前显示全部路线与节点，点击只看本批 5 条'
    : '当前只看本批 5 条路线与节点，点击显示全部';
}

function findCharacter(id) {
  return CHARACTERS.find(c => c.id === id);
}

// 人物头像统一读后端 /api/characters 的 avatar 字段（data/avatars.py 是唯一映射）；
// 没有头像的人继续用原来的姓氏色块，不会出现空白或破图。
function personMark(c) {
  if (c.avatar) {
    return `<span class="person-mark has-photo"><img src="${c.avatar}" alt=""></span>`;
  }
  return `<span class="person-mark" style="background:${ROUTE_COLOR}16;color:${ROUTE_COLOR}">${c.name[0]}</span>`;
}

function renderChips() {
  const wrap = document.getElementById('chips');
  const entries = window.PersonSearch.rank(CHARACTERS, state.query);

  document.getElementById('mapCount').textContent = entries.length === CHARACTERS.length
    ? `${CHARACTERS.length} 段人生`
    : `${entries.length} / ${CHARACTERS.length} 段人生`;
  wrap.innerHTML = '';

  if (!entries.length) {
    wrap.innerHTML = '<div class="character-empty">没有找到相符的人物。</div>';
    const clear = document.createElement('button');
    clear.type = 'button';
    clear.className = 'empty-act';
    clear.textContent = '清除搜索';
    clear.addEventListener('click', () => {
      const input = document.getElementById('characterSearch');
      if (input) input.value = '';
      state.query = '';
      renderChips();
    });
    wrap.firstElementChild.appendChild(clear);
    return;
  }

  entries.forEach(({ character: c, indirect, label }) => {
    const item = document.createElement('div');
    item.className = 'chip' + (state.current === c.id ? ' active' : '');
    item.dataset.id = c.id;

    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'chip-main';
    button.setAttribute('aria-label', `在地图上查看${c.name}的人生轨迹`);
    const indirectTag = indirect
      ? `<span class="chip-indirect" title="姓名未命中，按${label}匹配">间接命中</span>`
      : '';
    button.innerHTML = `${personMark(c)}
      <span class="chip-copy"><span class="nm">${c.name}</span><span class="ct">${indirectTag}${c.role}</span></span>
      <span class="stops">${c.locations.length} 地</span>`;
    button.addEventListener('click', () => {
      selectChar(c.id, { showDetail: false });
      const refreshed = wrap.querySelector(`[data-id="${c.id}"]`);
      if (refreshed) refreshed.classList.add('seal-pressed');
    });

    const enter = document.createElement('button');
    enter.type = 'button';
    enter.className = 'chip-enter';
    enter.setAttribute('aria-label', `查看${c.name}的人物简介`);
    enter.title = '进入人物简介';
    enter.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>';
    enter.addEventListener('click', () => selectChar(c.id));

    item.append(button, enter);
    wrap.appendChild(item);
  });
}

// 切换选中时只改高亮类，不重建整列人物卡片。
function updateChipActive() {
  document.querySelectorAll('#chips .chip').forEach(item => {
    item.classList.toggle('active', item.dataset.id === state.current);
  });
}

function selectChar(id, { move = true, eventYear = null, showDetail = true } = {}) {
  const c = findCharacter(id);
  if (!c) return;
  const changed = state.current !== id;
  if (changed) state.detailTab = 'turning';
  if (move) closeStoryPanel(false);
  if (move || changed) setMapPanelCollapsed(false);
  state.current = id;
  state.currentYear = eventYear ? String(eventYear) : null;
  updateChipActive();
  if (showDetail) renderDetail(c);
  updateMapEmphasis();
  if (changed || !state.journeyFrame) startJourney(c);

  if (move) {
    const markers = state.markers[id].map(item => item.marker);
    fitMarkers(markers, false);
  }
}

function fitMarkers(markers, immediately) {
  if (!markers.length) return;
  const mobile = window.innerWidth <= 680;
  const panelCollapsed = document.getElementById('mapPanel').classList.contains('collapsed');
  const detailOpen = document.getElementById('detail').classList.contains('show');
  const storyOpen = document.getElementById('storyPanel').classList.contains('show');
  const mobileBottom = !panelCollapsed && (detailOpen || storyOpen)
    ? Math.min(Math.round(window.innerHeight * 0.62) + 20, 580) : 40;
  const desktopRight = panelCollapsed ? 80 : (window.innerWidth <= 1100 ? 270 : 300);
  const avoid = mobile ? [84, 20, mobileBottom, 20] : [80, desktopRight, 80, 70];
  map.setFitView(markers, immediately, avoid, 6);
}

function renderDetail(c) {
  const keepStoryOpen = document.getElementById('storyPanel').classList.contains('show');
  document.getElementById('detail').classList.toggle('show', !keepStoryOpen);
  document.getElementById('mapPanel').classList.toggle('detail-open', !keepStoryOpen);
  const colorMark = document.getElementById('dColor');
  if (c.avatar) {
    colorMark.classList.add('is-photo');
    colorMark.innerHTML = `<img src="${c.avatar}" alt="">`;
    colorMark.style.background = 'transparent';
  } else {
    colorMark.classList.remove('is-photo');
    colorMark.replaceChildren();
    colorMark.style.background = ROUTE_COLOR;
  }
  document.getElementById('dName').textContent = c.name;
  document.getElementById('dRole').textContent = c.role;
  document.getElementById('dSummary').textContent = c.summary;
  const origin = [...c.locations].sort((a, b) => Number(a.year) - Number(b.year))[0];
  const stats = document.getElementById('dStats');
  const caption = document.createElement('span');
  caption.className = 'scroll-caption';
  caption.textContent = `${c.name} · 人生舆图`;
  const routeNote = document.createElement('span');
  routeNote.className = 'scroll-route';
  routeNote.textContent = `自${getLocationNames(origin).ancient}启程，循山河以读行藏。`;
  stats.replaceChildren(caption, routeNote);
  document.getElementById('dTPCount').textContent = c.turning_points.length;
  document.getElementById('dTLCount').textContent = c.timeline.length;
  document.getElementById('dSource').textContent = c.source;
  document.getElementById('dTalk').onclick = () => {
    location.href = '/dialogue?char=' + encodeURIComponent(c.id);
  };

  const eventLocation = state.currentYear ? getEventLocation(c, state.currentYear) : null;
  renderEventFocus(c, eventLocation);
  renderTimeline(c);
  renderTurningPoints(c);
  setDetailTab(state.detailTab);
}

function setDetailTab(tab) {
  state.detailTab = tab === 'timeline' ? 'timeline' : 'turning';
  const showTimeline = state.detailTab === 'timeline';
  const activePanel = showTimeline ? document.getElementById('dTL') : document.getElementById('dTP');
  document.getElementById('dTP').hidden = showTimeline;
  document.getElementById('dTL').hidden = !showTimeline;
  document.querySelectorAll('[data-detail-tab]').forEach(button => {
    const active = button.dataset.detailTab === state.detailTab;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', String(active));
  });
  activePanel.classList.remove('page-turn');
  void activePanel.offsetWidth;
  activePanel.classList.add('page-turn');
  document.getElementById('detailScroll').scrollTop = 0;
}

function renderEventFocus(c, location) {
  const panel = document.getElementById('dEvent');
  panel.hidden = !location;
  if (!location) return;

  const turningPoint = c.turning_points.find(point => point.year === location.year);
  document.getElementById('dEventYear').textContent = `${location.year} · 人生现场`;
  document.getElementById('dEventTitle').textContent = turningPoint ? turningPoint.title : location.name;
  document.getElementById('dEventDesc').textContent = turningPoint ? turningPoint.desc : location.note;
  document.getElementById('dEventTags').innerHTML = turningPoint
    ? `<span>${turningPoint.type}</span><span>${turningPoint.emotion}</span>`
    : `<span>${location.name}</span>`;
}

function renderTimeline(c) {
  const timeline = document.getElementById('dTL');
  timeline.innerHTML = '';
  c.timeline.forEach(event => {
    const location = getEventLocation(c, event.year);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tl-item' + (state.currentYear === String(event.year) ? ' active' : '');
    button.disabled = !location;
    button.title = !location
      ? '该节点暂无可靠地点信息'
      : (location.storyOnly ? '查看故事（无地图落点）' : `定位到${location.name}`);
    button.innerHTML = `<span class="tl-dot"></span><span class="tl-year">${event.year}</span><span class="tl-ev">${event.event}</span>`;
    if (location) button.addEventListener('click', () => showEvent(c.id, event.year));
    timeline.appendChild(button);
  });
}

function renderTurningPoints(c) {
  const list = document.getElementById('dTP');
  list.innerHTML = '';
  c.turning_points.forEach(point => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tp-item' + (state.currentYear === String(point.year) ? ' active' : '');
    button.innerHTML = `<span class="yr">${point.year}年</span>
      <span class="tt">${point.title}</span>
      <span class="em">${point.emotion} · ${point.type}</span>`;
    button.addEventListener('click', () => showEvent(c.id, point.year));
    list.appendChild(button);
  });
}

function getEventLocation(c, year) {
  const yearText = String(year);
  const point = c.turning_points.find(item => String(item.year) === yearText);
  if (point) {
    // 转折点只认数据层给出的 anchor_year；没有锚点就不拿它自己的坐标兜底。
    if (point.anchor_year === null || point.anchor_year === undefined) {
      return {
        name: '仅文字记录',
        year: point.year,
        note: '该转折点暂无可靠地图落点，点击只查看故事。',
        lat: null,
        lng: null,
        storyOnly: true,
      };
    }
    const candidates = c.locations.filter(item => String(item.year) === String(point.anchor_year));
    if (candidates.length) {
      let best = candidates[0];
      if (Number.isFinite(Number(point.lat)) && Number.isFinite(Number(point.lng))) {
        let bestGap = Infinity;
        candidates.forEach(location => {
          const gap = Math.abs(Number(point.lat) - Number(location.lat))
            + Math.abs(Number(point.lng) - Number(location.lng));
          if (gap < bestGap) {
            bestGap = gap;
            best = location;
          }
        });
      }
      return { ...best, year: point.year, anchor_year: point.anchor_year };
    }
  }
  return c.locations.find(item => String(item.year) === yearText) || null;
}

function closeStoryPanel(restoreDetail) {
  document.getElementById('storyPanel').classList.remove('show');
  document.getElementById('mapPanel').classList.remove('story-open');
  if (restoreDetail && state.current) {
    document.getElementById('detail').classList.add('show');
    document.getElementById('mapPanel').classList.add('detail-open');
  }
}

function showEvent(id, year) {
  const c = findCharacter(id);
  const location = c && getEventLocation(c, year);
  if (!location) return;
  selectChar(id, { move: false, eventYear: year });
  // 有可靠落点才移动地图；storyOnly 的转折点只展开故事面板。
  if (!location.storyOnly && Number.isFinite(Number(location.lat)) && Number.isFinite(Number(location.lng))) {
    map.setZoomAndCenter(Math.max(map.getZoom(), 5), [location.lng, location.lat], false, 650);
  }
  openStoryPanel(c, location);
}

function openStoryPanel(c, location) {
  const content = document.getElementById('storyContent');
  content.innerHTML = buildPopup(c, location);
  content.querySelector('.popup-scroll').scrollTop = 0;
  document.getElementById('storyPanel').classList.add('show');
  document.getElementById('detail').classList.remove('show');
  document.getElementById('mapPanel').classList.remove('detail-open');
  document.getElementById('mapPanel').classList.add('story-open');

  const active = content.querySelector('.popup-time-item.active');
  if (active) {
    const scroller = active.parentElement;
    scroller.scrollLeft = Math.max(0, active.offsetLeft - (scroller.clientWidth - active.clientWidth) / 2);
  }
}

function buildPopup(c, location) {
  const point = c.turning_points.find(item => String(item.year) === String(location.year));
  const navigableEvents = c.timeline.filter(event => getEventLocation(c, event.year));
  if (!navigableEvents.some(event => String(event.year) === String(location.year))) {
    navigableEvents.push({ year: location.year, event: location.name });
    navigableEvents.sort((a, b) => Number(a.year) - Number(b.year));
  }
  const eventIndex = navigableEvents.findIndex(event => String(event.year) === String(location.year));
  const previous = eventIndex > 0 ? navigableEvents[eventIndex - 1] : null;
  const next = eventIndex >= 0 && eventIndex < navigableEvents.length - 1
    ? navigableEvents[eventIndex + 1] : null;
  const progress = navigableEvents.length ? Math.round((eventIndex + 1) / navigableEvents.length * 100) : 0;
  const timeline = c.timeline.map(event => {
    const eventLocation = getEventLocation(c, event.year);
    const active = String(event.year) === String(location.year) ? ' active' : '';
    return `<button type="button" class="popup-time-item${active}" data-map-action="event"
      data-char="${c.id}" data-year="${event.year}" ${eventLocation ? '' : 'disabled'}>
      <i></i><span>${event.year}</span><small>${event.event}</small></button>`;
  }).join('');

  return `<div class="life-popup"><article class="popup-card">
    <div class="popup-scroll">
      <button type="button" class="popup-close" data-map-action="close" aria-label="关闭故事信息窗">×</button>
      <div class="popup-topline"><div class="popup-person">${c.avatar ? `<img class="popup-avatar" src="${c.avatar}" alt="">` : ''}<span style="color:${ROUTE_COLOR}">${c.name} · 人生现场</span></div><span>${location.year}</span></div>
      <div class="popup-progress"><span>第 ${eventIndex + 1} / ${navigableEvents.length} 站</span><div><i style="width:${progress}%"></i></div></div>
      <h3>${point ? point.title : location.name}</h3>
      <p class="popup-note">${point ? `${location.name} · ${location.note}` : location.note}</p>
      ${point ? `<div class="popup-turning"><b>${point.type} · ${point.emotion}</b><p>${point.desc}</p></div>` : ''}
      <div class="popup-section-title">在这段人生的时间轴上</div>
      <div class="popup-timeline">${timeline}</div>
    </div>
    <div class="popup-dock">
      <div class="popup-sequence">
        <button type="button" data-map-action="event" data-char="${c.id}" data-year="${previous ? previous.year : ''}" ${previous ? '' : 'disabled'}>← 上一站${previous ? ' · ' + previous.year : ''}</button>
        <button type="button" data-map-action="event" data-char="${c.id}" data-year="${next ? next.year : ''}" ${next ? '' : 'disabled'}>下一站${next ? ' · ' + next.year : ''} →</button>
      </div>
      <div class="popup-actions">
        <button type="button" class="popup-story" data-map-action="details" data-char="${c.id}" data-year="${location.year}">返回人物简介</button>
        <button type="button" class="popup-talk" data-map-action="talk" data-char="${c.id}">与 TA 对话 →</button>
      </div>
    </div>
  </article></div>`;
}

function getLocationNames(location) {
  const match = location.name.match(/^(.*?)[（(]\s*今\s*(.*?)\s*[）)]$/);
  return match
    ? { ancient: match[1], modern: match[2] }
    : { ancient: location.name, modern: '' };
}

function yearValue(year) {
  const text = String(year);
  const digits = parseInt(text.replace(/[^\d]/g, ''), 10);
  if (!digits) return null;
  return text.includes('前') ? -digits : digits;
}

// 每条转折点只跟随数据层给定的 anchor_year，不再用坐标或年份去猜。
function assignTurningPoints(c) {
  const locations = c.locations;
  const assignment = locations.map(() => []);
  const byYear = new Map();
  locations.forEach((location, index) => {
    const key = String(location.year);
    if (!byYear.has(key)) byYear.set(key, []);
    byYear.get(key).push(index);
  });
  (c.turning_points || []).forEach(point => {
    if (point.type !== '跌落' && point.type !== '归来') return;
    if (point.anchor_year === null || point.anchor_year === undefined) return;
    const candidates = byYear.get(String(point.anchor_year));
    if (!candidates || !candidates.length) return;
    let best = candidates[0];
    if (Number.isFinite(Number(point.lat)) && Number.isFinite(Number(point.lng))) {
      let bestGap = Infinity;
      candidates.forEach(index => {
        const location = locations[index];
        const gap = Math.abs(Number(point.lat) - Number(location.lat))
          + Math.abs(Number(point.lng) - Number(location.lng));
        if (gap < bestGap) {
          bestGap = gap;
          best = index;
        }
      });
    }
    assignment[best].push(point);
  });
  return assignment;
}

// 汇总每个人物的图标分配：同一坐标最多保留一个低谷、一个高光，避免重复绘制后叠成一团。
function getPhaseMap(c) {
  if (state.phaseCache[c.id]) return state.phaseCache[c.id];
  const locations = c.locations;
  const assignment = assignTurningPoints(c);
  const groups = new Map();
  locations.forEach((location, index) => {
    const key = `${Number(location.lat).toFixed(3)},${Number(location.lng).toFixed(3)}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(index);
  });

  const pick = (group, type) => {
    const candidates = group.filter(index => assignment[index].some(point => point.type === type));
    return candidates.length ? candidates[0] : null;
  };

  const map = new Map();
  groups.forEach(group => {
    const low = pick(group, '跌落');
    const high = pick(group, '归来');
    if (low !== null && high !== null) {
      if (low === high) {
        // 同一节点同时有低谷与高光时：同坐标还有别的站点就左右错开，
        // 没有的话把低谷挪到年份最近的另一站，保证两种标识都能出现。
        const other = group.find(index => index !== low);
        if (other !== undefined) {
          map.set(low, { phase: 'low', pair: 'left' });
          map.set(other, { phase: 'high', pair: 'right' });
        } else {
          map.set(low, { phase: 'high', pair: '' });
          const lowYear = yearValue((assignment[low].find(point => point.type === '跌落') || {}).year);
          let alt = -1;
          let altGap = Infinity;
          locations.forEach((location, index) => {
            if (index === low || lowYear === null) return;
            const gap = yearValue(location.year) === null ? Infinity : Math.abs(lowYear - yearValue(location.year));
            if (gap < altGap) {
              altGap = gap;
              alt = index;
            }
          });
          if (alt >= 0) map.set(alt, { phase: 'low', pair: '' });
        }
      } else {
        map.set(low, { phase: 'low', pair: 'left' });
        map.set(high, { phase: 'high', pair: 'right' });
      }
      return;
    }
    if (low !== null) map.set(low, { phase: 'low', pair: '' });
    else if (high !== null) map.set(high, { phase: 'high', pair: '' });
  });

  // 低点与高点所在的站点很近（如纽约与西奥兰治）时，两个图标会在屏幕上叠住，
  // 同样按东西方向左右错开，保持和同坐标双图标一致的观感。
  const near = (a, b) => Math.abs(Number(a.lat) - Number(b.lat)) <= 0.35
    && Math.abs(Number(a.lng) - Number(b.lng)) <= 0.35;
  const lows = [...map].filter(([, info]) => info.phase === 'low' && !info.pair).map(([index]) => index);
  const highs = [...map].filter(([, info]) => info.phase === 'high' && !info.pair).map(([index]) => index);
  lows.forEach(lowIndex => {
    const highIndex = highs.find(index => index !== lowIndex && near(locations[lowIndex], locations[index]));
    if (highIndex === undefined) return;
    const lowIsWest = Number(locations[lowIndex].lng) <= Number(locations[highIndex].lng);
    map.set(lowIndex, { phase: 'low', pair: lowIsWest ? 'left' : 'right' });
    map.set(highIndex, { phase: 'high', pair: lowIsWest ? 'right' : 'left' });
  });

  state.phaseCache[c.id] = map;
  return map;
}

// 当前聚焦到「人物路线」还是「路线上的某个节点」：节点取事件对应的落点，找不到就退回整条路线。
function focusedIndex(c) {
  if (!c || !state.currentYear) return -1;
  const location = getEventLocation(c, state.currentYear);
  if (!location || !Number.isFinite(Number(location.lat)) || !Number.isFinite(Number(location.lng))) return -1;
  return c.locations.findIndex(item => String(item.year) === String(location.year)
    && Number(item.lat) === Number(location.lat)
    && Number(item.lng) === Number(location.lng));
}

// 无关人物从地图上摘掉；选中人物时保留整条路线的全部节点，聚焦节点只改变强调、不隐藏；
// 无人选中时按显示范围保留当前批次（或全部）。
function applyMarkerVisibility(focus) {
  CHARACTERS.forEach(c => {
    state.markers[c.id].forEach(item => {
      const visible = focus ? focus.id === c.id : (state.showAll || state.batchIds.has(c.id));
      if (item.visible === visible) return;
      item.visible = visible;
      if (visible) item.marker.show();
      else item.marker.hide();
    });
  });
}

function styleMarkerItem(item, { selected, current, info, muted }) {
  const size = current ? 20 : (selected ? 16 : 12);
  const content = item.marker.getContent();
  if (content && content.classList) {
    content.style.width = `${size}px`;
    content.style.height = `${size}px`;
    content.style.background = info && info.phase === 'low' ? '' : ROUTE_COLOR;
    content.style.color = ROUTE_COLOR;
    content.classList.toggle('selected', selected);
    content.classList.toggle('current', current);
    content.classList.toggle('node-muted', Boolean(muted));
    content.classList.toggle('low', Boolean(info && info.phase === 'low'));
    content.classList.toggle('high', Boolean(info && info.phase === 'high'));
    content.classList.toggle('pair-left', Boolean(info && info.pair === 'left'));
    content.classList.toggle('pair-right', Boolean(info && info.pair === 'right'));
  }
  item.marker.setOffset(new AMap.Pixel(-size / 2, -size / 2));
}

function updateMapEmphasis() {
  const c = findCharacter(state.current);
  const focus = c ? { id: c.id, index: focusedIndex(c) } : null;
  // 批次集合要在判断节点显隐前算好：未选中时只显示当前批次的路线与节点。
  if (!focus) ensureBatch();
  applyMarkerVisibility(focus);

  // 只改动真正需要变样的人物：上一次被选中的人物复位，当前人物高亮。
  if (state.styledChar && state.styledChar !== state.current) {
    const previous = findCharacter(state.styledChar);
    if (previous) {
      state.markers[previous.id].forEach(item => styleMarkerItem(item, { selected: false, current: false, info: null, muted: false }));
    }
  }
  if (c) {
    const phaseMap = getPhaseMap(c);
    state.markers[c.id].forEach((item, index) => {
      styleMarkerItem(item, {
        selected: true,
        current: focus.index === index,
        muted: focus.index >= 0 && focus.index !== index,
        info: phaseMap.get(index) || null,
      });
    });
  }
  state.styledChar = c ? c.id : null;

  const showAnnotations = !state.current && window.innerWidth > 680;
  state.marginalia.forEach(({ content }) => content.classList.toggle('visible', showAnnotations));
  const credit = document.getElementById('mapCredit');
  if (credit) credit.classList.toggle('visible', showAnnotations);
  refreshRouteLayer();
}

// 轨迹层的调度入口：静态底按需重画，流动层交给动画循环（未选中时只动 5 条一批）。
function refreshRouteLayer() {
  if (!map) return;
  if (!state.current) {
    ensureBatch();
    if (!state.gesturing) drawStaticRoutes();
  } else if (!state.gesturing) {
    // 选中人物时静态底不再需要，清空即可。
    prepareCanvas('flowCanvas');
  }
  if (!state.journeyFrame) {
    state.lastFrame = performance.now();
    state.journeyFrame = requestAnimationFrame(animateJourney);
  }
}

// 未选中人物时只让一小批路线参与流动，其余保持静态；批次按搜索结果顺序切分。
function ensureBatch() {
  const signature = `q:${state.query}`;
  if (signature !== state.batchSignature) {
    state.batchSignature = signature;
    state.batchList = window.PersonSearch.rank(CHARACTERS, state.query)
      .map(entry => entry.character)
      .filter(c => c.locations.length >= 2);
    state.batchIndex = 0;
    state.batchElapsed = 0;
  }
  const list = state.batchList;
  state.batchCount = Math.max(1, Math.ceil(list.length / BATCH_SIZE));
  if (state.batchIndex >= state.batchCount) state.batchIndex = 0;
  const from = state.batchIndex * BATCH_SIZE;
  state.batchIds = new Set(list.slice(from, from + BATCH_SIZE).map(c => c.id));
}

function prepareCanvas(id) {
  const canvas = document.getElementById(id);
  if (!canvas) return null;
  const ratio = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (!width || !height) return null;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
  }
  const context = canvas.getContext('2d');
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, width, height);
  return context;
}

// 静态底：只在「全部路线」模式下绘制当前批次之外的路线；
// 只看本批时这层留空，避免上百条静态虚线盖住流动亮段。
function drawStaticRoutes() {
  const context = prepareCanvas('flowCanvas');
  if (!context || state.current || !state.showAll) return;
  CHARACTERS.forEach(item => {
    if (state.batchIds.has(item.id)) return;
    drawFlowLine(context, getRoutePixels(item), 0, false, routeColor());
  });
}

// 流动层：每帧只清空并描当前批次（最多 5 条），其余路线不参与逐帧绘制。
function drawBatchFlow(now) {
  const context = prepareCanvas('flowActive');
  if (!context) return;
  const from = state.batchIndex * BATCH_SIZE;
  state.batchList.slice(from, from + BATCH_SIZE).forEach(item => {
    drawFlowLine(context, getRoutePixels(item), now, false, routeColor());
  });
}

function startJourney() {
  stopJourney();
  state.journeyDistance = 0;
  state.journeyPauseUntil = 0;
  state.flowTime = 0;
  state.lastFrame = performance.now();
  const c = findCharacter(state.current);
  // 只看单个节点时路线被截断，行者无处可走，直接收起。
  const showTraveler = Boolean(c) && focusedIndex(c) < 0;
  document.getElementById('traveler').classList.toggle('show', showTraveler);
  refreshRouteLayer();
}

function stopJourney() {
  if (state.journeyFrame) cancelAnimationFrame(state.journeyFrame);
  state.journeyFrame = null;
  ['flowCanvas', 'flowActive'].forEach(id => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    const context = canvas.getContext('2d');
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, canvas.width, canvas.height);
  });
  document.getElementById('traveler').classList.remove('show');
}

function animateJourney(now) {
  state.journeyFrame = requestAnimationFrame(animateJourney);
  // 全览模式下手势期间画布已收起，跳过绘制；其余情况继续跟随地图。
  if (state.gesturing && !state.current && state.showAll) return;
  const elapsed = now - state.lastFrame;
  // 30fps 足够表现虚线流动，比逐帧重绘省一半开销。
  if (elapsed < 33) return;
  const delta = Math.min(elapsed / 1000, 0.08);
  state.lastFrame = now;

  const c = findCharacter(state.current);
  if (!c) {
    // 未选中人物：累计播放时长，满 3 秒换下一批（拖动时也继续，delta 有上限不会跳批）。
    state.batchElapsed += delta;
    if (state.batchElapsed >= BATCH_SECONDS) {
      state.batchElapsed %= BATCH_SECONDS;
      state.batchIndex = (state.batchIndex + 1) % state.batchCount;
      ensureBatch();
      // 换批时同步替换显示的节点，路线与节点始终属于同一批人。
      applyMarkerVisibility(null);
      drawStaticRoutes();
    }
    state.flowTime += delta * 1000;
    drawBatchFlow(state.flowTime);
    return;
  }

  const focusIndex = focusedIndex(c);
  // 每帧只投影一次，行者与虚线共用同一份像素坐标。
  const points = getRoutePixels(c);
  if (focusIndex < 0) moveTraveler(points, delta, now);
  else document.getElementById('traveler').style.opacity = '0';
  // 行者在节点上停顿只影响它自己的行进距离，流动相位照常推进。
  state.flowTime += delta * 1000;
  drawRouteLayer(state.flowTime, points);
}

function getRoutePixels(c) {
  return [...c.locations]
    .sort((a, b) => Number(a.year) - Number(b.year))
    .map(location => {
      const pixel = map.lngLatToContainer([location.lng, location.lat]);
      return { x: pixel.getX(), y: pixel.getY(), year: location.year };
    });
}

// 流动层上的选中路线：始终绘制整条路线；聚焦节点只改变节点强调，不再截断线路。
function drawRouteLayer(now, points) {
  const context = prepareCanvas('flowActive');
  if (!context) return;
  const c = findCharacter(state.current);
  if (!c) return;

  const route = points || getRoutePixels(c);
  drawFlowLine(context, route, now, true, routeColor());
}

// 每条路线自己的描边色：线条与箭头共用同一个值，箭头不再单独写死颜色。
// 目前两个地图页的路线都用朱砂色统一描边；若以后按人物区分路线颜色，改这里即可。
function routeColor() {
  return ROUTE_COLOR;
}

// 流动箭头的间距、速度与大小：选中路线时更醒目，批次展示时更收敛。
const ARROW_STYLE = {
  selected: { gap: 46, speed: 26, size: 5.2, alpha: 0.98 },
  batch: { gap: 58, speed: 18, size: 3.4, alpha: 0.4 },
};

// 沿路线顺序方向画流动箭头：位置随时间向前推进，朝向取当前线段的行进方向。
function drawFlowArrows(context, points, now, selected, color) {
  const segments = [];
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const from = points[index - 1];
    const to = points[index];
    const length = Math.hypot(to.x - from.x, to.y - from.y);
    if (length > 0) segments.push({ from, to, length });
    total += length;
  }
  if (!segments.length || total <= 0) return;

  const style = selected ? ARROW_STYLE.selected : ARROW_STYLE.batch;
  const phase = (now / 1000 * style.speed) % style.gap;
  context.save();
  context.fillStyle = color;
  context.globalAlpha = style.alpha;
  for (let distance = phase; distance < total; distance += style.gap) {
    let remaining = distance;
    let segment = segments[segments.length - 1];
    for (const candidate of segments) {
      if (remaining <= candidate.length) {
        segment = candidate;
        break;
      }
      remaining -= candidate.length;
    }
    const ratio = Math.min(remaining / segment.length, 1);
    const x = segment.from.x + (segment.to.x - segment.from.x) * ratio;
    const y = segment.from.y + (segment.to.y - segment.from.y) * ratio;
    const angle = Math.atan2(segment.to.y - segment.from.y, segment.to.x - segment.from.x);
    context.save();
    context.translate(x, y);
    context.rotate(angle);
    context.beginPath();
    context.moveTo(style.size, 0);
    context.lineTo(-style.size * 0.85, style.size * 0.72);
    context.lineTo(-style.size * 0.85, -style.size * 0.72);
    context.closePath();
    context.fill();
    context.restore();
  }
  context.restore();
}

function drawFlowLine(context, points, now, selected, color) {
  if (points.length < 2) return;
  context.save();
  context.beginPath();
  context.moveTo(points[0].x, points[0].y);
  points.slice(1).forEach(point => context.lineTo(point.x, point.y));
  context.strokeStyle = color;
  context.lineCap = 'round';
  context.lineJoin = 'round';

  context.globalAlpha = selected ? 0.98 : 0.35;
  context.setLineDash([9, 11]);
  context.lineDashOffset = -((now / 42) % 20);
  context.lineWidth = selected ? 2.6 : 1.2;
  context.stroke();
  context.restore();

  // 静态底（now 为 0）不画箭头，避免箭头停在原地与流动层打架。
  if (now) drawFlowArrows(context, points, now, selected, color);
}

function moveTraveler(points, delta, now) {
  const traveler = document.getElementById('traveler');
  if (points.length < 2) {
    traveler.style.opacity = '0';
    return;
  }
  const segments = [];
  const nodeDistances = [0];
  let total = 0;
  for (let index = 1; index < points.length; index += 1) {
    const from = points[index - 1];
    const to = points[index];
    const length = Math.hypot(to.x - from.x, to.y - from.y);
    if (length > 0) segments.push({ from, to, length });
    total += length;
    nodeDistances.push(total);
  }
  if (!total) {
    traveler.style.opacity = '0';
    return;
  }

  const resting = now < state.journeyPauseUntil;
  traveler.classList.toggle('resting', resting);
  let nextDistance = state.journeyDistance;
  if (!resting) {
    nextDistance += delta * 48;
    const c = findCharacter(state.current);
    const turningYears = new Set((c ? c.turning_points : []).map(point => String(point.year)));
    const stop = nodeDistances.find((distance, index) => index > 0
      && turningYears.has(String(points[index].year))
      && distance > state.journeyDistance + 0.01
      && distance <= nextDistance);
    if (stop !== undefined) {
      nextDistance = stop;
      state.journeyPauseUntil = now + 1500;
      traveler.classList.add('resting');
    } else {
      state.journeyPauseUntil = 0;
    }
  }
  state.journeyDistance = nextDistance > total ? nextDistance % total : nextDistance;

  let remaining = state.journeyDistance;
  let segment = segments[segments.length - 1];
  for (const candidate of segments) {
    if (remaining <= candidate.length) {
      segment = candidate;
      break;
    }
    remaining -= candidate.length;
  }
  const progress = Math.min(remaining / segment.length, 1);
  const x = segment.from.x + (segment.to.x - segment.from.x) * progress;
  const y = segment.from.y + (segment.to.y - segment.from.y) * progress;
  // 用 transform 平移，避免每帧改 left/top 触发布局。
  traveler.style.transform = `translate3d(${x}px, ${y}px, 0) translate(-50%, -38px)`;
  const container = map.getContainer();
  traveler.style.opacity = x > -40 && x < container.clientWidth + 40
    && y > -40 && y < container.clientHeight + 40 ? '1' : '0';
}

function showWorldView(animated) {
  if (!state.allMarkers.length) return;
  map.setFitView(state.allMarkers, !animated, [70, 70, 70, 70], 4);
}

function closeDetail(clearSelection) {
  if (clearSelection) {
    state.current = null;
    state.currentYear = null;
    updateChipActive();
    updateMapEmphasis();
    startJourney();
  }
  document.getElementById('detail').classList.remove('show');
  document.getElementById('mapPanel').classList.remove('detail-open');
  closeStoryPanel(false);
}

init();
