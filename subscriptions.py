"""Upcoming payments in Moscow time. Never post forecast amounts to the ledger."""
import calendar
import json
import os
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

from ledger import cents

MSK = timezone(timedelta(hours=3))
CHANNELS = ('todoist','telegram')


def upcoming(item, now):
    start = datetime.fromisoformat(item['start'])
    cycle = item['cycle']
    if cycle == 'once' or start >= now:
        return start
    step = 12 if cycle == 'year' else 1
    months = (now.year-start.year)*12 + now.month-start.month
    offset = months // step * step
    while True:
        year, month = divmod(start.year*12 + start.month-1 + offset,12)
        day = min(start.day,calendar.monthrange(year,month+1)[1])
        due = start.replace(year=year,month=month+1,day=day)
        if due >= now:
            return due
        offset += step


def configured():
    return {'todoist':bool(os.getenv('TODOIST_TOKEN')),
            'telegram':bool(os.getenv('TELEGRAM_BOT_TOKEN') and os.getenv('TELEGRAM_CHAT_ID'))}


def deliver(channel, item, due, now):
    amount = '' if item['amount'] is None else f" · {item['amount']/100:.2f} ₽"
    title = 'Проверить оплату — ' + item['name'] + amount
    detail = 'Списание ' + due.strftime('%d.%m.%Y в %H:%M') + ' МСК'
    headers = {}
    if channel == 'telegram':
        url = 'https://api.telegram.org/bot'+os.environ['TELEGRAM_BOT_TOKEN']+'/sendMessage'
        fields = {'chat_id':os.environ['TELEGRAM_CHAT_ID'],'text':title+'\n'+detail}
    else:
        url = 'https://api.todoist.com/api/v1/sync'
        headers['Authorization'] = 'Bearer '+os.environ['TODOIST_TOKEN']
        key = str(uuid.uuid5(uuid.UUID(item['id']),due.isoformat()))
        command = {'type':'item_add','uuid':key,'temp_id':str(uuid.uuid4()),
                   'args':{'content':title,'description':detail,
                           'due':{'date':due.replace(tzinfo=MSK).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}}}
        alert = str(uuid.uuid5(uuid.UUID(key),'alert'))
        at = min(now+timedelta(minutes=2),due)
        reminder = {'type':'reminder_add','uuid':alert,'temp_id':str(uuid.uuid4()),
                    'args':{'item_id':command['temp_id'],'type':'absolute',
                            'due':{'date':at.replace(tzinfo=MSK).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}}}
        fields = {'commands':json.dumps([command,reminder])}
    request = urllib.request.Request(url,urllib.parse.urlencode(fields).encode(),headers)
    with urllib.request.urlopen(request,timeout=12) as response:
        result = json.load(response)
    if not (result.get('ok') if channel=='telegram' else result.get('sync_status',{}).get(key)=='ok'):
        raise ValueError('Не удалось отправить напоминание')
    if channel=='todoist' and result['sync_status'].get(alert)!='ok':
        return 'task_only'
    return 'sent'


class Subscriptions:
    def __init__(self, ledger):
        self.ledger = ledger
        with ledger.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS subscriptions(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deliveries(
                    id TEXT, due TEXT, channel TEXT, status TEXT, retry INTEGER,
                    PRIMARY KEY(id,due,channel));
            """)

    def save(self, body):
        batch = body.get('items',[body])
        if not isinstance(batch,list) or not 1<=len(batch)<=100:
            raise ValueError('Проверьте список подписок')
        with self.ledger.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for entry in batch:
                if not isinstance(entry,dict):
                    raise ValueError('Проверьте поля подписки')
                sid = entry.get('id')
                if 'items' in body and sid:
                    raise ValueError('Импорт поддерживает только новые подписки')
                if sid and not db.execute('SELECT 1 FROM subscriptions WHERE id=?',(sid,)).fetchone():
                    raise ValueError('Подписка не найдена')
                if entry.get('remove') and sid:
                    db.execute('DELETE FROM subscriptions WHERE id=?',(sid,))
                    db.execute('DELETE FROM deliveries WHERE id=?',(sid,))
                    continue
                name = str(entry['name']).strip()
                start = datetime.strptime(entry['start'],'%Y-%m-%dT%H:%M')
                cycle = entry['cycle']
                lead = int(entry.get('lead',1))
                amount = None if entry.get('amount') in ('',None) else cents(entry['amount'])
                if not name or len(name)>100 or cycle not in ('month','year','once') or lead not in (1,3,7) or amount==0:
                    raise ValueError('Проверьте название, период и сумму подписки')
                # Imported files cannot enable outbound notifications or edit existing rows.
                channels = [] if 'items' in body else [c for c in CHANNELS if c in entry.get('channels',[])]
                if not sid and any(json.loads(r[0])['name'].casefold()==name.casefold()
                                   for r in db.execute('SELECT payload FROM subscriptions')):
                    raise ValueError('Подписка с таким названием уже есть')
                item = dict(id=sid or str(uuid.uuid4()),name=name,start=start.isoformat(timespec='minutes'),
                            cycle=cycle,amount=amount,lead=lead,channels=channels,paused=bool(entry.get('paused')))
                db.execute('INSERT OR REPLACE INTO subscriptions VALUES(?,?)',(item['id'],json.dumps(item)))

    def listing(self, now=None):
        now = now or datetime.now(MSK).replace(tzinfo=None)
        rows = []
        with self.ledger.db() as db:
            for record in db.execute('SELECT payload FROM subscriptions'):
                item = json.loads(record[0])
                due = upcoming(item,now)
                reminder = (due-timedelta(days=item['lead'])).replace(hour=19,minute=0)
                item.update(due=due.isoformat(timespec='minutes'),reminder=reminder.isoformat(timespec='minutes'),
                            past=due<now)
                item['delivery'] = dict(db.execute('SELECT channel,status FROM deliveries WHERE id=? AND due=?',
                                                   (item['id'],item['due'])))
                rows.append(item)
        rows.sort(key=lambda i:(i['paused'] or i['past'],i['due']))
        return dict(items=rows,configured=configured(),worker=os.getenv('BACKGROUND_WORKER','1')=='1',
                    now=now.isoformat(timespec='minutes'))

    def tick(self, now=None):
        now = now or datetime.now(MSK).replace(tzinfo=None)
        state = self.listing(now)
        for item in state['items']:
            due = datetime.fromisoformat(item['due'])
            if item['paused'] or not datetime.fromisoformat(item['reminder'])<=now<due:
                continue
            for channel in item['channels']:
                if not state['configured'][channel]:
                    continue
                key = item['id'],item['due'],channel
                with self.ledger.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    current = db.execute('SELECT payload FROM subscriptions WHERE id=?',key[:1]).fetchone()
                    if not current or any(item[k]!=v for k,v in json.loads(current[0]).items()):
                        continue
                    claim = db.execute("""INSERT INTO deliveries VALUES(?,?,?,'sending',?)
                        ON CONFLICT(id,due,channel) DO UPDATE SET status='sending',retry=excluded.retry
                        WHERE status NOT IN ('sent','task_only') AND retry<=?""",(*key,int(time.time())+600,int(time.time())))
                    if not claim.rowcount:
                        continue
                try:
                    status = deliver(channel,item,due,now)
                except Exception:
                    status = 'failed'
                with self.ledger.db() as db:
                    db.execute('UPDATE deliveries SET status=? WHERE id=? AND due=? AND channel=?',(status,*key))

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                print('Subscription reminder check failed',flush=True)
            time.sleep(60)
