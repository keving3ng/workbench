import argparse
import json
import sys
from pathlib import Path

from workbench.auth import TOKEN_SCOPES, AuthStore, hash_password
from workbench.errors import Problem
from workbench.store import Store

ADMIN_ACTOR = 'workbench-admin-cli'


def command_hash_password(_args: argparse.Namespace) -> None:
    password = sys.stdin.readline().rstrip('\n')
    print(hash_password(password))


def command_list(args: argparse.Namespace) -> None:
    print(json.dumps(AuthStore(Store(args.db)).list_tokens(), indent=2))


def command_mint(args: argparse.Namespace) -> None:
    minted = AuthStore(Store(args.db)).mint_token(
        {'agent': args.agent, 'scope': args.scope, 'label': args.label, 'capabilities': args.capability}, ADMIN_ACTOR
    )
    print(minted['token'])
    print(f"minted {minted['id']} for {minted['agent']} ({minted['scope']})", file=sys.stderr)


def command_revoke(args: argparse.Namespace) -> None:
    print(json.dumps(AuthStore(Store(args.db)).revoke_token(args.id, ADMIN_ACTOR), indent=2))


def command_reevaluate_reviews(args: argparse.Namespace) -> None:
    moved = Store(args.db).reevaluate_reviews(ADMIN_ACTOR, dry_run=args.dry_run)
    print(json.dumps({'dry_run': args.dry_run, 'moved_to_done': moved}, indent=2))


DESCRIPTION = """Administrator CLI for credentials (BENCH-85).

  python3 -m workbench.admin hash-password            password on stdin -> pbkdf2 hash on stdout
  python3 -m workbench.admin list   --db PATH
  python3 -m workbench.admin mint   --db PATH --agent NAME [--scope exact|prefix] [--label TEXT]
  python3 -m workbench.admin revoke --db PATH --id TOKEN_ID
  python3 -m workbench.admin reevaluate-reviews --db PATH [--dry-run]   (BENCH-115, idempotent)

`mint` prints the raw token once on stdout and nothing else, so a script can pipe it straight to its
destination. The deployed service is normally administered over HTTP (POST /api/auth/tokens with a
signed-in session); `--db` works on a database file directly, for local development and recovery.
"""


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = root.add_subparsers(dest='command', required=True)
    commands.add_parser('hash-password').set_defaults(run=command_hash_password)
    for name, run in (('list', command_list), ('mint', command_mint), ('revoke', command_revoke)):
        sub = commands.add_parser(name)
        sub.add_argument('--db', type=Path, required=True)
        sub.set_defaults(run=run)
        if name == 'mint':
            sub.add_argument('--agent', required=True)
            sub.add_argument('--scope', choices=TOKEN_SCOPES, default='exact')
            sub.add_argument('--label', default='')
            sub.add_argument(
                '--capability', action='append', default=[],
                help='a grant, e.g. workbench_write; none means read-only',
            )
        if name == 'revoke':
            sub.add_argument('--id', required=True)
    reevaluate = commands.add_parser(
        'reevaluate-reviews', help='BENCH-115: close tasks in review that already meet the auto-done rule'
    )
    reevaluate.add_argument('--db', type=Path, required=True)
    reevaluate.add_argument('--dry-run', action='store_true')
    reevaluate.set_defaults(run=command_reevaluate_reviews)
    return root


def main() -> None:
    args = parser().parse_args()
    try:
        args.run(args)
    except (Problem, ValueError) as error:
        print(getattr(error, 'message', str(error)), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
