// Build a small public change index from the same five groups as the news page.
// Only the checked-in first-party page script is executed, never remote code.
const fs=require('node:fs'),vm=require('node:vm'),crypto=require('node:crypto')
const news=JSON.parse(fs.readFileSync('news.json','utf8'))
const html=fs.readFileSync('index.html','utf8')
const source=html.split('<script>const categories=')[1]
if(!source?.includes('if(!openTopicLink()){restoreScreen();render()}'))throw Error('Page entry point changed')
const page='const categories='+source.split('if(!openTopicLink()){restoreScreen();render()}')[0]
const noop=()=>{}
const stub={value:'',hidden:true,addEventListener:noop,classList:{toggle:noop,add:noop,remove:noop},close:noop,replaceChildren:noop}
const context={payload:news,URL,console,location:{protocol:'file:'},performance:{getEntriesByType:()=>[]},document:{querySelector:()=>stub,documentElement:{dataset:{}},addEventListener:noop},localStorage:{getItem:()=>null},window:{addEventListener:noop}}
const top=vm.runInNewContext(page+`
 const recent=fromGdelt(payload,payload.updatedAt).filter(a=>withinDays(a,3,payload.updatedAt))
 const grouped=buildStories(groups(recent)).stories
 const latest=Math.max(...grouped.map(g=>stamp(g.lead)))
 grouped.map(g=>({name:g.topic,score:topicPriority(g,latest),time:stamp(g.lead),outlets:new Set(g.items.map(a=>a.src)).size,urls:g.items.slice(0,80).map(a=>a.url)}))
 .sort((a,b)=>b.score-a.score||b.time-a.time||a.name.localeCompare(b.name,'ko')).slice(0,5).filter(x=>x.outlets>=3)
`,context,{timeout:18000})
const hash=s=>crypto.createHash('sha256').update(s).digest('hex').slice(0,16)
const stories=top.map(x=>({id:hash(x.name),urls:x.urls.map(hash),at:x.time}))
if(!news.updatedAt||!stories.every(x=>Number.isFinite(x.at)))throw Error('Incomplete data')
const payload={schema:1,updatedAt:news.updatedAt,stories}
fs.writeFileSync('updates.tmp',JSON.stringify(payload)+'\n')
fs.renameSync('updates.tmp','updates.json')
console.log('Updated public story index:',stories.length)
