-- Usage: rex do --all rex-mute-workers.lua
-- Keeps every Rex tab outside the Rex sessions labeled Bosses and Needs you muted in each connected Rex app, and
-- unmutes a tab that joins either, so only the bosses and the steps waiting on Tyler play Rex's done, blocked and error
-- sounds. Rex has no mute per session, only per tab. The com.tylerlaprade.rex-mute-workers LaunchAgent keeps this
-- running.
-- Within Bosses, .claude/hooks/rex-bosses-chime.sh mutes a tab for the dones that don't answer Tyler. This script
-- lists the Bosses panes for it in ~/.local/state/agents/rex-bosses-chime/bosses, drops a pane's .muted mark there when it unmutes
-- the pane's tab itself, and drops its .pending mark once the pane reports done, error or idle.
local bosses = "Bosses"
local needs_you = "Needs you"
local state_dir = os.getenv("HOME") .. "/.local/state/agents/rex-bosses-chime/"

-- Rex stores a mute per session and window, so a tab moved to another session loses it.
local applied = {}
local bosses_panes = {}

local function tab_key(session_id, window_id)
	return session_id .. " " .. window_id
end

local function mark_prefix(block_id)
	return state_dir .. block_id:gsub("^block:", "")
end

local function app_clients()
	local listed, err = rex.call("client.list", {})
	if not listed then
		rex.log("error", "client.list failed: " .. tostring(err))
		return {}
	end
	local client_ids = {}
	for _, client in ipairs(listed.clients) do
		-- Rex for iOS doesn't offer client.tab.mute.
		if client.info and client.info.kind == "app" and client.info.platform == "macos" then
			table.insert(client_ids, client.client_id)
		end
	end
	return client_ids
end

local function set_muted(client_id, session_id, window_id, muted)
	applied[client_id] = applied[client_id] or {}
	local key = tab_key(session_id, window_id)
	if applied[client_id][key] == muted then
		return false
	end
	local _, err = rex.call("client.perform", {
		client_id = client_id,
		session_id = session_id,
		action = "client.tab.mute",
		args = { window_id = window_id, muted = muted },
	})
	if err then
		rex.log("error", "muting " .. window_id .. " in " .. client_id .. " failed: " .. tostring(err))
		return false
	end
	applied[client_id][key] = muted
	rex.log((muted and "muted " or "unmuted ") .. window_id .. " in " .. client_id)
	return true
end

local function sync_session(session_id, client_ids, panes)
	local view, err = rex.call("session.view", { session_id = session_id })
	if not view then
		rex.log("error", "session.view " .. session_id .. " failed: " .. tostring(err))
		return false
	end
	-- A session created or destroyed moments ago comes back with no windows field.
	for _, window in ipairs(view.windows or {}) do
		local window_panes = {}
		for _, layer in ipairs(window.layers or {}) do
			for _, block in ipairs(layer.blocks or {}) do
				table.insert(window_panes, block.block_id)
			end
		end
		local changed = false
		for _, client_id in ipairs(client_ids) do
			local muted = view.label ~= bosses and view.label ~= needs_you
			changed = set_muted(client_id, session_id, window.window_id, muted) or changed
		end
		if view.label == bosses then
			for _, block_id in ipairs(window_panes) do
				panes[block_id] = true
				if changed then
					os.remove(mark_prefix(block_id) .. ".muted")
				end
			end
		end
	end
	return true
end

local function record_bosses_panes(panes)
	for block_id in pairs(bosses_panes) do
		if not panes[block_id] then
			os.remove(mark_prefix(block_id) .. ".pending")
			os.remove(mark_prefix(block_id) .. ".muted")
		end
	end
	bosses_panes = panes
	local listed = {}
	for block_id in pairs(panes) do
		table.insert(listed, block_id)
	end
	local path = state_dir .. "bosses"
	local file = assert(io.open(path .. ".new", "w"))
	file:write(table.concat(listed, "\n"), "\n")
	file:close()
	assert(os.rename(path .. ".new", path))
end

local function sync_all()
	local listed, err = rex.call("session.list", {})
	if not listed then
		rex.log("error", "session.list failed: " .. tostring(err))
		return
	end
	local client_ids = app_clients()
	local panes = {}
	local complete = true
	for _, session in ipairs(listed.sessions) do
		complete = sync_session(session.session_id, client_ids, panes) and complete
	end
	if complete then
		record_bosses_panes(panes)
	end
end

local function settle_bosses_pane(ctx, ev)
	local state = ev.record and ev.record.state
	if ev.id == "" and ev.reason == "report" and (state == "done" or state == "error" or state == "idle") then
		os.remove(mark_prefix(ctx.block_id) .. ".pending")
	end
end

-- Each event syncs every tab, so a mute an app refused, such as one sent before it was ready, is retried on the next.
rex.on("window_created", sync_all)
rex.on("block_created", sync_all)
rex.on("session_created", sync_all)
rex.on("session_label_changed", sync_all)
rex.on("client_joined", sync_all)
rex.on("client_changed", sync_all)
rex.on("window_closed", function(ctx, ev)
	for _, tabs in pairs(applied) do
		tabs[tab_key(ctx.session_id, ev.window_id)] = nil
	end
	sync_all()
end)
rex.on("client_left", function(_, ev)
	applied[ev.client_id] = nil
end)
rex.on("terminal.program_status_changed", settle_bosses_pane)

assert(rex.exec({ "mkdir", "-p", state_dir }))
-- session.view refuses a session the script is not attached to, and --all attaches only once this file has run.
rex.after(0, sync_all)
