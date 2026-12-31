-- Usage: rex --timeout 40s do --all rex-mute-workers.lua
-- Mutes each worker tab once in each connected Rex app, when a program in the tab first reports a status, so a
-- blocked worker reaches Tyler through its lead. A tab that only runs a command is never muted. A hidden Rex app can
-- take 14 seconds to answer, more than Rex's usual limit of 10.
local chimes = { ["Bosses"] = true, ["Leads"] = true, ["Needs you"] = true }
local standing = {
	["Needs you"] = true,
	["Bosses"] = true,
	["Leads"] = true,
	["Projects"] = true,
	["Review"] = true,
	["Workers"] = true,
}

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

local automatic = {}

local function single_window(ctx)
	local view = rex.call("session.view", { session_id = ctx.session_id })
	for _, window in ipairs(view and view.windows or {}) do
		local blocks = blocks_of(window)
		if #blocks == 1 and blocks[1].block_id == ctx.block_id then
			return window
		end
	end
end

local function label_window(ctx, window, label)
	local result, err = rex.call("session.set_window_label", {
		session_id = ctx.session_id,
		window_id = window.window_id,
		label = label,
	})
	if err then
		rex.log("error", "labeling " .. window.window_id .. " failed: " .. tostring(err))
	end
	return result
end

local function name_project(ctx, owner)
	local process = rex.call("com.superlogical.terminal.process", {
		session_id = ctx.session_id,
		block_id = ctx.block_id,
	})
	local fg = process and process.foreground
	if not fg or not owner.pid or fg.pid ~= owner.pid or not fg.cwd or not process.home then
		return
	end
	if fg.name ~= "agy" and not (fg.name and fg.name:match("^agy%.%d+%.old$") and owner.name == "agy") then
		return
	end
	local root = process.home .. "/Code/"
	if fg.cwd:sub(1, #root) ~= root then
		return
	end
	local label = fg.cwd:match("([^/]+)$")
	if not label or #label > 128 or not label:match("^[%w_][%w_. -]*$") or label:sub(-1) == " " then
		return
	end
	label = label:gsub("^%l", string.upper)
	local window = single_window(ctx)
	if window and window.label == "Window " .. window.window_id:sub(-8) and label_window(ctx, window, label) then
		automatic[ctx.block_id] = { pid = fg.pid, window_id = window.window_id, label = label }
	end
end

rex.on("terminal.process_changed", function(ctx, ev)
	local current = automatic[ctx.block_id]
	if not current or not ev.foreground or not ev.foreground.pid or ev.foreground.pid == current.pid then
		return
	end
	for _, ancestor in ipairs(ev.ancestors or {}) do
		if ancestor.pid == current.pid then
			return
		end
	end
	automatic[ctx.block_id] = nil
	local window = single_window(ctx)
	if window and window.window_id == current.window_id and window.label == current.label then
		label_window(ctx, window, "")
	end
end)

rex.on("window_label_changed", function(_, ev)
	for block, current in pairs(automatic) do
		if current.window_id == ev.window_id and current.label ~= ev.label then
			automatic[block] = nil
		end
	end
end)

local function close_emptied_group(session_id)
	local held = rex.call("session.list_blocks", { session_id = session_id })
	if not held or #(held.blocks or {}) > 0 then
		return
	end
	local view = rex.call("session.view", { session_id = session_id })
	if not view or standing[view.label] then
		return
	end
	local _, err = rex.call("session.destroy", { session_id = session_id })
	if err then
		rex.log("error", "closing the emptied group " .. view.label .. " failed: " .. tostring(err))
	else
		rex.log("closed the emptied group " .. view.label)
	end
end

rex.on("block_closed", function(ctx, ev)
	automatic[ev.block_id] = nil
	close_emptied_group(ctx.session_id)
end)

rex.on("terminal.program_status_changed", function(ctx, ev)
	if ev.id == "" and ev.record.app == "antigravity" and ev.record.owner and not automatic[ctx.block_id] then
		name_project(ctx, ev.record.owner)
	end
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
