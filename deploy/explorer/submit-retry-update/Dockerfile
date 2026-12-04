ARG BASE_IMAGE=safelens-explorer-frontend:http-lifecycle-v1
FROM ${BASE_IMAGE}
COPY jrun_http_lifecycle.py http_submit_test.py /opt/safelens/deploy/explorer/
RUN /opt/venv/bin/python -m py_compile \
    /opt/safelens/deploy/explorer/jrun_http_lifecycle.py \
    /opt/safelens/deploy/explorer/http_submit_test.py
