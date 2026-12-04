ARG BASE_IMAGE=safelens-explorer-frontend:split-v8-idle-control
FROM ${BASE_IMAGE}
COPY runtime/ /tmp/safelens-http-lifecycle/
RUN /opt/venv/bin/python /tmp/safelens-http-lifecycle/install_http_lifecycle.py
LABEL org.safelens.explorer.lifecycle="http-submit-status-kill-v1"
