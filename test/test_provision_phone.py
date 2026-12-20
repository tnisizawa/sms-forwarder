import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import provision_phone as phone


@pytest.fixture(autouse=True)
def deny_external_operations(monkeypatch):
    def denied(*args, **kwargs):
        pytest.fail("Unexpected external operation")

    monkeypatch.setattr(phone.subprocess, "run", denied)
    monkeypatch.setattr(phone.subprocess, "Popen", denied)
    monkeypatch.setattr(phone.urllib.request, "urlopen", denied)
    monkeypatch.setattr(phone.urllib.request, "urlretrieve", denied)


def test_public_module_has_no_personal_dependencies():
    source = inspect.getsource(phone)
    for name in ("Dropbox", ".claude", "agent-work", "sheets_rest", "sheets_cli", "ledger"):
        assert name not in source
    for name in ("CONFIG", "SHEETS_CLI", "ledger_rows", "forwarder_settings", "device_log_rows"):
        assert not hasattr(phone, name)
    assert phone.APK_CACHE.parts[-2:] == ("sms-forwarder", "apk")


URL = "https://example.invalid/exec"
TOKEN = "dummy-token"
REQUIRED = ["--url", URL, "--token", TOKEN, "--device", "Test device"]


@pytest.fixture
def fake_phone(monkeypatch):
    class FakeAdb:
        serial = "dummy-serial"

        def sh(self, command):
            return {
                "getprop ro.product.model": "Dummy model",
                "getprop ro.build.version.release": "15",
                "dumpsys isub": "id=4 iccId=FAKE simSlotIndex=0\nid=9 iccId=FAKE simSlotIndex=1",
            }[command]

    adb = FakeAdb()
    calls = []
    monkeypatch.setattr(phone, "pick_device", lambda serial: serial)
    monkeypatch.setattr(phone, "Adb", lambda serial: adb)
    monkeypatch.setattr(phone, "line1_numbers", lambda adb, subs: {sub: "" for sub in subs})
    monkeypatch.setattr(phone, "provision", lambda *args: calls.append(args))
    return adb, calls


def invoke(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["provision_phone.py", *args])
    phone.main()


def test_identify_needs_no_credentials(monkeypatch, fake_phone, capsys):
    monkeypatch.setattr(phone, "line1_numbers", lambda adb, subs: {4: "0000000000", 9: ""})
    invoke(monkeypatch, ["--identify"])
    output = capsys.readouterr().out
    assert "SIM1: 0000000000" in output
    assert "SIM2: 番号を読めず" in output
    assert fake_phone[1] == []


@pytest.mark.parametrize("missing", ["--url", "--token", "--device"])
def test_required_arguments(monkeypatch, fake_phone, missing):
    args = REQUIRED.copy()
    index = args.index(missing)
    del args[index:index + 2]
    with pytest.raises(SystemExit, match=missing):
        invoke(monkeypatch, args + ["--sim1", "A", "--sim2", "B"])
    assert fake_phone[1] == []


def test_url_must_end_with_exec(monkeypatch, fake_phone):
    args = REQUIRED.copy()
    args[1] = "https://example.invalid/dev"
    with pytest.raises(SystemExit, match="--url.*?/exec"):
        invoke(monkeypatch, args + ["--sim1", "A", "--sim2", "B"])
    assert fake_phone[1] == []


@pytest.mark.parametrize("provided,missing", [("--sim1", "--sim2"), ("--sim2", "--sim1")])
def test_installed_sim_requires_name(monkeypatch, fake_phone, provided, missing):
    with pytest.raises(SystemExit, match=missing):
        invoke(monkeypatch, REQUIRED + [provided, "A"])
    assert fake_phone[1] == []


@pytest.mark.parametrize("slots,sim_args,sims", [
    ([(0, 4), (1, 9)], ["--sim1", "A", "--sim2", "B"], {0: "A", 1: "B"}),
    ([(1, 9)], ["--sim2", "B"], {1: "B"}),
])
@pytest.mark.parametrize("allow", [False, True])
def test_provision_receives_cli_values(monkeypatch, fake_phone, slots, sim_args, sims, allow):
    adb, calls = fake_phone
    monkeypatch.setattr(phone, "sim_slots", lambda adb: slots)
    args = REQUIRED + sim_args + (["--allow-unverified"] if allow else [])
    invoke(monkeypatch, args)
    assert calls == [(adb, "Test device", sims, TOKEN, URL, allow)]


@pytest.mark.parametrize("option,extra", [
    ("--device", ["--device", "<端末名>", "--sim1", "A", "--sim2", "B"]),
    ("--sim1", ["--sim1", "<SIM名>", "--sim2", "B"]),
    ("--sim2", ["--sim1", "A", "--sim2", "<SIM名>"]),
])
def test_placeholder_names_stop(monkeypatch, fake_phone, option, extra):
    # 手順メールのコマンドの置き換え欄をそのまま実行すると、その名前で Sender が作られ、再実行でも直らない
    args = REQUIRED[:4] + (extra if option == "--device" else REQUIRED[4:] + extra)
    with pytest.raises(SystemExit, match=option):
        invoke(monkeypatch, args)
    assert fake_phone[1] == []


def test_no_sim_names_stops(monkeypatch, fake_phone):
    monkeypatch.setattr(phone, "sim_slots", lambda adb: [])
    with pytest.raises(SystemExit, match="--sim1.*--sim2"):
        invoke(monkeypatch, REQUIRED)
    assert fake_phone[1] == []


def test_identify_returns_slot_numbers(monkeypatch, fake_phone):
    adb, _ = fake_phone
    monkeypatch.setattr(phone, "line1_numbers", lambda adb, subs: {4: "0000000000", 9: ""})
    assert phone.identify(adb) == {0: "0000000000", 1: ""}


def test_provision_sequence(monkeypatch, capsys):
    from contextlib import contextmanager

    adb = object()
    calls = []

    @contextmanager
    def awake(device):
        calls.append(("awake", device))
        yield
        calls.append(("restore", device))

    for name in ("require_wifi", "install", "grant", "configure"):
        monkeypatch.setattr(phone, name, lambda *args, name=name: calls.append((name, *args)))
    monkeypatch.setattr(phone, "screen_awake", awake)
    phone.provision(adb, "Test device", {1: "B"}, TOKEN, URL, True)
    assert calls == [
        ("require_wifi", adb), ("awake", adb), ("install", adb, True), ("grant", adb),
        ("configure", adb, "Test device", {1: "B"}, TOKEN, URL, True), ("restore", adb),
    ]
    output = capsys.readouterr().out
    assert "log" in output and "Test" in output
    assert "SMS/<SIM名>" in output
