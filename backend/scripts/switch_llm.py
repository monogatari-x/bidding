"""统一 LLM 配置切换工具（唯一配置源：backend/.env 的 BIDPOC_LLM_* 四项）。

用法（在 backend 目录下执行）：
  python scripts/switch_llm.py show                     # 查看当前配置（key 脱敏）
  python scripts/switch_llm.py set-key sk-xxxxxxxx      # 只换 API Key（周一换成客户 key 用这条）
  python scripts/switch_llm.py preset deepseek-chat     # 切到 DeepSeek 官方 chat（保留现有 key）
  python scripts/switch_llm.py preset deepseek-reasoner # 切到 DeepSeek 官方 reasoner
  python scripts/switch_llm.py preset gateway           # 切回公司 llm-transfer 网关（Anthropic 协议）
  python scripts/switch_llm.py set --provider openai --base https://api.deepseek.com --model deepseek-chat --key sk-xxx
  python scripts/switch_llm.py test                     # 真实调用一次验证连通（会计费，约几十 token）

改完 .env 后需要重启后端才生效；脚本会打印重启命令。
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
ENV_PATH = BACKEND / ".env"

# 预设：切换时只改 provider/base/model；api_key 默认保留 .env 里已有的
PRESETS = {
    "deepseek-chat": {
        "provider": "openai",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "label": "DeepSeek 官方 · deepseek-chat（V3，快、便宜，日常生成）",
    },
    "deepseek-reasoner": {
        "provider": "openai",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-reasoner",
        "label": "DeepSeek 官方 · deepseek-reasoner（R1 推理，慢 3-5 倍）",
    },
    "gateway": {
        "provider": "anthropic",
        "base_url": "https://llm-transfer.dev.aishangxue.site:60443/compute-api/anthropic",
        "model": "deepseek-v4.1-flash",
        "label": "公司 llm-transfer 网关（Anthropic 协议，需办公网/代理）",
    },
}

KEYS = ("BIDPOC_LLM_PROVIDER", "BIDPOC_LLM_BASE_URL", "BIDPOC_LLM_API_KEY", "BIDPOC_LLM_MODEL")


def _mask(key: str) -> str:
    key = (key or "").strip()
    if len(key) <= 10:
        return key[:3] + "***" if key else "(空)"
    return f"{key[:6]}…{key[-4:]}（{len(key)} 位）"


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_PATH.exists():
        return values
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        k = k.strip()
        if k in KEYS:
            values[k] = v.strip().strip("'\"")
    return values


def write_env(updates: dict[str, str]) -> Path:
    """就地更新 .env 中的 LLM 四项（保留其他配置与注释），返回备份路径。"""
    backup = ENV_PATH.with_name(f".env.bak-{datetime.now():%Y%m%d%H%M%S}")
    if ENV_PATH.exists():
        shutil.copy2(ENV_PATH, backup)
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        s = line.strip()
        key = s.split("=", 1)[0].strip() if "=" in s and not s.startswith("#") else ""
        if key in updates:
            out.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            out.append(line)
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    return backup


def show(values: dict[str, str] | None = None) -> None:
    v = values or read_env()
    print("当前 LLM 配置（来源：backend/.env）")
    print(f"  provider : {v.get('BIDPOC_LLM_PROVIDER') or '(默认 anthropic)'}")
    print(f"  base_url : {v.get('BIDPOC_LLM_BASE_URL') or '(未设置)'}")
    print(f"  model    : {v.get('BIDPOC_LLM_MODEL') or '(未设置)'}")
    print(f"  api_key  : {_mask(v.get('BIDPOC_LLM_API_KEY', ''))}")
    matched = [name for name, p in PRESETS.items()
               if p["base_url"] == v.get("BIDPOC_LLM_BASE_URL") and p["model"] == v.get("BIDPOC_LLM_MODEL")]
    if matched:
        print(f"  匹配预设 : {matched[0]} —— {PRESETS[matched[0]]['label']}")


def _restart_hint() -> None:
    print("\n[!] 需要重启后端才生效。本机命令（PowerShell / Git Bash 均可）：")
    print("    # 找到并结束旧进程后重启：")
    print("    cd backend && env -u ALL_PROXY -u HTTP_PROXY -u HTTPS_PROXY \\")
    print("      BIDPOC_RESEARCH_PROXY=direct \\")
    print("      BIDPOC_DATABASE_URL='postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc' \\")
    print("      .venv/Scripts/python -m uvicorn app.main:app --port 8901")
    print("    # 生产（客户服务器部署后）：systemctl restart bidpoc（或 docker compose restart）")


def do_test() -> int:
    sys.path.insert(0, str(BACKEND))
    try:
        from app.config import settings
        from app.llm import AnthropicCompatClient
    except Exception as e:  # noqa: BLE001
        print(f"加载配置失败：{e}")
        return 1
    print(f"测试调用：provider={settings.llm_provider} base={settings.llm_base_url} model={settings.llm_model}")
    try:
        client = AnthropicCompatClient()
        t0 = time.time()
        r = client.chat("只回复两个字：可用", [{"role": "user", "content": "测试"}], max_tokens=10)
        print(f"  [OK] 成功 {time.time() - t0:.1f}s | model={r.model} | tokens={r.input_tokens}/{r.output_tokens} | 返回={r.text[:20]!r}")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"  [FAIL] 失败 {type(e).__name__} | {getattr(e, 'status', '')} | {str(e)[:160]}")
        return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="统一 LLM 配置切换（唯一配置源：backend/.env）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("show", help="查看当前配置")
    p_key = sub.add_parser("set-key", help="只替换 API Key")
    p_key.add_argument("key")
    p_preset = sub.add_parser("preset", help="切换到预设（provider/base/model）")
    p_preset.add_argument("name", choices=sorted(PRESETS))
    p_set = sub.add_parser("set", help="逐项设置")
    p_set.add_argument("--provider", choices=["anthropic", "openai"])
    p_set.add_argument("--base")
    p_set.add_argument("--model")
    p_set.add_argument("--key")
    sub.add_parser("test", help="真实调用一次验证连通（计费）")
    sub.add_parser("presets", help="列出所有预设")

    args = ap.parse_args()

    if args.cmd == "show":
        show()
        return 0

    if args.cmd == "presets":
        for name, p in PRESETS.items():
            print(f"  {name:20} {p['label']}")
        return 0

    if args.cmd == "test":
        return do_test()

    updates: dict[str, str] = {}
    if args.cmd == "set-key":
        updates["BIDPOC_LLM_API_KEY"] = args.key.strip()
    elif args.cmd == "preset":
        p = PRESETS[args.name]
        updates.update({
            "BIDPOC_LLM_PROVIDER": p["provider"],
            "BIDPOC_LLM_BASE_URL": p["base_url"],
            "BIDPOC_LLM_MODEL": p["model"],
        })
    elif args.cmd == "set":
        if args.provider:
            updates["BIDPOC_LLM_PROVIDER"] = args.provider
        if args.base:
            updates["BIDPOC_LLM_BASE_URL"] = args.base
        if args.model:
            updates["BIDPOC_LLM_MODEL"] = args.model
        if args.key:
            updates["BIDPOC_LLM_API_KEY"] = args.key.strip()
        if not updates:
            print("没有要修改的项。用 --provider/--base/--model/--key 指定。")
            return 1

    backup = write_env(updates)
    print(f"已写入 backend/.env（备份：{backup.name}）")
    print("变更项：" + ", ".join(sorted(updates)) + ("（key 已脱敏显示）" if "BIDPOC_LLM_API_KEY" in updates else ""))
    show()
    _restart_hint()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
