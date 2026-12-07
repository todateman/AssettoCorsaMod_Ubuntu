#!/usr/bin/env python3
"""params.json から Assetto Corsa 車両フォルダ一式を build/<car_id>/ に生成する。

使い方: python3 build_car.py
生成後は ../install.sh で AC に配置する。
"""
import json
import math
import os
import shutil

import build_model
from emc_common import (BUILD_DIR, G, load_params, resistance, synced_rpm,
                        torque_points, variants)


def subtract_engine_drag(c0, k, params):
    """1速のまま惰行したときのエンジンフリクションの分を、走行抵抗の係数から差し引く。

    実車は惰行中にエンジンが止まり遠心クラッチが切れるので、エンジンの抵抗はかからない。
    AC ではギヤが入ったままだとエンジンフリクション（回転数に比例）が車輪にかかるので、
    その分だけタイヤ・空気の抵抗を減らし、1速のまま惰行して合計が狙いの値になるようにする。
    フリクションは速度に比例するので c0 + k*v^2 では表せず、10〜75km/h で最小二乗に合わせる。
    戻り値: (c0', k', 最大のずれ [m/s2])
    """
    idn, spec, assumed = params["identified"], params["spec"], params["assumed"]
    radius, gear = idn["tyre_radius"], spec["gear_ratio"]
    m_eff = idn["total_mass"] * assumed["rotating_mass_factor"]
    coast_t = assumed["engine_coast_torque"]
    speeds = [kmh / 3.6 for kmh in range(10, 76)]

    def engine_decel(v):
        return coast_t * synced_rpm(v, radius, gear) / 4000.0 * gear / radius / m_eff

    ys = [c0 + k * v * v - engine_decel(v) for v in speeds]
    # y = a + b*v^2 の最小二乗
    n = len(speeds)
    sx = sum(v * v for v in speeds)
    sxx = sum(v ** 4 for v in speeds)
    sy = sum(ys)
    sxy = sum(v * v * y for v, y in zip(speeds, ys))
    b = (n * sxy - sx * sy) / (n * sxx - sx * sx)
    a = (sy - b * sx) / n
    err = max(abs(a + b * v * v - y) for v, y in zip(speeds, ys))
    if a <= 0 or b <= 0:
        raise SystemExit("engine_coast_torque が大きすぎて走行抵抗から差し引けません")
    return a, b, err


def fmt(v):
    """ini 用の数値表記。"""
    if isinstance(v, float):
        return ("%.6g" % v)
    return str(v)


def ini(sections):
    """[(セクション名, [(キー, 値, コメント省略可), ...]), ...] を ini 文字列にする。"""
    lines = []
    for name, items in sections:
        lines.append("[%s]" % name)
        for item in items:
            key, val = item[0], item[1]
            line = "%s=%s" % (key, fmt(val))
            if len(item) > 2:
                # AC の ini 読み込みはコメント中の角かっこもセクション開始とみなすので、丸かっこに置き換える
                line += "\t\t; " + item[2].replace("[", "(").replace("]", ")")
            lines.append(line)
        lines.append("")
    return "\n".join(lines)


def lut(points):
    return "\n".join("%s|%s" % (fmt(x), fmt(y)) for x, y in points) + "\n"


def vec(*vals):
    return ",".join("%.4f" % v for v in vals)


def power_curve(params):
    """power.lut の点列。最初の点より低回転は一定（遠心クラッチ滑り域）、リミッターの先は 0。"""
    pts = torque_points(params, for_ac=True)
    out = [(0, pts[0][1])] + pts
    out.append((params["assumed"]["limiter_rpm"] + 500, 0.0))
    return out


def build():
    """全バリエーションを生成する。"""
    p = load_params()
    if not p["identified"]:
        raise SystemExit("先に analyze_log.py を実行してください")
    return [build_variant(p, var) for var in variants(p)]


def build_variant(p, var):
    """1車両分のフォルダを生成する。var は走行抵抗の違いによるバリエーション。"""
    spec, assumed, tune, idn = p["spec"], p["assumed"], p["ac_tuning"], p["identified"]
    car_id = var["car_id"]
    car_dir = os.path.join(BUILD_DIR, car_id)
    if os.path.isdir(car_dir):
        shutil.rmtree(car_dir)
    data = os.path.join(car_dir, "data")
    os.makedirs(data)

    radius = idn["tyre_radius"]
    mass = idn["total_mass"]
    wb = spec["wheelbase"]
    front_ratio = assumed["front_weight_ratio"]
    cg_h = assumed["cg_height"]
    rear_track = assumed["rear_track_physics"]

    model = build_model.build(car_dir, car_id, spec, radius, spec["tyre_width"], rear_track)

    files = {}

    # ------------------------------------------------------------ car.ini
    # モデル原点はホイールベース中点・地面。物理の原点は重心なので、その差を GRAPHICS_OFFSET で埋める
    gfx_z = wb * (0.5 - front_ratio)
    # AC はセットアップの燃料をリットル整数で扱い、1L未満は 0 に丸められてエンジンが止まる。
    # そこで AC の「1L」を実際の 1ml とみなし、比重と消費量を換算する
    fuel_ml = int(assumed["fuel_ml"])
    kg_per_ml = 0.00074
    eyes = model.get("eyes", (0.0, 0.40, -0.30))  # 寝そべり姿勢の頭の位置（モデル座標）
    max_wheel = math.radians(assumed["max_wheel_angle_deg"])
    steer_arm = 0.08  # ナックルアーム長 [m]（suspensions.ini の WBTYRE_STEER と一致させる）
    files["car.ini"] = ini([
        ("HEADER", [("VERSION", 2)]),
        ("INFO", [("SCREEN_NAME", var["name"]), ("SHORT_NAME", "HUROSIKI")]),
        ("BASIC", [
            ("GRAPHICS_OFFSET", vec(0, -cg_h, gfx_z), "3Dモデル原点と重心のずれ"),
            ("GRAPHICS_PITCH_ROTATION", 0.0),
            # AC は搭載燃料の重さを加算するので、その分を引いておく
            ("TOTALMASS", round(mass - kg_per_ml * fuel_ml, 2), "車体46.1kg＋ドライバー・装備。搭載燃料の重さを引いた値"),
            ("INERTIA", vec(0.5, 0.35, 1.8), "慣性計算用の箱寸法（質量が集中している範囲）"),
        ]),
        ("GRAPHICS", [
            ("DRIVEREYES", vec(*eyes)),
            ("ONBOARD_EXPOSURE", 30), ("OUTBOARD_EXPOSURE", 30),
            ("ON_BOARD_PITCH_ANGLE", 0.0),
            ("BUMPER_CAMERA_POS", vec(0, 0.25, model["z_nose"] + 0.05)),
            ("BONNET_CAMERA_POS", vec(0, 0.60, 0.3)),
            ("MIRROR_POSITION", vec(0, 0.5, 0.0)),
            ("VIRTUAL_MIRROR_ENABLED", 0),
            ("SHAKE_MUL", 1.0),
            ("USE_ANIMATED_SUSPENSIONS", 0),
            ("FUEL_LIGHT_MIN_LITERS", 0),
            ("BUMPER_CAMERA_PITCH", 0.0), ("BONNET_CAMERA_PITCH", -5.0), ("CHASE_CAMERA_PITCH", 0),
        ]),
        ("CONTROLS", [
            ("FFMULT", 8.0, "車重が軽くステアリング反力が小さいため大きめ"),
            ("STEER_ASSIST", 1.0),
            ("STEER_LOCK", assumed["steer_lock_deg"], "ハンドル中心から片側の切れ角 [deg]"),
            ("STEER_RATIO", round(assumed["steer_lock_deg"] / assumed["max_wheel_angle_deg"], 2)),
            # AC はハンドル角を STEER_RATIO で割った角度にこの値を掛けてタイロッドを動かす
            # （ハンドル角1度あたりではない。取り違えると切れ角が STEER_RATIO 分の1になる）
            ("LINEAR_STEER_ROD_RATIO",
             round(math.sin(max_wheel) * steer_arm / assumed["max_wheel_angle_deg"], 7),
             "ハンドル角÷STEER_RATIO の1度あたりのタイロッド移動量 [m]"),
        ]),
        ("FUEL", [
            ("CONSUMPTION", idn["consumption"] * tune["consumption_scale"] * 1000,
             "1秒あたり (rpm*gas*CONSUMPTION)/1000 ml。実走ログから同定。この車の燃料の単位は ml"),
            ("FUEL", fuel_ml, "搭載燃料 (ml)"), ("MAX_FUEL", fuel_ml),
        ]),
        ("FUEL_EXT", [("KG_PER_LITER", kg_per_ml, "AC の 1L を 1ml とみなした比重")]),
        ("FUELTANK", [("POSITION", vec(0, 0, 0))]),
        ("RIDE", [
            ("PICKUP_FRONT_HEIGHT", round(spec["ground_clearance"] - cg_h, 3)),
            ("PICKUP_REAR_HEIGHT", round(spec["ground_clearance"] - cg_h, 3)),
        ]),
        ("PIT_STOP", [
            ("TYRE_CHANGE_TIME_SEC", 10), ("FUEL_LITER_TIME_SEC", 1), ("BODY_REPAIR_TIME_SEC", 20),
            ("ENGINE_REPAIR_TIME_SEC", 2), ("SUSP_REPAIR_TIME_SEC", 30),
        ]),
    ])

    # ------------------------------------------------------------ engine
    curve = power_curve(p)
    files["power.lut"] = lut(curve)
    limiter = assumed["limiter_rpm"]
    files["engine.ini"] = ini([
        ("HEADER", [("VERSION", 1), ("POWER_CURVE", "power.lut"), ("COAST_CURVE", "FROM_COAST_REF")]),
        ("ENGINE_DATA", [
            ("ALTITUDE_SENSITIVITY", 0.1),
            ("INERTIA", assumed["engine_inertia"], "単気筒50ccのクランク・フライホイール相当（小さいほどニュートラルで回転が早く落ちる）"),
            ("LIMITER", limiter), ("LIMITER_HZ", 30),
            ("MINIMUM", 800),
        ]),
        ("COAST_REF", [
            # 0 だとニュートラル・停車時に回転が落ちない。アイドルまで数秒で落ちる最小限のフリクションを入れる。
            # 1速のまま惰行したときにこれが生む抵抗は、タイヤ・空気の抵抗から差し引いてある
            ("RPM", 4000),
            ("TORQUE", assumed["engine_coast_torque"], "4000rpm でのエンジンフリクション (Nm)"),
            ("NON_LINEARITY", 0),
        ]),
        ("TURBO_0", [
            # 自然吸気なのでブーストは実質 0。ただし MAX_BOOST を 0 にすると、音源（ターボ車の流用）に渡す
            # ブースト比が 0÷0 になり、AC のログに毎フレームエラーが出る。最大値だけごく小さな正の値にし、
            # 基準回転数を非常に高くして、比もトルクへの影響（T*(1+boost)）もほぼ 0 にする
            ("LAG_DN", 0.99), ("LAG_UP", 0.99), ("MAX_BOOST", 0.001), ("WASTEGATE", 0.0),
            ("DISPLAY_MAX_BOOST", 1.0), ("REFERENCE_RPM", 10000000), ("GAMMA", 1.0), ("COCKPIT_ADJUSTABLE", 0),
        ]),
        ("DAMAGE", [
            ("TURBO_BOOST_THRESHOLD", 1.5), ("TURBO_DAMAGE_K", 5),
            # 下りでは車輪に回されてリミッターを大きく超える（75km/hで約9000rpm）。実車は遠心クラッチが
            # 切れてエンジンは止まっているので、過回転による損傷は起こさない
            ("RPM_THRESHOLD", 30000), ("RPM_DAMAGE_K", 0),
        ]),
    ])

    # ------------------------------------------------------------ drivetrain
    files["drivetrain.ini"] = ini([
        ("HEADER", [("VERSION", 3)]),
        ("TRACTION", [("TYPE", "RWD")]),
        ("GEARS", [("COUNT", 1), ("GEAR_R", -1.0), ("GEAR_1", 1.0), ("FINAL", spec["gear_ratio"])]),
        ("DIFFERENTIAL", [("POWER", 1.0, "後1輪を2輪で表しているので左右を直結"), ("COAST", 1.0), ("PRELOAD", 0)]),
        ("GEARBOX", [
            ("CHANGE_UP_TIME", 100), ("CHANGE_DN_TIME", 100), ("AUTO_CUTOFF_TIME", 0),
            ("SUPPORTS_SHIFTER", 0), ("VALID_SHIFT_RPM_WINDOW", 6000), ("CONTROLS_WINDOW_GAIN", 0.4),
            ("INERTIA", 0.0005),
        ]),
        ("CLUTCH", [
            # 滑り中のトルクの勾配 × 計算刻み(3ms) ÷ エンジン慣性 が 1 を下回る値にする（超えると回転が発振する）
            ("MAX_TORQUE", assumed["clutch_max_torque"])]),
        ("AUTOCLUTCH", [
            ("UPSHIFT_PROFILE", "NONE"), ("DOWNSHIFT_PROFILE", "NONE"), ("USE_ON_CHANGES", 0),
            # 実車は約2500rpmで滑るが、AC では滑り中の駆動力が「その回転数のトルク」になるため、
            # 低速（〜10km/h相当）の駆動力が出る低い回転数でつながるようにしている
            ("MIN_RPM", assumed["clutch_engage_rpm"][0], "遠心クラッチのつながり始め"),
            ("MAX_RPM", assumed["clutch_engage_rpm"][1], "遠心クラッチの直結回転数"),
            ("FORCED_ON", 1, "遠心クラッチなのでオートクラッチを常時有効"),
        ]),
        ("AUTOBLIP", [("ELECTRONIC", 0), ("POINT_0", 10), ("POINT_1", 150), ("POINT_2", 180), ("LEVEL", 0.0)]),
        ("AUTO_SHIFTER", [("UP", limiter - 200), ("DOWN", 500), ("SLIP_THRESHOLD", 1.1), ("GAS_CUTOFF_TIME", 0.0)]),
        ("DOWNSHIFT_PROTECTION", [("ACTIVE", 0), ("DEBUG", 0), ("OVERREV", 200), ("LOCK_N", 0)]),
    ])

    # ------------------------------------------------------------ suspensions
    # DWB の座標は「ホイール中心から車体内側へ x、上へ y、前へ z」。
    # キャンバー0・キングピン角0・キャスター0（上下アーム平行等長）、キングピンオフセット35mm。
    kp = spec["kingpin_offset"]
    arm = 0.165
    # 物理計算の刻み（約3ms）に対して安定する範囲に収める。
    # 目安: (サスのダンパー + タイヤのダンパー) × 刻み ÷ ハブ質量 が 1 を十分下回ること。
    # 最初の版（ダンパー1000・ハブ2.5kg）ではこの値が約1.7になり、車体が振動して進まなかった。
    damper = 400.0
    tyre_damp = 300.0
    tyre_rate = 50000.0
    front_load = mass * front_ratio / 2 * G
    rear_load = mass * (1 - front_ratio) / 2 * G
    spring = 30000.0  # 実車はリジッド。数値計算が安定する範囲で硬くする
    hub_mass = 4.0
    base_y = round(cg_h - radius, 4)

    def corner(track, load, kp, arm):
        return [
            ("TYPE", "DWB"),
            ("BASEY", base_y, "重心高さ − ホイール中心高さ"),
            ("TRACK", track),
            ("ROD_LENGTH", round(load / spring, 4), "静荷重でのばね縮み分を打ち消す"),
            ("HUB_MASS", hub_mass),
            ("RIM_OFFSET", 0.0),
            ("WBCAR_TOP_FRONT", vec(kp + arm, 0.07, 0.08)), ("WBCAR_TOP_REAR", vec(kp + arm, 0.07, -0.08)),
            ("WBCAR_BOTTOM_FRONT", vec(kp + arm, -0.07, 0.08)), ("WBCAR_BOTTOM_REAR", vec(kp + arm, -0.07, -0.08)),
            ("WBTYRE_TOP", vec(kp, 0.07, 0.0)), ("WBTYRE_BOTTOM", vec(kp, -0.07, 0.0)),
            ("WBCAR_STEER", vec(kp + arm, 0.0, steer_arm)), ("WBTYRE_STEER", vec(kp, 0.0, steer_arm)),
            ("TOE_OUT", 0.0),
            ("STATIC_CAMBER", 0.0),
            ("SPRING_RATE", spring), ("PROGRESSIVE_SPRING_RATE", 0),
            ("BUMP_STOP_RATE", 50000), ("BUMPSTOP_UP", 0.03), ("BUMPSTOP_DN", 0.03), ("PACKER_RANGE", 0.06),
            ("DAMP_BUMP", damper), ("DAMP_FAST_BUMP", damper), ("DAMP_FAST_BUMPTHRESHOLD", 0.1),
            ("DAMP_REBOUND", damper), ("DAMP_FAST_REBOUND", damper), ("DAMP_FAST_REBOUNDTHRESHOLD", 0.1),
        ]

    files["suspensions.ini"] = ini([
        ("HEADER", [("VERSION", 2)]),
        ("BASIC", [("WHEELBASE", wb), ("CG_LOCATION", front_ratio, "前輪荷重配分（仮定値）")]),
        ("ARB", [("FRONT", 0), ("REAR", 0)]),
        ("FRONT", corner(spec["front_track"], front_load, kp, arm)),
        # 後輪はアームが車体中心線を越えて交差しないよう、短いアームにする
        ("REAR", corner(rear_track, rear_load, 0.01, rear_track / 2 - 0.015)),
        ("GRAPHICS_OFFSETS", [(k, 0.0) for k in (
            "WHEEL_LF", "SUSP_LF", "WHEEL_RF", "SUSP_RF", "WHEEL_LR", "SUSP_LR", "WHEEL_RR", "SUSP_RR")]),
        ("DAMAGE", [("MIN_VELOCITY", 30), ("GAIN", 0.0004), ("MAX_DAMAGE", 0.05), ("DEBUG_LOG", 0)]),
    ])

    # ------------------------------------------------------------ tyres
    # AC: 抵抗力 = 荷重 * RR0 / 1000。同定値は減速度ベースなので回転慣性の分を掛けて力に直す
    rot = assumed["rotating_mass_factor"]
    c0, aero_k = resistance(p, var["resistance"], for_ac=True)  # バリエーションごとの走行抵抗（減速度の係数）
    # 惰行は1速のまま行う前提。エンジンフリクションの分をタイヤ・空気の抵抗から差し引く
    c0, aero_k, drag_err = subtract_engine_drag(c0, aero_k, p)
    rr0 = c0 / G * 1000.0 * rot
    grip = assumed["tyre_grip"]

    def tyre(inertia):
        return [
            ("NAME", "IRC ECO RUN"), ("SHORT_NAME", "ECO"),
            ("WIDTH", spec["tyre_width"]), ("RADIUS", radius), ("RIM_RADIUS", 0.203),
            ("ANGULAR_INERTIA", inertia),
            ("DAMP", tyre_damp), ("RATE", tyre_rate),
            ("DY0", grip), ("DY1", -0.03), ("DX0", grip), ("DX1", -0.03),
            ("WEAR_CURVE", "tyre_wear.lut"),
            ("SPEED_SENSITIVITY", 0.0), ("RELAXATION_LENGTH", 0.08),
            ("ROLLING_RESISTANCE_0", round(rr0, 4), "転がり抵抗係数×1000"),
            ("ROLLING_RESISTANCE_1", 0.0),
            ("ROLLING_RESISTANCE_SLIP", round(400 * rr0, 1)),
            ("FLEX", 0.0004), ("CAMBER_GAIN", 0.1), ("DCAMBER_0", 1.1), ("DCAMBER_1", -13),
            ("FRICTION_LIMIT_ANGLE", 6), ("XMU", 0.24),
            ("PRESSURE_STATIC", 80), ("PRESSURE_SPRING_GAIN", 0), ("PRESSURE_FLEX_GAIN", 0),
            ("PRESSURE_RR_GAIN", 0), ("PRESSURE_D_GAIN", 0), ("PRESSURE_IDEAL", 80),
            ("FZ0", 250), ("LS_EXPY", 0.85), ("LS_EXPX", 0.85), ("DY_REF", grip), ("DX_REF", grip),
            ("FLEX_GAIN", 0.02), ("FALLOFF_LEVEL", 0.9), ("FALLOFF_SPEED", 2), ("CX_MULT", 1.0),
            ("RADIUS_ANGULAR_K", 0.0), ("BRAKE_DX_MOD", 0.0), ("COMBINED_FACTOR", 2.0),
        ]

    thermal = [
        ("SURFACE_TRANSFER", 0.018), ("PATCH_TRANSFER", 0.00027), ("CORE_TRANSFER", 0.0012),
        ("INTERNAL_CORE_TRANSFER", 0.0045), ("FRICTION_K", 0.02), ("ROLLING_K", 0.02),
        ("PERFORMANCE_CURVE", "tyre_tcurve.lut"),
        ("GRAIN_GAMMA", 1), ("GRAIN_GAIN", 0), ("BLISTER_GAMMA", 1), ("BLISTER_GAIN", 0),
        ("COOL_FACTOR", 1.0), ("SURFACE_ROLLING_K", 0.1),
    ]
    files["tyres.ini"] = ini([
        ("HEADER", [("VERSION", 10)]),
        ("VIRTUALKM", [("USE_LOAD", 1)]),
        ("COMPOUND_DEFAULT", [("INDEX", 0)]),
        ("ADDITIONAL1", [("BLANKETS_TEMP", 25), ("PRESSURE_TEMPERATURE_GAIN", 0.0), ("CAMBER_TEMP_SPREAD_K", 1)]),
        ("FRONT", tyre(0.04)),
        ("REAR", tyre(0.03)),  # 実車の後1輪の慣性を仮想2輪に分ける
        ("THERMAL_FRONT", thermal),
        ("THERMAL_REAR", thermal),
    ])
    files["tyre_wear.lut"] = lut([(0, 100), (100000, 100)])     # 摩耗によるグリップ低下なし
    files["tyre_tcurve.lut"] = lut([(0, 1.0), (200, 1.0)])      # 温度によるグリップ変化なし

    # ------------------------------------------------------------ brakes（後輪のみ）
    files["brakes.ini"] = ini([
        ("HEADER", [("VERSION", 1)]),
        ("DATA", [
            ("MAX_TORQUE", assumed["brake_torque"]), ("FRONT_SHARE", 0.0, "ブレーキは後輪2系統のみ"),
            ("HANDBRAKE_TORQUE", 0), ("COCKPIT_ADJUSTABLE", 0), ("ADJUST_STEP", 0),
        ]),
    ])

    # ------------------------------------------------------------ aero
    # 抗力 = 0.5 * rho * v^2 * (CHORD*SPAN) * CD。CD=1 として面積に CdA を入れる。
    cda_ac = 2 * aero_k * mass * rot / assumed["ac_air_density"]
    files["aero.ini"] = ini([
        ("HEADER", [("VERSION", 3)]),
        ("WING_0", [
            ("NAME", "BODY"), ("CHORD", 1.0), ("SPAN", round(cda_ac, 5), "CdA [m2]（実走ログの惰行から同定）"),
            ("POSITION", vec(0, 0, 0)),
            ("LUT_AOA_CL", "wing_body_AOA_CL.lut"), ("LUT_GH_CL", ""), ("CL_GAIN", 0.0),
            ("LUT_AOA_CD", "wing_body_AOA_CD.lut"), ("LUT_GH_CD", ""), ("CD_GAIN", 1.0),
            ("ANGLE", 0),
            ("ZONE_FRONT_CL", 0), ("ZONE_FRONT_CD", 0), ("ZONE_REAR_CL", 0), ("ZONE_REAR_CD", 0),
            ("ZONE_LEFT_CL", 0), ("ZONE_LEFT_CD", 0), ("ZONE_RIGHT_CL", 0), ("ZONE_RIGHT_CD", 0),
            ("YAW_CL_GAIN", 0),
        ]),
    ])
    files["wing_body_AOA_CD.lut"] = lut([(-90, 1.0), (0, 1.0), (90, 1.0)])
    files["wing_body_AOA_CL.lut"] = lut([(-90, 0.0), (0, 0.0), (90, 0.0)])

    # ------------------------------------------------------------ その他（起動に必要な最小構成）
    files["electronics.ini"] = ini([
        ("ABS", [("SLIP_RATIO_LIMIT", 0.12), ("CURVE", ""), ("PRESENT", 0), ("ACTIVE", 0), ("RATE_HZ", 100)]),
        ("TRACTION_CONTROL", [("SLIP_RATIO_LIMIT", 0.1), ("CURVE", ""), ("PRESENT", 0), ("ACTIVE", 0),
                              ("RATE_HZ", 100), ("MIN_SPEED_KMH", 40)]),
    ])
    files["lods.ini"] = ini([
        ("COCKPIT_HR", [("DISTANCE_SWITCH", 6)]),
        ("LOD_0", [("FILE", car_id + ".kn5"), ("IN", 0), ("OUT", 2000)]),
    ])
    files["colliders.ini"] = ini([
        ("COLLIDER_0", [
            # 物理座標（重心基準）での箱
            ("CENTRE", vec(0, model["collider_centre"][1] - cg_h, model["collider_centre"][2] + gfx_z)),
            ("SIZE", vec(*model["collider_size"])),
        ]),
    ])
    files["ambient_shadows.ini"] = ini([
        ("SETTINGS", [("WIDTH", round(spec["width"] / 2 + 0.1, 3)), ("LENGTH", round(spec["length"] / 2 + 0.1, 3))]),
    ])
    files["driver3d.ini"] = ini([
        ("HEADER", [("VERSION", 2)]),
        # ドライバーを隠す処理は install.sh が driver_base_pos.knh を書き換えて行う（POSITION は効かない）
        ("MODEL", [("NAME", "driver_no_HANS"), ("POSITION", vec(0, 0, 0))]),
        ("STEER_ANIMATION", [("NAME", "steer.ksanim"), ("LOCK", assumed["steer_lock_deg"])]),
        ("SHIFT_ANIMATION", [("BLEND_TIME", 100), ("POSITIVE_TIME", 150), ("STATIC_TIME", 10),
                             ("NEGATIVE_TIME", 150), ("PRELOAD_RPM", limiter), ("INVERT_SHIFTING_HANDS", 0)]),
        ("HIDE_OBJECT_0", [("NAME", "DRIVER:HELMET")]),
        ("HIDE_OBJECT_1", [("NAME", "DRIVER:GEO_Driver_FACE")]),
        ("HIDE_OBJECT_2", [("NAME", "DRIVER:Gloves")]),
        ("HIDE_OBJECT_3", [("NAME", "DRIVER:suit")]),
        ("HEAD_MOVEMENT", [("FILTER", 0.15), ("MAX_G", 1.5), ("ROLL_MAX_DEG", 0), ("PITCH_MAX_DEG", 0),
                           ("YAW_MAX_DEG", 0)]),
    ])
    files["sounds.ini"] = ini([
        ("SKIDS", [("ENTRY_POINT", 0.45), ("MIX_VOLUME", 0.5), ("PITCH_BASE", 0.5), ("PITCH_GAIN", 0.1)]),
        ("WIND", [("SPEED_GAIN_0", 0.0005), ("SPEED_GAIN_1", 0.0002), ("VOLUME_GAIN", 0.9),
                  ("PITCH_REFERENCE", 30), ("PITCH_GAIN", 0.3)]),
        ("TYRE_ROLLING", [("SPEED_GAIN_0", 0.0), ("SPEED_GAIN_1", 0.0002), ("VOLUME_GAIN", 0.6),
                          ("PITCH_REFERENCE", 45), ("PITCH_GAIN", 0.2)]),
        ("BACKFIRE", [("MAXGAS", 0.4), ("MINRPM", 30000), ("MAXRPM", 31000), ("TRIGGERGAS", 0.8),
                      ("VOLUME_IN", 0.0), ("VOLUME_OUT", 0.0), ("VOLUME_SCALE_OUT", 1)]),
        ("BODY_WORK", [("MIN", 0.2), ("GAIN", 1)]),
        ("GEAR_EXT", [("DISTANCE_SCALE", 7)]),
        ("ENGINE", [("POSITION", "rear")]),
    ])
    files["cameras.ini"] = ini([
        ("CAMERA_0", [("POSITION", vec(0, 0.75, -1.2)), ("FORWARD", vec(0, -0.15, 0.99)), ("UP", vec(0, 0.99, 0.15)),
                      ("FOV", 60), ("EXPOSURE", 30), ("EXTERNAL_SOUND", 0)]),
        ("CAMERA_1", [("POSITION", vec(0.45, 0.35, 0.2)), ("FORWARD", vec(-0.15, -0.05, 0.99)), ("UP", vec(0, 1, 0)),
                      ("FOV", 60), ("EXPOSURE", 30), ("EXTERNAL_SOUND", 1)]),
        ("CAMERA_2", [("POSITION", vec(0, 0.6, 1.0)), ("FORWARD", vec(0, -0.1, -0.99)), ("UP", vec(0, 0.99, -0.1)),
                      ("FOV", 60), ("EXPOSURE", 30), ("EXTERNAL_SOUND", 1)]),
    ])
    # ダッシュカムの視点 = 実車のカウル上カメラ。車両座標 (+X 前, +Y 左, +Z 上) → AC (X=左, Y=上, Z=前)
    cx, cy, cz = build_model.COWL_CAMERA
    files["dash_cam.ini"] = ini([("DASH_CAM", [("POS", vec(cy, cz, cx), "カウル上カメラのレンズの位置"), ("EXP", 30)])])
    files["escmode.ini"] = ini([("SETTINGS", [("POSITION", vec(0, 1.0, 3.5)), ("FOV", 45)])])
    files["lights.ini"] = ini([("HEADER", [("VERSION", 3), ("FLASHING_BLINK_TIME", 0.2), ("FLASHING_REPEAT", 1),
                                           ("NO_LIGHT_SWITCH", 1)])])
    files["damage.ini"] = ini([
        ("SCRATCHES", [("MAX_SPEED", 20), ("MIN_SPEED", 0)]),
        ("OSCILLATIONS", [("ENABLED", 0)]),
        ("DAMAGE", [("INITIAL_LEVEL", 20)]),
    ])
    files["ai.ini"] = ini([
        ("HEADER", [("VERSION", 4)]),
        ("GEARS", [("UP", limiter - 200), ("DOWN", 500), ("SLIP_THRESHOLD", 1.1), ("GAS_CUTOFF_TIME", 0.0)]),
        ("PEDALS", [("GASGAIN", 2.0), ("BRAKE_HINT", 0.95), ("TRAIL_HINT", 1)]),
        ("STEER", [("STEER_GAIN", 1.2)]),
        ("LOOKAHEAD", [("BASE", 16), ("GAS_BRAKE_LOOKAHEAD", 0)]),
        ("ULTRA_GRIP", [("VALUE", 1.2)]),
        ("PHYSICS_HINTS", [("AERO_HINT", 1)]),
        ("TYRES", [("HINT", 1)]),
    ])
    files["setup.ini"] = ini([("DISPLAY_METHOD", [("SHOW_CLICKS", 0)])])
    files["fuel_cons.ini"] = ini([("FUEL_EVAL", [("KM_PER_LITER", idn["km_per_liter"] / 1000.0, "この車の燃料の単位は ml")])])
    # 炎は出さない（[FLAME_n] を定義しない）。空のファイルだと AC が [HEADER] INTENSITY が無いと errors.txt に書く
    files["flames.ini"] = ini([
        ("HEADER", [("EDIT_MODE", 0), ("INTENSITY", 0), ("EDIT_BIG", 0), ("EDIT_STATE", 0),
                    ("BURN_FUEL_MULT", 0), ("FLASH_THRESHOLD", 7)]),
    ])
    for empty in ("mirrors.ini", "analog_instruments.ini", "digital_instruments.ini",
                  "blurred_objects.ini", "wing_animations.ini", "extra_animations.ini", "suspension_graphics.ini"):
        files[empty] = ""

    for name, text in files.items():
        with open(os.path.join(data, name), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(text)

    # ------------------------------------------------------------ ui
    peak_t = max(t for _, t in curve)
    powers = [(r, t * r * 2 * math.pi / 60 / 745.7) for r, t in curve]  # 馬力
    peak_p = max(pw for _, pw in powers)
    ui = {
        "name": var["name"],
        "brand": "EMC",
        "description": (
            "ホンダエコマイレッジチャレンジ参戦車両 HUROSIKI（2025年仕様）。<br><br>"
            "前2輪・後1輪、CFRPモノコック、4サイクルFIエンジン、遠心クラッチ、ギヤ比 %.1f。<br>"
            "加速力はモビリティリゾートもてぎ オーバルコースの実走ログ（%.0f km/L）から同定。<br>"
            "走行抵抗: %s。<br><br>"
            "走り方: 全開で加速し、あとはアクセルを離して惰行する。EMC Logger アプリが加速・停止の合図を出す。"
            % (spec["gear_ratio"], idn["km_per_liter"], var["note"])),
        "tags": ["eco", "mileage", "prototype", "three-wheeler", "rwd", "Japan"],
        "class": "street",
        "specs": {
            "bhp": "%.1fbhp" % peak_p,
            "torque": "%.1fNm" % peak_t,
            "weight": "%.0fkg" % spec["car_mass"],
            "topspeed": "40km/h",
            "acceleration": "--",
            "pwratio": "%.0fkg/hp" % (spec["car_mass"] / peak_p),
            "range": int(idn["km_per_liter"]),
        },
        "torqueCurve": [[r, round(t, 2)] for r, t in curve],
        "powerCurve": [[r, round(pw, 2)] for r, pw in powers],
        "country": "Japan",
        "author": "Tomohiro Kusu",
        "version": "0.1",
        "url": "",
        "year": 2025,
    }
    with open(os.path.join(car_dir, "ui", "ui_car.json"), "w", encoding="utf-8") as f:
        json.dump(ui, f, ensure_ascii=False, indent=2)
    with open(os.path.join(car_dir, "skins", model["skin"], "ui_skin.json"), "w", encoding="utf-8") as f:
        json.dump({"skinname": model["skin_name"], "drivername": "", "country": "Japan", "team": "", "number": "0",
                   "priority": 1}, f, ensure_ascii=False, indent=2)

    print("生成しました: %s（%s）" % (car_dir, var["note"]))
    print("  総重量 %.1f kg / タイヤ半径 %.4f m / ギヤ比 %.1f" % (mass, radius, spec["gear_ratio"]))
    print("  CdA(AC) %.4f m2 / RR0 %.2f / CONSUMPTION %.3e" % (
        cda_ac, rr0, idn["consumption"] * tune["consumption_scale"]))
    print("  1速のまま惰行したときの減速度の狙いとのずれ 最大 %.4f m/s2" % drag_err)
    print("  最大トルク %.2f Nm / 最高出力 %.2f hp (%.0f W)" % (peak_t, peak_p, peak_p * 745.7))
    return car_dir


if __name__ == "__main__":
    build()
