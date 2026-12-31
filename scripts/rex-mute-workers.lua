-- Usage: rex --timeout 40s do --all rex-mute-workers.lua
-- Mutes each worker tab once in each connected Rex app, when a program in the tab first reports a status, so a
-- blocked worker reaches Tyler through its lead. A tab that only runs a command is never muted. A hidden Rex app can
-- take 14 seconds to answer, more than Rex's usual limit of 10.
local chimes = { ["Bosses"] = true, ["Leads"] = true, ["Needs you"] = true }

local apps = {}
local settled = {}
local longest_wait = {}

local function is_connected(client)
	return client.connection_state == nil or client.connection_state == "connected"
end

local function remember_app(client)
	if not (client.info and client.info.kind == "app" and client.info.platform == "macos") then
		return
	end
	local app = apps[client.client_id] or { sessions = {} }
	app.name = client.info.label or client.client_id
	app.reachable = is_connected(client)
	for _, session_id in ipairs(client.session_ids or {}) do
		app.sessions[session_id] = true
	end
	apps[client.client_id] = app
end

local function tab_key(session_id, window_id)
	return session_id .. " " .. window_id
end

local function needs_mute(app, session_id, window_id)
	local tabs = settled[app.name]
	return app.reachable and app.sessions[session_id] and not (tabs and tabs[tab_key(session_id, window_id)])
end

local function mute(client_id, app, session_id, window_id)
	local asked_at = os.time()
	local _, err = rex.call("client.perform", {
		client_id = client_id,
		session_id = session_id,
		action = "client.tab.mute",
		args = { window_id = window_id, muted = true },
		timeout_ms = 30000,
	})
	longest_wait[app.name] = math.max(longest_wait[app.name] or 0, os.time() - asked_at)
	if err and not string.find(tostring(err), "window_not_found", 1, true) then
		app.reachable = false
	else
		settled[app.name] = settled[app.name] or {}
		settled[app.name][tab_key(session_id, window_id)] = true
	end
	if err then
		rex.log("error", "muting " .. window_id .. " in " .. app.name .. " failed: " .. tostring(err))
	else
		rex.log("muted " .. window_id .. " in " .. app.name)
	end
end

local function worker_windows(session_id)
	local view, err = rex.call("session.view", { session_id = session_id })
	if not view then
		rex.log("error", "session.view " .. session_id .. " failed: " .. tostring(err))
		return {}
	end
	return chimes[view.label] and {} or view.windows or {}
end

local function blocks_of(window)
	local blocks = {}
	for _, layer in ipairs(window.layers or {}) do
		for _, block in ipairs(layer.blocks or {}) do
			table.insert(blocks, block)
		end
	end
	return blocks
end

local function has_status(session_id, window)
	for _, block in ipairs(blocks_of(window)) do
		if block.creator_name == "com.superlogical.terminal" then
			local status = rex.call(
				"com.superlogical.terminal.program_status",
				{ session_id = session_id, block_id = block.block_id }
			)
			if status and status.records and #status.records > 0 then
				return true
			end
		end
	end
	return false
end

local function clients_slowest_last()
	local client_ids = {}
	for client_id in pairs(apps) do
		table.insert(client_ids, client_id)
	end
	table.sort(client_ids, function(one, other)
		return (longest_wait[apps[one].name] or 0) < (longest_wait[apps[other].name] or 0)
	end)
	return client_ids
end

local function mute_session(client_id, session_id)
	local app = apps[client_id]
	for _, window in ipairs(worker_windows(session_id)) do
		if needs_mute(app, session_id, window.window_id) and has_status(session_id, window) then
			mute(client_id, app, session_id, window.window_id)
		end
	end
end

rex.on("terminal.program_status_changed", function(ctx)
	for _, window in ipairs(worker_windows(ctx.session_id)) do
		for _, block in ipairs(blocks_of(window)) do
			if block.block_id == ctx.block_id then
				for _, client_id in ipairs(clients_slowest_last()) do
					local app = apps[client_id]
					if needs_mute(app, ctx.session_id, window.window_id) then
						mute(client_id, app, ctx.session_id, window.window_id)
					end
				end
			end
		end
	end
end)

rex.on("client_joined", function(_, ev)
	remember_app(ev.client)
end)
rex.on("client_changed", function(_, ev)
	remember_app(ev.client)
end)
rex.on("client_left", function(_, ev)
	apps[ev.client_id] = nil
end)
rex.on("client_connected", function(ctx, ev)
	if apps[ev.client_id] then
		apps[ev.client_id].sessions[ctx.session_id] = true
		mute_session(ev.client_id, ctx.session_id)
	end
end)
rex.on("client_disconnected", function(ctx, ev)
	if apps[ev.client_id] then
		apps[ev.client_id].sessions[ctx.session_id] = nil
	end
end)
rex.on("client_connection_changed", function(ctx, ev)
	if apps[ev.client_id] then
		apps[ev.client_id].reachable = is_connected(ev)
		mute_session(ev.client_id, ctx.session_id)
	end
end)
rex.on("window_closed", function(ctx, ev)
	for _, tabs in pairs(settled) do
		tabs[tab_key(ctx.session_id, ev.window_id)] = nil
	end
end)

-- session.view refuses a session the script is not attached to, and --all attaches only once this file has run.
rex.after(0, function()
	local listed, err = rex.call("client.list", {})
	if not listed then
		rex.log("error", "client.list failed: " .. tostring(err))
		return
	end
	for _, client in ipairs(listed.clients) do
		remember_app(client)
		for _, session_id in ipairs(apps[client.client_id] and client.session_ids or {}) do
			mute_session(client.client_id, session_id)
		end
	end
end)
