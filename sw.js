'use strict'
const root=self.registration.scope
const url=path=>new URL(path,root).href
const prefix='siseonmoa-shell-',shell=prefix+'20261217-1',preferences='siseonmoa-alerts-1'
const assets=['manifest.webmanifest','icons/icon-192.png','icons/icon-512.png','icons/maskable-512.png','icons/apple-touch-icon.png','icons/badge.png','icons/favicon.png','icons/install.png','images/front-civic.webp'].map(url)
const page=url('./')
self.addEventListener('install',event=>event.waitUntil((async()=>{
 const c=await caches.open(shell)
 await c.addAll([page,...assets].map(x=>new Request(x,{cache:'reload'})))
 await self.skipWaiting()
})()))
self.addEventListener('activate',event=>event.waitUntil((async()=>{
 for(const k of await caches.keys())if(k.startsWith(prefix)&&k!==shell)await caches.delete(k)
 await self.clients.claim()
})()))
// Keep the last working shell. News, polls and article links are never served from here.
self.addEventListener('fetch',event=>{
 const req=event.request,u=new URL(req.url)
 if(req.method!=='GET'||u.origin!==self.location.origin||!u.href.startsWith(root))return
 const key=u.origin+u.pathname
 if(req.mode==='navigate'&&(key===page||key===url('index.html'))){
  event.respondWith((async()=>{
   const c=await caches.open(shell)
   try{
    const r=await fetch(req,{cache:'no-cache',signal:AbortSignal.timeout(9000)})
    if(!r.ok||r.redirected||!r.headers.get('content-type')?.includes('text/html'))return (await c.match(page))||r
    // Only a canonical page can replace the offline shell.
    if((await r.clone().text()).includes('id="pollBanner"'))await c.put(page,r.clone()).catch(()=>{})
    return r
   }catch{return (await c.match(page))||Response.error()}
  })())
 }else if(assets.includes(key)){
  event.respondWith(caches.open(shell).then(async c=>(await c.match(key))||fetch(req)))
 }
})
const stateKey=url('app-notification-state')
const defaults=()=>({polls:false,stories:false,pollKeys:[],previous:[],checked:0,reported:0,revision:0})
async function readState(){
 const r=await (await caches.open(preferences)).match(stateKey)
 return r?await r.json():defaults()
}
async function saveState(s){
 const c=await caches.open(preferences)
 await c.put(stateKey,new Response(JSON.stringify(s),{headers:{'Content-Type':'application/json'}}))
}
async function getData(path){
 const res=await fetch(url(path)+'?minute='+Math.floor(Date.now()/60000),{cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer',signal:AbortSignal.timeout(10000)})
 if(!res.ok)throw Error('Server not ready')
 const body=await res.text()
 if(body.length>650000)throw Error('Unexpected file size')
 return JSON.parse(body)
}
const day=t=>new Date(t+9*3600000).toISOString().slice(0,10)
async function send(channel,title,body){
 await self.registration.showNotification(title,{body,tag:'siseonmoa-'+channel,icon:url('icons/icon-192.png'),badge:url('icons/badge.png'),lang:'ko',data:{channel}})
}
async function pollsChanged(s,baseline){
 const p=await getData('polls.json')
 if(!Number.isSafeInteger(p.revision)||p.revision<s.revision||!Array.isArray(p.records)||!p.records.length)throw Error('Poll snapshot')
 const valid=p.records.filter(q=>Number.isSafeInteger(q.regNo)&&q.release<=day(Date.now())&&q.trend?.at(-1)?.[0]===q.release&&Number.isFinite(q.unsure)&&[2,3].every(i=>Number.isFinite(q.trend.at(-1)[i]))&&Math.abs(q.trend.at(-1)[2]+q.trend.at(-1)[3]+q.unsure-100)<=.31)
 if(!valid.length||valid.length!==p.records.length)throw Error('Poll details')
 const fresh=valid.filter(q=>!s.pollKeys.includes(q.regNo)&&q.release>=day(Date.now()-86400000))
 if(!baseline&&s.revision&&fresh.length)await send('polls','새 여론조사 발표','새로운 전국 조사 '+fresh.length+'건이 올라왔어요. 조사별 결과를 확인하세요.')
 s.pollKeys=Array.from(new Set([...s.pollKeys,...valid.map(q=>q.regNo)])).slice(-200)
 s.revision=p.revision
}
async function storiesChanged(s,baseline){
 const feed=await getData('updates.json')
 if(feed.schema!==1||!Number.isSafeInteger(feed.updatedAt)||!Array.isArray(feed.stories)||feed.stories.length>5)throw Error('News snapshot')
 if(feed.updatedAt<=s.checked&&!baseline)return
 if(!feed.stories.length)return
 const known=new Set(s.previous.flatMap(x=>x.urls))
 const unseen=feed.stories.filter(x=>x.at>Date.now()-12*3600000&&x.at>s.checked&&x.urls.filter(u=>!known.has(u)).length>=3)
 if(!baseline&&s.checked&&unseen.length&&Date.now()-s.reported>3600000){
  await send('stories','주요 뉴스 업데이트','여러 언론사가 다룬 주요 주제에 새로운 보도가 모였어요.')
  s.reported=Date.now()
 }
 s.previous=feed.stories
 s.checked=feed.updatedAt
}
async function configure(s){
 if(!self.registration.periodicSync)return false
 try{
  if(!s.polls&&!s.stories){await self.registration.periodicSync.unregister('moa-changes');return false}
  await self.registration.periodicSync.register('moa-changes',{minInterval:12*3600000})
  return true
 }catch{return false}
}
let sequence=Promise.resolve(),last=0
async function perform(msg){
 const s=await readState()
 if(msg.type==='set'&&['polls','stories'].includes(msg.channel)&&typeof msg.enabled==='boolean'){
  if(msg.enabled){
   if(self.Notification?.permission!=='granted')throw Error('Permission needed')
   if(!s[msg.channel])await (msg.channel==='polls'?pollsChanged:storiesChanged)(s,true)
  }
  s[msg.channel]=msg.enabled
  await saveState(s)
  s.periodic=await configure(s)
  return s
 }
 if(msg.type==='state'){
  try{s.periodic=(await self.registration.periodicSync?.getTags())?.includes('moa-changes')||false}catch{}
  return s
 }
 if(msg.type==='check'&&(s.stories||s.polls)&&self.Notification?.permission==='granted'&&Date.now()-last>40000){
  last=Date.now()
  await Promise.allSettled([s.polls&&pollsChanged(s,false),s.stories&&storiesChanged(s,false)])
  await saveState(s)
 }
 return s
}
function run(msg){
 const pending=sequence.then(()=>perform(msg))
 sequence=pending.catch(()=>{})
 return pending
}
self.addEventListener('message',event=>{
 if(!event.source?.url?.startsWith(root)||!event.data?.type)return
 const port=event.ports[0]
 event.waitUntil(run(event.data).then(s=>port?.postMessage({polls:s.polls,stories:s.stories,periodic:!!s.periodic}),()=>port?.postMessage({error:true})))
})
self.addEventListener('periodicsync',event=>{
 if(event.tag==='moa-changes')event.waitUntil(run({type:'check'}))
})
self.addEventListener('notificationclick',event=>{
 event.notification.close()
 const dest=event.notification.data?.channel==='polls'?'polls':'all'
 event.waitUntil((async()=>{
  const clients=await self.clients.matchAll({type:'window'})
  const tab=clients.find(c=>c.url.startsWith(root))
  if(tab){await tab.focus();tab.postMessage({type:'open',dest});return}
  await self.clients.openWindow(url('./?app=1#'+dest))
 })())
})
