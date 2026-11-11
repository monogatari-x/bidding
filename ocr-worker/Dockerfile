# ocr-worker：PP-StructureV3 常驻 GPU 解析服务
# 运行：docker run -d --name ocr-worker --gpus all --restart unless-stopped \
#         -p 127.0.0.1:8100:8100 -v ocr-worker-data:/data ocr-worker:1.0.0
#
# 【本构建路径】FROM ocr-worker-base:1.0.0 —— 由 ocr-bench 容器 commit 而来，
# 即 2026-11-09/10 实测基准的同一环境：paddlepaddle-gpu 3.3.1 + paddleocr 3.7.0 +
# paddlex[ocr] 3.7.2 + 模型缓存（/root/.paddlex，1.9GB）。
# 采用原因：2026-11-10 paddle 官方 PyPI 索引（www.paddlepaddle.org.cn/packages/...）
# 全局 502，无法按 Dockerfile.from-scratch 构建；bcebos 本体正常，模型运行期也可补下，
# 但直接复用已验证环境更稳。CDN 恢复后可走 Dockerfile.from-scratch 重建精简镜像。
# 基础镜像 sha256:3d3ccea1ecfc626bf531b6d39298773fc09a474aa70ab65ea3816a81cd8d9526
FROM ocr-worker-base:1.0.0

WORKDIR /srv/ocr-worker

# 服务层依赖走 PyPI（PyPI 正常，上一轮构建已验证到这一步通过）
COPY requirements-worker.in .
RUN pip install --no-cache-dir -r requirements-worker.in

COPY app ./app

# 非 root 运行；模型缓存从 /root/.paddlex 迁到运行用户目录
RUN useradd -m -u 1001 ocr \
    && cp -r /root/.paddlex /home/ocr/.paddlex \
    && chown -R ocr:ocr /home/ocr/.paddlex
USER ocr
ENV HOME=/home/ocr

EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100", "--workers", "1"]
