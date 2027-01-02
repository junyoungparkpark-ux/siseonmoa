// Build a small public change index from the same five groups as the news page.
// Only the checked-in first-party page script is executed, never remote code.
const fs=require('node:fs'),vm=require('node:vm'),crypto=require('node:crypto')
const news=JSON.parse(fs.readFileSync('news.json','utf8'))
const html=fs.readFileSync('index.html','utf8')
// Match the actual top-level bootstrap, never a branch inside a navigation helper.
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/gi)].map(m=>m[1]).filter(s=>s.includes('function buildStories('))
if(scripts.length!==1)throw Error('Expected one news script')
const parts=scripts[0].split(/^startNavigation\(\);loadMarkets\(\)/m)
if(parts.length!==2)throw Error('Expected one top-level browser bootstrap')
const page=parts[0]
const noop=()=>{}
const stub={value:'',hidden:true,addEventListener:noop,classList:{toggle:noop,add:noop,remove:noop},close:noop,replaceChildren:noop}
const context={payload:news,URL,console,location:{protocol:'file:'},performance:{getEntriesByType:()=>[]},document:{querySelector:()=>stub,documentElement:{dataset:{}},addEventListener:noop},localStorage:{getItem:()=>null},window:{addEventListener:noop}}

// Match the wider sample against individual headlines, not a bag of
// unrelated words across a long-running story. Never merge on one keyword.
function signals(groups,input,previous,now,tokenize){
 const hour=3600000, cutoff=now-12*hour
 const active=new Map(),index=new Map(),press=new Map(),trends=new Map()
 const ignored=/^(?:미국|중국|일본|서울|국내|장관|의원|대표|시장|부동산|정책|경제|세계|현지|추가|우려|전망|입장|대응|공식|금융|기관|만나|대상|규모|추진|확대|강화|지원|비판|외교|강조|대비|주목|진행|관심|기대|개최|예정|준비|관련|방안|이번|논의|이유|반대|찬성|어떻게|다음|올해|대한|정당|청와대|조사|가능|사상|기업|전문가|대통령실|기록|여야|정상|역대|돌파|연속|처음|대폭|사실|방문|상황|총리|회의|무엇|이슈|대책|사태|한다|필요|핵심)$/
 const keys=t=>tokenize(t).filter(k=>/[가-힣a-z]/.test(k)&&!ignored.test(k)&&!(/^\d/.test(k))).slice(0,14)
 const pairs=(t,fn)=>{
  const a=keys(t)
  for(let i=0;i<a.length;i++)for(const b of a.slice(i+1)){
   const w=a[i]
   if(w.length+b.length<5&&!/금리|환율|탄핵|임명|증시|예산|정년|관세|수출|파업|회담|법안/.test(w+b))continue
   fn(w<b?w+'|'+b:b+'|'+w)
  }
 }
 for(const g of groups){
  if(g.n<2||active.has(g.topic))continue
  active.set(g.topic,g)
  for(const a of g.items.slice(0,90)){
   const arr=[]
   pairs(a.title,k=>arr.push(k))
   for(const k of arr){
    if(!index.has(k))index.set(k,new Set())
    index.get(k).add(g.topic)
   }
  }
 }
 const match=t=>{
  const votes=new Map()
  pairs(t,k=>{
   const topics=index.get(k)
   if(!topics||topics.size>3)return
   for(const x of topics)votes.set(x,(votes.get(x)||0)+1/topics.size)
  })
  const [a,b]=[...votes].sort((a,b)=>b[1]-a[1])
  return a&&a[1]>=1&&(!b||a[1]>b[1])?a[0]:null
 }
 const remember=(name,source,at)=>{
  if(input.used?.includes(source)||!active.has(name)||!(at>=cutoff&&at<=now+600000))return
  if(!press.has(name))press.set(name,new Map())
  const sources=press.get(name)
  sources.set(source,Math.max(sources.get(source)||0,at))
 }
 for(const [name,sources] of previous?.press||[])for(const [domain,at] of sources)remember(name,domain,at)
 for(const [domain,t,mark] of input.press){
  const at=Date.parse(mark.replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/,'$1-$2-$3T$4:$5:$6Z'))
  if(at>=cutoff)remember(match(t),domain,at)
 }
 const keep=(name,traffic,started,seen)=>{
  if(active.has(name)&&traffic>0&&started>=now-24*hour&&seen>=now-4*hour&&traffic>=(trends.get(name)?.[0]||0))trends.set(name,[traffic,started,seen])
 }
 for(const [name,traffic,start,seen] of previous?.trends||[])keep(name,traffic,start,seen)
 for(const [query,volume,start,heads] of input.trends){
  const terms=keys(query),names=new Set(heads.map(match).filter(Boolean))
  const direct=match(query)
  if(direct)names.add(direct)
  if(!terms.length)continue
  const candidates=[...names].filter(x=>terms.some(k=>x.toLowerCase().includes(k)||active.get(x).items.slice(0,40).filter(a=>a.title.toLowerCase().includes(k)).length>=2))
  if(candidates.length===1)keep(candidates[0],volume,start,now)
 }
 const result={warmed:true,pressAt:input.press.length?now:previous?.pressAt||0,searchAt:input.trends.length?now:previous?.searchAt||0,
  press:[...press].map(([name,domains])=>[name,[...domains]]),trends:[...trends].map(([name,v])=>[name,...v])}
 console.log('Matched topics (external press / multi-outlet / search):',result.press.length,result.press.filter(x=>x[1].length>=2).length,result.trends.length)
 return result
}

const checkOnly=process.argv.includes('--check')
const rankFile='rank-input.tmp'
const sample=fs.existsSync(rankFile)?JSON.parse(fs.readFileSync(rankFile,'utf8')):{press:[],trends:[]}
context.makeSignals=(stories,tokenize)=>signals(stories,sample,news.monitor.ranking,news.monitor.checkedAt,tokenize)
const top=vm.runInNewContext(page+`
 const recent=fromGdelt(payload,payload.updatedAt).filter(a=>withinDays(a,3,payload.updatedAt))
 addRows(recent,payload.updatedAt)
 const grouped=buildStories(groups(data.filter(a=>withinDays(a,3,payload.updatedAt)))).stories
 payload.monitor.ranking=makeSignals(grouped,tokens)
 const now=payload.monitor.checkedAt
 const featured=grouped.filter(g=>stamp(g.lead)>=now-72*3600000&&marketEvent(g,now)!=='')
 const ranking=scopeRanking(rankContext(payload.monitor.ranking,now),featured)
 const latest=Math.max(0,...featured.map(g=>stamp(g.lead)))
 featured.map(g=>({name:g.topic,score:topicPriority(g,latest,ranking),time:stamp(g.lead),outlets:new Set(g.items.map(a=>a.src)).size,urls:g.items.slice(0,80).map(a=>a.url)}))
 .sort((a,b)=>b.score-a.score||b.time-a.time||a.name.localeCompare(b.name,'ko')).slice(0,5).filter(x=>x.outlets>=3)
`,context,{timeout:18000})
const hash=s=>crypto.createHash('sha256').update(s).digest('hex').slice(0,16)
const stories=top.map(x=>({id:hash(x.name),urls:x.urls.map(hash),at:x.time}))
if(!Number.isSafeInteger(news.updatedAt)||!Number.isSafeInteger(news.monitor.checkedAt)||
   stories.length>5||!stories.every(x=>Number.isSafeInteger(x.at)&&x.urls.length>=3&&x.urls.length<=80))
 throw Error('Incomplete news notification index')
const payload={schema:1,updatedAt:news.updatedAt,stories}
if(checkOnly){
 console.log('Notification generation passed:',stories.length,'stories for',new Date(payload.updatedAt).toISOString())
 process.exit(0)
}
if(fs.existsSync(rankFile)){
 fs.writeFileSync('news-ranked.tmp',JSON.stringify(news,null,1)+'\n')
 fs.renameSync('news-ranked.tmp','news.json')
 fs.unlinkSync(rankFile)
}
fs.writeFileSync('updates.tmp',JSON.stringify(payload)+'\n')
fs.renameSync('updates.tmp','updates.json')
console.log('Updated public story index:',stories.length)
