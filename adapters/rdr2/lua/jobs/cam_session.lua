-- Interactive camera session, driven from outside (adapters/rdr2/session.py).
--
-- The outside tool writes session_in.txt in the captures folder:
--   seq=<n>
--   cmd=<command>
--   args=<space separated numbers or a name>
-- This job runs the command and writes session_out.txt with the same seq,
-- status=ok|error, message, and the current camera state.
--
-- Commands:
--   pose x y z pitch yaw fov    place the script camera (rotation order 2, degrees)
--   freeze                       photo-mode freeze (world and camera stop)
--   unfreeze
--   wait n                       let n ticks pass
--   capture stem                 save a frame through the add-on into this job's folder
--   shoot n stem                 wait n ticks, then capture
--   teleport x y z h [ticks]     move the player and wait for the scene to load
--   ground x y z                 height of the ground below a point
--   player_visible 0|1, clock h m, exposure ..., advance s [scale], project x y z
--   state                        only report the state
--   end                          finish the job
-- Every answer carries the rendered camera, the game timer, and health lines
-- (player_visible, pause_menu, player_heading, clock) for the per-shot checks.
return function(ctx)
	local IN = ctx.out_dir .. '\\session_in.txt'
	local OUT = ctx.out_dir .. '\\session_out.txt'
	local IDLE_TIMEOUT_S = tonumber(ctx.args.idle_s) or 300

	local function read_kv(path)
		local f = io.open(path, 'r')
		if not f then
			return nil
		end
		local text = f:read('*a')
		f:close()
		local kv = {}
		for k, v in text:gmatch('([%w_]+)=([^\r\n]*)') do
			kv[k] = v
		end
		return kv
	end

	-- The outside tool may hold the file open for reading; retry over a few ticks.
	local function write_atomic(path, text)
		local tmp = path .. '.tmp'
		local last_err
		for _ = 1, 60 do
			local f = io.open(tmp, 'w')
			if f then
				f:write(text)
				f:close()
				os.remove(path)
				local ok, err = os.rename(tmp, path)
				if ok then
					return
				end
				last_err = err
			end
			ctx.wait(1)
		end
		error('cannot write ' .. path .. ': ' .. tostring(last_err))
	end

	local ped = ctx.call('PLAYER', 'PLAYER_PED_ID')
	-- RedLua returns PLAYER_ID() typed as a Cam here ("Cam: 4354"), which every Player native
	-- rejects. A Player made with native.new holds 0, the single-player index; checked
	-- 2026-11-20 (lua/jobs/type_probe.lua): GET_PLAYER_PED of it is PLAYER_PED_ID().
	local pid = native.new('Player', 1)[0]
	local cam = nil
	local frozen = false
	local held = false -- player position frozen (hold, teleport, park)

	ctx.defer(function()
		if frozen then
			pcall(native.call, 'ANIMSCENE', '_REQUEST_PHOTO_MODE_DEFREEZE')
		end
		if cam then
			native.call('CAM', 'RENDER_SCRIPT_CAMS', false, false, 0, true, false, 0)
			native.call('CAM', 'SET_CAM_ACTIVE', cam, false)
			native.call('CAM', 'DESTROY_CAM', cam, false)
		end
		os.remove(IN)
	end)

	-- Zone name hashes at a point, for a readable place title (adapters/rdr2/zones.py):
	-- written label, printed label, town, water body, district, state.
	local function zone_line(x, y, z)
		local out = {}
		for _, ty in ipairs({ 12, 11, 1, 'water', 10, 0 }) do
			local ok, h
			if ty == 'water' then
				ok, h = ctx.try('ZONE', '_GET_WATER_MAP_ZONE_AT_COORDS', x, y, z)
			else
				ok, h = ctx.try('ZONE', '_GET_MAP_ZONE_AT_COORDS', x, y, z, ty)
			end
			out[#out + 1] = ok and tostring(h or 0) or '0'
		end
		return 'zones=' .. table.concat(out, ' ')
	end

	local function state_lines()
		local p = ctx.call('ENTITY', 'GET_ENTITY_COORDS', ped, true, true)
		local c = ctx.call('CAM', 'GET_FINAL_RENDERED_CAM_COORD')
		local r = ctx.call('CAM', 'GET_FINAL_RENDERED_CAM_ROT', 2)
		local fov = ctx.call('CAM', 'GET_FINAL_RENDERED_CAM_FOV')
		local lines = {
			string.format('player=%.9g %.9g %.9g', p.x, p.y, p.z),
			string.format('rendered_pos=%.9g %.9g %.9g', c.x, c.y, c.z),
			string.format('rendered_rot=%.9g %.9g %.9g', r.x, r.y, r.z),
			string.format('rendered_fov=%.9g', fov),
			'frozen=' .. (frozen and '1' or '0'),
			'game_timer=' .. tostring(ctx.call('MISC', 'GET_GAME_TIMER')),
		}
		-- Health, for the per-shot checks: these must not end the session if one fails.
		local okh, heading = ctx.try('ENTITY', 'GET_ENTITY_HEADING', ped)
		if okh then
			lines[#lines + 1] = string.format('player_heading=%.9g', heading)
		end
		local okv, visible = ctx.try('ENTITY', 'IS_ENTITY_VISIBLE', ped)
		if okv then
			lines[#lines + 1] = 'player_visible=' .. (visible and '1' or '0')
		end
		local okp, paused = ctx.try('HUD', 'IS_PAUSE_MENU_ACTIVE')
		if okp then
			lines[#lines + 1] = 'pause_menu=' .. (paused and '1' or '0')
		end
		lines[#lines + 1] = zone_line(p.x, p.y, p.z)
		local okc, hh = ctx.try('CLOCK', 'GET_CLOCK_HOURS')
		local okm, mm = ctx.try('CLOCK', 'GET_CLOCK_MINUTES')
		if okc and okm then
			lines[#lines + 1] = string.format('clock=%02d:%02d', hh, mm)
		end
		if cam then
			local sc = ctx.call('CAM', 'GET_CAM_COORD', cam)
			lines[#lines + 1] = string.format('script_cam_pos=%.9g %.9g %.9g', sc.x, sc.y, sc.z)
		end
		return lines
	end

	local function respond(seq, status, message, extra)
		local lines = { 'seq=' .. tostring(seq), 'status=' .. status, 'message=' .. (message or '') }
		for _, l in ipairs(extra or {}) do
			lines[#lines + 1] = l
		end
		for _, l in ipairs(state_lines()) do
			lines[#lines + 1] = l
		end
		write_atomic(OUT, table.concat(lines, '\n') .. '\n')
	end

	local function numbers(s)
		local out = {}
		for n in (s or ''):gmatch('[^%s]+') do
			out[#out + 1] = tonumber(n)
		end
		return out
	end

	local handlers = {}

	function handlers.pose(args)
		local a = numbers(args)
		if #a < 6 then
			error('pose needs x y z pitch yaw fov')
		end
		if not cam then
			cam = ctx.call('CAM', 'CREATE_CAM', 'DEFAULT_SCRIPTED_CAMERA', true)
			ctx.call('CAM', 'SET_CAM_COORD', cam, a[1], a[2], a[3])
			ctx.call('CAM', 'SET_CAM_ROT', cam, a[4], 0.0, a[5], 2)
			ctx.call('CAM', 'SET_CAM_FOV', cam, a[6])
			ctx.call('CAM', 'SET_CAM_ACTIVE', cam, true)
			ctx.call('CAM', 'RENDER_SCRIPT_CAMS', true, false, 0, true, false, 0)
		else
			ctx.call('CAM', 'SET_CAM_COORD', cam, a[1], a[2], a[3])
			ctx.call('CAM', 'SET_CAM_ROT', cam, a[4], 0.0, a[5], 2)
			ctx.call('CAM', 'SET_CAM_FOV', cam, a[6])
		end
	end

	function handlers.freeze()
		ctx.call('ANIMSCENE', '_REQUEST_PHOTO_MODE_FREEZE')
		frozen = true
	end

	-- A time step (advance) runs the world at a reduced time scale; back to normal speed here
	-- and when the session ends, or the game is left in slow motion.
	function handlers.unfreeze()
		ctx.call('ANIMSCENE', '_REQUEST_PHOTO_MODE_DEFREEZE')
		ctx.call('MISC', 'SET_TIME_SCALE', 1.0)
		frozen = false
	end
	ctx.defer(function() pcall(native.call, 'MISC', 'SET_TIME_SCALE', 1.0) end)

	-- obstacles x y z radius: every ped (people, animals; not the player) and vehicle within
	-- radius, one answer line each:  o<n>=<kind>|<mission 0/1>|<min x y z>|<max x y z>|<fwd x y>
	-- min/max: the entity's world-axis-aligned box (_GET_ENTITY_WORLD_POSITION_OF_DIMENSIONS;
	-- GET_MODEL_DIMENSIONS returns zeros here); fwd: its heading, for recovering the oriented box.
	-- The entities are kept for `remove` until the next obstacles call.
	-- the entities `keep` made the session's own (by their handle's text), given back by release_kept
	-- (`keep release`, the session's end). obstacles and remove treat them as the session's own, not a
	-- game script's: a kept person in a camera may be deleted, as before the keep.
	local kept, kept_n = {}, 0
	local function release_kept()
		for _, e in pairs(kept) do
			local ref = native.new('Entity', 1)
			ref[0] = e
			pcall(native.call, 'ENTITY', 'SET_ENTITY_AS_NO_LONGER_NEEDED', ref)
		end
		local n = kept_n
		kept, kept_n = {}, 0
		return n
	end
	ctx.defer(release_kept)
	local function is_kept(e)
		if kept_n == 0 or not e then
			return false
		end
		for _, n in ipairs({ 'GET_PED_INDEX_FROM_ENTITY_INDEX', 'GET_VEHICLE_INDEX_FROM_ENTITY_INDEX' }) do
			local ok, v = ctx.try('ENTITY', n, e)
			if ok and v and kept[tostring(v)] then
				return true, tostring(v)
			end
		end
		return false
	end

	local listed = {}
	local obs_pool = nil
	local function v3s(v) return string.format('%.3f %.3f %.3f', v[0].x, v[0].y, v[0].z) end
	function handlers.obstacles(args)
		local a = numbers(args)
		local r2 = (a[4] or 30) ^ 2
		-- One pool per kind: a listed entity is a slot of its pool, and refilling one shared pool with
		-- the vehicles overwrote the people's slots before `remove` used them (found in GTA V,
		-- 2026-11-21: people in cameras were never deleted when vehicles were near).
		obs_pool = obs_pool or { peds = native.new('Entity', 2048), vehicles = native.new('Entity', 2048) }
		listed = {}
		local out = {}
		local mn, mx = native.new('Vector3', 1), native.new('Vector3', 1)
		local vr, vf, vu, vp = native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1), native.new('Vector3', 1)
		for _, kind in ipairs({ 'peds', 'vehicles' }) do
			local pool = obs_pool[kind]
			local n = kind == 'peds' and native.allpeds(pool) or native.allvehicles(pool)
			for i = 0, n - 1 do
				local e = pool[i]
				local skip = kind == 'peds' and select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e))
				local okp, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
				if not skip and okp and p and (p.x - a[1]) ^ 2 + (p.y - a[2]) ^ 2 + (p.z - a[3]) ^ 2 <= r2 then
					local okd = ctx.try('ENTITY', '_GET_ENTITY_WORLD_POSITION_OF_DIMENSIONS', e, mn, mx)
					local okm = ctx.try('ENTITY', 'GET_ENTITY_MATRIX', e, vr, vf, vu, vp)
					if okd and okm then
						local label = 'vehicle'
						if kind == 'peds' then
							label = select(2, ctx.try('PED', 'IS_PED_HUMAN', e)) and 'human' or 'animal'
						end
						local mission = select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e)) and not is_kept(e)
						listed[#listed + 1] = { e = e, kind = label }
						out[#out + 1] = string.format('o%d=%s|%d|%s|%s|%.4f %.4f', #listed, label, mission and 1 or 0,
							v3s(mn), v3s(mx), vf[0].x, vf[0].y)
					end
				end
			end
		end
		out[#out + 1] = 'obstacle_count=' .. #listed
		return out
	end

	-- remove n n ...: delete listed obstacles with what belongs to them (rider and mount, vehicle
	-- occupants and draft horses). Entities a game script owns (mission entities) are never
	-- deleted; answer lines removed=<count of entities gone>, skipped=<n,n,...> (the listed numbers
	-- kept: a game script's, the player's, or something still there after DELETE_ENTITY), why<n>=...
	-- (A deleted vehicle is still listed by the pool for a frame: look again after a few frames.)
	local function linked(e, kind, acc, seen)
		if not e or seen[tostring(e)] then
			return
		end
		local ok_exists, exists = ctx.try('ENTITY', 'DOES_ENTITY_EXIST', e)
		if not ok_exists or not exists then
			return
		end
		seen[tostring(e)] = true
		acc[#acc + 1] = e
		if kind == 'vehicle' then
			for seat = -1, 6 do
				local ok, occ = ctx.try('VEHICLE', 'GET_PED_IN_VEHICLE_SEAT', e, seat)
				if ok and occ then linked(occ, 'ped', acc, seen) end
			end
			for h = 0, 5 do
				local ok, horse = ctx.try('VEHICLE', '_GET_PED_IN_DRAFT_HARNESS', e, h)
				if ok and horse then linked(horse, 'ped', acc, seen) end
			end
		else
			if select(2, ctx.try('PED', 'IS_PED_ON_MOUNT', e)) then
				linked(select(2, ctx.try('PED', 'GET_MOUNT', e)), 'ped', acc, seen)
			end
			local okr, rider = ctx.try('PED', '_GET_RIDER_OF_MOUNT', e, false)
			if okr and rider then linked(rider, 'ped', acc, seen) end
			if select(2, ctx.try('PED', 'IS_PED_IN_ANY_VEHICLE', e, false)) then
				linked(select(2, ctx.try('PED', 'GET_VEHICLE_PED_IS_IN', e, false)), 'vehicle', acc, seen)
			end
			local okv, draft = ctx.try('PED', '_GET_VEHICLE_DRAFT_HORSE_IS_ATTACHED_TO', e)
			if okv and draft then linked(draft, 'vehicle', acc, seen) end
		end
	end
	function handlers.remove(args)
		local removed, skipped, why = 0, {}, {}
		for _, n in ipairs(numbers(args)) do
			local item = listed[n]
			if item then
				local group, seen = {}, {}
				linked(item.e, item.kind == 'vehicle' and 'vehicle' or 'ped', group, seen)
				local owned, reasons = false, {}
				-- a group whose vehicle the session keeps is the session's own, the team the game harnessed to it
				-- included (mission entities of ours, not kept: a crowd wagon's horses, Saint Denis 2026-12-07);
				-- keep never takes a vehicle a game script owns
				local ours = false
				for _, e in ipairs(group) do
					if select(2, ctx.try('ENTITY', 'IS_ENTITY_A_VEHICLE', e)) and is_kept(e) then ours = true end
				end
				for _, e in ipairs(group) do
					if not ours and select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e)) and e ~= ped and not is_kept(e) then
						owned = true
						local _, v = ctx.try('ENTITY', 'GET_PED_INDEX_FROM_ENTITY_INDEX', e)
						reasons[#reasons + 1] = 'script:' .. tostring(e) .. '/' .. tostring(v)
					end
				end
				-- never the player, and never a group containing a script-owned entity
				-- (asked of people only: GTA V's IS_PED_A_PLAYER answered yes for a car, 2026-12-07)
				for _, e in ipairs(group) do
					if select(2, ctx.try('ENTITY', 'IS_ENTITY_A_PED', e)) and select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e)) then
						owned = true
						reasons[#reasons + 1] = 'player:' .. tostring(e)
					end
				end
				if owned then
					skipped[#skipped + 1] = tostring(n)
					why[#why + 1] = string.format('why%d=%d in group: %s', n, #group, table.concat(reasons, ' '))
				else
					-- counted only when it is gone: a vehicle whose SET_ENTITY_AS_MISSION_ENTITY does not take
					-- stays (Saint Denis, 2026-12-07); then the group is skipped (`left:`), so a camera inside it
					-- retakes instead of going on
					local left = {}
					for _, e in ipairs(group) do
						local was_kept, key = is_kept(e)
						ctx.try('ENTITY', 'SET_ENTITY_AS_MISSION_ENTITY', e, true, true)
						local ref = native.new('Entity', 1)
						ref[0] = e
						ctx.try('ENTITY', 'DELETE_ENTITY', ref)
						if select(2, ctx.try('ENTITY', 'DOES_ENTITY_EXIST', e)) then
							local _, m = ctx.try('ENTITY', 'GET_ENTITY_MODEL', e)
							local _, mi = ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e)
							left[#left + 1] = string.format('left:%s/%s/mission=%s', tostring(e), tostring(m), tostring(mi))
						else
							if was_kept then
								kept[key] = nil   -- deleted: nothing to give back
							end
							removed = removed + 1
						end
					end
					if #left > 0 then
						skipped[#skipped + 1] = tostring(n)
						why[#why + 1] = string.format('why%d=%d in group: %s', n, #group, table.concat(left, ' '))
					end
				end
			end
		end
		local out = { 'removed=' .. removed, 'skipped=' .. table.concat(skipped, ',') }
		for _, w in ipairs(why) do out[#out + 1] = w end
		return out
	end

	-- raycast [flags] [per_tick]: line probes for the scene around a location. Reads rays_in.txt in
	-- the exchange folder, one ray per line "x1 y1 z1 x2 y2 z2"; writes rays_out.txt, one line per
	-- ray, "1 x y z nx ny nz" (hit point, surface normal) or "0". flags: what the rays stop at
	-- (default 1|16|64|256: map collision, objects, glass, foliage; not people, animals or
	-- vehicles, which the obstacle check handles). per_tick rays between yields, so the game runs.
	function handlers.raycast(args)
		local a0 = numbers(args)
		local flags = math.floor(a0[1] or 337)
		local per_tick = math.floor(a0[2] or 400)
		local inp, outp = ctx.out_dir .. '\\rays_in.txt', ctx.out_dir .. '\\rays_out.txt'
		local fin = assert(io.open(inp, 'r'))
		local fout = assert(io.open(outp .. '.tmp', 'w'))
		local hit, endc, norm, ent = native.new('BOOL', 1), native.new('Vector3', 1), native.new('Vector3', 1), native.new('Entity', 1)
		local n, nhit, t0 = 0, 0, os.clock()
		for line in fin:lines() do
			local a = numbers(line)
			if #a >= 6 then
				-- RedLua keeps one Lua object per handle number, whatever the handle is of: a shape test
				-- whose number is that of the session's camera comes back as that Cam object, and asking
				-- for its result fails ("ScrHandle expected, got Cam": every take after the first failed
				-- so, 2026-11-23). The next test gets another number, so the ray is tried again.
				local status, asked
				for _ = 1, 8 do
					local h = native.call('SHAPETEST', 'START_EXPENSIVE_SYNCHRONOUS_SHAPE_TEST_LOS_PROBE',
						a[1], a[2], a[3], a[4], a[5], a[6], flags, ped, 7)
					asked, status = pcall(native.call, 'SHAPETEST', 'GET_SHAPE_TEST_RESULT', h, hit, endc, norm, ent)
					if asked then break end
				end
				if not asked then error(status, 0) end
				-- The BOOL* hit reads back 0 through RedLua (probed 2026-11-20); a hit is an end point
				-- on this ray instead (which also rejects a stale point from an earlier ray).
				local dx, dy, dz = a[4] - a[1], a[5] - a[2], a[6] - a[3]
				local ex, ey, ez = endc[0].x - a[1], endc[0].y - a[2], endc[0].z - a[3]
				local len2 = dx * dx + dy * dy + dz * dz
				local t = len2 > 0 and (ex * dx + ey * dy + ez * dz) / len2 or -1
				local px, py, pz = ex - t * dx, ey - t * dy, ez - t * dz
				local on_ray = t >= 0 and t <= 1.0001 and (px * px + py * py + pz * pz) < 0.0025
				if status == 2 and on_ray and (endc[0].x ~= 0 or endc[0].y ~= 0 or endc[0].z ~= 0) then
					fout:write(string.format('1 %.4f %.4f %.4f %.4f %.4f %.4f\n', endc[0].x, endc[0].y, endc[0].z,
						norm[0].x, norm[0].y, norm[0].z))
					nhit = nhit + 1
				else
					fout:write('0\n')
				end
				n = n + 1
				if n % per_tick == 0 then
					ctx.wait(1)
				end
			end
		end
		fin:close()
		fout:close()
		os.remove(outp)
		os.rename(outp .. '.tmp', outp)
		return { 'rays=' .. n, 'hits=' .. nhit, string.format('cpu_s=%.2f', os.clock() - t0) }
	end

	-- population x y z: people and vehicles near a point, within 15, 30 and 60 m
	-- (answer lines peds=<total> <15> <30> <60>, vehicles=...; the player is not counted)
	local pool = nil
	function handlers.population(args)
		local a = numbers(args)
		pool = pool or native.new('Entity', 2048)
		local out = {}
		for _, kind in ipairs({ 'peds', 'vehicles' }) do
			local n = kind == 'peds' and native.allpeds(pool) or native.allvehicles(pool)
			local c = { 0, 0, 0 }
			for i = 0, n - 1 do
				local e = pool[i]
				local is_player = kind == 'peds' and select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e))
				if not is_player then
					local okp, p = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
					if okp and p then
						local d = math.sqrt((p.x - a[1]) ^ 2 + (p.y - a[2]) ^ 2 + (p.z - a[3]) ^ 2)
						for k, r in ipairs({ 15, 30, 60 }) do
							if d <= r then
								c[k] = c[k] + 1
							end
						end
					end
				end
			end
			out[#out + 1] = string.format('%s=%d %d %d %d', kind, n, c[1], c[2], c[3])
		end
		return out
	end

	-- keep x y z radius [wander]: every ambient person, animal and vehicle within radius becomes the
	-- session's own (a mission entity), so the game's population system cannot take it away while the
	-- world steps; `keep release` gives them back to the game (so does the session's end). A person
	-- made the session's own stops walking (as in GTA V, gtave-025); wander 1 sends those who were
	-- walking (over 0.5 m/s, on foot) off again with TASK_WANDER_STANDARD. Answer lines kept_people,
	-- kept_animals, kept_vehicles, owned (script-owned already, left alone), walking, wandering.
	-- density 0|1: 0 holds the game's ambient and scenario density multipliers at 0 on every frame
	-- (nobody new spawns), 1 lets them be. Why: RDR2's population removed and added people 30-45 m out
	-- while takes stepped (Saint Denis street wagons, 2026-12-05: a woman gone at clip frame 65 in four
	-- cameras; 0-3 people in or out inside 40 m in each take with a whole obstacle list). GTA V's
	-- session has the same pair (adapters/gtav: keep, density).
	local keep_pool = nil
	function handlers.keep(args)
		if tostring(args or ''):match('^%s*release') then
			return { 'released=' .. release_kept() }
		end
		local a = numbers(args)
		local r2 = (a[4] or 150) ^ 2
		keep_pool = keep_pool or native.new('Entity', 2048)
		local wander = (a[5] or 0) ~= 0
		local c = { human = 0, animal = 0, vehicle = 0 }
		local owned, walking, wandering = 0, 0, 0
		for _, kind in ipairs({ 'peds', 'vehicles' }) do
			local count = kind == 'peds' and native.allpeds(keep_pool) or native.allvehicles(keep_pool)
			for i = 0, count - 1 do
				-- a pool element is its slot (the next call overwrites it): the index natives give the
				-- entity's own handle, kept until the release
				local okv, e
				if kind == 'peds' then
					okv, e = ctx.try('ENTITY', 'GET_PED_INDEX_FROM_ENTITY_INDEX', keep_pool[i])
				else
					okv, e = ctx.try('ENTITY', 'GET_VEHICLE_INDEX_FROM_ENTITY_INDEX', keep_pool[i])
				end
				local player = okv and kind == 'peds' and (e == ped or select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e)))
				if okv and e and not player and not kept[tostring(e)] then
					local okp, q = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
					if okp and q and (q.x - a[1]) ^ 2 + (q.y - a[2]) ^ 2 + (q.z - a[3]) ^ 2 <= r2 then
						if select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e)) then
							owned = owned + 1
						elseif ctx.try('ENTITY', 'SET_ENTITY_AS_MISSION_ENTITY', e, true, true) then
							kept[tostring(e)] = e
							kept_n = kept_n + 1
							local label = 'vehicle'
							if kind == 'peds' then
								label = select(2, ctx.try('PED', 'IS_PED_HUMAN', e)) and 'human' or 'animal'
								if (select(2, ctx.try('ENTITY', 'GET_ENTITY_SPEED', e)) or 0) > 0.5
									and not select(2, ctx.try('PED', 'IS_PED_IN_ANY_VEHICLE', e, false))
									and not select(2, ctx.try('PED', 'IS_PED_ON_MOUNT', e)) then
									walking = walking + 1
									if wander and ctx.try('TASK', 'TASK_WANDER_STANDARD', e, 10.0, 10) then
										wandering = wandering + 1
									end
								end
							end
							c[label] = c[label] + 1
						end
					end
				end
			end
		end
		local sample = next(kept)
		return { 'kept_sample=' .. tostring(sample), 'kept_people=' .. c.human, 'kept_animals=' .. c.animal, 'kept_vehicles=' .. c.vehicle,
			'owned=' .. owned, 'walking=' .. walking, 'wandering=' .. wandering, 'kept_total=' .. kept_n }
	end

	local pop_hold = false
	local PED_DENSITY = { '_SET_AMBIENT_PED_DENSITY_MULTIPLIER_THIS_FRAME', 'SET_SCENARIO_PED_DENSITY_MULTIPLIER_THIS_FRAME',
		'_SET_AMBIENT_HUMAN_DENSITY_MULTIPLIER_THIS_FRAME', '_SET_AMBIENT_ANIMAL_DENSITY_MULTIPLIER_THIS_FRAME',
		'_SET_SCENARIO_HUMAN_DENSITY_MULTIPLIER_THIS_FRAME', '_SET_SCENARIO_ANIMAL_DENSITY_MULTIPLIER_THIS_FRAME' }
	local VEHICLE_DENSITY = { 'SET_VEHICLE_DENSITY_MULTIPLIER_THIS_FRAME', 'SET_RANDOM_VEHICLE_DENSITY_MULTIPLIER_THIS_FRAME',
		'SET_PARKED_VEHICLE_DENSITY_MULTIPLIER_THIS_FRAME' }
	local function hold_population()
		for _, n in ipairs(PED_DENSITY) do pcall(native.call, 'PED', n, 0.0) end
		for _, n in ipairs(VEHICLE_DENSITY) do pcall(native.call, 'VEHICLE', n, 0.0) end
	end
	function handlers.density(args)
		pop_hold = (numbers(args)[1] or 1) == 0
		if pop_hold then
			hold_population()
		end
		return { 'density_held=' .. (pop_hold and '1' or '0') }
	end

	function handlers.wait(args)
		ctx.wait(math.max(1, math.floor(numbers(args)[1] or 1)))
	end

	function handlers.capture(args)
		local ack = ctx.capture(args)
		return { 'width=' .. tostring(ack.width), 'height=' .. tostring(ack.height),
			'file=' .. ctx.job_dir .. '\\' .. args .. '.bmp' }
	end

	function handlers.state() end

	-- eval: runs eval_in.lua from the exchange folder in this session: a chunk that returns
	-- function(ctx, native); what that returns (a value, or a list of values) comes back as lines
	-- r1=, r2=, ... The agent's way to try natives in a running session
	-- (python -m adapters.common.redlua_eval --game <game> "<lua>").
	function handlers.eval()
		local chunk, err = loadfile(ctx.out_dir .. '\\eval_in.lua')
		if not chunk then
			error('eval: ' .. tostring(err))
		end
		local out = chunk()(ctx, native)
		if type(out) ~= 'table' then
			out = { out }
		end
		local lines = {}
		for i, v in ipairs(out) do
			lines[#lines + 1] = 'r' .. i .. '=' .. tostring(v)
		end
		return lines
	end

	-- clock h m: set the time of day.
	function handlers.clock(args)
		local a = numbers(args)
		ctx.call('CLOCK', 'SET_CLOCK_TIME', math.floor(a[1] or 12), math.floor(a[2] or 0), 0)
		return { string.format('clock=%02d:%02d', ctx.call('CLOCK', 'GET_CLOCK_HOURS'), ctx.call('CLOCK', 'GET_CLOCK_MINUTES')) }
	end

	-- clockrate [ms]: how many milliseconds of the world's time make a game minute. The game's own
	-- is 2000, a clock 30 times real time: each 1/30 s step of a take then moved the sky and its
	-- light by a whole second, and frames drifted 3-9% over 30 clip frames (Saint Denis,
	-- 2026-11-24). Takes run at 60000, real time; the rate found first is given back when the
	-- session ends (the adapter gives it back when a take ends).
	local clock_rate0 = nil
	ctx.defer(function()
		if clock_rate0 then
			pcall(native.call, 'CLOCK', '_SET_MILLISECONDS_PER_GAME_MINUTE', clock_rate0)
		end
	end)
	function handlers.clockrate(args)
		local v = numbers(args)[1]
		if v then
			clock_rate0 = clock_rate0 or ctx.call('CLOCK', 'GET_MILLISECONDS_PER_GAME_MINUTE')
			ctx.call('CLOCK', '_SET_MILLISECONDS_PER_GAME_MINUTE', math.floor(v))
		end
		return { 'clock_ms_per_minute=' .. tostring(ctx.call('CLOCK', 'GET_MILLISECONDS_PER_GAME_MINUTE')) }
	end

	-- A Hash argument as a RedLua object: RedLua turns a plain Lua number into a float before the
	-- int a Hash parameter takes, which rounds any hash above 2^24 (nearly all of them) to another
	-- value, so the game silently ignores the call (RedLua 0.6.4, src/native/call.hpp; found
	-- 2026-11-20: SET_WEATHER_TYPE did nothing, IS_MODEL_VALID said a real model did not exist).
	-- An object's value is pushed as is.
	local function hash_arg(v)
		local o = native.new('Hash', 1)
		o[0] = v
		return o
	end

	-- crowd x y z radius walkers riders wagons [sample_radius]: more of what moves in this place, of the
	-- kinds the place has: the models are taken from the ambient people within sample_radius (150 m) who
	-- walk, ride or drive a wagon, never chosen by us (Nathan, 2026-12-07: the first 15 captures were
	-- sparse in moving things; add people and moving things within plausibility). Walkers are placed on the
	-- walkable navigation mesh 0.4 radius to radius from (x, y), 2 m apart, and walk across the place to a
	-- point on the mesh on the far side (then stand); riders on their horses on road nodes within 2.5 radius,
	-- and wander; wagons with their draft animals on the nearest road nodes, driven on. All of them become
	-- the session's own like `keep`'s (obstacles and remove may delete them, a wagon with its team; given
	-- back at the session's end). Answer lines crowd_walkers, crowd_riders, crowd_wagons (placed),
	-- kinds=<walker rider wagon models found>, off_mesh (spots not found), crossing (walkers sent across).
	local crowd_pool = nil
	local function own(e)
		kept[tostring(e)] = e
		kept_n = kept_n + 1
	end
	local function load_model(m)
		ctx.try('STREAMING', 'REQUEST_MODEL', hash_arg(m), false)
		for _ = 1, 120 do
			if select(2, ctx.try('STREAMING', 'HAS_MODEL_LOADED', hash_arg(m))) then return true end
			ctx.wait(1)
		end
		return false
	end
	local function new_ped(m, x, y, z, heading)
		local ok, p = ctx.try('PED', 'CREATE_PED', hash_arg(m), x, y, z, heading, false, false, false, false)
		if not ok or not p then return nil end
		-- without an outfit an RDR2 person or horse is drawn as nothing
		ctx.try('PED', '_SET_RANDOM_OUTFIT_VARIATION', p, true)
		own(p)
		return p
	end
	function handlers.crowd(args)
		local a = numbers(args)
		local x, y, z, r = a[1], a[2], a[3], a[4] or 20
		local n_walk, n_ride, n_wagon = math.floor(a[5] or 0), math.floor(a[6] or 0), math.floor(a[7] or 0)
		local s2 = (a[8] or 150) ^ 2
		crowd_pool = crowd_pool or native.new('Entity', 2048)
		local walkers, riders, wagons = {}, {}, {}
		local count = native.allpeds(crowd_pool)
		for i = 0, count - 1 do
			local okv, e = ctx.try('ENTITY', 'GET_PED_INDEX_FROM_ENTITY_INDEX', crowd_pool[i])
			if okv and e and e ~= ped and not select(2, ctx.try('PED', 'IS_PED_A_PLAYER', e))
				and select(2, ctx.try('PED', 'IS_PED_HUMAN', e)) then
				local okp, q = ctx.try('ENTITY', 'GET_ENTITY_COORDS', e, true, true)
				local okm, m = ctx.try('ENTITY', 'GET_ENTITY_MODEL', e)
				if okp and q and okm and m and (q.x - x) ^ 2 + (q.y - y) ^ 2 + (q.z - z) ^ 2 <= s2
					and (kept[tostring(e)] or not select(2, ctx.try('ENTITY', 'IS_ENTITY_A_MISSION_ENTITY', e))) then
					if select(2, ctx.try('PED', 'IS_PED_ON_MOUNT', e)) then
						local okh, horse = ctx.try('PED', 'GET_MOUNT', e)
						local okhm, hm = false, nil
						if okh and horse then okhm, hm = ctx.try('ENTITY', 'GET_ENTITY_MODEL', horse) end
						if okhm and hm then riders[#riders + 1] = { m, hm } end
					elseif select(2, ctx.try('PED', 'IS_PED_IN_ANY_VEHICLE', e, false)) then
						local okw, veh = ctx.try('PED', 'GET_VEHICLE_PED_IS_IN', e, false)
						local okd, driver = false, nil
						if okw and veh then okd, driver = ctx.try('VEHICLE', 'GET_PED_IN_VEHICLE_SEAT', veh, -1) end
						if okd and driver and tostring(driver) == tostring(e) then
							local okwm, wm = ctx.try('ENTITY', 'GET_ENTITY_MODEL', veh)
							if okwm and wm and select(2, ctx.try('VEHICLE', '_IS_THIS_MODEL_A_DRAFT_VEHICLE', hash_arg(wm))) then
								wagons[#wagons + 1] = { wm, m }
							end
						end
					elseif (select(2, ctx.try('ENTITY', 'GET_ENTITY_SPEED', e)) or 0) > 0.5 then
						walkers[#walkers + 1] = m
					end
				end
			end
		end
		local gz, safe = native.new('float', 1), native.new('Vector3', 1)
		local placed, off = {}, 0
		-- a spot on the walkable mesh, 3 m to radius out, 2 m from every spot used so far
		local function spot(i, n, rmin, rmax)
			for try = 1, 6 do
				local ang = 2 * math.pi * (i + math.random()) / math.max(n, 1) + (try - 1) * 0.9
				local d = rmin + (rmax - rmin) * math.random()
				local px, py, pz = x + d * math.cos(ang), y + d * math.sin(ang), z
				if ctx.call('MISC', 'GET_GROUND_Z_FOR_3D_COORD', px, py, z + 3.0, gz, false) then pz = gz[0] end
				-- onGround false: with true RDR2 finds nothing (Saint Denis, 2026-12-07); the point comes back at
				-- a person's centre height, about 0.75 m above the ground
				local oks, found = ctx.try('PATHFIND', 'GET_SAFE_COORD_FOR_PED', px, py, pz + 1.0, false, safe, 8)
				if oks and found and ((safe[0].x - x) ^ 2 + (safe[0].y - y) ^ 2) <= rmax * rmax and math.abs(safe[0].z - z) < 6.0 then
					local clear = true
					for _, q in ipairs(placed) do
						if (q[1] - safe[0].x) ^ 2 + (q[2] - safe[0].y) ^ 2 < 4.0 then clear = false end
					end
					if clear then
						placed[#placed + 1] = { safe[0].x, safe[0].y }
						return safe[0].x, safe[0].y, safe[0].z, math.deg(ang) + 90.0
					end
				end
			end
			off = off + 1
		end
		local made_walk, made_ride, made_wagon, crossing = 0, 0, 0, 0
		local far = native.new('Vector3', 1)
		if #walkers > 0 then
			for i = 1, n_walk do
				local m = walkers[math.random(#walkers)]
				local sx, sy, sz, h = spot(i, n_walk, 0.4 * r, r)
				if sx and load_model(m) then
					-- across the place, to a point on the walkable mesh on the far side: wandering, they had left
					-- by the time the world was held (Valentine main street, 2026-12-07: +18 people within 30 m
					-- 20 s after, +6 40 s after)
					local tx, ty, tz
					local ang = math.atan2(sy - y, sx - x) + math.pi + (math.random() - 0.5)
					local d = r * (0.4 + 0.6 * math.random())
					local px, py, pz = x + d * math.cos(ang), y + d * math.sin(ang), z
					if ctx.call('MISC', 'GET_GROUND_Z_FOR_3D_COORD', px, py, z + 3.0, gz, false) then pz = gz[0] end
					local okt, ft = ctx.try('PATHFIND', 'GET_SAFE_COORD_FOR_PED', px, py, pz + 1.0, false, far, 8)
					if okt and ft and math.abs(far[0].z - z) < 6.0 then
						tx, ty, tz = far[0].x, far[0].y, far[0].z
						h = math.deg(math.atan2(-(tx - sx), ty - sy))
					end
					local p = new_ped(m, sx, sy, sz, h)
					if p then
						if tx then
							ctx.try('TASK', 'TASK_FOLLOW_NAV_MESH_TO_COORD', p, tx, ty, tz, 1.0, -1, 1.0, 0, 40000.0)
							crossing = crossing + 1
						else
							ctx.try('TASK', 'TASK_WANDER_STANDARD', p, 10.0, 10)
						end
						ctx.try('PED', 'SET_PED_KEEP_TASK', p, true)
						made_walk = made_walk + 1
					end
				end
				ctx.wait(1)
			end
		end
		-- a road node near a point on the circle around (x, y), facing along the road; nodes already used skipped
		local node, heading = native.new('Vector3', 1), native.new('float', 1)
		local used = {}
		local function road(i, n, rr)
			for try = 1, 4 do
				local ang = 2 * math.pi * (i + math.random()) / math.max(n, 1) + (try - 1) * 1.3
				local okn, found = ctx.try('PATHFIND', 'GET_CLOSEST_VEHICLE_NODE_WITH_HEADING', x + rr * math.cos(ang),
					y + rr * math.sin(ang), z, node, heading, 1, 3.0, 0)
				if okn and found and ((node[0].x - x) ^ 2 + (node[0].y - y) ^ 2) <= (2.5 * r) ^ 2 then
					local key = string.format('%.0f %.0f', node[0].x, node[0].y)
					if not used[key] then
						used[key] = true
						return node[0].x, node[0].y, node[0].z, heading[0]
					end
				end
			end
			off = off + 1
		end
		if #riders > 0 then
			for i = 1, n_ride do
				local pair = riders[math.random(#riders)]
				-- on the road: placed on the walkable mesh a horse stood reared against a porch for good
				-- (Valentine main street, 2026-12-07)
				local sx, sy, sz, h = road(i, n_ride, r)
				if sx and load_model(pair[1]) and load_model(pair[2]) then
					local horse = new_ped(pair[2], sx, sy, sz + 0.3, h)
					local rider = horse and new_ped(pair[1], sx, sy, sz + 1.5, h)
					if rider then
						ctx.try('PED', 'SET_PED_ONTO_MOUNT', rider, horse, -1, true)
						ctx.try('TASK', 'TASK_WANDER_STANDARD', rider, 10.0, 10)
						ctx.try('PED', 'SET_PED_KEEP_TASK', rider, true)
						made_ride = made_ride + 1
					end
				end
				ctx.wait(1)
			end
		end
		if #wagons > 0 then
			for i = 1, n_wagon do
				local pair = wagons[math.random(#wagons)]
				local wx, wy, wz, wh = road(i + n_ride, n_wagon + n_ride, r)
				if wx and load_model(pair[1]) and load_model(pair[2]) then
					local okv, veh = ctx.try('VEHICLE', 'CREATE_VEHICLE', hash_arg(pair[1]), wx, wy, wz + 0.5, wh, false, false, false, false)
					if okv and veh then
						own(veh)
						local okd, driver = ctx.try('PED', 'CREATE_PED_INSIDE_VEHICLE', veh, hash_arg(pair[2]), -1, false, false, false)
						if okd and driver then
							ctx.try('PED', '_SET_RANDOM_OUTFIT_VARIATION', driver, true)
							own(driver)
							ctx.try('TASK', 'TASK_VEHICLE_DRIVE_WANDER', driver, veh, 3.0, 0)
							ctx.try('PED', 'SET_PED_KEEP_TASK', driver, true)
							made_wagon = made_wagon + 1
						end
					end
				end
				ctx.wait(1)
			end
		end
		return { 'crowd_walkers=' .. made_walk, 'crowd_riders=' .. made_ride, 'crowd_wagons=' .. made_wagon,
			string.format('kinds=%d %d %d', #walkers, #riders, #wagons), 'off_mesh=' .. off, 'crossing=' .. crossing }
	end

	local function weather_state()
		return { 'weather_prev=' .. tostring(ctx.call('MISC', '_GET_PREV_WEATHER_TYPE_HASH_NAME')),
			'weather_next=' .. tostring(ctx.call('MISC', '_GET_NEXT_WEATHER_TYPE_HASH_NAME')) }
	end

	-- weather NAME: change to a weather type at once (SUNNY, CLOUDS, OVERCAST, RAIN, THUNDERSTORM, FOG, ...);
	-- weather hold: keep the weather as it is now (send it a moment after a change: holding in the
	-- same frame keeps the old one); weather free: let it change again; weather state: the game's
	-- previous and next weather type, as hashes.
	function handlers.weather(args)
		local name = (args or ''):match('^(%S+)')
		if name == 'state' then
			return weather_state()
		end
		if name == 'hold' then
			ctx.call('MISC', '_SET_WEATHER_TYPE_FROZEN', true)
			return weather_state()
		end
		if not name or name == 'free' then
			ctx.call('MISC', '_SET_WEATHER_TYPE_FROZEN', false)
			ctx.call('MISC', 'CLEAR_OVERRIDE_WEATHER')
			ctx.call('MISC', 'CLEAR_WEATHER_TYPE_PERSIST')
			return { 'weather=free' }
		end
		local h = hash_arg(ctx.call('MISC', 'GET_HASH_KEY', name:upper()))
		ctx.call('MISC', '_SET_WEATHER_TYPE_FROZEN', false)   -- a held weather does not change
		ctx.call('MISC', 'SET_WEATHER_TYPE', h, true, true, true, 0.0, false)
		local out = weather_state()
		out[#out + 1] = 'weather=' .. name:upper()
		out[#out + 1] = 'weather_hash=' .. tostring(h[0])
		return out
	end

	-- shoot n stem: let n ticks pass, then capture (one round trip per shot).
	function handlers.shoot(args)
		local n, stem = (args or ''):match('^(%d+)%s+(%S+)$')
		ctx.wait(math.max(1, tonumber(n) or 1))
		return handlers.capture(stem)
	end

	-- ground x y z: height of the ground below a point.
	function handlers.ground(args)
		local a = numbers(args)
		local gz = native.new('float', 1)
		local ok = ctx.call('MISC', 'GET_GROUND_Z_FOR_3D_COORD', a[1], a[2], a[3], gz, false)
		return { 'ground_found=' .. tostring(ok), string.format('ground_z=%.9g', gz[0]) }
	end

	-- focus x y z | focus clear: stream the world around a point instead of around the player.
	local focused = false
	ctx.defer(function()
		if focused then
			pcall(native.call, 'STREAMING', 'CLEAR_FOCUS')
		end
	end)
	function handlers.focus(args)
		if (args or ''):match('clear') then
			ctx.call('STREAMING', 'CLEAR_FOCUS')
			focused = false
		else
			local a = numbers(args)
			ctx.call('STREAMING', 'SET_FOCUS_POS_AND_VEL', a[1], a[2], a[3], 0.0, 0.0, 0.0)
			focused = true
		end
		return { 'focused=' .. (focused and '1' or '0') }
	end

	-- park x y z: put the player at an exact point with gravity off (position frozen, no
	-- collision), e.g. high above the capture location. Undone when the session ends.
	local parked, park_return = false, nil
	ctx.defer(function()
		if parked then
			-- back to where the player was before, so releasing the hold cannot drop them from the sky
			pcall(native.call, 'ENTITY', 'FREEZE_ENTITY_POSITION', ped, true)
			if park_return then
				pcall(native.call, 'ENTITY', 'SET_ENTITY_COORDS', ped, park_return.x, park_return.y, park_return.z,
					false, false, false, false)
			end
			pcall(native.call, 'ENTITY', 'SET_ENTITY_COLLISION', ped, true, true)
			pcall(native.call, 'ENTITY', 'FREEZE_ENTITY_POSITION', ped, false)
		end
	end)
	function handlers.park(args)
		local a = numbers(args)
		if not parked then
			park_return = ctx.call('ENTITY', 'GET_ENTITY_COORDS', ped, true, true)
		end
		ctx.call('ENTITY', 'FREEZE_ENTITY_POSITION', ped, true)
		ctx.call('ENTITY', 'SET_ENTITY_COLLISION', ped, false, false)
		ctx.call('ENTITY', 'SET_ENTITY_COORDS', ped, a[1], a[2], a[3], false, false, false, false)
		held, parked = true, true
	end

	-- ghost 0|1: the player as absent as the game allows: ignored by everyone, no law
	-- response or wanted score, silent, invincible, no collision. Undone when the session ends.
	local ghost = false
	local function set_ghost(on)
		ctx.try('PLAYER', 'SET_EVERYONE_IGNORE_PLAYER', pid, on)
		ctx.try('PLAYER', 'SET_PLAYER_INVINCIBLE', pid, on)
		ctx.try('PLAYER', 'SET_PLAYER_NOISE_MULTIPLIER', pid, on and 0.0 or 1.0)
		ctx.try('PLAYER', 'SET_WANTED_LEVEL_MULTIPLIER', on and 0.0 or 1.0)
		ctx.try('LAW', 'SET_LAW_SENSE_RANGE_MODIFIER', pid, on and 0.0 or 1.0)
		ctx.try('LAW', '_SET_LAW_DISABLED', on)
		if on then
			ctx.try('LAW', 'CLEAR_WANTED_SCORE', pid)
			ctx.try('EVENT', 'REMOVE_ALL_SHOCKING_EVENTS', false)
		end
		ctx.try('ENTITY', 'SET_ENTITY_COLLISION', ped, not on, not on)
		ghost = on
	end
	ctx.defer(function()
		if ghost then
			pcall(set_ghost, false)
		end
	end)
	function handlers.ghost(args)
		set_ghost((numbers(args)[1] or 1) ~= 0)
		return { 'ghost=' .. (ghost and '1' or '0') }
	end

	-- law: the player's wanted score, bounty, and whether a law incident is active
	function handlers.law()
		local _, score = ctx.try('LAW', 'GET_WANTED_SCORE', pid)
		local _, incident = ctx.try('LAW', 'IS_LAW_INCIDENT_ACTIVE', pid)
		local _, bounty = ctx.try('LAW', 'GET_BOUNTY', pid)
		return { 'wanted_score=' .. tostring(score), 'law_incident=' .. tostring(incident), 'bounty=' .. tostring(bounty) }
	end

	-- place x y z: zone name hashes at a point (answer line place_zones=...)
	function handlers.place(args)
		local a = numbers(args)
		return { 'place_' .. zone_line(a[1], a[2], a[3]) }
	end

	-- hold 0|1: keep the player's position frozen (no stumbling after a teleport, no drifting
	-- while hidden). Released when the session ends.
	ctx.defer(function()
		if held then
			pcall(native.call, 'ENTITY', 'FREEZE_ENTITY_POSITION', ped, false)
		end
	end)
	function handlers.hold(args)
		held = (numbers(args)[1] or 1) ~= 0
		ctx.call('ENTITY', 'FREEZE_ENTITY_POSITION', ped, held)
		return { 'held=' .. (held and '1' or '0') }
	end

	-- teleport x y z heading [max_ticks] [hold]: move the player to (x, y), standing on the
	-- ground near z, and wait until collision and the scene around it have loaded. With hold
	-- (the default), the player's position stays frozen afterwards (see hold).
	function handlers.teleport(args)
		local a = numbers(args)
		if #a < 3 then
			error('teleport needs x y z [heading] [max_ticks] [hold]')
		end
		local x, y, z, h = a[1], a[2], a[3], a[4] or 0.0
		local max_ticks = math.floor(a[5] or 900)
		local keep = (a[6] or 1) ~= 0
		parked = false -- a teleport ends any parking (collision is restored below by ghost/park owners)
		ctx.call('ENTITY', 'FREEZE_ENTITY_POSITION', ped, true)
		ctx.call('ENTITY', 'SET_ENTITY_COORDS', ped, x, y, z + 1.0, false, false, false, false)
		ctx.call('ENTITY', 'SET_ENTITY_HEADING', ped, h)
		local scene_ok = ctx.try('STREAMING', 'LOAD_SCENE_START', x, y, z, 0.0, 0.0, 0.0, 200.0, 0)
		local ticks, loaded = 0, false
		while ticks < max_ticks do
			ctx.try('STREAMING', 'REQUEST_COLLISION_AT_COORD', x, y, z)
			ctx.wait(1)
			ticks = ticks + 1
			local _, coll = ctx.try('ENTITY', 'HAS_COLLISION_LOADED_AROUND_ENTITY', ped)
			local oks, scene = ctx.try('STREAMING', 'IS_LOAD_SCENE_LOADED')
			if ticks >= 30 and coll and (scene or not oks or not scene_ok) then
				loaded = true
				break
			end
		end
		ctx.try('STREAMING', 'LOAD_SCENE_STOP')
		-- The ground probe would hit the frozen player itself (found ~1 m too high, measured
		-- 2026-11-20), so the player has no collision while it runs.
		ctx.call('ENTITY', 'SET_ENTITY_COLLISION', ped, false, false)
		local gz = native.new('float', 1)
		local found = ctx.call('MISC', 'GET_GROUND_Z_FOR_3D_COORD', x, y, z + 2.0, gz, false)
		if found then
			-- A ped set to z reads back at z + 1 (its origin is about 1 m above its feet), so z is
			-- the ground itself; gz + 1 left the frozen player hovering 1 m (measured 2026-11-20).
			ctx.call('ENTITY', 'SET_ENTITY_COORDS', ped, x, y, gz[0], false, false, false, false)
		end
		if not ghost then
			ctx.call('ENTITY', 'SET_ENTITY_COLLISION', ped, true, true)
		end
		ctx.call('ENTITY', 'SET_ENTITY_HEADING', ped, h)
		-- Stand still: no landing stumble or leftover movement from before the teleport.
		ctx.try('TASK', 'CLEAR_PED_TASKS_IMMEDIATELY', ped, false, true)
		held = keep
		ctx.call('ENTITY', 'FREEZE_ENTITY_POSITION', ped, keep)
		return { 'loaded=' .. tostring(loaded), 'ticks=' .. ticks, 'ground_found=' .. tostring(found),
			string.format('ground_z=%.9g', gz[0]), 'held=' .. (keep and '1' or '0') }
	end

	-- player_visible 0|1
	local player_hidden = false
	ctx.defer(function()
		if player_hidden then
			pcall(native.call, 'ENTITY', 'SET_ENTITY_VISIBLE', ped, true)
		end
	end)
	function handlers.player_visible(args)
		local on = (numbers(args)[1] or 1) ~= 0
		ctx.call('ENTITY', 'SET_ENTITY_VISIBLE', ped, on)
		player_hidden = not on
	end

	-- advance seconds [scale]: release the freeze at a reduced time scale until the
	-- summed frame time reaches `seconds`, then freeze again. Reports what was advanced.
	function handlers.advance(args)
		local a = numbers(args)
		local target = a[1] or (1 / 30)
		local scale = a[2] or 0.1
		local t0 = ctx.call('MISC', 'GET_GAME_TIMER')
		local acc, ticks, steps = 0.0, 0, {}
		ctx.call('MISC', 'SET_TIME_SCALE', scale)
		ctx.call('ANIMSCENE', '_REQUEST_PHOTO_MODE_DEFREEZE')
		frozen = false
		local last = 0
		while true do
			if pop_hold then
				hold_population()   -- the multipliers last one frame: every frame the world runs
			end
			ctx.wait(1)
			ticks = ticks + 1
			local dt = ctx.call('MISC', 'GET_FRAME_TIME')
			acc = acc + dt
			steps[#steps + 1] = string.format('%.5f', dt)
			last = dt
			-- The freeze takes effect one tick after it is requested (measured: every step
			-- overshot by one tick), so count that tick, then stop at the nearest tick.
			if acc + last * 1.5 >= target or ticks > 2000 then
				break
			end
		end
		ctx.call('ANIMSCENE', '_REQUEST_PHOTO_MODE_FREEZE')
		frozen = true
		-- The tick on which the freeze lands still runs the world: its frame time belongs to the
		-- step. Left out, every step read 1-2 ms short of the game timer (QC rdr2-007, 2026-12-02:
		-- summed frame times 31.1-32.1 ms a step, the game timer 33.07-33.41 ms).
		ctx.wait(1)
		local late = ctx.call('MISC', 'GET_FRAME_TIME')
		acc = acc + late
		ctx.wait(1)
		local after = 0.0
		for _ = 1, 3 do
			after = after + ctx.call('MISC', 'GET_FRAME_TIME')
			ctx.wait(1)
		end
		return {
			string.format('advanced_s=%.9g', acc),
			'ticks=' .. ticks,
			'timer_ms=' .. tostring(ctx.call('MISC', 'GET_GAME_TIMER') - t0),
			string.format('late_tick_s=%.6g', late),
			string.format('frame_time_after_freeze=%.6g', after / 3),
			'dts=' .. table.concat(steps, ' '),
		}
	end

	-- exposure lock|unlock|reset|get|set <value>   (photo-mode exposure controls)
	local exposure_locked = false
	ctx.defer(function()
		if exposure_locked then
			pcall(native.call, 'GRAPHICS', '_SET_PHOTO_MODE_EXPOSURE_LOCKED', false)
		end
	end)
	function handlers.exposure(args)
		local verb, value = (args or ''):match('^(%a+)%s*(%S*)')
		if verb == 'lock' or verb == 'unlock' then
			ctx.call('GRAPHICS', '_SET_PHOTO_MODE_EXPOSURE_LOCKED', verb == 'lock')
			exposure_locked = verb == 'lock'
		elseif verb == 'reset' then
			ctx.call('GRAPHICS', '_UPDATE_PHOTO_MODE_EXPOSURE')
		elseif verb == 'set' then
			ctx.call('GRAPHICS', '_CHANGE_PHOTO_MODE_EXPOSURE', tonumber(value))
		elseif verb == 'adapt' then
			ctx.call('GRAPHICS', 'RESET_ADAPTATION', math.floor(tonumber(value) or 1))
		elseif verb ~= 'get' then
			error('exposure lock|unlock|reset|get|set <value>|adapt <n>')
		end
		return { string.format('exposure=%.9g', ctx.call('GRAPHICS', '_GET_PHOTO_MODE_EXPOSURE')) }
	end

	-- project x y z: where the engine puts a world point on screen (0..1 each way).
	local sx, sy
	function handlers.project(args)
		local a = numbers(args)
		if not sx then
			sx, sy = native.new('float', 1), native.new('float', 1)
		end
		local on = ctx.call('GRAPHICS', 'GET_SCREEN_COORD_FROM_WORLD_COORD', a[1], a[2], a[3], sx, sy)
		return { 'onscreen=' .. tostring(on), string.format('screen=%.9g %.9g', sx[0], sy[0]) }
	end

	-- While this file is fresh, other scripts (the scout overlay) stay off the screen.
	local ACTIVE = ctx.out_dir .. '\\session_active.txt'
	local function mark_active()
		local f = io.open(ACTIVE, 'w')
		if f then
			f:write(tostring(os.time()))
			f:close()
		end
	end
	ctx.defer(function() os.remove(ACTIVE) end)
	mark_active()

	os.remove(IN)
	respond(0, 'ok', 'ready')
	ctx.log('session ready')

	local last_seq = 0
	local idle_deadline = os.time() + IDLE_TIMEOUT_S
	local hide_hud = ctx.args.hide_hud ~= '0'
	local tick = 0
	while true do
		ctx.wait(1)
		tick = tick + 1
		if tick % 60 == 0 then
			mark_active()
		end
		if pop_hold then
			hold_population()
		end
		if hide_hud then
			pcall(native.call, 'HUD', 'HIDE_HUD_AND_RADAR_THIS_FRAME')
			pcall(native.call, 'HUD', '_UI_PROMPT_DISABLE_PROMPTS_THIS_FRAME')
		end
		local req = read_kv(IN)
		local seq = req and tonumber(req.seq)
		if seq and seq > last_seq then
			last_seq = seq
			idle_deadline = os.time() + IDLE_TIMEOUT_S
			local cmd = req.cmd or ''
			if cmd == 'end' then
				respond(seq, 'ok', 'ending')
				return
			end
			local h = handlers[cmd]
			if not h then
				respond(seq, 'error', 'unknown command ' .. cmd)
			else
				local ok, res = pcall(h, req.args)
				if ok then
					respond(seq, 'ok', '', res)
				else
					respond(seq, 'error', tostring(res))
				end
			end
		elseif os.time() > idle_deadline then
			error('no command for ' .. IDLE_TIMEOUT_S .. ' s')
		end
	end
end
