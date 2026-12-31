import json, os, re, subprocess, sys, time, urllib.request, zipfile, hashlib, platform
from pathlib import Path

OUT = Path("otter-out")
OUT.mkdir(exist_ok=True)
log = []


def note(k, v):
    log.append({"k": k, "v": v})
    print("step", k, flush=True)


TICKETS = [
    {
        "id": "T01",
        "text": "Production checkout returns 500 for all users since 09:10, revenue blocked.",
    },
    {"id": "T02", "text": "How do I change my profile photo?"},
    {
        "id": "T03",
        "text": "URGENT!!! password reset email never arrives, tried three times, locked out before client demo in 1 hour.",
    },
    {
        "id": "T04",
        "text": "Invoice total looks wrong but no invoice number given, amount maybe double.",
    },
    {"id": "T05", "text": "App is slow sometimes."},
    {
        "id": "T06",
        "text": "Security: former employee account still active and accessed admin panel yesterday.",
    },
    {"id": "T07", "text": "Please add dark mode, nice to have."},
    {
        "id": "T08",
        "text": "Data export finished but CSV is empty, monthly report due tomorrow.",
    },
    {
        "id": "T09",
        "text": "URGENT payment failed!! (no order id, no error message, user says it worked yesterday)",
    },
    {
        "id": "T10",
        "text": "Two-factor codes arrive 10 minutes late, users cannot log in during peak.",
    },
    {"id": "T11", "text": "Typo on pricing page: 'recieve'."},
    {
        "id": "T12",
        "text": "Database disk at 96%, writes will fail within days at current growth.",
    },
]
EXPECTED_URGENT = {"T01", "T03", "T06", "T10"}
AMBIGUOUS = {"T04", "T05", "T09"}


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "otter/1.0"})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return dest.stat().st_size


def main():
    note("platform", platform.platform())
    # llama.cpp latest windows cpu build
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
    note("llama_asset", asset["name"])
    download(asset["browser_download_url"], Path("llama.zip"))
    zipfile.ZipFile("llama.zip").extractall("llama")
    server = next(Path("llama").rglob("llama-server.exe"))
    # official model
    model_url = "https://huggingface.co/XHToken/Spark-X2.6-1.7B-GGUF/resolve/main/Spark-X2.6-1.7B-Q4_K_M.gguf"
    size = download(model_url, Path("model.gguf"))
    note("model_bytes", size)
    note("model_sha256", hashlib.sha256(Path("model.gguf").read_bytes()).hexdigest())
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
        rows = []
        for t in TICKETS:
            prompt = (
                "Classify this support ticket. Reply with ONLY a JSON object: "
                '{"category":"billing|account|bug|security|feature|other",'
                '"urgency":"critical|high|normal|low",'
                '"action":"short next action","needs_human_review":true|false}\n'
                "Set needs_human_review=true if key details are missing or urgency cues conflict.\n"
                f"Ticket {t['id']}: {t['text']}"
            )
            body = json.dumps(
                {
                    "model": "spark",
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0,
                    "max_tokens": 1500,
                    "chat_template_kwargs": {"enable_thinking": False},
                }
            ).encode()
            t0 = time.time()
            req = urllib.request.Request(
                "http://127.0.0.1:8080/v1/chat/completions",
                data=body,
                headers={"Content-Type": "application/json"},
            )
            resp = json.loads(urllib.request.urlopen(req, timeout=300).read())
            msg = resp["choices"][0]["message"]
            raw = msg.get("content") or msg.get("reasoning_content") or ""
            m = re.search(r"\{.*\}", raw, re.S)
            parsed = {}
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except Exception:
                    parsed = {}
            rows.append(
                {
                    **t,
                    "raw": raw,
                    "latency_s": round(time.time() - t0, 2),
                    "category": parsed.get("category", ""),
                    "urgency": parsed.get("urgency", ""),
                    "action": parsed.get("action", ""),
                    "needs_human_review": parsed.get("needs_human_review", ""),
                }
            )
            note("ticket_done", t["id"])
    finally:
        proc.terminate()
    # checks defined before run
    valid = [r for r in rows if r["category"] and r["urgency"]]
    urgent_hit = [
        r["id"]
        for r in rows
        if r["id"] in EXPECTED_URGENT and r["urgency"] in ("critical", "high")
    ]
    amb_flagged = [
        r["id"]
        for r in rows
        if r["id"] in AMBIGUOUS and r["needs_human_review"] is True
    ]
    checks = {
        "rows": len(rows),
        "valid_json": len(valid),
        "urgent_recall": f"{len(urgent_hit)}/{len(EXPECTED_URGENT)}",
        "urgent_hit": urgent_hit,
        "ambiguous_flagged": f"{len(amb_flagged)}/{len(AMBIGUOUS)}",
        "amb_flagged": amb_flagged,
        "mean_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 2),
    }
    note("checks", checks)
    (OUT / "rows.json").write_text(json.dumps(rows, indent=2))
    (OUT / "checks.json").write_text(json.dumps(checks, indent=2))
    (OUT / "meta.json").write_text(json.dumps(log, indent=2))
    # spreadsheet
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "-q", "openpyxl", "pillow"]
    )
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Review queue"
    ws.append(
        [
            "id",
            "ticket",
            "category",
            "urgency",
            "suggested action",
            "needs human review",
            "latency s",
        ]
    )
    for r in rows:
        ws.append(
            [
                r["id"],
                r["text"],
                r["category"],
                r["urgency"],
                r["action"],
                str(r["needs_human_review"]),
                r["latency_s"],
            ]
        )
    ws2 = wb.create_sheet("Checks")
    for k, v in checks.items():
        ws2.append([k, json.dumps(v)])
    wb.save(OUT / "support-queue-review.xlsx")
    # evidence panels (rendered from real run data)
    from PIL import Image, ImageDraw, ImageFont

    def panel(name, title, lines):
        img = Image.new("RGB", (1280, 760), "white")
        d = ImageDraw.Draw(img)
        try:
            f1 = ImageFont.truetype("arial.ttf", 34)
            f2 = ImageFont.truetype("arial.ttf", 24)
        except Exception:
            f1 = f2 = ImageFont.load_default()
        d.rectangle([0, 0, 1280, 84], fill=(24, 32, 48))
        d.text((36, 24), title, fill="white", font=f1)
        y = 116
        for ln in lines:
            for i in range(0, max(len(ln), 1), 92):
                d.text((36, y), ln[i : i + 92], fill=(20, 20, 20), font=f2)
                y += 34
                if y > 720:
                    break
        img.save(OUT / name)

    panel(
        "01-input.png",
        "1. Input: 12 sample support tickets",
        [f"{r['id']}: {r['text']}" for r in rows[:9]]
        + ["... +3 more, incl. missing-field and conflicting-urgency cases"],
    )
    panel(
        "02-local-inference.png",
        "2. Local Spark-X2.6-1.7B Q4_K_M inference (llama.cpp)",
        [
            f"model bytes: {size}",
            f"mean latency: {checks['mean_latency_s']} s/ticket, CPU only, offline endpoint 127.0.0.1",
        ]
        + [
            f"{r['id']} -> {r['category']}/{r['urgency']} review={r['needs_human_review']}"
            for r in rows[:8]
        ],
    )
    panel(
        "03-artifact-checks.png",
        "3. Reviewable spreadsheet + pre-defined checks",
        [
            f"rows: {checks['rows']}  valid JSON: {checks['valid_json']}",
            f"urgent recall: {checks['urgent_recall']} {checks['urgent_hit']}",
            f"ambiguous flagged for human: {checks['ambiguous_flagged']} {checks['amb_flagged']}",
            "artifact: support-queue-review.xlsx (Review queue + Checks sheets)",
        ],
    )
    print("done")


if __name__ == "__main__":
    main()
