"""Synthetic, offline API concurrency/resume/backpressure regressions."""
import json
from pathlib import Path
import queue
import statistics
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'Content/Python'))
from xh_node_chinese import core, multi_translate as mt
from xh_node_chinese.api_worker import ApiPipeline


def response(batch, translation='合成译文'):
    return {'request_id':batch['request_id'], 'translations':[
        {'id':item['id'], 'translation':translation} for item in batch['items']], 'skipped':[]}


def request(count):
    return {'request_id':'synthetic-request', 'protocol':2, 'items':[
        {'id':str(index+1), 'kind':'term', 'source':'SyntheticEntry'+chr(65+index//26)+chr(65+index%26)}
        for index in range(count)]}


def wait_until(predicate, timeout=3):
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        if predicate():return True
        threading.Event().wait(.005)
    return predicate()


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='xh-api-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.plugin=self.root/'Plugin';self.save=self.root/'Saved'
        (self.plugin/'Dictionaries').mkdir(parents=True);self.save.mkdir()
        self.user=self.plugin/'Dictionaries/User.csv'
        self.user.write_text('Key,Value\n',encoding='utf-8')
        self.folder=self.save/'TranslationRequests'/'synthetic-request'
        self.folder.mkdir(parents=True)
        self.config={'api_key':'synthetic-secret-never-send', 'concurrency':2}

    def session(self, count):
        req=request(count)
        core.write_json(self.folder/'request.json', req)
        session=mt.Session(self.plugin,self.save)
        session.state={'phase':'waiting','provider':'api','request_id':req['request_id'],
            'folder':str(self.folder),'total':count,'completed':0,
            'processed_ids':[],'accepted_files':{}}
        session.persist()
        return session, req

    def pipeline(self, count, transport, **options):
        req=request(count)
        pipeline=ApiPipeline(self.config,mt.batches(req),self.folder,set(),{},
            threading.Event(),transport,mt.validate_batch,queue.Queue(),**options)
        thread=threading.Thread(target=pipeline.run)
        thread.start()
        self.addCleanup(lambda:thread.join(3))
        self.addCleanup(pipeline.cancel)
        return pipeline,thread

    def test_two_calls_run_concurrently_without_writing_user_dictionary(self):
        session,_=self.session(48)
        release=threading.Event();entered=threading.Event();lock=threading.Lock()
        seen=[];active=0;maximum=0
        self.addCleanup(release.set)
        def transport(config,batch):
            nonlocal active,maximum
            with lock:
                active+=1;maximum=max(active,maximum);seen.append(threading.get_ident())
                if active==2:entered.set()
            release.wait(3)
            with lock:active-=1
            return response(batch)
        before=self.user.read_bytes()
        self.assertTrue(session.start_api(self.config,transport))
        self.assertTrue(entered.wait(2))
        self.assertEqual(maximum,2)
        self.assertTrue(all(identity!=threading.get_ident() for identity in seen))
        release.set();session.worker.join(3)
        self.assertFalse(session.worker.is_alive())
        self.assertEqual(self.user.read_bytes(),before)
        self.assertEqual(len(list(self.folder.glob('response-*.json'))),2)
        self.assertTrue(session.poll());self.assertEqual(session.state['phase'],'done')
        self.assertEqual(session.state['completed'],48)

    def test_eight_batch_backlog_stops_paid_calls_until_acknowledged(self):
        calls=[]
        def transport(config,batch):calls.append(batch['items'][0]['id']);return response(batch)
        self.config['concurrency']=4
        pipeline,thread=self.pipeline(24*20,transport)
        self.assertTrue(wait_until(lambda:pipeline.stats()['ready_batches']==8))
        self.assertTrue(wait_until(lambda:pipeline.stats()['active']==0))
        self.assertEqual(len(calls),8)
        self.assertTrue(thread.is_alive())
        self.assertLessEqual(pipeline.stats()['max_outstanding'],8)
        while thread.is_alive():
            pipeline.acknowledge([p.name for p in self.folder.glob('response-*.json')])
            thread.join(.05)
        self.assertEqual(len(calls),20)
        self.assertLessEqual(pipeline.stats()['max_outstanding'],8)

    def test_cancel_discards_inflight_replies_and_stops_new_calls(self):
        both=threading.Event();release=threading.Event();calls=[];lock=threading.Lock()
        self.addCleanup(release.set)
        def transport(config,batch):
            with lock:
                calls.append(batch['items'][0]['id'])
                if len(calls)==2:both.set()
            release.wait(3)
            return response(batch)
        pipeline,thread=self.pipeline(96,transport)
        self.assertTrue(both.wait(2))
        pipeline.cancel();release.set();thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(calls),2)
        self.assertEqual(list(self.folder.glob('response-*.json')),[])

    def test_failure_keeps_success_redacts_key_and_resumes_only_missing(self):
        session,_=self.session(96)
        failed=threading.Event();calls=[]
        def transport(config,batch):
            first=batch['items'][0]['id'];calls.append(first)
            if first=='1':
                self.assertTrue(failed.wait(2));return response(batch)
            failed.set()
            raise RuntimeError('Synthetic service failure '+config['api_key'])
        session.start_api(self.config,transport);session.worker.join(3)
        self.assertFalse(session.worker.is_alive())
        self.assertEqual(set(calls),{'1','25'})
        self.assertEqual([p.name for p in self.folder.glob('response-*.json')],['response-0001.json'])
        self.assertTrue(session.poll());self.assertEqual(session.state['completed'],24)
        self.assertEqual(session.state['phase'],'error')
        self.assertNotIn(self.config['api_key'],session.path.read_text(encoding='utf-8'))
        restarted=mt.Session(self.plugin,self.save);remaining=[]
        def succeed(config,batch):
            remaining.extend(i['id'] for i in batch['items']);return response(batch)
        restarted.start_api(self.config,succeed);restarted.worker.join(3)
        self.assertFalse(restarted.worker.is_alive())
        self.assertTrue(restarted.poll());self.assertEqual(restarted.state['phase'],'done')
        self.assertEqual(restarted.state['completed'],96)
        self.assertEqual(len(remaining),72)
        self.assertTrue(set(remaining).isdisjoint({str(i) for i in range(1,25)}))

    def test_existing_valid_response_is_reused_without_paid_request(self):
        session,req=self.session(48)
        core.write_json(self.folder/'response-0001.json',response(mt.batches(req)[0]))
        calls=[]
        def transport(config,batch):calls.extend(i['id'] for i in batch['items']);return response(batch)
        session.start_api(self.config,transport);session.worker.join(3)
        self.assertEqual(calls,[str(i) for i in range(25,49)])
        self.assertTrue(session.poll());self.assertEqual(session.state['completed'],48)
        self.assertEqual(session.api_pipeline.stats()['reused_batches'],1)

    def test_bad_existing_response_stops_without_automatic_rebilling(self):
        session,_=self.session(48)
        core.write_json(self.folder/'response-0001.json',{'request_id':'wrong','translations':[],'skipped':[]})
        calls=[]
        session.start_api(self.config,lambda config,batch:calls.append(batch))
        session.worker.join(3)
        self.assertFalse(session.worker.is_alive());self.assertEqual(calls,[])
        self.assertFalse(session.poll());self.assertEqual(session.state['phase'],'error')
        self.assertEqual(self.user.read_text(encoding='utf-8'),'Key,Value\n')

    def test_partial_batch_resume_sends_only_unprocessed_ids(self):
        session,_=self.session(48)
        session.state.update(processed_ids=['1','2','3','4','5'],completed=5)
        session.persist();calls=[]
        def transport(config,batch):calls.extend(i['id'] for i in batch['items']);return response(batch)
        session.start_api(self.config,transport);session.worker.join(3)
        self.assertFalse(session.worker.is_alive())
        self.assertEqual(len(calls),43);self.assertTrue(set(calls).isdisjoint({'1','2','3','4','5'}))
        self.assertTrue(session.poll());self.assertEqual(session.state['completed'],48)

    def test_manual_file_arriving_during_atomic_publish_is_preserved(self):
        req=request(24);batch=mt.batches(req)[0];target=self.folder/'response-0001.json'
        real_write=core.write_json;manual=response(batch,'手工保留译文')
        def racing_write(path,data):
            if Path(path).name.startswith('.response-') and not target.exists():
                real_write(target,manual)
            return real_write(path,data)
        with patch.object(core,'write_json',side_effect=racing_write):
            pipeline,thread=self.pipeline(24,lambda config,batch:response(batch))
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')),manual)
        self.assertTrue(pipeline.errors.empty())
        self.assertEqual(list(self.folder.glob('*.tmp')),[])

    def test_cancellation_during_staging_discards_unpublished_reply(self):
        session,_=self.session(24)
        staged=threading.Event();release=threading.Event();canceled=threading.Event()
        self.addCleanup(release.set);real_write=core.write_json
        def delayed_write(path,data):
            result=real_write(path,data)
            if Path(path).name.startswith('.response-'):
                staged.set();release.wait(3)
            return result
        with patch.object(core,'write_json',side_effect=delayed_write):
            session.start_api(self.config,lambda config,batch:response(batch))
            self.assertTrue(staged.wait(2))
            cancel=threading.Thread(target=lambda:(session.cancel(),canceled.set()))
            cancel.start()
            self.assertTrue(wait_until(session.stop_event.is_set))
            release.set();cancel.join(3);session.worker.join(3)
        self.assertTrue(canceled.is_set());self.assertFalse(session.worker.is_alive())
        self.assertEqual(list(self.folder.glob('response-*.json')),[])
        self.assertEqual(list(self.folder.glob('*.tmp')),[])

    def test_configurable_concurrency_and_backlog_are_bounded(self):
        for supplied,expected in ((0,1),(1,1),(2,2),(99,4)):
            pipeline=ApiPipeline(dict(self.config,concurrency=supplied),[],self.folder,set(),{},
                threading.Event(),lambda *_:None,mt.validate_batch,queue.Queue(),max_pending=99)
            self.assertEqual(pipeline.concurrency,expected)
            self.assertEqual(pipeline.max_pending,8)


def benchmark():
    samples={}
    for concurrency in (1,2):
        values=[]
        for cycle in range(3):
            with tempfile.TemporaryDirectory(prefix='xh-api-bench-') as temp:
                def transport(config,batch):
                    time.sleep(.08)
                    return response(batch)
                pipeline=ApiPipeline({'api_key':'synthetic','concurrency':concurrency},
                    mt.batches(request(144)),Path(temp),set(),{},threading.Event(),
                    transport,mt.validate_batch,queue.Queue())
                started=time.perf_counter();pipeline.run();elapsed=time.perf_counter()-started
                assert pipeline.errors.empty() and len(list(Path(temp).glob('response-*.json')))==6
                values.append(elapsed)
        samples[str(concurrency)]=values
    serial=statistics.median(samples['1']);parallel=statistics.median(samples['2'])
    return {'scope':'Synthetic transport only; excludes real provider latency and dictionary import.',
            'items':144,'batches':6,'latency_seconds_per_batch':.08,
            'serial_median_seconds':serial,'parallel_median_seconds':parallel,
            'synthetic_speedup':serial/parallel,'samples_seconds':samples,
            'real_api_called':False}


if __name__=='__main__':
    if '--benchmark' in sys.argv:
        print(json.dumps(benchmark(),ensure_ascii=False,indent=2))
    else:
        unittest.main()
