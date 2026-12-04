-- Usage: rex do rex-bosses-chime.lua action=stop|resume, from rex-bosses-chime.sh, with Claude Code's hook input on
-- stdin and REX_BLOCK naming a pane in Rex's Bosses session.
-- Rex chimes when a tab reports done, blocked or failed, unless the tab is muted. A Bosses tab chimes for the done
-- that answers Tyler: the first done after his own input, typed or sent through Remote Control, even when background
-- work holds that done back past later turns. stop runs as the Stop hook, which Claude Code waits for before it
-- reports done. If the transcript shows that Tyler's input started the turn or was queued into it, the pane owes him
-- a chime (.pending) and its tab is unmuted; otherwise the tab is muted (.muted). resume runs as the PreToolUse hook of
-- AskUserQuestion and ExitPlanMode and unmutes a .muted tab before their dialog opens, so a question chimes.
-- PermissionRequest can't do that, because Claude Code opens the dialog while those hooks run.
-- rex-mute-workers.lua clears .pending once Rex hears the pane's done, error or idle. Nothing unmutes a tab between
-- turns: an unmute sent right after a muted done can reach the Rex app before the done does, and that done chimes.
local MESSAGE_PREFIX = '{"parentUuid"'
local TURN_START = '"turnOrigin":"'
local HUMAN_TURN_START = '"turnOrigin":"human"'
local COMPACT_SUMMARY = '"isCompactSummary":true'
local QUEUED_INPUT = '"type":"queued_command"'
local HUMAN_ORIGIN = '"origin":{"kind":"human"'
local CHUNK_BYTES = 1048576

local block_id = os.getenv("REX_BLOCK")
local mark_prefix = os.getenv("HOME") .. "/.local/state/agents/rex-bosses-chime/" .. block_id:gsub("^block:", "")
local pending_path = mark_prefix .. ".pending"
local muted_path = mark_prefix .. ".muted"

local function contains(text, needle)
	return string.find(text, needle, 1, true) ~= nil
end

local function exists(path)
	local file = io.open(path, "r")
	if file then
		file:close()
	end
	return file ~= nil
end

local function touch(path)
	assert(io.open(path, "w")):close()
end

-- Reads the transcript backward to the start of the turn that just ended. Turn starts carry Claude Code's own
-- turnOrigin. Several prompts that start a turn together sit next to each other, and Tyler's input during the turn is
-- a queued_command attachment with its origin. A compaction summary repeats an old turn's origin, so it is skipped.
local function turn_took_tylers_input(transcript_path)
	local file = assert(io.open(transcript_path, "rb"))
	local position = file:seek("end")
	local carry = ""
	local in_turn_start = false
	while position > 0 do
		local size = math.min(CHUNK_BYTES, position)
		position = position - size
		file:seek("set", position)
		local text = file:read(size) .. carry
		local body_start = 1
		if position > 0 then
			local first_line_end = string.find(text, "\n", 1, true) or #text
			carry = string.sub(text, 1, first_line_end)
			body_start = first_line_end + 1
		end
		local body = string.sub(text, body_start)
		if in_turn_start or contains(body, TURN_START) or contains(body, QUEUED_INPUT) then
			local line_starts = {}
			local cursor = 1
			while cursor <= #body do
				table.insert(line_starts, cursor)
				cursor = (string.find(body, "\n", cursor, true) or #body) + 1
			end
			for index = #line_starts, 1, -1 do
				local line = string.sub(body, line_starts[index], (line_starts[index + 1] or #body + 1) - 1)
				if string.sub(line, 1, #MESSAGE_PREFIX) == MESSAGE_PREFIX and not contains(line, COMPACT_SUMMARY) then
					if contains(line, TURN_START) then
						if contains(line, HUMAN_TURN_START) then
							file:close()
							return true
						end
						in_turn_start = true
					elseif in_turn_start then
						file:close()
						return false
					elseif contains(line, QUEUED_INPUT) and contains(line, HUMAN_ORIGIN) then
						file:close()
						return true
					end
				end
			end
		end
	end
	file:close()
	return false
end

local function set_tab_muted(muted)
	local view = assert(rex.session.view({}))
	local window_id
	for _, window in ipairs(view.windows or {}) do
		for _, layer in ipairs(window.layers or {}) do
			for _, block in ipairs(layer.blocks or {}) do
				if block.block_id == block_id then
					window_id = window.window_id
				end
			end
		end
	end
	assert(window_id, block_id .. " is in no window of " .. view.session_id)
	local listed = assert(rex.call("client.list", {}))
	for _, client in ipairs(listed.clients) do
		-- Rex for iOS doesn't offer client.tab.mute.
		if client.info and client.info.kind == "app" and client.info.platform == "macos" then
			assert(rex.call("client.perform", {
				client_id = client.client_id,
				session_id = view.session_id,
				action = "client.tab.mute",
				args = { window_id = window_id, muted = muted },
			}))
		end
	end
end

local action = rex.args.action
if action == "stop" then
	local input = rex.json.decode(io.read("*a"))
	if turn_took_tylers_input(input.transcript_path) then
		touch(pending_path)
	end
	local muted = not exists(pending_path)
	if muted and not exists(muted_path) then
		-- Marked first: a mute the app applies after the call times out is still undone later.
		touch(muted_path)
		set_tab_muted(true)
	elseif not muted and exists(muted_path) then
		set_tab_muted(false)
		os.remove(muted_path)
	end
elseif action == "resume" then
	if exists(muted_path) then
		set_tab_muted(false)
		os.remove(muted_path)
	end
else
	error("action must be stop or resume, not " .. tostring(action))
end
