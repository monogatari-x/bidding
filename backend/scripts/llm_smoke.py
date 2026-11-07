"""模型网关冒烟：真实调用一次 chat，打印回复与 token 用量。

用法：cd backend && .venv/Scripts/python scripts/llm_smoke.py
密钥从 backend/.env 或环境变量读取，不接受命令行传 Key。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import AnthropicCompatClient, LLMError  # noqa: E402


def main() -> int:
    try:
        client = AnthropicCompatClient()
    except LLMError as e:
        print(f"[配置失败] {e.code}: {e}")
        return 1
    try:
        result = client.chat(
            system="你是接口连通性测试助手。",
            messages=[{"role": "user", "content": "请原样输出：POC-OK"}],
            max_tokens=512,  # 思考型模型：thinking 也计入输出，额度给足才有正文
        )
    except LLMError as e:
        print(f"[调用失败] {e.code}: {e}")
        return 2
    print(f"model      : {result.model}")
    print(f"text       : {result.text.strip()[:100]}")
    print(f"tokens     : in={result.input_tokens} out={result.output_tokens}")
    flat = result.text.replace("\n", "").replace(" ", "")
    print("LLM_SMOKE_OK" if "POC-OK" in flat else "LLM_SMOKE_UNEXPECTED_REPLY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
