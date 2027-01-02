import fs from 'node:fs';
import vm from 'node:vm';

const args = new Set(process.argv.slice(2));
const checkAll = args.size === 0 || args.has('--all');
const checkPolls = checkAll || args.has('--polls');
const checkHistory = checkAll || args.has('--history');
const checkNews = checkAll || args.has('--news');
const checkMarkets = checkAll || args.has('--markets');

const html = fs.readFileSync('index.html', 'utf8');

function extractFrontendValidator(source) {
  const dayMatch = source.match(/const day=t=>[^\n]+/);
  if (!dayMatch) throw new Error('Could not locate day() helper in index.html');
  const start = source.indexOf('function pollRecords(raw){');
  const end = source.indexOf('\nlet pollRevision=', start);
  if (start < 0 || end < 0) {
    throw new Error('Could not locate pollRecords/pollDataValid in index.html');
  }
  const mStart = source.indexOf("const marketCities='");
  const mEnd = source.indexOf('\nfunction tile(', mStart);
  const tStart = source.indexOf('const townGu=');
  const tEnd = source.indexOf('\nasync function loadTowns(', tStart);
  if (mStart < 0 || mEnd < 0 || tStart < 0 || tEnd < 0) {
    throw new Error('Could not locate market/housing/town validators in index.html');
  }
  const snippet = [
    dayMatch[0],
    source.slice(start, end),
    source.slice(mStart, mEnd),
    source.slice(tStart, tEnd),
    'globalThis.__exports = { day, pollRecords, pollDataValid, marketCities, marketURL, validMarkets, checkedDashboard, townGu, checkedTowns };',
  ].join('\n');
  const context = vm.createContext({ Date, Number, Array, Set, URL, Math, Object, JSON, RegExp });
  vm.runInContext(snippet, context, { filename: 'index.html#validators' });
  return context.__exports;
}

function checkHtmlScriptsSyntax(source) {
  let count = 0;
  for (const match of source.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)) {
    const code = match[1].trim();
    if (!code) continue;
    new vm.Script(code, { filename: `index.html#script-${++count}` });
  }
  if (count === 0) throw new Error('No inline scripts found in index.html');
  console.log(`index.html inline script syntax ok (${count} script block(s))`);
}

function validatePolls(validator) {
  const text = fs.readFileSync('polls.json', 'utf8');
  if (text.length > 650000) {
    throw new Error(`polls.json exceeds index.html 650KB limit (${text.length} bytes)`);
  }
  const raw = JSON.parse(text);
  if (!Number.isSafeInteger(raw.revision) || raw.revision <= 1) {
    throw new Error(`polls.json revision must be an integer > 1 (got ${raw.revision})`);
  }
  if (!validator.pollDataValid(raw)) {
    const records = validator.pollRecords(raw) || [];
    const failed = [];
    for (const rec of records) {
      const probe = rec.separatePresidential
        ? { schema: raw.schema, revision: raw.revision, records: [raw.records[0]], separatePolls: [rec] }
        : { schema: raw.schema, revision: raw.revision, records: [rec] };
      if (!validator.pollDataValid(probe)) failed.push(rec?.id || '<unknown>');
    }
    throw new Error(
      `index.html pollDataValid(polls.json) FAILED! Failing records: ${failed.length ? failed.join(', ') : '(top-level schema or duplicate id)'}`
    );
  }
  const records = validator.pollRecords(raw);
  // Regression: an optional empty note once hid the entire poll feed.
  const sample = raw.records.find(r => r.questions.length);
  if (sample) {
    const probe = structuredClone(sample);
    const q = probe.questions[0];
    const accepted = () => validator.pollDataValid({schema: 1, records: [probe]});
    q[3] ??= null;
    q[4] = '';
    if (!accepted()) throw new Error('Optional blank poll note rejected');
    q[4] = '<tag>';
    if (accepted()) throw new Error('Markup in poll note accepted');
    q[4] = '';
    const url = q[1];
    q[1] = 'http://example.org/';
    if (accepted()) throw new Error('Insecure poll source accepted');
    q[1] = url;
    q[2][0][1] = 101;
    if (accepted()) throw new Error('Invalid poll answer accepted');
  }
  // The app's alert reader must accept every snapshot accepted by the page.
  const worker = fs.readFileSync('sw.js', 'utf8');
  const scope = vm.createContext({URL, self: {registration: {scope: 'https://example.org/'}, addEventListener() {}}});
  vm.runInContext(worker, scope, {filename: 'sw.js', timeout: 1000});
  const keys = scope.notificationPollKeys(raw, validator.day(Date.now())).map(x => x.key);
  if (new Set(keys).size !== records.length) throw new Error('Missing or duplicate poll notification keys');
  console.log('Poll notification reader passed (' + keys.length + ' unique surveys)');
  console.log(`polls.json passed index.html pollDataValid (revision=${raw.revision}, records=${records.length})`);
  return raw;
}

function validateHistory(pollsRaw) {
  if (!fs.existsSync('poll-history.json')) {
    throw new Error('poll-history.json is missing');
  }
  const payload = JSON.parse(fs.readFileSync('poll-history.json', 'utf8'));
  if (payload.schema !== 1 || !Array.isArray(payload.series) || !payload.registrations || typeof payload.registrations !== 'object') {
    throw new Error('poll-history.json schema/series/registrations invalid');
  }
  const validURL = value => { try { return new URL(value).protocol === 'https:'; } catch { return false; } };
  const text = value => typeof value === 'string' && value.length > 0;
  const validRow = row => Array.isArray(row) && row.length === 5 &&
    /^\d{4}-\d\d-\d\d$/.test(row[0]) && Number.isFinite(Date.parse(row[0])) &&
    text(row[1]) && row.slice(2, 4).every(n => Number.isFinite(n) && n >= 0 && n <= 100) &&
    row[2] + row[3] <= 100.2 && validURL(row[4]);

  const invalidSeries = [];
  for (const s of payload.series) {
    const ok = s && [s.agency, s.client, s.method, s.population].every(text) &&
      Array.isArray(s.trend) && s.trend.length > 0 && s.trend.every(validRow);
    if (!ok) invalidSeries.push(s?.agency || '<unknown>');
  }
  if (invalidSeries.length) {
    throw new Error(`poll-history.json has invalid series rejected by index.html: ${invalidSeries.join(', ')}`);
  }
  if (pollsRaw) {
    const keyOf = p => JSON.stringify([p.agency, p.client, p.method, p.population]);
    const histKeys = new Set(payload.series.map(keyOf));
    const missing = [...pollsRaw.records, ...(pollsRaw.separatePolls || [])]
      .filter(p => !histKeys.has(keyOf(p)))
      .map(p => p.id);
    if (missing.length) {
      throw new Error(`poll-history.json is missing series keys for polls.json records: ${missing.join(', ')}`);
    }
  }
  console.log(`poll-history.json passed index.html archive validator (series=${payload.series.length})`);
}

function validateNews(validator) {
  if (!fs.existsSync('news.json')) {
    throw new Error('news.json is missing');
  }
  const text = fs.readFileSync('news.json', 'utf8');
  if (text.length > 5000000) {
    throw new Error(`news.json exceeds index.html 5MB limit (${text.length} bytes)`);
  }
  const news = JSON.parse(text);
  const at = Number(news.updatedAt);
  if (!Array.isArray(news.articles) || news.articles.length === 0) {
    throw new Error('news.json has no articles');
  }
  if (!Number.isSafeInteger(at) || at <= 0 || at > Date.now() + 600000) {
    throw new Error(`news.json updatedAt invalid: ${at}`);
  }
  if (news.pollData && !validator.pollDataValid(news.pollData)) {
    throw new Error('news.json embedded pollData failed index.html pollDataValid()');
  }
  console.log(`news.json passed contract check (articles=${news.articles.length}, bytes=${text.length}, updatedAt=${new Date(at).toISOString()})`);
}

function validateMarkets(validator) {
  if (!fs.existsSync('markets.json')) {
    throw new Error('markets.json is missing');
  }
  const text = fs.readFileSync('markets.json', 'utf8');
  if (text.length > 500000) {
    throw new Error(`markets.json exceeds 500KB limit (${text.length} bytes)`);
  }
  const raw = JSON.parse(text);
  if (!validator.validMarkets(raw)) {
    throw new Error('markets.json failed index.html validMarkets()');
  }
  if (!raw.housing || !validator.checkedDashboard(raw.housing, raw.seoul)) {
    throw new Error('markets.json housing failed index.html checkedDashboard()');
  }
  const a = raw.housing.analytics;
  if (a) {
    if (!Array.isArray(a.tiers) || a.tiers.length !== 5) {
      throw new Error('markets.json housing.analytics.tiers must have 5 tiers');
    }
    const covered = a.tiers.flatMap(t => t.districts || []);
    if (covered.length !== 25 || new Set(covered).size !== 25 || !validator.marketCities.every(g => covered.includes(g))) {
      throw new Error('markets.json housing.analytics.tiers must partition all 25 Seoul districts');
    }
    for (const t of a.tiers) {
      if (![t.saleWeek, t.sale4w, t.saleYtd, t.leaseWeek, t.lease4w].every(Number.isFinite) || !Array.isArray(t.weeks) || t.weeks.length !== 6) {
        throw new Error(`Invalid tier analytics entry: ${t?.id}`);
      }
    }
    if (!Array.isArray(a.metro) || a.metro.length < 3) {
      throw new Error('markets.json housing.analytics.metro must include at least Seoul/Gyeonggi/Incheon');
    }
    if (!Array.isArray(a.macro?.rows) || a.macro.rows.length < 12 || !a.macro.sources?.every(([, u]) => validator.marketURL(u))) {
      throw new Error('markets.json housing.analytics.macro invalid');
    }
    if (!Array.isArray(a.sentiment?.gauges) || a.sentiment.gauges.length !== 4 ||
        !a.sentiment.gauges.every(g => Number.isFinite(g.value) && Array.isArray(g.spark) && g.spark.length >= 2 && validator.marketURL(g.url))) {
      throw new Error('markets.json housing.analytics.sentiment.gauges invalid');
    }
    if (a.radar) {
      if (!Number.isInteger(a.radar.newHighCount) || !Number.isInteger(a.radar.dropCount) ||
          !a.radar.sources?.every(([, u]) => validator.marketURL(u))) {
        throw new Error('markets.json housing.analytics.radar invalid');
      }
    }
  }
  if (fs.existsSync('neighborhoods.json')) {
    const towns = JSON.parse(fs.readFileSync('neighborhoods.json', 'utf8'));
    if (!validator.checkedTowns(towns)) {
      throw new Error('neighborhoods.json failed index.html checkedTowns()');
    }
  }
  console.log(
    `markets.json passed index.html validMarkets + checkedDashboard (us=${raw.us.date}, seoul=${raw.seoul.date}, analytics=${Boolean(a)})`
  );
}

checkHtmlScriptsSyntax(html);
const validator = extractFrontendValidator(html);
let pollsRaw = null;
if (checkPolls) pollsRaw = validatePolls(validator);
if (checkHistory) validateHistory(pollsRaw);
if (checkNews) validateNews(validator);
if (checkMarkets) validateMarkets(validator);
