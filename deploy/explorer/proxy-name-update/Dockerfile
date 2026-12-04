ARG BASE_IMAGE=harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:full-update-20261113-r2
FROM ${BASE_IMAGE}
ARG FRP_PROXY_NAME=safelens-explorer-api
COPY patch_provider.py /tmp/safelens-patch-provider.py
RUN /opt/venv/bin/python /tmp/safelens-patch-provider.py "${FRP_PROXY_NAME}"
RUN FRP_SERVER_ADDR=example.invalid FRP_SERVER_PORT=3000 FRP_PROTOCOL=tcp FRP_TOKEN=check FRP_SECRET_KEY=check /usr/local/bin/frpc verify -c /opt/safelens/deploy/explorer/frpc-provider.toml
