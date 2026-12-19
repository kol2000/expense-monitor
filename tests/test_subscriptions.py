import json
import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock
from urllib.parse import parse_qs

from test_ledger import TestDirectory
from ledger import Ledger
from subscriptions import Subscriptions, upcoming, deliver


@patch.dict('os.environ',{'TODOIST_TOKEN':'fake','TELEGRAM_CHAT_ID':'1','TELEGRAM_BOT_TOKEN':'fake'})
class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp=TestDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger=Ledger(tmp.name+'/test.db')
        self.plans=Subscriptions(self.ledger)
        self.row=dict(name='Service',amount='100.55',start='2028-01-31T00:00',cycle='month',
                      channels=['telegram','todoist'])

    def test_calendar(self):
        self.assertEqual(upcoming(self.row,datetime(2028,2,1)),datetime(2028,2,29))
        self.assertEqual(upcoming(self.row,datetime(2028,3,1)),datetime(2028,3,31))
        yearly=dict(self.row,start='2028-02-29T06:20',cycle='year')
        self.assertEqual(upcoming(yearly,datetime(2029,1,1)),datetime(2029,2,28,6,20))
        self.assertEqual(upcoming(yearly,datetime(2032,1,1)),datetime(2032,2,29,6,20))

    def test_import_atomic_and_private(self):
        with self.assertRaises(ValueError):self.plans.save(dict(items=[self.row,self.row]))
        self.assertFalse(self.plans.listing()['items'])
        self.plans.save(dict(items=[self.row]))
        item=self.plans.listing()['items'][0]
        self.assertEqual(item['channels'],[])
        self.assertEqual(item['amount'],10055)
        self.assertFalse(self.ledger.records())
        with self.assertRaises(ValueError):self.plans.save(dict(items=[dict(id=item['id'],remove=True)]))

    @patch('subscriptions.deliver',return_value='sent')
    def test_once_per_channel_and_cycle(self,send):
        self.plans.save(self.row)
        self.plans.tick(datetime(2028,1,30,18,59))
        self.assertFalse(send.called)
        self.plans.tick(datetime(2028,1,30,19))
        Subscriptions(self.ledger).tick(datetime(2028,1,30,20))
        self.assertEqual(send.call_count,2)
        self.plans.tick(datetime(2028,2,28,19))
        self.assertEqual(send.call_count,4)

    @patch('subscriptions.deliver',return_value='sent')
    def test_once_pause_and_remove(self,send):
        self.plans.save(dict(self.row,cycle='once',amount='',paused=True))
        self.plans.tick(datetime(2028,1,30,19))
        sid=self.plans.listing()['items'][0]['id']
        self.plans.save(dict(self.row,id=sid,cycle='once'))
        self.plans.tick(datetime(2028,2,1))
        self.assertFalse(send.called)
        self.plans.save(dict(id=sid,remove=True))
        self.assertFalse(self.plans.listing()['items'])

    @patch('subscriptions.time.time',return_value=1000)
    @patch('subscriptions.deliver',side_effect=[OSError(),'sent','sent'])
    def test_retry_only_failed(self,send,clock):
        self.plans.save(self.row)
        now=datetime(2028,1,30,19)
        self.plans.tick(now)
        self.plans.tick(now)
        self.assertEqual(send.call_count,2)
        clock.return_value=1601
        self.plans.tick(now)
        self.assertEqual(send.call_count,3)
        self.assertEqual(send.call_args.args[0],'todoist')

    def test_todoist_request(self):
        self.plans.save(self.row)
        item=self.plans.listing()['items'][0]
        def respond(req,timeout):
            task,alert=json.loads(parse_qs(req.data.decode())['commands'][0])
            self.assertEqual(task['args']['due']['date'],'2028-01-30T21:00:00Z')
            self.assertEqual(alert['args']['item_id'],task['temp_id'])
            response=MagicMock()
            response.__enter__.return_value.read.return_value=json.dumps({'sync_status':{task['uuid']:'ok'}})
            return response
        with patch('subscriptions.urllib.request.urlopen',respond):
            result=deliver('todoist',item,datetime(2028,1,31),datetime(2028,1,30,19))
            self.assertEqual(result,'task_only')
