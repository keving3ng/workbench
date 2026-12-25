from types import SimpleNamespace

from workbench.auth import AuthSettings, AuthStore

BROWSER = {'X-Workbench-Request': '1', 'Sec-Fetch-Site': 'same-origin'}
CREDENTIAL = 'fixture-credential'


def signed_in(server: SimpleNamespace) -> dict:
    server.auth_settings = AuthSettings(password_hash=CREDENTIAL)
    return {**BROWSER, 'Cookie': 'wb_session=' + AuthStore(server.store).create_session(CREDENTIAL)}
