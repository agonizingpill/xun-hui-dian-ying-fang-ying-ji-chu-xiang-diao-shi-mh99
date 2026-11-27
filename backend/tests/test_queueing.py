"""计算任务视图的双盲封存测试：用内存假 broker，不依赖真实 Redis。"""
import json
import os
import sys
import unittest

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import core.db as db  # noqa: E402
from core import queueing  # noqa: E402
from core.roles import Role  # noqa: E402
from domain.booth_tables import booths, measurements  # noqa: E402
from domain.review_tables import adjudications, verdicts  # noqa: E402
from domain.states import AdjudicationState  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

db.engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                          poolclass=StaticPool)


class FakeBroker:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set_job(self, token, payload):
        self.store[f'compute:{token}'] = json.dumps(payload)


class QueueSealTest(unittest.TestCase):
    def setUp(self):
        db.metadata.drop_all(db.engine)
        db.metadata.create_all(db.engine)
        self.broker = FakeBroker()
        self._old = queueing.broker
        queueing.broker = self.broker
        with db.transaction() as conn:
            conn.execute(booths.insert().values(
                code='LM-T1', venue='测试场', projector='RIG-X', mount='PL', title_card='GRID-1',
                show_slot='测试场', state='powered', receipt_revision=1, optical_epoch=0))
            conn.execute(measurements.insert().values(
                code='RD-1', booth_code='LM-T1', source_measurement=None, card='GRID-1',
                receipt_revision=1, optical_epoch=0, edge_loss=.5, color_error=.1,
                flicker_index=.1, frame_var=.1, artifact='clean', probability=.7,
                votes={'clean': .7}, model_version='m1', compute_token='tok123',
                measured_by='operator@demo.test'))
            conn.execute(adjudications.insert().values(
                code='ADJ-1-A01', measurement_code='RD-1', round=1,
                state=AdjudicationState.OPEN, opened_by='chief@demo.test'))
        self.broker.set_job('tok123', {'owner': 'operator@demo.test', 'status': 'ready', 'result': {
            'model_version': 'm1', 'artifact': 'clean', 'probability': .7,
            'votes': {'clean': .7}, 'holdout': {'holdout': 60}}})

    def tearDown(self):
        queueing.broker = self._old

    def test_sealed_while_open_then_revealed_after_finalize(self):
        reviewer = {'sub': 'reviewer@demo.test', 'role': Role.REVIEWER}
        operator = {'sub': 'operator@demo.test', 'role': Role.OPERATOR}
        # 双盲进行中：复核员看到封存占位
        hidden = queueing.view(reviewer, 'tok123')
        self.assertTrue(hidden['blinded'])
        self.assertEqual(hidden['result']['artifact'], 'sealed')
        self.assertEqual(hidden['result']['probability'], 'sealed')
        self.assertEqual(hidden['result']['votes'], 'sealed')
        self.assertEqual(hidden['result']['model_version'], 'm1')  # 非判别字段保留
        # 作业员不受影响
        visible = queueing.view(operator, 'tok123')
        self.assertNotIn('blinded', visible)
        self.assertEqual(visible['result']['artifact'], 'clean')
        # 定案后解除封存
        with db.transaction() as conn:
            now = datetime.now(timezone.utc)
            conn.execute(verdicts.insert().values(
                code='ADJ-1-A01-V1', adjudication_code='ADJ-1-A01',
                reviewer='reviewer@demo.test', category='soft_focus', submitted_at=now))
            conn.execute(verdicts.insert().values(
                code='ADJ-1-A01-V2', adjudication_code='ADJ-1-A01',
                reviewer='reviewer2@demo.test', category='soft_focus', submitted_at=now))
            conn.execute(adjudications.update().where(adjudications.c.code == 'ADJ-1-A01').values(
                state=AdjudicationState.FINALIZED, final_category='soft_focus',
                finalized_by='review-consensus', finalized_at=now))
        revealed = queueing.view(reviewer, 'tok123')
        self.assertNotIn('blinded', revealed)
        self.assertEqual(revealed['result']['artifact'], 'clean')

    def test_unknown_token_404(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            queueing.view({'sub': 'x', 'role': Role.OPERATOR}, 'missing')
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == '__main__':
    unittest.main(verbosity=2)
