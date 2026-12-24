def good_proof(sha: str) -> str:
    return (f"## Proof\nchange: {sha} on main, pushed to origin/main\nslop: check PASS\ntests: `npm test` exit 0\n"
            "red/green: n/a: not a fix\nui: n/a: no UI change\nlive: n/a: not a runtime change\n"
            "not verified: n/a: nothing outstanding")
