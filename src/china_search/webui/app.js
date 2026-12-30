// Site text is untrusted. Everything below builds nodes and sets text, never HTML.
const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (name in node && name !== 'list') node[name] = value;
    else node.setAttribute(name, value === true ? '' : value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false && child !== ''));
  return node;
};
const api = async (action, body = {}, signal) => {
  try {
    const reply = await fetch('/api/' + action, {
      method: 'POST', signal, headers: {'Content-Type': 'application/json', 'X-China-Search': '1'}, body: JSON.stringify(body)});
    return await reply.json();
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    return {status: 'offline', items: [], errors: [{code: 'offline', message: '本机服务没有响应。', suggestion: '请确认启动窗口还开着，然后重试。'}]};
  }
};
const safeLink = (url) => (typeof url === 'string' && url.startsWith('https://') ? url : null);
const remember = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode */ } };
const recall = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } };

let sites = {};
let known = {goods: [], sorts: {}, sellers: {}, sort_names: {}, seller_names: {}};
const DEFAULT_SITES = ['xiaohongshu', 'zhihu', 'bilibili'];
const LINK = /https:\/\/[^\s，。、]+/;

// ---------- formatting
const amount = (value) => value >= 1e8 ? (value / 1e8).toFixed(1).replace('.0', '') + ' 亿' : value >= 1e4 ? (value / 1e4).toFixed(1).replace('.0', '') + ' 万' : String(value);
const METRICS = {upvote: '赞同', like: '赞', view: '播放', collect: '收藏', favorite: '收藏', comment: '评论', reply: '回复', answer: '回答', follower: '关注', danmaku: '弹幕'};
const ago = (seconds) => seconds < 90 ? '刚刚' : seconds < 5400 ? Math.round(seconds / 60) + ' 分钟前' : seconds < 129600 ? Math.round(seconds / 3600) + ' 小时前' : Math.round(seconds / 86400) + ' 天前';
const day = (value) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toLocaleDateString('zh-CN', {year: 'numeric', month: 'numeric', day: 'numeric'});
};
const when = (item) => day(item.published_at) || (/^\d{10,13}$/.test(item.published_at_raw || '') ? null : item.published_at_raw);
const money = (value) => '¥' + Number(value).toLocaleString('zh-CN', {maximumFractionDigits: 2});
const metricTexts = (item, names) => (names || Object.keys(METRICS)).filter((name) => item.metrics?.[name]).map((name) =>
  (item.kind === 'question' && name === 'view' ? '浏览' : METRICS[name]) + ' ' + amount(item.metrics[name].value));
const ratingText = (facts) => facts?.rating?.raw ? facts.rating.raw + ' 分' + (facts.rating.review_count ? '（' + amount(facts.rating.review_count.value) + ' 人评价）' : '') : null;
const KIND = {question: '问题', answer: '回答', article: '文章'};

function metaLine(item) {
  const facts = item.facts || {};
  const price = facts.display_price?.amount ?? facts.price_per_person?.value;
  const parts = [
    price != null && make('span', {className: 'price'}, money(price) + (facts.price_per_person ? ' / 人' : '')),
    ratingText(facts), KIND[item.kind], item.author, facts.forum && facts.forum + (facts.forum.endsWith('吧') ? '' : '吧'), when(item), facts.duration,
    facts.servesCuisine, facts.district, facts.shop, facts.sales, facts.condition, facts.location, facts.wanted && facts.wanted + ' 人想要',
    ...metricTexts(item, ['view', 'upvote', 'like', 'comment', 'reply']),
  ];
  return make('div', {className: 'meta'}, parts.filter(Boolean).map((part) => part.nodeType ? part : make('span', {}, String(part))));
}

// What the ranking noticed. Signs of a sale come first and stand out; none of it is proof.
const saleText = (item) => {
  const {commercial, commercial_signs: signs = []} = item.assessment || {};
  return commercial ? (commercial === 'likely' ? '很可能是商业推广' : '可能带有商业利益') + (signs.length ? '：' + signs.slice(0, 2).join('；') : '') : null;
};
// The signs of a sale are told once, in their own line.
const cautionsOf = ({cautions = [], commercial_signs: signs = [], commercial} = {}) => cautions.filter((text) => !commercial || !signs.some((sign) => text.includes(sign)));
function verdict(item) {
  const {reasons = [], suspicious} = item.assessment || {};
  const sale = saleText(item), cautions = cautionsOf(item.assessment);
  return [sale && make('p', {className: 'flag'}, sale), suspicious && cautions.length ? make('p', {className: 'flag'}, cautions.join('；')) : null,
    reasons.length || (cautions.length && !suspicious) ? make('p', {className: 'why'}, [reasons.join('，'), suspicious ? '' : cautions.length ? '注意：' + cautions.join('，') : ''].filter(Boolean).join('。')) : null];
}
function orderText(result) {
  const order = result.ranking;
  if (!order) return result.items?.length ? '按站点原来的顺序' : null;
  const range = order.price_range;
  return [order.sort === 'best' ? '按综合质量排序' : order.sort === 'site' ? '按站点原来的顺序' : order.scope === 'site' ? '按站点的“' + order.sort_name + '”排序' : '在首页候选中按“' + order.sort_name + '”排序',
    '看了 ' + order.candidates + ' 条候选' + (order.read_in_full ? '，打开了其中 ' + order.read_in_full + ' 篇正文' : ''),
    order.seller && '优先' + known.seller_names[order.seller], range && '价格 ' + (range[0] ?? 0) + ' 至 ' + (range[1] ?? '不限'),
    order.filtered_out && '去掉了 ' + order.filtered_out + ' 条'].filter(Boolean).join('，') + '。';
}

function problem(result, retry) {
  const error = result.errors?.[0] || {};
  const stale = result.cache?.stale;
  const site = ['login_required', 'verification_required'].includes(error.code) && sites[error.platform] ? error.platform : null;
  const visit = site && make('button', {type: 'button', className: 'primary', onclick: async () => {
    const opened = await api('open-site', {platform: site});
    if (opened.errors?.length) toast(opened.errors[0].message);
  }}, '在 Edge 中打开' + sites[site]);
  return make('div', {className: 'notice' + (stale ? '' : ' bad'), role: 'status'},
    make('b', {}, stale ? '实时读取失败，下面是 ' + ago(result.cache.age_s) + '的结果' : error.message || '读取失败。'),
    make('p', {}, stale ? error.message : '', error.suggestion || ''),
    (retry || visit) && make('div', {className: 'actions'}, visit, retry && make('button', {type: 'button', onclick: retry}, '重试')));
}

// ---------- search
let run = null;
const shown = new Map();
const markets = new Map();
let current = null;

function chosen() {
  return [...document.querySelectorAll('#sites input:checked')].map((box) => box.value);
}

function siteBox(platform) {
  const state = make('span', {className: 'state'}, '等待中');
  const body = make('div', {}, make('div', {className: 'wait'}, '等前面的站点读完就开始'));
  const again = make('button', {type: 'button', className: 'plain', hidden: true}, '重新读取');
  const box = make('section', {className: 'site', 'aria-label': sites[platform]}, make('header', {}, make('h2', {}, sites[platform]), state, again), body);
  return {box, state, body, again};
}

function showResult(platform, part, result, reload) {
  const items = result.items || [];
  shown.set(platform, items);
  const failed = !items.length && !['ok', 'no_match'].includes(result.status) && result.errors?.length;
  part.again.hidden = !reload || failed || result.cache?.stale;
  part.again.onclick = reload;
  part.state.textContent = failed ? '' : [items.length ? items.length + ' 条' : '', result.cache?.hit ? ago(result.cache.age_s) + '读取' : ''].filter(Boolean).join('，');
  const nodes = [];
  if (failed || result.cache?.stale) nodes.push(problem(result, reload));
  if (items.length) nodes.push(make('p', {className: 'how'}, orderText(result)));
  if (items.length) nodes.push(make('ul', {className: 'list'}, items.map((item) => {
    const row = make('button', {type: 'button', className: 'hit', onclick: () => openItem(item, row)},
      make('b', {}, item.title || '（无标题）'), item.snippet ? make('p', {}, item.snippet) : null, metaLine(item), ...verdict(item));
    return make('li', {}, row);
  })));
  else if (!failed) nodes.push(make('p', {className: 'none'}, result.reason_codes?.includes('empty_search_unverified') ? '站点没有返回内容，无法确认是否真的没有结果。' : '没有找到相关内容。换个说法，或减少关键词试试。'));
  if (items.length && !result.cache?.stale && result.limitations?.length) nodes.push(make('p', {className: 'how'}, result.limitations.join('')));
  part.body.replaceChildren(...nodes);
  if (known.goods.includes(platform)) { markets.set(platform, result.market || {}); compareBox(); }
  tools();
}

// Marketplaces side by side, once two of them were asked for.
function compareBox() {
  const box = $('compare');
  if (!box) return;
  const rows = [...markets].filter(([, entry]) => entry);
  box.hidden = markets.size < 2 || !rows.some(([, entry]) => entry.sample_size);
  const price = (value) => make('td', {className: 'n'}, value == null ? '—' : money(value));
  box.replaceChildren(make('h2', {}, '各平台价格'), make('div', {className: 'scroll'}, make('table', {},
    make('thead', {}, make('tr', {}, make('th', {}, '平台'), ...['最低', '中位', '最高', '样本'].map((name) => make('th', {className: 'n'}, name)), make('th', {}, '最低价商品'))),
    make('tbody', {}, rows.map(([platform, entry]) => make('tr', {}, make('td', {}, sites[platform] + (platform === 'xianyu' ? '（二手）' : '')),
      price(entry.min), price(entry.median), price(entry.max), make('td', {className: 'n'}, String(entry.sample_size || 0)),
      make('td', {}, safeLink(entry.lowest?.canonical_url) ? make('a', {href: entry.lowest.canonical_url, target: '_blank', rel: 'noopener noreferrer'}, entry.lowest.title || '打开') : '没有可比的商品')))))),
    make('p', {className: 'how'}, '只统计型号相符、价格可信的商品，配件、占位价和明显偏低的价格不计入。都是页面展示价，规格、运费和优惠资格需要自己核对。'));
}

function tools() {
  const total = [...shown.values()].flat().length;
  const bar = $('tools');
  if (!bar) return;
  bar.hidden = !total;
  bar.firstChild.textContent = '共 ' + total + ' 条';
}

function resultFrame(platforms) {
  shown.clear();
  markets.clear();
  closeReader();
  const parts = new Map(platforms.map((platform) => [platform, siteBox(platform)]));
  const bar = make('div', {className: 'tools', id: 'tools', hidden: true}, make('span'),
    make('button', {type: 'button', className: 'plain', onclick: copyAll}, '复制全部为 Markdown'));
  $('results').replaceChildren(bar, make('section', {id: 'compare', className: 'panel compare', hidden: true, 'aria-label': '各平台价格'}), ...[...parts.values()].map((part) => part.box));
  return parts;
}

// ---------- preferences. Each site is sent only what it can do.
const filter = (name) => $('form').elements[name];
const fill = (select, options) => {
  const before = select.value;
  select.replaceChildren(...options.map(([value, label]) => make('option', {value}, label)));
  select.value = options.some(([value]) => value === before) ? before : options[0][0];
};
const union = (table, platforms) => [...new Set(platforms.flatMap((name) => table[name] || []))];
function filters() {
  const picked = chosen(), platforms = picked.length ? picked : Object.keys(sites), goods = platforms.filter((name) => known.goods.includes(name));
  fill(filter('sort'), [['', known.sort_names.best], ...union(known.sorts, platforms).filter((name) => name !== 'best').map((name) => [name, known.sort_names[name]])]);
  fill(filter('seller'), [['', goods.length === 1 && goods[0] === 'xianyu' ? '优先个人' : '默认'], ...union(known.sellers, goods).map((name) => [name, known.seller_names[name]])]);
  for (const label of document.querySelectorAll('#filters [data-goods]')) label.hidden = !goods.length;
}
function wishes() {
  const number = (name) => filter(name).value === '' || filter(name).closest('[data-goods]').hidden ? null : Number(filter(name).value);
  return {city: $('city').value.trim() || null, sort: filter('sort').value, seller: filter('seller').value, promotions: filter('promotions').value, min_price: number('min_price'), max_price: number('max_price')};
}
function fitting(platform, wish) {
  const goods = known.goods.includes(platform), ranked = ['xiaohongshu', 'zhihu', 'bilibili', 'tieba'].includes(platform) || goods;
  return {city: wish.city, sort: known.sorts[platform]?.includes(wish.sort) ? wish.sort : null, seller: known.sellers[platform]?.includes(wish.seller) ? wish.seller : null,
    promotions: ranked && wish.promotions ? wish.promotions : null, min_price: goods ? wish.min_price : null, max_price: goods ? wish.max_price : null};
}

async function search(query, wish, platforms) {
  run?.abort();
  const mine = run = new AbortController();
  const parts = resultFrame(platforms);
  $('go').textContent = '停止';
  const read = async (platform, {refresh = false, signal} = {}) => {
    const part = parts.get(platform);
    const started = Date.now();
    part.again.hidden = true;
    part.body.replaceChildren(make('div', {className: 'wait live'}, '正在读取' + sites[platform] + '，通常几秒内完成'));
    const clock = setInterval(() => { part.state.textContent = Math.round((Date.now() - started) / 1000) + ' 秒'; }, 500);
    try {
      const result = await api('search', {platform, query, ...fitting(platform, refresh ? wishes() : wish), limit: known.goods.includes(platform) ? 10 : 8, refresh}, signal);
      if (part.box.isConnected) showResult(platform, part, result, () => read(platform, {refresh: true}));
    } catch {
      stopped(platform);
    } finally {
      clearInterval(clock);
      checkLink();
    }
  };
  const stopped = (platform) => {
    const part = parts.get(platform);
    part.state.textContent = '';
    part.body.replaceChildren(make('p', {className: 'none'}, '已停止，没有读取这个站点。'));
    part.again.hidden = false;
    part.again.onclick = () => read(platform);
  };
  // One browser page at a time, in the order shown.
  for (const platform of platforms) mine.signal.aborted ? stopped(platform) : await read(platform, {signal: mine.signal});
  if (run === mine) {
    run = null;
    $('go').textContent = '搜索';
  }
}

async function submit(event) {
  event?.preventDefault();
  if (run) { run.abort(); return; }
  const text = $('q').value.trim();
  if (!text) { $('q').focus(); return; }
  const link = LINK.exec(text)?.[0];
  if (link) {
    shown.clear();
    $('results').replaceChildren(make('p', {className: 'none'}, '正在打开你粘贴的链接。'));
    await openItem({canonical_url: link, title: link});
    $('results').replaceChildren(make('p', {className: 'none'}, '原文在旁边打开。输入关键词可以继续搜索。'));
    return;
  }
  let platforms = chosen();
  if (!platforms.length) platforms = (await api('suggest', {query: text})).platforms?.filter((name) => sites[name]) || DEFAULT_SITES;
  await search(text, wishes(), platforms);
}

// ---------- reader
function closeReader() {
  $('reader').hidden = true;
  $('desk').classList.remove('open');
  document.body.classList.remove('reading');
  document.querySelector('.hit[aria-current]')?.removeAttribute('aria-current');
  current = null;
}

const DETAIL = {address: '地址', openingHours: '营业时间', servesCuisine: '菜系', district: '商圈', condition: '成色', location: '所在地', shop: '店铺', brand: '品牌', status: '状态', duration: '时长', category: '分类', sales: '销量', shop_rating: '店铺评分', good_rate: '好评率', seller_summary: '卖家', price_note: '价格说明'};
function article(item) {
  const facts = item.facts || {};
  const text = item.body_text || item.description || '';
  const rows = [...Object.entries(facts.details || {}), ...Object.entries(DETAIL).filter(([key]) => typeof facts[key] === 'string').map(([key, label]) => [label, facts[key]])];
  if (ratingText(facts)) rows.unshift(['评分', ratingText(facts)]);
  const price = facts.display_price?.amount ?? facts.price_per_person?.value;
  if (price != null) rows.unshift([facts.price_per_person ? '人均' : '挂牌价', money(price)]);
  const says = item.reviews || [];
  const listed = item.kind === 'answer' && current?.many;
  const notices = (item.limitations || []).filter((line) => line.startsWith('提示：')), rest = (item.limitations || []).filter((line) => !line.startsWith('提示：'));
  const {reasons = []} = item.assessment || {}, cautions = cautionsOf(item.assessment);
  return make('article', {className: 'article'},
    listed ? make('h2', {className: 'by'}, item.author || '匿名用户') : make('h2', {}, item.title || '（无标题）'),
    make('div', {className: 'meta'}, [!listed && KIND[item.kind], !listed && item.author, when(item), ...metricTexts(item)].filter(Boolean).map((part) => make('span', {}, part))),
    notices.map((line) => make('p', {className: 'notice'}, line)),
    reasons.length || cautions.length ? make('p', {className: 'why'}, [reasons.join('，'), cautions.length ? '注意：' + cautions.join('，') : ''].filter(Boolean).join('。')) : null,
    rows.length ? make('dl', {}, rows.flatMap(([name, value]) => [make('dt', {}, name), make('dd', {}, value)])) : null,
    text ? make('div', {className: 'text'}, text) : null,
    item.body_scope === 'article_excerpt' ? make('p', {className: 'note'}, '正文较长，这里只显示开头部分。') : null,
    says.length ? make('h3', {}, item.kind === 'thread' ? '前 ' + says.length + ' 个回帖' : '看到的 ' + says.length + ' 条评论') : null,
    says.length ? make('ul', {className: 'says'}, says.map((row) => make('li', {}, row.text,
      make('div', {className: 'meta'}, [row.author, row.rating_raw, row.published_at_raw, row.floor && row.floor + ' 楼'].filter(Boolean).map((part) => make('span', {}, part)))))) : null,
    rest.length ? make('ul', {className: 'foot'}, rest.map((line) => make('li', {}, line))) : null);
}

async function openItem(item, row, refresh = false) {
  const url = item.canonical_url;
  const mine = current = {url};
  document.querySelector('.hit[aria-current]')?.removeAttribute('aria-current');
  row?.setAttribute('aria-current', 'true');
  const reader = $('reader');
  const body = make('div', {}, make('div', {className: 'article'}, make('h2', {}, item.title || ''), metaLine(item),
    item.snippet ? make('div', {className: 'text'}, item.snippet) : null, make('div', {className: 'wait live'}, '正在读取原文')));
  const copy = make('button', {type: 'button', className: 'plain', disabled: true}, '复制');
  const again = make('button', {type: 'button', className: 'plain', disabled: true, onclick: () => openItem(item, row, true)}, '重新读取');
  reader.replaceChildren(make('header', {}, make('span', {}, sites[item.platform] || '原文'),
    copy, again, safeLink(url) ? make('a', {className: 'out', href: url, target: '_blank', rel: 'noopener noreferrer'}, '打开原页') : null,
    make('button', {type: 'button', className: 'plain', onclick: () => { closeReader(); row?.focus(); }}, '关闭')), body);
  reader.hidden = false;
  reader.scrollTop = 0;
  $('desk').classList.add('open');
  document.body.classList.add('reading');
  reader.focus({preventScroll: true});
  if (item.kind === 'destination_suggestion') {
    body.replaceChildren(article(item));
    return;
  }
  const result = await api('fetch', {url, refresh});
  if (current !== mine) return;
  again.disabled = false;
  const items = result.items || [];
  current.many = items.length > 1;
  const nodes = [];
  if (!items.length || result.cache?.stale) nodes.push(make('div', {className: 'article'}, problem(result, () => openItem(item, row, true))));
  if (items.length) {
    nodes.push(...items.map(article));
    copy.disabled = false;
    copy.onclick = () => copyText(items.map((entry) => markdown(entry, true)).join('\n\n'));
  } else if (item.snippet) nodes.push(article({...item, limitations: ['以上只是搜索结果里的摘要。'], description: item.snippet}));
  body.replaceChildren(...nodes);
  checkLink();
}

// ---------- copy
const plain = (text) => String(text || '').replace(/\s+/g, ' ').trim();
const markdown = (item, full) => {
  const title = plain(item.title || item.canonical_url).replace(/[[\]]/g, '\\$&');
  const info = [sites[item.platform], item.author, when(item), ...metricTexts(item, ['upvote', 'like', 'view']), item.assessment?.commercial && (item.assessment.commercial === 'likely' ? '很可能是推广' : '可能有商业利益')].filter(Boolean).join('，');
  const text = full ? item.body_text || item.description : item.snippet;
  return `- [${title}](${item.canonical_url})（${info}）` + (text ? '\n  ' + (full ? String(text).trim().replace(/\n/g, '\n  ') : plain(text)) : '');
};
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('已复制'); } catch { toast('浏览器没有允许复制'); }
}
const copyAll = () => copyText([...shown.values()].flat().map((item) => markdown(item)).join('\n'));
let toastTimer;
function toast(message) {
  clearTimeout(toastTimer);
  $('toast').textContent = message;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => { $('toast').hidden = true; }, 2200 + message.length * 60);
}

// ---------- connection
let connecting = false;
function showLink(state, label) {
  $('link').querySelector('i').dataset.state = state;
  $('link').querySelector('span').textContent = label;
}
async function checkLink() {
  if (connecting) return null;
  const state = await api('status');
  if (state.status !== 'ok') showLink('bad', '本机服务已停止');
  else if (!state.opencli_installed) showLink('bad', '未安装 OpenCLI');
  else if (state.browser_connected) showLink('ok', 'Edge 已连接');
  else if (state.browser_issue) showLink('bad', '需要确认 Edge 用户配置');
  else showLink('off', 'Edge 未连接，点此连接');
  $('link').dataset.connected = state.browser_connected ? '1' : '';
  return state;
}
async function connect() {
  if (connecting) return;
  const state = await checkLink();
  if (state?.browser_connected) { toast('连接正常'); return; }
  connecting = true;
  showLink('off', '正在连接');
  const result = await api('wake');
  connecting = false;
  await checkLink();
  const error = result.errors?.[0];
  if (error) toast(error.message + (error.suggestion || ''));
}

// ---------- start screen and history
function start(recentRows) {
  const again = (row) => make('button', {type: 'button', onclick: () => openRecent(row)}, row.label + '，' + (sites[row.platform] || row.platform));
  const samples = [['合肥 书店', ['xiaohongshu', 'zhihu', 'bilibili']], ['机械键盘 入门', ['zhihu', 'tieba', 'bilibili']], ['黄山 两日游', ['xiaohongshu', 'zhihu']], ['罗技 G304 鼠标', ['jd', 'taobao', 'xianyu']]];
  $('results').replaceChildren(make('div', {className: 'start'},
    recentRows.length ? make('section', {}, make('h2', {}, '最近搜过'), make('div', {className: 'actions'}, recentRows.slice(0, 6).map(again))) : null,
    make('section', {}, make('h2', {}, '试试看'), make('div', {className: 'actions'}, samples.map(([query, platforms]) =>
      make('button', {type: 'button', onclick: () => { $('q').value = query; choose(platforms); submit(); }}, query))))));
}
async function openRecent(row) {
  location.hash = '#search';
  $('q').value = row.arguments?.query || row.label;
  $('city').value = row.arguments?.city || '';
  choose([row.platform]);
  const kept = row.arguments || {}, usual = {sort: 'best', promotions: 'demote', seller: row.platform === 'xianyu' ? 'personal' : 'any'};
  for (const name of ['sort', 'seller', 'promotions', 'min_price', 'max_price']) filter(name).value = kept[name] == null || kept[name] === usual[name] ? '' : kept[name];
  run?.abort();
  run = null;
  $('go').textContent = '搜索';
  const part = resultFrame([row.platform]).get(row.platform);
  showResult(row.platform, part, await api('recall', {id: row.id}), () => submit());
}
async function recentView() {
  const {searches = []} = await api('recent');
  $('clear').disabled = !searches.length;
  $('recent').replaceChildren(searches.length ? make('ul', {className: 'list'}, searches.map((row) => make('li', {},
    make('button', {type: 'button', className: 'hit', onclick: () => openRecent(row)}, make('b', {}, row.label),
      make('div', {className: 'meta'}, make('span', {}, sites[row.platform] || row.platform), make('span', {}, row.items + ' 条'),
        make('span', {}, ago(Date.now() / 1000 - row.created_at))))))) : make('p', {className: 'none'}, '还没有搜索记录。'));
}

// ---------- prices
const svg = (tag, attributes = {}, text) => {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
};
function niceStep(span) {
  const base = 10 ** Math.floor(Math.log10(span));
  return [1, 2, 2.5, 5, 10].map((unit) => unit * base).find((step) => span / step <= 4);
}
function chart(points, goal) {
  const holder = make('div', {className: 'chart'});
  const draw = () => {
    const width = holder.clientWidth, height = 200, left = 56, right = 72, top = 12, bottom = 26;
    if (!width) return;
    const values = points.map((point) => point.value).concat(goal ?? []);
    let low = Math.min(...values), high = Math.max(...values);
    if (low === high) { low *= .9; high = high * 1.1 || 1; }
    const step = niceStep(high - low);
    low = Math.max(0, Math.floor(low / step) * step);
    high = Math.ceil(high / step) * step;
    const first = points[0].time, last = points.at(-1).time;
    const x = (time) => left + (last === first ? .5 : (time - first) / (last - first)) * (width - left - right);
    const y = (value) => top + (1 - (value - low) / (high - low)) * (height - top - bottom);
    const root = svg('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': `样本中位价，从 ${money(points[0].value)} 到 ${money(points.at(-1).value)}，共 ${points.length} 次采样`});
    for (let tick = low; tick <= high + step / 2; tick += step) root.append(
      svg('line', {class: 'gridline', x1: left, x2: width - right, y1: y(tick), y2: y(tick)}),
      svg('text', {x: left - 8, y: y(tick) + 4, 'text-anchor': 'end'}, money(tick)));
    const label = (time) => new Date(time).toLocaleDateString('zh-CN', {month: 'numeric', day: 'numeric'});
    root.append(svg('text', {x: x(first), y: height - 6, 'text-anchor': last === first ? 'middle' : 'start'}, label(first)));
    if (last !== first) root.append(svg('text', {x: x(last), y: height - 6, 'text-anchor': 'end'}, label(last)));
    if (goal != null) root.append(svg('line', {class: 'goal', x1: left, x2: width - right, y1: y(goal), y2: y(goal)}),
      svg('text', {x: left + 4, y: y(goal) - 6}, '目标 ' + money(goal)));
    root.append(svg('path', {class: 'series', d: points.map((point, index) => (index ? 'L' : 'M') + x(point.time) + ' ' + y(point.value)).join('')}));
    const end = points.at(-1);
    root.append(svg('circle', {cx: x(end.time), cy: y(end.value), r: 5}), svg('text', {class: 'end', x: x(end.time) + 10, y: y(end.value) + 4}, money(end.value)));
    const cross = svg('line', {class: 'cross', y1: top, y2: height - bottom, visibility: 'hidden'});
    const mark = svg('circle', {r: 5, visibility: 'hidden'});
    root.append(cross, mark);
    const tip = make('div', {className: 'tip', hidden: true});
    const show = (event) => {
      const at = event.clientX - root.getBoundingClientRect().left;
      const point = points.reduce((best, entry) => Math.abs(x(entry.time) - at) < Math.abs(x(best.time) - at) ? entry : best);
      for (const [node, attributes] of [[cross, {x1: x(point.time), x2: x(point.time)}], [mark, {cx: x(point.time), cy: y(point.value)}]]) {
        for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
        node.setAttribute('visibility', 'visible');
      }
      tip.replaceChildren(make('b', {}, money(point.value)), '样本中位价，' + point.count + ' 条', make('br'), new Date(point.time).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'}));
      tip.hidden = false;
      tip.style.left = Math.min(Math.max(0, x(point.time) + 12), width - tip.offsetWidth) + 'px';
      if (x(point.time) + 12 + tip.offsetWidth > width) tip.style.left = x(point.time) - tip.offsetWidth - 12 + 'px';
    };
    root.addEventListener('pointermove', show);
    root.addEventListener('pointerdown', show);
    root.addEventListener('pointerleave', () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); mark.setAttribute('visibility', 'hidden'); });
    holder.replaceChildren(root, tip);
  };
  new ResizeObserver(draw).observe(holder);
  return holder;
}

async function watchCard(watch) {
  const history = await api('price-history', {watch_id: watch.watch_id});
  const runs = history.runs || [];
  const good = runs.filter((entry) => entry.statistics?.median != null);
  const latest = good[0];
  const message = make('p', {className: 'error', role: 'alert'});
  const card = make('article', {className: 'panel watch'});
  const redraw = async () => card.replaceWith(await watchCard({...watch}));
  const sample = make('button', {type: 'button', className: 'primary', disabled: !watch.active, onclick: async () => {
    sample.disabled = true;
    sample.textContent = '正在采样';
    const result = await api('price-sample', {watch_id: watch.watch_id});
    if (result.errors?.length) {
      const error = result.errors[0];
      message.textContent = error.message + (error.suggestion || '');
      sample.disabled = false;
      sample.textContent = '采样';
    } else {
      toast(result.cached ? '还没到采样间隔，显示上次的样本' : result.observations?.length ? '已记录 ' + result.observations.length + ' 条' : '没有符合条件的商品');
      await redraw();
    }
  }}, '采样');
  const toggle = make('button', {type: 'button', onclick: async () => {
    await api('watch', {action: watch.active ? 'pause' : 'resume', watch_id: watch.watch_id});
    watch.active = !watch.active;
    await redraw();
  }}, watch.active ? '暂停' : '恢复');
  const limits = [sites[watch.platform], watch.seller && watch.seller !== 'any' && '优先' + known.seller_names[watch.seller], watch.city, watch.required_terms?.length && '包含 ' + watch.required_terms.join('、'),
    watch.excluded_terms?.length && '排除 ' + watch.excluded_terms.join('、'),
    (watch.min_price != null || watch.max_price != null) && '价格 ' + [watch.min_price != null ? money(watch.min_price) : '不限', watch.max_price != null ? money(watch.max_price) : '不限'].join(' 至 '),
    !watch.active && '已暂停'].filter(Boolean);
  card.append(make('header', {}, make('h2', {}, watch.query || watch.url), sample, toggle),
    make('div', {className: 'meta'}, limits.map((part) => make('span', {}, part))), message);
  if (!latest) {
    const failed = runs[0]?.errors?.[0];
    card.append(make('p', {className: 'note'}, failed ? '上次采样没有成功：' + failed.message : runs.length ? '采样里还没有符合条件的商品，可以放宽筛选条件。' : '还没有样本，点“采样”记录第一次。'));
    return card;
  }
  const change = latest.comparison?.sample_median_delta;
  const figure = (value, name) => make('div', {}, make('dt', {}, name), make('dd', {}, value));
  card.append(make('dl', {className: 'figures'}, figure(money(latest.statistics.median), '最近样本中位价'),
    figure(money(Math.min(...latest.observations.map((row) => row.amount))), '最近样本最低价'),
    change != null && figure(change === 0 ? '持平' : (change > 0 ? '+' : '−') + money(Math.abs(change)), '比上次样本'),
    watch.target_price != null && figure(String(latest.target_hits?.length || 0) + ' 条', '低于目标 ' + money(watch.target_price))));
  if (good.length > 1) card.append(chart(good.map((entry) => ({time: Date.parse(entry.observed_at), value: entry.statistics.median, count: entry.observations.length})).reverse(), watch.target_price));
  card.append(make('details', {}, make('summary', {}, '最近一次的 ' + latest.observations.length + ' 条商品'), make('div', {className: 'scroll'}, make('table', {},
    make('thead', {}, make('tr', {}, make('th', {}, '商品'), make('th', {}, '成色'), make('th', {className: 'n'}, '挂牌价'))),
    make('tbody', {}, [...latest.observations].sort((a, b) => a.amount - b.amount).map((row) => make('tr', {},
      make('td', {}, safeLink(row.url) ? make('a', {href: row.url, target: '_blank', rel: 'noopener noreferrer'}, row.title) : row.title),
      make('td', {}, row.condition || '未说明'), make('td', {className: 'n'}, money(row.amount)))))))));
  if (good.length > 1) card.append(make('details', {}, make('summary', {}, '历次采样'), make('div', {className: 'scroll'}, make('table', {},
    make('thead', {}, make('tr', {}, make('th', {}, '时间'), make('th', {className: 'n'}, '样本数'), make('th', {className: 'n'}, '中位价'))),
    make('tbody', {}, runs.map((entry) => make('tr', {}, make('td', {}, new Date(entry.observed_at).toLocaleString('zh-CN')),
      make('td', {className: 'n'}, String(entry.observations?.length ?? 0)), make('td', {className: 'n'}, entry.statistics?.median != null ? money(entry.statistics.median) : '未取得'))))))));
  return card;
}
async function pricesView() {
  const {watches = [], errors} = await api('watch', {action: 'list'});
  if (errors?.length) { $('watches').replaceChildren(problem({errors}, pricesView)); return; }
  $('watches').replaceChildren(...(watches.length ? await Promise.all(watches.map(watchCard)) : [make('p', {className: 'none'}, '还没有监控。新建一个，记录你关注商品的挂牌价变化。')]));
}
const marketOf = (link) => /goofish\.com/.test(link) ? 'xianyu' : /jd\.com/.test(link) ? 'jd' : 'taobao';
function watchSellers() {
  const form = $('watch-form').elements;
  fill(form.seller, [['', form.platform.value === 'xianyu' ? '优先个人' : '默认'], ...(known.sellers[form.platform.value] || []).map((name) => [name, known.seller_names[name]])]);
}
async function saveWatch(event) {
  event.preventDefault();
  const form = event.target, data = new FormData(form);
  const words = (name) => String(data.get(name) || '').split(/\s+/).filter(Boolean);
  const number = (name) => data.get(name) === '' ? null : Number(data.get(name));
  const target = String(data.get('target')).trim(), link = LINK.exec(target)?.[0];
  const result = await api('watch', {action: 'create', platform: link ? marketOf(link) : data.get('platform'), seller: link ? null : data.get('seller') || null,
    ...(link ? {url: link} : {query: target}), required_terms: words('required'), excluded_terms: words('excluded'),
    min_price: number('min'), max_price: number('max'), target_price: number('goal'), interval_minutes: Number(data.get('interval'))});
  const error = result.errors?.[0];
  form.querySelector('.error').textContent = error ? error.message : '';
  if (!error) { form.reset(); watchSellers(); form.hidden = true; await pricesView(); }
}

// ---------- shell
function choose(platforms) {
  for (const box of document.querySelectorAll('#sites input')) box.checked = platforms.includes(box.value);
  filters();
}
function route() {
  const tab = ['prices', 'recent'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'search';
  for (const name of ['search', 'prices', 'recent']) $('view-' + name).hidden = name !== tab;
  for (const link of document.querySelectorAll('nav a')) link.dataset.tab === tab ? link.setAttribute('aria-current', 'page') : link.removeAttribute('aria-current');
  if (tab !== 'search') document.body.classList.remove('reading');
  if (tab === 'prices') pricesView();
  if (tab === 'recent') recentView();
}
$('form').addEventListener('submit', submit);
$('link').addEventListener('click', connect);
$('watch-form').addEventListener('submit', saveWatch);
$('new-watch').addEventListener('click', () => { $('watch-form').hidden = false; $('watch-form').elements.target.focus(); });
$('cancel-watch').addEventListener('click', () => { $('watch-form').hidden = true; });
$('clear').addEventListener('click', async () => {
  if (!confirm('清空本机的搜索记录和缓存？价格监控不受影响。')) return;
  await api('clear');
  recentView();
});
document.addEventListener('keydown', (event) => {
  const typing = /INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName);
  if (event.key === '/' && !typing) { event.preventDefault(); location.hash = '#search'; $('q').select(); }
  if (event.key === 'Escape' && current && !typing) { const row = document.querySelector('.hit[aria-current]'); closeReader(); row?.focus(); }
  if (['ArrowDown', 'ArrowUp'].includes(event.key) && document.activeElement?.classList.contains('hit')) {
    const rows = [...document.querySelectorAll('.hit')].filter((row) => row.offsetParent);
    const next = rows[rows.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1)];
    if (next) { event.preventDefault(); next.focus(); }
  }
});
window.addEventListener('hashchange', route);

const state = await checkLink();
sites = state?.sites || {};
if (state?.goods) known = state;
const saved = recall('sites', DEFAULT_SITES);
$('sites').append(...Object.entries(sites).map(([name, label]) => make('label', {}, make('input', {type: 'checkbox', value: name, checked: saved.includes(name)}), label)));
$('sites').addEventListener('change', () => { remember('sites', chosen()); filters(); });
filters();
fill($('watch-form').elements.platform, known.goods.length ? known.goods.map((name) => [name, sites[name]]) : [['', '']]);
$('watch-form').elements.platform.addEventListener('change', watchSellers);
watchSellers();
start((await api('recent')).searches || []);
route();
if (!matchMedia('(pointer: coarse)').matches && $('view-search').hidden === false) $('q').focus();
setInterval(() => { if (!document.hidden) checkLink(); }, 20000);
