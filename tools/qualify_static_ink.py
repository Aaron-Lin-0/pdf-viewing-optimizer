"""Sequential PDF-only baseline/static-ink qualification; private evidence only."""
import argparse
import json
import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lossless_verify import UnsupportedPDF, validate_quick_input
from pdf_runtime import RunBudget, check_qpdf, filehash, qpdf_identity
from quick_lossless import acceptance_context, direct_candidate, verify_direct
from tools.normalize_boox import normalize, normalization_source_reader
from verification_worker import AppearanceMismatch
from viewing_copy import NoVerifiedStaticInk


def qualify(source, output, expected_sha256, *, selective_pages=False):
    source, output = Path(source).absolute(), Path(output).absolute()
    if filehash(source) != expected_sha256:
        raise ValueError('Source does not match the explicitly selected hash.')
    output.mkdir(parents=True, exist_ok=False)
    report = {'schema': 'pdf-static-qualification-1', 'status': 'running', 'source': str(source), 'source_sha256': expected_sha256,
              'owner_pid': os.getpid(), 'owner_parent_pid': os.getppid(),
              'source_bytes': source.stat().st_size, 'recipes': [],
              'holdout': 'deferred by user; no general release qualification'}
    def save():
        temporary = output/'report.tmp'
        created = False
        try:
            with temporary.open('x', encoding='utf-8') as stream:
                created = True
                json.dump(report, stream, indent=2)
            temporary.replace(output/'report.json')
        finally:
            if created: temporary.unlink(missing_ok=True)
    save()
    budget = RunBudget()
    def fresh():
        if filehash(source) != expected_sha256:
            raise ValueError('Original changed during qualification.')
    def stage(name, operation):
        print(name, flush=True)
        report['stage'] = name; save()
        return operation()
    try:
        identity = qpdf_identity()
        context = acceptance_context(identity, 'adaptive', budget)
        if context['qpdf_version'] != 'qpdf version 12.4.2' or context['pypdf_version'] != '6.10.0':
            raise UnsupportedPDF('Qualification requires the pinned production qpdf and pypdf versions.')
        report['acceptance_context'] = context
        report['qualification_code_sha256'] = {name: filehash(ROOT/name) for name in
                                              ('tools/qualify_static_ink.py', 'tools/normalize_boox.py')}
        input_pdf = source; source_reader = None
        try:
            stage('source preflight', lambda: validate_quick_input(source))
        except UnsupportedPDF:
            input_pdf = output/'normalized.pdf'
            report['normalization'] = stage('verified current-revision snapshot', lambda: normalize(source, input_pdf))
            source_reader = normalization_source_reader
        baseline_bytes = None
        for name, static in (('direct', False), ('static', True)):
            fresh()
            working = output/name; working.mkdir()
            selected_context = dict(context)
            if static:selected_context.update(recipe='static-ink-research-2',policy='direct-static-ink-research-2')
            selective = static and selective_pages
            if selective:
                selected_context.update(recipe='selective-static-ink-research-1',policy='direct-selective-static-ink-research-1')
            evidence = {'acceptance_context': selected_context,
                        'status': 'running', 'static_ink': static, 'selective_pages': selective}
            report['recipes'].append(evidence); save()
            options = {'static_page_fallback':True} if selective else {}
            try:
                candidate, manifest = direct_candidate(input_pdf, working, identity, budget,
                                                         stage, evidence, static_ink=static, **options)
                candidate_hash = filehash(candidate)
                evidence.update(candidate=str(candidate), candidate_sha256=candidate_hash,
                                candidate_bytes=candidate.stat().st_size)
                stage(name + ' qpdf validation', lambda: check_qpdf(candidate, identity))
                evidence['verification'] = stage(name + ' verification against original',
                    lambda: verify_direct(source, candidate, manifest, budget, working, stage, evidence,
                                          _source_reader=source_reader))
            except (NoVerifiedStaticInk,AppearanceMismatch) as error:
                if not selective:raise
                fresh()
                evidence.update(status='no improvement',reason=str(error))
                if isinstance(error,NoVerifiedStaticInk) and error.screen is not None:
                    evidence['static_page_screen'] = error.screen
                report.update(status='no additional benefit',storage_gate_passed=False)
                return report
            fresh()
            if filehash(candidate) != candidate_hash:
                raise ValueError('Candidate changed during verification.')
            evidence['status'] = 'verified'; save()
            if baseline_bytes is None:
                baseline_bytes = candidate.stat().st_size
                report['retained_verified_candidate'] = {'path': str(candidate), 'sha256': candidate_hash,
                                                          'bytes': candidate.stat().st_size, 'recipe': name}
            else:
                report['additional_storage_reduction'] = 1 - candidate.stat().st_size / baseline_bytes
                report['storage_gate_passed'] = candidate.stat().st_size * 10 <= baseline_bytes * 9
                if report['storage_gate_passed']:
                    report['retained_verified_candidate'] = {'path': str(candidate), 'sha256': candidate_hash,
                                                              'bytes': candidate.stat().st_size, 'recipe': name}
        report['status'] = 'qualified-research' if report['storage_gate_passed'] else 'no additional benefit'
    except KeyboardInterrupt:
        report['status'] = 'interrupted'; save()
        raise
    except Exception as exc:
        report.update(status='failed', error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        save()
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--expected-sha256', required=True)
    parser.add_argument('--selective-pages', action='store_true',
                        help='Screen each converted page and restore appearance mismatches before final verification.')
    args = parser.parse_args()
    qualify(args.source, args.output, args.expected_sha256, selective_pages=args.selective_pages)
