"""Manual summary uses numeric aggregates only; no case text, evidence or tokens."""

import json
from http.client import HTTPException
from app.evaluation import judge_settings as js, transport


def summarize(db, pid, r):
    cfg = js.settings(db, pid)
    db.rollback()
    conn = None  # release reporting read lock before network I/O

    def unavailable(reason):
        return {"available": False, "reason": reason}

    if not cfg.get("authorized") or not js.current(cfg):
        return unavailable("不可用：未配置有效的项目裁判授权。")
    stats = (
        [r["stats"]]
        if r["kind"] == "task"
        else [r["left"]["stats"], r["right"]["stats"]]
    )
    data = dict(
        model=cfg["model"],
        criteria="仅根据提供的计数和比例写一段中文评测摘要。不推断根因，不作业务质量或因果结论。",
        input=json.dumps(stats, sort_keys=True),
    )
    try:
        url = cfg["endpoint"]
        u, _ = transport.origin(url)
        if u.hostname != "127.0.0.1" and not transport.public_payload(data):
            return unavailable("不可用：本次聚合统计未经管理员逐包批准。")
        conn = transport.connection(url)
        secret = js.SECRETS.get(cfg["revision"])
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = "Bearer " + secret
        conn.request(
            "POST",
            transport.api_path(url, "chat/completions"),
            json.dumps(
                dict(
                    model=data["model"],
                    messages=[
                        dict(role="system", content=data["criteria"]),
                        dict(role="user", content=data["input"]),
                    ],
                    temperature=0,
                    max_tokens=512,
                )
            ),
            headers,
        )
        resp = conn.getresponse()
        raw = resp.read(65537)
        if resp.status != 200 or len(raw) > 65536:
            raise ValueError()
        text = json.loads(raw)["choices"][0]["message"]["content"]
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ValueError()
        return dict(available=True, model=cfg["model"], summary=text.strip())
    except (OSError, ValueError, KeyError, IndexError, TypeError, HTTPException):
        return unavailable("不可用：裁判端点或返回内容不可用，未自动重试。")
    finally:
        if conn:
            conn.close()
