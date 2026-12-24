import fs from 'node:fs';
import vm from 'node:vm';

const args = new Set(process.argv.slice(2));
const checkAll = args.size === 0 || args.has('--all');
const checkPolls = checkAll || args.has('--polls');
const checkHistory = checkAll || args.has('--history');
const checkNews = checkAll || args.has('--news');

const html = fs.readFileSync('index.html', 'utf8');

function extractFrontendValidator(source) {
  const dayMatch = source.match(/const day=t=>[^\n]+/);
  if (!dayMatch) throw new Error('Could not locate day() helper in index.html');
  const start = source.indexOf('function pollRecords(raw){');
  const end = source.indexOf('\nlet pollRevision=', start);
  if (start < 0 || end < 0) {
    throw new Error('Could not locate pollRecords/pollDataValid in index.html');
  }
  const snippet = `${dayMatch[0]}\n${source.slice(start, end)}\nglobalThis.__exports = { day, pollRecords, pollDataValid };`;
  const context = vm.createContext({ Date, Number, Array, Set, URL, Math, Object, JSON, RegExp });
  vm.runInContext(snippet, context, { filename: 'index.html#pollDataValid' });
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

checkHtmlScriptsSyntax(html);
const validator = extractFrontendValidator(html);
let pollsRaw = null;
if (checkPolls) pollsRaw = validatePolls(validator);
if (checkHistory) validateHistory(pollsRaw);
if (checkNews) validateNews(validator);
