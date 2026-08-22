# 阶段1: 取与现网一致的 easytier-cli（静态 musl）
# TARGETPLATFORM 由 buildkit 注入; 默认 linux/arm64, oect 本机构建无需额外参数
ARG TARGETPLATFORM=linux/arm64
FROM --platform=$TARGETPLATFORM easytier/easytier:v2.6.4 AS cli

# 阶段2: 应用
FROM python:3.12-alpine
RUN apk add --no-cache tini
ENV TZ=Asia/Shanghai PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=cli /usr/local/bin/easytier-cli /usr/local/bin/easytier-cli
COPY src/ ./src/
COPY web/ ./web/
COPY --chmod=755 healthcheck.sh /app/healthcheck.sh
HEALTHCHECK --interval=60s --timeout=10s --start-period=30s CMD /app/healthcheck.sh
ENTRYPOINT ["/sbin/tini", "--", "python", "-u", "src/main.py"]
