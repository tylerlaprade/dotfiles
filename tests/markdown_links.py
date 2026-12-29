import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import final, override

from tests.lib.git_config import TEST_GIT_CONFIG

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/markdown-links.py"
README = """# Notes

[there](docs/setup.md) [folder](docs) [heading](docs/setup.md#on-a-mac-again) [here](#notes)
[site](https://example.com/none) [mail](mailto:a@example.com) `[code](none.md)`
![logo](images/logo%20small.png "Logo") [anchor](docs/setup.md#by-hand)

```sh
[fenced](none.md)
```
"""
SETUP = """# On a Mac: again

<a id="by-hand"></a>
[up](../README.md) [root](/README.md)
"""


@final
class MarkdownLinksTest(unittest.TestCase):
    repository: Path

    @override
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repository = Path(folder.name)
        self.git("init", "--quiet")

    def git(self, *arguments: str) -> None:
        _ = subprocess.run(
            [
                "git",
                "-c",
                "user.name=Tyler",
                "-c",
                "user.email=tyler@example.com",
                *arguments,
            ],
            cwd=self.repository,
            env=self.environment(),
            check=True,
        )

    def environment(self) -> dict[str, str]:
        return {
            **{
                name: value
                for name, value in os.environ.items()
                if not name.startswith("GIT_")
            },
            "GIT_CONFIG_GLOBAL": TEST_GIT_CONFIG,
        }

    def check(self, files: dict[str, str]) -> subprocess.CompletedProcess[str]:
        for name, text in files.items():
            path = self.repository / name
            path.parent.mkdir(parents=True, exist_ok=True)
            _ = path.write_text(text)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "change")
        return subprocess.run(
            [sys.executable, SCRIPT],
            cwd=self.repository,
            env=self.environment(),
            check=False,
            capture_output=True,
            text=True,
        )

    def test_links_that_lead_somewhere_pass(self) -> None:
        checked = self.check(
            {"README.md": README, "docs/setup.md": SETUP, "images/logo small.png": ""}
        )
        self.assertEqual((checked.returncode, checked.stdout), (0, ""))

    def test_each_broken_link_is_named(self) -> None:
        checked = self.check(
            {
                "README.md": "[a](gone.md) [b](docs/setup.md#gone)\n[c]: gone.png\n"
                '<img src="gone.svg">\n',
                "docs/setup.md": SETUP,
            }
        )
        self.assertEqual(checked.returncode, 1)
        self.assertEqual(
            checked.stdout.splitlines(),
            [
                "README.md: gone.md leads to no file",
                "README.md: docs/setup.md#gone leads to no heading",
                "README.md: gone.png leads to no file",
                "README.md: gone.svg leads to no file",
            ],
        )


if __name__ == "__main__":
    unittest.main()
