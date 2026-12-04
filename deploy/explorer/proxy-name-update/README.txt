Backend STCP provider name update. No packages are downloaded.

The default proxy name follows your latest script: safelens-explorer-api.
This is NOT the jrun job name. The frontend visitor serverName must match.

Build:
docker build --pull=false --network=none -t harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:full-update-20261128-proxy-v1 .

Push only after build succeeds:
docker push harbor.baai.ac.cn/llm-safety-center/safelens-explorer-backend:full-update-20261128-proxy-v1

To use the previously suggested proxy name, add this build argument:
--build-arg FRP_PROXY_NAME=flagsafe-interpretability-api

The original image CMD and ENTRYPOINT are inherited unchanged.
Existing serverAddr/serverPort/protocol/token/secretKey/localPort stay unchanged.
After pushing, update jrun job.image and launch a new backend job.
Do not stop unrelated toxicity services. Verify SafeLens /api/runtime and instanceId after the update.
