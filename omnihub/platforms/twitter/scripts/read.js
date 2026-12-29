(async () => {
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  // innerText / slice(0, 120) can leave a lone surrogate (emoji cut in half);
  // JSON.stringify would emit it as \ud83d and Python's JSON print fails on it.
  const wellFormed = value => (typeof value === 'string' ? value.replace(
    /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, '',
  ) : value);
  const loginOrBlocked = () => {
    if (location.href.includes('/i/flow/login') || document.querySelector('input[autocomplete="username"]')) {
      return JSON.stringify({login: true, message: 'x.com requires a logged-in browser session'});
    }
    if (/rate limit|something went wrong|try again/i.test(document.body.innerText || '')) {
      return JSON.stringify({blocked: true, message: 'x.com returned a rate-limit or error page'});
    }
    return null;
  };

  const canonical = href => {
    try {
      const match = new URL(href, location.origin).pathname.match(/^\/([^/]+)\/status\/(\d+)/);
      return match ? '/' + match[1] + '/status/' + match[2] : null;
    } catch (e) {
      return null;
    }
  };

  const feedCells = () => {
    const wrapped = [...document.querySelectorAll('div[role="article"][data-href]')]
      .filter(cell => !(cell.parentElement && cell.parentElement.closest('div[role="article"][data-href]')));
    if (wrapped.length) return wrapped;
    return [...document.querySelectorAll('article')];
  };

  const coordinateOf = cell => {
    const direct = canonical(cell.getAttribute('data-href') || '');
    if (direct) return direct;
    for (const link of cell.querySelectorAll('a[href*="/status/"]')) {
      const found = canonical(link.getAttribute('href') || '');
      if (found) return found;
    }
    return null;
  };

  const signature = () => feedCells().map(coordinateOf).filter(Boolean).join('|');

  const itemOf = cell => {
    const coordinate = coordinateOf(cell);
    if (!coordinate) return null;
    const textEl = cell.querySelector('[id$="-text"]') || cell.querySelector('[data-testid="tweetText"]');
    const text = wellFormed((textEl ? textEl.innerText : '').trim());
    const authorEl = cell.querySelector('[id$="-author"]') || cell.querySelector('[data-testid="User-Name"]');
    const author = authorEl ? wellFormed((authorEl.innerText || '').trim().split('\n')[0].trim()) : null;
    const timeEl = cell.querySelector('time[datetime]');
    const timeLink = cell.querySelector('a[id$="-time"]');
    const published = timeEl
      ? timeEl.getAttribute('datetime')
      : (timeLink ? (timeLink.innerText || '').trim() : null);
    return {
      title: wellFormed(text.slice(0, 120)) || coordinate,
      url: 'https://x.com' + coordinate,
      author: author || null,
      published_at: published || null,
      text,
      coordinate
    };
  };

  const isHome = location.pathname === '/home' || location.pathname === '/';
  if (!isHome) {
    const article = document.querySelector('article');
    if (!article) {
      const failed = loginOrBlocked();
      if (failed) return failed;
      return JSON.stringify({not_found: true, message: 'tweet page has no article'});
    }
    const textEl = article.querySelector('[data-testid="tweetText"]');
    const nameEl = article.querySelector('[data-testid="User-Name"]');
    const text = wellFormed(article.innerText.trim());
    return JSON.stringify({
      url: location.href,
      title: wellFormed((textEl ? textEl.innerText : text).slice(0, 120)),
      author: nameEl ? wellFormed(nameEl.innerText.split('\n')[0].trim()) : null,
      text
    });
  }

  // Home For You feed: read down to a coordinate saved by an earlier call,
  // then stop. Coordinates live in x.com localStorage because page JavaScript
  // cannot see OmniHub's state dir. Append #omnihub-reset to start fresh.
  const STATE_KEY = 'omnihub:twitter:home:coordinates';
  const previousCoordinates = new Set();
  let reset = false;
  try {
    reset = location.hash === '#omnihub-reset';
    if (reset) {
      localStorage.removeItem(STATE_KEY);
      localStorage.removeItem('omnihub:twitter:home:bookmark');
    } else {
      const stored = localStorage.getItem(STATE_KEY);
      if (stored) {
        const parsed = JSON.parse(stored);
        if (parsed && Array.isArray(parsed.coordinates)) {
          for (const coordinate of parsed.coordinates) {
            if (typeof coordinate === 'string') previousCoordinates.add(coordinate);
          }
        } else if (parsed && typeof parsed.coordinate === 'string') {
          previousCoordinates.add(parsed.coordinate);
        }
      }
    }
  } catch (e) {}

  const failed = loginOrBlocked();
  if (failed) return failed;

  const ensureForYou = async () => {
    const tabs = [...document.querySelectorAll('[role="tab"]')];
    const forYou = tabs.find(tab => /^for you$/i.test((tab.innerText || '').trim()));
    if (!forYou || forYou.getAttribute('aria-selected') === 'true') return;
    const before = signature();
    forYou.click();
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline) {
      await sleep(300);
      if (forYou.getAttribute('aria-selected') === 'true' && signature() !== before) break;
    }
    await sleep(500);
  };
  await ensureForYou();

  const collected = [];
  const seen = new Set();
  let reachedPrevious = false;
  let feedEnded = false;
  const maxScrolls = 20;
  window.scrollTo(0, 0);
  await sleep(300);

  const collectCurrent = () => {
    for (const cell of feedCells()) {
      const item = itemOf(cell);
      if (!item || seen.has(item.coordinate)) continue;
      seen.add(item.coordinate);
      const boundary = previousCoordinates.has(item.coordinate);
      collected.push(boundary ? {...item, previous_position: true} : item);
      if (boundary) {
        reachedPrevious = true;
        break;
      }
    }
  };

  for (let scroll = 0; scroll <= maxScrolls; scroll++) {
    collectCurrent();
    if (reachedPrevious || scroll === maxScrolls) break;
    const before = signature();
    window.scrollTo(0, document.documentElement.scrollHeight);
    let changed = false;
    const deadline = Date.now() + 4000;
    while (Date.now() < deadline) {
      await sleep(300);
      if (signature() !== before) {
        changed = true;
        break;
      }
    }
    if (!changed) {
      feedEnded = true;
      break;
    }
    await sleep(400);
    collectCurrent();
    if (reachedPrevious) break;
  }

  if (!collected.length) {
    return JSON.stringify({not_found: true, message: 'x.com home feed has no articles'});
  }
  try {
    const current = collected.map(item => item.coordinate);
    const currentSet = new Set(current);
    const coordinates = current.concat(
      [...previousCoordinates].filter(coordinate => !currentSet.has(coordinate))
    ).slice(0, 500);
    localStorage.setItem(STATE_KEY, JSON.stringify({
      coordinates,
      last: collected[0].coordinate,
      saved_at: new Date().toISOString()
    }));
  } catch (e) {}
  return JSON.stringify({
    entries: collected,
    reached_previous: reachedPrevious,
    feed_ended: feedEnded
  });
})()
