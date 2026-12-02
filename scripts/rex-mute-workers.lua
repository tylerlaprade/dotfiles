-- Usage: rex do --all rex-mute-workers.lua
-- Keeps every Rex tab outside the Rex session labeled Bosses muted in each connected Rex app, and the
-- Bosses tabs unmuted, so only the bosses play Rex's done, blocked and error sounds. Rex has no mute
-- per session, only per tab. The com.tylerlaprade.rex-mute-workers LaunchAgent keeps this running.
local bosses = "Bosses"

-- Rex stores a mute per session and window, so a tab moved to another session loses it.
local applied = {}

local function tab_key(session_id, window_id)
	return session_id .. " " .. window_id
end

local function app_clients()
	local listed, err = rex.call("client.list", {})
	if not listed then
		rex.log("error", "client.list failed: " .. tostring(err))
		return {}
	end
	local client_ids = {}
	for _, client in ipairs(listed.clients) do
		if client.info and client.info.kind == "app" then
			table.insert(client_ids, client.client_id)
		end
	end
	return client_ids
end

local function set_muted(client_id, session_id, window_id, muted)
	applied[client_id] = applied[client_id] or {}
	local key = tab_key(session_id, window_id)
	if applied[client_id][key] == muted then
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
		return
	end
	applied[client_id][key] = muted
	rex.log((muted and "muted " or "unmuted ") .. window_id .. " in " .. client_id)
end

local function sync_session(session_id, client_ids)
	local view, err = rex.call("session.view", { session_id = session_id })
	if not view then
		rex.log("error", "session.view " .. session_id .. " failed: " .. tostring(err))
		return
	end
	-- A session created or destroyed moments ago comes back with no windows field.
	for _, window in ipairs(view.windows or {}) do
		for _, client_id in ipairs(client_ids) do
			set_muted(client_id, session_id, window.window_id, view.label ~= bosses)
		end
	end
end

local function sync_all()
	local listed, err = rex.call("session.list", {})
	if not listed then
		rex.log("error", "session.list failed: " .. tostring(err))
		return
	end
	local client_ids = app_clients()
	for _, session in ipairs(listed.sessions) do
		sync_session(session.session_id, client_ids)
	end
end

-- Each event syncs every tab, so a mute an app refused, such as one sent before it was ready, is retried on the next.
rex.on("window_created", sync_all)
rex.on("session_created", sync_all)
rex.on("session_label_changed", sync_all)
rex.on("client_joined", sync_all)
rex.on("client_changed", sync_all)
rex.on("window_closed", function(ctx, ev)
	for _, tabs in pairs(applied) do
		tabs[tab_key(ctx.session_id, ev.window_id)] = nil
	end
end)
rex.on("client_left", function(_, ev)
	applied[ev.client_id] = nil
end)

-- session.view refuses a session the script is not attached to, and --all attaches only once this file has run.
rex.after(0, sync_all)
