# Test runner for the isolated M03 environment: the M03 runtime image + pytest. Never deployed.
FROM cdip-m03:0.1.0
USER root
RUN pip install pytest==8.4.2 jsonschema==4.26.0
USER 10001:10001
WORKDIR /work
