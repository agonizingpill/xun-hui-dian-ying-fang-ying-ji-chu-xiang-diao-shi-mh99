"""HTTP 层端到端测试：FastAPI TestClient + SQLite，覆盖鉴权、双盲 API 与并发语义。

运行：python -m tests.test_api
"""
import os
import sys
import unittest

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')
os.environ['SEED_DEMO'] = 'false'

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import core.db as db  # noqa: E402

db.engine = create_engine('sqlite://', connect_args={'check_same_thread': False},
                          poolclass=StaticPool)

from core.app import app  # noqa: E402
from domain.booth_tables import booths, measurements  # noqa: E402
from domain.review_tables import scoreboards  # noqa: E402

PASSWORD = 'DemoC0de!2026'


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.tokens = {}
        for role in ('operator', 'reviewer', 'reviewer2', 'chief', 'viewer'):
            resp = cls.client.post('/auth/login',
                                   json={'email': f'{role}@demo.test', 'password': PASSWORD})
            assert resp.status_code == 200, resp.text
            cls.tokens[role] = resp.json()['token']

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def auth(self, role):
        return {'Authorization': 'Bearer ' + self.tokens[role]}

    def setUp(self):
        db.metadata.drop_all(db.engine)
        db.metadata.create_all(db.engine)
        with db.transaction() as conn:
            conn.execute(booths.insert().values(
                code='LM-T1', venue='测试场', projector='RIG-X', mount='PL',
                title_card='GRID-1', show_slot='测试场', state='powered',
                receipt_revision=1, optical_epoch=0))

    def add_measurement(self, code, artifact, probability=.7):
        with db.transaction() as conn:
            conn.execute(measurements.insert().values(
                code=code, booth_code='LM-T1', source_measurement=None, card='GRID-1',
                receipt_revision=1, optical_epoch=0, edge_loss=.5, color_error=.1,
                flicker_index=.1, frame_var=.1, artifact=artifact, probability=probability,
                votes={artifact: probability}, model_version='m1',
                compute_token=('tok' + code).lower().replace('-', '')[:32].ljust(32, '0'),
                measured_by='operator@demo.test'))

    def test_unauthenticated_rejected(self):
        resp = self.client.get('/review/worklist')
        self.assertEqual(resp.status_code, 401)

    def test_full_double_blind_flow_and_race_semantics(self):
        self.add_measurement('RD-1', 'clean', .62)  # 模型判干净
        # 作业员无权发起定案
        resp = self.client.post('/review/adjudications',
                                json={'code': 'ADJ-1-A01', 'measurement_code': 'RD-1'},
                                headers=self.auth('operator'))
        self.assertEqual(resp.status_code, 403)
        # 复核员 A 发起
        resp = self.client.post('/review/adjudications',
                                json={'code': 'ADJ-1-A01', 'measurement_code': 'RD-1'},
                                headers=self.auth('reviewer'))
        self.assertEqual(resp.status_code, 201)
        # 重复发起被拒
        dup = self.client.post('/review/adjudications',
                               json={'code': 'ADJ-1-X', 'measurement_code': 'RD-1'},
                               headers=self.auth('reviewer2'))
        self.assertEqual(dup.status_code, 409)
        # A 定软焦
        r1 = self.client.post('/review/verdicts',
                              json={'adjudication_code': 'ADJ-1-A01', 'category': 'soft_focus'},
                              headers=self.auth('reviewer'))
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.json()['state'], 'open')
        # 双盲：B 看不到模型判别，也看不到 A 的类别
        wl = self.client.get('/review/worklist', headers=self.auth('reviewer2')).json()
        item = next(x for x in wl['items'] if x['adjudication']['code'] == 'ADJ-1-A01')
        self.assertNotIn('artifact', item['measurement'])
        sealed = [v for v in item['verdicts'] if v['reviewer'] != 'reviewer2@demo.test'][0]
        self.assertIsNone(sealed['category'])
        # 作业员不受双盲限制
        wl_op = self.client.get('/review/worklist', headers=self.auth('operator')).json()
        item_op = next(x for x in wl_op['items'] if x['adjudication']['code'] == 'ADJ-1-A01')
        self.assertEqual(item_op['measurement']['artifact'], 'clean')
        # 光学看板同样遮蔽
        optics = self.client.get('/optics/LM-T1', headers=self.auth('reviewer2')).json()
        self.assertNotIn('artifact', optics['reports'][0])
        optics_op = self.client.get('/optics/LM-T1', headers=self.auth('operator')).json()
        self.assertIn('artifact', optics_op['reports'][0])
        # B 意见不合：判干净
        r2 = self.client.post('/review/verdicts',
                              json={'adjudication_code': 'ADJ-1-A01', 'category': 'clean'},
                              headers=self.auth('reviewer2'))
        self.assertEqual(r2.json()['state'], 'disputed')
        # 普通复核员不能第三人定案
        forbidden = self.client.post('/review/arbitrations',
                                     json={'adjudication_code': 'ADJ-1-A01',
                                           'category': 'soft_focus'},
                                     headers=self.auth('reviewer'))
        self.assertEqual(forbidden.status_code, 403)
        # 第三人定案软焦（模型漏判）
        arb = self.client.post('/review/arbitrations',
                               json={'adjudication_code': 'ADJ-1-A01',
                                     'category': 'soft_focus'},
                               headers=self.auth('chief'))
        self.assertEqual(arb.status_code, 201)
        self.assertEqual(arb.json()['final_category'], 'soft_focus')
        # 定案后 B 能看到模型判别和对方意见
        detail = self.client.get('/review/adjudications/ADJ-1-A01',
                                 headers=self.auth('reviewer2')).json()
        self.assertEqual(detail['measurement']['artifact'], 'clean')
        self.assertEqual(len([v for v in detail['verdicts'] if v['category']]), 2)
        # 发布成绩
        pub = self.client.post('/review/scoreboard/publish',
                               json={'code': 'SCORE-V1'}, headers=self.auth('chief'))
        self.assertEqual(pub.status_code, 201)
        self.assertEqual(pub.json()['categories']['soft_focus']['miss_rate'], 1.0)
        # 只读访客可看成绩
        board = self.client.get('/review/scoreboard', headers=self.auth('viewer')).json()
        self.assertEqual(board['active']['code'], 'SCORE-V1')
        # 访客不能发布
        self.assertEqual(self.client.post('/review/scoreboard/publish',
                                          json={'code': 'SCORE-NOPE'},
                                          headers=self.auth('viewer')).status_code, 403)
        # 撤销：先撤下已发布成绩并留快照，再开放新一轮
        revoke = self.client.post('/review/revocations',
                                  json={'adjudication_code': 'ADJ-1-A01',
                                        'reason': '校准卡批次错误重新定案'},
                                  headers=self.auth('chief'))
        self.assertEqual(revoke.status_code, 201)
        self.assertEqual(revoke.json()['withdrawn_scoreboards'], ['SCORE-V1'])
        with db.transaction() as conn:
            stored = conn.execute(scoreboards.select().where(
                scoreboards.c.code == 'SCORE-V1')).mappings().first()
        self.assertEqual(stored['state'], 'withdrawn')
        self.assertEqual(stored['basis'][0]['final_category'], 'soft_focus')  # 留痕
        # 重新定案未完成时，旧成绩发不出
        blocked = self.client.post('/review/scoreboard/publish',
                                   json={'code': 'SCORE-V2'}, headers=self.auth('chief'))
        self.assertEqual(blocked.status_code, 409)
        # 重新定案（一致软焦）后重算发布
        reopened = revoke.json()['reopened']
        self.client.post('/review/verdicts',
                         json={'adjudication_code': reopened, 'category': 'soft_focus'},
                         headers=self.auth('reviewer'))
        self.client.post('/review/verdicts',
                         json={'adjudication_code': reopened, 'category': 'soft_focus'},
                         headers=self.auth('reviewer2'))
        repub = self.client.post('/review/scoreboard/publish',
                                 json={'code': 'SCORE-V2'}, headers=self.auth('chief'))
        self.assertEqual(repub.status_code, 201)
        self.assertEqual(repub.json()['version'], 2)
        self.assertEqual(repub.json()['categories']['soft_focus']['missed'], 1)

    def test_validation_error_shape(self):
        resp = self.client.post('/review/verdicts',
                                json={'adjudication_code': 'ADJ-X', 'category': 'nonsense'},
                                headers=self.auth('reviewer'))
        self.assertEqual(resp.status_code, 422)


if __name__ == '__main__':
    unittest.main(verbosity=2)
