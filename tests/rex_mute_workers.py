# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs rex-mute-workers.lua in Rex's Lua runtime against a stand-in for the server, to check which events make it
retry a mute that failed."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import cast, final

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/rex-mute-workers.lua"
STAND_IN = """
local calls = {}
local failure = "client.perform request timed out after 10s"
local windows = { "window:one" }
local handlers = {}
local rex = {
	log = function() end,
	on = function(name, handler) handlers[name] = handler end,
	after = function(_, run) run() end,
	call = function(method, args)
		if method == "client.list" then
			return { clients = { { client_id = "client:air", connection_state = "connected",
				info = { kind = "app", platform = "macos" }, session_ids = { "session:worker" } } } }
		elseif method == "session.view" then
			local listed = {}
			for _, id in ipairs(windows) do table.insert(listed, { window_id = id }) end
			return { label = "Workers", windows = listed }
		end
		table.insert(calls, args.args.window_id)
		if failure then return nil, failure end
		return {}
	end,
}
local ctx = { session_id = "session:worker" }
"""

SCENARIO = """
local results = {}
local function step(name, run)
	run()
	results[name] = #calls
end
local air = { client = { client_id = "client:air" } }
local cli = { client = { client_id = "client:cli" } }
step("first_sync", function() end)
step("window_created", function()
	windows = { "window:one", "window:two" }
	handlers.window_created(ctx, { window_id = "window:two" })
end)
step("session_created", function() handlers.session_created(ctx, {}) end)
step("block_created", function() handlers.block_created(ctx, {}) end)
step("other_client_joined", function() handlers.client_joined({}, cli) end)
step("client_changed", function() handlers.client_changed({}, air) end)
step("unknown_window_after_change", function()
	failure = "window_not_found"
	handlers.client_changed({}, air)
end)
step("block_created_after_unknown_window", function() handlers.block_created(ctx, {}) end)
step("session_created_after_unknown_window", function() handlers.session_created(ctx, {}) end)
step("window_closed", function()
	windows = { "window:one" }
	handlers.window_closed(ctx, { window_id = "window:two" })
end)
step("client_left", function()
	handlers.client_left({}, { client_id = "client:air" })
	handlers.client_joined({}, air)
end)
step("muted", function() failure = nil handlers.client_changed({}, air) end)
step("muted_stays", function() handlers.session_created(ctx, {}) end)
return results
"""


@final
class RexMuteWorkersTest(unittest.TestCase):
    def run_scenario(self, scenario: str) -> dict[str, int]:
        source = STAND_IN + SCRIPT.read_text() + scenario
        done = subprocess.run(
            ["rex", "do", "-", "--json"],
            input=source,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return cast("dict[str, int]", json.loads(done.stdout))

    @unittest.skipUnless(shutil.which("rex"), "needs Rex's Lua runtime")
    def test_unreachable_client_is_retried_only_after_it_returns(self) -> None:
        results = self.run_scenario(SCENARIO)
        self.assertEqual(
            results,
            {
                "first_sync": 1,
                "window_created": 2,
                "session_created": 2,
                "block_created": 2,
                "other_client_joined": 2,
                "client_changed": 4,
                "unknown_window_after_change": 6,
                "block_created_after_unknown_window": 8,
                "session_created_after_unknown_window": 8,
                "window_closed": 8,
                "client_left": 9,
                "muted": 10,
                "muted_stays": 10,
            },
        )
