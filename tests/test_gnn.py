import importlib.util
import json
import unittest
import numpy as np
from tabclinic.gnn import train, predict
from tabclinic.forest import evaluate


@unittest.skipUnless(importlib.util.find_spec('torch'), 'Optional PyTorch dependency is not installed')
class GNNTests(unittest.TestCase):
    def test_train_json_checkpoint_and_infer_on_incoming_graph(self):
        columns = ['id', 'value']
        rows = [['1', 'okay'], ['2', 'BAD_A'], ['3', 'okay']]
        labels = [(r, c, rows[r][j] == 'BAD_A') for r in range(3) for j, c in enumerate(columns)]
        checkpoint = train(columns, rows, labels, seed=42)
        restored = json.loads(json.dumps(checkpoint))
        before = predict(checkpoint, columns, rows)
        after = predict(restored, columns, rows)
        np.testing.assert_allclose(before, after)
        self.assertTrue(np.isfinite(before).all())
        self.assertEqual(before.shape, (6,))
        incoming = [['4', 'BAD_A'], ['5', 'okay']]
        scores = predict(restored, columns, incoming)
        self.assertEqual(scores.shape, (4,))
        self.assertTrue(np.isfinite(scores).all())
        nodes = [{'node_id': 'g', 'kind': 'gnn', 'name': 'Relational check', 'true_child': 'bad', 'false_child': 'good'},
                 {'node_id': 'bad', 'kind': 'leaf', 'leaf_value': True},
                 {'node_id': 'good', 'kind': 'leaf', 'leaf_value': False}]
        tree = {'id': 'test-tree', 'name': 'Relational checks', 'nodes': nodes, 'models': {'g': restored}}
        result = evaluate(columns, incoming, [tree])
        for i, cell in enumerate(result['cells']):
            vote = cell['votes'][0]
            self.assertAlmostEqual(vote['evidence'][0]['score'], float(scores[i]))
            self.assertEqual(vote['prediction'], int(scores[i] > .5))


if __name__ == '__main__':
    unittest.main()
