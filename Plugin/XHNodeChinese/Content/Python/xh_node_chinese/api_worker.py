"""Bounded background API requests; importing UE dictionaries stays on its tick."""
import json
import os
import queue
import re
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from . import core


class ApiPipeline:
    def __init__(self, config, batches, folder, processed, accepted, stopped,
                 transport, validate, errors, max_pending=8, prepare_result=None):
        self.config = config
        self.batches = batches
        self.folder = Path(folder)
        self.processed = set(processed)
        self.accepted = set(accepted)
        self.initial_accepted = frozenset(accepted)
        self.prepare_result = prepare_result
        self.issues = queue.Queue()
        self.stopped = stopped
        self.transport, self.validate, self.errors = transport, validate, errors
        self.concurrency = max(1, min(4, int(config.get('concurrency', 2))))
        self.max_pending = max(1, min(8, int(max_pending)))
        self.condition = threading.Condition()
        self.ready = set()
        self.active = 0
        self.failed = False
        self.error = None
        self.translated = 0
        self.reused = 0
        self.max_outstanding = 0
        self.started = time.monotonic()

    def acknowledge(self, names):
        with self.condition:
            self.accepted.update(names)
            self.ready.difference_update(self.accepted)
            self.condition.notify_all()

    def cancel(self):
        with self.condition:
            # Serialize cancellation with result publication. Once cancel()
            # returns no in-flight HTTP reply can publish a new response file.
            self.stopped.set()
            self.condition.notify_all()

    def stats(self):
        with self.condition:
            return {'concurrency': self.concurrency, 'active': self.active,
                    'ready_batches': len(self.ready), 'pending_limit': self.max_pending,
                    'translated_batches': self.translated, 'reused_batches': self.reused,
                    'max_outstanding': self.max_outstanding,
                    'elapsed_seconds': round(time.monotonic()-self.started, 3)}

    def _fail(self, error):
        message = str(error)
        key = self.config.get('api_key')
        if isinstance(key, str) and key:
            message = message.replace(key, '[密钥已隐藏]')
        with self.condition:
            self.failed = True
            if self.error is None:
                self.error = message[:600]
                self.errors.put(self.error)

    def _ready(self, name, reused=False):
        with self.condition:
            if name not in self.accepted:
                self.ready.add(name)
            if reused:
                self.reused += 1
            else:
                self.translated += 1
            self.max_outstanding = max(self.max_outstanding, len(self.ready)+self.active)

    def _existing(self, target, batch):
        if not target.exists():
            return False
        self.validate(batch, json.loads(target.read_text(encoding='utf-8-sig')))
        self._ready(target.name, reused=True)
        return True

    def _publish(self, target, batch, data):
        # Publishing is create-only: a manual/late response that arrives between
        # our existence check and rename must never be overwritten. Windows
        # rename has those semantics; link supplies them on POSIX too.
        temporary = target.with_name('.' + target.name + '.api-' + uuid.uuid4().hex + '.tmp')
        try:
            core.write_json(temporary, data)
            if self.stopped.is_set():
                return
            try:
                if os.name == 'nt':
                    os.rename(temporary, target)
                else:
                    os.link(temporary, target)
            except FileExistsError:
                if not self._existing(target, batch):
                    raise RuntimeError('译文文件在写入时发生变化，请检查任务目录后继续。')
                return
            self._ready(target.name)
        finally:
            temporary.unlink(missing_ok=True)

    def _pending_jobs(self):
        # A paid reply may be on disk but not imported yet. A partial reply and
        # its later corrections use independent files. Reserve by ID, not filename.
        originals = {i['id']:i for b in self.batches for i in b['items']}
        reserved = set(self.processed)
        used = set(self.initial_accepted)
        for path in sorted(self.folder.glob('response*.json')):
            if not (path.name=='response.json' or re.fullmatch(r'response-\d{4,}\.json',path.name)):
                continue
            if path.name in self.initial_accepted:continue
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            ids = [i['id'] for i in data['translations']+data['skipped']]
            if not ids or any(i in reserved or i not in originals for i in ids) or len(set(ids))!=len(ids):
                raise ValueError('已有译文含未知或重复编号，请检查任务文件夹。')
            if path.name=='response.json' and len(ids)!=len(originals):
                raise ValueError('已有全量译文不完整，请检查任务文件夹。')
            self.validate(dict(self.batches[0],items=[originals[i] for i in ids]), data)
            reserved.update(ids)
            used.add(path.name)
            self._ready(path.name, reused=True)
        jobs = deque()
        extra = len(self.batches)
        for number,batch in enumerate(self.batches,1):
            remaining = [i for i in batch['items'] if i['id'] not in reserved]
            if not remaining:continue
            name = f'response-{number:04d}.json'
            while name in used:
                extra += 1
                name = f'response-{extra:04d}.json'
            used.add(name)
            jobs.append((self.folder/name,dict(batch,items=remaining)))
        return jobs

    def run(self):
        # Only this coordinator writes response files. HTTP threads return data;
        # they never touch Session.state or any Unreal object/dictionary.
        try:
            jobs = self._pending_jobs()
        except Exception as error:
            if not self.stopped.is_set():
                self._fail(error)
            return

        results = queue.Queue()

        def fetch(target, batch):
            try:
                data = self.transport(self.config, batch)
                if self.prepare_result:
                    data,issues = self.prepare_result(batch,data)
                    if issues:
                        self.issues.put(issues)
                        valid = [i for i in batch['items'] if i['id'] not in issues]
                        if not valid:
                            raise ValueError('本批没有可用译文。'+next(iter(issues.values()))+
                                             ' 已暂停，请检查模型后手动继续。')
                        batch = dict(batch,items=valid)
                data = self.validate(batch,data)
                results.put((target, batch, data, None))
            except Exception as error:
                # Mark the failure before waking the coordinator, so a ready
                # success cannot open another paid request in the meantime.
                if not self.stopped.is_set():
                    self._fail(error)
                results.put((target, batch, None, error))

        while jobs or self.active:
            if self.stopped.is_set() or self.failed:
                jobs.clear()
            # Reserve space for in-flight calls as well as completed results.
            # When UE is busy importing, no more paid calls enter the backlog.
            while jobs and not self.stopped.is_set() and not self.failed:
                with self.condition:
                    if self.active >= self.concurrency or len(self.ready)+self.active >= self.max_pending:
                        break
                    target, batch = jobs.popleft()
                    self.active += 1
                    self.max_outstanding = max(self.max_outstanding, len(self.ready)+self.active)
                thread = threading.Thread(target=fetch, args=(target, batch), daemon=True)
                thread.start()
            if not self.active:
                if not jobs:
                    return
                with self.condition:
                    self.condition.wait(.1)
                continue
            try:
                target, batch, data, error = results.get(timeout=.1)
            except queue.Empty:
                continue
            with self.condition:
                self.active -= 1
            if self.stopped.is_set():
                continue
            if error is not None:
                self._fail(error)
                continue
            try:
                # A completed concurrent batch remains useful if another failed.
                # Recheck existing files without overwriting late/manual results.
                with self.condition:
                    if self.stopped.is_set():
                        continue
                    if not self._existing(target, batch):
                        self._publish(target, batch, data)
            except Exception as error:
                self._fail(error)
