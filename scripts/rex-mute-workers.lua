-- Usage: rex do --all rex-mute-workers.lua
-- Mutes worker tabs in each connected Rex app so a blocked worker reaches Tyler through its lead.
local bosses = "Bosses"
local needs_you = "Needs you"

-- Rex stores a mute per session and window, so a tab moved to another session loses it.
local applied = {}
local retried = {}
local sync_all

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
	applied[client_id] = applied[client_id] or {}
	local key = tab_key(session_id, window_id)
	if (applied[client_id][key] == true) == muted then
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
		local attempt = client_id .. " " .. key
		if not retried[attempt] then
			retried[attempt] = true
			rex.after(2, sync_all)
		end
		return
	end
	retried[client_id .. " " .. key] = nil
	applied[client_id][key] = muted
	rex.log((muted and "muted " or "unmuted ") .. window_id .. " in " .. client_id)
end

sync_all = function()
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

-- session.view refuses a session the script is not attached to, and --all attaches only once this file has run.
rex.after(0, sync_all)
