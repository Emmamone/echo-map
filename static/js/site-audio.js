/* 全站背景音乐：预加载、跨页续播、淡出淡入、静音定位、视频页让声、后台暂停 */
(() => {
  const audio = document.getElementById('siteBgm');
  const capsule = document.getElementById('brandAudio');
  const toggleButton = document.getElementById('bgmToggle');
  const volumeInput = document.getElementById('bgmVolume');

  const KEY_VOLUME = 'xinji-bgm-volume';
  const KEY_MUTED = 'xinji-bgm-muted';
  const KEY_POSITION = 'xinji-bgm-position';
  const KEY_UNLOCKED = 'xinji-bgm-unlocked';
  const DEFAULT_VOLUME = 0.28;
  const VIDEO_DUCK = 0.7;
  const FADE_IN = 200;
  const FADE_OUT = 180;
  const GATE_EVENTS = ['pointerdown', 'keydown', 'touchstart'];

  const readStore = (store, key) => {
    try { return store.getItem(key); } catch (error) { return null; }
  };
  const writeStore = (store, key, value) => {
    try { store.setItem(key, value); } catch (error) { /* 隐私模式下不持久化，不影响当前页播放。 */ }
  };

  let baseVolume = parseFloat(readStore(localStorage, KEY_VOLUME));
  if (!Number.isFinite(baseVolume) || baseVolume < 0 || baseVolume > 1) baseVolume = DEFAULT_VOLUME;
  let userMuted = readStore(localStorage, KEY_MUTED) === '1';
  let gateOpen = readStore(sessionStorage, KEY_UNLOCKED) === '1';
  // 页面里有视频时把 BGM 压到七成，作为氛围辅助，不抢声也不消失
  let ducked = Boolean(document.querySelector('video'));

  let fadeLevel = 0; // 换页后从 0 淡入，避免硬切
  let fadeFrame = 0;
  let primed = false; // 是否已完成定位并允许出声
  let leavingPage = false;
  let hint = null;

  const targetVolume = () => baseVolume * (ducked ? VIDEO_DUCK : 1);

  const applyVolume = () => {
    audio.volume = Math.min(1, Math.max(0, targetVolume() * fadeLevel));
  };

  // 脚本在正文之前执行，正文里的 video 要等解析完才能判断
  const syncDuck = () => {
    const next = Boolean(document.querySelector('video'));
    if (next === ducked) return;
    ducked = next;
    applyVolume();
  };

  // 心声对话的影像放在 <template> 里、点开人物后才克隆进正文，需要跟着 DOM 变化再判定
  let duckTimer = 0;
  const watchVideos = () => {
    if (duckTimer) return;
    duckTimer = window.setTimeout(() => {
      duckTimer = 0;
      syncDuck();
    }, 120);
  };
  new MutationObserver(watchVideos).observe(document.documentElement, { childList: true, subtree: true });

  const stopFade = () => {
    if (fadeFrame) window.cancelAnimationFrame(fadeFrame);
    fadeFrame = 0;
  };

  const fadeTo = (target, duration, done) => {
    stopFade();
    const from = fadeLevel;
    const delta = target - from;
    if (!duration || Math.abs(delta) < 0.001) {
      fadeLevel = target;
      applyVolume();
      if (done) done();
      return;
    }
    const startedAt = performance.now();
    const step = (now) => {
      const progress = Math.min(1, (now - startedAt) / duration);
      fadeLevel = from + delta * progress;
      applyVolume();
      if (progress < 1) {
        fadeFrame = window.requestAnimationFrame(step);
      } else {
        fadeFrame = 0;
        if (done) done();
      }
    };
    fadeFrame = window.requestAnimationFrame(step);
  };

  const render = () => {
    const audible = gateOpen && !userMuted;
    capsule.dataset.bgm = audible ? 'on' : 'off';
    toggleButton.setAttribute('aria-pressed', audible ? 'true' : 'false');
    const label = audible ? '关闭背景音乐' : '开启背景音乐';
    toggleButton.setAttribute('aria-label', label);
    toggleButton.title = label;
  };

  const savePosition = () => {
    if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;
    writeStore(sessionStorage, KEY_POSITION, JSON.stringify({
      t: audio.currentTime,
      at: Date.now(),
      playing: !audio.paused,
    }));
  };

  const readPosition = () => {
    const raw = readStore(sessionStorage, KEY_POSITION);
    if (!raw) return null;
    try {
      const saved = JSON.parse(raw);
      return Number.isFinite(saved.t) ? saved : null;
    } catch (error) {
      return null;
    }
  };

  // 进度 + 时间戳补偿：换页期间音乐本该继续走，把这段补回来才算连续
  const compensatedTime = (saved) => {
    const duration = audio.duration;
    if (!Number.isFinite(duration) || duration <= 0) return 0;
    let offset = saved.t;
    if (saved.playing) {
      const since = Number.isFinite(saved.at) ? Date.now() - saved.at : 0;
      offset += Math.max(0, since) / 1000;
    }
    return offset % duration;
  };

  const playMuted = () => {
    audio.muted = true;
    const attempt = audio.play();
    if (attempt && attempt.catch) attempt.catch(() => {});
  };

  const ensurePlaying = () => {
    if (!audio.paused) return;
    const attempt = audio.play();
    if (attempt && attempt.catch) {
      // 自动播放被拦时不要静默失败，给一个可点的入口
      attempt.catch(() => { if (!userMuted) showResumeHint(); });
    }
  };

  const reveal = () => {
    if (gateOpen && !userMuted) {
      audio.muted = false;
      ensurePlaying();
      fadeTo(1, FADE_IN);
    } else {
      audio.muted = true;
      fadeLevel = 0;
      applyVolume();
    }
    render();
  };

  // 定位必须在可播放之后再做，否则会漏出开头那一瞬的声音
  const seekThenReveal = (time) => {
    let finished = false;
    let timer = 0;
    const finish = () => {
      if (finished) return;
      finished = true;
      window.clearTimeout(timer);
      reveal();
    };
    timer = window.setTimeout(finish, 600);
    audio.addEventListener('seeked', finish, { once: true });
    audio.currentTime = time;
  };

  const prime = () => {
    if (primed) return;
    primed = true;
    const saved = readPosition();
    const startAt = saved ? compensatedTime(saved) : 0;
    audio.muted = true;
    if (startAt > 0.05) seekThenReveal(startAt);
    else reveal();
  };

  const armGate = () => GATE_EVENTS.forEach((type) => document.addEventListener(type, onFirstInteraction, true));
  const disarmGate = () => GATE_EVENTS.forEach((type) => document.removeEventListener(type, onFirstInteraction, true));

  function onFirstInteraction(event) {
    if (event.target instanceof Element && event.target.closest('#brandAudio')) return;
    openGate();
  }

  const openGate = () => {
    disarmGate();
    if (!gateOpen) {
      gateOpen = true;
      writeStore(sessionStorage, KEY_UNLOCKED, '1');
    }
    if (!primed) {
      playMuted();
      render();
      return;
    }
    if (userMuted) {
      audio.muted = true;
      ensurePlaying();
    } else {
      audio.muted = false;
      ensurePlaying();
      fadeTo(1, FADE_IN);
    }
    render();
  };

  const coarsePointer = window.matchMedia('(hover: none)').matches;
  let openTimer = 0;
  const flashOpen = () => {
    if (!coarsePointer) return;
    capsule.classList.add('is-open');
    window.clearTimeout(openTimer);
    openTimer = window.setTimeout(() => capsule.classList.remove('is-open'), 4000);
  };

  const hideResumeHint = () => {
    if (!hint) return;
    hint.remove();
    hint = null;
  };

  const showResumeHint = () => {
    if (hint || !document.body) return;
    hint = document.createElement('button');
    hint.type = 'button';
    hint.className = 'bgm-resume-hint';
    hint.textContent = '点这里继续播放背景音乐';
    hint.addEventListener('click', () => {
      hideResumeHint();
      userMuted = false;
      writeStore(localStorage, KEY_MUTED, '0');
      openGate();
    });
    document.body.appendChild(hint);
    window.setTimeout(() => { if (hint) hideResumeHint(); }, 12000);
  };

  applyVolume();
  volumeInput.value = String(Math.round(baseVolume * 100));
  render();
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', syncDuck, { once: true });
  else syncDuck();

  // 一上来就静音起播，既避开自动播放限制，也不让人听见开头
  playMuted();
  if (audio.readyState >= 3) prime();
  else audio.addEventListener('canplay', prime, { once: true });
  if (!gateOpen) armGate();

  toggleButton.addEventListener('click', () => {
    if (!gateOpen) {
      userMuted = false;
      writeStore(localStorage, KEY_MUTED, '0');
      openGate();
    } else if (userMuted) {
      userMuted = false;
      writeStore(localStorage, KEY_MUTED, '0');
      audio.muted = false;
      ensurePlaying();
      fadeTo(1, FADE_IN);
    } else {
      userMuted = true;
      writeStore(localStorage, KEY_MUTED, '1');
      fadeTo(0, 120, () => { audio.muted = true; });
    }
    flashOpen();
    render();
  });

  volumeInput.addEventListener('input', () => {
    baseVolume = Math.min(1, Math.max(0, Number(volumeInput.value) / 100));
    writeStore(localStorage, KEY_VOLUME, String(baseVolume));
    if (!gateOpen) openGate();
    if (userMuted && baseVolume > 0) {
      userMuted = false;
      writeStore(localStorage, KEY_MUTED, '0');
      audio.muted = false;
    }
    applyVolume();
    render();
  });

  document.addEventListener('pointerdown', (event) => {
    if (!capsule.classList.contains('is-open') || capsule.contains(event.target)) return;
    capsule.classList.remove('is-open');
    window.clearTimeout(openTimer);
  });

  // 站内跳转前先把 BGM 淡出，新页面再淡入，接缝不明显
  document.addEventListener('click', (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target instanceof Element ? event.target.closest('a[href]') : null;
    if (!link || link.hasAttribute('download') || (link.target && link.target !== '_self')) return;
    let url;
    try { url = new URL(link.getAttribute('href'), location.href); } catch (error) { return; }
    if (url.origin !== location.origin || url.href === location.href) return;
    if (url.pathname === location.pathname && url.search === location.search && url.hash) return;
    event.preventDefault();
    if (leavingPage) return;
    leavingPage = true;
    savePosition();
    if (audio.paused || audio.muted) {
      location.href = url.href;
      return;
    }
    fadeTo(0, FADE_OUT, () => { location.href = url.href; });
    window.setTimeout(() => { location.href = url.href; }, FADE_OUT + 150);
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      // 换页卸载时不要把位置记成「已暂停」，否则新页面会少接一段
      if (leavingPage) return;
      audio.pause();
      savePosition();
      return;
    }
    if (!audio.paused) return;
    const attempt = audio.play();
    if (attempt && attempt.catch) {
      attempt.catch(() => {
        if (!userMuted) showResumeHint();
      });
    }
  });

  let lastSavedAt = 0;
  audio.addEventListener('timeupdate', () => {
    const now = Date.now();
    if (now - lastSavedAt < 1000) return;
    lastSavedAt = now;
    savePosition();
  });
  window.addEventListener('pagehide', () => {
    leavingPage = true;
    savePosition();
  });
})();
