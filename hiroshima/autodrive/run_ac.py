#!/usr/bin/env python3
"""AC を自動運転で 1 回走らせる。設定ファイルは退避し、終わったら（異常終了でも）元に戻す。

使い方: python3 run_ac.py <plan.json> <出力フォルダ> [--record]
Steam が起動している必要がある。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time

import driver
import vpad

HOME = os.path.expanduser("~")
STEAM = os.path.join(HOME, ".local/share/Steam")
AC = os.path.join(STEAM, "steamapps/common/assettocorsa")
COMPAT = os.path.join(STEAM, "steamapps/compatdata/244210")
DOCS = os.path.join(COMPAT, "pfx/drive_c/users/steamuser/Documents/Assetto Corsa")
CFG = os.path.join(DOCS, "cfg")
PROTON = os.path.join(STEAM, "compatibilitytools.d/GE-Proton11-1")
RUNTIME = os.path.join(STEAM, "steamapps/common/SteamLinuxRuntime_4")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
APP_SRC = os.path.join(HERE, "ac_app/emc_autodrive")
APP_DST = os.path.join(AC, "apps/python/emc_autodrive")
KEEP = ("race.ini", "video.ini", "controls.ini", "python.ini", "assists.ini", "gameplay.ini", "launcher.ini", "camera_onboard.ini", "acos.ini")
EMC_DIR = os.path.join(AC, "apps/python/emc_logger")
SAVED_STRATEGY = "emc_strategy__"   # 退避した EMC Logger の設定（後ろに元のファイル名を付ける）
VIEW_DIR = os.path.join(CFG, "cars/emc_hurosiki")     # 視点の設定。元は無いので、終わったら消す
COWL_FOV = 62      # カウル上カメラで撮るときの縦の画角 [deg]（下へ 8.0°・縦 40.9° の範囲が入る 57° に、傾きの余裕を足した値）
PPFILTER = "emc_autodrive"     # 自動露出の上限を変えた ppfilter（plan の exposure_max があるときだけ使う）
BACKUP = os.path.join(HERE, "cfg_backup")     # 中断しても次回の起動時に戻せるよう、消えない場所に置く


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def save_cfg():
    if os.path.isdir(BACKUP):
        restore_cfg()      # 前回が中断していたら、先に元へ戻す
    os.makedirs(BACKUP)
    if os.path.isdir(VIEW_DIR):
        shutil.rmtree(BACKUP)
        sys.exit("この車の視点の設定がすでにあるので中止します: " + VIEW_DIR)
    open(os.path.join(BACKUP, "view.missing"), "w").close()
    for n in KEEP:
        if os.path.exists(os.path.join(CFG, n)):
            shutil.copy2(os.path.join(CFG, n), os.path.join(BACKUP, n))


def restore_cfg():
    if not os.path.isdir(BACKUP):
        return
    if os.path.exists(os.path.join(BACKUP, "view.missing")):
        shutil.rmtree(VIEW_DIR, ignore_errors=True)
        os.remove(os.path.join(BACKUP, "view.missing"))
    for n in [n for n in os.listdir(BACKUP) if n.startswith(SAVED_STRATEGY)]:
        saved, dst = os.path.join(BACKUP, n), os.path.join(EMC_DIR, "strategies", n[len(SAVED_STRATEGY):])
        shutil.copy2(saved, dst)
        if digest(saved) != digest(dst):
            print("EMC Logger の設定を戻せませんでした（控え: %s）" % saved)
            return
        os.remove(saved)
    bad = []
    for n in os.listdir(BACKUP):
        shutil.copy2(os.path.join(BACKUP, n), os.path.join(CFG, n))
        if digest(os.path.join(BACKUP, n)) != digest(os.path.join(CFG, n)):
            bad.append(n)
    if bad:
        print("戻せなかった設定があります: %s（控え: %s）" % (bad, BACKUP))
        return
    shutil.rmtree(BACKUP)
    print("AC の設定を元に戻しました（%d ファイル、ハッシュ一致）" % len([n for n in KEEP if os.path.exists(os.path.join(CFG, n))]))


def edit(name, changes):
    """ini の値だけを置き換える。changes = {(セクション, キー): 値}"""
    path = os.path.join(CFG, name)
    raw = open(path, "rb").read()
    text = raw.decode("utf-8-sig", "replace")
    nl = "\r\n" if "\r\n" in text else "\n"
    sec, out, left = "", [], dict(changes)
    for line in text.splitlines():
        m = re.match(r"\s*\[(.+?)\]", line)
        if m:
            for (s, k) in [c for c in left if c[0] == sec]:
                out.append("%s=%s" % (k, left.pop((s, k))))
            sec = m.group(1)
        else:
            m = re.match(r"\s*([^=;]+?)\s*=", line)
            if m and (sec, m.group(1)) in left:
                line = "%s=%s" % (m.group(1), left.pop((sec, m.group(1))))
        out.append(line)
    for (s, k), v in left.items():
        out += (["[%s]" % s] if s != sec else []) + ["%s=%s" % (k, v)]
        sec = s
    open(path, "wb").write((nl.join(out) + nl).encode("utf-8"))


def write_race(plan):
    """1 台だけの練習走行。気温 25℃・無風・路面グリップ 100%（車両の合わせ込みと同じ条件）。空模様は plan["weather"]（既定は晴れ）。"""
    blocks = []
    for b in re.split(r"(?m)^(?=\[)", open(os.path.join(BACKUP, "race.ini"), encoding="utf-8-sig").read()):
        name = (re.match(r"\[(.+?)\]", b) or [None, ""])[1]
        if re.match(r"(CAR_[1-9]|SESSION_)", name):
            continue
        blocks.append(b.rstrip("\r\n"))
    text = "\n\n".join(x for x in blocks if x.strip())
    open(os.path.join(CFG, "race.ini"), "w", encoding="utf-8").write(text + "\n")
    skin = sorted(os.listdir(os.path.join(AC, "content/cars", plan["car"], "skins")))[0]  # 車両の最初のスキン
    edit("race.ini", {
        ("RACE", "TRACK"): plan.get("track", "emc_hiroshima"), ("RACE", "CONFIG_TRACK"): "", ("RACE", "MODEL"): plan["car"],
        ("RACE", "CARS"): 1, ("RACE", "SKIN"): skin, ("RACE", "PENALTIES"): 0, ("RACE", "RACE_LAPS"): 0,
        ("CAR_0", "MODEL"): "-", ("CAR_0", "SKIN"): skin, ("CAR_0", "SETUP"): "",
        ("CAR_0", "BALLAST"): 0, ("CAR_0", "RESTRICTOR"): 0,
        ("TEMPERATURE", "AMBIENT"): 25, ("TEMPERATURE", "ROAD"): 25, ("WEATHER", "NAME"): plan.get("weather", "3_clear"),
        ("WIND", "SPEED_KMH_MIN"): 0, ("WIND", "SPEED_KMH_MAX"): 0,
        ("LIGHTING", "SUN_ANGLE"): plan.get("sun_angle", "-16.00"), ("LIGHTING", "TIME_MULT"): "0.0",
        ("DYNAMIC_TRACK", "SESSION_START"): 100, ("DYNAMIC_TRACK", "RANDOMNESS"): 0,
        ("GHOST_CAR", "RECORDING"): 0, ("GHOST_CAR", "PLAYING"): 0, ("REPLAY", "ACTIVE"): 0, ("REMOTE", "ACTIVE"): 0,
        ("BENCHMARK", "ACTIVE"): 0,
        ("SESSION_0", "NAME"): "Practice", ("SESSION_0", "TYPE"): 1, ("SESSION_0", "DURATION_MINUTES"): 0,
        ("SESSION_0", "SPAWN_SET"): plan.get("spawn", "START"), ("SESSION_0", "LAPS"): 0,
    })


def use_emc_logger(plan_path, plan):
    """EMC Logger を表示する。計画の隣に strategy_emc_logger.json があれば、合図の設定をこの走行の間だけ差し替える。"""
    src = os.path.join(os.path.dirname(os.path.abspath(plan_path)), "strategy_emc_logger.json")
    name = "%s__%s.json" % (plan.get("track", "emc_hiroshima"), plan["car"])
    if os.path.exists(src):
        shutil.copy2(os.path.join(EMC_DIR, "strategies", name), os.path.join(BACKUP, SAVED_STRATEGY + name))
        shutil.copyfile(src, os.path.join(EMC_DIR, "strategies", name))
    edit("python.ini", {("EMC_LOGGER", "ACTIVE"): 1})
    for desk in range(4):
        edit("acos.ini", {("DESK_%d_FORM_EMC Logger" % desk, k): v for k, v in
                          (("POSX", 16), ("POSY", 176), ("VISIBLE", 1), ("BLOCKED", 1), ("SCALE", 0.8))})


def write_cfg(plan, vr=False, camera="driver"):
    write_race(plan)
    # VR では OpenVR で描画し、画面のウィンドウはヘッドセットの映像の写し（録画はこれを撮る）
    edit("video.ini", {("CAMERA", "MODE"): "OPENVR" if vr else "DEFAULT", ("VIDEO", "FULLSCREEN"): 0, ("VIDEO", "WIDTH"): 1920,
                       ("VIDEO", "HEIGHT"): 1080, ("VIDEO", "VSYNC"): 0, ("VIDEO", "FPS_CAP_MS"): plan.get("fps_cap_ms", 8),
                       ("ASSETTOCORSA", "HIDE_STEER"): 1})
    edit("assists.ini", {("ASSISTS", "IDEAL_LINE"): 0, ("ASSISTS", "AUTO_CLUTCH"): 0, ("ASSISTS", "AUTO_SHIFTER"): 0,
                         ("ASSISTS", "AUTO_BLIP"): 0, ("ASSISTS", "FUEL_RATE"): 1, ("ASSISTS", "DAMAGE"): 0,
                         ("ASSISTS", "TYRE_WEAR"): 0})
    edit("python.ini", {(s, "ACTIVE"): 0 for s in ("CHAT", "ACNOTIFY", "GMETER", "EMC_LOGGER")})
    edit("python.ini", {("EMC_AUTODRIVE", "ACTIVE"): 1})
    # 仮想ゲームパッドの値を、加工せずにそのまま操舵・アクセルへ渡す
    edit("controls.ini", {("HEADER", "INPUT_METHOD"): "X360", ("ADVANCED", "COMBINE_WITH_KEYBOARD_CONTROL"): 0,
                          ("X360", "STEER_GAMMA"): 1, ("X360", "STEER_FILTER"): 0, ("X360", "SPEED_SENSITIVITY"): 0,
                          ("X360", "STEER_DEADZONE"): 0, ("X360", "STEER_SPEED"): 1, ("X360", "RUMBLE_INTENSITY"): 0,
                          ("X360", "JOYPAD_INDEX"): 0, ("X360", "STEER_THUMB"): "LEFT", ("GEARUP", "XBOXBUTTON"): "A",
                          ("GEARDN", "XBOXBUTTON"): "X"})
    # 画面の部品を消す
    path = os.path.join(CFG, "acos.ini")
    text = open(path, encoding="utf-8-sig").read()
    text = re.sub(r"(?m)^VISIBLE=1", "VISIBLE=0", text)
    open(path, "w", encoding="utf-8").write(text)
    edit("gameplay.ini", {("TIME_DIFFERENCE", "IS_ACTIVE"): 0, ("OVERLAY_LEADERBOARD", "ACTIVE"): 0,
                          ("DAMAGE_DISPLAYER", "IS_ACTIVE"): 0, ("DRIVER_NAME_DISPLAYER", "IS_ACTIVE"): 0,
                          ("STEERING_CENTERED_NOTIFICATION", "ACTIVE"): 0, ("VIRTUAL_MIRROR", "ACTIVE"): 0})
    # 計画に eye が無ければ、車両データの運転者の目の位置（car.ini の DRIVEREYES）のまま
    if plan.get("eye") is not None:
        os.makedirs(VIEW_DIR, exist_ok=True)
        open(os.path.join(VIEW_DIR, "view.ini"), "w").write(
            "[DRIVER_EYES_POSITION]\nDRIVEREYES=%s\n\n[CAMERA]\nON_BOARD_PITCH_ANGLE=%s\n" % (
                ",".join("%.4f" % v for v in plan["eye"]), plan.get("eye_pitch", 0.0)))
    # ダッシュカムの画角も、車内視点と同じこの FOV（縦）になる。ダッシュカムは下へ向けられないので、
    # カウル上カメラでは実車のカメラ（下へ 8.0°、縦 40.9°）の写る範囲がすべて入る広さにする
    edit("camera_onboard.ini", {("MODE", "FOV"): COWL_FOV if camera == "cowl" else plan["fov"]})
    edit("camera_onboard.ini", {("GFORCES", "MIX"): "0,0,0", ("SHAKE", "SCALE"): "0,0,0"})
    if plan.get("exposure_max"):
        # 車内視点では、暗い車内に合わせて自動露出が上がり（標準の上限 0.5）、窓の外が真っ白に飛ぶ。
        # 上限だけを変えた ppfilter を作って使う（video.ini は終わったら元に戻る。ppfilter のファイルは残しても害はない）
        pp = os.path.join(AC, "system/cfg/ppfilters")
        text = open(os.path.join(pp, "default.ini"), encoding="utf-8", errors="replace").read()
        text = re.sub(r"(?ms)(\[AUTO_EXPOSURE\].*?^MAX=)[^;\r\n]*", lambda m: m.group(1) + "%s " % plan["exposure_max"], text)
        open(os.path.join(pp, PPFILTER + ".ini"), "w", encoding="utf-8").write(text)
        edit("video.ini", {("POST_PROCESS", "FILTER"): PPFILTER})


def launch(vr=False):
    # ROS などの PYTHONPATH が AC 内蔵の Python 3.3 に渡ると起動時に落ちるので、必要な変数だけを渡す
    keep = ("HOME", "USER", "LOGNAME", "PATH", "LANG", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE",
            "XDG_DATA_DIRS", "XDG_CURRENT_DESKTOP", "DBUS_SESSION_BUS_ADDRESS", "SHELL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update({
        "STEAM_COMPAT_DATA_PATH": COMPAT, "STEAM_COMPAT_CLIENT_INSTALL_PATH": STEAM,
        "STEAM_COMPAT_APP_ID": "244210", "SteamAppId": "244210", "SteamGameId": "244210",
        "STEAM_COMPAT_INSTALL_PATH": AC, "STEAM_COMPAT_LIBRARY_PATHS": os.path.join(STEAM, "steamapps"),
        "STEAM_COMPAT_TOOL_PATHS": PROTON + ":" + RUNTIME, # CSP（dwrite.dll）はこの環境ではパッチに失敗して確認のダイアログで止まるので、この起動だけ読み込まない
        "WINEDLLOVERRIDES": "dwrite=b", "PROTONFIXES_DISABLE": "1",
        # Steam が仮想パッドから作る複製（28de:11ff）を無視し、自分のパッドだけを見せる
        "SDL_GAMECONTROLLER_IGNORE_DEVICES": "0x28de/0x11ff",
    })
    if os.environ.get("AC_WINEDEBUG"):      # 起動の調査用
        env["WINEDEBUG"] = os.environ["AC_WINEDEBUG"]
    if vr:
        # ac_launch_vr.sh と同じ: xrizer（OpenVR → OpenXR）で WiVRn のランタイムにつなぐ
        env.update({
            "VR_OVERRIDE": os.path.join(REPO, "xrizer"),
            "XR_RUNTIME_JSON": os.path.join(REPO, "wivrn_absolute_runtime.json"),
            "PRESSURE_VESSEL_FILESYSTEMS_RW": "/run/user/%d/wivrn" % os.getuid(),
            "PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES": "1",
        })
    cmd = [os.path.join(RUNTIME, "_v2-entry-point"), "--verb=waitforexitandrun", "--",
           os.path.join(PROTON, "proton"), "waitforexitandrun", os.path.join(AC, "acs.exe")]
    return subprocess.Popen(cmd, cwd=AC, env=env, stdout=open(os.path.join(HERE, "proton.log"), "w"),
                            stderr=subprocess.STDOUT, start_new_session=True)


REC_SINK = "ac_record"     # VR のときの録画用の中継の出力


def vr_audio_modules():
    """中継の出力と、そこから WiVRn へ流すループバックのモジュール番号（前回の中断で残ったものも含む）。"""
    out = subprocess.run(["pactl", "list", "short", "modules"], capture_output=True, text=True).stdout
    return [l.split()[0] for l in out.splitlines()
            if "sink_name=%s " % REC_SINK in l + " " or "source=%s.monitor" % REC_SINK in l]


def vr_audio_on():
    """音をヘッドセットへ流しつつ、録画できるようにする。

    wivrn.sink のモニターは何も流れてこない（無音で録れる）ので、AC の音はいったん中継の出力
    ac_record に出し、そのモニターを録画しながら、ループバックで wivrn.sink へ流す。
    AC は起動時の既定の出力を使うので、起動前に既定を ac_record にしておく。
    """
    vr_audio_off(None)
    subprocess.run(["pactl", "load-module", "module-null-sink", "sink_name=" + REC_SINK,
                    "sink_properties=device.description=AC_Record"], capture_output=True, check=True)
    subprocess.run(["pactl", "load-module", "module-loopback", "source=%s.monitor" % REC_SINK, "sink=wivrn.sink",
                    "latency_msec=30"], capture_output=True)
    subprocess.run(["pactl", "set-default-sink", REC_SINK], capture_output=True)


def vr_audio_off(sink):
    """既定の出力を元に戻し、中継の出力を片付ける。"""
    if sink and sink != REC_SINK:
        subprocess.run(["pactl", "set-default-sink", sink], capture_output=True)
    for m in reversed(vr_audio_modules()):
        subprocess.run(["pactl", "unload-module", m], capture_output=True)


def game_pids():
    """動いている AC 本体（プロセス名が完全一致し、自分のユーザーのもの）の PID。"""
    out = set()
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                if os.stat("/proc/" + d).st_uid == os.getuid() and open("/proc/%s/comm" % d).read().strip() in (
                        "acs.exe", "AssettoCorsa.ex", "AssettoCorsa.exe", "Content Manage",
                        "AssettoCorsa.up"):  # AssettoCorsa.exe に置いた Content Manager が更新用の名前で動いているとき
                    out.add(int(d))
            except OSError:
                pass
    return out


def kill_game(proc, before):
    """このスクリプトが起動した AC だけを止める（起動前から動いていたものには触れない）。"""
    for pid in game_pids() - before:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    time.sleep(3)
    try:
        os.killpg(proc.pid, signal.SIGKILL)     # start_new_session で作った自分のグループ
    except ProcessLookupError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("out")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--emc-logger", action="store_true", help="EMC Logger の運転支援を表示する")
    ap.add_argument("--report", type=float, default=10, help="経過を表示する間隔 [s]")
    ap.add_argument("--vr", action="store_true", help="WiVRn（Meta Quest）の VR で走らせる（ac_launch_vr.sh と同じ設定）")
    ap.add_argument("--shots", default="", help="静止画を撮る時刻 [s]（走行開始から、カンマ区切り）")
    ap.add_argument("--camera", choices=("driver", "cowl"), default="driver",
                    help="視点。driver = 運転者の目（既定）、cowl = カウル上カメラ（車のダッシュカム）")
    a = ap.parse_args()
    if subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode:
        sys.exit("Steam を起動してください")
    before = game_pids()
    if before:
        sys.exit("AC または Content Manager が起動中です。終了してから実行してください")
    if a.vr and not os.path.exists("/run/user/%d/wivrn/comp_ipc" % os.getuid()):
        sys.exit("WiVRn のサーバーが動いていません。WiVRn を起動して Quest をつないでから実行してください")
    plan = json.load(open(a.plan))
    os.makedirs(a.out, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    save_cfg()
    emc_logs = set(os.listdir(os.path.join(EMC_DIR, "logs")))
    proc = None
    a.rec = None
    a.pad = vpad.Pad()
    sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout.strip()
    time.sleep(1)
    try:
        if a.vr:
            vr_audio_on()
        write_cfg(plan, a.vr, a.camera)
        if a.emc_logger:
            use_emc_logger(a.plan, plan)
        shutil.rmtree(APP_DST, ignore_errors=True)
        shutil.copytree(APP_SRC, APP_DST)
        with open(os.path.join(APP_DST, "app.cfg"), "w") as f:
            f.write("k=%r\nlim=%r\ncam=%d\n" % (plan["consumption"], plan["limiter"], 4 if a.camera == "cowl" else 0))
        proc = launch(a.vr)
        ok = drive(a, plan, proc)
        print("結果:", "完走" if ok else "未完走")
    finally:
        if a.rec:
            stop_record(a.rec)
        a.pad.close()
        if proc and proc.poll() is None:
            kill_game(proc, before)
        for n in ("log.csv",):
            if os.path.exists(os.path.join(APP_DST, n)):
                shutil.copy(os.path.join(APP_DST, n), os.path.join(a.out, n))
        shutil.copy(a.plan, os.path.join(a.out, "plan.json")) if os.path.abspath(a.plan) != os.path.abspath(os.path.join(a.out, "plan.json")) else None
        # この走行で EMC Logger が作ったログは、普段の記録に混ざらないように出力フォルダへ移す
        for n in set(os.listdir(os.path.join(EMC_DIR, "logs"))) - emc_logs:
            shutil.move(os.path.join(EMC_DIR, "logs", n), os.path.join(a.out, n))
        shutil.rmtree(APP_DST, ignore_errors=True)     # 普段の起動で動かないように外す
        restore_cfg()
        if a.vr:
            vr_audio_off(sink)


def window():
    """AC のウィンドウ番号。ほかのウィンドウや通知が写らないように、このウィンドウだけを撮る。"""
    ids = xdo("search", "--onlyvisible", "--name", "^Assetto Corsa$").split()
    return ids[-1] if ids else None


def grab_input():
    w = window()
    return ["-f", "x11grab"] + (["-window_id", w] if w else []) + ["-framerate", "60", "-draw_mouse", "0", "-video_size", "1920x1080", "-i", ":0.0"]


def shot(path, wait=True):
    cmd = ["ffmpeg", "-v", "error", "-y"] + grab_input() + ["-frames:v", "1", path]
    (subprocess.run if wait else subprocess.Popen)(cmd)


def xdo(*args):
    return subprocess.run(["xdotool"] + [str(x) for x in args], capture_output=True, text=True).stdout.strip()


def blocking_dialog():
    """起動を止めるダイアログ（CSP のエラーなど）が出ていれば、その題名。自動では押さない。"""
    for name in ("Custom Shaders Patch", "Assetto Corsa.*[Ee]rror", "Wine.*Error"):
        w = xdo("search", "--onlyvisible", "--name", name).split()
        if w:
            return xdo("getwindowname", w[-1])
    return None


def focus_game():
    """AC のウィンドウを前面にし、本当に前面になったかを返す。なっていなければクリックしない。"""
    w = window()
    if not w:
        return False
    xdo("windowactivate", "--sync", w)
    time.sleep(0.5)
    return xdo("getactivewindow") == w


def drive(a, plan, proc):
    """起動を待ち、走らせ、終わるまで操縦する。"""
    st = driver.State(os.path.join(APP_DST, "state.txt"))
    pad, rec = a.pad, None
    t0 = time.time()
    while st.read() is None:
        time.sleep(0.5)
        dlg = blocking_dialog()
        if dlg:
            print("ダイアログが出たので中止します:", dlg)
            return False
        if proc.poll() is not None or time.time() - t0 > 180:
            print("AC が起動しません（%.0f 秒）" % (time.time() - t0))
            shot(os.path.join(a.out, "debug.png"))
            return False
    print("%5.1f 秒: AC が起動" % (time.time() - t0), flush=True)
    time.sleep(plan["wait_s"])
    shot(os.path.join(a.out, "menu.png"))
    # 左端の「運転」ボタンを押して走行画面へ移り、1 速に入れる（認識が遅れることがあるので数回試す）
    s = None
    for _ in range(4):
        if not focus_game():
            print("AC のウィンドウが前面にならないので、クリックせずに中止します")
            return False
        xdo("mousemove", 55, 176, "click", 1)
        time.sleep(2)
        xdo("mousemove", 960, 1079)
        pad.set(0.02, 0, 0)
        pad.set(0, 0, 0)
        time.sleep(2)
        for _ in range(4):
            s = st.read()
            if s and s["gear"] == 2:
                break
            pad.press("A")
            time.sleep(0.5)
        if s and s["gear"] == 2:
            break
    s = st.read()
    print("%5.1f 秒: ギヤ %s 位置 (%.2f, %.2f)" % (time.time() - t0, s and s["gear"], s["x"], s["z"]), flush=True)
    shot(os.path.join(a.out, "ready.png"))
    if not s or s["gear"] != 2:
        return False
    if a.camera == "cowl":
        # 走行画面に入ると追跡カメラ（ドライブ用カメラの 0 番）になる。F1 は 追跡 → 遠い追跡 → ボンネット →
        # バンパー → ダッシュカム の順に切り替えるので、4 回押してダッシュカム（この車ではカウル上カメラ）にする
        for _ in range(4):
            if not focus_game():
                print("AC のウィンドウが前面にならないので、視点を切り替えられません")
                return False
            xdo("key", "F1")
            time.sleep(0.5)
        shot(os.path.join(a.out, "camera.png"))
    if a.record:
        a.rec = start_record(os.path.join(a.out, "raw.mkv"))
        time.sleep(4)
    d = driver.Driver(plan)
    shots = [float(x) for x in a.shots.split(",") if x]
    last_n, stuck, wall, stamp, result = -1, 0.0, time.time(), time.time(), False
    trace = open(os.path.join(a.out, "driver.csv"), "w")
    trace.write("t,sim_t,wall,station,lateral,kmh,steer_cmd,gas_cmd,burst,fuel,starts\n")
    report = 0
    while proc.poll() is None:
        s = st.read()
        if s is None or s["n"] == last_n:
            time.sleep(0.001)
            if time.time() - stamp > 20:
                print("状態の更新が止まりました")
                break
            continue
        dt = time.time() - stamp
        stamp, last_n = time.time(), s["n"]
        steer, gas = d.step(s, min(dt, 0.1))
        pad.set(steer, gas, d.brake)
        t = s["t"] - d.t0
        trace.write("%.4f,%.4f,%.4f,%.2f,%.3f,%.2f,%.4f,%d,%d,%.5f,%d\n" % (
            t, s["t"], stamp, d.prog, d.lateral, s["kmh"], steer, gas, d.burst, s["fuel"] - d.f0, d.starts))
        if t >= report:
            print("  %6.1f 秒 断面 %7.1f 速度 %5.2f 横ずれ %+.2f 燃料 %.3f 始動 %d" % (
                t, d.prog, s["kmh"], d.lateral, s["fuel"] - d.f0, d.starts), flush=True)
            report += a.report
        while shots and t >= shots[0]:
            shot(os.path.join(a.out, "shot_%03d.png" % shots.pop(0)), wait=False)
        stuck = stuck + dt if s["kmh"] < 1 and t > 20 else 0.0
        if d.prog >= plan["race_stations"] or (plan.get("end_t") is not None and t >= plan["end_t"]):
            result = True       # ルートの終わりか、再生の終わりの時刻（実走の再生）
            break
        if stuck > 5 or t > plan["max_time"] or abs(d.lateral) > 6:
            print("中断: 停止 %.1f 秒 / 時間 %.1f 秒 / 横ずれ %.2f m" % (stuck, t, d.lateral))
            break
    trace.close()
    if d.t0 is not None and s:
        with open(os.path.join(a.out, "result.json"), "w") as f:
            json.dump({"finished": result, "time": s["t"] - d.t0, "fuel_ml": s["fuel"] - d.f0, "dist": s["dist"] - d.d0,
                       "starts": d.starts, "station": d.prog, "t0_sim": d.t0, "events": d.events}, f)
        print("時間 %.2f 秒 燃料 %.4f ml 距離 %.1f m 始動 %d" % (s["t"] - d.t0, s["fuel"] - d.f0, s["dist"] - d.d0, d.starts))
    # ゴール後は惰行してから止める（録画の余韻）
    end = time.time() + (plan["quit_after_s"] if result else 1)
    while time.time() < end and proc.poll() is None:
        s = st.read()
        if s and d.idx is not None:
            pad.set(d.step(s, 0.016)[0], 0, 0.0 if time.time() < end - 4 else 0.3)
        time.sleep(0.01)
    return result


def start_record(path):
    sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout.strip()
    print("録画するウィンドウ:", window())
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-y", "-thread_queue_size", "1024"] + grab_input() + [
           "-thread_queue_size", "1024", "-f", "pulse", "-i", sink + ".monitor",
           "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "24", "-b:v", "0", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", path]
    print("録画を開始:", path, flush=True)
    # 入力ごとの開始時刻（実時刻）が ffmpeg の出力に出るので、記録との同期に使う
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=open(os.path.join(os.path.dirname(path), "ffmpeg.log"), "w"), start_new_session=True)


def stop_record(rec):
    try:
        rec.stdin.write(b"q")
        rec.stdin.flush()
        rec.wait(20)
    except Exception:
        rec.terminate()


if __name__ == "__main__":
    main()
