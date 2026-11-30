/* 心迹回声 · 3D 地球视图（MapLibre GL JS v5 · 本地矢量，无瓦片、无 Key）
 * ---------------------------------------------------------------
 * 和 /map 共用同一份离线 GeoJSON 与人物数据，区别只在渲染引擎：
 *   /map    Leaflet，平面的精细地图（市界、水系、景点、回放）
 *   /globe  MapLibre，可旋转倾斜的 3D 地球（看大跨度航线最直观）
 * 这里不使用任何栅格瓦片，地球表面由陆地/省界/水系多边形直接绘制。
 */

const GEO_URL = {
  world: '/static/vendor/geo/world.geojson',
  china: '/static/vendor/geo/china_province_full.geojson',
  cities: '/static/vendor/geo/china_cities.geojson',
  rivers: '/static/vendor/geo/rivers.geojson',
  lakes: '/static/vendor/geo/lakes.geojson',
  labels: '/static/vendor/geo/labels.json',
};

const ROUTE_COLOR = '#d63b27';
// 无人选中时同时流动的路线数量与换批间隔。
const BATCH_SIZE = 5;
const BATCH_SECONDS = 3;
// 路线显示范围：batch = 只看当前批次，all = 全部路线与节点；与平面地图共用同一个偏好。
const SCOPE_KEY = 'xji.mapScope';
// 路线与节点合并成少量图层后，聚焦只需改这几个图层的 filter / paint。
const CHAR_LAYER = {
  route: 'route-line',
  loc: 'loc-dot',
  link: 'node-link',
  flow: 'route-flow-line',
  arrow: 'route-flow-arrow',
  spots: 'spots',
  spotFill: 'spot-areas-fill',
  spotLine: 'spot-areas-line',
};

// 路线流动：选中人物时用几段亮线沿路线按时间顺序向前移动（虚线本身保持静态）。
// 未选中时不启动动画，避免上百条线同时流动拖慢地球。
const FLOW_PACKETS = 4;      // 同时前进的亮段数量
const FLOW_CYCLE = 6000;     // 亮段走完整条路线的时间（毫秒）
const FLOW_PACKET = 0.055;   // 单个亮段占全程的比例
// 路线箭头：每个箭头咬在一条流动亮段的前端，位置与朝向都由该亮段的起点推导。
const FLOW_ARROW_IMAGE = 'route-flow-arrow';
const GLOBE_PALETTES = {
  light: {
    ocean: '#e5dcc8', land: '#f2ead9', landEdge: '#a89476', province: '#b8a586',
    city: '#c4b394', river: '#7e9ea0', lake: '#d8e2dc', lakeEdge: '#93aaa2',
    sky: '#e5dcc8', horizon: '#f3eddf', fog: '#f3eddf',
  },
  dark: {
    ocean: '#111917', land: '#242a25', landEdge: '#596256', province: '#4b554a',
    city: '#3e4840', river: '#547d78', lake: '#182523', lakeEdge: '#3e625c',
    sky: '#101614', horizon: '#1c2420', fog: '#111715',
  },
};

function globePalette() {
  return GLOBE_PALETTES[document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'];
}

let CHARACTERS = [];
let map = null;
let selected = null;
let spinning = false;
let spinTimer = null;

const state = {
  spots: null,
  locations: null,
  mode: 'vector',
  labels: null,
  flowSource: null,
  flowFrame: null,
  flowChar: null,
  // 选中路线上的某个节点时记下它，null 表示停在「整条路线」这一层。
  focusNode: null,
  // 未选中人物时的批次流动：一次 5 条，每 3 秒换下一批。
  flowBatch: false,
  batchList: [],
  batchRoutes: [],
  batchChars: [],
  batchIndex: 0,
  batchCount: 1,
  batchElapsed: 0,
  batchPhase: 0,
  lastFlowFrame: 0,
  lastFlowDraw: 0,
  showAll: false,
  // 人物搜索：与平面地图同一套字段与匹配方式。
  query: '',
};

/* ------------------------------ 启动 ------------------------------ */

async function init() {
  const [characters, world, china, cities, rivers, lakes, labels] = await Promise.all([
    fetchJSON('/api/characters'),
    fetchJSON(GEO_URL.world),
    fetchJSON(GEO_URL.china),
    fetchJSON(GEO_URL.cities),
    fetchJSON(GEO_URL.rivers),
    fetchJSON(GEO_URL.lakes),
    fetchJSON(GEO_URL.labels).catch(() => ({ countries: [], cities: [] })),
  ]);
  CHARACTERS = characters;
  state.showAll = readScopePreference();

  map = new maplibregl.Map({
    container: 'globe',
    style: buildStyle({ world, china, cities, rivers, lakes }),
    center: [80, 25],
    zoom: 1.2,
    attributionControl: false,
  });
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right');
  map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
  // 球体投影已在 style 的 projection 字段声明，这里不再重复调用 setProjection

  state.labels = labels;
  map.on('load', () => {
    addEarthTexture();
    addPlaceLabels();
    addCharacterLayers();
    renderChips();
    bindUi();
    applyMode();
    applyGlobeTheme();
    const preselected = new URLSearchParams(location.search).get('char');
    if (preselected) selectChar(preselected, true);
    else {
      fitAll(true);
      // 先套用显示范围（默认只看本批）再启动批次流动。
      applyFocus();
    }
  });

  map.on('error', (event) => console.error('[globe]', event && event.error));
  document.getElementById('globeLoading').hidden = true;
}

/* --------------------------- 主题配色 --------------------------- */

function applyGlobeTheme() {
  if (!map || !map.getLayer('land')) return;
  const p = globePalette();
  const set = (layer, prop, value) => {
    if (map.getLayer(layer)) map.setPaintProperty(layer, prop, value);
  };
  set('ocean', 'background-color', p.ocean);
  set('land', 'fill-color', p.land);
  set('land-edge', 'line-color', p.landEdge);
  set('lakes', 'fill-color', p.lake);
  set('lakes', 'fill-outline-color', p.lakeEdge);
  set('rivers', 'line-color', p.river);
  set('province', 'line-color', p.province);
  set('city', 'line-color', p.city);
  if (typeof map.setSky === 'function') map.setSky(buildSky(p));
}

// 主题切换后底色变化，重新套一次聚焦状态（没有压暗预混色需要重算）。
window.addEventListener('themechange', () => {
  applyGlobeTheme();
  if (map && map.getLayer(CHAR_LAYER.spots)) applyFocus();
});

/* ------------------------ 贴图与地名标注 ------------------------ */

const TEXTURE_URL = '/static/vendor/geo/earth.jpg';

function addEarthTexture() {
  map.addSource('earth-image', {
    type: 'image',
    url: TEXTURE_URL,
    coordinates: [[-180, 85.0511], [180, 85.0511], [180, -85.0511], [-180, -85.0511]],
  });
  map.addLayer({
    id: 'earth-raster',
    type: 'raster',
    source: 'earth-image',
    paint: { 'raster-opacity': 0, 'raster-fade-duration': 0 },
  }, 'land');
}

function addPlaceLabels() {
  const data = state.labels || {};
  const add = (item, kind) => {
    const el = document.createElement('span');
    el.className = kind === 'city' ? 'globe-label globe-city' : 'globe-label globe-country';
    el.textContent = item.n;
    new maplibregl.Marker({ element: el, anchor: 'center' })
      .setLngLat([item.x, item.y])
      .setOpacity(1, 0)          // 转到地球背面的标注自动隐藏
      .addTo(map);
  };
  (data.countries || []).filter((i) => Number(i.t) === 1).forEach((i) => add(i, 'country'));
  (data.cities || []).filter((i) => Number(i.t) === 1).forEach((i) => add(i, 'city'));
}

function applyMode() {
  const texture = state.mode === 'texture';
  if (!map.getLayer('earth-raster')) return;
  map.setPaintProperty('earth-raster', 'raster-opacity', texture ? 1 : 0);
  map.setPaintProperty('land', 'fill-opacity', texture ? 0 : 1);
  map.setPaintProperty('land-edge', 'line-opacity', texture ? 0.18 : 1);
  document.body.classList.toggle('mode-texture', texture);
  document.querySelectorAll('#globeMode button').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mode === state.mode);
  });
}

async function fetchJSON(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(url + ' → HTTP ' + response.status);
  return response.json();
}

/* --------------------------- 底图 style --------------------------- */

function buildSky(p) {
  return {
    'sky-color': p.sky,
    'sky-horizon-blend': 0.6,
    'horizon-color': p.horizon,
    'horizon-fog-blend': 0.5,
    'fog-color': p.fog,
    'fog-ground-blend': 0.6,
    'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 0, 1, 6, 0.6, 9, 0],
  };
}

function buildStyle(geo) {
  const p = globePalette();
  return {
    version: 8,
    name: 'xji-offline',
    projection: { type: 'globe' },
    sky: buildSky(p),
    sources: {
      world: { type: 'geojson', data: geo.world },
      china: { type: 'geojson', data: geo.china },
      cities: { type: 'geojson', data: geo.cities },
      rivers: { type: 'geojson', data: geo.rivers },
      lakes: { type: 'geojson', data: geo.lakes },
    },
    layers: [
      { id: 'ocean', type: 'background', paint: { 'background-color': p.ocean } },
      {
        id: 'land',
        type: 'fill',
        source: 'world',
        paint: { 'fill-color': p.land, 'fill-opacity': 1 },
      },
      {
        id: 'land-edge',
        type: 'line',
        source: 'world',
        paint: { 'line-color': p.landEdge, 'line-width': 0.6 },
      },
      {
        id: 'lakes',
        type: 'fill',
        source: 'lakes',
        paint: { 'fill-color': p.lake, 'fill-outline-color': p.lakeEdge },
      },
      {
        id: 'rivers',
        type: 'line',
        source: 'rivers',
        paint: { 'line-color': p.river, 'line-width': 0.8, 'line-opacity': 0.75 },
      },
      {
        id: 'province',
        type: 'line',
        source: 'china',
        paint: { 'line-color': p.province, 'line-width': 0.7, 'line-opacity': 0.85 },
      },
      {
        id: 'city',
        type: 'line',
        source: 'cities',
        minzoom: 4,
        paint: { 'line-color': p.city, 'line-width': 0.5, 'line-opacity': 0.55 },
      },
    ],
  };
}

/* --------------------------- 人物图层 --------------------------- */

function addCharacterLayers() {
  // 所有人物合并成两个 GeoJSON 源、两个图层：原来一人一套源/图层（共 358 个图层），
  // 现在每帧只需处理两个图层，选中时也只改一次 filter。
  const routeFeatures = [];
  const locFeatures = [];
  CHARACTERS.forEach((c) => {
    routeFeatures.push({
      type: 'Feature',
      properties: { char: c.id },
      geometry: { type: 'LineString', coordinates: c.locations.map((l) => [l.lng, l.lat]) },
    });
    c.locations.forEach((l, index) => {
      locFeatures.push({
        type: 'Feature',
        properties: { char: c.id, idx: index, name: l.name, year: l.year },
        geometry: { type: 'Point', coordinates: [l.lng, l.lat] },
      });
    });
  });

  map.addSource('routes', { type: 'geojson', data: { type: 'FeatureCollection', features: routeFeatures } });
  map.addSource('locs', { type: 'geojson', data: { type: 'FeatureCollection', features: locFeatures } });

  map.addLayer({
    id: CHAR_LAYER.route,
    type: 'line',
    source: 'routes',
    paint: {
      'line-color': ROUTE_COLOR,
      'line-width': 1.6,
      'line-opacity': 0.45,
      'line-dasharray': [2, 2],
    },
  });

  map.addLayer({
    id: CHAR_LAYER.loc,
    type: 'circle',
    source: 'locs',
    paint: {
      'circle-radius': 3,
      'circle-color': ROUTE_COLOR,
      'circle-stroke-width': 1,
      'circle-stroke-color': '#ffffff',
      'circle-opacity': 0.9,
    },
  });

  // 节点聚焦时整条路线收起，只在这层上画该节点前后两段连线。
  map.addSource('node-link', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({
    id: CHAR_LAYER.link,
    type: 'line',
    source: 'node-link',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: {
      'line-color': ROUTE_COLOR,
      'line-width': 2.6,
      'line-opacity': 0.95,
    },
  });

  // 流动亮段与箭头共用同一个 GeoJSON 源：每次只发一次 setData，
  // 两者由同一次 worker 更新落地，不会因为两个源的处理先后差出一帧。
  map.addSource('route-flow', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({
    id: CHAR_LAYER.flow,
    type: 'line',
    source: 'route-flow',
    filter: ['==', ['get', 'kind'], 'flow'],
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: {
      'line-color': ROUTE_COLOR,
      'line-width': 2.8,
      'line-opacity': 1,
    },
  });
  state.flowSource = 'route-flow';

  // 流动箭头层：SDF 贴图 + icon-color，颜色由每条路线自己的颜色字段提供。
  addFlowArrowImage();
  map.addLayer({
    id: CHAR_LAYER.arrow,
    type: 'symbol',
    source: 'route-flow',
    filter: ['==', ['get', 'kind'], 'arrow'],
    layout: {
      'icon-image': FLOW_ARROW_IMAGE,
      'icon-size': 0.38,
      // 以箭头尖端为锚点，箭头主体落在亮段上、尖端正好顶住亮段前端。
      'icon-anchor': 'top',
      'icon-rotate': ['get', 'angle'],
      'icon-rotation-alignment': 'viewport',
      'icon-allow-overlap': true,
      'icon-ignore-placement': true,
      'icon-padding': 0,
    },
    paint: {
      'icon-color': ['get', 'color'],
      'icon-opacity': 0.95,
    },
  });

  // 景点：一个点源，按颜色字段渲染
  const spotFeatures = [];
  const spotAreas = [];
  CHARACTERS.forEach((c) => {
    (c.spots || []).forEach((spot) => {
      spotFeatures.push({
        type: 'Feature',
        properties: { name: spot.name, color: ROUTE_COLOR, char: c.id, radius: spot.radius || 0 },
        geometry: { type: 'Point', coordinates: [spot.lng, spot.lat] },
      });
      if (spot.radius) {
        const ring = circleRing(spot.lng, spot.lat, spot.radius);
        spotAreas.push({
          type: 'Feature',
          properties: { color: ROUTE_COLOR, char: c.id },
          geometry: { type: 'Polygon', coordinates: [ring] },
        });
      }
    });
  });

  map.addSource('spots', { type: 'geojson', data: { type: 'FeatureCollection', features: spotFeatures } });
  map.addSource('spot-areas', { type: 'geojson', data: { type: 'FeatureCollection', features: spotAreas } });

  map.addLayer({
    id: CHAR_LAYER.spotFill,
    type: 'fill',
    source: 'spot-areas',
    paint: { 'fill-color': ['get', 'color'], 'fill-opacity': 0.12 },
  });
  map.addLayer({
    id: CHAR_LAYER.spotLine,
    type: 'line',
    source: 'spot-areas',
    paint: { 'line-color': ['get', 'color'], 'line-width': 0.8, 'line-opacity': 0.5 },
  });
  map.addLayer({
    id: CHAR_LAYER.spots,
    type: 'circle',
    source: 'spots',
    paint: {
      'circle-radius': 2.6,
      'circle-color': ['get', 'color'],
      'circle-stroke-width': 0.8,
      'circle-stroke-color': 'rgba(255,255,255,.85)',
    },
  });

  map.on('click', CHAR_LAYER.loc, (event) => {
    const feature = event.features && event.features[0];
    if (!feature) return;
    focusNode(feature.properties.char, Number(feature.properties.idx));
  });
  map.on('click', CHAR_LAYER.spots, (event) => {
    const feature = event.features && event.features[0];
    if (!feature) return;
    const charId = feature.properties.char;
    selectChar(charId, false);
    openSpotCard(charId, feature.properties.name);
  });
  map.on('mouseenter', CHAR_LAYER.loc, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', CHAR_LAYER.loc, () => { map.getCanvas().style.cursor = ''; });
  map.on('mouseenter', CHAR_LAYER.spots, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', CHAR_LAYER.spots, () => { map.getCanvas().style.cursor = ''; });
}

// 生成一个近似的圆形范围（景点示意范围）
function circleRing(lng, lat, radiusKm) {
  const points = 48;
  const ring = [];
  const latDelta = radiusKm / 111;
  const lngDelta = radiusKm / (111 * Math.cos((lat * Math.PI) / 180) || 1);
  for (let i = 0; i <= points; i += 1) {
    const angle = (i / points) * Math.PI * 2;
    ring.push([lng + lngDelta * Math.cos(angle), lat + latDelta * Math.sin(angle)]);
  }
  return ring;
}

// 生成一枚朝正北的箭头 SDF 贴图：配合 icon-color 就能按每条路线的颜色上色。
// MapLibre 的 SDF 贴图以 0.75 为边缘，1 像素约对应 1/8 个色阶。
function addFlowArrowImage() {
  if (map.hasImage(FLOW_ARROW_IMAGE)) return;
  const size = 32;
  const verts = [[16, 3], [27, 27], [16, 20.5], [5, 27]];
  const inside = (x, y) => {
    let hit = false;
    for (let i = 0, j = verts.length - 1; i < verts.length; j = i, i += 1) {
      const [xi, yi] = verts[i];
      const [xj, yj] = verts[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  };
  const edgeDistance = (x, y, [ax, ay], [bx, by]) => {
    const dx = bx - ax;
    const dy = by - ay;
    const lengthSq = dx * dx + dy * dy;
    const t = lengthSq ? Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / lengthSq)) : 0;
    return Math.hypot(x - (ax + dx * t), y - (ay + dy * t));
  };

  const data = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const px = x + 0.5;
      const py = y + 0.5;
      let distance = Infinity;
      for (let i = 0; i < verts.length; i += 1) {
        distance = Math.min(distance, edgeDistance(px, py, verts[i], verts[(i + 1) % verts.length]));
      }
      const signed = inside(px, py) ? distance : -distance;
      const value = Math.max(0, Math.min(1, 0.75 + signed / 8)) * 255;
      const index = (y * size + x) * 4;
      data[index] = 255;
      data[index + 1] = 255;
      data[index + 2] = 255;
      data[index + 3] = value;
    }
  }
  map.addImage(FLOW_ARROW_IMAGE, { width: size, height: size, data }, { sdf: true });
}

/* --------------------------- 人物选择 --------------------------- */

// 头像统一取 /api/characters 的 avatar 字段（映射在 data/avatars.py），缺字段时退回姓氏色块。
function globePersonMark(c) {
  if (c.avatar) {
    return `<span class="person-mark has-photo"><img src="${escapeHtml(c.avatar)}" alt=""></span>`;
  }
  return `<span class="person-mark" style="color:${c.color};background:${c.color}18">${escapeHtml(c.name.slice(0, 1))}</span>`;
}

function renderChips() {
  const wrap = document.getElementById('globeChips');
  // 与平面地图共用 PersonSearch：姓名层优先、按相关度排序，姓名无结果时才降级到次级字段。
  const entries = window.PersonSearch.rank(CHARACTERS, state.query);
  wrap.innerHTML = '';

  entries.forEach(({ character: c, indirect, label }) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'chip' + (c.id === selected ? ' active' : '');
    button.dataset.id = c.id;
    const tag = indirect
      ? `<span class="chip-indirect" title="姓名未命中，按${escapeHtml(label)}匹配">间接命中</span>`
      : '';
    button.innerHTML = `${globePersonMark(c)}
      <span class="chip-copy"><span class="nm">${escapeHtml(c.name)}</span><span class="ct">${tag}${escapeHtml(c.role)}</span></span>
      <span class="stops">${c.locations.length} 地</span>`;
    button.addEventListener('click', () => selectChar(c.id, true));
    wrap.appendChild(button);
  });

  const empty = document.createElement('div');
  empty.id = 'globeEmpty';
  empty.className = 'character-empty';
  empty.hidden = entries.length > 0;
  empty.textContent = '没有找到相符的人物。';
  if (!entries.length && state.query) {
    const clear = document.createElement('button');
    clear.type = 'button';
    clear.className = 'empty-act';
    clear.textContent = '清除搜索';
    clear.addEventListener('click', () => {
      const input = document.getElementById('globeSearch');
      if (input) input.value = '';
      state.query = '';
      renderChips();
    });
    empty.appendChild(clear);
  }
  wrap.appendChild(empty);

  const count = document.getElementById('globeCount');
  if (count) {
    count.textContent = state.query ? `${entries.length} / ${CHARACTERS.length} 位` : `${CHARACTERS.length} 位`;
  }
}

function selectChar(id, fly) {
  const c = CHARACTERS.find((item) => item.id === id);
  if (!c) return;
  selected = id;
  state.focusNode = null;
  renderChips();
  applyFocus();
  showInfo(c);

  if (fly) {
    const bounds = new maplibregl.LngLatBounds();
    c.locations.forEach((l) => bounds.extend([l.lng, l.lat]));
    map.fitBounds(bounds, { padding: 120, duration: 1400, maxZoom: 4.5 });
  }
}

// 点击路线上的据点：只留该节点与前后各一站；再点一次回到整条路线。
function focusNode(charId, index) {
  const c = CHARACTERS.find((item) => item.id === charId);
  if (!c) return;
  const same = state.focusNode && state.focusNode.char === charId && state.focusNode.idx === index;
  selected = charId;
  state.focusNode = same ? null : { char: charId, idx: index };
  renderChips();
  applyFocus();
  showInfo(c);
}

function showInfo(c) {
  const info = document.getElementById('globeInfo');
  info.hidden = false;
  const mark = c.avatar
    ? `<span class="gi-avatar"><img src="${escapeHtml(c.avatar)}" alt=""></span>`
    : `<div class="gi-color" style="background:${c.color}"></div>`;
  info.innerHTML = `${mark}
    <h3>${escapeHtml(c.name)}</h3>
    <p class="gi-role">${escapeHtml(c.role)}</p>
    <p class="gi-text">${escapeHtml(c.summary)}</p>
    <div class="gi-stats"><b>${c.locations.length}</b>地点
      <b>${(c.spots || []).length}</b>景点
      <b>${formatKm(totalDistance(c))}</b>轨迹</div>
    <a class="gi-link" href="/map?char=${encodeURIComponent(c.id)}">在地图上细看 →</a>`;
}

// 聚焦：无关人物的路线、据点、景点全部从图层里过滤掉（不是调暗）。
function applyFocus() {
  const id = selected;
  const node = state.focusNode && state.focusNode.char === id ? state.focusNode : null;
  const charFilter = scopeFilter(id);

  // 节点聚焦时整条路线隐藏，改由 node-link 只画相邻两段。
  map.setFilter(CHAR_LAYER.route, node ? ['==', ['get', 'char'], ''] : charFilter);
  map.setFilter(CHAR_LAYER.loc, node
    ? ['all', ['==', ['get', 'char'], id], ['<=', ['abs', ['-', ['get', 'idx'], node.idx]], 1]]
    : charFilter);
  // 景点跟随同一范围：只看本批时，其他批次的地名范围与圆点也一并隐藏。
  map.setFilter(CHAR_LAYER.spots, charFilter);
  map.setFilter(CHAR_LAYER.spotFill, charFilter);
  map.setFilter(CHAR_LAYER.spotLine, charFilter);

  map.setPaintProperty(CHAR_LAYER.route, 'line-width', id ? 2.6 : 1.6);
  map.setPaintProperty(CHAR_LAYER.route, 'line-opacity', id ? 0.55 : 0.45);
  map.setPaintProperty(CHAR_LAYER.loc, 'circle-opacity', id ? 1 : 0.75);
  map.setPaintProperty(CHAR_LAYER.loc, 'circle-radius', node
    ? ['case', ['==', ['get', 'idx'], node.idx], 6, 4.5]
    : (id ? 4.5 : 3));

  map.setPaintProperty(CHAR_LAYER.spots, 'circle-color', ['get', 'color']);
  map.setPaintProperty(CHAR_LAYER.spots, 'circle-stroke-color', 'rgba(255,255,255,.85)');
  map.setPaintProperty(CHAR_LAYER.spots, 'circle-opacity', id ? ['case', ['==', ['get', 'char'], id], 1, 0] : 1);
  map.setPaintProperty(CHAR_LAYER.spotFill, 'fill-color', ['get', 'color']);
  map.setPaintProperty(CHAR_LAYER.spotFill, 'fill-opacity', id ? ['case', ['==', ['get', 'char'], id], 0.2, 0] : 0.12);
  map.setPaintProperty(CHAR_LAYER.spotLine, 'line-color', ['get', 'color']);
  map.setPaintProperty(CHAR_LAYER.spotLine, 'line-opacity', id ? ['case', ['==', ['get', 'char'], id], 0.5, 0] : 0.5);
  map.setPaintProperty(CHAR_LAYER.flow, 'line-color', ROUTE_COLOR);

  updateNodeLink(node);

  // 选中整条路线时播放它自己的流动亮段；无人选中时切换成 5 条一批的轮换流动；
  // 单节点聚焦时保持静止。
  if (id && !node) startRouteFlow(id);
  else if (!id) startBatchFlow();
  else {
    stopBatchFlow();
    stopRouteFlow();
  }
}

// 节点聚焦时，用单独一层画出选中节点与前后两站的连线。
function updateNodeLink(node) {
  const source = map.getSource('node-link');
  if (!source) return;
  const features = [];
  const c = node ? CHARACTERS.find((item) => item.id === node.char) : null;
  if (c) {
    const coordinates = c.locations.map((l) => [l.lng, l.lat]);
    if (node.idx > 0) features.push(lineFeature(coordinates.slice(node.idx - 1, node.idx + 1)));
    if (node.idx < coordinates.length - 1) features.push(lineFeature(coordinates.slice(node.idx, node.idx + 2)));
  }
  source.setData({ type: 'FeatureCollection', features });
}

function lineFeature(coordinates) {
  return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates } };
}

/* --------------------------- 路线流动 --------------------------- */

// 预计算路线的累计距离，用于按里程插值出任意位置的点。
function routeMetrics(c) {
  const points = c.locations.map((l) => [l.lng, l.lat]);
  const marks = [0];
  for (let i = 1; i < points.length; i += 1) {
    marks.push(marks[i - 1] + haversine(c.locations[i - 1], c.locations[i]));
  }
  return { points, marks, total: marks[marks.length - 1] || 0, color: routeColor(c) };
}

// 路线描边色：线条与箭头共用同一个值，箭头不另外写死颜色。
// 目前所有路线统一用朱砂色描边；若以后按人物区分路线颜色，只需改这里。
function routeColor() {
  return ROUTE_COLOR;
}

function pointAlong(route, distance) {
  const { points, marks, total } = route;
  if (!points.length) return [0, 0];
  if (points.length === 1 || total <= 0) return points[0];
  const target = Math.max(0, Math.min(distance, total));
  let index = 1;
  while (index < marks.length - 1 && marks[index] < target) index += 1;
  const span = marks[index] - marks[index - 1] || 1;
  const ratio = (target - marks[index - 1]) / span;
  return [
    points[index - 1][0] + (points[index][0] - points[index - 1][0]) * ratio,
    points[index - 1][1] + (points[index][1] - points[index - 1][1]) * ratio,
  ];
}

// 截取路线的一段（保留中间原有拐点），保证亮段贴合路线本身。
function flowSegment(route, startRatio) {
  const start = startRatio * route.total;
  const end = Math.min(start + FLOW_PACKET * route.total, route.total);
  const coordinates = [pointAlong(route, start)];
  route.marks.forEach((mark, index) => {
    if (mark > start && mark < end) coordinates.push(route.points[index]);
  });
  coordinates.push(pointAlong(route, end));
  return coordinates;
}

// 箭头朝向：用屏幕坐标算角度，地球倾斜、旋转时箭头仍贴合线路。
function flowAngle(route, distance) {
  const span = Math.max(route.total * 0.015, 0.5);
  const forward = distance + span <= route.total;
  const start = pointAlong(route, forward ? distance : Math.max(0, distance - span));
  const end = pointAlong(route, forward ? distance + span : distance);
  const from = map.project(start);
  const to = map.project(end);
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  if (!dx && !dy) return 0;
  return (Math.atan2(dx, -dy) * 180) / Math.PI;
}

// 箭头咬在当前亮段的前端：位置取同一段的终点，朝向取终点处的行进方向。
// startRatio 直接来自亮段，不另起相位，因此箭头和亮段始终同进同退。
function flowHeadArrow(route, startRatio) {
  const start = startRatio * route.total;
  const end = Math.min(start + FLOW_PACKET * route.total, route.total);
  return {
    type: 'Feature',
    properties: { kind: 'arrow', angle: flowAngle(route, end), color: route.color },
    geometry: { type: 'Point', coordinates: pointAlong(route, end) },
  };
}

// 亮段与箭头合并成一次 setData，交给图层用 kind 过滤，保证两者永远同帧。
function setFlowData(features, arrows) {
  const flow = state.flowSource ? map.getSource(state.flowSource) : null;
  if (flow) {
    flow.setData({ type: 'FeatureCollection', features: features.concat(arrows) });
  }
}

function startRouteFlow(id) {
  if (state.flowChar === id && !state.flowBatch) return;
  stopBatchFlow();
  stopRouteFlow();
  if (!state.flowSource || !map.getSource(state.flowSource)) return;
  const c = CHARACTERS.find((item) => item.id === id);
  if (!c) return;
  const route = routeMetrics(c);
  if (route.points.length < 2 || route.total <= 0) return;

  state.flowChar = id;
  const started = performance.now();
  const tick = (now) => {
    const phase = ((now - started) % FLOW_CYCLE) / FLOW_CYCLE;
    const features = [];
    const arrows = [];
    for (let i = 0; i < FLOW_PACKETS; i += 1) {
      const startRatio = (phase + i / FLOW_PACKETS) % 1;
      features.push({
        type: 'Feature',
        properties: { kind: 'flow' },
        geometry: { type: 'LineString', coordinates: flowSegment(route, startRatio) },
      });
      // 每段亮线配一支箭头，位置与朝向都由这一段自己的 startRatio 推导。
      arrows.push(flowHeadArrow(route, startRatio));
    }
    setFlowData(features, arrows);
    state.flowFrame = requestAnimationFrame(tick);
  };
  state.flowFrame = requestAnimationFrame(tick);
}

function stopRouteFlow() {
  if (state.flowFrame) cancelAnimationFrame(state.flowFrame);
  state.flowFrame = null;
  state.flowChar = null;
  if (state.flowSource && map.getSource(state.flowSource)) {
    map.getSource(state.flowSource).setData({ type: 'FeatureCollection', features: [] });
  }
}

// 未选中人物时：默认只让 5 条路线及其节点同时出现并流动，每 3 秒换下一批；
// 打开「全部路线」后所有路线与节点常显，仍只有这一批参与动画。
function startBatchFlow() {
  if (state.flowBatch) return;
  if (!state.flowSource || !map.getSource(state.flowSource)) return;
  stopRouteFlow();
  state.flowBatch = true;
  state.batchList = CHARACTERS.filter((c) => c.locations.length >= 2);
  state.batchCount = Math.max(1, Math.ceil(state.batchList.length / BATCH_SIZE));
  state.batchIndex = 0;
  state.batchElapsed = 0;
  state.batchPhase = 0;
  state.lastFlowFrame = 0;
  state.lastFlowDraw = 0;
  state.batchChars = batchCharacters(0);
  state.batchRoutes = batchRoutes(0);

  const tick = (now) => {
    if (!state.flowBatch) return;
    state.flowFrame = requestAnimationFrame(tick);
    if (document.hidden) return;
    if (!state.lastFlowFrame) state.lastFlowFrame = now;
    const delta = Math.min((now - state.lastFlowFrame) / 1000, 0.08);
    state.lastFlowFrame = now;
    // 约 30fps 即可表现流动，少一半 setData 次数。
    if (now - state.lastFlowDraw < 33) return;
    state.lastFlowDraw = now;

    state.batchPhase += delta;
    state.batchElapsed += delta;
    if (state.batchElapsed >= BATCH_SECONDS) {
      state.batchElapsed %= BATCH_SECONDS;
      state.batchIndex = (state.batchIndex + 1) % state.batchCount;
      state.batchChars = batchCharacters(state.batchIndex);
      state.batchRoutes = batchRoutes(state.batchIndex);
      // 路线与节点同一批人：换批时只改一次图层 filter，不重建源。
      applyFocus();
    }
    drawBatchFlow();
  };
  state.flowFrame = requestAnimationFrame(tick);
}

function batchCharacters(index) {
  const from = index * BATCH_SIZE;
  return state.batchList.slice(from, from + BATCH_SIZE);
}

function batchRoutes(index) {
  return batchCharacters(index)
    .map((c) => routeMetrics(c))
    .filter((route) => route.total > 0);
}

// 当前应显示的路线/节点范围：选中人物时只有他；否则按「全部 / 本批」决定。
function scopeFilter(id) {
  if (id) return ['==', ['get', 'char'], id];
  if (state.showAll) return null;
  const chars = state.batchChars.length ? state.batchChars : batchCharacters(0);
  return ['in', ['get', 'char'], ['literal', chars.map((c) => c.id)]];
}

function drawBatchFlow() {
  const source = map.getSource(state.flowSource);
  if (!source) return;
  const phase = (state.batchPhase % FLOW_CYCLE) / FLOW_CYCLE;
  const features = [];
  const arrows = [];
  state.batchRoutes.forEach((route) => {
    for (let i = 0; i < 2; i += 1) {
      const startRatio = (phase + i / 2) % 1;
      features.push({
        type: 'Feature',
        properties: { kind: 'flow' },
        geometry: { type: 'LineString', coordinates: flowSegment(route, startRatio) },
      });
      arrows.push(flowHeadArrow(route, startRatio));
    }
  });
  setFlowData(features, arrows);
}

function stopBatchFlow() {
  state.flowBatch = false;
  if (state.flowFrame) cancelAnimationFrame(state.flowFrame);
  state.flowFrame = null;
  state.batchRoutes = [];
}

function openSpotCard(charId, spotName) {
  const c = CHARACTERS.find((item) => item.id === charId);
  const spot = c && (c.spots || []).find((item) => item.name === spotName);
  if (!spot) return;
  const box = document.getElementById('globeSpot');
  box.hidden = false;
  box.innerHTML = `<button class="gs-close" aria-label="关闭">×</button>
    <div class="gs-kind" style="color:${c.color}">${escapeHtml(c.name)} · ${escapeHtml(spot.kind)}</div>
    <h4>${escapeHtml(spot.name)}</h4>
    <p>${escapeHtml(spot.note)}</p>
    ${spot.radius ? `<p class="gs-area">示意范围：半径约 ${spot.radius} km</p>` : ''}`;
  box.querySelector('.gs-close').addEventListener('click', () => { box.hidden = true; });
  map.flyTo({ center: [spot.lng, spot.lat], zoom: Math.max(map.getZoom(), 4), duration: 900 });
}

function fitAll(animate) {
  const bounds = new maplibregl.LngLatBounds();
  CHARACTERS.forEach((c) => c.locations.forEach((l) => bounds.extend([l.lng, l.lat])));
  map.fitBounds(bounds, { padding: 80, duration: animate ? 1200 : 0, maxZoom: 3 });
}

/* ------------------------ 显示范围偏好 ------------------------ */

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
    // 存储不可用时仅本次会话生效。
  }
}

function updateScopeButton() {
  const button = document.getElementById('globeScope');
  if (!button) return;
  button.classList.toggle('active', state.showAll);
  button.setAttribute('aria-pressed', String(state.showAll));
  button.title = state.showAll
    ? '当前显示全部路线与节点，点击只看本批 5 条'
    : '当前只看本批 5 条路线与节点，点击显示全部';
}

/* --------------------------- UI --------------------------- */

function bindUi() {
  // 人物搜索：输入即过滤列表，回车定位第一位命中的人物（沿用现有选中与飞行逻辑）。
  const search = document.getElementById('globeSearch');
  if (search) {
    search.addEventListener('input', (event) => {
      state.query = event.target.value.trim().toLowerCase();
      renderChips();
    });
    search.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || !state.query) return;
      event.preventDefault();
      const first = window.PersonSearch.rank(CHARACTERS, state.query)[0];
      if (first) selectChar(first.character.id, true);
    });
  }

  document.getElementById('globeReset').addEventListener('click', () => {
    selected = null;
    state.focusNode = null;
    renderChips();
    applyFocus();
    document.getElementById('globeInfo').hidden = true;
    document.getElementById('globeSpot').hidden = true;
    fitAll(true);
  });

  document.getElementById('globeScope').addEventListener('click', () => {
    state.showAll = !state.showAll;
    writeScopePreference(state.showAll);
    updateScopeButton();
    applyFocus();
  });
  updateScopeButton();

  const spinBtn = document.getElementById('globeSpin');
  spinBtn.addEventListener('click', () => toggleSpin());

  document.querySelectorAll('#globeMode button').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.mode = btn.dataset.mode;
      applyMode();
    });
  });

  document.getElementById('toggleGlobePanel').addEventListener('click', () => {
    const panel = document.getElementById('globePanel');
    const collapsed = panel.classList.toggle('collapsed');
    document.getElementById('toggleGlobePanel').setAttribute('aria-expanded', String(!collapsed));
  });
}

function toggleSpin() {
  spinning = !spinning;
  const btn = document.getElementById('globeSpin');
  btn.classList.toggle('active', spinning);
  btn.textContent = spinning ? '停止自转' : '自动旋转';
  if (spinning) {
    let bearing = map.getBearing();
    spinTimer = setInterval(() => {
      bearing = (bearing + 0.35) % 360;
      map.rotateTo(bearing, { duration: 0 });
    }, 60);
  } else {
    clearInterval(spinTimer);
    spinTimer = null;
  }
}

/* --------------------------- 工具 --------------------------- */

function yearValue(year) {
  const text = String(year);
  if (text.startsWith('前')) return -Number(text.slice(1));
  return Number(text);
}

function totalDistance(c) {
  const locs = c.locations;
  let sum = 0;
  for (let i = 1; i < locs.length; i += 1) {
    sum += haversine(locs[i - 1], locs[i]);
  }
  return sum;
}

function haversine(a, b) {
  const R = 6371;
  const rad = (deg) => (deg * Math.PI) / 180;
  const dLat = rad(b.lat - a.lat);
  const dLng = rad(b.lng - a.lng);
  const h = Math.sin(dLat / 2) ** 2
    + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

function formatKm(km) {
  if (km >= 10000) return (km / 10000).toFixed(1) + ' 万km';
  return Math.round(km).toLocaleString('zh-CN') + ' km';
}

function escapeHtml(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

init().catch((error) => {
  console.error(error);
  const box = document.getElementById('globeLoading');
  if (box) {
    box.hidden = false;
    box.textContent = '3D 地图初始化失败：' + error.message + '（可直接使用平面地图 /map）';
  }
});







