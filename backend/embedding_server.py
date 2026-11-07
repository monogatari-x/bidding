"""本地 OpenAI 兼容 embedding 服务（POC 专用，供 RAGFlow 调用）。

- 模型：BAAI/bge-small-zh-v1.5（95MB，中文，Apache-2.0）
- 协议：POST /v1/embeddings（OpenAI 格式），RAGFlow 以 OpenAI-API-Compatible 供应商接入
- 下载走 hf-mirror（环境变量 HF_ENDPOINT 已在启动脚本设置）
运行：.venv-parsers/Scripts/python embedding_server.py
"""
import os

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from fastapi import FastAPI
from pydantic import BaseModel

MODEL_ID = "BAAI/bge-small-zh-v1.5"

app = FastAPI(title="poc-embedding")
_model = None


def get_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(MODEL_ID)
    return _model


class EmbedRequest(BaseModel):
    model: str = MODEL_ID
    input: list[str] | str


@app.get("/healthz")
def healthz():
    return {"status": "ok", "model": MODEL_ID}


@app.post("/v1/embeddings")
def embeddings(req: EmbedRequest):
    texts = [req.input] if isinstance(req.input, str) else req.input
    model = get_model()
    vecs = model.encode(texts, normalize_embeddings=True).tolist()
    return {
        "object": "list",
        "model": req.model or MODEL_ID,
        "data": [
            {"object": "embedding", "index": i, "embedding": v} for i, v in enumerate(vecs)
        ],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8111)
