#!/bin/sh
# Build the lab image on the server and push it to the cluster's registry (Infra#16), then print the image line to
# commit in k8s/tools/lab.yaml: once it is pushed to main, Flux rolls it out within 10 minutes. No SSH to the Acer.
# Run from the Infra repo root on the PC:
#   sh lab/build.sh [TAG]          build, push to 192.168.1.116:5000, check the tag is there, print the image line
#   LOAD=1 sh lab/build.sh [TAG]   the old way, without the registry: build, then import on the Acer through the PC
#                                  (the server has no key for the Acer), for imagePullPolicy: Never
# Pushing needs the registry in Docker's "insecure-registries" on the server (once; docs/registry.md).
set -e
TAG=${1:-$(date +%Y-%m-%d-%H%M)}
SERVER=moudimash99@192.168.1.116
ACER=moudimash99@192.168.1.93
REGISTRY=192.168.1.116:5000
MANIFEST=k8s/tools/lab.yaml

if [ "${LOAD:-0}" != 1 ] && grep -q "imagePullPolicy: Never" "$MANIFEST" 2>/dev/null; then
  echo "note: $MANIFEST still says imagePullPolicy: Never (the registry switch of Infra#16 is not in main yet)."
  echo "      A pushed image is not used until it is. To deploy before that, use: LOAD=1 sh lab/build.sh $TAG"
fi

tar -c --exclude=__pycache__ --exclude=tests -C lab Dockerfile requirements.txt app \
  | ssh $SERVER "rm -rf ~/build/lab && mkdir -p ~/build/lab && tar -x -C ~/build/lab"
ssh $SERVER "cd ~/build/lab && docker build -q -t lab:$TAG ."

if [ "${LOAD:-0}" = 1 ]; then
  ssh $SERVER "docker save lab:$TAG" | ssh $ACER "sudo k3s ctr -n k8s.io images import -"
  echo "loaded docker.io/library/lab:$TAG on the Acer. In $MANIFEST set:"
  echo "          image: docker.io/library/lab:$TAG"
  echo "          imagePullPolicy: Never"
  exit 0
fi

ssh $SERVER "docker tag lab:$TAG $REGISTRY/lab:$TAG && docker push $REGISTRY/lab:$TAG >/dev/null"
if ! curl -fsS "http://$REGISTRY/v2/lab/tags/list" | grep -q "\"$TAG\""; then
  echo "the push did not land: http://$REGISTRY/v2/lab/tags/list has no $TAG" >&2
  exit 1
fi
echo "pushed $REGISTRY/lab:$TAG. In $MANIFEST set the line below, commit and push to main (Flux applies it):"
echo "          image: $REGISTRY/lab:$TAG"
