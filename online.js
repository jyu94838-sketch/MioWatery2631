/* MioWatery human contacts. AI group replies use the inviting client's configured API, not the online server. */
window.mioOnlineInit = ({getState,getStack,R,go,back,esc,toast,hm,iosSheet,fsEditor,pickWall,mioReadVisionFile,rolePool,replyRole,groupThought,cssSource,cssSourceMenu,openAlias}) => {
  if(window.mioOnlineOpen)return;
  const S=new Proxy({}, {get:(_,k)=>getState()[k]});
  const DEFAULT = 'https://mio-online-production.up.railway.app';
  const $n = id => document.getElementById(id);
  const shown = name => getStack().at(-1) === name;
  const key = () => 'mio-online-account:' + S.activeUserProfile;
  const local = () => {try{return JSON.parse(localStorage.getItem(key())||'null')}catch{return null}};
  const prefsKey = peer => 'mio-online-style:'+ S.activeUserProfile+':'+peer;
  const prefs = peer => {try{return JSON.parse(localStorage.getItem(prefsKey(peer))||'{}')}catch{return {}}};
  const setPrefs = (peer,p) => localStorage.setItem(prefsKey(peer), JSON.stringify(p));
  let active=null, listBusy=false, chatBusy=false, records=[], cursor=0, readThrough=0, groupReaders=[], more=false, myProfile=null, baseReady=false, friendPool=[],listOwner='',listSignature='',chatLoaded=false;
  const identity = () => S.activeUserProfile+':'+(local()?.id||'');
  const chatCache=new Map(),outboxes=new Map(),sending=new Set();
  const chatKey=p=>JSON.stringify([p.owner,p.group?'group':'friend',p.id]);
  const clearKey=p=>'mio:cleared:'+chatKey(p);
  function cleared(p){try{return Number(localStorage.getItem(clearKey(p)))||0}catch{return 0}}
  function filterHistory(p){const limit=cleared(p);if(!limit)return;cursor=Math.max(cursor,limit);records=records.filter(m=>m.id>limit);if(!records.length)more=false}
  const outbox=p=>{const k=chatKey(p);if(!outboxes.has(k))outboxes.set(k,[]);return outboxes.get(k)};
  let netDbPromise;
  function netDb(){return netDbPromise||(netDbPromise=new Promise(resolve=>{try{const req=indexedDB.open('mio-online-cache-v1',1);req.onupgradeneeded=()=>req.result.createObjectStore('chats');req.onsuccess=()=>resolve(req.result);req.onerror=req.onblocked=()=>resolve(null)}catch(_){resolve(null)}}))}
  async function diskChat(k,value,remove=false){try{const db=await netDb();if(!db)return null;return await new Promise(resolve=>{const tx=db.transaction('chats',value||remove?'readwrite':'readonly'),s=tx.objectStore('chats'),req=remove?s.delete(k):value?s.put(value,k):s.get(k);req.onsuccess=()=>resolve(req.result||null);req.onerror=()=>resolve(null);tx.onabort=()=>resolve(null)})}catch(_){return null}}
  const diskSaved=new Map();
  function persistChat(k,c){if(!c.chatLoaded)return;const stamp=Date.now();if(stamp-(diskSaved.get(k)||0)<2000)return;diskSaved.set(k,stamp);diskChat(k,{...c,savedAt:stamp})}
  function restoreChat(peer){const k=chatKey(peer);diskChat(k).then(c=>{if(!c||Date.now()-c.savedAt>7*86400000||!valid()||active!==peer||chatLoaded||records.length)return;records=c.records||[];cursor=c.cursor||0;readThrough=c.readThrough||0;groupReaders=c.groupReaders||[];more=!!c.more;filterHistory(peer);chatLoaded=true;renderChat(true);pollChat()})}
  function cacheChat(){if(!active||active.owner!==identity())return;const k=chatKey(active);chatCache.delete(k);chatCache.set(k,{records:records.slice(-40),cursor,readThrough,groupReaders,more:more||records.length>40,chatLoaded});persistChat(k,chatCache.get(k));while(chatCache.size>16)chatCache.delete(chatCache.keys().next().value)}
  let alertOwner='',alertCounts=new Map(),alertBusy=false,alertTimer=0;
  let friendUnread=[];
  let contactGroupOwner='',contactGroups=[],contactGroupBusy=false,contactGroupChecked=0;
  function drawOnlineContactGroups(){
    const rows=$n('mio-contact-online-group-rows'),title=$n('mio-contact-group-title');if(!rows||!title)return;
    const owner=identity(),groups=owner===contactGroupOwner?contactGroups:[];rows.replaceChildren();title.textContent='群聊 '+((Number(title.dataset.local)||0)+groups.length);
    for(const g of groups){const row=document.createElement('div');row.className='row mio-contact-group-row';row.tabIndex=0;row.setAttribute('role','button');row.innerHTML='<div class="av">群</div><div><p>'+esc(g.name||'联机群聊')+'</p><small>联机群聊 · '+Number(g.member_count||0)+' 位成员'+(Number(g.unread)>0?' · '+Number(g.unread)+' 条未读':'')+'</small></div>';const open=()=>{if(owner===identity())openFriend({...g,group:true})};row.onclick=open;row.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open()}};rows.appendChild(row)}
  }
  window.mioRenderOnlineContactGroups=async()=>{
    const owner=identity();if(owner!==contactGroupOwner){contactGroupOwner=owner;contactGroups=[];contactGroupChecked=0}drawOnlineContactGroups();
    if(!local()||document.hidden||!shown('app')||!$n('mio-contact-online-group-rows')||contactGroupBusy||Date.now()-contactGroupChecked<6000)return;
    contactGroupBusy=true;contactGroupChecked=Date.now();try{const d=await api('/groups');if(owner!==identity())return;contactGroups=(d.groups||[]).filter(g=>g.accepted);drawOnlineContactGroups()}catch(_){}finally{contactGroupBusy=false}
  };
  window.mioContactNotices=()=>{
    const body=$n('abody');if(!body||$n('atitle')?.textContent!=='联系人')return;
    const owner=identity(),uid=S.activeUserProfile;
    const friends=owner===alertOwner?friendUnread:[];
    const aliases=(S.personas||[]).filter(p=>p.boundUser===uid&&p.mioRoleAliasOf&&!p.mioRoleRevealed&&!p.blocked&&(S.chats?.[p.id]||[]).some(m=>m.role==='assistant'&&!m.recalled&&Number(m.t)>(p.mioAliasSeen||0)));
    $n('mio-contact-notices')?.remove();if(!friends.length&&!aliases.length)return;
    const box=document.createElement('div');box.id='mio-contact-notices';
    const add=(label,count,run)=>{const b=document.createElement('button');b.type='button';b.className='mio-contact-notice';b.innerHTML='<span class="mio-contact-dot"></span><span>'+esc(label)+'</span><small>'+count+'</small><span>›</span>';b.onclick=run;box.appendChild(b)};
    if(friends.length)add('联机好友给您发送了消息',friends.reduce((n,f)=>n+Number(f.unread),0),()=>{if(owner!==identity())return;if(friends.length===1)openFriend(friends[0]);else iosSheet({title:'联机未读消息',items:friends.map(f=>({label:f.name+' · '+f.unread+' 条未读',av:pic(f),run:()=>{if(owner===identity())openFriend(f)}}))})});
    if(aliases.length)add('有陌生好友给您发送了消息',aliases.length,()=>{if(uid!==S.activeUserProfile)return;if(aliases.length===1)openAlias?.(aliases[0]);else iosSheet({title:'陌生好友',items:aliases.map(p=>({label:p.name,run:()=>{if(uid===S.activeUserProfile)openAlias?.(p)}}))})});
    body.prepend(box);
  };
  function showFriendAlert(friend,owner,others=0){
    if(owner!==identity()||S.cfg?.notifyPopup===false||document.hidden)return;
    let b=$n('mio-net-notice');
    if(!b){b=document.createElement('button');b.type='button';b.id='mio-net-notice';b.setAttribute('aria-live','polite');document.body.appendChild(b)}
    b.innerHTML='<div class="av">'+pic(friend)+'</div><div class="bt"><b>'+esc(friend.name||'联机好友')+'</b><span>联机消息 · '+Number(friend.unread)+' 条未读'+(others?' · 另 '+others+' 位好友有新消息':'')+'</span></div>';
    b.onclick=()=>{b.classList.remove('on');if(owner===identity()&&local())openFriend(friend)};
    b.classList.add('on');clearTimeout(alertTimer);alertTimer=setTimeout(()=>b.classList.remove('on'),4800);
  }
  async function pollFriendAlerts(){
    const owner=identity();
    if(owner!==alertOwner){alertOwner=owner;alertCounts.clear();friendUnread=[];$n('mio-net-notice')?.classList.remove('on');window.mioContactNotices()}
    if(!local()||document.hidden||alertBusy)return;
    alertBusy=true;
    try{
      const data=await api('/friends',undefined,local().token,10000);
      if(owner!==identity()||document.hidden)return;
      const next=new Map(),incoming=[];
      for(const f of (data.links||[])){
        if(!f.accepted)continue;
        const n=Math.max(0,Number(f.unread)||0),viewing=valid()&&!active.group&&active.id===f.id;
        next.set(f.id,viewing?0:n);
        if(!viewing&&n>(alertCounts.get(f.id)||0))incoming.push(f);
      }
      alertCounts=next;
      friendUnread=(data.links||[]).filter(f=>f.accepted&&Number(f.unread)>0&&!(valid()&&!active.group&&active.id===f.id));window.mioContactNotices();
      if(incoming.length)showFriendAlert(incoming.sort((a,b)=>Number(b.unread)-Number(a.unread))[0],owner,incoming.length-1);
    }catch(_){}finally{alertBusy=false}
  }
  let aiState=null,aiChecked=0,aiBusy=false,aiAbort=null;
  const botKey=gid=>'mio-online-ai:'+identity()+':'+gid;
  function botMap(gid){try{return JSON.parse(localStorage.getItem(botKey(gid))||'{}')}catch{return {}}}
  function setBotMap(gid,m){localStorage.setItem(botKey(gid),JSON.stringify(m))}
  const memoryKey=()=> 'mio-online-memory:'+identity();
  function memoryPrefs(){try{return JSON.parse(localStorage.getItem(memoryKey())||'{}')}catch{return {}}}
  function setMemoryPref(bid,value){const p=memoryPrefs();if(value)p[bid]=value;else delete p[bid];localStorage.setItem(memoryKey(),JSON.stringify(p))}
  async function memoryConsent(peer){if(active!==peer||!valid())return;try{const state=await api('/groups/'+peer.id+'/ai');if(active!==peer||!valid())return;const allow=!state.memory_allowed;if(!confirm(allow?'允许本群今后的文字和联机昵称作为角色单聊背景记忆？只在所有成员同时授权后生效，可随时撤回。不会传入图片或其他私聊。':'撤回群聊记忆共享授权？之后单聊不再读取本群记忆。'))return;await api('/groups/'+peer.id+'/ai/memory-consent',{allowed:allow});if(active===peer&&valid()){aiChecked=0;pollAI(true);toast(allow?'已允许群聊记忆共享':'已停止群聊记忆共享')}}catch(e){notice(e)}}
  window.mioOnlineMemory=async pid=>{const owner=identity(),token=local()?.token;if(!token)return[];const p=memoryPrefs(),selected=Object.entries(p).filter(([bid,x])=>x.pid===pid&&botMap(x.gid)[bid]===pid).slice(-3);const out=await Promise.all(selected.map(async([bid,x])=>{try{const r=await api('/groups/'+x.gid+'/ai/'+bid+'/memory',undefined,token,4000);return r.allowed&&r.messages?.length?{group:r.group,messages:r.messages}:null}catch(_){return null}}));return owner===identity()?out.filter(Boolean):[]};
  function aiBanner(){const el=$n('net-ai-banner');if(!el)return;el.hidden=!valid()||!active.group||!aiState||!aiState.bots.length;if(el.hidden)return;el.innerHTML='<span>'+esc(aiState.ready?'AI 角色主动参与 · '+aiState.bots.length+' 位':('AI 角色等待群成员授权 '+aiState.consented+'/'+aiState.total))+'</span><button type="button">'+(aiState.allowed?'停止授权':'授权 AI 参与')+'</button>';el.querySelector('button').onclick=()=>aiConsent(active)}
  async function aiConsent(peer){if(!peer?.group||active!==peer||!valid())return;try{const state=await api('/groups/'+peer.id+'/ai');if(active!==peer||!valid())return;const allow=!state.allowed;if(!confirm(allow?'允许本群之后的文字消息和联机昵称发送到邀请者自行配置的 AI 模型服务，用于角色主动回复。不会发送图片、API 密钥或私聊记录。全部成员同意后才开始；可随时撤回。':'撤回后将停止本群 AI 角色自动回复。确认撤回？'))return;await api('/groups/'+peer.id+'/ai/consent',{allowed:allow});if(!allow)aiAbort?.abort();if(active===peer&&valid()){aiChecked=0;await pollAI(true);toast(allow?'已允许 AI 参与':'已撤回 AI 授权')}}catch(e){notice(e)}}
  async function inviteRole(peer){if(active!==peer||!valid())return;try{const state=await api('/groups/'+peer.id+'/ai'),mapping=botMap(peer.id),used=new Set(state.bots.filter(b=>b.owner===local()?.id).map(b=>mapping[b.id])),pool=(rolePool?.()||[]).filter(p=>!used.has(p.id));if(active!==peer||!valid())return;if(!pool.length)return toast('没有可邀请的角色，请先创建角色');iosSheet({title:'邀请 AI 角色',items:pool.map(p=>({label:p.name+(p.ready?'':'（未配置 API）'),av:pic(p),run:async()=>{if(!p.ready)return toast('请先配置该角色的聊天 API');if(!confirm('邀请 '+p.name+' 加入？群成员都会看到角色昵称和头像。所有成员授权后，打开此群时角色可主动回复，消耗你的聊天 API 额度。'))return;const owner=identity();let avatar='';try{if(p.avatar)avatar=await compress(p.avatar,256,160000)}catch(_){}try{if(owner!==identity()||active!==peer||!valid())return;const b=await api('/groups/'+peer.id+'/ai/invite',{name:p.name,avatar});if(owner!==identity())return;const m=botMap(peer.id);m[b.id]=p.id;setBotMap(peer.id,m);aiChecked=0;await pollAI(true);toast('角色已入群，等待成员授权')}catch(e){notice(e)}}}))})}catch(e){notice(e)}}
  async function aiRoles(peer){try{const state=await api('/groups/'+peer.id+'/ai');if(active!==peer||!valid())return;iosSheet({title:'群内 AI 角色',items:state.bots.map(b=>({label:b.name+' · AI'+(b.owner===local()?.id?'（我的角色 · 记忆'+(memoryPrefs()[b.id]?'开启':'关闭')+'）':''),av:pic(b),run:()=>{if(b.owner!==local()?.id)return;const pid=botMap(peer.id)[b.id],enabled=!!memoryPrefs()[b.id];iosSheet({title:b.name+' · 角色设置',items:[{label:(enabled?'关闭':'开启')+'群聊记忆带入单聊',run:()=>{if(!pid)return toast('此设备未绑定该角色');setMemoryPref(b.id,enabled?null:{gid:peer.id,pid});toast(enabled?'已关闭群聊记忆':'已开启；全体成员授权后生效')}},{label:'移出群聊',red:1,run:async()=>{if(!confirm('将 '+b.name+' 移出群聊？历史消息仍保留。'))return;try{await api('/groups/'+peer.id+'/ai/'+b.id+'/remove',{});const m=botMap(peer.id);delete m[b.id];setBotMap(peer.id,m);setMemoryPref(b.id,null);aiChecked=0;pollAI(true)}catch(e){notice(e)}}}]})}}))})}catch(e){notice(e)}}
  async function pollAI(force=false){if(!valid()||!active.group||document.hidden||aiBusy||(!force&&Date.now()-aiChecked<8000))return;const peer=active,owner=identity(),authToken=local()?.token;aiBusy=true;aiChecked=Date.now();let token='',bid='';try{const state=await api('/groups/'+peer.id+'/ai');if(active!==peer||owner!==identity()||!valid())return;aiState=state;aiBanner();if(!state.ready||!state.bots.length||!replyRole)return;const map=botMap(peer.id),pool=rolePool?.()||[],bots=state.bots.filter(b=>b.owner===local()?.id&&pool.some(p=>p.id===map[b.id]&&p.ready));if(!bots.length)return;const bot=bots[Math.floor(Math.random()*bots.length)];bid=bot.id;const d=await api('/groups/'+peer.id+'/ai/'+bid+'/claim',{});if(!d.job)return;token=d.job.token;if(active!==peer||owner!==identity()||!valid())return;const ctrl=new AbortController();aiAbort=ctrl;const timer=setTimeout(()=>ctrl.abort(),90000);let reply='';try{reply=String(await replyRole(map[bid],d.job.messages,ctrl.signal)||'').trim().slice(0,1200)}finally{clearTimeout(timer);if(aiAbort===ctrl)aiAbort=null}if(active!==peer||owner!==identity()||!valid()||!reply||reply==='[SKIP]')return;await api('/groups/'+peer.id+'/ai/'+bid+'/reply',{token,content:reply});token='';pollChat()}catch(e){if(e.name!=='AbortError'&&active===peer&&owner===identity()&&valid()&&token)toast('角色暂时无法回复：'+e.message)}finally{if(token&&authToken)api('/groups/'+peer.id+'/ai/'+bid+'/skip',{token,content:'skip'},authToken).catch(()=>{});aiBusy=false}}
  const safeImage = s => /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/.test(s||'');
  const pic = p => {const fallback=Array.from(String(p?.name||'?'))[0]||'?',src=String(p?.avatar||'').trim().replace(/^data:image\/jpg;/i,'data:image/jpeg;');return safeImage(src)?'<img src="'+esc(src)+'" alt="" data-net-avatar="'+esc(fallback)+'" decoding="async">':esc(fallback)};
  document.addEventListener('error',e=>{const img=e.target;if(img?.matches?.('img[data-net-avatar]'))img.replaceWith(document.createTextNode(img.dataset.netAvatar||'?'))},true);
  let profilePollAt=0,profilePollBusy=false,profileCache=new Map(),profileOwner='';
  async function pollProfiles(force=false){if(!valid()||profilePollBusy||(!force&&Date.now()-profilePollAt<20000))return;const peer=active,owner=identity();profilePollBusy=true;profilePollAt=Date.now();try{const [me,data]=await Promise.all([api('/me'),api(peer.group?'/groups/'+peer.id+'/members':'/friends')]);if(active!==peer||!valid()||identity()!==owner)return;const before=JSON.stringify([myProfile,[...profileCache]]);myProfile=me;const list=peer.group?data.members:data.links;profileCache=new Map((list||[]).map(x=>[x.id,x]));profileOwner=owner;if(!peer.group){const f=profileCache.get(peer.id);if(f){peer.name=f.name;peer.avatar=f.avatar}}if(before!==JSON.stringify([myProfile,[...profileCache]]))renderChat(false)}catch(_){}finally{profilePollBusy=false}}
  const conversationPath=(p,kind)=>p.group?'/groups/'+p.id+'/'+kind:'/'+kind+'/'+p.id;
  const sharedReads=new Map();
  function api(path,body,token=local()?.token,timeoutMs=15000){
    const share=body===undefined&&['/me','/friends','/groups'].includes(path),k=share?JSON.stringify([token,path]):null;
    if(share&&sharedReads.has(k))return sharedReads.get(k);
    const request=apiRequest(path,body,token,timeoutMs);if(share){sharedReads.set(k,request);const clear=()=>{if(sharedReads.get(k)===request)sharedReads.delete(k)};request.then(clear,clear)}return request;
  }
  async function apiRequest(path,body,token,timeoutMs){
    const ctrl=new AbortController(),timeout=setTimeout(()=>ctrl.abort(),timeoutMs);
    try{
      const r=await fetch(DEFAULT+path,{method:body===undefined?'GET':'POST',headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:ctrl.signal,cache:'no-store'});
      const d=await r.json();if(!r.ok){const e=new Error(typeof d.detail==='string'?d.detail:'请求失败');e.status=r.status;throw e}return d;
    }finally{clearTimeout(timeout)}
  }
  const notice=e=>toast(e?.name==='AbortError'?'联机连接超时，请重试':e?.message||'联机请求失败');
  function action(path,peer){return api(path,{peer}).then(()=>refreshList()).catch(notice)}
  function pickImage(cb){const i=document.createElement('input');i.type='file';i.accept='image/*';i.onchange=async()=>{if(!i.files[0])return;try{const src=await mioReadVisionFile(i.files[0]);cb(await compress(src,1000,800000))}catch(e){notice(e)}};i.click()}
  async function compress(src,max,limit){
    const im=await new Promise((resolve,reject)=>{const i=new Image();if(/^https?:\/\//i.test(src)){i.crossOrigin='anonymous';i.referrerPolicy='no-referrer'}i.onload=()=>resolve(i);i.onerror=()=>reject(new Error('图片无法读取'));i.src=src}),cv=document.createElement('canvas'),k=Math.min(1,max/Math.max(im.width,im.height));cv.width=Math.max(1,Math.round(im.width*k));cv.height=Math.max(1,Math.round(im.height*k));const ctx=cv.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,cv.width,cv.height);ctx.drawImage(im,0,0,cv.width,cv.height);let data=cv.toDataURL('image/jpeg',.8);while(data.length>limit&&cv.width>32&&cv.height>32){const tmp=document.createElement('canvas');tmp.width=cv.width;tmp.height=cv.height;tmp.getContext('2d').drawImage(cv,0,0);cv.width=Math.floor(cv.width*.75);cv.height=Math.floor(cv.height*.75);ctx.drawImage(tmp,0,0,cv.width,cv.height);data=cv.toDataURL('image/jpeg',.72)}if(data.length>limit)throw new Error('图片过大');return data;
  }
  const stickerSource=s=>/^(?:https?:\/\/|data:image\/(?:jpeg|jpg|png|webp|gif|bmp|avif);base64,)/i.test(s||'');
  async function prepareSticker(src){
    src=String(src||'').trim().replace(/^data:image\/jpg;/i,'data:image/jpeg;');
    // Already-local supported stickers need no canvas read or remote request.
    if(safeImage(src)&&src.length<=800000)return src;
    return compress(src,500,800000);
  }
  function localStickerFallback(peer){
    iosSheet({title:'外链图片无法读取',items:[
      {label:'保存原图后从相册选择发送',run:()=>{if(!valid()||active!==peer)return;pickImage(src=>{if(valid()&&active===peer)prepareSticker(src).then(data=>{if(valid()&&active===peer)send(data,'',true)}).catch(notice)})}},
      {label:'取消',run:()=>{}}
    ]});
  }
  const root=document.createElement('section');root.id='v-mio-online';root.className='view';root.innerHTML='<div class="bar"><button class="bk" data-back>‹</button><h2>联机</h2><button class="ib2" id="net-new" aria-label="添加好友">＋</button></div><div class="body" id="net-list"></div>';document.body.appendChild(root);
  const chat=document.createElement('section');chat.id='v-mio-online-chat';chat.className='view';chat.innerHTML='<div class="bar"><button class="bk" data-back>‹</button><h2 id="net-title"></h2><button class="ib2" id="net-search" aria-label="搜索">⌕</button><button class="ib2" id="net-menu" aria-label="聊天设置">☰</button></div><div id="net-ai-banner" hidden></div><div id="net-status" class="note" hidden></div><div id="net-msgs"></div><div id="net-inp"><button id="net-plus" aria-label="发送图片">＋</button><div class="ib"><textarea id="net-ta" rows="1" placeholder="输入一条信息"></textarea><button id="net-smile" aria-label="表情包"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="9"/><path d="M8 14q4 5 8 0M9 9h.1M15 9h.1"/></svg></button><button id="net-send" aria-label="发送"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 19V5m-6 6 6-6 6 6"/></svg></button></div></div>';document.body.appendChild(chat);
  const settings=document.createElement('section');settings.id='v-mio-online-settings';settings.className='view';settings.innerHTML='<div class="bar"><button class="bk" data-back>‹</button><h2 id="net-settings-title">聊天设置</h2></div><div class="body" id="net-settings-body"></div>';document.body.appendChild(settings);
  const settingsStyle=document.createElement('style');settingsStyle.textContent='#v-mio-online-settings,#v-mio-online-settings .body{background:#f2f2f7}[data-theme=dark] #v-mio-online-settings,[data-theme=dark] #v-mio-online-settings .body{background:#000}#net-settings-body button.is-c{width:100%;text-align:left;background:transparent;border:0;font:inherit}#net-settings-body button.is-c:active{background:rgba(128,128,128,.12)}';document.head.appendChild(settingsStyle);
  const map={'v-chat':'v-mio-online-chat','msgs':'net-msgs','inp':'net-inp','ta':'net-ta','send':'net-send','plus':'net-plus','smile':'net-smile','ctitle':'net-title','cmn':'net-menu','csr':'net-search'};
  const anonButton=document.createElement('button');anonButton.id='net-anon';anonButton.type='button';anonButton.hidden=true;anonButton.style.cssText='align-self:center;color:var(--sub);font-size:12px;padding:5px 12px;border-radius:14px;background:var(--p);margin:3px';$n('net-inp').before(anonButton);
  anonButton.onclick=()=>{if(!valid()||!active.group)return;const p=prefs(active.id);p.anonymous=!p.anonymous;setPrefs(active.id,p);renderChat(false)};
  // Reuse the actual role-chat icons, including their stroke weights and sizes.
  for(const id of ['csr','cmn','plus','smile','send']){
    const source=$n(id),target=$n(map[id]);
    if(source?.querySelector('svg'))target.innerHTML=source.innerHTML;
  }
  const rewrite=s=>s.replace(/#(v-chat|msgs|inp|ta|send|plus|smile|ctitle|cmn|csr)(?![\w-])/g,(_,id)=>'#'+map[id]);
  const style=document.createElement('style');style.id='net-theme';document.head.appendChild(style);
  const alertStyle=document.createElement('style');alertStyle.textContent=`
    #mio-contact-notices{padding:2px 4px 8px;display:grid;gap:6px}#mio-contact-notices .mio-contact-notice{display:flex;align-items:center;gap:8px;text-align:left;width:100%;padding:10px 12px;background:var(--p);color:var(--ink);border-radius:12px;font-size:13px}#mio-contact-notices .mio-contact-notice>span:nth-child(2){flex:1}#mio-contact-notices small{color:var(--sub)}.mio-contact-dot{width:7px;height:7px;flex:none;border-radius:50%;background:#e34d59}
    #mio-net-notice{position:fixed;top:calc(var(--sat,env(safe-area-inset-top,0px)) + 8px);left:10px;right:10px;max-width:620px;margin:0 auto;z-index:95;display:flex;align-items:center;gap:10px;padding:10px 12px;border:0;border-radius:18px;background:var(--bg);color:var(--ink);box-shadow:0 6px 28px #0004;text-align:left;opacity:0;visibility:hidden;transform:translateY(-150%);transition:transform .3s,opacity .25s;pointer-events:none}
    #mio-net-notice.on{opacity:1;visibility:visible;transform:none;pointer-events:auto}
    #mio-net-notice .bt{min-width:0}#mio-net-notice b,#mio-net-notice span{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#mio-net-notice span{font-size:14px;color:var(--sub)}
  `;document.head.appendChild(alertStyle);
  // All three chat surfaces share the same row geometry. Media is top-aligned;
  // ordinary short text sits in the middle of the 40px avatar like a real chat.
  const mediaStyle=document.createElement('style');mediaStyle.id='mio-shared-chat-layout';
  const surfaces=['#v-chat #msgs','#v-mio-group #gc-msgs','#v-mio-online-chat #net-msgs'];
  const shared=(suffix,css)=>surfaces.map(s=>s+suffix).join(',')+'{'+css+'}';
  mediaStyle.textContent=[
    shared('','gap:17px;padding-inline:12px'),
    shared('>.r','align-items:flex-start;flex-shrink:0;margin-block:0;column-gap:12px;min-height:40px'),
    shared('>.r.first','margin-top:0'),
    shared('>.r>.av','align-self:flex-start;flex:none;margin:0'),
    shared('>.r>.col','max-width:min(78%,calc(100% - 52px));min-width:0;margin-inline:0'),
    shared('>.r.mio-no-avatar>.col','max-width:85%'),
    shared('>.r>.col>.bw','max-width:100%;min-width:0'),
    shared('>.r>.col>.bw:first-child:has(>.m:not(.stk):not(.image-msg))','margin-top:4px'),
    shared('>.r>.col>.bw>.m:not(.stk):not(.image-msg)','min-height:32px;box-sizing:border-box;min-width:0;overflow-wrap:anywhere'),
    shared(' .m.stk img','width:auto;height:auto;max-width:110px;max-height:110px;object-fit:contain;object-position:top left;margin:0;display:block'),
    shared(' .me .m.stk img','object-position:top right'),
    shared(' .m.image-msg>img','max-width:min(220px,50vw,100%);height:auto;display:block;margin:0'),
    shared(' .mio-read-stamp','flex:none')
  ].join('\n');
  const attachShared=()=>document.head.appendChild(mediaStyle);
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',attachShared,{once:true});else attachShared();
  function baseStyles(){if(baseReady)return;const copy=rules=>Array.from(rules||[]).map(rule=>{if(rule.selectorText&&rewrite(rule.selectorText)!==rule.selectorText)return rewrite(rule.selectorText)+'{'+rule.style.cssText+'}';if(rule.cssRules){const b=copy(rule.cssRules);return b?rule.cssText.slice(0,rule.cssText.indexOf('{'))+'{'+b+'}':''}return ''}).join('\n');let css='';for(const sh of document.styleSheets){if(['ucss','net-theme','mio-group-base','mio-group-theme'].includes(sh.ownerNode?.id))continue;try{css+=copy(sh.cssRules)}catch{}}const st=document.createElement('style');st.textContent=css+'\n#net-msgs{min-height:0;overflow:auto}#net-status{padding:3px 12px;text-align:center}#net-status[hidden]{display:none}#net-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#net-list .row button{margin-left:8px}';document.head.appendChild(st);baseReady=true}
  function profileForm(existing){
    const who=S.me||{},owner=identity();let photo=existing?.avatar||'';
    const el=document.createElement('div');el.className='ios-mask';el.innerHTML='<div class="ios-sh"><div class="ios-card"><div class="ios-t">联机资料</div><div style="padding:12px"><input id="net-nick" maxlength="40" placeholder="联机昵称"><button class="pill" id="net-avatar">选择联机头像</button><p class="note">联机昵称与头像会展示给好友；角色资料和 API 不会上传。</p></div></div><div class="ios-card"><button class="ios-r bold" id="net-save-profile">'+(existing?'保存':'创建联机身份')+'</button><button class="ios-r" id="net-cancel-profile">取消</button></div></div>';document.body.appendChild(el);el.querySelector('#net-nick').value=existing?.name||who.name||'';
    el.querySelector('#net-avatar').onclick=()=>pickImage(async src=>{try{photo=await compress(src,256,160000);el.querySelector('#net-avatar').textContent='已选择头像'}catch(e){notice(e)}});
    el.querySelector('#net-cancel-profile').onclick=()=>el.remove();el.querySelector('#net-save-profile').onclick=async e=>{const name=el.querySelector('#net-nick').value.trim();if(!name)return toast('请输入昵称');e.target.disabled=true;try{if(identity()!==owner)return;const d=await api(existing?'/profile':'/register',{name,avatar:photo});if(identity()!==owner)return;if(!existing)localStorage.setItem(key(),JSON.stringify({id:d.id,token:d.token}));el.remove();refreshList()}catch(err){notice(err)}finally{e.target.disabled=false}};
  }
  function restore(){const token=prompt('输入自己的联机恢复密钥（不是好友码）');if(!token)return;const owner=S.activeUserProfile;api('/me',undefined,token.trim()).then(d=>{if(owner!==S.activeUserProfile)return;localStorage.setItem(key(),JSON.stringify({id:d.id,token:token.trim()}));refreshList()}).catch(notice)}
  function editProfile(me){const owner=identity(),update=async patch=>{try{if(owner!==identity())return;const current=await api('/me');if(owner!==identity())return;await api('/profile',{name:current.name,avatar:current.avatar,...patch});if(owner===identity()){toast('联机资料已更新');refreshList()}}catch(e){notice(e)}};iosSheet({title:'编辑联机资料',items:[{label:'修改昵称',run:()=>{const name=prompt('修改联机昵称',me.name);if(name===null)return;const n=name.trim();if(!n||n.length>40)return toast('昵称请输入 1–40 个字符');update({name:n})}},{label:'修改头像',run:()=>pickImage(async src=>{try{await update({avatar:await compress(src,256,160000)})}catch(e){notice(e)}})}]})}
  function addFriend(){if(!local())return profileForm();const code=prompt('输入对方的好友码');if(!code)return;if(!/^[0-9a-f]{16}$/i.test(code.trim()))return toast('好友码格式不正确');action('/request',code.trim().toUpperCase())}
  $n('net-new').onclick=()=>{if(!local())return profileForm();iosSheet({title:'联机',items:[{label:'添加好友',run:addFriend},{label:'新建群聊',run:()=>groupPicker()}]})};
  function item(label,handler,container){const b=document.createElement('button');b.type='button';b.className='row';b.textContent=label;b.onclick=handler;container.appendChild(b);return b}
  async function groupPicker(peer=null){
    const owner=identity();try{const data=await api('/friends'),members=peer?await api('/groups/'+peer.id+'/members'):null;if(owner!==identity())return;const taken=new Set((members?.members||[]).map(x=>x.id)),pool=data.links.filter(f=>f.accepted&&!taken.has(f.id));if(pool.length<(peer?1:2))return toast(peer?'没有可邀请的新好友':'至少需要两位已添加的好友');const el=document.createElement('div');el.className='ios-mask';el.innerHTML='<div class="ios-sh"><div class="ios-card"><div class="ios-t">'+(peer?'邀请好友':'新建联机群聊')+'</div>'+(peer?'':'<input class="mio-g-name" maxlength="40" placeholder="群聊名称" value="联机群聊">')+'<div class="mio-g-pick">'+pool.map(f=>'<label class="ios-r acc"><span class="ctc-av">'+pic(f)+'</span><span class="ios-n">'+esc(f.name)+'</span><input type="checkbox" value="'+esc(f.id)+'"></label>').join('')+'</div></div><div class="ios-card"><button class="ios-r bold" data-ok>发送邀请</button><button class="ios-r" data-x>取消</button></div></div>';document.body.appendChild(el);el.querySelector('[data-x]').onclick=()=>el.remove();el.onclick=e=>{if(e.target===el)el.remove()};el.querySelector('[data-ok]').onclick=async e=>{const ids=[...el.querySelectorAll('input:checked')].map(x=>x.value);if(ids.length<(peer?1:2)||ids.length>11)return toast(peer?'请选择 1–11 位好友':'请选择 2–11 位好友');const name=el.querySelector('.mio-g-name')?.value.trim()||'联机群聊';e.target.disabled=true;try{if(owner!==identity())return;const r=await api(peer?'/groups/'+peer.id+'/invite':'/groups',peer?{peers:ids}:{name,peers:ids});if(owner!==identity())return;el.remove();toast('群邀请已发送');if(!peer)openFriend({...r,group:true});else showMembers(peer)}catch(e){notice(e)}finally{e.target.disabled=false}}}catch(e){notice(e)}
  }
  async function groupAction(g,kind){const owner=identity();try{await api('/groups/'+g.id+'/'+kind,{});if(owner===identity())refreshList()}catch(e){notice(e)}}
  const muteDurations=[[600,'10 分钟'],[3600,'1 小时'],[86400,'24 小时'],[604800,'7 天'],[2592000,'30 天']];
  function muteLabel(until){return Number(until)>Date.now()/1000?'禁言至 '+new Date(until*1000).toLocaleString():'未禁言'}
  async function moderateMember(peer,m,role){if(active!==peer||!valid()||!m.accepted||m.id===local()?.id||m.role==='owner')return;const canMute=role==='owner'||(role==='admin'&&m.role==='member'),items=[];const update=async(kind,data)=>{if(active!==peer||!valid())return;try{await api('/groups/'+peer.id+'/'+kind,{peer:m.id,...data});toast('已更新成员权限');showMembers(peer)}catch(e){notice(e)}};if(canMute){items.push(...muteDurations.map(([seconds,label])=>({label:'禁言 '+label,run:()=>update('mute',{seconds})})));if(Number(m.muted_until)>Date.now()/1000)items.push({label:'解除禁言',run:()=>update('mute',{seconds:0})})}if(role==='owner')items.push({label:m.role==='admin'?'取消管理员':'设为管理员',run:()=>update('admin',{admin:m.role!=='admin'})});if(items.length)iosSheet({title:m.name+' · '+muteLabel(m.muted_until),items})}
  async function showMembers(peer){try{const [d,ai]=await Promise.all([api('/groups/'+peer.id+'/members'),api('/groups/'+peer.id+'/ai').catch(()=>({bots:[]}))]);if(active!==peer||!valid())return;iosSheet({title:'群成员',items:[...d.members.map(m=>({label:m.name+(m.accepted?'':'（待接受）')+(m.role==='owner'?' · 群主':m.role==='admin'?' · 管理员':'')+(Number(m.muted_until)>Date.now()/1000?' · 已禁言':''),av:pic(m),run:()=>moderateMember(peer,m,d.role)})),...ai.bots.map(b=>({label:b.name+' · AI',av:pic(b),run:()=>{}}))]})}catch(e){notice(e)}}
  async function refreshList(){
    if(!shown('mio-online'))return;const box=$n('net-list'),owner=identity();if(owner!==listOwner){listOwner=owner;listSignature='';box.textContent='正在连接联机服务…'}if(listBusy)return;if(!local()){if(listSignature==='guest')return;listSignature='guest';box.innerHTML='<p class="note">创建独立联机身份后，可与其他玩家互发好友申请。</p>';item('创建联机身份',()=>profileForm(),box);item('恢复已有联机身份',restore,box);return}
    listBusy=true;try{const [me,data,gd]=await Promise.all([api('/me'),api('/friends'),api('/groups').catch(e=>({groups:[],error:e.message}))]);if(owner!==identity()||!shown('mio-online'))return;myProfile=me;friendPool=data.links.filter(f=>f.accepted);const signature=JSON.stringify([me,data,gd]);if(signature===listSignature)return;listSignature=signature;box.innerHTML='';const top=document.createElement('div');top.className='card';top.innerHTML='<div class="row"><div class="av">'+pic(me)+'</div><div><p>'+esc(me.name)+'</p><small>好友码：'+esc(me.id)+'</small></div></div>';box.appendChild(top);item('复制我的好友码',()=>{navigator.clipboard.writeText(me.id).then(()=>toast('已复制好友码')).catch(()=>prompt('复制好友码',me.id))},top);item('编辑联机资料',()=>editProfile(me),top);item('备份恢复密钥',()=>{if(confirm('恢复密钥等同于账号密码，请勿发送给任何人。确定显示？'))prompt('请私下保存此恢复密钥',local().token)},top);
      const heading=document.createElement('div');heading.className='sec';heading.textContent='联机群聊';box.appendChild(heading);item('＋ 新建群聊',()=>groupPicker(),box);if(gd.error){const status=document.createElement('p');status.className='note';status.textContent='群聊服务暂不可用：'+gd.error;box.appendChild(status)}for(const g of gd.groups){const row=document.createElement('div');row.className='row';row.innerHTML='<div class="av">群</div><div><p>'+esc(g.name)+'</p><small>'+esc(g.accepted?(g.unread?g.unread+' 条未读消息':g.member_count+' 位成员'):g.inviter_name+' 邀请你加入')+'</small></div>';if(g.accepted)row.onclick=()=>openFriend({...g,group:true});else{const yes=document.createElement('button');yes.className='pill sm';yes.textContent='接受';yes.onclick=()=>groupAction(g,'accept');row.appendChild(yes);const no=document.createElement('button');no.className='pill sm';no.textContent='拒绝';no.onclick=()=>groupAction(g,'leave');row.appendChild(no)}box.appendChild(row)}const fh=document.createElement('div');fh.className='sec';fh.textContent='联机好友 · 单聊';box.appendChild(fh);
      for(const f of data.links){const row=document.createElement('div');row.className='row';const avEl=document.createElement('div');avEl.className='av';avEl.innerHTML=pic(f);row.appendChild(avEl);const detail=document.createElement('div');detail.innerHTML='<p>'+esc(f.name)+'</p><small>'+(!f.accepted?(f.sender===me.id?'等待对方确认':'申请添加你为好友'):(f.unread?f.unread+' 条未读消息':'好友'))+'</small>';row.appendChild(detail);if(f.accepted){row.onclick=()=>openFriend(f)}else if(f.sender!==me.id){const b=document.createElement('button');b.className='pill sm';b.textContent='接受';b.onclick=()=>action('/accept',f.id);row.appendChild(b);const x=document.createElement('button');x.className='pill sm';x.textContent='拒绝';x.onclick=()=>action('/remove',f.id);row.appendChild(x)}else{const b=document.createElement('button');b.className='pill sm';b.textContent='取消';b.onclick=()=>action('/remove',f.id);row.appendChild(b)}box.appendChild(row)}
      if(!data.links.length){const p=document.createElement('p');p.className='note';p.textContent='还没有联机好友，点击右上角添加。';box.appendChild(p)}for(const f of data.blocked)item('解除拉黑：'+f.name,()=>action('/unblock',f.id),box);
    }catch(e){if(owner===identity()&&shown('mio-online')){listSignature='';box.textContent=e.message;item('重试',refreshList,box);if(e.status===401)item('恢复联机身份',restore,box)}}finally{listBusy=false}
  }
  function openFriend(f){const already=shown('mio-online-chat');cacheChat();active={...f,owner:identity()};if(myProfile?.id!==local()?.id)myProfile=null;if(profileOwner!==identity()){profileCache=new Map();profileOwner=identity()}profilePollAt=0;$n('mio-net-notice')?.classList.remove('on');aiState=null;aiChecked=0;aiAbort?.abort();const cached=chatCache.get(chatKey(active));records=cached?.records.slice()||[];cursor=cached?.cursor||0;readThrough=cached?.readThrough||0;groupReaders=cached?.groupReaders||[];more=!!cached?.more;filterHistory(active);chatLoaded=!!cached?.chatLoaded;$n('net-ta').value='';go('mio-online-chat',!already);$n('net-status').hidden=true;if(!cached)restoreChat(active);aiBanner();pollAI(true);pollProfiles(true);drainOutbox(active)}
  function valid(){return active&&active.owner===identity()&&(shown('mio-online-chat')||shown('mio-online-settings'))}
  function applyStyle(){if(!valid())return;const p=prefs(active.id),theme=(S.themes||[]).find(t=>t.id===p.theme);style.textContent=rewrite((theme?.css||'')+'\n'+(p.css||''));const wall=p.wall||'';chat.style.backgroundImage=wall?'url("'+wall.replace(/"/g,'%22')+'")':'';chat.style.backgroundSize='cover';chat.style.backgroundPosition='center';chat.classList.toggle('has-wall',!!wall);$n('net-msgs').style.setProperty('--chat-font-size',(Number(p.fontSize)||(active.group&&!style.textContent.trim()?15:14))+'px')}
  function syncMute(){if(!valid())return;const muted=!!(active.group&&active.muted);for(const id of ['net-ta','net-plus','net-smile'])$n(id).disabled=muted;$n('net-send').disabled=muted;anonButton.disabled=muted;$n('net-ta').placeholder=muted?'已被禁言 · '+muteLabel(active.muted_until):active.group&&prefs(active.id).anonymous?'以匿名身份发送消息':'输入一条信息'}
  function renderChat(scroll=true,reuse=false){if(!valid())return;const box=$n('net-msgs'),top=box.scrollTop,near=box.scrollHeight-top-box.clientHeight<130,p=prefs(active.id),old=reuse?new Map([...box.querySelectorAll('[data-net-id]')].map(el=>[el.dataset.netId,el])):new Map(),fragment=document.createDocumentFragment();const pop=!!active.group&&!!window.miaoGroupBubble&&!p.css?.trim()&&!S.themes?.find(t=>t.id===p.theme)?.css?.trim();chat.classList.toggle('miao-pop',pop);chat.classList.toggle('mio-room',!!active.group);if(active.group)window.mioTrackGroupEnd?.(box);box.classList.toggle('mio-group-messages',!!active.group);$n('net-title').textContent=active.name;
    anonButton.hidden=!active.group;anonButton.textContent=p.anonymous?'匿名发送：开启（点击关闭）':'匿名发送：关闭（点击开启）';syncMute();
    if(more){const b=document.createElement('button');b.className='msg-more';b.textContent='查看更早的消息';b.onclick=loadOlder;fragment.appendChild(b)}
    const display=[...records,...outbox(active)];display.forEach((m,i)=>{
      const me=!m.bot_id&&m.sender===local().id,prev=display[i-1];
      const day=t=>new Date(t).toDateString(),sender=x=>x.bot_id||x.sender;
      const dayChanged=!prev||day(prev.t)!==day(m.t),first=dayChanged||sender(prev)!==sender(m);
      if(dayChanged){const d=document.createElement('div');d.className='dd';d.textContent=new Date(m.t).toLocaleDateString('zh-CN',{year:'numeric',month:'long',day:'numeric',weekday:'long'});fragment.appendChild(d)}
      if(!pop&&m.t&&(!prev?.t||Math.floor(prev.t/60000)!==Math.floor(m.t/60000))){const d=document.createElement('div');d.className='wxt mio-chat-time';d.textContent=hm(m.t);fragment.appendChild(d)}
      const next=display[i+1],end=pop&&(!next||day(next.t)!==day(m.t)||sender(next)!==sender(m)||!!next.anonymous!==!!m.anonymous||next.t-m.t>300000);
      const signature=[pop,end,first,m.pending,p.avatar,p.receipts].join('|'),prior=old.get(String(m.id));if(prior&&prior._netRecord===m&&prior._netSignature===signature){fragment.appendChild(prior);return}
      const r=document.createElement('div');r.className='r '+(me?'me':'ai')+(first?' first':'');r.dataset.netId=m.id;r._netRecord=m;r._netSignature=signature;
      const a=document.createElement('div');a.className='av';const cached=profileOwner===identity()&&!m.bot_id?profileCache.get(m.sender):null;const bot=m.bot_id?aiState?.bots?.find(b=>b.id===m.bot_id):null;a.innerHTML=pic(m.anonymous?{name:'匿名'}:me?(myProfile||cached||{name:S.me?.name||'我'}):active.group?(bot||cached||{name:m.sender_name,avatar:m.sender_avatar}):active);
      if(active.group&&m.bot_id&&!m.anonymous&&groupThought){a.title='查看角色心声';a.style.cursor='pointer';a.onclick=()=>{const peer=active,owner=identity(),pid=botMap(peer.id)[m.bot_id],role=pid?(S.personas||[]).find(x=>x.id===pid&&x.boundUser===S.activeUserProfile&&!x.blocked):null,persona=role||{name:m.sender_name||bot?.name||'角色',avatar:safeImage(bot?.avatar||m.sender_avatar)?(bot?.avatar||m.sender_avatar):''};const transcript=records.filter(x=>x.id<=m.id).slice(-30).map(x=>(x.anonymous?'匿名成员':x.sender_name||'群成员')+'：'+x.content).join('\n');groupThought(persona,m,transcript,()=>valid()&&owner===identity()&&active===peer&&shown('mio-online-chat'),()=>records.filter(x=>x.bot_id===m.bot_id),false)};}
      if(p.avatar!=='first'&&p.avatar!=='none')a.style.setProperty('visibility','visible','important');
      if(p.avatar==='none'){a.style.setProperty('display','none','important');r.classList.add('mio-no-avatar')}
      const col=document.createElement('div');col.className='col';
      if(!pop&&active.group&&!me&&first){const n=document.createElement('div');n.className='nm';n.textContent=(m.sender_name||'群成员')+(m.bot_id?' · AI':'');col.appendChild(n)}
      const bw=document.createElement('div');bw.className='bw';const b=document.createElement('div');b.className='m';
      if(safeImage(m.image)){
        const img=document.createElement('img');img.loading='lazy';img.decoding='async';
        const asSticker=()=>{b.classList.remove('image-msg');b.classList.add('stk');img.className='';img.alt='表情包'};
        b.classList.add('image-msg');img.className='mio-chat-image';img.alt='聊天图片';
        if(m.sticker===1||m.sticker===true)asSticker();
        else if(m.sticker==null&&!m.content)img.onload=()=>{if(Math.max(img.naturalWidth,img.naturalHeight)<=500)asSticker()};
        img.src=m.image;b.appendChild(img);
        if(m.content){const caption=document.createElement('div');caption.textContent=m.content;b.appendChild(caption)}
      }else b.textContent=m.content;
      bw.appendChild(b);
      col.appendChild(bw);
      if(me&&m.pending){const s=document.createElement('button');s.type='button';s.className='mio-read-stamp';s.style.cssText='border:0;background:none;padding:0;font:inherit;font-size:11px;color:var(--sub)';s.textContent=m.pending==='failed'?'发送失败 · 点此重试':'发送中…';if(m.pending==='failed')s.onclick=()=>{m.pending='queued';renderChat(false);drainOutbox(active)};else s.disabled=true;bw.appendChild(s)}
      else if(me&&p.receipts!==false){const s=document.createElement('span');s.className='mio-read-stamp';s.dataset.netReceipt=m.id;s.textContent=receiptText(m);bw.appendChild(s)}
      if(pop){r.classList.toggle('pop-last',end);window.miaoGroupBubble(b,m,me?'':m.anonymous?'匿名成员':(m.sender_name||'群成员')+(m.bot_id?' · AI':''),sender(m));const receipt=bw.querySelector('[data-net-receipt]');if(receipt){receipt.className='pop-count';b.querySelector('.pop-time').appendChild(receipt);formatGroupReceipt(receipt,m)}}
      if(active.group)window.mioGroupTranslation?.(col,m,null);
      r.append(a,col);fragment.appendChild(r)
    });
    if(!display.length){const d=document.createElement('div');d.className='dd';d.textContent=!chatLoaded?($n('net-status').hidden?'正在加载聊天记录…':'聊天记录暂未加载成功，请点击上方重试'):active.group?'群聊已建立，等待好友加入并发送消息':'已成为好友，发条消息吧';fragment.appendChild(d)}box.replaceChildren(fragment);if(reuse)refreshReceipts();if(scroll&&(near||!top))box.scrollTop=box.scrollHeight;else box.scrollTop=top;
  }
  function receiptText(m){return active.group?('已读 '+groupReaders.filter(x=>x.joined_after<m.id&&x.cursor>=m.id).length+' 人'):(m.read_at||m.id<=readThrough?'已读':'未读')}
  function formatGroupReceipt(el,m){
    const text=receiptText(m),count=Number(text.match(/\d+/)?.[0]||0);
    if(el.title===text)return;
    el.title=text;el.setAttribute('aria-label',text);el.textContent=count?' ✓✓ '+count:' ✓';
  }
  function refreshReceipts(){const by=new Map(records.map(m=>[m.id,m]));$n('net-msgs').querySelectorAll('[data-net-receipt]').forEach(el=>{const m=by.get(Number(el.dataset.netReceipt));if(m){if(el.classList.contains("pop-count"))return formatGroupReceipt(el,m);const t=receiptText(m);if(el.textContent!==t)el.textContent=t}})}
  function merge(items){const by=new Map(records.map(m=>[m.id,m]));for(const m of items){by.set(m.id,m);if(m.nonce){const q=outbox(active),i=q.findIndex(x=>x.nonce===m.nonce&&x.sender===m.sender);if(i>=0)q.splice(i,1)}}records=[...by.values()].sort((a,b)=>a.id-b.id);filterHistory(active)}
  let receiptBusy=null,receiptAt=0,receiptKey='',anonymousHealthUntil=0;
  async function pollReceipts(peer){const key=chatKey(peer);if(receiptBusy===peer||(receiptKey===key&&Date.now()-receiptAt<4500))return;receiptBusy=peer;receiptKey=key;receiptAt=Date.now();try{const r=await api(conversationPath(peer,'receipts'));if(!valid()||active!==peer)return;groupReaders=r.readers||[];readThrough=Number(r.read_through)||0;refreshReceipts();cacheChat()}catch(_){}finally{if(receiptBusy===peer)receiptBusy=null}}
  async function pollChat(){if(!valid()||chatBusy===active||document.hidden)return;const peer=active;chatBusy=peer;const after=cursor;try{const d=await api(conversationPath(peer,'messages')+'?after='+after);if(!valid()||active!==peer)return;if(peer.group){peer.muted=!!d.muted;peer.muted_until=d.muted_until;syncMute()}const first=!chatLoaded||!after;chatLoaded=true;const changed=d.messages.length;if(changed){merge(d.messages);cursor=Math.max(cursor,d.messages.at(-1).id)}if(!after)more=records.length>0&&!d.messages.some(m=>m.id<=cleared(peer))&&(d.more||more);$n('net-status').hidden=true;if(changed||first)renderChat(true,true);cacheChat();pollReceipts(peer)}catch(e){if(valid()&&active===peer){$n('net-status').hidden=false;$n('net-status').textContent=e.name==='AbortError'?'联机请求超时 · 点击重试':(e.message||'联机请求失败')+' · 点击重试';$n('net-status').onclick=()=>pollChat();if(!chatLoaded)renderChat(false,true);if(e.status===403||e.status===401){chatCache.delete(chatKey(peer));diskChat(chatKey(peer),null,true);records=[];cursor=0;chatLoaded=true;renderChat(true,true);$n('net-ta').disabled=true;$n('net-send').disabled=true}}}finally{if(chatBusy===peer)chatBusy=false}}
  async function loadOlder(){if(!valid()||chatBusy===active||!records.length)return;const peer=active;chatBusy=peer;const box=$n('net-msgs'),height=box.scrollHeight;try{const d=await api(conversationPath(peer,'messages')+'?before='+records[0].id);if(active!==peer||!valid())return;merge(d.messages);more=d.more&&!d.messages.some(m=>m.id<=cleared(peer));renderChat(false,true);box.scrollTop+=box.scrollHeight-height;cacheChat()}catch(e){notice(e)}finally{if(chatBusy===peer)chatBusy=false}}
  function visiblePeer(peer){return valid()&&chatKey(active)===chatKey(peer)}
  async function drainOutbox(peer){const k=chatKey(peer),token=local()?.token;if(sending.has(k)||peer.owner!==identity()||!token)return;sending.add(k);try{while(peer.owner===identity()){const q=outbox(peer),m=q.find(x=>x.pending==='queued');if(!m)break;m.pending='sending';try{if(m.anonymous&&Date.now()>anonymousHealthUntil){const health=await api('/health',undefined,token);if(!health.anonymous_groups)throw Error('联机服务尚未更新，匿名消息未发送');anonymousHealthUntil=Date.now()+300000}const confirmed=await api(peer.group?conversationPath(peer,'send'):'/send',{...(peer.group?{anonymous:m.anonymous}:{peer:peer.id}),nonce:m.nonce,content:m.content,image:m.image,sticker:m.sticker},token);const at=q.indexOf(m);if(at>=0)q.splice(at,1);if(visiblePeer(peer)){merge([confirmed]);renderChat(true,true);cacheChat()}else{const c=chatCache.get(k);if(c){const by=new Map(c.records.map(x=>[x.id,x]));by.set(confirmed.id,confirmed);c.records=[...by.values()].sort((a,b)=>a.id-b.id).slice(-40)}}}catch(e){if(!q.includes(m))continue;m.pending='failed';if(visiblePeer(peer)){renderChat(false,true);notice(e);if(peer.group&&e.status===403)pollChat()}}}}finally{sending.delete(k);if(visiblePeer(peer))pollChat()}}
  function send(image='',caption=null,sticker=false){if(!valid())return;if(active.group&&active.muted)return toast('你已被群管理员禁言');const peer=active,ta=$n('net-ta'),content=caption===null?ta.value.trim():caption,anonymous=!!(peer.group&&prefs(peer.id).anonymous);if(!content&&!image)return;const q=outbox(peer);if(q.length>=20)return toast('待发送消息过多，请稍等或重试失败消息');const nonce=crypto.randomUUID();q.push({id:'pending-'+nonce,nonce,sender:local().id,content,image,sticker,anonymous,t:Date.now(),pending:'queued'});if(caption===null)ta.value='';renderChat(true,true);$n('net-msgs').scrollTop=$n('net-msgs').scrollHeight;drainOutbox(peer)}
  $n('net-send').onclick=()=>send();$n('net-ta').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send()}};
  $n('net-plus').onclick=()=>{const peer=active;pickImage(src=>{if(valid()&&active===peer)send(src)})};
  $n('net-smile').onclick=()=>{if(!valid())return;const peer=active,items=(S.stickers||[]).filter(s=>stickerSource(String(s.src||'').trim())).slice(0,80);if(!items.length)return toast('请先导入本地表情包');iosSheet({title:'表情包',items:items.map(s=>({label:s.name||'表情',av:'<img src="'+esc(s.src)+'" alt="">',run:async()=>{try{const src=await prepareSticker(s.src);if(valid()&&active===peer)send(src,'',true)}catch(e){if(!valid()||active!==peer)return;if(/^https?:\/\//i.test(String(s.src||'').trim()))localStickerFallback(peer);else notice(e)}}}))})};
  $n('net-search').onclick=()=>{const q=prompt('搜索已加载的聊天记录');if(!q)return;const m=[...records].reverse().find(m=>m.content.includes(q));if(!m)return toast('没有找到，可先加载更早的消息');const el=$n('net-msgs').querySelector('[data-net-id="'+m.id+'"]');el?.scrollIntoView({block:'center'});el?.classList.add('msg-flash')};
  const pollAIWhileChat=pollAI;pollAI=(force=false)=>shown('mio-online-chat')?pollAIWhileChat(force):Promise.resolve();
  $n('net-menu').onclick=()=>{if(valid()&&shown('mio-online-chat'))go('mio-online-settings')};
  function renderSettings(){
    if(!valid()||!shown('mio-online-settings'))return back();const peer=active,owner=identity(),p=prefs(peer.id),body=$n('net-settings-body');
    const current=()=>active===peer&&owner===identity()&&valid();
    const change=patch=>{if(!current())return;setPrefs(peer.id,{...prefs(peer.id),...patch});if(shown('mio-online-settings'))renderSettings();else{applyStyle();renderChat(false)}};
    const exit=()=>{if(!current())return;if(shown('mio-online-settings'))back();if(active===peer&&shown('mio-online-chat'))back()};
    const remove=(message,path,data)=>{if(!current()||!confirm(message))return;api(path,data).then(exit).catch(notice)};
    $n('net-settings-title').textContent=peer.group?'群聊设置':'聊天设置';
    body.innerHTML='<div class="is-wrap"><div class="is-g"><div class="is-c is-prof"><div class="av">'+(peer.group?'群':pic(peer))+'</div><span class="is-t"><b>'+esc(peer.name||'联机聊天')+'</b><small>'+esc(peer.group?'联机群聊':'联机好友')+'</small></span></div></div></div>';
    const wrap=body.firstElementChild;
    const section=title=>{const h=document.createElement('div');h.className='is-h';h.textContent=title;const g=document.createElement('div');g.className='is-g';wrap.append(h,g);return g};
    const row=(g,label,run,value='',red=false)=>{const b=document.createElement('button');b.type='button';b.className='is-c is-tap';b.innerHTML='<span class="is-t"><b'+(red?' style="color:#ff3b30"':'')+'>'+esc(label)+'</b></span>'+(value?'<span class="is-v">'+esc(value)+'</span>':'')+'<span class="is-chev">›</span>';b.onclick=()=>{if(current())run()};g.appendChild(b)};
    const toggle=(g,label,hint,on,run)=>{const el=document.createElement('label');el.className='is-c';el.innerHTML='<span class="is-t"><b>'+esc(label)+'</b>'+(hint?'<small>'+esc(hint)+'</small>':'')+'</span><span class="is-sw"><input type="checkbox" '+(on?'checked':'')+'><i></i></span>';el.querySelector('input').onchange=e=>{if(current())run(e.target.checked)};g.appendChild(el)};
    if(peer.group){const g=section('群聊管理');row(g,'群成员',()=>showMembers(peer));row(g,'邀请好友',()=>groupPicker(peer));toggle(g,'匿名发送','只影响我自己的后续消息',!!p.anonymous,on=>change({anonymous:on}));const ai=section('AI 角色');row(ai,'邀请 AI 角色入群',()=>inviteRole(peer));row(ai,'查看 AI 角色',()=>aiRoles(peer));row(ai,'AI 参与授权',()=>aiConsent(peer));row(ai,'群聊记忆共享授权',()=>memoryConsent(peer));}
    const look=section('聊天外观');row(look,'聊天美化 CSS',()=>iosSheet({title:'聊天美化',items:[{label:'自定义 CSS',run:()=>fsEditor({title:'联机聊天 CSS',value:prefs(peer.id).css||cssSource?.('chat')||'',mono:true,onClose:v=>change({css:v})})},...(cssSourceMenu?[{label:'CSS 源码',run:()=>cssSourceMenu('chat',v=>fsEditor({title:'联机聊天 CSS',value:v,mono:true,onClose:css=>change({css})}),prefs(peer.id).css||'')}]:[]),{label:'系统默认',run:()=>change({theme:'',css:''})},...(S.themes||[]).map(t=>({label:t.name||'未命名',run:()=>change({theme:t.id,css:''})}))]}),p.css?'自定义':(S.themes||[]).find(t=>t.id===p.theme)?.name||'默认');row(look,'聊天壁纸',()=>pickWall(src=>change({wall:src})),p.wall?'已设置':'默认');row(look,'恢复默认壁纸',()=>change({wall:''}));row(look,'气泡头像',()=>iosSheet({title:'气泡头像',items:[{label:'仅连续消息首条',run:()=>change({avatar:'first'})},{label:'每条消息',run:()=>change({avatar:'all'})},{label:'不显示头像',run:()=>change({avatar:'none'})}]}),p.avatar==='first'?'仅首条':p.avatar==='none'?'不显示':'每条消息');toggle(look,'显示已读未读','',p.receipts!==false,on=>change({receipts:on}));
    const manage=section(peer.group?'群聊管理':'好友管理');
    row(manage,'清空聊天记录',()=>{
      if(!current())return;
      if(outbox(peer).length)return toast('请先处理待发送的消息');
      const limit=records.reduce((n,m)=>Math.max(n,Number(m.id)||0),cursor);
      if(!limit||!records.length)return toast('暂无可清空的记录');
      if(!confirm('仅清空本设备上此会话的聊天显示。服务器记录和其他成员不受影响。'))return;
      try{localStorage.setItem(clearKey(peer),String(limit))}catch{return toast('本地保存失败，未清空')}
      records=[];more=false;chatLoaded=true;cursor=limit;
      diskSaved.delete(chatKey(peer));cacheChat();renderChat(false);toast('本机聊天记录已清空');
    },'',true);
    if(peer.group)row(manage,'退出群聊',()=>remove('确定退出群聊？','/groups/'+peer.id+'/leave',{}),'',true);else{row(manage,'删除好友',()=>remove('确定删除好友？','/remove',{peer:peer.id}),'',true);row(manage,'拉黑好友',()=>remove('拉黑后对方不能继续发消息或申请好友。','/block',{peer:peer.id}),'',true)}
  }
  R['mio-online-settings']=renderSettings;
  R['mio-online']=()=>{style.textContent='';refreshList()};R['mio-online-chat']=()=>{if(!valid())return back();baseStyles();applyStyle();$n('net-ta').disabled=false;$n('net-send').disabled=false;renderChat();pollChat()};
  window.mioOnlineOpen=()=>go('mio-online');
  window.mioOnlineLeave=()=>{cacheChat();style.textContent='';aiAbort?.abort();const el=$n('net-ai-banner');if(el)el.hidden=true};
  const warmStyles=()=>{if(typeof requestIdleCallback==='function')requestIdleCallback(()=>baseStyles(),{timeout:1500});else setTimeout(()=>baseStyles(),500)};if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',warmStyles,{once:true});else warmStyles();
  setInterval(()=>{if(!document.hidden&&shown('mio-online-chat')){pollChat();pollAI();pollProfiles()}},1500);
  setInterval(()=>{if(!document.hidden&&shown('mio-online'))refreshList()},8000);
  setInterval(()=>{if(document.hidden)return;if(!shown('mio-online'))pollFriendAlerts();if(shown('app')&&$n('atitle')?.textContent==='联系人')window.mioRenderOnlineContactGroups()},10000);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){pollFriendAlerts();if(shown('mio-online-chat'))pollChat()}});
};
