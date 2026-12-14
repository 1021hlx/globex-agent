const $ = s => document.querySelector(s)
const esc = v => String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const paths = {
 book:'M12 6Q6 3 2 5v14q4-2 10 1 6-3 10-1V5q-4-2-10 1v14',
 map:'M3 5l6-2 6 2 6-2v16l-6 2-6-2-6 2zM9 3v16m6-14v16',
 lab:'M9 3h6m-5 0v7L4 19q-1 2 2 2h12q3 0 2-2l-6-9V3M8 14h8',
 notes:'M19 13v7a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h7m7-3 4 4-10 10-5 1 1-5zM16 4l4 4',
 search:'M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0m-2 6 6 6',
 moon:'M20 14A9 9 0 0 1 10 3a9 9 0 1 0 10 11Z', sun:'M17 12a5 5 0 1 0-10 0 5 5 0 0 0 10 0M12 1v2m0 18v2M1 12h2m18 0h2M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2',
 down:'M6 9l6 6 6-6',left:'M15 6l-6 6 6 6',right:'M9 6l6 6-6 6',
 time:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
 flag:'M6 3h12v18l-6-4-6 4z',play:'M6 4l13 8-13 8z',pause:'M7 4v16M17 4v16',
 trace:'M9 3h6v5H9zM3 16h6v5H3zm12 0h6v5h-6zM12 8v4H6v4m6-4h6v4',
 code:'M7 6l-6 6 6 6m10-12 6 6-6 6M14 3l-4 18',
 copy:'M8 8h13v13H8zM4 16H3V3h13v1',close:'M5 5l14 14M19 5 5 19',
 expand:'M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6',
 check:'M4 12l5 5L20 6',menu:'M3 6h18M3 12h18M3 18h18',
 folder:'M2 5h8l2 3h10v12H2z',list:'M4 6h1m4 0h12M4 12h1m4 0h12M4 18h1m4 0h12',
 help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 0-1 2m0 3h.01',
 target:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0m-5 0a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 12h.01',
 dict:'M4 3h16v18H4zM8 3v18m4-13h4m-4 4h3',arrow:'M3 12h18m-7-7 7 7-7 7'
}
function icon(name,n=18){
 return `<svg width="${n}" height="${n}" viewBox="0 0 24 24" fill="${name==='play'?'currentColor':'none'}" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`
}
const btn=(action,name,title)=>`<button class="ico" data-act="${action}" aria-label="${title}" title="${title}">${icon(name)}</button>`
const logo=`<svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true"><path fill="#13ab91" d="M2 10 18 2l16 8-16 8z"/><path fill="#117c70" d="M2 14l16 8 16-8v6l-16 8-16-8z"/><path fill="#1b3949" d="m2 24 16 8 16-8v4l-16 8-16-8z"/><path fill="white" d="m12 10 6-3 6 3-6 3z"/></svg>`
let book, page, current, step=0, timer, toastTimer, queue=Promise.resolve()
const modal=$('#modal'), root=$('#page')
const tabs=[['lesson','book','课程学习'],['ROADMAP','map','学习路线'],['LABS','lab','实验室'],['NOTES','notes','笔记本']]
const extra=[['GLOSSARY','dict','术语表'],['QUESTIONS','help','我的疑问'],['PROGRESS','target','学习档案'],['README','folder','读本说明']]
function notify(msg){
 $('#status').textContent=msg
 clearTimeout(toastTimer)
 toastTimer=setTimeout(()=>$('#status').textContent='',3200)
}
async function request(url,opts){
 const res=await fetch(url,opts)
 if(!res.headers.get('content-type')?.includes('json')) throw Error('请从本机地址打开学习站')
 const data=await res.json()
 if(!res.ok) throw Error(data.error)
 return data
}
function record(type,value,id=current.id){
 const task=queue.then(async()=>{
   book=await request('/record',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type,value,id})})
   sidebar()
 })
 queue=task.catch(e=>notify('未保存 · '+e.message))
 return task
}
const href=id=>'#lesson/'+id
const link=(id,text)=>`<a href="${href(id)}">${esc(text)}</a>`
function header(){
 $('#top').innerHTML=`<div class="brand">${btn('menu','menu','课程目录')}<a href="#README">${logo}源码研习室</a></div>
 <nav>${tabs.map(([id,i,t])=>`<a href="#${id}" class="${page===id?'selected':''}">${icon(i)}${t}</a>`).join('')}</nav>
 <div class="tools"><button class="search" data-act="search">${icon('search',17)}<span>搜索课程、源码…</span><kbd>Ctrl K</kbd></button>
 ${btn('theme',document.body.classList.contains('night')?'sun':'moon','切换主题')}</div>`
}
function sidebar(){
 const {lessons,state}=book
 const groups=[...new Set(lessons.map(l=>l.group))]
 const side=$('#side'), closed=[...side.querySelectorAll('details:not([open])')].map(d=>d.dataset.idx)
 const active=page==='lesson'?current.id:null
 side.innerHTML=`<a href="#README" class="project"><span>${icon('code',19)}</span>${esc(book.title)}</a>
 <div class="row small"><span>阅读进度</span><strong>${state.done.length} / ${lessons.length} 课</strong></div>
 <progress max="${lessons.length}" value="${state.done.length}"></progress>
 <div class="directory"><h4>课程目录</h4>${groups.map((g,i)=>{
 const rows=lessons.filter(l=>l.group===g)
 return `<details data-idx="${i}" ${closed.includes(String(i))&&!rows.some(l=>l.id===active)?'':'open'}>
 <summary>${esc(g)}${icon('down',15)}</summary>
 ${rows.map(l=>`<a href="${href(l.id)}" class="lesson ${active===l.id?'active':''}"><span class="num ${state.done.includes(l.id)?'read':''}">${state.done.includes(l.id)?icon('check',14):l.id}</span>${esc(l.title)}${state.stars.includes(l.id)?icon('flag',13):''}</a>`).join('')}</details>`
 }).join('')}</div>
 <div class="extra">${extra.map(([id,i,t])=>`<a class="${page===id?'active':''}" href="#${id}">${icon(i,17)}${t}</a>`).join('')}</div>`
}
// 用等距投影绘制各个节点。图形仅用于说明步骤，数值由课程提供。
function tile(i){
 const k=i%4
 const [a,b,c]=[['#7473ef','#4446bc','#d3d4ff'],['#17b79c','#07806e','#a1f4d9'],['#f6a242','#c2641c','#ffe1a2'],['#5198f6','#285aca','#bedfff']][k]
 const slab=(y,top,left,right)=>`<g transform="translate(0 ${y})"><path d="M16 45 60 22l44 23-44 23Z" fill="${top}" stroke="white" stroke-width="1.4"/><path d="M16 45 60 68v8L16 53Z" fill="${left}"/><path d="M60 68l44-23v8L60 76Z" fill="${right}"/></g>`
 const glyph=[
 `<g stroke="${a}" stroke-width="2.5"><path d="M15 41l9-5m-2 9 9-5m-2 9 9-5m-2 9 9-5m40 0 9 5m-2-9 9 5m-2-9 9 5M77 52l9 5"/></g>
 ${slab(-10,'url(#g'+i+')',a,b)}
 <path fill="white" d="M60 21Q62 33 83 35 63 37 60 49 57 37 37 35 57 33 60 21"/><path fill="white" d="M77 18l2 5 7 1-7 2-2 5-2-5-7-2 7-1z"/>`,
 `${slab(-9,c,a,b)}${slab(-21,'url(#g'+i+')',a,b)}
 <path d="M43 24l14 7 22-13" stroke="white" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`,
 `<path d="M31 26 60 10l29 16-29 16Z" fill="url(#g${i})"/><path d="M31 26l29 16v30L31 56Z" fill="${a}"/><path d="M60 42l29-16v30L60 72Z" fill="${b}"/>
 <path d="M31 26l29 16 29-16M60 42v30M46 18l29 16v11" stroke="#fff5d9" stroke-width="2" fill="none"/><path d="M38 43l11 6v6l-11-6Z" fill="white"/>`,
 `<path d="m31 21 51-12 6 5v43L37 71l-6-5z" fill="${b}"/><path d="M37 26l51-12v43L37 71Z" fill="url(#g${i})"/>
 <path d="M44 36l13-3m-13 11 31-8m-31 17 24-6" stroke="white" stroke-width="3" stroke-linecap="round"/>
 <circle cx="80" cy="56" r="14" fill="${b}" stroke="white" stroke-width="2"/><path d="m74 56 4 4 8-9" fill="none" stroke="white" stroke-width="3"/>`][k]
 return `<svg viewBox="0 0 120 106" aria-hidden="true"><defs><linearGradient id="g${i}" x2=".45" y2="1"><stop stop-color="${c}"/><stop offset="1" stop-color="${a}"/></linearGradient></defs>
 <path d="M9 68 60 41l51 27-51 27Z" fill="${b}" opacity=".09"/>
 ${slab(12,'#fff','#dce4ec','#c8d4e2')}${slab(5,c,a,b)}${glyph}</svg>`
}
function trace(){
 const steps=current.steps
 return `<section class="trace"><div class="row"><h2>${icon('trace',20)}调用链演示</h2>
 <button class="play" data-act="play"></button></div>
 <div class="nodes">${steps.map(([label],i)=>`<button data-step="${i}" class="node">${tile(i)}<span>${esc(label)}</span></button>`).join('')}</div>
 <div class="tracefoot"><div id="detail" aria-live="polite"></div><div class="arrows">${btn('prev','left','上一步')}<span id="counter"></span>${btn('next','right','下一步')}</div></div></section>`
}
function showStep(n){
 const steps=current.steps
 step=(n+steps.length)%steps.length
 document.querySelectorAll('.node').forEach((node,i)=>node.setAttribute('aria-pressed',i===step))
 const [,text,value,id]=steps[step]
 $('#detail').innerHTML=`<code>${esc(value)}</code><span>${esc(text)}</span><a href="${href(id)}" title="进入对应课程">第 ${esc(id)} 课 ↗</a>`
 $('#counter').textContent=(step+1)+' / '+steps.length
 $('.play').innerHTML=timer?icon('pause',14)+'暂停':icon('play',14)+'播放演示'
}
function stop(){clearInterval(timer);timer=null}
function codePanel(){
 const l=current
 return `<div class="codebox"><div class="file"><button class="position" data-act="position" title="复制源码位置 · ${esc(l.path)}:${l.first}">${esc(l.path)}</button>${btn('copy','copy','复制代码')}${btn('expand','expand','放大源码')}</div>
 <pre>${l.colored.split('\n').map((s,i)=>`<span class="line"><i>${l.first+i}</i>${s}</span>`).join('')}</pre></div>`
}
function lessonPage(){
 const l=current,index=book.lessons.indexOf(l),prev=book.lessons[index-1],next=book.lessons[index+1]
 return `<div class="row crumb"><div><a href="#README">${esc(book.title)}</a>${icon('right',14)}${esc(l.group)}${icon('right',14)}第 ${l.id} 课</div>
 <div><button data-act="stars" id="star"></button><button data-act="write">${icon('notes',16)}记笔记</button></div></div>
 <h1>${esc(l.title)}</h1>
 <div class="intro">${l.intro}</div>
 <div class="meta">${icon('time',15)}约 ${esc(l.minutes)} 分钟 <b>·</b> ${icon('code',16)}${esc(l.path.split('/').pop())} <b>·</b> L${l.first}–${l.last}</div>
 ${trace()}
 <div class="row sourceTitle"><h2>${icon('code',22)}源码精读</h2><button data-act="wrap">${icon('list',16)}<span>自动换行</span></button></div>
 <div class="split">${codePanel()}<div class="explain prose">${l.explain}</div></div>
 <section class="prose more">${l.more}</section>
 <section class="quiz"><h2>${icon('target',21)}随堂自测</h2><h3>${esc(l.quiz.question)}</h3>
 ${l.quiz.options.map((x,i)=>`<button data-answer="${i}"><b>${'ABCDEFG'[i]}</b>${esc(x)}</button>`).join('')}
 <div id="feedback" role="status">${book.state.passed.includes(l.id)?'本题曾答对，可重新练习。':''}</div></section>
 <footer>${prev?link(prev.id,'← 上一课'):'<a href="#ROADMAP">学习路线</a>'}<button class="primary" data-act="done" id="done"></button>${next?link(next.id,'下一课 →'):'<a href="#LABS">前往实验室 →</a>'}</footer>`
}
function controls(){
 for(const [type,selector,title,on] of [['stars','#star','收藏','已收藏'],['done','#done','标记已读','已读 · 撤销']]){
   const el=$(selector)
   if(!el) continue
   const yes=book.state[type].includes(current.id)
   el.innerHTML=icon(type==='done'?'check':'flag',16)+(yes?on:title)
   el.setAttribute('aria-pressed',yes)
 }
}
function show(){
 stop()
 modal.close()
 document.body.classList.remove('menu')
 const [view,id]=location.hash.slice(1).split('/')
 page=Object.hasOwn(book.docs,view)?view:'lesson'
 current=book.lessons.find(l=>l.id===(id||book.state.current))||book.lessons[0]
 document.title=(page==='lesson'?current.title:book.title)+' · 源码研习室'
 header(); sidebar()
 if(page==='lesson'){
   root.innerHTML=lessonPage()
   showStep(0);controls()
   if(book.state.current!==current.id) record('current',true)
   const terms=[...new DOMParser().parseFromString(book.docs.GLOSSARY,'text/html').querySelectorAll('li')]
   for(const code of root.querySelectorAll('.prose code')){
     const entry=terms.find(t=>t.querySelector('code')?.textContent===code.textContent)
     if(entry){code.title=entry.textContent;code.tabIndex=0;code.className='term'}
   }
 } else {
   const saved=book.lessons.filter(l=>book.state.stars.includes(l.id))
   const panel=page==='NOTES'||page==='QUESTIONS'?`<button data-act="write" class="primary">${icon('notes')}记录第 ${current.id} 课${page==='NOTES'?'笔记':'疑问'}</button>`:''
   const extra=page==='PROGRESS'?`<h2>我的收藏</h2>${saved.map(l=>'<p>'+link(l.id,l.id+' · '+l.title)+'</p>').join('')||'还没有收藏课程。'}`:''
   root.innerHTML=`<section class="prose doc">${book.docs[page]}${panel}${extra}<footer>${link(current.id,'继续阅读 · '+current.title)}</footer></section>`
 }
 window.scrollTo(0,0)
}
function popup(title,body,wide=false){
 stop()
 if($('.play')) showStep(step)
 modal.className=wide?'wide':''
 modal.innerHTML=`<div class="row"><h2>${title}</h2>${btn('close','close','关闭')}</div>${body}`
 if(!modal.open)modal.showModal()
}
function search(){
 popup('全书搜索','<input type="search" placeholder="输入标题、术语或函数名" aria-label="搜索内容"><div id="results"></div>')
 const field=modal.querySelector('input')
 field.focus()
 field.oninput=()=>{
   const q=field.value.toLowerCase().trim()
   const items=book.lessons.map(l=>[href(l.id),l.id+'  '+l.title,l.raw]).concat(
     Object.entries(book.docs).map(([key,html])=>{const d=new DOMParser().parseFromString(html,'text/html');return ['#'+key,d.querySelector('h1')?.textContent||key,d.body.textContent]}))
   $('#results').innerHTML=items.filter(([,t,v])=>(t+' '+v).toLowerCase().includes(q)).map(([h,t,v])=>{
     const pos=v.toLowerCase().indexOf(q)
     return `<a href="${h}">${esc(t)}${q&&pos>=0?'<small>'+esc(v.slice(Math.max(0,pos-22),pos+45))+'</small>':''}</a>`
   }).join('')||'<p>未找到匹配内容</p>'
 }
 field.oninput()
 field.onkeydown=e=>{if(e.key==='Enter')$('#results a')?.click()}
}
function write(){
 popup('第 '+current.id+' 课 · '+esc(current.title),`<form><select aria-label="记录类型"><option value="NOTES">学习笔记</option><option value="QUESTIONS" ${page==='QUESTIONS'?'selected':''}>待解疑问</option></select>
 <textarea required maxlength="4000" aria-label="正文" placeholder="写下你的理解或问题，请勿填写敏感信息"></textarea>
 <button class="primary">保存到本地</button></form>`)
 $('textarea').focus()
 $('form').onsubmit=async e=>{
   e.preventDefault()
   const key=$('select').value, b=e.submitter
   b.disabled=true
   try{await record(key,$('textarea').value);modal.close();if(page===key)show();notify('已写入 '+key+'.md')}
   finally{b.disabled=false}
 }
}
document.addEventListener('click',async e=>{
 const a=e.target.closest('a')
 if(a){
   modal.close();document.body.classList.remove('menu')
   if(a.hash===location.hash)window.scrollTo(0,0)
   return
 }
 const button=e.target.closest('button')
 if(!button)return
 const {act,step:n,answer}=button.dataset
 if(button.id==='shade'||act==='menu')document.body.classList.toggle('menu')
 if(n!==undefined||act==='prev'||act==='next'){
   stop();showStep(n!==undefined?Number(n):step+(act==='next'?1:-1))
 }
 if(answer!==undefined){
   const {quiz}=current,yes=Number(answer)===quiz.answer
   for(const b of document.querySelectorAll('[data-answer]'))b.className=''
   button.className=yes?'correct':'wrong'
   $('#feedback').textContent=yes?'答对了！'+quiz.why:'再想一想。'+quiz.why
   if(yes)await record('passed',true)
 }
 switch(act){
 case 'play':
   if(timer)stop()
   else{
     if(step===current.steps.length-1)step=0
     timer=setInterval(()=>{if(step+1===current.steps.length-1)stop();showStep(step+1)},2400)
   }
   showStep(step);break
 case 'theme':localStorage.setItem('theme',document.body.classList.toggle('night')?'night':'day');header();break
 case 'search':search();break
 case 'close':modal.close();break
 case 'write':write();break
 case 'expand':popup('源码 · L'+current.first+'–'+current.last,codePanel(),true);break
 case 'wrap':button.setAttribute('aria-pressed',$('.codebox').classList.toggle('wrap'));break
 case 'position':
   try{await navigator.clipboard.writeText(current.path+':'+current.first);notify('已复制源码路径和行号')}catch{notify('请在源码放大视图查看路径')}
   break
 case 'copy':
   try{await navigator.clipboard.writeText(current.code);notify('代码已复制')}catch{notify('请选中代码后复制')}
   break
 case 'stars':case 'done':
   button.disabled=true
   try{await record(act,!book.state[act].includes(current.id));controls()}finally{button.disabled=false}
 }
})
document.addEventListener('keydown',e=>{
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&book){e.preventDefault();if(!modal.open)search()}
 if(e.key==='Escape')document.body.classList.remove('menu')
})
document.body.classList.toggle('night',localStorage.getItem('theme')==='night')
request('/book').then(data=>{
 book=data
 window.addEventListener('hashchange',show)
 show()
}).catch(e=>root.textContent='读本载入失败 · '+e.message)
