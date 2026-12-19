'use strict';
let plans;
const planCycles={month:'Ежемесячно',year:'Ежегодно',once:'Разово'};
const planChannels={todoist:'Todoist',telegram:'Telegram'};
const deliveryLabels={sent:'отправлено',failed:'ошибка, повтор через 10 мин',sending:'отправляется',task_only:'задача без напоминания'};
const planDate=s=>s.slice(0,10).split('-').reverse().join('.')+' · '+s.slice(11);
const planAmount=n=>n===null?'По факту':exactRubles(n);

$('subscriptions').innerHTML=`
 <article class="panel">
  <div class="panel-head"><h2>Ближайшие списания</h2><button id="newPlan">+ Подписка</button></div>
  <div id="planSummary"></div>
  <p class="muted">Время московское. Плановые платежи не увеличивают расходы. Покупки учитываются отдельно после списания.</p>
  <div id="planList"></div>
  <details class="plan-options"><summary>Уведомления и импорт</summary>
   <p id="planConnections"></p>
   <p>Для подключения укажите в .env сервера TODOIST_TOKEN или TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID и пересоздайте контейнер. Выберите каналы в каждой подписке.</p>
   <p>Импорт добавляет новые подписки с отключёнными уведомлениями.</p>
   <label>Импорт из JSON <input type="file" id="planImport" accept=".json"></label>
  </details>
 </article>`;

document.body.insertAdjacentHTML('beforeend',`<dialog id="planDialog">
<form id="planForm">
 <div class="panel-head"><h2>Подписка</h2><button type="button" class="quiet" id="planClose">Закрыть</button></div>
 <label>Название<input name="name" required maxlength="100" placeholder="Например, домашний интернет"></label>
 <div class="plan-grid">
  <label>Сумма, ₽<input name="amount" inputmode="decimal" placeholder="Необязательно"></label>
  <label>Повтор<select name="cycle"><option value="month">Каждый месяц</option><option value="year">Каждый год</option><option value="once">Разово / плавающая дата</option></select></label>
  <label>Первое списание, МСК<input type="datetime-local" required name="start"></label>
  <label>Напомнить в 19:00<select name="lead"><option value="1">Накануне</option><option value="3">За 3 дня</option><option value="7">За неделю</option></select></label>
 </div>
 <div id="planChecks"></div>
 <p class="muted">В выбранные сервисы передаются название, сумма и дата. Уже созданные задачи в Todoist останутся без изменений.</p>
 <label class="plan-check"><input type="checkbox" name="paused"> Приостановить</label>
 <p role="alert" id="planError"></p>
 <div class="panel-head"><button type="submit">Сохранить</button><button type="button" class="quiet" id="deletePlan">Удалить</button></div>
</form></dialog>`);

function drawPlans(state){
 plans=state;
 const active=state.items.filter(i=>!i.paused&&!i.past);
 const monthly=active.filter(i=>i.cycle==='month');
 const sum=monthly.reduce((s,i)=>s+(i.amount||0),0);
 $('planSummary').innerHTML=`<div><span>В месяц · фиксированные</span><strong>${planAmount(sum)}</strong></div>
 <div><span>Активных подписок</span><strong>${active.length}</strong></div>
 <div><span>Следующее списание</span><strong>${active.length?planDate(active[0].due):'—'}</strong></div>`;
 $('planConnections').textContent=state.worker?Object.entries(planChannels).map(([k,v])=>v+(state.configured[k]?' — настроено':' — нет настроек')).join(' · '):'Фоновая отправка отключена';
 $('planList').innerHTML=state.items.length?`<div class="table-scroll"><table class="operations-table">
 <thead><tr><th>Списание</th><th>Подписка</th><th class="numeric">Сумма</th><th>Напоминание</th><th></th></tr></thead>
 <tbody>${state.items.map(i=>{
  const off=i.paused||i.past;
  const channels=i.channels.map(k=>planChannels[k]+(!state.configured[k]?' — нет настроек':i.delivery[k]?' — '+deliveryLabels[i.delivery[k]]:''));
  return `<tr><td>${planDate(i.due)}<small>${i.paused?'Приостановлена':i.past?'Выберите новую дату':planCycles[i.cycle]}</small></td>
   <td><strong>${esc(i.name)}</strong></td><td class="numeric"><strong>${planAmount(i.amount)}</strong></td>
   <td>${off?'—':!state.worker?'Отправка отключена':channels.length?channels.join('<br>')+'<small>'+planDate(i.reminder)+'</small>':'Без уведомлений'}</td>
   <td><button class="secondary" data-plan="${i.id}">Изменить</button></td></tr>`;
 }).join('')}</tbody></table></div>`:'<p>Добавьте первую подписку или импортируйте расписание ниже.</p>';
}
async function loadSubscriptions(){drawPlans(await api('subscriptions'));}
function openPlan(item={}){
 const form=$('planForm');
 form.reset();
 form.dataset.id=item.id||'';
 for(const key of ['name','cycle','lead','start'])if(item[key])form.elements[key].value=item[key];
 form.elements.amount.value=item.amount==null?'':item.amount/100;
 form.elements.paused.checked=!!item.paused;
 $('planChecks').innerHTML=Object.entries(planChannels).map(([k,v])=>
  `<label class="plan-check"><input type="checkbox" name="channels" value="${k}" ${item.channels?.includes(k)?'checked':''}> ${v}${plans.configured[k]?'':' · требуется настройка'}</label>`).join('');
 $('deletePlan').hidden=!item.id;
 $('planError').textContent='';
 $('planDialog').showModal();
}
$('newPlan').onclick=()=>{if(plans)openPlan();};
$('planList').onclick=e=>{const b=e.target.closest('[data-plan]');if(b)openPlan(plans.items.find(i=>i.id===b.dataset.plan));};
$('planClose').onclick=()=>$('planDialog').close();
async function savePlan(button,remove=false){
 const form=$('planForm'),data=new FormData(form);
 await busy(button,async()=>{
  try{
   drawPlans(await api('subscriptions',{...Object.fromEntries(data),id:form.dataset.id,channels:data.getAll('channels'),paused:data.has('paused'),remove}));
   $('planDialog').close();
   toast(remove?'Подписка удалена':'Подписка сохранена');
  }catch(e){$('planError').textContent=e.message;}
 });
}
$('planForm').onsubmit=e=>{e.preventDefault();savePlan(e.submitter);};
$('deletePlan').onclick=e=>{if(confirm('Удалить подписку и прекратить напоминания?'))savePlan(e.target,true);};
$('planImport').onchange=async e=>{
 const file=e.target.files[0];if(!file)return;
 e.target.value='';
 try{
  const items=JSON.parse(await file.text());
  if(!Array.isArray(items))throw new Error('Ожидается список подписок');
  if(!confirm('Добавить подписки без уведомлений ('+items.length+')?'))return;
  drawPlans(await api('subscriptions',{items}));
  toast('Подписки добавлены');
 }catch(error){toast(error.message);}
};
