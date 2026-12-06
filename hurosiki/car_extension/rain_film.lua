-- HUROSIKI のキャノピーの水滴と水膜
--
-- CSP の Rain FX は前のガラスに水滴を描くが、キャノピー一面に大きな水滴が乗って景色がぼやける状態は描かない。
-- キャノピーの内側に重ねた層（材質 hurosiki_rain_film）は、ext_config.ini で CSP のガラスのシェーダーに
-- 置き換えてあり、法線マップ（txNormal）の水滴の形で後ろの景色を屈折させる。
--
-- このスクリプトは次の 2 つを行う。
-- 1. 水滴を 1 粒ずつ動かし、法線マップを描き直す。動かない細かい水滴は kn5 の法線マップに描いてあり、
--    それを下地にして描き足す。
--    見えにくさは「大中小の水滴がガラスにどれだけ乗っているか」で決まるので、水滴の量（面積の合計）を
--    雨の強さに応じた目標に保つ。走行風や振動で大粒が流れ出し、ほかの水滴を吸い込んで流れ落ちると、
--    その分の水滴を足す（雨が当たり続けている状態）。
-- 2. 屈折とぼかしの強さを、雨の量と速度に合わせて変える
--
-- 法線マップ 1 枚はキャノピーの 0.15 m 四方に当たり、全体に並べて貼ってある（1 mm ≒ 6.8 px）。
-- テクスチャの上向き（y が減る向き）は、キャノピーの上面では車の後ろ、前面と側面では下になるので、
-- 水滴はいつも上向きに動かす（上面では走行風で後ろへ、前面と側面では重みで下へ流れる）。

-- ---------------------------------------------------------------- 調整用の値
-- 屈折とぼかし
local REFRACTION = 1.0     -- 最も濃いときの屈折の強さ。CSP のガラスの設定の Refraction と同じ尺度
local BLUR = 0.8           -- 最も濃いときのぼかし（0〜1）。CSP のガラスの設定の RefractionBias と同じ尺度
local FULL_RAIN = 0.25     -- この雨の強さ（sim.rainIntensity）以上で最大になる。0.5 で「かなり強い雨」
local SPEED_CLEAR = 0.25   -- 速く走ると風で薄くなる割合（FULL_SPEED_KMH で最大）
local FULL_SPEED_KMH = 60
local BUILD_UP_S = 40      -- 濃くなるときの時定数（秒）
local CLEAR_S = 180        -- 薄くなるときの時定数（秒）
local HIDE_BELOW = 0.01    -- これより薄いときは層を描かない

-- 水滴の量と大きさ（長さは法線マップの px。1 mm ≒ 6.8 px）
local SIZE = 1024             -- 法線マップの大きさ（px）
local TARGET_AREA = 2.85      -- 雨が最大のときの水滴の面積の合計（法線マップの面積に対する比。重なりを含む。動きをつける前の模様の 3 倍）
local SIZES = {               -- 足す水滴の大きさの割合 { 個数の重み, 半径の最小, 最大 }（動きをつける前の模様と同じ）
  { 2200, 3, 8 },             -- 小 0.4〜1.2 mm
  { 700, 8, 18 },             -- 中 1.2〜2.6 mm
  { 140, 18, 40 },            -- 大 2.6〜5.9 mm
}
local SPAWN_MAX_PER_S = 2400  -- 足りないときに 1 秒に足す水滴の数の上限
local MAX_DROPS = 10500
local MAX_R = 50              -- この半径（7.3 mm）まで育った水滴は、筋になって一気に流れ落ちた扱いにして消す
local AMOUNT_UP_S = 20        -- 水滴の量が増えるときの時定数（秒）。減るときは CLEAR_S

-- 水滴の動き
local RC_GRAVITY = 45         -- この半径より大きい水滴は、風が無くても重みで流れる（6.6 mm）
local RC_WIND = 30            -- WIND_REF_MS の風で流れ出す半径（4.4 mm）。流れ出す半径は風速の 2 乗に反比例
local WIND_REF_MS = 50 / 3.6
local V_GRAVITY = 60          -- 重みで流れる速さの最大（px/s。60 px/s ≒ 0.9 cm/s）
local V_WIND = 25             -- 風速 1 m/s あたりに加わる流れる速さの最大（px/s）
local VIB_EFFECT = 0.4        -- 振動が最大のとき、流れ出す半径がこの割合だけ小さくなる
local VIB_FULL_G = 0.15       -- 上下の揺れ（G）がこの大きさで振動が最大
local CREEP = 60              -- 振動が最大のとき、流れ出す手前の水滴がずれる速さ（px/s。60 px/s ≒ 0.9 cm/s）
local TRAIL_PER_PX = 0.02     -- 流れる水滴が 1 px 進むごとに小さな水滴を残す確率
local MAX_TRAVEL = SIZE       -- 流れる水滴がこれだけ進んだら消す（キャノピーの端から流れ落ちた扱い）
local EVAPORATE = 0.4         -- 雨がやんだとき、水滴の半径が 1 秒に縮む量（px）
local REDRAW_HZ = 30          -- 水滴を動かして法線マップを描き直す頻度（毎フレームではなく、この頻度でまとめて行う）
local SPRITE = 'raindrop_nm.png'  -- 水滴 1 粒の法線マップ（build_model.py が作る）

-- ---------------------------------------------------------------- 屈折とぼかし
local film = ac.findMeshes('material:hurosiki_rain_film')
local level = 0
local amount = 0  -- 水滴の量（雨の強さと濡れ具合だけで決める。走行風の効果は水滴の流れで表す）
local shown = -1

local function applyLevel(value)
  -- CSP のガラスの設定（materials_glass.ini）の換算: extRefraction = Refraction × 0.06、extRefractionBias = RefractionBias × 6
  film:setMaterialProperty('extRefraction', REFRACTION * value * 0.06)
  film:setMaterialProperty('extRefractionBias', BLUR * value * 6)
  film:setVisible(value >= HIDE_BELOW)
  shown = value
end

applyLevel(0)

-- ---------------------------------------------------------------- 水滴
-- 水滴: { x, y, r, ax（横の伸び）, ay（縦の伸び）, v（動く速さ px/s）, slide（流れている）, d（流れた距離） }
local drops = {}
local CELL = 64
local CELLS = SIZE / CELL
local grid = {}
local vib = 0
local accYSlow = 0
local sizeWeight = 0
for i = 1, #SIZES do sizeWeight = sizeWeight + SIZES[i][1] end

local function wrap(v)
  return v % SIZE
end

local function rebuildGrid()
  grid = {}
  for i = 1, #drops do
    local d = drops[i]
    local k = math.floor(d.y / CELL) * CELLS + math.floor(d.x / CELL)
    local c = grid[k]
    if c then c[#c + 1] = d else grid[k] = { d } end
  end
end

-- (x, y) の半径 r の円に重なる水滴を探す（法線マップは上下左右につながっている）
local function findOverlap(x, y, r, except)
  local reach = math.ceil((r + MAX_R) / CELL)
  local cx, cy = math.floor(x / CELL), math.floor(y / CELL)
  for gy = cy - reach, cy + reach do
    for gx = cx - reach, cx + reach do
      local c = grid[(gy % CELLS) * CELLS + (gx % CELLS)]
      if c then
        for i = 1, #c do
          local o = c[i]
          if o ~= except and not o.dead then
            local dx = (o.x - x + SIZE / 2) % SIZE - SIZE / 2
            local dy = (o.y - y + SIZE / 2) % SIZE - SIZE / 2
            local rr = o.r + r
            if dx * dx + dy * dy < rr * rr then return o end
          end
        end
      end
    end
  end
  return nil
end

-- b を a に合体させる（水の量 ∝ 半径の 2 乗を保つ。位置は量で重み付け）。上限まで育ったら a は流れ落ちて消える
local function merge(a, b)
  local wa, wb = a.r * a.r, b.r * b.r
  local dx = (b.x - a.x + SIZE / 2) % SIZE - SIZE / 2
  local dy = (b.y - a.y + SIZE / 2) % SIZE - SIZE / 2
  a.x = wrap(a.x + dx * wb / (wa + wb))
  a.y = wrap(a.y + dy * wb / (wa + wb))
  a.r = math.sqrt(wa + wb)
  b.dead = true
  if a.r >= MAX_R then a.dead = true end
end

local function randomRadius()
  local pick = math.random() * sizeWeight
  for i = 1, #SIZES do
    local s = SIZES[i]
    pick = pick - s[1]
    if pick <= 0 or i == #SIZES then
      return s[2] + math.random() * (s[3] - s[2])
    end
  end
end

-- 水滴を足す（重なっても合体させない。動きをつける前の模様と同じく、重なった水滴はそのまま描く）
local function addDrop(x, y, r)
  if #drops >= MAX_DROPS then return end
  drops[#drops + 1] = {
    x = x, y = y, r = r,
    ax = 0.8 + math.random() * 0.45, ay = 0.8 + math.random() * 0.45,  -- 少し楕円にする
    v = 0, d = 0,
  }
end

local function waterArea()
  local sum = 0
  for i = 1, #drops do
    local d = drops[i]
    sum = sum + d.r * d.r * d.ax * d.ay
  end
  return math.pi * sum / (SIZE * SIZE)
end

local function simulate(dt, amount, wetness)
  local wind = car.speedKmh / 3.6

  -- 上下の揺れ: 上下の G から緩やかな変化を除いた分
  accYSlow = accYSlow + (car.acceleration.y - accYSlow) * math.min(1, dt / 0.5)
  local shake = math.saturate(math.abs(car.acceleration.y - accYSlow) / VIB_FULL_G)
  vib = vib + (shake - vib) * math.min(1, dt / 0.3)

  -- 流れ出す半径: 重み・走行風のどちらか小さい方。振動があると小さくなる
  local rcWind = RC_WIND * (WIND_REF_MS / math.max(wind, 0.1)) ^ 2
  local rc = math.min(RC_GRAVITY, rcWind) * (1 - VIB_EFFECT * vib)
  local vMax = V_GRAVITY + V_WIND * wind

  -- 流れる・ずれる・乾く
  local trails = {}
  for i = 1, #drops do
    local d = drops[i]
    local speed = 0
    d.slide = d.r > rc
    if d.slide then
      speed = vMax * math.saturate((d.r - rc) / rc)
    elseif vib > 0 then
      speed = CREEP * vib * math.saturate((d.r / rc - 0.5) * 2)
    end
    d.v = speed
    if speed > 0 then
      local step = speed * dt
      d.y = wrap(d.y - step)
      d.x = wrap(d.x + (math.random() - 0.5) * step * 0.3)
      d.d = d.d + step
      -- 流れた跡に小さな水滴を残す（その分だけ水滴は小さくなる）
      if d.slide and math.random() < TRAIL_PER_PX * step then
        local tr = math.min(d.r * 0.3, 5)
        trails[#trails + 1] = { d.x, wrap(d.y + d.r * d.ay), tr }
        d.r = math.sqrt(math.max(d.r * d.r - tr * tr, 1))
      end
    end
    if wetness < 0.5 then
      d.r = d.r - EVAPORATE * (1 - wetness * 2) * dt
    end
    if d.r < 1.5 or d.r >= MAX_R or d.d > MAX_TRAVEL then
      d.dead = true
    end
  end

  -- 流れる水滴が進路の水滴を吸い込む（振動で少しずれるだけの水滴は吸い込まない）
  rebuildGrid()
  for i = 1, #drops do
    local d = drops[i]
    if not d.dead and d.slide then
      local o = findOverlap(d.x, d.y, d.r, d)
      while o and not d.dead do
        merge(d, o)
        o = findOverlap(d.x, d.y, d.r, d)
      end
    end
  end

  -- 消えた水滴を除き、跡の水滴を足す
  local alive = {}
  for i = 1, #drops do
    if not drops[i].dead then alive[#alive + 1] = drops[i] end
  end
  drops = alive
  for i = 1, #trails do
    addDrop(trails[i][1], trails[i][2], trails[i][3])
  end

  -- 雨が当たり続けている: 水滴の量が目標より少なければ足す
  local target = TARGET_AREA * amount
  local budget = SPAWN_MAX_PER_S * dt
  local area = waterArea()
  while area < target and budget > 0 do
    local r = randomRadius()
    addDrop(math.random() * SIZE, math.random() * SIZE, r)
    area = area + math.pi * r * r / (SIZE * SIZE)
    budget = budget - 1
  end
end

-- ---------------------------------------------------------------- 描画
local p1, p2 = vec2(), vec2()

local function drawDrops()
  for i = 1, #drops do
    local d = drops[i]
    -- 流れている水滴は進む向きに少し伸ばす
    local stretch = 1 + 0.4 * math.saturate(d.v / 150)
    local rx, ry = d.r * d.ax, d.r * d.ay * stretch
    -- 端にかかる水滴は反対側にも描く（法線マップは上下左右につながっている）
    for ox = -1, 1 do
      local x = d.x + ox * SIZE
      if x + rx > 0 and x - rx < SIZE then
        for oy = -1, 1 do
          local y = d.y + oy * SIZE
          if y + ry > 0 and y - ry < SIZE then
            p1:set(x - rx, y - ry)
            p2:set(x + rx, y + ry)
            ui.drawImage(SPRITE, p1, p2)
          end
        end
      end
    end
  end
end

local textureParams = {
  textureSize = vec2(SIZE, SIZE),
  -- background を指定しないと、kn5 の法線マップ（動かない細かい水滴）が下地になる
  callback = drawDrops,
}

local redrawCarry = 0

function script.update(dt)
  if dt <= 0 then return end  -- 一時停止中は止める

  local rain = math.saturate(sim.rainIntensity / FULL_RAIN)
  local wetness = sim.rainWetness

  -- 屈折とぼかしの強さ
  local wind = 1 - SPEED_CLEAR * math.saturate(car.speedKmh / FULL_SPEED_KMH)
  local target = wetness * rain * wind
  local tau = target > level and BUILD_UP_S or CLEAR_S
  level = level + (target - level) * math.min(1, dt / tau)
  if math.abs(level - shown) >= 0.005 then
    applyLevel(level)
  end

  -- 水滴の量
  local wanted = wetness * rain
  amount = amount + (wanted - amount) * math.min(1, dt / (wanted > amount and AMOUNT_UP_S or CLEAR_S))

  -- 水滴（層を描かないほど薄いときは止める）
  if level < HIDE_BELOW and #drops == 0 then return end
  redrawCarry = redrawCarry + dt
  if redrawCarry >= 1 / REDRAW_HZ then
    simulate(math.min(redrawCarry, 0.1), amount, wetness)
    redrawCarry = 0
    film:setMaterialTexture('txNormal', textureParams)
  end
end
