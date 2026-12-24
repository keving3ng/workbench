import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from workbench.auth import AuthStore
from workbench.errors import Problem
from workbench.routes import RouteContext, handle
from workbench.store import Store


def context(store: Store, capabilities: tuple | None, method_body: dict | None = None,
            human_session: bool = False, authenticated: bool = True) -> RouteContext:
    body = method_body or {}
    return RouteContext(
        store=store,
        actor='chief-of-staff',
        query={},
        read_body=lambda maximum=None: body,
        has_body=lambda: bool(body),
        capabilities=capabilities,
        human_session=human_session,
        authenticated=authenticated,
    )


class TokenCapabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / 'workbench.db')
        self.auth = AuthStore(self.store)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_a_token_minted_without_capabilities_is_unrestricted(self) -> None:
        minted = self.auth.mint_token({'agent': 'leon'}, 'kevin')
        self.assertIsNone(self.auth.lookup_token(minted['token'])['capabilities'])

    def test_a_restricted_token_records_its_capabilities(self) -> None:
        minted = self.auth.mint_token({'agent': 'chief-of-staff', 'capabilities': ['boardroom_write']}, 'kevin')
        self.assertEqual(self.auth.lookup_token(minted['token'])['capabilities'], ['boardroom_write'])

    def test_an_unknown_capability_is_refused(self) -> None:
        with self.assertRaises(Problem) as refused:
            self.auth.mint_token({'agent': 'chief-of-staff', 'capabilities': ['approve_asks']}, 'kevin')
        self.assertEqual(refused.exception.status, 400)

    def test_a_boardroom_write_token_can_open_post_write_a_decision_and_close_a_thread(self) -> None:
        capabilities = ('boardroom_write',)
        opened = handle('POST', ['api', 'boardroom', 'threads'],
                        context(self.store, capabilities, {'thread': 'thread-1', 'title': 'Pricing'}))
        self.assertEqual(opened.status, 201)
        posted = handle('POST', ['api', 'boardroom', 'threads', 'thread-1', 'posts'],
                        context(self.store, capabilities, {'author': 'leon', 'text': 'Raise it?'}))
        self.assertEqual(posted.status, 201)
        decision = handle(
            'POST', ['api', 'boardroom', 'records'],
            context(self.store, capabilities, {'kind': 'decision', 'subject_key': 'pricing', 'body': {'text': 'v1'}}),
        )
        self.assertEqual(decision.status, 201)
        closed = handle(
            'POST', ['api', 'boardroom', 'threads', 'thread-1', 'close'],
            context(self.store, capabilities, {'memory_diff': [decision.data['id']], 'no_changes': False}),
        )
        self.assertEqual(closed.status, 201)
        thread = ['api', 'boardroom', 'threads', 'thread-1']
        for capabilities, human in ((('boardroom_sync',), False), (None, True)):
            with self.subTest(capabilities=capabilities):
                read = handle('GET', thread, context(self.store, capabilities, human_session=human))
                self.assertIn('Leon: Raise it?', read.data['telegram'][0])
        with self.assertRaises(Problem):
            handle('GET', thread, context(self.store, None))

    def test_a_boardroom_write_token_is_refused_on_other_writes(self) -> None:
        capabilities = ('boardroom_write',)
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', 'ask-1', 'resolve'],
                   context(self.store, capabilities, {'version': 1, 'outcome': 'approved'}))
        self.assertEqual(refused.exception.status, 403)

    def open_ask(self) -> str:
        body = {
            'what': 'Raise the trial price', 'why': 'Flat conversion', 'default_action': 'keep',
            'deadline': time.time() + 3600,
        }
        return self.store.create_ask(body, 'pm')['id']

    def test_an_approve_token_resolves_an_ask_for_a_telegram_press_and_logs_the_id(self) -> None:
        ask_id = self.open_ask()
        with mock.patch.dict(os.environ, {'WORKBENCH_KEVIN_TELEGRAM_ID': '42'}):
            response = handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                              context(self.store, ('boardroom_approve',),
                                      {'version': 1, 'outcome': 'approved', 'telegram_user_id': '42'}))
        self.assertEqual(response.status, 200)
        logged = self.store.connect().execute("SELECT body FROM events WHERE kind = 'ask_resolved'").fetchall()
        self.assertIn('"telegram_user_id": "42"', logged[-1][0])

    def test_an_approve_token_approves_only_for_the_configured_kevin_telegram_id(self) -> None:
        ask_id = self.open_ask()
        with mock.patch.dict(os.environ, {'WORKBENCH_KEVIN_TELEGRAM_ID': '42'}):
            for telegram_user_id in ('43', '4', '420'):
                with self.assertRaises(Problem) as refused:
                    handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                           context(self.store, ('boardroom_approve',),
                                   {'version': 1, 'outcome': 'approved', 'telegram_user_id': telegram_user_id}))
                self.assertEqual(refused.exception.status, 403, telegram_user_id)

    def test_an_approve_token_approves_nothing_when_no_kevin_telegram_id_is_configured(self) -> None:
        ask_id = self.open_ask()
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, ('boardroom_approve',),
                           {'version': 1, 'outcome': 'approved', 'telegram_user_id': '42'}))
        self.assertEqual(refused.exception.status, 403)

    def test_an_approve_token_cannot_reject_an_ask_for_another_telegram_id(self) -> None:
        ask_id = self.open_ask()
        with mock.patch.dict(os.environ, {'WORKBENCH_KEVIN_TELEGRAM_ID': '42'}), self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, ('boardroom_approve',),
                           {'version': 1, 'outcome': 'rejected', 'telegram_user_id': '7'}))
        self.assertEqual(refused.exception.status, 403)

    def test_an_approve_token_without_a_telegram_id_is_refused(self) -> None:
        ask_id = self.open_ask()
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, ('boardroom_approve',), {'version': 1, 'outcome': 'approved'}))
        self.assertEqual(refused.exception.status, 403)

    def test_a_boardroom_write_token_cannot_approve_an_ask(self) -> None:
        ask_id = self.open_ask()
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, ('boardroom_write',),
                           {'version': 1, 'outcome': 'approved', 'telegram_user_id': '42'}))
        self.assertEqual(refused.exception.status, 403)

    def test_an_unrestricted_agent_token_cannot_approve_an_ask(self) -> None:
        ask_id = self.open_ask()
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, None, {'version': 1, 'outcome': 'approved', 'telegram_user_id': '42'}))
        self.assertEqual(refused.exception.status, 403)

    def test_a_telegram_id_that_is_not_digits_is_refused(self) -> None:
        ask_id = self.open_ask()
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'boardroom', 'asks', ask_id, 'resolve'],
                   context(self.store, ('boardroom_approve',),
                           {'version': 1, 'outcome': 'approved', 'telegram_user_id': 'kevin'}))
        self.assertEqual(refused.exception.status, 400)

    def test_an_approve_token_can_list_open_asks(self) -> None:
        self.open_ask()
        response = handle('GET', ['api', 'boardroom', 'asks'], context(self.store, ('boardroom_approve',)))
        self.assertEqual(response.status, 200)
        self.assertEqual(len(response.data['items']), 1)

    def test_a_boardroom_write_token_cannot_list_open_asks(self) -> None:
        with self.assertRaises(Problem) as refused:
            handle('GET', ['api', 'boardroom', 'asks'], context(self.store, ('boardroom_write',)))
        self.assertEqual(refused.exception.status, 403)

    def test_a_boardroom_write_token_cannot_claim_a_ticket(self) -> None:
        with self.assertRaises(Problem) as refused:
            handle('POST', ['api', 'tasks', 'BENCH-1', 'claim'], context(self.store, ('boardroom_write',), {}))
        self.assertEqual(refused.exception.status, 403)

    def test_a_restricted_token_is_refused_on_a_read_it_has_no_capability_for(self) -> None:
        with self.assertRaises(Problem) as refused:
            handle(
                'GET', ['api', 'boardroom', 'summary'],
                context(self.store, ('boardroom_write',), human_session=True),
            )
        self.assertEqual(refused.exception.status, 403)

    def test_a_caller_with_no_credential_is_refused_on_a_capability_route(self) -> None:
        with self.assertRaises(Problem) as refused:
            handle(
                'POST', ['api', 'boardroom', 'records'],
                context(self.store, None, {'kind': 'decision', 'subject_key': 'x', 'body': {}}, authenticated=False),
            )
        self.assertEqual(refused.exception.status, 403)

    def test_an_unrestricted_caller_keeps_its_access(self) -> None:
        response = handle('GET', ['api', 'boardroom', 'summary'], context(self.store, None, human_session=True))
        self.assertEqual(response.status, 200)


if __name__ == '__main__':
    unittest.main()
