# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Checks which Codex hooks the daily sync trusts on its own and which it leaves for Tyler's review."""

from __future__ import annotations

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Callable

SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "sync" / "trust-codex-hooks.py"
)
OWN = str(Path.home() / ".codex" / "hooks.json")


class Review(Protocol):
    own: dict[str, str]
    others: list[str]


class TrustCodexHooks(Protocol):
    awaiting_review: Callable[[dict[str, object], str | None], Review]


def loaded() -> TrustCodexHooks:
    spec = spec_from_file_location("trust_codex_hooks", SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(SCRIPT)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast("TrustCodexHooks", module)


def hook(key: str, source: str, status: str) -> dict[str, object]:
    return {
        "key": key,
        "sourcePath": source,
        "trustStatus": status,
        "currentHash": f"sha256:{key}",
        "command": f"run {key}",
    }


LISTING: dict[str, object] = {
    "data": [
        {
            "hooks": [
                hook("own-new", OWN, "untrusted"),
                hook("own-edited", OWN, "modified"),
                hook("own-settled", OWN, "trusted"),
                hook(
                    "plugin",
                    "/Users/tyler/.codex/plugins/cache/someone/hooks.json",
                    "untrusted",
                ),
                hook(
                    "project",
                    "/Users/tyler/Code/elsewhere/.codex/hooks.json",
                    "modified",
                ),
            ]
        }
    ]
}


class AwaitingReviewTest(unittest.TestCase):
    def test_only_the_dotfiles_hooks_are_trusted_and_every_other_one_is_named(
        self,
    ) -> None:
        review = loaded().awaiting_review(LISTING, OWN)
        self.assertEqual(
            review.own, {"own-new": "sha256:own-new", "own-edited": "sha256:own-edited"}
        )
        self.assertEqual(
            review.others, ["plugin (run plugin)", "project (run project)"]
        )

    def test_a_second_run_finds_every_hook_it_trusted_already_done(self) -> None:
        settled: dict[str, object] = {
            "data": [
                {
                    "hooks": [
                        hook("own-new", OWN, "trusted"),
                        hook("own-edited", OWN, "trusted"),
                    ]
                }
            ]
        }
        review = loaded().awaiting_review(settled, OWN)
        self.assertEqual((review.own, review.others), ({}, []))

    def test_a_hooks_file_that_is_no_longer_the_dotfiles_link_is_trusted_by_no_one(
        self,
    ) -> None:
        review = loaded().awaiting_review(LISTING, None)
        self.assertEqual(review.own, {})
        self.assertEqual(len(review.others), 4)


if __name__ == "__main__":
    unittest.main()
