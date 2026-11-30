/* 人物库搜索：人生地图与 3D 地图共用同一套匹配与排序规则。 */
(function () {
  function normalize(value) {
    return String(value == null ? '' : value).trim().toLowerCase();
  }

  function valuesOf(value) {
    if (Array.isArray(value)) {
      return value.map(item => (item && typeof item === 'object' ? item.name || item.title || '' : item));
    }
    return [value];
  }

  // 姓名层：命中后直接展示，不标记为间接。
  const PRIMARY_FIELDS = [
    { label: '姓名', weight: 1000, get: c => c.name },
    { label: '常用名', weight: 900, get: c => c.common_name || c.commonName },
    { label: '别名', weight: 820, get: c => c.aliases || c.alias || c.courtesy || c.zi },
    { label: '英文名', weight: 700, get: c => c.en },
  ];

  // 次级字段：只有姓名层完全没有结果时才兜底展示，并标记为间接命中。
  const SECONDARY_FIELDS = [
    { label: '身份', weight: 400, get: c => c.role },
    { label: '简介', weight: 300, get: c => c.summary },
    { label: '转折', weight: 260, get: c => (c.turning_points || []).map(point => point.title) },
    { label: '地点', weight: 200, get: c => (c.locations || []).map(location => location.name) },
  ];

  // 越靠前、越完整的命中得分越高；英文名允许忽略空格（luxun 也能命中 Lu Xun）。
  function scoreValue(value, query, compactQuery, base) {
    const text = normalize(value);
    if (!text) return 0;
    if (text === query) return base + 320;
    if (text.startsWith(query)) return base + 240;
    const at = text.indexOf(query);
    if (at >= 0) return base + 160 + Math.max(0, 40 - at);

    const compactText = text.replace(/\s+/g, '');
    if (!compactQuery || !compactText) return 0;
    if (compactText === compactQuery) return base + 300;
    if (compactText.startsWith(compactQuery)) return base + 220;
    const compactAt = compactText.indexOf(compactQuery);
    if (compactAt >= 0) return base + 140 + Math.max(0, 40 - compactAt);
    return 0;
  }

  function bestHit(character, fields, query, compactQuery) {
    let best = null;
    fields.forEach(field => {
      valuesOf(field.get(character)).forEach(value => {
        const score = scoreValue(value, query, compactQuery, field.weight);
        if (score > 0 && (!best || score > best.score)) {
          best = { score, label: field.label };
        }
      });
    });
    return best;
  }

  // 返回按相关度排序的命中项：{ character, indirect, label }。
  // 有姓名层结果时只返回姓名层；完全没有时才降级到次级字段。
  function rank(characters, query) {
    const text = normalize(query);
    if (!text) {
      return (characters || []).map((character, index) => ({
        character, index, indirect: false, label: '', score: 0,
      }));
    }

    const compactQuery = text.replace(/\s+/g, '');
    const primary = [];
    const secondary = [];

    (characters || []).forEach((character, index) => {
      const direct = bestHit(character, PRIMARY_FIELDS, text, compactQuery);
      if (direct) {
        primary.push({ character, index, indirect: false, label: direct.label, score: direct.score });
        return;
      }
      const indirect = bestHit(character, SECONDARY_FIELDS, text, compactQuery);
      if (indirect) {
        secondary.push({ character, index, indirect: true, label: indirect.label, score: indirect.score });
      }
    });

    return (primary.length ? primary : secondary)
      .sort((a, b) => b.score - a.score || a.index - b.index);
  }

  window.PersonSearch = { rank };
})();
