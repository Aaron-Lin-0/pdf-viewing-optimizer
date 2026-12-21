import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import json
import shutil
from unittest.mock import Mock, patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from pypdf import PdfReader,PdfWriter
from pypdf.generic import ArrayObject,DictionaryObject,NameObject,NumberObject,TextStringObject,DecodedStreamObject
from annotation_ink import flatten_ink,consolidate_ink,verify_consolidated
from navigation import navigation_fingerprint
from viewing_copy import (verify_candidate,choose_candidate,visual_delta,reader_for,build_candidate,
                          build_qpdf_candidate,benchmark_pages,benchmark_worker,benchmarks,optimize_viewing,qpdf_identity,
                          verify_pdfjs_page,node_identity,RunBudget,TimeBudgetExceeded,_run,_store_candidate,
                          VerificationSession,verification_resources,verify_pdfjs)
from test_inline_handwriting import fixture
from PIL import Image


def annotation_fixture():
    w,parents,leaf=fixture()
    page=w.pages[0]
    page[NameObject('/Contents')]=w._add_object(DecodedStreamObject())
    ann=DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Stamp'),
                          NameObject('/Name'):NameObject('/#ONYX-STROKE'),NameObject('/F'):NumberObject(4),
                          NameObject('/Rect'):ArrayObject([NumberObject(x) for x in [0,0,60,60]]),
                          NameObject('/AP'):DictionaryObject({NameObject('/N'):leaf.indirect_reference})})
    page[NameObject('/Annots')]=ArrayObject([w._add_object(ann)])
    return w,page,ann


class ViewingTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows cache path conventions')
    def test_cache_directory_handles_local_unc_and_extended_paths(self):
        from pdf_runtime import filesystem_path
        for original, expected in [
            (r'C:\cache', '\\\\?\\C:\\cache'),
            (r'\\server\share\cache', '\\\\?\\UNC\\server\\share\\cache'),
            ('\\\\?\\C:\\cache', '\\\\?\\C:\\cache'),
        ]:
            with self.subTest(path=original):
                self.assertEqual(str(filesystem_path(original)), expected)

    def test_verification_cache_renders_compares_and_cleans_long_paths(self):
        from pdf_runtime import temporary_directory
        with temporary_directory() as folder:
            root=Path(folder);source=root/'s.pdf'
            writer=PdfWriter();writer.add_blank_page(width=60,height=60);writer.write(source);writer.close()
            cache=root
            while len(str(cache)) < 280:
                cache=cache/'long-cache-segment'
            session=VerificationSession(source,cache,1)
            try:
                self.assertTrue(all(row['exact'] for row in session.compare(source,[0])))
                self.assertTrue(all(row['exact'] for row in session.compare(source,[0])))
                self.assertEqual(session.stats['source_renders_created'],1)
                self.assertEqual(session.stats['source_renders_reused'],1)
                self.assertTrue(session._source_path(0).is_file())
            finally:
                session.close(force=True)
                shutil.rmtree(session.directory)
            self.assertFalse(session.directory.exists())

    def test_pdfjs_heap_reserves_ram_across_workers(self):
        from viewing_copy import pdfjs_heap_args
        for available,workers,expected in [(None,2,[]),(8,2,[]),(20,2,['--max-old-space-size=5120']),
                                           (20,1,['--max-old-space-size=8192']),(64,4,['--max-old-space-size=8192'])]:
            with self.subTest(available=available,workers=workers),\
                 patch('batch_workflow.system_resources',return_value={'available_ram_bytes':available*1024**3 if available else None}):
                self.assertEqual(pdfjs_heap_args(workers),expected)

    def test_smaller_exact_copy_needs_no_render_speedup(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            base,small=[Path(folder)/name for name in ['base.pdf','small.pdf']]
            base.write_bytes(b'0'*100);small.write_bytes(b'0'*40)
            records=[{'file':str(path.absolute()),'page':1,'mode':'render',
                      'cold':{'wall':1,'cpu':cpu},'cached':{'wall':.1}} for path,cpu in [(base,1),(small,1.04)]]
            candidate={'path':str(small),'exact':True}
            self.assertIs(choose_candidate(base,[candidate],records),candidate)
            records[1]['cold']['cpu']=1.06
            self.assertIsNone(choose_candidate(base,[candidate],records))

    def test_verification_session_reuses_source_evidence_with_one_and_two_workers(self):
        for workers in (1,2):
            with self.subTest(workers=workers), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                root=Path(folder);source=root/'source.pdf';first=root/'first.pdf';second=root/'second.pdf'
                writer=PdfWriter();writer.add_blank_page(width=60,height=60);writer.add_blank_page(width=90,height=60)
                writer.write(source);shutil.copyfile(source,first);shutil.copyfile(source,second)
                session=VerificationSession(source,root/'evidence',workers)
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        one=verify_candidate(source,first,{'converted':{},'evidence':[]},session=session)
                        two=verify_candidate(source,second,{'converted':{},'evidence':[]},session=session)
                    self.assertEqual(one,two)
                    self.assertEqual(session.stats['source_renders_created'],2)
                    self.assertEqual(session.stats['source_renders_reused'],2)
                    self.assertEqual(session.stats['source_signatures_created'],2)
                    self.assertEqual(session.stats['source_signatures_reused'],2)
                finally:session.close(force=True)

    def test_worker_selection_rejects_invalid_values(self):
        with patch('viewing_copy.logical_cpu_count',return_value=4):
            self.assertEqual(verification_resources(None)['effective_workers'],2)
            self.assertEqual(verification_resources(4)['estimated_ram_bytes'],6*1024**3)
            for value in (0,5,True,1.5):
                with self.subTest(value=value),self.assertRaises(ValueError):verification_resources(value)

    def test_benchmarks_repeat_render_but_prepare_once(self):
        calls=[]
        def worker(path,page,mode,**_kwargs):
            calls.append(mode)
            common={'file':str(Path(path).absolute()),'page':page,'mode':mode,'load':{'wall':0}}
            if mode=='prepare':return {**common,'prepare':{'wall':1},'operators':1,'annotations':{'count':0},'rss':1}
            return {**common,'cold':{'wall':1,'cpu':1},'cached':{'wall':1},'rss':1}
        with patch('viewing_copy.benchmark_worker',side_effect=worker):
            benchmarks(['source.pdf'],[1])
        self.assertEqual(calls.count('render'),3)
        self.assertEqual(calls.count('prepare'),1)

    def test_parallel_candidate_generation_schedules_before_collecting(self):
        class Pool:
            instances=[]
            def __init__(self,max_workers):self.max_workers=max_workers;self.submissions=[];Pool.instances.append(self)
            def __enter__(self):return self
            def __exit__(self,*_args):pass
            def submit(self,fn,*args):
                self.submissions.append((fn,args))
                pool=self
                class Future:
                    def result(self):
                        self_test.assertEqual(len(pool.submissions),3)
                        return fn(*args)
                return Future()
        class Session:
            def __init__(self,*_args):
                self.stats={key:0 for key in ('source_renders_created','source_renders_reused','source_signatures_created','source_signatures_reused')}
                self.pool=object()
            def close(self,force=False):self.pool=None
        self_test=self
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';output=Path(folder)/'output.pdf'
            writer=PdfWriter();writer.add_blank_page(width=60,height=60);writer.write(source)
            def build(src,dst,kind):
                shutil.copyfile(src,dst);return {'kind':kind,'converted':{},'evidence':[],'count':0}
            verified={'exact':True,'pages':[],'normalized_missing_OC':False,'full':True,'checks':{}}
            with patch('viewing_copy.ProcessPoolExecutor',Pool),patch('viewing_copy.VerificationSession',Session),\
                 patch('viewing_copy.benchmark_worker',return_value={}),\
                 patch('viewing_copy.node_identity',return_value={'path':'node','version':'fixture','sha256':'f'*64}),\
                 patch('viewing_copy.build_candidate',side_effect=build),\
                 patch('viewing_copy.verify_candidate',return_value=verified),\
                 patch('viewing_copy.benchmarks',return_value=[]),patch('viewing_copy.choose_candidate',return_value=None),\
                 patch('viewing_copy.qpdf_identity',side_effect=ValueError('unavailable')),\
                 patch('pymupdf.open',side_effect=ValueError('packing unavailable')):
                with contextlib.redirect_stdout(io.StringIO()):
                    optimize_viewing(source,output,verification_workers=2,parallel_candidates=True)
            report=json.loads(output.with_suffix('.json').read_text())
            self.assertEqual((Pool.instances[0].max_workers,len(Pool.instances[0].submissions)),(2,3))
            self.assertEqual(report['candidate_generation'],{'parallel':True,'workers':2})

    def test_optimizer_selection_limits_candidate_families(self):
        class PackedDocument:
            def __enter__(self):return self
            def __exit__(self,*_args):pass
            def save(self,path,**_kwargs):Path(path).write_bytes(b'x')
        verified={'exact':True,'pages':[],'normalized_missing_OC':False,'full':True,'checks':{}}
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';writer=PdfWriter();writer.add_blank_page(width=60,height=60);writer.write(source)
            with patch('viewing_copy.benchmark_worker',return_value={}),\
                 patch('viewing_copy.node_identity',return_value={'path':'node','version':'fixture','sha256':'f'*64}),\
                 patch('viewing_copy.verify_candidate',return_value=verified),\
                 patch('viewing_copy.benchmarks',return_value=[]),patch('viewing_copy.choose_candidate',return_value=None),\
                 patch('viewing_copy.build_candidate',side_effect=AssertionError('repository candidate ran')),\
                 patch('viewing_copy.qpdf_identity',return_value=('qpdf','qpdf fixture','f'*64)),\
                 patch('viewing_copy.build_qpdf_candidate',side_effect=lambda src,dst,*_args:shutil.copyfile(src,dst)),\
                 patch('pymupdf.open',side_effect=AssertionError('PyMuPDF ran')):
                with contextlib.redirect_stdout(io.StringIO()):optimize_viewing(source,Path(folder)/'qpdf.pdf',optimizer='qpdf')
            qpdf=json.loads((Path(folder)/'qpdf.json').read_text())
            self.assertEqual(qpdf['optimizer'],'qpdf')
            self.assertEqual([item['kind'] for item in qpdf['candidates']],['qpdf-flate'])
            with patch('viewing_copy.benchmark_worker',return_value={}),\
                 patch('viewing_copy.node_identity',return_value={'path':'node','version':'fixture','sha256':'f'*64}),\
                 patch('viewing_copy.verify_candidate',return_value=verified),\
                 patch('viewing_copy.benchmarks',return_value=[]),patch('viewing_copy.choose_candidate',return_value=None),\
                 patch('viewing_copy.build_candidate',side_effect=AssertionError('repository candidate ran')),\
                 patch('viewing_copy.qpdf_identity',side_effect=AssertionError('qpdf ran')),\
                 patch('pymupdf.open',return_value=PackedDocument()):
                with contextlib.redirect_stdout(io.StringIO()):optimize_viewing(source,Path(folder)/'pymupdf.pdf',optimizer='pymupdf')
            packed=json.loads((Path(folder)/'pymupdf.json').read_text())
            self.assertEqual(packed['optimizer'],'pymupdf')
            self.assertEqual([item['kind'] for item in packed['candidates']],['packed-original-packed'])
        with self.assertRaisesRegex(ValueError,'Unknown'):optimize_viewing('missing.pdf','output.pdf',optimizer='other')
        with self.assertRaisesRegex(ValueError,'adaptive'):optimize_viewing('missing.pdf','output.pdf',optimizer='qpdf',parallel_candidates=True)

    def test_verification_worker_releases_previous_candidate(self):
        import verification_worker as worker
        created=[]
        class Document:
            def __init__(self,path):self.path=path;self.closed=False;created.append(self)
            def init_forms(self):pass
            def close(self):self.closed=True
        worker._DOCUMENTS.clear();worker._PERSISTENT.clear()
        try:
            with patch('verification_worker.pdfium.PdfDocument',side_effect=Document):
                source=worker._document('source.pdf',True)
                first=worker._document('first.pdf')
                self.assertIs(first,worker._document('first.pdf'))
                second=worker._document('second.pdf')
            self.assertFalse(source.closed);self.assertTrue(first.closed);self.assertFalse(second.closed)
        finally:
            for document in worker._DOCUMENTS.values():document.close()
            worker._DOCUMENTS.clear();worker._PERSISTENT.clear()

    def test_pdfjs_worker_missing_result_fails_closed(self):
        class Child:
            returncode=0
            def communicate(self,_input,timeout):return '', ''
            def poll(self):return 0
            def wait(self):return 0
        with patch('viewing_copy.subprocess.Popen',return_value=Child()):
            with self.assertRaisesRegex(ValueError,'missing result'):
                verify_pdfjs('source.pdf','candidate.pdf',1,workers=1,node='node')

    def test_pdfjs_screen_collects_pixel_rejections_and_still_raises_for_engine_errors(self):
        from verification_worker import AppearanceMismatch
        child = Mock()
        child.returncode=0
        mismatch={'page':1,'ok':False,'exact':False,'peak':1}
        child.communicate.return_value=(json.dumps(mismatch), '')
        with patch('viewing_copy.subprocess.Popen',return_value=child):
            self.assertEqual(verify_pdfjs('source.pdf','candidate.pdf',1,workers=1,node='node',
                                         collect_mismatches=True),[mismatch])
            with self.assertRaises(AppearanceMismatch):
                verify_pdfjs('source.pdf','candidate.pdf',1,workers=1,node='node')
            child.communicate.return_value=(json.dumps({'page':1,'error':'decoder failed'}), '')
            with self.assertRaisesRegex(ValueError,'decoder failed'):
                verify_pdfjs('source.pdf','candidate.pdf',1,workers=1,node='node',collect_mismatches=True)

    def test_pdfjs_heap_failure_retries_every_page_in_fresh_process(self):
        class Child:
            returncode=1
            def communicate(self,_input,timeout):return '', 'FATAL ERROR: heap limit allocation failed'
            def poll(self):return self.returncode
            def wait(self):return 0
            def terminate(self):self.returncode=-15
        for workers in (1,2):
            with self.subTest(workers=workers),patch('viewing_copy.subprocess.Popen',side_effect=lambda *a,**k:Child()),\
                 patch('viewing_copy.verify_pdfjs_page',side_effect=lambda s,c,p,*a:{'page':p,'ok':True}) as isolated:
                rows=verify_pdfjs('source.pdf','candidate.pdf',3,True,node='node',workers=workers,_page_cache=True)
                self.assertEqual([row['page'] for row in rows],[1,2,3])
                self.assertEqual([call.args for call in isolated.call_args_list],
                                 [('source.pdf','candidate.pdf',p,True,None,'node') for p in (1,2,3)])
        with patch('viewing_copy.subprocess.Popen',return_value=Child()),\
             patch('viewing_copy.verify_pdfjs_page',return_value={'page':1,'ok':False}) as isolated:
            with self.assertRaisesRegex(ValueError,'isolated acceptance'):
                verify_pdfjs('source.pdf','candidate.pdf',2,workers=1,node='node')
            self.assertEqual(isolated.call_count,1)
        with patch('viewing_copy.subprocess.Popen',return_value=Child()),\
             patch('viewing_copy.verify_pdfjs_page',side_effect=TimeBudgetExceeded('expired')):
            with self.assertRaises(TimeBudgetExceeded):
                verify_pdfjs('source.pdf','candidate.pdf',2,workers=1,node='node')

    def test_pdfjs_verification_worker_keeps_results_in_page_order(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';candidate=Path(folder)/'candidate.pdf'
            writer=PdfWriter();writer.add_blank_page(width=60,height=60);writer.add_blank_page(width=80,height=60)
            writer.write(source);shutil.copyfile(source,candidate)
            with contextlib.redirect_stdout(io.StringIO()):
                rows=verify_pdfjs(source,candidate,2,workers=2)
            self.assertEqual([row['page'] for row in rows],[1,2])
            self.assertTrue(all(row['exact'] for row in rows))

    def test_batched_gc_preserves_exact_results_and_rejects_changed_pixels(self):
        from verification_worker import AppearanceMismatch

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root = Path(folder)
            source, changed = root/'original.pdf', root/'changed.pdf'
            for path in (source, changed):
                with PdfWriter() as writer:
                    for index in range(5):
                        page = writer.add_blank_page(72, 96)
                        stream = DecodedStreamObject()
                        size = 20 if path == changed and index == 4 else 10
                        stream.set_data(f'0 0 0 rg 10 10 {size} 10 re f'.encode('ascii'))
                        page[NameObject('/Contents')] = writer._add_object(stream)
                    writer.write(path)
            reference = verify_pdfjs(source, source, 5, workers=1)
            self.assertEqual(verify_pdfjs(source, source, 5, workers=1, _batched_gc=True), reference)
            with self.assertRaisesRegex(AppearanceMismatch, 'page 5'):
                verify_pdfjs(source, changed, 5, workers=1, _batched_gc=True)

    def test_pdfjs_page_cache_preserves_shared_resources_and_rejects_widget_change(self):
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen.canvas import Canvas
        from verification_worker import AppearanceMismatch

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source, changed = (Path(folder)/name for name in ('original.pdf', 'changed.pdf'))
            image = ImageReader(Image.new('RGB', (16, 16), (50, 100, 150)))
            for path in (source, changed):
                canvas = Canvas(str(path), pagesize=(240, 160))
                for page in range(1, 7):
                    canvas.setFont('Helvetica', 12)
                    canvas.drawString(20, 130, f'Shared font on page {page}')
                    canvas.drawImage(image, 20, 65, 40, 40)
                    canvas.textAnnotation('Visible note', Rect=(150, 65, 175, 90), F=4)
                    value = 'changed' if path == changed and page == 5 else 'original'
                    canvas.acroForm.textfield(name=f'field-{page}', value=value, x=20, y=20, width=100, height=20)
                    canvas.showPage()
                canvas.save()

            reference = verify_pdfjs(source, source, 6, workers=1, _batched_gc=True)
            self.assertTrue(all(row['exact'] for row in reference))
            self.assertEqual(verify_pdfjs(source, source, 6, workers=1, _batched_gc=True, _page_cache=True), reference)
            mismatch = verify_pdfjs(source, changed, 6, workers=1, collect_mismatches=True)
            self.assertEqual([row['page'] for row in mismatch if not row['ok']], [5])
            self.assertEqual(verify_pdfjs(source, changed, 6, workers=1, collect_mismatches=True, _page_cache=True), mismatch)
            with self.assertRaisesRegex(AppearanceMismatch, 'page 5'):
                verify_pdfjs(source, changed, 6, workers=1, _page_cache=True)

            preload = source.with_suffix('.mjs')
            preload.write_text('const usage = process.memoryUsage;\n'
                               'process.memoryUsage = Object.assign(() => ({...usage(), rss: Number.MAX_SAFE_INTEGER}), usage);\n',
                               encoding='utf-8')
            log = io.StringIO()
            with patch.dict('os.environ', {'NODE_OPTIONS':f'--import={preload.as_uri()}'}), \
                 contextlib.redirect_stdout(log):
                self.assertEqual(verify_pdfjs(source, source, 6, workers=1, _page_cache=True), reference)
            self.assertEqual(log.getvalue().count('page cache disabled after memory pressure'), 1)
            self.assertIn('memory pressure on page 1.', log.getvalue())

    def test_direct_pdfjs_cache_option_is_bound_to_acceptance_context(self):
        from quick_lossless import PDFJS_PAGE_CACHE_POLICY, acceptance_context, verify_pdfjs_chunked

        identity = qpdf_identity()
        with patch.dict('os.environ', {'PDF_PDFJS_PAGE_CACHE':'0'}):
            default = acceptance_context(identity, 'adaptive')
        with patch.dict('os.environ', {'PDF_PDFJS_PAGE_CACHE':'1'}):
            opt_in = acceptance_context(identity, 'adaptive')
            self.assertNotIn('pdfjs_verifier_cache', acceptance_context(identity, 'qpdf'))
        self.assertNotIn('pdfjs_verifier_cache', default)
        self.assertEqual(opt_in, default | {'pdfjs_verifier_cache':PDFJS_PAGE_CACHE_POLICY})
        with patch('viewing_copy.verify_pdfjs', return_value=[]) as verify:
            verify_pdfjs_chunked('source.pdf', 'candidate.pdf', 5, threshold=4, chunk_size=3, _page_cache=True)
        self.assertEqual([call.args[2] for call in verify.call_args_list], [[1, 2, 3], [4, 5]])
        self.assertTrue(all(call.kwargs.get('_page_cache') for call in verify.call_args_list))

    def test_pdfjs_cached_worker_timeout_terminates_without_isolated_retry(self):
        import subprocess

        child = Mock()
        child.communicate.side_effect = subprocess.TimeoutExpired('node', 300)
        child.poll.return_value = 1
        with patch('viewing_copy.subprocess.Popen', return_value=child) as worker, \
             patch('viewing_copy.verify_pdfjs_page') as isolated:
            with self.assertRaisesRegex(ValueError, 'worker timed out'):
                verify_pdfjs('source.pdf', 'candidate.pdf', 1, workers=1, node='node', _page_cache=True)
        self.assertIn('page-cache', worker.call_args.args[0])
        child.terminate.assert_called_once()
        isolated.assert_not_called()

    def test_budget_timeout_is_distinct_from_tool_timeout(self):
        timeout=__import__('subprocess').TimeoutExpired(['tool'],1)
        with patch('viewing_copy.subprocess.run',side_effect=timeout):
            budget=RunBudget(seconds=10);budget.started-=9
            with self.assertRaisesRegex(TimeBudgetExceeded,'during timed stage'):
                _run(['tool'],300,budget,'timed stage')
            with self.assertRaisesRegex(ValueError,'timed out after 300'):
                _run(['tool'],300,None,'tool stage')

    def test_node_identity_changes_when_executable_bytes_change(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            node=Path(folder)/'node.exe';node.write_bytes(b'first')
            completed=__import__('subprocess').CompletedProcess([],0,'v22.13.0\n','')
            with patch('viewing_copy.subprocess.run',return_value=completed):
                first=node_identity(str(node))
                node.write_bytes(b'second')
                second=node_identity(str(node))
            self.assertEqual(first['version'],second['version'])
            self.assertNotEqual(first['sha256'],second['sha256'])

    def test_interrupted_candidate_metadata_uses_completed_payload(self):
        from tools.evidence_cache import EvidenceCache
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root=Path(folder);cache=EvidenceCache(root/'cache')
            context={'operation':'candidate','source_sha256':'a'*64,'candidate_sha256':'b'*64,
                     'page':None,'crop':None,'renderer':'repository','renderer_version':'1',
                     'geometry':None,'resolution':{},'background':None,'thresholds':None,'metric_version':'1'}
            old,new=root/'old.pdf',root/'new.pdf';old.write_bytes(b'completed');new.write_bytes(b'regenerated')
            cache.store_file(context,old)
            digest=_store_candidate(cache,context,new)
            self.assertEqual(new.read_bytes(),b'completed')
            self.assertEqual(digest,__import__('hashlib').sha256(b'completed').hexdigest())

    def test_qpdf_candidate_uses_pinned_lossless_profile(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source,destination=Path(folder)/'source.pdf',Path(folder)/'output.pdf'
            source.write_bytes(b'pdf')
            def run(command,**kwargs):
                if '--version' in command:
                    return __import__('subprocess').CompletedProcess(command,0,'qpdf version 12.4.2\n','')
                destination.write_bytes(source.read_bytes())
                return __import__('subprocess').CompletedProcess(command,0,'','')
            with patch.dict('os.environ',{'PDF_QPDF':'qpdf-test'}),\
                 patch('viewing_copy.shutil.which',return_value='qpdf-test'),\
                 patch('viewing_copy.subprocess.run',side_effect=run) as process:
                self.assertEqual(build_qpdf_candidate(source,destination),'qpdf version 12.4.2')
            command=process.call_args_list[1].args[0]
            self.assertTrue(all(call.kwargs['creationflags'] == getattr(__import__('subprocess'),'CREATE_NO_WINDOW',0)
                                for call in process.call_args_list))
            self.assertIn('--recompress-flate',command)
            self.assertIn('--object-streams=generate',command)
            self.assertNotIn('--linearize',command)

    def test_bundled_qpdf_is_the_windows_default(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root=Path(folder);binary=root/'vendor'/'qpdf'/'bin'/'qpdf.exe'
            binary.parent.mkdir(parents=True);binary.write_bytes(b'qpdf')
            completed=__import__('subprocess').CompletedProcess([],0,'qpdf version 12.4.2\n','')
            with patch.dict('os.environ',{},clear=True),patch('viewing_copy.sys.platform','win32'),\
                 patch('viewing_copy.__file__',str(root/'viewing_copy.py')),\
                 patch('viewing_copy.subprocess.run',return_value=completed):
                self.assertEqual(qpdf_identity()[0],str(binary))

    def test_pdfjs_children_do_not_open_command_windows(self):
        completed=__import__('subprocess').CompletedProcess([],0,'{"exact": true}\n','')
        with patch('viewing_copy.runtime_node',return_value='node'),\
             patch('viewing_copy.subprocess.run',return_value=completed) as process:
            benchmark_worker('source.pdf',1,'render')
            verify_pdfjs_page('source.pdf','candidate.pdf',1)
        self.assertTrue(all(call.kwargs['creationflags'] == getattr(__import__('subprocess'),'CREATE_NO_WINDOW',0)
                            for call in process.call_args_list))

    def test_nonpainted_link_retained_between_converted_strokes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf';w,page,ann=annotation_fixture()
            link=DictionaryObject({NameObject('/Subtype'):NameObject('/Link'),NameObject('/Rect'):ann['/Rect'],NameObject('/Border'):ArrayObject([NumberObject(0)]*3),NameObject('/A'):DictionaryObject({NameObject('/S'):NameObject('/URI'),NameObject('/URI'):TextStringObject('https://example.com')})})
            page['/Annots'].extend([w._add_object(link),w._add_object(DictionaryObject(ann))]);w.write(a)
            manifest=flatten_ink(w);self.assertEqual(manifest['converted'],{0:[0,2]})
            consolidate_ink(w,manifest);w.write(b)
            self.assertEqual(PdfReader(b).pages[0]['/Annots'][0]['/Subtype'],'/Link')
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])

    def test_unfamiliar_static_appearance_and_opacity_keep_form_calls(self):
        from pypdf.generic import FloatObject
        for change in ['wrapper','opacity','open-path']:
            with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
                w,page,ann=annotation_fixture();form=ann['/AP']['/N']
                if change=='wrapper':form.set_data(b'q\n'+form.get_data()+b'Q\n')
                elif change=='opacity':form['/Resources']['/ExtGState']['/GS'][NameObject('/CA')]=FloatObject(.5)
                else:form.set_data(form.get_data()+b'70 70 m\n')
                w.write(a);manifest=flatten_ink(w);consolidate_ink(w,manifest);w.write(b)
                self.assertEqual(len(manifest['consolidated'][0]['ordinary_calls']),1)
                with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])
                from viewing_copy import verify_pdfjs_page
                self.assertTrue(verify_pdfjs_page(a,b,1)['exact'])

    def test_transformed_appearance_stays_a_form_call_with_exact_geometry(self):
        for matrix in [[2,0,0,2,0,0],[0,1,-1,0,60,0]]:
            with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
                a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
                w,page,ann=annotation_fixture();ann['/AP']['/N'][NameObject('/Matrix')]=ArrayObject([NumberObject(n) for n in matrix])
                w.write(a);manifest=flatten_ink(w);consolidate_ink(w,manifest);w.write(b)
                self.assertEqual(len(manifest['consolidated'][0]['ordinary_calls']),1)
                with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])
                from viewing_copy import verify_pdfjs_page
                self.assertTrue(verify_pdfjs_page(a,b,1)['exact'])
    def test_browser_profile_cleanup_retries_transient_file_locks(self):
        from browser_check import profile_directory
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            native=tempfile.TemporaryDirectory.cleanup;attempts=[]
            def delayed(directory):
                attempts.append(directory.name)
                if len(attempts)<3:raise PermissionError('Transient browser cache lock')
                return native(directory)
            with patch.object(tempfile.TemporaryDirectory,'cleanup',delayed),patch('browser_check.time.sleep'):
                with profile_directory(folder) as profile:Path(profile,'cache').write_text('test')
            self.assertEqual(len(attempts),3);self.assertFalse(Path(profile).exists())

    def test_rotated_cropped_page_faint_ink_and_shared_resources(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
            w,page,ann=annotation_fixture();page[NameObject('/Rotate')]=NumberObject(90)
            page[NameObject('/CropBox')]=ArrayObject([NumberObject(n) for n in [5,5,95,95]])
            form=ann['/AP']['/N'];form.set_data(form.get_data().replace(b'0 0 0 RG',b'0.8 G'))
            w.write(a);manifest=flatten_ink(w);consolidate_ink(w,manifest);w.write(b)
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])

    def test_mixed_page_combines_ordinary_forms_and_static_ink(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
            w,page,ann=annotation_fixture()
            stream=DecodedStreamObject();stream.set_data(b'q /Layer Do Q\n')
            page[NameObject('/Contents')]=w._add_object(stream);w.write(a)
            with contextlib.redirect_stdout(io.StringIO()):manifest=build_candidate(a,b,'combined')
            self.assertEqual(manifest['count'],1)
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])

    def test_viewing_protection_and_report_collisions(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
            w=PdfWriter();p=w.add_blank_page(width=60,height=60);w.encrypt('secret');w.write(a)
            with self.assertRaisesRegex(ValueError,'Encrypted'):optimize_viewing(a,b)
            w=PdfWriter();p=w.add_blank_page(width=60,height=60)
            signature=DictionaryObject({NameObject('/Subtype'):NameObject('/Widget'),NameObject('/FT'):NameObject('/Sig')})
            p[NameObject('/Annots')]=ArrayObject([w._add_object(signature)]);w.write(a)
            with self.assertRaisesRegex(ValueError,'[Ss]ignature'):optimize_viewing(a,b)
            b.with_suffix('.json').write_text('keep')
            with self.assertRaises(FileExistsError):optimize_viewing(a,b)
            self.assertEqual(b.with_suffix('.json').read_text(),'keep')

    def test_missing_dependencies_leave_no_outputs(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
            w=PdfWriter();w.add_blank_page(width=60,height=60);w.write(a);original=a.read_bytes()
            with patch('viewing_copy.benchmark_worker',side_effect=ValueError('missing canvas')):
                with self.assertRaisesRegex(ValueError,'missing canvas'):optimize_viewing(a,b)
            self.assertEqual(list(Path(folder).iterdir()),[a]);self.assertEqual(a.read_bytes(),original)

    def test_completed_production_stages_resume_only_from_exact_checkpoint(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            source=Path(folder)/'source.pdf';first=Path(folder)/'first.pdf';second=Path(folder)/'second.pdf'
            checkpoint=Path(folder)/'run.checkpoint';w=PdfWriter();w.add_blank_page(width=60,height=60);w.write(source)
            calls={'build':0,'verify':0,'timing':0,'pdfjs':0,'browser':0}
            def build(src,dst,kind):
                calls['build']+=1;shutil.copyfile(src,dst)
                return {'converted':{},'evidence':[],'count':0,'kind':kind}
            def verify(*args,**kwargs):
                calls['verify']+=1
                return {'exact':True,'pages':[],'normalized_missing_OC':False,'full':True,'checks':{}}
            def timing(paths,pages,**kwargs):
                calls['timing']+=1;rows=[]
                for path in paths:
                    for mode in ('render','prepare'):
                        rows.append({'file':str(Path(path).absolute()),'page':1,'mode':mode,'run':1,
                                     'load':{'wall':.01},'prepare':{'wall':.01},
                                     'cold':{'wall':.01,'cpu':.01},'cached':{'wall':.01},
                                     'ready':{'wall':.01,'cpu':.01},'rss':1,'operators':0,
                                     'annotations':{'count':0}})
                return rows
            def choose(source,candidates,results):
                if not candidates:return None
                candidate=candidates[0];candidate.update(cpu_reduction=.2,regression=False,median={})
                return candidate
            def pdfjs(*args,**kwargs):calls['pdfjs']+=1;return []
            def browser(*args,**kwargs):calls['browser']+=1;return {}
            preflight={'version':'6.4.299','modules':[{'sha256':'1'*64}]}
            changed={'version':'6.4.299','modules':[{'sha256':'2'*64}]}
            with patch('viewing_copy.benchmark_worker',side_effect=[preflight,preflight,changed,changed]),\
                 patch('viewing_copy.node_identity',return_value={'path':'node','version':'fixture','sha256':'f'*64}),\
                 patch('viewing_copy.build_candidate',side_effect=build),\
                 patch('viewing_copy.verify_candidate',side_effect=verify),\
                 patch('viewing_copy.benchmarks',side_effect=timing),\
                 patch('viewing_copy.choose_candidate',side_effect=choose),\
                 patch('viewing_copy.verify_pdfjs',side_effect=pdfjs),\
                 patch('browser_check.check_browser',side_effect=browser),\
                 patch('browser_check.probe_browser',return_value={'ok':True}) as probe,\
                 patch('viewing_copy.qpdf_identity',side_effect=ValueError('unavailable')),\
                 patch('pymupdf.open',side_effect=ValueError('packing unavailable')):
                with contextlib.redirect_stdout(io.StringIO()):
                    optimize_viewing(source,first,checkpoint=checkpoint)
                    final_stages=[row['stage'].split(' (',1)[0] for row in
                                  json.loads(first.with_suffix('.json').read_text())['stages']
                                  if row['stage'].startswith('final acceptance:')]
                    self.assertEqual(final_stages,['final acceptance: PDF.js pages',
                                                   'final acceptance: print and detail',
                                                   'final acceptance: browser navigation'])
                    optimize_viewing(source,second,checkpoint=checkpoint)
                    with patch('viewing_copy.verify_pdfjs',side_effect=ValueError('heap limit')):
                        failed=Path(folder)/'failed.pdf'
                        optimize_viewing(source,failed,checkpoint=checkpoint)
                    failed_report=json.loads(failed.with_suffix('.json').read_text())
                    self.assertEqual(failed_report['status'],'no improvement')
                    self.assertEqual(failed_report['classification'],'no publishable candidate: final acceptance failed')
                    self.assertFalse(failed.exists())
                    probe.side_effect=ValueError('source bookmark cannot settle')
                    blocked=Path(folder)/'blocked.pdf'
                    optimize_viewing(source,blocked,checkpoint=checkpoint)
                    blocked_report=json.loads(blocked.with_suffix('.json').read_text())
                    self.assertEqual(blocked_report['status'],'no improvement')
                    self.assertIn('source-browser incompatibility',blocked_report['classification'])
                    self.assertFalse(blocked.exists())
                    self.assertEqual(blocked_report['source_browser_viability']['ok'],False)
                    self.assertFalse(any(row['stage']=='balanced performance timing' for row in blocked_report['stages']))
            self.assertEqual(probe.call_count,4)
            self.assertEqual(calls,{'build':3,'verify':3,'timing':2,'pdfjs':2,'browser':2})
            report=json.loads(second.with_suffix('.json').read_text())
            self.assertTrue(report['checkpoint']['resumed'])
            self.assertGreater(report['checkpoint']['stats']['hits'],0)

    def test_interrupted_report_write_cleans_only_its_new_files(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=Path(folder)/'a.pdf',Path(folder)/'b.pdf'
            w=PdfWriter();w.add_blank_page(width=60,height=60);w.write(a);original=a.read_bytes()
            native_open=Path.open
            def interrupted(path,*args,**kwargs):
                if path==b.with_suffix('.md'):raise KeyboardInterrupt()
                return native_open(path,*args,**kwargs)
            with patch('viewing_copy.benchmark_worker',return_value={}),patch('viewing_copy.build_candidate',side_effect=ValueError('unsupported')),patch('viewing_copy.qpdf_identity',side_effect=ValueError('unavailable')),patch('pymupdf.open',side_effect=ValueError('packing unsupported')),patch.object(Path,'open',interrupted):
                with contextlib.redirect_stdout(io.StringIO()),self.assertRaises(KeyboardInterrupt):optimize_viewing(a,b)
            self.assertEqual(sorted(path.name for path in Path(folder).iterdir()),['a.pdf','b.checkpoint'])
            self.assertEqual(a.read_bytes(),original)

    def test_unknown_broken_layer_blocks_transform(self):
        from pypdf.generic import IndirectObject
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a=Path(folder)/'a.pdf';w,page,ann=annotation_fixture()
            ann[NameObject('/OC')]=IndirectObject(999999,0,w);w.write(a)
            with self.assertRaisesRegex(ValueError,'Unrecognized broken layer'):reader_for(a)

    def test_geometry_accepts_inlined_run_after_transformed_call(self):
        from geometry import page_signature
        from handwriting import inline_handwriting
        from test_inline_handwriting import TRANSFORMED,IDENTITY
        w,parents,leaf=fixture();parents[0].set_data(TRANSFORMED+IDENTITY)
        a=io.BytesIO();w.write(a);a.seek(0);before=PdfReader(a)
        with contextlib.redirect_stdout(io.StringIO()):inline_handwriting(w)
        b=io.BytesIO();w.write(b);b.seek(0)
        self.assertEqual(page_signature(before,0),page_signature(PdfReader(b),0))
    def test_appearance_failure_restores_original_page(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b=[Path(folder)/n for n in ['a.pdf','b.pdf']]
            w,page,ann=annotation_fixture()
            second=w.add_blank_page(width=60,height=60)
            second[NameObject('/Annots')]=ArrayObject([w._add_object(DictionaryObject(ann))])
            w.write(a)
            with patch('viewing_copy.page_delta',side_effect=[ValueError('off-edge pixels'),{'exact':True}]):
                manifest=build_candidate(a,b,'annotations')
            self.assertEqual(manifest['converted'],{2:[0]})
            self.assertEqual(PdfReader(b).pages[0]['/Annots'][0]['/Subtype'],'/Stamp')
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])

    def test_density_uses_nested_forms_and_repeated_calls(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a=Path(folder)/'density.pdf';w,parents,leaf=fixture()
            for _ in range(7):w.add_blank_page(width=60,height=60)
            page=w.pages[3];page[NameObject('/Resources')]=w.pages[0]['/Resources']
            content=DecodedStreamObject();content.set_data(b'q /Layer Do Q\n'*100)
            page[NameObject('/Contents')]=w._add_object(content);w.write(a)
            self.assertIn(4,benchmark_pages(a))

    def test_flatten_consolidate_exact_appearance_and_original_body(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            a,b,c=[Path(folder)/n for n in ['a.pdf','b.pdf','c.pdf']]
            w,page,ann=annotation_fixture();w.write(a)
            x=PdfWriter(clone_from=PdfReader(a));manifest=flatten_ink(x);x.write(b)
            manifest=json.loads(json.dumps(manifest))
            self.assertEqual(manifest['count'],1)
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,b,manifest)['exact'])
            consolidate_ink(x,manifest);x.write(c)
            verify_consolidated(PdfReader(c),manifest)
            with contextlib.redirect_stdout(io.StringIO()):self.assertTrue(verify_candidate(a,c,manifest)['exact'])

    def test_order_barrier_keeps_links_comments_and_later_ink(self):
        w,page,ann=annotation_fixture()
        comment=DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Text'),NameObject('/Rect'):ann['/Rect'],NameObject('/Contents'):TextStringObject('Keep comment')})
        page['/Annots'].extend([w._add_object(comment),w._add_object(DictionaryObject(ann))])
        result=flatten_ink(w)
        self.assertEqual(result['count'],1)
        self.assertEqual(len(page['/Annots']),2)
        self.assertEqual(page['/Annots'][0].get_object()['/Contents'],'Keep comment')

    def test_flags_state_opacity_and_actions_are_skipped(self):
        for change in ['flags','action','struct-zero','alpha','states','matrix','group','page-group','layer-expression','resource-layer-expression','referenced']:
            w,page,ann=annotation_fixture()
            if change=='flags':ann[NameObject('/F')]=NumberObject(20)
            if change=='action':ann[NameObject('/A')]=DictionaryObject({NameObject('/S'):NameObject('/URI'),NameObject('/URI'):TextStringObject('https://example.com')})
            if change=='struct-zero':ann[NameObject('/StructParent')]=NumberObject(0)
            if change=='alpha':ann[NameObject('/CA')]=NumberObject(0)
            if change=='states':ann['/AP'][NameObject('/R')]=ann['/AP'].raw_get('/N')
            if change=='matrix':ann['/AP']['/N'][NameObject('/Matrix')]=ArrayObject([NumberObject(x) for x in [0,0,0,0,0,0]])
            if change=='group':ann['/AP']['/N'][NameObject('/Group')]=DictionaryObject({NameObject('/S'):NameObject('/Transparency')})
            if change=='page-group':page[NameObject('/Group')]=DictionaryObject({NameObject('/S'):NameObject('/Transparency')})
            if change=='layer-expression':ann[NameObject('/OC')]=DictionaryObject({NameObject('/Type'):NameObject('/OCMD')})
            if change=='resource-layer-expression':ann['/AP']['/N']['/Resources'][NameObject('/Properties')]=DictionaryObject({NameObject('/L'):DictionaryObject({NameObject('/Type'):NameObject('/OCMD')})})
            if change=='referenced':w.root_object[NameObject('/PrivateInkReference')]=ann.indirect_reference
            self.assertEqual(flatten_ink(w)['count'],0,change)

    def test_shared_appearance_not_edited_and_layer_retained(self):
        w,page,ann=annotation_fixture()
        layer=w._add_object(DictionaryObject({NameObject('/Type'):NameObject('/OCG'),NameObject('/Name'):TextStringObject('Layer 1')}))
        ann[NameObject('/OC')]=layer
        appearance=ann['/AP']['/N'];before=appearance.get_data()
        result=flatten_ink(w)
        self.assertEqual(appearance.get_data(),before)
        self.assertNotIn('/OC',appearance)
        target=page['/Resources']['/XObject'][result['evidence'][0]['target']]
        self.assertEqual(target.raw_get('/OC'),layer)
        consolidate_ink(w,result)
        container=page['/Resources']['/XObject']['/ViewingInkLayer']
        self.assertIn(b'/OC /InkLayer0 BDC',container.get_data())

    def test_url_file_action_and_link_hit_area_changes_detected(self):
        def read(w):
            stream=io.BytesIO();w.write(stream);stream.seek(0);return PdfReader(stream)
        for kind in ['URI','GoToR']:
            w=PdfWriter();w.add_blank_page(width=100,height=100)
            node=w.add_outline_item('Go',0).get_object()
            node[NameObject('/A')]=DictionaryObject({NameObject('/S'):NameObject('/'+kind),NameObject('/URI' if kind=='URI' else '/F'):TextStringObject('original')})
            a=read(w);node['/A'][NameObject('/URI' if kind=='URI' else '/F')]=TextStringObject('changed');b=read(w)
            self.assertNotEqual(navigation_fingerprint(a),navigation_fingerprint(b))
        w=PdfWriter();p=w.add_blank_page(width=100,height=100)
        link=DictionaryObject({NameObject('/Subtype'):NameObject('/Link'),NameObject('/Rect'):ArrayObject([NumberObject(n) for n in [0,0,10,10]])})
        p[NameObject('/Annots')]=ArrayObject([w._add_object(link)])
        a=read(w);link['/Rect'][2]=NumberObject(20);b=read(w)
        self.assertNotEqual(navigation_fingerprint(a),navigation_fingerprint(b))

    def test_navigation_metadata_and_attachment_mutations_rejected(self):
        def read(w):
            stream=io.BytesIO();w.write(stream);stream.seek(0);return PdfReader(stream)
        for change in ['attachment','page-label','opening-action','private','bookmark-target','bookmark-style','named-target']:
            w=PdfWriter();w.add_blank_page(width=100,height=100);w.add_blank_page(width=100,height=100)
            bookmark=w.add_outline_item('Contents',0).get_object()
            w.add_attachment('contents.txt',b'original')
            w.add_named_destination('target',0)
            a=read(w)
            if change=='attachment':w.add_attachment('extra.txt',b'data')
            elif change=='page-label':w.set_page_label(0,1,prefix='Lecture ')
            elif change=='opening-action':w.root_object[NameObject('/OpenAction')]=ArrayObject([w.pages[1].indirect_reference,NameObject('/Fit')])
            elif change=='private':w.root_object[NameObject('/BooxPrivate')]=TextStringObject('lost navigation data')
            elif change=='bookmark-target':bookmark['/A']['/D'][0]=w.pages[1].indirect_reference
            elif change=='bookmark-style':bookmark[NameObject('/F')]=NumberObject(2)
            else:w.root_object['/Names']['/Dests']['/Names'][1]['/D'][0]=w.pages[1].indirect_reference
            self.assertNotEqual(navigation_fingerprint(a),navigation_fingerprint(read(w)),change)

    def test_edge_guard_rejects_missing_ink_and_off_edge_changes(self):
        a=Image.new('RGB',(100,100),'white');b=a.copy();b.putpixel((50,50),(200,200,200))
        with self.assertRaisesRegex(ValueError,'edge band'):visual_delta(a,b,True)
        a.putpixel((50,50),(0,0,0));b=Image.new('RGB',(100,100),'white')
        with self.assertRaisesRegex(ValueError,'guard'):visual_delta(a,b,True)

    def test_selects_speed_before_size_but_rejects_regressions(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            base,fast,small=[Path(folder)/n for n in ['base.pdf','fast.pdf','small.pdf']]
            base.write_bytes(b'0'*100);fast.write_bytes(b'0'*120);small.write_bytes(b'0'*80)
            records=[]
            for path,cpu in [(base,1),(fast,.7),(small,.95)]:
                for _run in range(3):records.append({'file':str(path.absolute()),'page':1,'mode':'render','ready':{'wall':cpu,'cpu':cpu},'cold':{'wall':cpu,'cpu':cpu},'cached':{'wall':.1}})
            candidates=[{'path':str(fast),'exact':False},{'path':str(small),'exact':True}]
            self.assertEqual(choose_candidate(base,candidates,records)['path'],str(fast))
            for r in records:
                if r['file']==str(fast.absolute()):r['cached']['wall']=1
            self.assertEqual(choose_candidate(base,candidates,records)['path'],str(small))

    def test_zero_cpu_timer_resolution_does_not_claim_speed_or_crash(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
            base,small=[Path(folder)/name for name in ['base.pdf','small.pdf']]
            base.write_bytes(b'0'*100);small.write_bytes(b'0'*80)
            records=[{'file':str(path.absolute()),'page':1,'mode':'render',
                      'cold':{'wall':.01,'cpu':0},'cached':{'wall':.001}} for path in [base,small]]
            candidate={'path':str(small),'exact':True}
            chosen=choose_candidate(base,[candidate],records)
            self.assertIs(chosen,candidate)
            self.assertEqual(chosen['cpu_reduction'],0)
            self.assertTrue(chosen['cpu_resolution_limited'])
            records[1]['cold']['cpu']=.015625
            self.assertIsNone(choose_candidate(base,[candidate],records))


if __name__=='__main__':unittest.main()
