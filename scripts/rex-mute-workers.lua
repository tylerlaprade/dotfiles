-- Usage: rex do --all rex-mute-workers.lua
-- Mutes worker tabs in each connected Rex app so a blocked worker reaches Tyler through its lead.
local bosses = "Bosses"
local needs_you = "Needs you"

-- Rex stores a mute per session and window, so a tab moved to another session loses it.
local applied = {}
local unknown_windows = {}
local unreachable = {}

local function tab_key(session_id, window_id)
	return session_id .. " " .. window_id
end

local function clients_by_session()
	local listed, err = rex.call("client.list", {})
	if not listed then
		rex.log("error", "client.list failed: " .. tostring(err))
		return {}
	end
	local clients = {}
	for _, client in ipairs(listed.clients) do
		if
			client.connection_state == "connected"
			and client.info
			and client.info.kind == "app"
			and client.info.platform == "macos"
		then
			for _, session_id in ipairs(client.session_ids or {}) do
				clients[session_id] = clients[session_id] or {}
				table.insert(clients[session_id], client.client_id)
			end
		end
	end
	return clients
end

local function set_muted(client_id, session_id, window_id, muted)
	if unreachable[client_id] then
		return
	end
	applied[client_id] = applied[client_id] or {}
	local key = tab_key(session_id, window_id)
	if (applied[client_id][key] == true) == muted then
		return
	end
	unknown_windows[client_id] = unknown_windows[client_id] or {}
	if unknown_windows[client_id][key] then
		return
	end
	local _, err = rex.call("client.perform", {
		client_id = client_id,
		session_id = session_id,
		action = "client.tab.mute",
		args = { window_id = window_id, muted = muted },
	})
	if err then
		rex.log("error", "muting " .. window_id .. " in " .. client_id .. " failed: " .. tostring(err))
		if string.find(tostring(err), "window_not_found", 1, true) then
			unknown_windows[client_id][key] = { session_id = session_id, window_id = window_id }
		else
			unreachable[client_id] = true
		end
		return
	end
	applied[client_id][key] = muted
	rex.log((muted and "muted " or "unmuted ") .. window_id .. " in " .. client_id)
end

local function sync_all()
	for session_id, client_ids in pairs(clients_by_session()) do
		local view, err = rex.call("session.view", { session_id = session_id })
		if view then
			local muted = view.label ~= bosses and view.label ~= needs_you
			for _, window in ipairs(view.windows or {}) do
				for _, client_id in ipairs(client_ids) do
					set_muted(client_id, session_id, window.window_id, muted)
				end
			end
		else
			rex.log("error", "session.view " .. session_id .. " failed: " .. tostring(err))
		end
	end
end

local function window_known_to_clients(ctx, ev)
	for _, tabs in pairs(unknown_windows) do
		for key, tab in pairs(tabs) do
			if tab.session_id == ctx.session_id and (ev.window_id == nil or tab.window_id == ev.window_id) then
				tabs[key] = nil
			end
		end
	end
	sync_all()
end

local function client_returned(_, ev)
	unknown_windows[ev.client.client_id] = nil
	unreachable[ev.client.client_id] = nil
	sync_all()
end

rex.on("window_created", window_known_to_clients)
rex.on("block_created", window_known_to_clients)
rex.on("session_created", sync_all)
rex.on("session_label_changed", sync_all)
rex.on("client_joined", client_returned)
rex.on("client_changed", client_returned)
rex.on("window_closed", function(ctx, ev)
	for _, tabs in pairs(applied) do
		tabs[tab_key(ctx.session_id, ev.window_id)] = nil
	end
	for _, tabs in pairs(unknown_windows) do
		tabs[tab_key(ctx.session_id, ev.window_id)] = nil
	end
	sync_all()
end)
rex.on("client_left", function(_, ev)
	applied[ev.client_id] = nil
	unknown_windows[ev.client_id] = nil
	unreachable[ev.client_id] = nil
end)

-- session.view refuses a session the script is not attached to, and --all attaches only once this file has run.
rex.after(0, sync_all)
