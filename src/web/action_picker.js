/* Presentation only: returns an existing catalog id; never sends commands. */
(() => {
  'use strict';
  // Use the actual preview, not the next choice in the picker. The player
  // holds the final frame of finite runs and resets the clock on resume.
  function previewInfo(p,text){
    if(p?.active!==true||p.hardware_motion!==false||typeof p.running!=='boolean'||
       typeof p.action!=='string'||!p.action||
       !Number.isInteger(p.cycles)||p.cycles<0||!Number.isFinite(p.duration_s)||p.duration_s<=0||
       !Number.isFinite(p.elapsed_s)||p.elapsed_s<0)return null;
    const finished=!p.running&&p.cycles>0&&p.elapsed_s===p.duration_s*p.cycles;
    const label=typeof p.label==='string'?p.label:'';
    // Dance metadata can repeat the title before the bilingual stage name.
    // Keep different stages (text, digits, clock etc.) intact.
    const dance=p.action.startsWith('dance_')&&/^(.+?) · \1 \/ (.+)$/.exec(label);
    return {
      finished,
      label:dance?text(dance[1],dance[2]):label,
      phase:p.running?text('播放中','Playing'):finished?text('已完成','Completed'):text('已暂停','Paused'),
      button:p.running?text('暂停','Pause'):finished?text('重播','Replay'):text('继续','Resume'),
      percent:finished?100:Math.floor(100*((p.elapsed_s%p.duration_s)/p.duration_s))
    };
  }
  window.WujiActionPicker={previewInfo,create({root,text,onSelect}){
    let catalog=[],selected='official_opposition',lastHardware=selected,kind='letters',busy=false,allowPreview=false,phrase='WUJI TECH';
    const letters='ABCDEFGHIJKLMNOPQRSTUVWXYZ',digits='0123456789';
    let lastPlayback,lastHardwareState;
    root.className='compact-picker';
    root.innerHTML=`<label for="studio-action" id="studio-action-label"></label><div class="action-select-row">
      <div class="action-choice"><select id="studio-action"></select>
        <button type="button" id="action-browse" aria-haspopup="dialog">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6">
            <rect x="2" y="2" width="6.25" height="6.25" rx="1.6"/><rect x="11.75" y="2" width="6.25" height="6.25" rx="1.6"/>
            <rect x="2" y="11.75" width="6.25" height="6.25" rx="1.6"/><rect x="11.75" y="11.75" width="6.25" height="6.25" rx="1.6"/>
          </svg><span id="action-browse-label"></span>
        </button>
      </div>
    </div>
    <p class="action-selection-note" id="action-selection-note"></p>
    <div id="phrase-strip" class="phrase-strip"></div>
    <p id="performance-status" class="performance-status" role="status"></p>
    <div id="action-extra">
      <div class="symbol-shortcuts"><button type="button" id="choose-letter"></button><button type="button" id="choose-digit"></button></div>
      <a id="performance-export" class="performance-export" hidden></a>
    </div>`;
    const dialog=document.createElement('dialog');dialog.className='symbol-dialog';dialog.setAttribute('aria-labelledby','symbol-title');
    dialog.innerHTML=`<form id="symbol-form"><header><h2 id="symbol-title"></h2><button type="button" id="symbol-close">×</button></header><div class="symbol-kinds"><button type="button" data-kind="letters"></button><button type="button" data-kind="numbers"></button></div><label for="symbol-input" id="symbol-input-label"></label><input id="symbol-input" autocomplete="off" spellcheck="false" maxlength="16" aria-describedby="symbol-help symbol-error"><p id="symbol-error" role="status"></p><div id="symbol-options" class="symbol-options"></div><p id="symbol-help"></p><footer><button type="button" id="symbol-cancel"></button><button type="submit" id="symbol-apply" class="primary"></button></footer></form>`;
    document.body.append(dialog);
    const $=id=>document.getElementById(id), select=$('studio-action'), input=$('symbol-input');
    const eligible=item=>!!item&&(allowPreview||item.hardware!==false);
    const browse=$('action-browse');
    // The same tools keep their disabled state and export URL when moved
    // into the action library. Never clone inputs or their listeners.
    const tools=$('action-extra');
    let menu=null;
    function placeTools(){
      if(menu?.open)return;
      tools.hidden=document.body.dataset.inspector==='single'&&window.innerWidth>=901;
    }
    window.addEventListener?.('workbench-inspector',placeTools);
    window.addEventListener?.('resize',placeTools);
    placeTools();
    function closeMenu(){if(menu?.open)menu.close();}
    // The native select is the sole list of choices. Rebuild only on demand,
    // and retire the dialog on a profile, target, language or catalog change.
    function openMenu(){
      if(select.disabled||menu?.open)return;
      // Native close events are queued, so a fast reopen can precede cleanup.
      if(menu)root.append(tools);
      menu?.remove();
      const sheet=document.createElement('dialog');
      sheet.className='action-browser';
      sheet.setAttribute('aria-labelledby','action-browser-title');
      sheet.innerHTML=`<div class="ab-top"><h2 id="action-browser-title"></h2><span id="ab-count" role="status"></span><button type="button" id="ab-close">×</button></div>
        <div class="ab-find"><svg aria-hidden="true" width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"><circle cx="8.5" cy="8.5" r="6.25"/><path d="m13 13 4.5 4.5"/></svg>
        <input type="search" id="ab-search" autocomplete="off" spellcheck="false" maxlength="80" autofocus aria-controls="ab-results"></div>
        <div id="ab-types" role="group"></div><div id="ab-results"></div><p id="ab-note"></p>`;
      document.body.append(sheet);menu=sheet;
      sheet.append(tools);tools.hidden=false;
      const search=$('ab-search'),types=$('ab-types'),results=$('ab-results');
      $('action-browser-title').textContent=text('选择动作','Choose an action');
      $('ab-close').setAttribute('aria-label',text('关闭','Close'));
      $('ab-close').onclick=closeMenu;
      search.placeholder=text('搜索动作或类别','Search actions or categories');
      search.setAttribute('aria-label',search.placeholder);
      types.setAttribute('aria-label',text('动作类别','Action categories'));
      $('ab-note').textContent=text('选中动作后，再按播放键开始。','Select an action, then press Play to start.');
      const names={dance:text('手指舞','Dance'),letters:text('文字','Text'),basic:text('常用','Everyday'),
        official:text('官方','Official'),numbers:text('数字','Numbers'),preview:text('关节','Joints'),current:text('当前','Current')};
      const groups=[...select.children].map(group=>({
        label:group.label,key:group.dataset.category,
        items:[...group.children].map(o=>catalog.find(item=>item.id===o.value)).filter(eligible)
      }));
      let filter='';
      function showResults(){
        const query=search.value.trim().toLowerCase(),sections=[];
        let count=0;
        for(const {key,label,items} of groups){
          if(filter&&key!==filter)continue;
          const matches=items.filter(item=>[label,names[key],item.zh,item.en,item.id].some(v=>typeof v==='string'&&v.toLowerCase().includes(query)));
          if(!matches.length)continue;
          const section=document.createElement('section'),title=document.createElement('h3');
          title.textContent=label;section.append(title);
          for(const item of matches){
            const button=document.createElement('button');
            button.type='button';button.textContent=text(item.zh,item.en);
            if(item.group==='dance')button.title=text('真人教程启发 · 连续关节曲线 · 固定底座改编','Inspired by human tutorials · continuous curves · fixed-base adaptation');
            button.setAttribute('aria-pressed',String(item.id===selected));
            if(item.hardware===false&&key!=='preview'){
              const badge=document.createElement('small');badge.textContent=text('仅预览','Preview only');button.append(badge);
            }
            button.onclick=()=>{
              if(menu!==sheet||!sheet.open||select.disabled||!results.contains(button)||!catalog.includes(item)||!eligible(item))return;
              closeMenu();choose(item.id);
            };
            section.append(button);count++;
          }
          sections.push(section);
        }
        $('ab-count').textContent=text(count+' 个动作',count+(count===1?' action':' actions'));
        if(!count){
          const empty=document.createElement('p');
          empty.textContent=text('没找到匹配的动作，试试其他关键词或类别。','No matches. Try another search or category.');
          sections.push(empty);
        }
        results.replaceChildren(...sections);results.scrollTop=0;
      }
      for(const key of ['',...groups.map(g=>g.key)]){
        const button=document.createElement('button');button.type='button';
        button.textContent=names[key]||text('全部','All');button.setAttribute('aria-pressed',String(!key));
        button.onclick=()=>{
          filter=key;
          for(const b of types.children)b.setAttribute('aria-pressed',String(b===button));
          showResults();
        };
        types.append(button);
      }
      search.addEventListener('input',showResults);
      search.addEventListener('keydown',e=>{
        if(e.isComposing||e.keyCode===229)return;
        if(e.key==='ArrowDown'){e.preventDefault();results.querySelector('button')?.focus();}
        if(e.key==='Enter'){
          e.preventDefault();
          const matches=results.querySelectorAll('button');
          if(!e.repeat&&search.value.trim()&&matches.length===1)matches[0].click();
        }
      });
      sheet.addEventListener('click',e=>{
        if(e.target!==sheet)return;
        const r=sheet.getBoundingClientRect();
        if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeMenu();
      });
      sheet.addEventListener('close',()=>{
        if(menu===sheet){
          root.append(tools);
          menu=null;
          placeTools();
        }
        sheet.remove();
      });
      showResults();sheet.showModal();search.focus();
    }
    browse.addEventListener('click',openMenu);
    window.addEventListener?.('workspace-page',closeMenu);
    window.addEventListener?.('demonstration-target',closeMenu);
    function controls(){
      select.disabled=busy||!catalog.some(eligible);
      browse.disabled=select.disabled;
      if(browse.disabled)closeMenu();
      $('choose-letter').disabled=busy||!catalog.some(item=>eligible(item)&&(item.id==='text_sequence'||item.id.startsWith('letter_')));
      $('choose-digit').disabled=busy||!catalog.some(item=>eligible(item)&&item.id.startsWith('digit_'));
    }
    input.maxLength=144;
    const valid=()=>{if(kind==='letters'){if(!/^[A-Za-z0-9 \t\r\n]+$/.test(input.value))return null;const v=input.value.trim().replace(/[ \t\r\n]+/g,' ').toUpperCase();return v.length&&v.length<=48?v:null;}const v=input.value.trim();return v.length===1&&digits.includes(v)?v:null;};
    function draft(){
      const value=valid();$('symbol-apply').disabled=!value||busy;
      $('symbol-error').textContent=input.value.trim()&&!value?text(kind==='letters'?'请输入 A–Z、0–9 和空格，最多 48 个字符':'请输入一位数字 0–9',kind==='letters'?'Use A–Z, 0–9 and spaces; up to 48 characters.':'Enter one digit, 0–9.'):'\u00a0';
      for(const b of $('symbol-options').querySelectorAll(':scope > button'))b.setAttribute('aria-pressed',String(b.textContent===value));
      if(kind==='numbers'){
        const item=catalog.find(x=>x.id==='digit_'+value);
        $('symbol-help').textContent=(item?text(item.description_zh||'',item.description_en||'')+'。 ':'')+text('采用中国大陆常用比数方式；各地有不同习惯。选择后点击播放。','Uses a common mainland Chinese convention; regional variants exist. Press play after selecting.');
      }
    }
    function dialogLabels(){
      $('symbol-title').textContent=text(kind==='letters'?'让手说一段话':'选择数字',kind==='letters'?'Say it with the hand':'Choose a digit');
      $('symbol-input-label').textContent=text(kind==='letters'?'输入字母或一句英文':'输入一位数字',kind==='letters'?'Enter letters or an English phrase':'Enter one digit');
      input.placeholder=kind==='letters'?'例如 wuji tech':'0';input.inputMode=kind==='letters'?'text':'numeric';
      $('symbol-close').setAttribute('aria-label',text('关闭选择窗','Close picker'));
      $('symbol-cancel').textContent=text('取消','Cancel');$('symbol-apply').textContent=text('使用所选内容','Apply selection');
      $('symbol-help').textContent=text(kind==='letters'?'参考美式手语 ASL 指拼的项目近似造型，不是 WUJI 官方动作或通用手语。24 个静态字母不含 J / Z；J / Z 为动态近似，固定底座不能完整表达手腕与掌心朝向。按输入顺序播放，空格处停顿。':'选择后仍需点击播放，不会自动启动灵巧手。',kind==='letters'?'Project approximations inspired by ASL fingerspelling, not official WUJI actions or universal signs. The 24 static letters exclude moving J/Z. A fixed base cannot fully reproduce wrist motion and palm orientation. Plays your text in order with word pauses.':'Selection does not start the hand. Press play separately.');
      for(const b of dialog.querySelectorAll('[data-kind]')){b.textContent=b.dataset.kind==='letters'?text('字母','Letters'):text('数字','Digits');b.setAttribute('aria-pressed',String(b.dataset.kind===kind));}
      const nodes=[...(kind==='letters'?letters:digits)].map(c=>{const b=document.createElement('button');b.type='button';b.textContent=c;b.addEventListener('click',()=>{input.value=kind==='letters'?input.value+c:c;input.focus();draft();});return b;});
      $('symbol-options').replaceChildren(...nodes);draft();
    }
    function choose(id){
      if(busy||!eligible(catalog.find(x=>x.id===id)))return;
      selected=id;if(catalog.find(x=>x.id===id)?.hardware!==false)lastHardware=id;render();onSelect(id);
    }
    function open(next){
      if(busy)return;
      closeMenu();
      kind=next;const prefix=kind==='letters'?'letter_':'digit_';input.value=selected==='text_sequence'&&kind==='letters'?phrase:selected.startsWith(prefix)?selected.slice(prefix.length):kind==='letters'?'wuji tech':'';
      dialogLabels();dialog.showModal();input.focus();input.select();
    }
    function render(){
      closeMenu();
      browse.title=text('浏览和搜索动作','Browse and search actions');
      browse.setAttribute('aria-label',browse.title);
      $('action-browse-label').textContent=text('动作库','Browse');
      const groups=[['dance',text('手指舞','Finger dance')],['letters',text('文字与字母','Text and letters')],['basic',text('常用动作','Everyday')],['official',text('官方示例','Official examples')],['numbers',text('报数与报时','Counting and clock')]];
      if(allowPreview)groups.push(['preview',text('单指 / 关节（仅预览）','Finger / joint (preview only)')]);
      const opts=[];
      for(const [key,label] of groups){const group=document.createElement('optgroup');group.dataset.category=key;group.label=label;for(const item of catalog.filter(x=>x.group===key&&eligible(x)&&!/^(letter_|digit_)/.test(x.id)))group.append(new Option(text(item.zh,item.en),item.id));if(group.children.length)opts.push(group);}
      if(/^(letter_|digit_)/.test(selected)){
        const item=catalog.find(x=>x.id===selected);if(eligible(item)){const g=document.createElement('optgroup');g.dataset.category='current';g.label=text('当前选择','Current selection');g.append(new Option(text(item.zh,item.en),item.id));opts.unshift(g);}
      }
      select.replaceChildren(...opts);select.value=selected;
      $('studio-action-label').textContent=text('展示动作','Selected action');
      $('choose-letter').textContent=text('输入文字…','Enter text…');$('choose-digit').textContent=text('选择数字…','Choose digit…');
      const item=catalog.find(x=>x.id===selected);
      // Keep only information needed to use this action in the editor.
      const note=$('action-selection-note');
      let hint='';
      if(!item)hint=text('正在加载动作','Loading actions');
      else if(item.hardware===false)hint=text('仅供画面预览','Preview only');
      else if(selected==='text_sequence')hint=text('依次展示：','Sequence: ')+phrase;
      else if(item.group==='letters')hint=text('近似手指造型 · 尚未实机验收','Approximate finger shape · not hardware-validated');
      else if(selected==='clock')hint=text('按本机时间展示四位数字','Shows local time as four digits');
      else if(selected==='official_opposition_202612')hint=text('原轨迹 14.6 秒','14.6 s at source speed');
      else if(selected==='official_opposition'&&item.source==='official')hint=text('原轨迹约 30 秒','About 30 s at source speed');
      else if(item.id.startsWith('digit_'))hint=text(item.description_zh,item.description_en);
      note.textContent=hint;
      note.hidden=!hint;
      controls();
      const exportable=selected==='text_sequence'||selected==='letter_J'||selected==='letter_Z'||item?.group==='dance';
      const link=$('performance-export');link.hidden=!exportable;link.textContent=text('下载关节轨迹 · 1000 Hz CSV','Download joint trajectory · 1000 Hz CSV');
      link.title=link.textContent;
      if(allowPreview)link.textContent=text('下载轨迹 CSV · 1000 Hz','Download CSV · 1000 Hz');
      link.href='/api/performance?action='+encodeURIComponent(selected)+'&text='+encodeURIComponent(phrase)+'&format=csv';
      if(root.closest('#page-library')&&window.WujiDemonstration?.profile())link.href+='&profile='+encodeURIComponent(window.WujiDemonstration.profile());
      $('phrase-strip').replaceChildren(...(selected==='text_sequence'?[...phrase].map(c=>{const s=document.createElement('span');s.textContent=c===' '?'·':c;s.dataset.space=String(c===' ');return s;}):[]));
      update({playback:lastPlayback,hardware:lastHardwareState});
      if(dialog.open)dialogLabels();
    }
    select.addEventListener('change',()=>choose(select.value));
    $('choose-letter').addEventListener('click',()=>{closeMenu();open('letters');});
    $('choose-digit').addEventListener('click',()=>{closeMenu();open('numbers');});
    input.addEventListener('input',draft);
    for(const b of dialog.querySelectorAll('[data-kind]'))b.addEventListener('click',()=>{kind=b.dataset.kind;input.value='';dialogLabels();input.focus();});
    $('symbol-close').addEventListener('click',()=>dialog.close());$('symbol-cancel').addEventListener('click',()=>dialog.close());
    $('symbol-form').addEventListener('submit',e=>{e.preventDefault();const c=valid();if(c&&!busy){if(kind==='letters'){phrase=c;choose('text_sequence');}else choose('digit_'+c);dialog.close();}});
    // HTML dialog supplies Escape dismissal, focus containment and focus return.
    render();
    function setCatalog(data){
      catalog=data;
      if(catalog.length){
        const hardware=catalog.find(item=>item.id===lastHardware&&item.hardware!==false)||catalog.find(item=>item.hardware!==false);
        lastHardware=hardware?.id||'';
        if(!eligible(catalog.find(item=>item.id===selected))){selected=allowPreview?(hardware||catalog[0]).id:lastHardware;onSelect(selected);}
      }
      render();
    }
    function update(state){
      const p=state.playback,h=state.hardware;
      lastPlayback=p;lastHardwareState=h;
      const preview=allowPreview&&p?.action===selected&&(selected!=='text_sequence'||p.text===phrase)?previewInfo(p,text):null;
      const idx=!allowPreview&&h?.active&&h.action===selected&&h.text===phrase?h.token_index:
        preview&&p.text===phrase?p.token_index:-1;
      [...$('phrase-strip').children].forEach((e,i)=>e.setAttribute('aria-current',String(i===idx)));
      // Switching to preview does not stop an active hand. Keep its phase
      // prominent even while the model is showing a different routine.
      const status=$('performance-status');
      status.dataset.hardware=String(!!h?.active);
      status.hidden=!!preview?.finished&&!h?.active;
      if(h?.active){
        const hand=h.paused?text('实机已暂停','Hand paused'):text('实机任务','Hand task');
        status.textContent=allowPreview?[hand,h.trial_phase].filter(Boolean).join(' · '):h.trial_phase||'';
      }else status.textContent=preview?text('本轮','Cycle')+' '+preview.percent+'%':'';
    }
    window.addEventListener?.('console-offline',()=>{closeMenu();update({});});
    window.addEventListener?.('demonstration-profile',()=>{closeMenu();update({});});
    function setPreview(value){
      allowPreview=value;
      if(catalog.length&&!eligible(catalog.find(item=>item.id===selected))){
        selected=(catalog.find(item=>item.id===lastHardware&&item.hardware!==false)||catalog.find(item=>item.hardware!==false))?.id||'';
        lastHardware=selected;onSelect(selected);
      }
      render();
    }
    return {show(value){if(value==='closed')dialog.close();else open(value);return {ok:true,kind:value};},restore(id,value){if(catalog.some(x=>x.id===id)){selected=id;if(typeof value==="string"&&value)phrase=value;render();}},setCatalog,setPreview,render,setBusy(value){busy=value;controls();if(dialog.open)draft();},update,get payload(){return selected==='text_sequence'?{text:phrase}:{};},get selected(){return selected;}};
  }};
})();
