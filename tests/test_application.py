import copy
import csv
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from fixtures import ModelFixture, rule_payload
from tabclinic.consensus import aggregate
from tabclinic.forest import validate_tree, evaluate
from tabclinic.llm import generate, validate_config
from tabclinic.rules import compile_rule
from tabclinic.workspace import Workspace, parse_csv


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Workspace(self.temp.name)
        self.key = 'unit-test-' + 'credential'

    def config(self, endpoint, model='checker-a', **extra):
        return {'provider': 'custom', 'baseUrl': endpoint, 'model': model, 'apiKey': self.key,
                'samplePercent': 100, 'treeCount': 2, **extra}

    def upload(self, text, **extra):
        return self.workspace.import_csv({'dirtyContent': text, 'name': 'Records', 'batchName': 'Source', **extra})

    def wait(self, batch):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            result = self.workspace.state(batch['dataset'])
            source = next(p for p in result['patches'] if p['id'] == batch['patch'])
            if source['status'] in {'complete', 'failed'} and not self.workspace.job_active:
                return source
            time.sleep(.05)
        self.fail('Assessment did not finish')

    def test_real_requests_incremental_union_and_fixed_initial_results(self):
        with ModelFixture() as fixture:
            self.workspace.configure(self.config(fixture.url))
            first = self.upload('id,value\n1,BAD_A\n2,okay\n', cleanContent='id,value\n1,good\n2,okay\n')
            self.workspace.analyze(first)
            self.assertEqual(self.wait(first)['status'], 'complete')
            initial = self.workspace.merge(first)
            self.assertEqual(initial['summary']['metrics']['tp'], 1)
            first_record = copy.deepcopy(self.workspace.run(self.workspace.load(first['dataset']), initial['patches'][0]))
            self.workspace.configure(self.config(fixture.url, 'checker-b'))
            incoming = self.upload('id,value\n3,BAD_A\n4,BAD_B\n5,okay\n',
                dataset=first['dataset'], cleanContent='id,value\n3,good\n4,good\n5,okay\n')
            self.workspace.analyze(incoming)
            source = self.wait(incoming)
            self.assertEqual(source['status'], 'complete', source.get('error'))
            self.assertEqual(source['summary']['flagged'], 2)
            self.assertEqual((source['incremental']['oldOnly'], source['incremental']['newOnly']), (1, 1))
            self.assertEqual(source['incremental']['scores']['old_only']['errors'], 1)
            self.assertEqual(source['incremental']['scores']['new_only']['errors'], 1)
            final = self.workspace.merge(incoming)
            self.assertEqual(final['summary']['rows'], 5)
            self.assertEqual(final['summary']['flagged'], 3)
            self.assertEqual(final['summary']['metrics']['f1'], 1)
            data = self.workspace.load(first['dataset'])
            self.assertEqual(self.workspace.run(data, data['patches'][0]), first_record)
            detail = self.workspace.cell(incoming['dataset'], incoming['patch'], 0, 'value')
            self.assertIsNone(detail['cell']['confidence'])
            self.assertEqual(len(detail['cell']['votes']), 4)
            self.assertEqual(detail['cell']['votes'][0]['path'], ['root', 'error'])
            self.assertEqual(len(fixture.requests), 4)  # existing trees do not call the model again
            for request in fixture.requests:
                self.assertNotIn('cleanContent', json.dumps(request))
                self.assertNotIn(self.key, json.dumps(request))

    def test_credentials_remain_in_memory_and_provider_errors_are_redacted(self):
        with ModelFixture() as fixture:
            result = self.workspace.configure(self.config(fixture.url))
            self.assertNotIn(self.key, json.dumps(result))
            self.assertTrue(result['settings']['configured'])
            batch = self.upload('value\nBAD_A\n')
            fixture.status = 401
            self.workspace.analyze(batch)
            source = self.wait(batch)
            self.assertEqual(source['status'], 'failed')
            self.assertIn('HTTP 401', source['error'])
            self.assertNotIn(self.key, source['error'])
            for file in Path(self.temp.name).rglob('*'):
                if file.is_file():
                    self.assertNotIn(self.key.encode(), file.read_bytes())
            self.assertFalse(Workspace(self.temp.name).capabilities()['settings']['configured'])
            self.assertFalse(self.workspace.configure({'forget': True})['settings']['configured'])

    def test_reference_is_not_part_of_model_input_and_unknown_truth_stays_unknown(self):
        with ModelFixture() as fixture:
            self.workspace.configure(self.config(fixture.url))
            batch = self.upload('value\nBAD_A\n', cleanContent='value\nPRIVATE_REFERENCE_VALUE\n')
            self.workspace.analyze(batch)
            self.assertEqual(self.wait(batch)['status'], 'complete')
            self.assertNotIn('PRIVATE_REFERENCE_VALUE', json.dumps(fixture.requests))
            other = self.upload('value\nBAD_A\n')
            self.workspace.analyze(other)
            self.assertIsNone(self.wait(other)['summary']['metrics'])
            cell = self.workspace.cell(other['dataset'], other['patch'], 0, 'value')['cell']
            self.assertIsNone(cell['truth'])

    def test_a_provider_that_echoes_the_key_cannot_persist_it(self):
        with ModelFixture() as fixture:
            fixture.echo_key = True
            self.workspace.configure(self.config(fixture.url))
            batch = self.upload('value\nBAD_A\n')
            self.workspace.analyze(batch)
            self.assertEqual(self.wait(batch)['status'], 'failed')
            for file in Path(self.temp.name).rglob('*'):
                if file.is_file():
                    self.assertNotIn(self.key.encode(), file.read_bytes())

    def test_review_persists_without_altering_predictions_and_export_is_scoped(self):
        with ModelFixture() as fixture:
            self.workspace.configure(self.config(fixture.url))
            batch = self.upload('value\nBAD_A\n')
            self.workspace.analyze(batch)
            self.wait(batch)
            before = self.workspace.merge(batch)['summary']
            detail = self.workspace.cell(batch['dataset'], batch['patch'], 0, 'value')
            review = {**batch, 'row': 0, 'column': 'value', 'run': detail['run'], 'decision': 'dismissed', 'note': 'Reviewed'}
            self.workspace.review(review)
            restored = Workspace(self.temp.name)
            self.assertEqual(restored.state(batch['dataset'])['summary'], before)
            self.assertEqual(restored.cell(batch['dataset'], batch['patch'], 0, 'value')['review']['decision'], 'dismissed')
            self.assertEqual(list(csv.DictReader(io.StringIO(restored.export(batch['dataset']))))[0]['analyst_decision'], 'dismissed')
            with self.assertRaises(ValueError):
                self.workspace.review({**review, 'run': 'stale'})
            with self.assertRaises(ValueError):
                self.workspace.analyze(batch)

    def test_failed_rule_generation_does_not_produce_clean_results(self):
        with ModelFixture() as fixture:
            fixture.invalid = True
            self.workspace.configure(self.config(fixture.url))
            batch = self.upload('value\nBAD_A\n')
            self.workspace.analyze(batch)
            source = self.wait(batch)
            self.assertEqual(source['status'], 'failed')
            self.assertIsNone(source['summary'])
            with self.assertRaises(ValueError):
                self.workspace.merge(batch)

    def test_upload_alignment_schema_and_cell_limit(self):
        batch = self.upload('id,value\n1,okay\n')
        for content in ['id,id\n1,2\n', 'id,value\n1\n', 'id,value\n']:
            with self.assertRaises(ValueError):
                parse_csv(content)
        with self.assertRaisesRegex(ValueError, 'match'):
            self.upload('id,value\n1,okay\n', cleanContent='id,value\n1,okay\n2,other\n')
        with self.assertRaises(ValueError):
            self.upload('value,id\nokay,1\n', dataset=batch['dataset'])
        self.assertEqual(parse_csv('id,value\n1,"two\nlines"\n')[1], [['1', 'two\nlines']])
        with patch('tabclinic.workspace.LIMIT_CELLS', 1), self.assertRaises(ValueError):
            parse_csv('id,value\n1,okay\n')

    def test_restart_marks_interrupted_job_failed(self):
        batch = self.upload('value\nokay\n')
        data = self.workspace.load(batch['dataset'])
        data['patches'][0]['status'] = 'running'
        self.workspace.save(data)
        self.assertEqual(Workspace(self.temp.name).state(batch['dataset'])['patches'][0]['status'], 'failed')


class CoreTests(unittest.TestCase):
    def test_rules_cannot_import_or_access_files_and_private_attributes(self):
        for code in ['import os\ndef rule_fn(row,col):\n    return True',
                     'def rule_fn(row,col):\n    return row.__class__',
                     'def rule_fn(row,col):\n    return open("secret")',
                     'def rule_fn(row,col):\n    while True: pass']:
            try:
                fn = compile_rule(code)
                with self.assertRaises((NameError, ValueError)):
                    fn({}, 'a')
            except ValueError:
                pass
        self.assertTrue(compile_rule('def rule_fn(row,col):\n    return not row.get(col, "").strip()')({'a': ''}, 'a'))

    def test_tree_structure_and_path_validation(self):
        rows = [{'value': 'BAD_A'}]
        good = rule_payload(rows)
        validate_tree(good, ['value'], [['BAD_A']], 'rules')
        for mutate in [lambda p: p['nodes'][0].update(false_child='error'),
                       lambda p: p['sample_labels'][0].update(path=['root', 'clean'], is_error=False),
                       lambda p: p['nodes'].append({'node_id': 'unused', 'kind': 'leaf', 'leaf_value': False})]:
            bad = copy.deepcopy(good)
            mutate(bad)
            with self.assertRaises(ValueError):
                validate_tree(bad, ['value'], [['BAD_A']], 'rules')

    def test_consensus_single_tree_unanimity_and_nonfinite_rejection(self):
        one = aggregate([[0], [1]])
        self.assertEqual(one['prediction'].tolist(), [0, 1])
        result = aggregate([[0, 0, 0], [1, 1, 1], [1, 0, 1], [0, 1, 0]])
        self.assertEqual(result['prediction'].tolist()[:2], [0, 1])
        self.assertTrue(np.isfinite(result['probability']).all())
        for bad in [[], [[2]], [[np.nan]]]:
            with self.assertRaises(ValueError):
                aggregate(bad)

    def test_endpoint_validation_blocks_embedded_secrets_and_remote_http(self):
        base = {'provider': 'custom', 'apiKey': 'dummy', 'model': 'model'}
        for endpoint in ['http://remote.example', 'https://key@example.com', 'https://example.com?api_key=abc', 'file:///secret']:
            with self.assertRaises(ValueError):
                validate_config({**base, 'baseUrl': endpoint})


if __name__ == '__main__':
    unittest.main()
