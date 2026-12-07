import importlib.util
from pathlib import Path
import sqlite3
import tempfile
import unittest

SPEC=importlib.util.spec_from_file_location('yogurt_status',Path(__file__).resolve().parents[1]/'status.py')
module=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(module)

class StatusTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def database(self):
        c=sqlite3.connect(self.root/'yogurt.db')
        c.execute('create table meetings(id text,title text,state text,started_at integer,ended_at integer,duration_ms integer,transcription_state text,transcription_pending integer,trashed_at integer)')
        c.commit();return c
    def test_missing_database_is_not_created(self):
        self.assertFalse(module.snapshot(self.root)['available']);self.assertFalse((self.root/'yogurt.db').exists())
    def test_live_wal_metadata_and_no_transcript_access(self):
        c=self.database();c.execute('pragma journal_mode=WAL')
        c.execute('insert into meetings values(?,?,?,?,?,?,?,?,?)',('live','<img src="remote">','recording',1000,None,None,None,1,None));c.commit()
        result=module.snapshot(self.root)
        self.assertEqual(result['recording']['id'],'live');self.assertEqual(result['recording']['title'],'<img src="remote">');self.assertEqual(c.execute('select count(*) from meetings').fetchone()[0],1)
        c.close()
    def test_finished_duration_and_trash_filter(self):
        c=self.database()
        for i in range(5):c.execute('insert into meetings values(?,?,?,?,?,?,?,?,?)',(str(i),'Meeting','done',1000+i,61000+i,None,'done',0,None if i<4 else 90000))
        c.commit();c.close();result=module.snapshot(self.root)
        self.assertEqual(len(result['recent']),3);self.assertEqual(result['recent'][0]['id'],'3');self.assertEqual(result['recent'][0]['durationMs'],60000)
    def test_schema_drift_and_corruption_fail_closed(self):
        (self.root/'yogurt.db').write_text('not a database');self.assertFalse(module.snapshot(self.root)['available'])
    def test_titles_are_bounded(self):
        c=self.database();c.execute('insert into meetings values(?,?,?,?,?,?,?,?,?)',('1','x'*10000,'done',1000,2000,None,None,0,None));c.commit();c.close()
        self.assertEqual(len(module.snapshot(self.root)['recent'][0]['title']),160)

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.proc=self.root/'proc';self.proc.mkdir()
    def tearDown(self):self.temp.cleanup()
    def process(self, pid, *args):
        directory=self.proc/str(pid);directory.mkdir()
        (directory/'cmdline').write_bytes(('\0'.join(args)+'\0').encode())
    def test_main_process_without_tray_or_library(self):
        self.process(1,'/opt/yogurt/yogurt-bin','--hidden')
        self.assertIs(module.app_running(proc=self.proc),True)
        result=module.collect_status(proc=self.proc)
        self.assertTrue(result['appRunning'])
    def test_helpers_and_unrelated_arguments_do_not_prove_liveness(self):
        self.process(1,'/opt/yogurt/yogurt-bin','--type=renderer')
        self.process(2,'/usr/bin/bash','yogurt')
        self.process(3,'/opt/yogurt/yogurt-audio')
        self.assertIs(module.app_running(proc=self.proc),False)
    def test_electron_appimage_and_profiles(self):
        self.process(1,'/usr/bin/electron','/opt/Yogurt/resources/app.asar','--user-data-dir',str(self.root))
        self.assertIs(module.app_running(self.root,self.proc),True)
        self.assertIs(module.app_running(self.root/'other',self.proc),False)
        self.process(2,'/opt/Yogurt-linux-x86_64.AppImage')
        self.assertIs(module.app_running(proc=self.proc),True)
    def test_electron_rewritten_process_title(self):
        self.process(1,'/opt/yogurt/yogurt-bin --ozone-platform=x11 --hidden')
        self.assertIs(module.app_running(proc=self.proc),True)
    def test_kernel_executable_identity_with_spaces(self):
        self.process(1,'/opt/My Apps/yogurt-bin --hidden')
        (self.proc/'1'/'exe').symlink_to('/opt/My Apps/yogurt-bin')
        self.assertIs(module.app_running(proc=self.proc),True)
    def test_unavailable_process_source_is_unknown(self):
        self.assertIsNone(module.app_running(proc=self.root/'missing'))
    def test_crashed_recording_is_not_live(self):
        from unittest.mock import patch
        metadata={'available':True,'recent':[],'recording':{'id':'stale'}}
        with patch.object(module,'snapshot',return_value=metadata.copy()):
            self.assertIsNone(module.collect_status(proc=self.proc)['recording'])
        self.process(1,'/opt/yogurt/yogurt-bin')
        with patch.object(module,'snapshot',return_value=metadata.copy()):
            self.assertEqual(module.collect_status(proc=self.proc)['recording']['id'],'stale')

if __name__=='__main__':unittest.main()
