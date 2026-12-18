#!/usr/bin/env python3
"""USB でつないだ Android 端末に SmsForwarder を入れ、この GAS へ転送する設定まで済ませる。

    python tools/provision_phone.py --identify   # SIM 番号を読み、台帳から端末名・SIM 名を出すだけ
    python tools/provision_phone.py              # インストール〜設定〜Test 送信まで
    python tools/provision_phone.py --device C4 --sim1 A --sim2 B   # 台帳を使わず名前を直接指定

前提:
- 端末は USB デバッグ許可済み（adb devices で device になっている）
- 個人の設定は ~/Dropbox/.config/sms-forwarder/provision.json（リポジトリに置かない）
    {"ledger_spreadsheet": "<台帳ID>", "ledger_sheet": "TelNo",
     "forwarder_spreadsheet": "<settings シートのあるスプシID>"}
  台帳は A 列 = SIM 名、D 列 = 電話番号、F 列 = 端末名、G 列 = SIM を挿している端末
  （G が - なら F と同じ端末。G が空なら F が太字のときだけ F に挿さっている）
- SIM に番号が書かれておらず読めないスロットは、台帳でその端末に挿さっている SIM のうち
  残りが 1 枚だけならそれを当てる
- スプシの読み取りは google-workspace スキルの sheets_rest.py を使う

アプリ内の設定は SmsForwarder の UI を adb で操作して入れる（アプリの保存領域には root なしで書けないため）。
既にある Sender / Rule は作り直さない。
インストール中に Play プロテクトの「有害なアプリ」警告が出たら「インストールする」を自動で選ぶ。
PIN（画面ロック）を求められたときだけ人を呼んで、入力されるまで待つ。
"""
from __future__ import annotations

import argparse
import base64
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

PKG = "cn.ppps.forwarder"
SENDER_NAME = "gas-sms"
WEB_PARAMS = ("token={token}&device=[device_mark]&sim=[card_slot]&from=[from]"
              "&body=[org_content]&received_at=[receive_time]")
CONFIG = Path.home() / "Dropbox/.config/sms-forwarder/provision.json"
SHEETS_CLI = Path.home() / ".claude/skills/google-workspace/scripts/sheets_rest.py"
PERMS = ["RECEIVE_SMS", "READ_SMS", "SEND_SMS", "READ_PHONE_STATE", "READ_PHONE_NUMBERS",
         "READ_CALL_LOG", "READ_CONTACTS", "POST_NOTIFICATIONS"]


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------- adb ----------

def find_adb() -> str:
    for name in ("adb", "adb.exe"):
        for d in os.environ.get("PATH", "").split(os.pathsep):
            p = Path(d) / name
            if p.is_file():
                return str(p)
    hits = glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%/Microsoft/WinGet/Packages/Google.PlatformTools_*/platform-tools/adb.exe"))
    if hits:
        return hits[0]
    sys.exit("adb が見つかりません。winget install --id Google.PlatformTools -e で入れてください")


class Adb:
    def __init__(self, serial: str | None):
        self.bin = find_adb()
        self.serial = serial

    def run(self, *args: str, check: bool = True) -> str:
        cmd = [self.bin] + (["-s", self.serial] if self.serial else []) + list(args)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if check and r.returncode != 0:
            raise RuntimeError(f"adb {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout

    def sh(self, cmd: str, check: bool = True) -> str:
        return self.run("shell", cmd, check=check)


def pick_device(serial: str | None) -> str:
    adb = Adb(None)
    out = adb.run("devices")
    rows = [l.split("\t") for l in out.splitlines()[1:] if "\t" in l]
    if serial:
        rows = [r for r in rows if r[0] == serial]
    if not rows:
        sys.exit("端末が見つかりません。USB と USB デバッグを確認してください")
    if len(rows) > 1:
        sys.exit("端末が複数つながっています。--serial で指定してください: " + ", ".join(r[0] for r in rows))
    if rows[0][1] != "device":
        hint = {"unauthorized": "スマホの「USB デバッグを許可しますか？」で「許可」をタップしてください",
                "offline": "スマホに許可の確認が出ていればタップし、出ていなければケーブルを抜き差しするか "
                           "adb kill-server で adb を再起動してください"}.get(rows[0][1], "USB デバッグの設定を確認してください")
        sys.exit(f"端末の状態が {rows[0][1]} です。{hint}")
    return rows[0][0]


# ---------- SIM と台帳 ----------

def sim_slots(adb: Adb) -> list[tuple[int, int]]:
    """[(slotIndex, subId)] 挿さっている SIM だけ"""
    out = adb.sh("dumpsys isub")
    seen = {}
    # Android 15 は "SubscriptionInfoInternal: id=..."、13 は "{id=..." で始まる
    for m in re.finditer(r"\bid=(\d+) iccId=\S+ simSlotIndex=(-?\d+)", out):
        sub, slot = int(m.group(1)), int(m.group(2))
        if slot >= 0:
            seen[slot] = sub
    return sorted(seen.items())


def parcel_string(out: str) -> str:
    chars = "".join(re.findall(r"'([^']*)'", out)).replace(".", "")
    return chars.strip()


def line1_numbers(adb: Adb, subs: list[int]) -> dict[int, str]:
    """subId ごとの電話番号。getLine1NumberForSubscriber の transaction 番号は OS の版で違う
    （Android 13/15 は 16、11 は 17。11 の 16 は既定 SIM の番号を subId に関係なく返す）。
    候補を順に試し、SIM ごとに違う番号が返る番号を採る。SIM に番号が書かれていなければ空"""
    def call(code: int, sub: int) -> str:
        out = adb.sh(f"service call iphonesubinfo {code} i32 {sub} s16 com.android.shell s16 null", check=False)
        v = parcel_string(out)
        d = re.sub(r"[^\d]", "", v)
        return d if "Parcel" not in v and re.fullmatch(r"\+?\d{10,13}", v.replace("-", "")) else ""

    fallback = {}
    for code in (16, 17, 15, 18, 14, 19):
        res = {sub: call(code, sub) for sub in subs}
        got = [v for v in res.values() if v]
        if not got:
            continue
        if len(got) == len(set(got)):
            return res
        fallback = fallback or res
    if fallback:
        log("注意: SIM ごとの番号を区別できなかった（どの SIM も同じ番号が返る）")
    return {sub: "" for sub in subs}


def norm_tel(s: str) -> str:
    s = re.sub(r"\D", "", s)
    return "0" + s[2:] if s.startswith("81") and len(s) > 10 else s


def sheets(*args: str) -> list[dict]:
    r = subprocess.run([sys.executable, str(SHEETS_CLI), *args, "--json"], capture_output=True,
                       text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError("sheets_cli failed: " + r.stderr.strip())
    return json.loads(r.stdout)


def ledger_rows(cfg: dict) -> list[tuple[list[str], bool]]:
    """台帳の行（A〜H の表示値）と、F 列（スマホ）が太字か。
    太字は書式なので値だけの sheets_rest.py では読めず、sheets_cli._service を import して読む
    （スキル外から import してよい関数。google-workspace の references/script-callers.md）"""
    sys.path.insert(0, str(SHEETS_CLI.parent))
    import sheets_cli  # noqa: E402
    res = sheets_cli._service().spreadsheets().get(
        spreadsheetId=cfg["ledger_spreadsheet"], ranges=[f"'{cfg['ledger_sheet']}'!A1:H400"],
        includeGridData=True,
        fields="sheets.data.rowData.values(formattedValue,effectiveFormat.textFormat.bold,textFormatRuns)",
    ).execute()
    out = []
    for r in res["sheets"][0]["data"][0].get("rowData", []):
        cells = r.get("values", []) + [{}] * 8
        f = cells[5]
        bold = bool(f.get("effectiveFormat", {}).get("textFormat", {}).get("bold")) or \
            any(run.get("format", {}).get("bold") for run in f.get("textFormatRuns", []))
        out.append(([c.get("formattedValue", "") for c in cells[:8]], bold))
    return out


def placed_in(v: list[str], f_bold: bool) -> str:
    """台帳の行の SIM が挿さっている端末。G 列に端末名があればそちら、- なら F と同じ端末、
    G が空なら F が太字のときだけ F（太字でない F は持ち主の端末で、挿さっているとは限らない）"""
    f, g = v[5].strip(), v[6].strip()
    if g and g != "-":
        return g
    return f if g == "-" or f_bold else ""


def fill_unread(device: str, names: dict[int, str], unread: list[int],
                rows: list[tuple[list[str], bool]]) -> tuple[dict[int, str], list[str]]:
    """番号を読めなかったスロットの SIM 名を台帳から決める。
    台帳でその端末に挿さっている SIM のうち、まだどのスロットにも当てていないものが
    読めなかったスロットと同じ 1 枚だけなら、それを当てる。決められなければ warn を返す"""
    rest = [v[0].strip() for v, b in rows
            if device and v[0].strip() and placed_in(v, b) == device and v[0].strip() not in names.values()]
    if len(unread) == 1 and len(rest) == 1:
        log(f"SIM{unread[0] + 1}: 台帳で {device} に挿さっている残りの SIM -> {rest[0]}")
        return {unread[0]: rest[0]}, []
    left = ", ".join(rest) or "なし"
    return {}, [f"SIM{s + 1} の番号を読めず、台帳からも決められない（{device or '?'} の残りの SIM: {left}）"
                for s in unread]


def forwarder_settings(cfg: dict) -> tuple[str, str]:
    rows = sheets("-s", cfg["forwarder_spreadsheet"], "read", "--sheet", "settings", "--range", "A1:B30")
    kv = {(r["values"] + ["", ""])[0]: (r["values"] + ["", ""])[1] for r in rows}
    token, url = kv.get("合言葉*", ""), kv.get("ウェブアプリURL*", "")
    if not token or not url.endswith("/exec"):
        sys.exit("settings シートの 合言葉* / ウェブアプリURL* が読めません")
    return token, url


def identify(adb: Adb, cfg: dict | None) -> tuple[str, dict[int, str], list[str]]:
    slots = sim_slots(adb)
    by_sub = line1_numbers(adb, [sub for _, sub in slots])
    nums = {slot: norm_tel(by_sub[sub]) for slot, sub in slots}
    warn = []
    rows = ledger_rows(cfg) if cfg else []
    hit = {norm_tel(v[3]): v for v, _ in rows if norm_tel(v[3])}
    names, devices, unread = {}, set(), []
    for slot, n in nums.items():
        v = hit.get(n) if n else None
        if v:
            # F 列 = スマホ、G 列 = SIM。G に端末名があれば SIM はそちらに挿さっている（- は F と同じ端末）
            dev = v[6] if v[6] not in ("", "-") else v[5]
            names[slot] = v[0]
            devices.add(dev)
            log(f"SIM{slot + 1}: {n} -> 台帳 {v[0]}（{v[7]} 端末 {dev}）")
        elif not n:
            log(f"SIM{slot + 1}: 番号を読めず")
            unread.append(slot)
        else:
            log(f"SIM{slot + 1}: {n} -> 台帳に無し")
            warn.append(f"SIM{slot + 1} が台帳に無い")
    devices.discard("")
    devices.discard("-")
    if len(devices) > 1:
        warn.append("SIM ごとに台帳の端末名が違う: " + ", ".join(sorted(devices)))
    device = sorted(devices)[0] if devices else ""
    if unread:
        got, w = fill_unread(device if len(devices) == 1 else "", names, unread, rows)
        names.update(got)
        warn += w
    return device, names, warn


# ---------- UI 操作 ----------

NODE = re.compile(r"<node [^>]*>")


def attr(n: str, k: str) -> str:
    m = re.search(k + r'="([^"]*)"', n)
    return m.group(1) if m else ""


class Ui:
    def __init__(self, adb: Adb):
        self.adb = adb
        w, h = re.findall(r"(\d+)x(\d+)", adb.sh("wm size"))[-1]
        self.w, self.h = int(w), int(h)

    def nodes(self) -> list[dict]:
        for i in range(3):  # USB が一瞬切れる（connection reset）ことがあるので数回やり直す
            try:
                self.adb.sh("uiautomator dump /sdcard/ui.xml", check=False)
                x = self.adb.run("exec-out", "cat /sdcard/ui.xml")
                break
            except RuntimeError:
                if i == 2:
                    raise
                time.sleep(2)
        res = []
        for m in NODE.finditer(x):
            n = m.group(0)
            b = list(map(int, re.findall(r"\d+", attr(n, "bounds"))))
            res.append({"text": attr(n, "text"), "desc": attr(n, "content-desc"),
                        "id": attr(n, "resource-id").split("/")[-1], "b": b,
                        "clickable": attr(n, "clickable") == "true", "checked": attr(n, "checked") == "true",
                        "focused": attr(n, "focused") == "true"})
        return res

    def find(self, pat: str, nodes: list[dict] | None = None) -> dict | None:
        r = re.compile(pat)
        for n in nodes if nodes is not None else self.nodes():
            if r.search(n["id"]) and n["id"] or r.fullmatch(n["text"]) or r.fullmatch(n["desc"]):
                return n
        return None

    def tap_node(self, n: dict, wait: float = 1.0) -> None:
        b = n["b"]
        self.adb.sh(f"input tap {(b[0] + b[2]) // 2} {(b[1] + b[3]) // 2}")
        time.sleep(wait)

    def tap(self, pat: str, wait: float = 1.0, required: bool = True) -> bool:
        n = self.find(pat)
        if not n:
            if required:
                raise RuntimeError("画面に見つからない: " + pat)
            return False
        self.tap_node(n, wait)
        return True

    def swipe(self, up: bool = True) -> None:
        # 大きく振ると慣性で目当ての欄を飛び越えるので、画面の 4 割ずつゆっくり動かす
        # 中央で振るとスライダー（重複フィルタ・リトライ等）を掴んで画面が動かず「端に着いた」と誤判定するので、
        # スライダーの無い左の見出し側で振る（端すぎると戻るジェスチャーになるので 1 割内側）
        x, a, b = int(self.w * 0.1), int(self.h * 0.7), int(self.h * 0.3)
        self.adb.sh(f"input swipe {x} {a if up else b} {x} {b if up else a} 800")
        time.sleep(1)

    def scroll_to(self, pat: str, tries: int = 40) -> dict:
        """下へ探し、端に着いたら（画面が動かなくなったら）上へ戻りながら探す。
        文字サイズを大きくしている端末は画面が縦長なので回数は決め打ちしない"""
        self.hide_keyboard()
        for up in (True, False):
            last = None
            for _ in range(tries):
                ns = self.nodes()
                if allow := self.find("^permission_allow_button$", ns):
                    # スイッチを入れた直後にアプリが Android の権限ダイアログを出すことがある（転送に要る権限なので許可）
                    self.tap_node(allow, 2)
                    log("権限ダイアログ: 許可")
                    ns = self.nodes()
                n = self.find(pat, ns)
                bar = self.find("^tabs$|^btn_save$", ns)  # 下部タブか保存ボタンの上までが見えている範囲
                bottom = bar["b"][1] if bar else self.h * 0.85
                if n and n["b"][3] <= bottom and n["b"][1] > self.h * 0.1:
                    return n
                sig = [(m["id"], m["text"], tuple(m["b"])) for m in ns]
                if sig == last:
                    break  # 端に着いた
                last = sig
                self.swipe(up=up)
        raise RuntimeError("スクロールしても見つからない: " + pat)

    def set_text(self, pat: str, value: str) -> None:
        """ADBKeyBoard を既定のキーボードにした状態で呼ぶ（adb_keyboard の中）。
        input text は ASCII しか打てず、日本語キーボードは英字を全角やかなに変換するため"""
        b64 = base64.b64encode(value.encode("utf-8")).decode()
        got = ""
        for i in range(3):  # 切り替えた直後などキーボードが欄につながる前だと入らないので、待ってやり直す
            n = self.scroll_to(pat)
            if n["text"].replace("&amp;", "&") == value:
                return
            self.tap_node(n, 1 + i)
            if not (self.find(pat) or {}).get("focused"):
                # 複数行の欄は中央を押してもフォーカスが移らない端末がある（C5 RMX3511 の Params 欄）。
                # 移らないまま流し込むと前の欄を消して上書きするので、左上を押し直す
                b = n["b"]
                self.adb.sh(f"input tap {b[0] + 80} {b[1] + 50}")
                time.sleep(1 + i)
                if not (self.find(pat) or {}).get("focused"):
                    continue
            self.adb.sh("am broadcast -a ADB_CLEAR_TEXT", check=False)
            self.adb.sh(f"am broadcast -a ADB_INPUT_B64 --es msg '{b64}'", check=False)
            time.sleep(1)
            got = (self.find(pat) or {}).get("text", "").replace("&amp;", "&")
            if got == value:
                return
        raise RuntimeError(f"{pat} に入れた値が一致しない: {got!r}")

    def header_plus(self) -> None:
        top = [n for n in self.nodes() if n["clickable"] and n["b"][3] <= self.h * 0.13]
        self.tap_node(max(top, key=lambda n: n["b"][2]), 2)

    def save_form(self) -> None:
        """Save を押し、フォームが閉じたことを確かめる。キーボードやトーストで空振りすることがある"""
        for _ in range(3):
            self.hide_keyboard()
            if not self.tap("btn_save", 2, required=False):
                return  # もう閉じている
            if not self.find("btn_save"):
                return
        raise RuntimeError("Save してもフォームが閉じない")

    def hide_keyboard(self) -> None:
        """キーボードが出ていると画面が縮み、下部タブや入力欄の位置がずれる"""
        if "mInputShown=true" in self.adb.sh("dumpsys input_method", check=False):
            self.adb.sh("input keyevent 4")
            time.sleep(1)

    def tab(self, pat: str) -> None:
        """下部タブは content-desc で探す（見出しの文字と同じ名前なので text では取り違える）。
        押したあと見出しが変わったか確かめ、空振りなら押し直す"""
        r = re.compile(pat)
        for _ in range(4):
            self.hide_keyboard()
            ns = self.nodes()
            n = next((n for n in ns if n["desc"] and r.fullmatch(n["desc"])), None)
            if not n:
                self.leave_notification_settings(ns)
                if self.find("^md_buttonDefaultPositive$|^cb_ignore$|^permission_allow_button$", ns):  # 遅れて出たダイアログ・ヒント
                    self.dismiss_dialogs()
                time.sleep(1.5)
                continue
            # 見出しに同じ名前が出ていればそのタブにいる。タブの文字ラベルは大きさ 0 で残ることがあるので除く
            if any(m["text"] == n["desc"] and m["b"][3] > m["b"][1] and m["b"][1] < self.h * 0.2 for m in ns):
                return  # もうそのタブにいる
            self.tap_node(n, 2)
        raise RuntimeError("タブを開けない: " + pat)

    def leave_notification_settings(self, ns: list[dict]) -> None:
        """初回起動時、アプリが端末の「通知を許可」画面を前に出すことがある（Realme で確認）。
        通知は転送の常駐に要るのでオンにして、アプリへ戻る"""
        focus = self.adb.sh("dumpsys window | grep mCurrentFocus", check=False)
        if PKG in focus:
            return
        if not self.find("通知を許可|Allow notifications|すべての.*通知|All .*notifications", ns):
            if "com.android.settings" in focus:  # 通知画面から外れて設定アプリに残っている
                self.adb.sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1", check=False)
                time.sleep(3)
                self.dismiss_dialogs()
            return
        sw = next((m for m in ns if m["id"] in ("switch_widget", "switchWidget", "switch")), None)
        if sw and sw["text"] in ("オフ", "OFF", "Off") or sw and not sw["checked"] and sw["text"] not in ("オン", "ON", "On"):
            self.tap_node(sw, 1.5)
            log("通知を許可: オン")
        # 戻るキーだと設定アプリの前の画面（開発者オプション等）へ行くので、アプリを前に出し直す
        self.adb.sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1", check=False)
        time.sleep(3)
        self.dismiss_dialogs()

    def dismiss_dialogs(self) -> None:
        """同意ダイアログとヒントのカルーセルを閉じる。カルーセルは少し遅れて出るので、
        ダイアログ無しの状態が 2 回続くまで見張る"""
        quiet = 0
        for _ in range(12):
            ns = self.nodes()
            if n := self.find("md_buttonDefaultPositive", ns):
                self.tap_node(n, 2)
                quiet = 0
            elif n := self.find("^permission_allow_button$", ns):  # Android の権限ダイアログ（転送に要る権限）
                self.tap_node(n, 2)
                log("権限ダイアログ: 許可")
                quiet = 0
            elif n := self.find("cb_ignore", ns):
                if not n["checked"]:
                    self.tap_node(n, 0.5)
                self.tap("iv_close", 1.5)
                quiet = 0
            else:
                quiet += 1
                if quiet >= 2:
                    return
                time.sleep(1.5)


ADB_IME_PKG = "com.android.adbkeyboard"
ADB_IME = ADB_IME_PKG + "/.AdbIME"
ADB_IME_URL = "https://github.com/senzhk/ADBKeyBoard/raw/master/ADBKeyboard.apk"
ADB_IME_SHA256 = "e698adea5633135a067b038f9a0cf41baa4de09888713a81593fb2b9682cdc59"


class adb_keyboard:
    """入力の間だけ ADBKeyBoard（PC から文字を流し込むキーボード）を既定にし、終わったら元のキーボードに戻す。
    アプリは入れたままにする（うぶさんの指定）"""
    def __init__(self, adb: Adb, allow_unverified: bool):
        self.adb, self.allow = adb, allow_unverified

    def __enter__(self):
        if ADB_IME_PKG not in self.adb.sh("pm list packages"):
            apk = APK_CACHE / "ADBKeyboard.apk"
            APK_CACHE.mkdir(parents=True, exist_ok=True)
            if not apk.exists() or hashlib.sha256(apk.read_bytes()).hexdigest() != ADB_IME_SHA256:
                urllib.request.urlretrieve(ADB_IME_URL, apk)
            if hashlib.sha256(apk.read_bytes()).hexdigest() != ADB_IME_SHA256:
                apk.unlink()
                sys.exit("ADBKeyboard.apk の中身が想定と違います（配布元が更新された可能性）。確認してから ADB_IME_SHA256 を更新してください")
            install_apk(self.adb, apk, self.allow)
            log("ADBKeyBoard をインストール")
        self.old = self.adb.sh("settings get secure default_input_method").strip()
        # 入れた直後は IME の登録が間に合わず enable が空振りするので、有効一覧に載るまで待つ
        for _ in range(10):
            self.adb.sh(f"ime enable {ADB_IME}", check=False)
            if ADB_IME in self.adb.sh("ime list -s"):
                break
            time.sleep(1)
        self.adb.sh(f"ime set {ADB_IME}")
        time.sleep(1)
        return self

    def __exit__(self, *exc):
        if self.old and self.old != "null" and self.old != ADB_IME:
            self.adb.sh(f"ime set {self.old}", check=False)
        self.adb.sh(f"ime disable {ADB_IME}", check=False)
        time.sleep(1)
        log("キーボードを元に戻した: " + self.old)


# ---------- 手順 ----------

APK_CACHE = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "agent-work/sms-forwarder/apk"


def fetch_apk(abi: str) -> tuple[Path, str]:
    """最新リリースの APK を取る。台数分ダウンロードしないよう版ごとにキャッシュする"""
    with urllib.request.urlopen("https://api.github.com/repos/pppscn/SmsForwarder/releases/latest") as r:
        rel = json.load(r)
    assets = rel["assets"]
    asset = next((a for a in assets if f"_{abi}_" in a["name"]), None) or \
        next(a for a in assets if "universal" in a["name"])
    APK_CACHE.mkdir(parents=True, exist_ok=True)
    apk = APK_CACHE / asset["name"]
    if not apk.exists() or apk.stat().st_size != asset["size"]:
        log(f"ダウンロード: {asset['name']}")
        urllib.request.urlretrieve(asset["browser_download_url"], apk)
        if apk.stat().st_size != asset["size"]:
            apk.unlink()
            sys.exit("APK のサイズが一致しません")
    return apk, rel["tag_name"]


def require_wifi(adb: Adb) -> None:
    """Wi-Fi でインターネットにつながっていなければ最初に止める（Test 送信が黙って届かないため）"""
    out = adb.sh("dumpsys connectivity", check=False)
    ok = re.search(r"Transports: WIFI Capabilities: [A-Z_&]*INTERNET[A-Z_&]*VALIDATED", out)
    if not ok:
        sys.exit("スマホが Wi-Fi でインターネットにつながっていません。Wi-Fi につないでから再実行してください")
    log("Wi-Fi 接続 OK")


def run_install(adb: Adb, *args: str) -> None:
    """adb install を走らせ、その間に端末に出る Play プロテクトの警告を見張る。
    「有害なアプリをブロックしました」は 詳細 → インストールする を押して進める。
    続けて PIN などの画面ロック解除を求められたら、人が入力するまで待つ（PIN はこちらで打たない）"""
    err: list[Exception] = []
    t = threading.Thread(target=lambda: _try(err, adb.run, *args), daemon=True)
    t.start()
    ui, asked = None, False
    while t.is_alive():
        t.join(2)
        if not t.is_alive():
            break
        focus = adb.sh("dumpsys window | grep mCurrentFocus", check=False)
        if "PlayProtect" in focus:
            ui = ui or Ui(adb)
            ns = ui.nodes()
            go = next((n for n in ns if re.search(r"(インストールする|Install anyway)$", n["text"])), None)
            if go:
                # リンクは説明文の最終行にあり、要素は説明文全体なので左下寄りを押す
                b = go["b"]
                adb.sh(f"input tap {b[0] + 100} {b[3] - 30}")
                log("Play プロテクトの警告: 「インストールする」を選んだ")
            elif ui.find("詳細|More details", ns):
                ui.tap("詳細|More details", 2, required=False)
        elif re.search(r"Keyguard|Bouncer|ConfirmDeviceCredential|ConfirmLock", focus) or \
                'password="true"' in adb.sh("uiautomator dump /sdcard/ui.xml >/dev/null && cat /sdcard/ui.xml",
                                            check=False):
            if not asked:
                log("\a★ スマホで PIN（画面ロック）の入力を求められています。人が入力してください。入力されるまで待ちます")
                asked = True
    if err:
        raise err[0]


def _try(err: list, f, *a) -> None:
    try:
        f(*a)
    except Exception as e:  # スレッドの例外を呼び出し側へ渡す
        err.append(e)


def install_apk(adb: Adb, apk: Path, allow_unverified: bool) -> None:
    key = "verifier_verify_adb_installs"
    old = adb.sh(f"settings get global {key}").strip()
    if allow_unverified:
        # 検査を残したまま入れると、端末に「有害なアプリをブロックしました」が出て
        # OK を押すまで adb install が返らない。最初から外しておく
        adb.sh(f"settings put global {key} 0")
        log("Play プロテクトの USB インストール検査を一時的にオフ")
    try:
        try:
            run_install(adb, "install", str(apk))
        except RuntimeError as e:
            if "DEPRECATED_SDK_VERSION" not in str(e):
                raise
            # Android 14 以降は古い targetSdk のアプリを拒む（ADBKeyBoard が該当）
            run_install(adb, "install", "--bypass-low-target-sdk-block", str(apk))
    except RuntimeError as e:
        if "VERIFICATION_FAILURE" in str(e):
            sys.exit("Play プロテクトにインストールを止められました（端末に「有害なアプリ」と出ます）。\n"
                     "USB からの検査を一時的に外して入れるなら --allow-unverified を付けて再実行してください。"
                     "入れ終わったら設定は元に戻します")
        raise
    finally:
        if allow_unverified:
            adb.sh(f"settings delete global {key}" if old in ("", "null") else f"settings put global {key} {old}")
            log("Play プロテクトの USB インストール検査を元に戻した")


def install(adb: Adb, allow_unverified: bool) -> None:
    if PKG in adb.sh("pm list packages"):
        log("SmsForwarder はインストール済み")
        return
    apk, tag = fetch_apk(adb.sh("getprop ro.product.cpu.abi").strip())
    install_apk(adb, apk, allow_unverified)
    log(f"インストール完了: {tag}")


def wait_unlocked(adb: Adb) -> None:
    """画面ロック中なら人を呼んで、PIN で解除されるまで待つ（PIN はこちらで打たない）"""
    asked = False
    while "isKeyguardShowing=true" in adb.sh("dumpsys window | grep isKeyguardShowing", check=False):
        if not asked:
            log("\a★ スマホがロックされています。PIN を入力して解除してください。解除されるまで待ちます")
            asked = True
        time.sleep(3)
    if asked:
        log("ロック解除を確認")


def allow_shell_grants(adb: Adb) -> None:
    """Realme / OPPO（ColorOS）は開発者オプションの「認可の監視を無効化」をオンにして再起動するまで、
    adb から権限付与も設定の書き込みもできない。オンにして再起動し、ロック解除を待つ"""
    probe = f"pm grant {PKG} android.permission.READ_PHONE_STATE"
    if subprocess.run([adb.bin, "-s", adb.serial, "shell", probe], capture_output=True).returncode == 0:
        return
    ui = Ui(adb)
    adb.sh("am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS")
    time.sleep(2)
    t = ui.scroll_to("認可の監視を無効化|権限の監視を無効化|Disable permission monitoring")
    ns = ui.nodes()
    t = ui.find("認可の監視を無効化|権限の監視を無効化|Disable permission monitoring", ns) or t
    cy = (t["b"][1] + t["b"][3]) / 2
    sw = min((m for m in ns if m["id"] in ("switch_widget", "switchWidget")),
             key=lambda m: abs((m["b"][1] + m["b"][3]) / 2 - cy), default=None)
    if not sw:
        sys.exit("開発者オプションの「認可の監視を無効化」のスイッチが見つかりません。手でオンにして再起動してから再実行してください")
    if sw["text"] not in ("オン", "ON", "On"):
        ui.tap_node(sw, 2)
    log("開発者オプション「認可の監視を無効化」: オン。反映のため再起動する")
    adb.run("reboot")
    time.sleep(20)
    adb.run("wait-for-device")
    while adb.sh("getprop sys.boot_completed", check=False).strip() != "1":
        time.sleep(3)
    wait_unlocked(adb)
    if subprocess.run([adb.bin, "-s", adb.serial, "shell", probe], capture_output=True).returncode != 0:
        sys.exit("再起動後も adb から権限を付与できません")


def grant(adb: Adb) -> None:
    allow_shell_grants(adb)
    for p in PERMS:
        adb.sh(f"pm grant {PKG} android.permission.{p}", check=False)
    for op in ("ACCESS_RESTRICTED_SETTINGS", "RUN_IN_BACKGROUND", "RUN_ANY_IN_BACKGROUND"):
        adb.sh(f"appops set {PKG} {op} allow", check=False)
    adb.sh(f"dumpsys deviceidle whitelist +{PKG}", check=False)
    log("権限付与・電池最適化の除外 済み")


class small_font:
    """文字サイズを大きくしている端末は画面が縦長になり、欄が見つけにくい。操作中だけ小さくして戻す"""
    def __init__(self, adb: Adb):
        self.adb = adb

    def __enter__(self):
        self.old = self.adb.sh("settings get system font_scale").strip()
        try:
            self.adb.sh("settings put system font_scale 0.85")
        except RuntimeError:
            # Realme などは開発者オプションの「権限の監視を無効化」をしないと shell が WRITE_SETTINGS を持てない。
            # 文字サイズは探しやすくするための補助なので、変えられなければそのまま進める
            log(f"文字サイズを変えられないのでそのまま進める（現在 {self.old}）")
            self.old = None
            return self
        time.sleep(2)
        return self

    def __exit__(self, *exc):
        if self.old is None:
            return
        if self.old in ("", "null"):
            self.adb.sh("settings delete system font_scale", check=False)
        else:
            self.adb.sh(f"settings put system font_scale {self.old}", check=False)
        log(f"文字サイズを元に戻した: {self.old}")


def wake(adb: Adb) -> None:
    """画面を点けてスワイプだけのロックを外す。PIN のロックは人を呼んで待つ"""
    adb.sh("input keyevent KEYCODE_WAKEUP", check=False)
    time.sleep(1)
    adb.sh("wm dismiss-keyguard", check=False)
    time.sleep(1)
    wait_unlocked(adb)


class screen_awake:
    """画面が消えるまでの時間が短い端末（C11 RMX3933 は 15 秒）は、インストールの間にスリープしてロックがかかり、
    アプリの画面を操作できなくなる。作業中だけ 30 分に延ばして戻す"""
    def __init__(self, adb: Adb):
        self.adb = adb

    def __enter__(self):
        self.old = self.adb.sh("settings get system screen_off_timeout").strip()
        try:
            self.adb.sh("settings put system screen_off_timeout 1800000")
        except RuntimeError:
            # Realme は「権限の監視を無効化」前だと書けない。操作の直前に wake() で起こすので、そのまま進める
            log(f"画面が消えるまでの時間を変えられないのでそのまま進める（現在 {self.old}）")
            self.old = None
        wake(self.adb)
        return self

    def __exit__(self, *exc):
        if self.old is None:
            return
        if self.old in ("", "null"):
            self.adb.sh("settings delete system screen_off_timeout", check=False)
        else:
            self.adb.sh(f"settings put system screen_off_timeout {self.old}", check=False)
        log(f"画面が消えるまでの時間を元に戻した: {self.old}")


def configure(adb: Adb, device: str, sims: dict[int, str], token: str, url: str, allow_unverified: bool) -> None:
    wake(adb)
    with small_font(adb), adb_keyboard(adb, allow_unverified):
        _configure(adb, device, sims, token, url)


def _configure(adb: Adb, device: str, sims: dict[int, str], token: str, url: str) -> None:
    ui = Ui(adb)
    adb.sh(f"am force-stop {PKG}")
    adb.sh(f"monkey -p {PKG} -c android.intent.category.LAUNCHER 1", check=False)
    time.sleep(3)
    ui.dismiss_dialogs()

    # 英語化
    ui.tab("通用设置|Settings")
    if ui.find("转发短信广播"):
        ui.tap_node(ui.scroll_to("rb_main_language_en"), 3)
        ui.dismiss_dialogs()
        ui.tab("Settings")
    log("英語表示")

    n = ui.scroll_to("sb_enable_sms$")
    if not n["checked"]:
        ui.tap_node(n, 2)
        ui.dismiss_dialogs()
    log("Forward Sms: ON")
    ui.set_text("et_extra_device_mark", device)
    for slot, name in sims.items():
        ui.tap_node(ui.scroll_to(f"btn_extra_sim{slot + 1}"), 1)  # subId を自動取得
        ui.set_text(f"et_extra_sim{slot + 1}", name)

    # Sender
    ui.tab("Senders|发送通道")
    if ui.find("^tv_name$") and ui.find(SENDER_NAME):
        ui.tap("iv_edit", 2)
        ui.hide_keyboard()
        ui.tap("btn_test", 8)
        ui.save_form()
        log(f"Sender {SENDER_NAME} は作成済み（Test 送信済み）")
    else:
        ui.header_plus()
        ui.tap("Webhook", 2)
        ui.set_text("et_name", SENDER_NAME)
        ui.tap("rb_method_post", 0.5)
        ui.set_text("et_webServer", url)
        ui.set_text("et_webParams", WEB_PARAMS.format(token=token))
        ui.hide_keyboard()
        ui.tap("btn_test", 8)
        ui.save_form()
        log(f"Sender {SENDER_NAME} 作成（Test 送信済み）")

    log(f"Device Name={device} " + " ".join(f"SIM{s + 1}={v}" for s, v in sims.items()))

    # Rule
    ui.tab("Rules|转发规则")
    if ui.find("tv_sender_name"):
        log("Rule は作成済み")
    else:
        ui.header_plus()
        sp = ui.find("edit_spinner_edit")
        ui.tap("edit_spinner_arrow", 1.5)
        b = sp["b"]  # 候補ポップアップは dump に出ないので、入力欄の直下をタップする
        adb.sh(f"input tap {(b[0] + b[2]) // 2} {b[3] + (b[3] - b[1]) * 3 // 4}")
        time.sleep(1.5)
        if (ui.find("edit_spinner_edit") or {}).get("text") != SENDER_NAME:
            raise RuntimeError("Rule の Sender を選べなかった")
        ui.save_form()
        if not ui.find("tv_sender_name"):
            raise RuntimeError("Rule が保存されていない")
        log("Rule 作成（Any SIM / All → gas-sms）")


def device_log_rows(cfg: dict, device: str) -> list[list[str]]:
    rows = sheets("-s", cfg["forwarder_spreadsheet"], "read", "--sheet", "log", "--range", "A2:H5000")
    return [r["values"] + [""] * 8 for r in rows if (r["values"] + [""] * 3)[2] == device]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--serial")
    ap.add_argument("--identify", action="store_true", help="SIM と台帳の照合だけ")
    ap.add_argument("--device", help="端末名（省略時は台帳から）")
    ap.add_argument("--sim1")
    ap.add_argument("--sim2")
    ap.add_argument("--yes", action="store_true", help="台帳との食い違いがあっても続ける")
    ap.add_argument("--allow-unverified", action="store_true",
                    help="Play プロテクトに止められたら USB インストール検査を一時的に外して入れる（入れた後に戻す）")
    a = ap.parse_args()

    cfg = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else None
    adb = Adb(pick_device(a.serial))
    model = adb.sh("getprop ro.product.model").strip()
    log(f"端末: {adb.serial} {model} Android {adb.sh('getprop ro.build.version.release').strip()}")

    device, sims, warn = identify(adb, cfg)
    device = a.device or device
    for i, v in ((0, a.sim1), (1, a.sim2)):
        if v:
            sims[i] = v
    log(f"=> 端末名 {device or '?'} / " + " ".join(f"SIM{s + 1}={v}" for s, v in sorted(sims.items())))
    for w in warn:
        log("注意: " + w)
    if a.identify:
        return
    if not device or not sims:
        sys.exit("端末名か SIM 名が決まりません。--device / --sim1 / --sim2 で指定してください")
    if warn and not a.yes and not a.device:  # 名前を直接指定したときは台帳照合の結果で止めない
        sys.exit("台帳と食い違いがあるので止めました。確認して --yes か名前の直接指定で再実行してください")
    if not cfg:
        sys.exit(f"{CONFIG} がありません")

    require_wifi(adb)
    token, url = forwarder_settings(cfg)
    with screen_awake(adb):
        install(adb, a.allow_unverified)
        grant(adb)
        before = len(device_log_rows(cfg, device))
        configure(adb, device, sims, token, url, a.allow_unverified)
    after = device_log_rows(cfg, device)
    if len(after) <= before:
        sys.exit("Test 送信が log に届いていません。スマホのネットワークと Sender の URL を確認してください")
    v = after[-1]
    log(f"Test 到着: {v[0]} device={v[2]} mailed={v[5]}")
    log("完了。実 SMS を1通送って SMS/<SIM名> ラベルで届くか確認してください")


if __name__ == "__main__":
    main()
