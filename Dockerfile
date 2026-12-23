# 服务器连不上 Docker Hub 时，用 BASE_IMAGE 换成公司镜像仓库里的 python 镜像
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/data TZ=Asia/Shanghai
WORKDIR /srv

# 服务器连不上 pypi.org 时，用 PIP_INDEX_URL 换成国内源或公司源
ARG PIP_INDEX_URL
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --system --uid 10001 --home-dir /data app
COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/
# 有的服务器默认权限很严，拷来的代码只有本人能读，这里统一放开读权限，否则普通用户 app 启动不了
RUN chmod -R a+rX app && chmod 755 /usr/local/bin/docker-entrypoint.sh

VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import http.client as h; c = h.HTTPConnection('127.0.0.1', 8000, timeout=4); c.request('GET', '/healthz'); exit(c.getresponse().status != 200)"
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
