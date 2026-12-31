import json, os, re, subprocess, sys, time, urllib.request, urllib.error, http.cookiejar, zipfile, hashlib, platform, glob
from pathlib import Path

OUT = Path("otter-out")
OUT.mkdir(exist_ok=True)
log = []


def note(k, v):
    log.append({"k": k, "v": v})
    print("step", k, flush=True)
    (OUT / "ui-meta.json").write_text(
        json.dumps(log, indent=1, default=str), encoding="utf-8"
    )


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "otter/1.0"})
    with urllib.request.urlopen(req, timeout=900) as r, open(dest, "wb") as f:
        while True:
            c = r.read(1 << 20)
            if not c:
                break
            f.write(c)
    return dest.stat().st_size


def main():
    note("platform", platform.platform())
    # model + llama (same as entry run)
    rels = json.loads(
        urllib.request.urlopen(
            urllib.request.Request(
                "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=5",
                headers={"User-Agent": "otter/1.0"},
            ),
            timeout=60,
        ).read()
    )
    api = next(
        r
        for r in rels
        if any(re.search(r"bin-win-cpu-x64\.zip$", a["name"]) for a in r["assets"])
    )
    asset = next(
        a for a in api["assets"] if re.search(r"bin-win-cpu-x64\.zip$", a["name"])
    )
    note("llama_release", api["tag_name"])
    download(asset["browser_download_url"], Path("llama.zip"))
    zipfile.ZipFile("llama.zip").extractall("llama")
    server = next(Path("llama").rglob("llama-server.exe"))
    size = download(
        "https://huggingface.co/XHToken/Spark-X2.6-1.7B-GGUF/resolve/main/Spark-X2.6-1.7B-Q4_K_M.gguf",
        Path("model.gguf"),
    )
    note("model_bytes", size)
    # harness web UI
    env = dict(os.environ)
    env["SPARKACEHARNESS_HOME"] = str(Path("harness-home").resolve())
    web = subprocess.Popen(
        ["node", "packages/web/server/start.js", "--no-open", "-p", "8765"],
        cwd="harness",
        env=env,
        stdout=open(OUT / "web-server.log", "w", encoding="utf-8"),
        stderr=subprocess.STDOUT,
    )
    url = None
    for _ in range(60):
        time.sleep(2)
        txt = (OUT / "web-server.log").read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"http://127\.0\.0\.1:8765/auth\?token=[^\s]+", txt)
        if m:
            url = m.group(0)
            break
        if web.poll() is not None:
            break
    note("web_ui_started", bool(url))
    # redact token from published log
    if url:
        txt = (OUT / "web-server.log").read_text(encoding="utf-8", errors="ignore")
        (OUT / "web-server.log").write_text(
            re.sub(r"token=[^\s]+", "token=REDACTED", txt), encoding="utf-8"
        )
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

    def call(method, args):
        req = urllib.request.Request(
            f"http://127.0.0.1:8765/api/call/{method}",
            data=json.dumps({"args": args}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with opener.open(req, timeout=600) as r:
            return json.loads(r.read())

    if url:
        try:
            opener.open(url, timeout=30).read()
            note("web_auth_ok", True)
        except Exception as e:
            note("web_auth_error", str(e)[:300])
        for method, args in [("models", [])]:
            try:
                note("models_before", call(method, args))
            except Exception as e:
                note("models_before_error", str(e)[:500])
        try:
            note(
                "import_model",
                call(
                    "importModel",
                    ["spark-x2.6-1.7b", str(Path("model.gguf").resolve())],
                ),
            )
        except Exception as e:
            note("import_model_error", str(e)[:500])
        try:
            note("models_after_import", call("models", []))
        except Exception as e:
            note("models_after_import_error", str(e)[:500])
        try:
            note("start_model", call("startModel", ["spark-x2.6-1.7b"]))
        except Exception as e:
            note("start_model_error", str(e)[:800])
        try:
            note("models_after_start", call("models", []))
        except Exception as e:
            note("models_after_start_error", str(e)[:500])

    def screenshot(name):
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if not Path(edge).exists():
            edge = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
        target = url or "http://127.0.0.1:8765/"
        prof = Path(f"edge-{name}").resolve()
        proc = subprocess.Popen(
            [
                edge,
                "--headless",
                "--disable-gpu",
                "--no-first-run",
                "--disable-dev-shm-usage",
                f"--user-data-dir={prof}",
                "--window-size=1400,900",
                f"--screenshot={Path(OUT / name).resolve()}",
                "--timeout=25000",
                target,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            rc = proc.wait(timeout=60)
        except Exception:
            proc.kill()
            rc = "timeout-killed"
        note(
            name,
            {
                "exit": rc,
                "bytes": Path(OUT / name).stat().st_size
                if Path(OUT / name).exists()
                else 0,
            },
        )

    try:
        screenshot("08-harness-ui.png")
    except Exception as e:
        note("screenshot_error", str(e)[:300])
    # local llama endpoint for offline workflow
    proc = subprocess.Popen(
        [
            str(server),
            "-m",
            "model.gguf",
            "--host",
            "127.0.0.1",
            "--port",
            "8080",
            "-c",
            "4096",
            "--jinja",
            "-t",
            "4",
        ],
        stdout=open(OUT / "llama-server.log", "w"),
        stderr=subprocess.STDOUT,
    )
    try:
        for _ in range(120):
            try:
                urllib.request.urlopen("http://127.0.0.1:8080/health", timeout=5)
                break
            except Exception:
                time.sleep(2)
        note("llama_health_before_offline", True)
        # OFFLINE: firewall-block outbound for node/python/llama/edge programs
        progs = {
            "node": subprocess.run(["where", "node"], capture_output=True, text=True)
            .stdout.splitlines()[0]
            .strip(),
            "python": sys.executable,
            "llama": str(server.resolve()),
            "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        }
        rules = []
        for name, prog in progs.items():
            rn = f"otter-offline-{name}"
            r = subprocess.run(
                [
                    "netsh",
                    "advfirewall",
                    "firewall",
                    "add",
                    "rule",
                    f"name={rn}",
                    "dir=out",
                    "action=block",
                    f"program={prog}",
                    "enable=yes",
                ],
                capture_output=True,
                text=True,
            )
            rules.append(rn)
            note(
                f"fw_block_{name}",
                {"exit": r.returncode, "out": (r.stdout + r.stderr)[:200]},
            )
        try:
            # external must fail
            try:
                urllib.request.urlopen("https://huggingface.co", timeout=10)
                note("external_fetch_offline", "UNEXPECTED_OK")
            except Exception as e:
                note("external_fetch_offline", f"blocked: {type(e).__name__}")
            # local UI still reachable?
            try:
                opener.open("http://127.0.0.1:8765/", timeout=10).read()
                note("local_ui_offline", "reachable")
            except Exception as e:
                note("local_ui_offline", f"error: {str(e)[:200]}")
            try:
                screenshot("09-harness-ui-offline.png")
            except Exception as e:
                note("screenshot_offline_error", str(e)[:300])
            # offline classification 3 tickets
            tickets = [
                (
                    "T01",
                    "Production checkout returns 500 for all users since 09:10, revenue blocked.",
                ),
                ("T02", "How do I change my profile photo?"),
                ("T05", "App is slow sometimes."),
            ]
            rows = []
            for tid, text in tickets:
                body = json.dumps(
                    {
                        "model": "local",
                        "temperature": 0,
                        "max_tokens": 1500,
                        "chat_template_kwargs": {"enable_thinking": False},
                        "messages": [
                            {
                                "role": "system",
                                "content": 'Classify the support ticket. Reply ONLY JSON {"category":str,"urgency":"low|medium|high|critical","action":str,"needs_human_review":bool}.',
                            },
                            {"role": "user", "content": text},
                        ],
                    }
                ).encode()
                req = urllib.request.Request(
                    "http://127.0.0.1:8080/v1/chat/completions",
                    data=body,
                    headers={"Content-Type": "application/json"},
                )
                t0 = time.time()
                with urllib.request.urlopen(req, timeout=300) as r:
                    resp = json.loads(r.read())
                rows.append(
                    {
                        "id": tid,
                        "latency_s": round(time.time() - t0, 2),
                        "reply": resp["choices"][0]["message"]["content"][:500],
                    }
                )
                note(f"offline_ticket_{tid}", rows[-1])
            (OUT / "offline-rows.json").write_text(
                json.dumps(rows, indent=1), encoding="utf-8"
            )
            # harness conversation while still offline
            try:
                conv = call("createConversation", [None])
                note("harness_conversation", str(conv)[:500])
                cid = (
                    (conv.get("result") or {}).get("id")
                    if isinstance(conv, dict)
                    else None
                )
                if cid:
                    note(
                        "harness_send",
                        str(
                            call(
                                "send",
                                [
                                    cid,
                                    "Classify this support ticket in one line with urgency: Production checkout returns 500 for all users, revenue blocked.",
                                    [],
                                ],
                            )
                        )[:300],
                    )
                    for _ in range(36):
                        time.sleep(5)
                        lst = call("conversations", [])
                        txt = json.dumps(lst, default=str)
                        if len(txt) > 800:
                            note("harness_conversations_offline", txt[:3000])
                            break
                    else:
                        note("harness_conversations_offline", txt[:3000])
            except Exception as e:
                note("harness_conversation_error", str(e)[:500])
        finally:
            for rn in rules:
                r = subprocess.run(
                    [
                        "netsh",
                        "advfirewall",
                        "firewall",
                        "delete",
                        "rule",
                        f"name={rn}",
                    ],
                    capture_output=True,
                    text=True,
                )
                note(f"fw_remove_{rn}", r.returncode)
        try:
            urllib.request.urlopen("https://huggingface.co", timeout=15)
            note("external_fetch_after_restore", "ok")
        except Exception as e:
            note("external_fetch_after_restore", f"error: {type(e).__name__}")
    finally:
        proc.terminate()
        web.terminate()
    note("done", True)


if __name__ == "__main__":
    main()
