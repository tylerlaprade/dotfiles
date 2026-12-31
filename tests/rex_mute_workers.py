# Copyright (C) 2026 Tyler Laprade. SPDX-License-Identifier: GPL-3.0-only
"""Runs rex-mute-workers.lua in Rex's Lua runtime against a stand-in for the server, to check which events make it
mute a tab, and that it asks each app once per tab."""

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
local failure
local now, slow = 0, {}
local os = { time = function() return now end }
local labels = { workers = "Workers", bosses = "Bosses", leads = "Leads" }
local windows = { workers = { "agent", "command" }, bosses = { "lead" }, leads = { "queen" } }
local statuses = { agent = true, lead = true }
local handlers = {}
local function app(id, name, state)
	return { client_id = id, connection_state = state or "connected",
		info = { kind = "app", platform = "macos", label = name }, session_ids = { "workers", "bosses", "leads" } }
end
local rex = {
	log = function() end,
	on = function(name, handler) handlers[name] = handler end,
	after = function(_, run) run() end,
	call = function(method, args)
		if method == "client.list" then
			return { clients = { app("client:air", "Air"), { client_id = "client:cli", info = { kind = "cli" } },
				{ client_id = "client:bare" } } }
		elseif method == "session.view" then
			local listed = {}
			for _, id in ipairs(windows[args.session_id]) do
				table.insert(listed, { window_id = id, layers = { { blocks = {
					{ block_id = id, creator_name = "com.superlogical.terminal" } } } } })
			end
			return { label = labels[args.session_id], windows = listed }
		elseif method == "com.superlogical.terminal.program_status" then
			return { records = statuses[args.block_id] and { { state = "working" } } or {} }
		end
		assert(method == "client.perform" and args.args.muted == true)
		table.insert(calls, args.client_id .. " " .. args.args.window_id)
		now = now + (slow[args.client_id] or 0)
		if failure then return nil, failure end
		return {}
	end,
}
local results = {}
local function step(name, run)
	calls = {}
	run()
	results[name] = table.concat(calls, ", ")
end
local function report(session_id, block_id)
	statuses[block_id] = true
	handlers["terminal.program_status_changed"]({ session_id = session_id, block_id = block_id }, {})
end
local function join(client)
	handlers.client_joined({}, { client = client })
	handlers.client_connected({ session_id = "workers" }, { client_id = client.client_id })
end
"""


@final
@unittest.skipUnless(shutil.which("rex"), "needs Rex's Lua runtime")
class RexMuteWorkersTest(unittest.TestCase):
    def run_scenario(self, scenario: str) -> dict[str, str]:
        source = f"{STAND_IN}{SCRIPT.read_text()}\nresults.start = table.concat(calls, ', ')\n{scenario}\nreturn results"
        done = subprocess.run(
            ["rex", "do", "-", "--json"],
            input=source,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return cast("dict[str, str]", json.loads(done.stdout))

    def test_a_tab_is_muted_once_when_its_program_first_reports(self) -> None:
        results = self.run_scenario("""
step("new_tab", function()
	windows.workers = { "agent", "command", "new" }
	assert(not handlers.window_created and not handlers.block_created)
end)
step("first_status", function() report("workers", "new") end)
step("next_status", function() report("workers", "new") end)
step("boss_status", function() report("bosses", "lead") end)
step("lead_status", function() report("leads", "queen") end)
step("moved_to_bosses", function()
	windows = { workers = { "agent", "command" }, bosses = { "lead", "new" }, leads = { "queen" } }
	handlers.window_closed({ session_id = "workers" }, { window_id = "new" })
	report("bosses", "new")
end)
step("moved_back", function()
	windows = { workers = { "agent", "command", "new" }, bosses = { "lead" }, leads = { "queen" } }
	handlers.window_closed({ session_id = "bosses" }, { window_id = "new" })
	report("workers", "new")
end)
""")
        self.assertEqual(
            results,
            {
                "start": "client:air agent",
                "new_tab": "",
                "first_status": "client:air new",
                "next_status": "",
                "boss_status": "",
                "lead_status": "",
                "moved_to_bosses": "",
                "moved_back": "client:air new",
            },
        )

    def test_an_app_that_joins_again_is_asked_only_for_tabs_it_missed(self) -> None:
        results = self.run_scenario("""
step("cli_joined", function() join({ client_id = "client:cli", info = { kind = "cli" } }) end)
step("rejoined", function()
	handlers.client_left({}, { client_id = "client:air" })
	join(app("client:air2", "Air"))
end)
step("status_while_away", function()
	handlers.client_left({}, { client_id = "client:air2" })
	report("workers", "command")
end)
step("returned", function() join(app("client:air3", "Air")) end)
step("other_app", function() join(app("client:pro", "Pro")) end)
""")
        self.assertEqual(
            results,
            {
                "start": "client:air agent",
                "cli_joined": "",
                "rejoined": "",
                "status_while_away": "",
                "returned": "client:air3 command",
                "other_app": "client:pro agent, client:pro command",
            },
        )

    def test_an_app_that_was_slow_to_answer_is_asked_last(self) -> None:
        for name in ("client:air", "client:pro"):
            other = "client:pro" if name == "client:air" else "client:air"
            results = self.run_scenario(f"""
slow["{name}"] = 14
step("joined", function() join(app("client:pro", "Pro")) end)
step("learned", function() report("workers", "command") end)
windows.workers = {{ "agent", "command", "new" }}
step("next_tab", function() report("workers", "new") end)
""")
            self.assertEqual(results["next_tab"], f"{other} new, {name} new")

    def test_a_failed_mute_is_not_repeated(self) -> None:
        results = self.run_scenario("""
step("unknown_tab", function()
	failure = "window_not_found"
	report("workers", "command")
	report("workers", "command")
end)
windows.workers = { "agent", "command", "one", "two" }
step("timeout", function()
	failure = "timed out"
	report("workers", "one")
	report("workers", "one")
	report("workers", "two")
end)
step("lost", function()
	failure = nil
	handlers.client_connection_changed({ session_id = "workers" },
		{ client_id = "client:air", connection_state = "reconnecting" })
	report("workers", "one")
end)
step("restored", function()
	handlers.client_connection_changed({ session_id = "workers" },
		{ client_id = "client:air", connection_state = "connected" })
end)
""")
        self.assertEqual(
            results,
            {
                "start": "client:air agent",
                "unknown_tab": "client:air command",
                "timeout": "client:air one",
                "lost": "",
                "restored": "client:air one, client:air two",
            },
        )
