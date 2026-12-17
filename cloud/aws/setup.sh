#!/bin/sh
# Installs the toolchains (the versions used in development), copies the repository at
# HEAD and the seed 42 data, and pulls the OpenSearch image.
set -eu
cd "$(dirname "$0")"
. ./.state/instance
root=$(cd ../.. && pwd)
SSH="./ssh.sh"
here=$(pwd)
RS="ssh -i $here/.state/key.pem -o UserKnownHostsFile=$here/.state/known_hosts"
until $SSH true 2>/dev/null; do sleep 5; done
$SSH 'bash -s' <<'REMOTE'
set -eu
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io build-essential pkg-config rsync tmux git >/dev/null
sudo usermod -aG docker ubuntu
echo 'vm.max_map_count=262144' | sudo tee /etc/sysctl.d/90-opensearch.conf >/dev/null && sudo sysctl -q --system
[ -x /usr/local/go/bin/go ] || curl -sSL https://go.dev/dl/go1.26.1.linux-arm64.tar.gz | sudo tar -C /usr/local -xz
[ -x ~/.cargo/bin/rustc ] || curl -sSf https://sh.rustup.rs | sh -s -- -y -q --profile minimal --default-toolchain 1.99.1
[ -x ~/.local/bin/uv ] || curl -LsSf https://astral.sh/uv/0.13.15/install.sh | sh -s -- -q
grep -q /usr/local/go/bin ~/.profile || echo 'export PATH=/usr/local/go/bin:$HOME/.cargo/bin:$HOME/.local/bin:$PATH' >> ~/.profile
mkdir -p ~/delivery-promises ~/logs
REMOTE
cd "$root"
git diff --quiet HEAD || { echo "commit first: the runs record the commit"; exit 1; }
rsync -az --delete -e "$RS" --exclude /data --exclude /results --exclude target --exclude .venv --exclude bin/ \
  --exclude /cloud/aws/.state ./ "ubuntu@$ip:delivery-promises/"
rsync -az -R -e "$RS" data/generated/S-42 data/generated/M-42 data/generated/L-42 data/generated/golden data/generated/golden-geo \
  data/workloads/S-42 data/workloads/M-42 data/workloads/L-42 \
  data/workloads/M-42-search data/workloads/L-42-search data/workloads/M-42-geo data/workloads/L-42-geo "ubuntu@$ip:delivery-promises/"
cd cloud/aws
$SSH 'sudo docker pull -q opensearchproject/opensearch:3.10.1 && . ~/.profile && go version && rustc --version && uv --version && docker --version'
