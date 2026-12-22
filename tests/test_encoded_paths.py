import unittest

import test_http

from workbench.auth import LOGIN_GATE, AuthSettings, AuthStore, hash_password

PASSWORD = 'correct horse battery'
PATHS = (
    ('GET', '/api/projects', None),
    ('GET', '/api/tasks/TST-1', None),
    ('PATCH', '/api/tasks/TST-1', {'title': 'Renamed'}),
)


def encoded(path: str) -> str:
    segments = path.split('/')
    last = segments[-1]
    segments[-1] = '%' + format(ord(last[0]), '02X') + last[1:]
    return '/'.join(segments)


class EncodedPathsMatchPlain(unittest.TestCase):
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def setUp(self) -> None:
        test_http.HTTP.setUp(self)
        LOGIN_GATE.failure_delay = 0
        self.server.auth_settings = AuthSettings(mode='off', password_hash=hash_password(PASSWORD, iterations=1))
        self.call('POST', '/api/projects', {'id': 'tst', 'name': 'Test'})
        self.call('POST', '/api/tasks', {'project_id': 'tst', 'title': 't'})
        self.server.auth_settings = AuthSettings(mode='enforce', password_hash=hash_password(PASSWORD, iterations=1))
        store = AuthStore(self.server.store)
        self.read_only = store.mint_token({'agent': 'reader', 'label': 'r', 'capabilities': []}, 'test')
        self.writer = store.mint_token(
            {'agent': 'writer', 'label': 'w', 'capabilities': ['workbench_write']}, 'test')

    def headers_for(self, identity: str) -> dict:
        if identity == 'none':
            return {}
        token = self.read_only if identity == 'read-only' else self.writer
        return {'Authorization': 'Bearer ' + token['token'], 'X-Agent': token['agent']}

    def test_encoded_and_plain_paths_get_the_same_answer_for_every_caller(self) -> None:
        for identity in ('none', 'read-only', 'writer'):
            for method, path, body in PATHS:
                with self.subTest(identity=identity, method=method, path=path):
                    plain = self.call(method, path, body, auth=False, extra=self.headers_for(identity))[0]
                    spelled = self.call(method, encoded(path), body, auth=False, extra=self.headers_for(identity))[0]
                    self.assertEqual(spelled, plain)


if __name__ == '__main__':
    unittest.main()
