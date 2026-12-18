import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'check_comments.py'

COMMENTED = {
    'module.py': 'value = 1  # why\n',
    'docstring.py': 'def run() -> None:\n    """Explains itself."""\n    return None\n',
    'app.js': "const url = 'http://x'; // why\n",
    'block.mjs': 'const a = 1; /* why */\n',
    'style.css': '.a { color: red; } /* why */\n',
    'page.html': '<p>x</p><!-- why -->\n',
    'deploy.sh': 'echo hi # why\n',
    'ci.yml': 'name: test # why\n',
    'Dockerfile': '# why\nFROM python:3.13-alpine\n',
}
CLEAN = {
    'module.py': '#!/usr/bin/env python3\nvalue = "# not a comment"\n',
    'app.js': "#!/usr/bin/env node\nconst url = 'http://x//y'; const re = /\\/\\//;\n",
    'style.css': '.a::before { content: "/* text */"; }\n',
    'page.html': '<p>x</p>\n',
    'deploy.sh': "#!/bin/sh\necho 'a # b' \"$#\"\n",
    'ci.yml': "name: 'a # b'\n",
    'Dockerfile': 'FROM python:3.13-alpine\n',
}


def check(files: dict[str, str]) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as directory:
        paths = []
        for name, text in files.items():
            path = Path(directory) / name
            path.write_text(text, encoding='utf-8')
            paths.append(str(path))
        return subprocess.run(
            [sys.executable, str(SCRIPT), *paths], capture_output=True, text=True, check=False, timeout=60
        )


class NoCommentRuleBench187(unittest.TestCase):
    def test_a_commented_file_fails(self) -> None:
        for name, text in COMMENTED.items():
            with self.subTest(name):
                result = check({name: text})
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(f'{name}:', result.stderr)

    def test_clean_files_pass(self) -> None:
        result = check(CLEAN)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
